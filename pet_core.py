from __future__ import annotations

import json
import math
import os
import random
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Iterable, Sequence, TypeVar


SCHEMA_VERSION = 1
T = TypeVar("T")


class MoodStage(str, Enum):
    NORMAL = "normal"
    LONELY = "lonely"
    ANGRY = "angry"
    CRYING = "crying"


MOOD_LABELS = {
    MoodStage.NORMAL: "平和",
    MoodStage.LONELY: "有点委屈",
    MoodStage.ANGRY: "生气了",
    MoodStage.CRYING: "正在想你",
}


@dataclass(frozen=True)
class MoodThresholds:
    lonely_seconds: float = 30 * 60
    angry_seconds: float = 2 * 60 * 60
    crying_seconds: float = 6 * 60 * 60

    def validate(self) -> None:
        values = (self.lonely_seconds, self.angry_seconds, self.crying_seconds)
        if values[0] < 0 or not (values[0] < values[1] < values[2]):
            raise ValueError("心情阈值必须递增，且不能小于 0")


def mood_stage_for_elapsed(
    elapsed_seconds: float,
    thresholds: MoodThresholds | None = None,
) -> MoodStage:
    thresholds = thresholds or MoodThresholds()
    thresholds.validate()
    elapsed = max(0.0, float(elapsed_seconds))
    if elapsed >= thresholds.crying_seconds:
        return MoodStage.CRYING
    if elapsed >= thresholds.angry_seconds:
        return MoodStage.ANGRY
    if elapsed >= thresholds.lonely_seconds:
        return MoodStage.LONELY
    return MoodStage.NORMAL


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def parse_utc(value: str) -> datetime:
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def elapsed_since(last_interaction_utc: str, now: datetime | None = None) -> float:
    current = (now or utc_now()).astimezone(timezone.utc)
    try:
        previous = parse_utc(last_interaction_utc)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, (current - previous).total_seconds())


def increase_bond(value: int, amount: int = 4) -> int:
    return max(0, min(100, int(value) + max(0, int(amount))))


def gesture_kind(
    dx: float,
    dy: float,
    held_seconds: float,
    *,
    movement_threshold: float = 8.0,
    click_max_seconds: float = 0.5,
) -> str:
    distance = math.hypot(float(dx), float(dy))
    if distance >= float(movement_threshold):
        return "drag"
    if float(held_seconds) <= float(click_max_seconds):
        return "click"
    return "hold"


def normal_ambient_category(random_value: float, morph_probability: float) -> str:
    """Choose the normal-stage transient category from a deterministic roll."""
    probability = float(morph_probability)
    if not 0.0 <= probability <= 1.0:
        raise ValueError("morph_probability must be between 0 and 1")
    return "ambient" if float(random_value) < probability else "calm"


class ShuffleBag:
    """Random selection without adjacent repeats, including bag boundaries."""

    def __init__(self, *, rng: random.Random | None = None, last: str | None = None):
        self._rng = rng or random.Random()
        self._last = last
        self._universe: tuple[str, ...] = ()
        self._bag: list[str] = []

    @property
    def last(self) -> str | None:
        return self._last

    def choose(self, values: Sequence[str] | Iterable[str]) -> str:
        unique = tuple(dict.fromkeys(str(value) for value in values))
        if not unique:
            raise ValueError("洗牌袋至少需要一个选项")
        if len(unique) == 1:
            self._universe = unique
            self._bag = []
            self._last = unique[0]
            return unique[0]
        if set(unique) != set(self._universe) or not self._bag:
            self._universe = unique
            self._bag = list(unique)
            self._rng.shuffle(self._bag)
            if self._last is not None and self._bag[-1] == self._last:
                swap_index = next(
                    index for index, item in enumerate(self._bag) if item != self._last
                )
                self._bag[swap_index], self._bag[-1] = (
                    self._bag[-1],
                    self._bag[swap_index],
                )
        selected = self._bag.pop()
        if selected == self._last:
            replacement = next(item for item in unique if item != self._last)
            if replacement in self._bag:
                self._bag.remove(replacement)
            self._bag.append(selected)
            selected = replacement
        self._last = selected
        return selected


def default_state(*, now_iso: str | None = None, initial_bond: int = 20) -> dict[str, object]:
    return {
        "schema_version": SCHEMA_VERSION,
        "bond": max(0, min(100, int(initial_bond))),
        "last_interaction_utc": now_iso or utc_now_iso(),
        "last_happy_id": None,
        "last_base_idle_id": None,
        "last_idle_id": None,
        "window_x": None,
        "window_y": None,
    }


class StateStore:
    def __init__(self, path: Path, *, initial_bond: int = 20):
        self.path = Path(path)
        self.initial_bond = int(initial_bond)

    def _sanitize(self, payload: object) -> dict[str, object]:
        if not isinstance(payload, dict):
            raise ValueError("状态内容不是对象")
        state = default_state(initial_bond=self.initial_bond)
        state.update(payload)
        state["schema_version"] = SCHEMA_VERSION
        state["bond"] = max(0, min(100, int(state.get("bond", self.initial_bond))))
        parse_utc(str(state["last_interaction_utc"]))
        for key in ("last_happy_id", "last_base_idle_id", "last_idle_id"):
            value = state.get(key)
            state[key] = None if value is None else str(value)
        for key in ("window_x", "window_y"):
            value = state.get(key)
            state[key] = None if value is None else int(value)
        return state

    def load(self) -> dict[str, object]:
        if not self.path.exists():
            return default_state(initial_bond=self.initial_bond)
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            return self._sanitize(payload)
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            suffix = utc_now().strftime("%Y%m%d-%H%M%S")
            broken = self.path.with_name(f"{self.path.stem}.broken-{suffix}{self.path.suffix}")
            try:
                self.path.replace(broken)
            except OSError:
                pass
            return default_state(initial_bond=self.initial_bond)

    def save(self, state: dict[str, object]) -> None:
        clean = self._sanitize(state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(clean, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)
