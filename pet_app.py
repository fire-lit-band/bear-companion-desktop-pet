from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import random
import sys
import time
import tkinter as tk
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image, ImageOps, ImageTk

from pet_core import (
    MOOD_LABELS,
    MoodStage,
    MoodThresholds,
    ShuffleBag,
    StateStore,
    elapsed_since,
    gesture_kind,
    increase_bond,
    mood_stage_for_elapsed,
    normal_ambient_category,
    utc_now_iso,
)


APP_NAME = "小熊独立桌宠"
APP_DATA_NAME = "BearCompanionDesktopPet"
TRANSPARENT_COLOR = "#00ff01"
HT_MIN_ALPHA = 24


class _WinPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _WinRect(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _WinRect),
        ("rcWork", _WinRect),
        ("dwFlags", ctypes.c_ulong),
    ]


def bundle_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def app_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / APP_DATA_NAME
    return Path.home() / "AppData" / "Local" / APP_DATA_NAME


def enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


class SingleInstance:
    def __init__(self) -> None:
        self.handle: int | None = None

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return True
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        self.handle = kernel32.CreateMutexW(
            None,
            False,
            "Local\\BearCompanionDesktopPet-019f613c",
        )
        return bool(self.handle) and kernel32.GetLastError() != 183

    def close(self) -> None:
        if self.handle and sys.platform == "win32":
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self.handle))
            self.handle = None


@dataclass(frozen=True)
class AnimationSpec:
    animation_id: str
    file: str
    category: str
    name: str
    min_bond: int = 0
    mirror: bool = False


@dataclass
class LoadedAnimation:
    photos: list[ImageTk.PhotoImage]
    alphas: list[Image.Image]
    durations: list[int]


class AnimationLibrary:
    def __init__(
        self,
        root: tk.Misc,
        manifest_path: Path,
        *,
        window_size: int,
        max_width: int,
        max_height: int,
        cache_limit: int,
    ) -> None:
        self.root = root
        self.window_size = int(window_size)
        self.max_width = int(max_width)
        self.max_height = int(max_height)
        self.cache_limit = max(4, int(cache_limit))
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.specs: dict[str, AnimationSpec] = {}
        self.categories: dict[str, list[str]] = {}
        for entry in payload["animations"]:
            spec = AnimationSpec(
                animation_id=str(entry["id"]),
                file=str(entry["file"]),
                category=str(entry["category"]),
                name=str(entry["name"]),
                min_bond=int(entry.get("min_bond", 0)),
                mirror=bool(entry.get("mirror", False)),
            )
            if spec.animation_id in self.specs:
                raise ValueError(f"重复的动画 id：{spec.animation_id}")
            self.specs[spec.animation_id] = spec
            self.categories.setdefault(spec.category, []).append(spec.animation_id)
        self._cache: OrderedDict[str, LoadedAnimation] = OrderedDict()
        self._validate_manifest()

    def resize(self, *, window_size: int, max_width: int, max_height: int) -> None:
        self.window_size = int(window_size)
        self.max_width = int(max_width)
        self.max_height = int(max_height)
        self._cache.clear()

    def _validate_manifest(self) -> None:
        required = {"run", "base_idle", "ambient", "calm", "happy", "lonely", "angry", "crying"}
        missing_categories = sorted(required - set(self.categories))
        if missing_categories:
            raise ValueError(f"缺少动画分类：{', '.join(missing_categories)}")
        required_ids = {"idle_phone", "run_left", "run_right"}
        missing_ids = sorted(required_ids - set(self.specs))
        if missing_ids:
            raise ValueError(f"缺少核心动画：{', '.join(missing_ids)}")
        missing_files = [
            spec.file
            for spec in self.specs.values()
            if not (bundle_root() / spec.file).is_file()
        ]
        if missing_files:
            raise FileNotFoundError(f"缺少桌宠素材：{missing_files}")
        if len(self.categories["run"]) < 2:
            raise ValueError("至少需要左右两个跑动动画")
        if len(self.categories["base_idle"]) < 2:
            raise ValueError("主待机动画至少需要两个，才能定时轮换")
        initial_happy = [
            item
            for item in self.categories["happy"]
            if self.specs[item].min_bond <= 0
        ]
        if len(initial_happy) < 2:
            raise ValueError("初始开心动画至少需要两个，才能避免连续重复")

    def ids(self, category: str) -> list[str]:
        return list(self.categories.get(category, []))

    def eligible_happy(self, bond: int) -> list[str]:
        return [
            animation_id
            for animation_id in self.ids("happy")
            if self.specs[animation_id].min_bond <= int(bond)
        ]

    def get(self, animation_id: str) -> LoadedAnimation:
        if animation_id in self._cache:
            loaded = self._cache.pop(animation_id)
            self._cache[animation_id] = loaded
            return loaded
        loaded = self._load(self.specs[animation_id])
        self._cache[animation_id] = loaded
        while len(self._cache) > self.cache_limit:
            self._cache.popitem(last=False)
        return loaded

    def _load(self, spec: AnimationSpec) -> LoadedAnimation:
        path = bundle_root() / spec.file
        raw_frames: list[Image.Image] = []
        durations: list[int] = []
        with Image.open(path) as image:
            for index in range(getattr(image, "n_frames", 1)):
                image.seek(index)
                raw_frames.append(image.convert("RGBA").copy())
                duration = int(image.info.get("duration", 100) or 100)
                durations.append(max(45, min(450, duration)))
        union: tuple[int, int, int, int] | None = None
        for frame in raw_frames:
            bbox = frame.getchannel("A").point(lambda value: 255 if value >= 16 else 0).getbbox()
            if bbox is None:
                continue
            if union is None:
                union = bbox
            else:
                union = (
                    min(union[0], bbox[0]),
                    min(union[1], bbox[1]),
                    max(union[2], bbox[2]),
                    max(union[3], bbox[3]),
                )
        if union is None:
            raise ValueError(f"动画没有可见像素：{spec.file}")
        left = max(0, union[0] - 3)
        top = max(0, union[1] - 3)
        right = min(raw_frames[0].width, union[2] + 3)
        bottom = min(raw_frames[0].height, union[3] + 3)
        crop_box = (left, top, right, bottom)
        source_width = max(1, right - left)
        source_height = max(1, bottom - top)
        scale = min(self.max_width / source_width, self.max_height / source_height)
        output_width = max(1, int(round(source_width * scale)))
        output_height = max(1, int(round(source_height * scale)))
        photos: list[ImageTk.PhotoImage] = []
        alphas: list[Image.Image] = []
        for frame in raw_frames:
            prepared = frame.crop(crop_box)
            if spec.mirror:
                prepared = ImageOps.mirror(prepared)
            prepared = prepared.resize(
                (output_width, output_height),
                Image.Resampling.LANCZOS,
            )
            alpha = prepared.getchannel("A").point(
                lambda value: 255 if value >= 92 else 0
            )
            prepared.putalpha(alpha)
            canvas = Image.new("RGBA", (self.window_size, self.window_size), (0, 0, 0, 0))
            x = (self.window_size - output_width) // 2
            y = self.window_size - output_height - 4
            canvas.alpha_composite(prepared, (x, y))
            canvas_alpha = canvas.getchannel("A")
            photos.append(ImageTk.PhotoImage(canvas, master=self.root))
            alphas.append(canvas_alpha)
        return LoadedAnimation(photos=photos, alphas=alphas, durations=durations)


class DesktopPet:
    def __init__(
        self,
        root: tk.Tk,
        *,
        demo_fast: bool = False,
        smoke_seconds: float = 0,
        qa_window: bool = False,
    ) -> None:
        self.root = root
        self.random = random.Random()
        self.bundle = bundle_root()
        self.settings = json.loads((self.bundle / "settings.json").read_text(encoding="utf-8"))
        if demo_fast:
            self.settings["mood_thresholds_seconds"] = {
                "lonely": 10,
                "angry": 30,
                "crying": 60,
            }
            self.settings["ambient_intervals_seconds"] = {
                key: [2, 4] for key in ("normal", "lonely", "angry", "crying")
            }
        self.window_size = int(self.settings["window_size"])
        self._base_window_size = self.window_size
        self._display_scale = 1.0
        self.qa_window = bool(qa_window)
        threshold_values = self.settings["mood_thresholds_seconds"]
        self.thresholds = MoodThresholds(
            lonely_seconds=float(threshold_values["lonely"]),
            angry_seconds=float(threshold_values["angry"]),
            crying_seconds=float(threshold_values["crying"]),
        )
        self.state_store = StateStore(
            app_data_dir() / "state.json",
            initial_bond=int(self.settings["bond_initial"]),
        )
        self.state = self.state_store.load()
        self._play_token = 0
        self._toast_token = 0
        self._current_alpha: Image.Image | None = None
        self._current_loaded: LoadedAnimation | None = None
        self._current_animation_id: str | None = None
        self._current_mode = "starting"
        self._press: dict[str, float | int] | None = None
        self._dragging = False
        self._run_direction: str | None = None
        self._last_motion_root_x = 0
        self._next_ambient_at = float("inf")
        self._last_mood_stage = self.current_mood_stage()
        self._mood_reaction_pending = self._last_mood_stage != MoodStage.NORMAL
        self._happy_bag = ShuffleBag(last=self.state.get("last_happy_id"))
        self._base_idle_bag = ShuffleBag(last=self.state.get("last_base_idle_id"))
        self._idle_bag = ShuffleBag(last=self.state.get("last_idle_id"))
        self._ambient_bag = ShuffleBag()
        self._mood_bags = {
            stage: ShuffleBag()
            for stage in (MoodStage.LONELY, MoodStage.ANGRY, MoodStage.CRYING)
        }

        self._setup_window()
        self.library = AnimationLibrary(
            root,
            self.bundle / "assets.json",
            window_size=self.window_size,
            max_width=int(self.settings["sprite_max_width"]),
            max_height=int(self.settings["sprite_max_height"]),
            cache_limit=int(self.settings["cache_limit"]),
        )
        self._place_initially()
        self._bind_events()
        self._start_base_idle()
        self._schedule_next_ambient(immediate=self._last_mood_stage != MoodStage.NORMAL)
        self.root.after(500, self._tick)
        self.root.after(60_000, self._periodic_save)
        self.root.protocol("WM_DELETE_WINDOW", self.exit)
        self.root.deiconify()
        if smoke_seconds > 0:
            self.root.after(max(500, int(smoke_seconds * 1000)), self.exit)

    def _setup_window(self) -> None:
        self.root.withdraw()
        self.root.title(f"{APP_NAME} - QA" if self.qa_window else APP_NAME)
        self.root.overrideredirect(not self.qa_window)
        window_background = "#d9dde3" if self.qa_window else TRANSPARENT_COLOR
        self.root.configure(bg=window_background)
        self.root.attributes("-topmost", True)
        if sys.platform == "win32" and not self.qa_window:
            self.root.wm_attributes("-transparentcolor", TRANSPARENT_COLOR)
        self.canvas = tk.Canvas(
            self.root,
            width=self.window_size,
            height=self.window_size,
            bg=window_background,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2",
        )
        self.canvas.pack(fill="both", expand=True)
        self.image_item = self.canvas.create_image(
            self.window_size // 2,
            self.window_size // 2,
            anchor="center",
        )

    def _bind_events(self) -> None:
        self.canvas.bind("<ButtonPress-1>", self._on_left_press)
        self.canvas.bind("<B1-Motion>", self._on_left_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_left_release)
        self.canvas.bind("<ButtonRelease-3>", self._show_context_menu)

    def _primary_work_area(self) -> tuple[int, int, int, int]:
        if sys.platform == "win32":
            rect = _WinRect()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                return rect.left, rect.top, rect.right, rect.bottom
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _nearest_monitor_rect(self, x: int, y: int) -> tuple[int, int, int, int]:
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            user32.MonitorFromPoint.argtypes = [_WinPoint, ctypes.c_uint]
            user32.MonitorFromPoint.restype = ctypes.c_void_p
            monitor = user32.MonitorFromPoint(
                _WinPoint(int(x) + self.window_size // 2, int(y) + self.window_size // 2),
                2,
            )
            if monitor:
                info = _MonitorInfo()
                info.cbSize = ctypes.sizeof(_MonitorInfo)
                user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MonitorInfo)]
                user32.GetMonitorInfoW.restype = ctypes.c_bool
                if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                    rect = info.rcMonitor
                    return rect.left, rect.top, rect.right, rect.bottom
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _clamp_position(self, x: int, y: int) -> tuple[int, int]:
        left, top, right, bottom = self._nearest_monitor_rect(int(x), int(y))
        visible = 52
        min_x = left - self.window_size + visible
        max_x = right - visible
        min_y = top - self.window_size + visible
        max_y = bottom - visible
        return min(max(int(x), min_x), max_x), min(max(int(y), min_y), max_y)

    @staticmethod
    def _geometry_position(x: int, y: int) -> str:
        return f"{int(x):+d}{int(y):+d}"

    def _place_initially(self) -> None:
        x = self.state.get("window_x")
        y = self.state.get("window_y")
        if x is None or y is None:
            left, top, right, bottom = self._primary_work_area()
            x = right - self.window_size - 32
            y = bottom - self.window_size - 28
        self.root.geometry(f"{self.window_size}x{self.window_size}")
        self.root.update_idletasks()
        self._move_to(int(x), int(y))

    def _move_to(self, x: int, y: int) -> None:
        self.window_x, self.window_y = self._clamp_position(x, y)
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            user32.GetAncestor.restype = ctypes.c_void_p
            user32.SetWindowPos.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
            ]
            user32.SetWindowPos.restype = ctypes.c_bool
            hwnd = ctypes.c_void_p(int(self.root.winfo_id()))
            root_hwnd = user32.GetAncestor(hwnd, 2) or hwnd
            user32.SetWindowPos(
                root_hwnd,
                None,
                int(self.window_x),
                int(self.window_y),
                0,
                0,
                0x0001 | 0x0004 | 0x0010,
            )
        else:
            self.root.geometry(self._geometry_position(self.window_x, self.window_y))

    def current_mood_stage(self) -> MoodStage:
        return mood_stage_for_elapsed(
            elapsed_since(str(self.state["last_interaction_utc"])),
            self.thresholds,
        )

    def _play(
        self,
        animation_id: str,
        *,
        loops: int | None,
        mode: str,
        on_complete: Callable[[], None] | None = None,
    ) -> None:
        loaded = self.library.get(animation_id)
        self._play_token += 1
        token = self._play_token
        self._current_loaded = loaded
        self._current_animation_id = animation_id
        self._current_mode = mode

        def show(index: int, completed_loops: int) -> None:
            if token != self._play_token:
                return
            self.canvas.itemconfigure(self.image_item, image=loaded.photos[index])
            self._current_alpha = loaded.alphas[index]
            next_index = index + 1
            next_completed = completed_loops
            duration = loaded.durations[min(index, len(loaded.durations) - 1)]
            if next_index >= len(loaded.photos):
                next_index = 0
                next_completed += 1
                if loops is not None and next_completed >= loops:
                    def finish() -> None:
                        if token == self._play_token and on_complete is not None:
                            on_complete()

                    self.root.after(duration, finish)
                    return
            self.root.after(duration, lambda: show(next_index, next_completed))

        show(0, 0)

    def _start_base_idle(self) -> None:
        animation_id = self._base_idle_bag.choose(self.library.ids("base_idle"))
        self.state["last_base_idle_id"] = animation_id
        self._play(animation_id, loops=None, mode="base")

    def _schedule_next_ambient(self, *, immediate: bool = False) -> None:
        stage = self.current_mood_stage()
        if immediate:
            delay = self.random.uniform(0.4, 1.4)
        else:
            low, high = self.settings["ambient_intervals_seconds"][stage.value]
            delay = self.random.uniform(float(low), float(high))
        self._next_ambient_at = time.monotonic() + delay

    def _return_to_idle(self) -> None:
        if self._dragging:
            return
        self._start_base_idle()
        if self._mood_reaction_pending:
            self._next_ambient_at = time.monotonic() + self.random.uniform(0.2, 0.8)
        else:
            self._schedule_next_ambient()

    def _settle_after_drag(self) -> None:
        token = self._play_token

        def settle() -> None:
            if token == self._play_token:
                self._return_to_idle()

        self.root.after(260, settle)

    def _play_ambient(self, stage: MoodStage) -> None:
        self._next_ambient_at = float("inf")
        if stage == MoodStage.NORMAL:
            category = normal_ambient_category(
                self.random.random(),
                float(self.settings["ambient_morph_probability"]),
            )
            if category == "ambient":
                animation_id = self._ambient_bag.choose(self.library.ids(category))
                loops = int(self.settings["animation_loops"]["ambient"])
                mode = "ambient"
            else:
                self._return_to_idle()
                return
        else:
            category = stage.value
            animation_id = self._mood_bags[stage].choose(self.library.ids(category))
            self._mood_reaction_pending = False
            loops = int(self.settings["animation_loops"]["mood"])
            mode = "mood"
        self._play(animation_id, loops=loops, mode=mode, on_complete=self._return_to_idle)

    def _tick(self) -> None:
        try:
            stage = self.current_mood_stage()
            if stage != self._last_mood_stage:
                self._last_mood_stage = stage
                self._mood_reaction_pending = stage != MoodStage.NORMAL
                self._next_ambient_at = time.monotonic() + self.random.uniform(0.3, 1.1)
            if (
                self._current_mode == "base"
                and not self._dragging
                and time.monotonic() >= self._next_ambient_at
            ):
                self._play_ambient(stage)
        finally:
            self.root.after(500, self._tick)

    def _hit_visible_pixel(self, x: int, y: int) -> bool:
        if self._current_alpha is None:
            return False
        if not (0 <= int(x) < self.window_size and 0 <= int(y) < self.window_size):
            return False
        return int(self._current_alpha.getpixel((int(x), int(y)))) >= HT_MIN_ALPHA

    def _on_left_press(self, event: tk.Event) -> None:
        if not self._hit_visible_pixel(event.x, event.y):
            self._press = None
            return
        self._press = {
            "root_x": int(event.x_root),
            "root_y": int(event.y_root),
            "window_x": int(self.window_x),
            "window_y": int(self.window_y),
            "time": time.monotonic(),
        }
        self._dragging = False
        self._run_direction = None
        self._last_motion_root_x = int(event.x_root)

    def _on_left_motion(self, event: tk.Event) -> None:
        if self._press is None:
            return
        dx = int(event.x_root) - int(self._press["root_x"])
        dy = int(event.y_root) - int(self._press["root_y"])
        if not self._dragging:
            kind = gesture_kind(
                dx,
                dy,
                0,
                movement_threshold=float(self.settings["click_movement_threshold"]),
                click_max_seconds=float(self.settings["click_max_seconds"]),
            )
            if kind != "drag":
                return
            self._dragging = True
            self._record_interaction(add_bond=False)
        self._move_to(int(self._press["window_x"]) + dx, int(self._press["window_y"]) + dy)
        step_x = int(event.x_root) - self._last_motion_root_x
        self._last_motion_root_x = int(event.x_root)
        direction = self._run_direction
        if step_x <= -3 or (direction is None and dx < 0):
            direction = "left"
        elif step_x >= 3 or (direction is None and dx >= 0):
            direction = "right"
        if direction != self._run_direction:
            self._run_direction = direction
            self._play(
                "run_left" if direction == "left" else "run_right",
                loops=None,
                mode="drag",
            )

    def _on_left_release(self, event: tk.Event) -> None:
        if self._press is None:
            return
        press = self._press
        dx = int(event.x_root) - int(press["root_x"])
        dy = int(event.y_root) - int(press["root_y"])
        held = time.monotonic() - float(press["time"])
        was_dragging = self._dragging
        self._press = None
        self._dragging = False
        if was_dragging:
            self.state["window_x"] = int(self.window_x)
            self.state["window_y"] = int(self.window_y)
            self._safe_save_state()
            # Keep the final running pose for a brief beat after release so
            # the directional motion reads naturally instead of snapping.
            self._settle_after_drag()
            return
        kind = gesture_kind(
            dx,
            dy,
            held,
            movement_threshold=float(self.settings["click_movement_threshold"]),
            click_max_seconds=float(self.settings["click_max_seconds"]),
        )
        if kind == "click":
            self.handle_companion_click()
        elif kind == "drag":
            # A very fast gesture can be delivered as Press + Release with no
            # intermediate Motion.  Honor it as a drag instead of dropping it.
            self._record_interaction(add_bond=False)
            self._move_to(int(press["window_x"]) + dx, int(press["window_y"]) + dy)
            self._play(
                "run_left" if dx < 0 else "run_right",
                loops=None,
                mode="drag",
            )
            self._safe_save_state()
            self._settle_after_drag()

    def _record_interaction(self, *, add_bond: bool) -> None:
        self.state["last_interaction_utc"] = utc_now_iso()
        if add_bond:
            self.state["bond"] = increase_bond(
                int(self.state["bond"]),
                int(self.settings["bond_per_click"]),
            )
        self._last_mood_stage = MoodStage.NORMAL
        self._mood_reaction_pending = False
        self._next_ambient_at = float("inf")

    def handle_companion_click(self) -> None:
        old_bond = int(self.state["bond"])
        self._record_interaction(add_bond=True)
        eligible = self.library.eligible_happy(int(self.state["bond"]))
        animation_id = self._happy_bag.choose(eligible)
        self.state["last_happy_id"] = animation_id
        self._safe_save_state()
        gained = int(self.state["bond"]) - old_bond
        self._show_toast(f"陪伴 +{gained}  ·  {self.library.specs[animation_id].name}")
        self._play(
            animation_id,
            loops=int(self.settings["animation_loops"]["happy"]),
            mode="happy",
            on_complete=self._return_to_idle,
        )

    def _show_toast(self, text: str) -> None:
        self._toast_token += 1
        token = self._toast_token
        self.canvas.delete("toast")
        x = self.window_size // 2
        y = 15
        for offset_x, offset_y in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            self.canvas.create_text(
                x + offset_x,
                y + offset_y,
                text=text,
                fill="#402018",
                font=("Microsoft YaHei UI", 10, "bold"),
                anchor="n",
                tags="toast",
            )
        self.canvas.create_text(
            x,
            y,
            text=text,
            fill="#ff8bb0",
            font=("Microsoft YaHei UI", 10, "bold"),
            anchor="n",
            tags="toast",
        )

        def clear() -> None:
            if token == self._toast_token:
                self.canvas.delete("toast")

        self.root.after(1500, clear)

    def _show_context_menu(self, event: tk.Event) -> None:
        if not self._hit_visible_pixel(event.x, event.y):
            return
        menu = tk.Menu(self.root, tearoff=False, font=("Microsoft YaHei UI", 10))
        stage = self.current_mood_stage()
        menu.add_command(label=f"心情：{MOOD_LABELS[stage]}", state="disabled")
        menu.add_command(label=f"陪伴值：{int(self.state['bond'])} / 100", state="disabled")
        menu.add_separator()
        menu.add_command(label="摸摸它", command=self.handle_companion_click)
        preview = tk.Menu(menu, tearoff=False, font=("Microsoft YaHei UI", 10))
        preview.add_command(label="平和", command=lambda: self._preview_mood(MoodStage.NORMAL))
        preview.add_command(label="委屈", command=lambda: self._preview_mood(MoodStage.LONELY))
        preview.add_command(label="生气", command=lambda: self._preview_mood(MoodStage.ANGRY))
        preview.add_command(label="哭泣", command=lambda: self._preview_mood(MoodStage.CRYING))
        menu.add_cascade(label="预览心情", menu=preview)
        size_menu = tk.Menu(menu, tearoff=False, font=("Microsoft YaHei UI", 10))
        size_menu.add_command(label="小（75%）", command=lambda: self.set_pet_scale(0.75))
        size_menu.add_command(label="默认（100%）", command=lambda: self.set_pet_scale(1.0))
        size_menu.add_command(label="大（125%）", command=lambda: self.set_pet_scale(1.25))
        menu.add_cascade(label="桌宠大小", menu=size_menu)
        menu.add_command(label="回到屏幕右下角", command=self.move_home)
        menu.add_separator()
        menu.add_command(label="退出桌宠", command=self.exit)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def set_pet_scale(self, scale: float) -> None:
        scale = max(0.75, min(1.25, float(scale)))
        if abs(scale - self._display_scale) < 0.001:
            return
        old_size = self.window_size
        self._display_scale = scale
        self.window_size = max(1, int(round(self._base_window_size * scale)))
        self.library.resize(
            window_size=self.window_size,
            max_width=max(1, int(round(int(self.settings["sprite_max_width"]) * scale))),
            max_height=max(1, int(round(int(self.settings["sprite_max_height"]) * scale))),
        )
        self.canvas.configure(width=self.window_size, height=self.window_size)
        self.canvas.coords(self.image_item, self.window_size // 2, self.window_size // 2)
        self.root.geometry(f"{self.window_size}x{self.window_size}")
        self._move_to(
            self.window_x + old_size - self.window_size,
            self.window_y + old_size - self.window_size,
        )
        self._start_base_idle()
        self._schedule_next_ambient()

    def _preview_mood(self, stage: MoodStage) -> None:
        if stage == MoodStage.NORMAL:
            animation_id = self._idle_bag.choose(self.library.ids("calm"))
        else:
            animation_id = self._mood_bags[stage].choose(self.library.ids(stage.value))
        self._next_ambient_at = float("inf")
        self._play(
            animation_id,
            loops=2,
            mode="preview",
            on_complete=self._return_to_idle,
        )

    def move_home(self) -> None:
        left, top, right, bottom = self._primary_work_area()
        self._move_to(right - self.window_size - 32, bottom - self.window_size - 28)
        self.state["window_x"] = int(self.window_x)
        self.state["window_y"] = int(self.window_y)
        self._safe_save_state()

    def _save_state(self) -> None:
        self.state["window_x"] = int(self.window_x)
        self.state["window_y"] = int(self.window_y)
        self.state_store.save(self.state)

    def _safe_save_state(self) -> bool:
        try:
            self._save_state()
            return True
        except Exception:
            logging.exception("保存桌宠状态失败")
            return False

    def _periodic_save(self) -> None:
        try:
            self._safe_save_state()
        finally:
            self.root.after(60_000, self._periodic_save)

    def exit(self) -> None:
        self._safe_save_state()
        self._play_token += 1
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def configure_logging() -> None:
    folder = app_data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=folder / "desktop-pet.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )


def show_error(message: str) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, str(message), APP_NAME, 0x10)
    else:
        print(message, file=sys.stderr)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--demo-fast", action="store_true", help="使用秒级心情阈值演示")
    parser.add_argument(
        "--smoke-test",
        type=float,
        default=0,
        metavar="SECONDS",
        help="启动后自动退出，用于打包检查",
    )
    parser.add_argument("--reset-state", action="store_true", help="清除本机桌宠状态")
    parser.add_argument("--qa-window", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args()


def main() -> int:
    enable_dpi_awareness()
    try:
        configure_logging()
    except OSError:
        logging.basicConfig(level=logging.INFO)
    args = parse_args()
    mutex = SingleInstance()
    if not mutex.acquire():
        show_error("小熊桌宠已经在运行啦。")
        return 0
    try:
        if args.reset_state:
            try:
                (app_data_dir() / "state.json").unlink(missing_ok=True)
            except OSError:
                logging.exception("重置状态失败")
        root = tk.Tk()
        DesktopPet(
            root,
            demo_fast=args.demo_fast,
            smoke_seconds=args.smoke_test,
            qa_window=args.qa_window,
        )
        root.mainloop()
        return 0
    except Exception as exc:
        logging.exception("桌宠启动失败")
        show_error(f"桌宠启动失败：\n{exc}\n\n详细记录保存在：\n{app_data_dir() / 'desktop-pet.log'}")
        return 1
    finally:
        mutex.close()


if __name__ == "__main__":
    raise SystemExit(main())
