from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent
MANIFEST = json.loads((ROOT / "assets.json").read_text(encoding="utf-8"))
QA_DIR = ROOT / "qa"
QA_DIR.mkdir(parents=True, exist_ok=True)
CHROMA_RGB = (0, 255, 1)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def visible_bbox(frames: list[Image.Image]) -> tuple[int, int, int, int]:
    union = None
    for frame in frames:
        bbox = frame.getchannel("A").getbbox()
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
        raise ValueError("动画没有可见像素")
    return union


def main() -> None:
    entries = []
    errors = []
    category_counts: dict[str, int] = {}
    thumbs = []
    for item in MANIFEST["animations"]:
        path = ROOT / item["file"]
        category_counts[item["category"]] = category_counts.get(item["category"], 0) + 1
        if not path.is_file():
            errors.append(f"missing: {item['file']}")
            continue
        frames = []
        durations = []
        has_chroma = False
        transparent_every_frame = True
        nonempty_every_frame = True
        with Image.open(path) as image:
            loop = int(image.info.get("loop", 0))
            for index in range(getattr(image, "n_frames", 1)):
                image.seek(index)
                frame = image.convert("RGBA").copy()
                frames.append(frame)
                durations.append(int(image.info.get("duration", 100) or 100))
                alpha = frame.getchannel("A")
                transparent_every_frame &= alpha.getextrema()[0] == 0
                nonempty_every_frame &= alpha.getbbox() is not None
                colors = frame.getcolors(maxcolors=frame.width * frame.height) or []
                if any(
                    visible and (red, green, blue) == CHROMA_RGB
                    for _, (red, green, blue, visible) in colors
                ):
                    has_chroma = True
        bbox = visible_bbox(frames)
        entry = {
            "id": item["id"],
            "name": item["name"],
            "category": item["category"],
            "file": item["file"],
            "size": list(frames[0].size),
            "frames": len(frames),
            "durations_ms": sorted(set(durations)),
            "loop": loop,
            "transparent_every_frame": bool(transparent_every_frame),
            "nonempty_every_frame": bool(nonempty_every_frame),
            "visible_bbox": list(bbox),
            "chroma_key_absent": not has_chroma,
            "sha256": sha256(path),
        }
        entries.append(entry)
        if len(frames) < 2:
            errors.append(f"not animated: {item['id']}")
        if not transparent_every_frame:
            errors.append(f"missing transparency: {item['id']}")
        if not nonempty_every_frame:
            errors.append(f"empty frame: {item['id']}")
        if has_chroma:
            errors.append(f"chroma key collision: {item['id']}")
        preview = frames[0].crop(bbox)
        preview.thumbnail((170, 150), Image.Resampling.LANCZOS)
        thumbs.append((item, preview))

    run_hashes = {
        entry["id"]: entry["sha256"]
        for entry in entries
        if entry["category"] == "run"
    }
    if len(set(run_hashes.values())) != len(run_hashes):
        errors.append("left and right running animations are identical")
    initial_happy = sum(
        1
        for item in MANIFEST["animations"]
        if item["category"] == "happy" and int(item.get("min_bond", 0)) <= 0
    )
    if initial_happy < 2:
        errors.append("fewer than two initial happy animations")

    font_path = Path(r"C:\Windows\Fonts\msyh.ttc")
    font = ImageFont.truetype(str(font_path), 15) if font_path.exists() else ImageFont.load_default()
    columns = 5
    tile_w, tile_h = 190, 195
    rows = (len(thumbs) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * tile_w, rows * tile_h), "white")
    draw = ImageDraw.Draw(sheet)
    for index, (item, preview) in enumerate(thumbs):
        x = (index % columns) * tile_w
        y = (index // columns) * tile_h
        checker = Image.new("RGB", (tile_w, 155), (225, 228, 232))
        checker_draw = ImageDraw.Draw(checker)
        for yy in range(0, 155, 16):
            for xx in range(0, tile_w, 16):
                if (xx // 16 + yy // 16) % 2:
                    checker_draw.rectangle((xx, yy, xx + 15, yy + 15), fill=(194, 199, 205))
        rgba = Image.new("RGBA", (tile_w, 155), (0, 0, 0, 0))
        rgba.alpha_composite(preview, ((tile_w - preview.width) // 2, 155 - preview.height))
        checker.paste(rgba.convert("RGB"), (0, 0), rgba.getchannel("A"))
        sheet.paste(checker, (x, y))
        draw.text((x + 4, y + 159), f"{item['name']} · {item['category']}", fill="black", font=font)
        draw.text((x + 4, y + 177), item["id"], fill=(90, 90, 90), font=font)
    sheet.save(QA_DIR / "全部桌宠动作分类总览.png")

    report = {
        "status": "passed" if not errors else "failed",
        "asset_total": len(entries),
        "category_counts": category_counts,
        "initial_happy_total": initial_happy,
        "run_directions_distinct": len(set(run_hashes.values())) == len(run_hashes),
        "all_animated": all(entry["frames"] >= 2 for entry in entries),
        "all_frames_transparent": all(entry["transparent_every_frame"] for entry in entries),
        "all_frames_nonempty": all(entry["nonempty_every_frame"] for entry in entries),
        "chroma_key_absent": all(entry["chroma_key_absent"] for entry in entries),
        "errors": errors,
        "assets": entries,
    }
    (QA_DIR / "素材检查.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({key: report[key] for key in ("status", "asset_total", "category_counts", "errors")}, ensure_ascii=False))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
