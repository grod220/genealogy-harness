"""Archival scan ergonomics: frame-sequence auditing, facing-page spreads, and provenance-linked crops.

- `audit-frames` (pure stdlib): scans a folder of downloaded archival scans, parses logical frame
  numbers (ignoring duplicate suffixes like `(1)`/`copy 2`, screenshot timestamps, and long
  FamilySearch image IDs), identifies missing frame gaps, and flags corrupted/HTML-wall files.
- `spread` (optional Pillow): stitches the same horizontal band of two facing pages side-by-side
  with a clear gutter divider and horizontal guide ticks so witnesses/godparents on the right
  page stay aligned with the entry row on the left page.
- `crop` (optional Pillow): validates a normalized `[0..1]` box, cuts a padded evidence crop,
  renders a marked full-page context overview highlighting the exact region, and writes a JSON
  provenance sidecar with SHA-256 hashes and citation locator.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

from genealogy_harness.engine.private_evidence import inspect_artifact

IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".jfif", ".png", ".tif", ".tiff", ".webp", ".bmp", ".gif", ".jp2"})
_COPY_SUFFIX_RE = re.compile(r"(?:\s*\(\d+\)|\s+copy(?:\s+\d+)?|\s*-\s*copy(?:\s+\d+)?)$", re.I)
_TIMESTAMP_STEM_RE = re.compile(
    r"(?:^|[\s_-])(?:19|20)\d{2}[-_.]?(?:0[1-9]|1[0-2])[-_.]?(?:0[1-9]|[12]\d|3[01])"
    r"[\s_T.-]?(?:[01]\d|2[0-3])[:._-]?[0-5]\d[:._-]?[0-5]\d$",
    re.I,
)
_FS_IMAGE_ID_RE = re.compile(r"(?:^|[_-])\d{7,}$")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_frame_number(path: Path) -> int | None:
    """Extract logical frame number from a scan filename while ignoring copy suffixes, timestamps, and FS image IDs."""
    stem = _COPY_SUFFIX_RE.sub("", path.stem).strip()
    if not stem:
        return None
    if _TIMESTAMP_STEM_RE.search(stem):
        return None
    if _FS_IMAGE_ID_RE.search(stem):
        return None
    nums = re.findall(r"\d+", stem)
    if not nums:
        return None
    last = nums[-1]
    if len(last) >= 7:
        return None
    return int(last)


def missing_ranges(numbers: list[int], first: int | None = None, last: int | None = None) -> list[list[int]]:
    """Return inclusive `[start, end]` ranges of missing integer frame numbers."""
    if not numbers:
        return []
    present = set(numbers)
    lo = min(present) if first is None else first
    hi = max(present) if last is None else last
    gaps: list[list[int]] = []
    start: int | None = None
    for n in range(lo, hi + 1):
        if n not in present:
            if start is None:
                start = n
        elif start is not None:
            gaps.append([start, n - 1])
            start = None
    if start is not None:
        gaps.append([start, hi])
    return gaps


def audit_scan_folder(
    directory: Path,
    *,
    first: int | None = None,
    last: int | None = None,
    verify_bytes: bool = True,
) -> dict[str, Any]:
    """Audit a folder of archival scan images for missing frames, duplicates, and corrupt/login-wall files."""
    if not directory.is_dir():
        raise FileNotFoundError(f"Scan directory not found: {directory}")
    files = sorted(
        p for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES and not p.name.startswith(".")
    )
    frame_to_files: dict[int, list[str]] = {}
    unnumbered: list[str] = []
    corrupt_files: list[dict[str, Any]] = []

    for f in files:
        fnum = extract_frame_number(f)
        if fnum is None:
            unnumbered.append(f.name)
        else:
            frame_to_files.setdefault(fnum, []).append(f.name)
        if verify_bytes:
            chk = inspect_artifact(f)
            if not chk["ok"]:
                corrupt_files.append({"file": f.name, "format": chk["format"], "error": chk["error"]})

    nums = sorted(frame_to_files.keys())
    gaps = missing_ranges(nums, first=first, last=last)
    duplicate_frames = {str(k): v for k, v in sorted(frame_to_files.items()) if len(v) > 1}
    return {
        "directory": str(directory),
        "total_files": len(files),
        "numbered_frames": len(nums),
        "min_frame": nums[0] if nums else None,
        "max_frame": nums[-1] if nums else None,
        "missing_ranges": gaps,
        "duplicate_frames": duplicate_frames,
        "unnumbered_files": unnumbered,
        "corrupt_files": corrupt_files,
        "ok": not gaps and not corrupt_files,
    }


def _require_pillow(action: str):
    try:
        from PIL import Image, ImageDraw  # type: ignore[import-not-found]

        return Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError(
            f"Pillow is required for `{action}`. Install it with: `python3 -m pip install Pillow`"
        ) from exc


def build_facing_spread(
    left_path: Path,
    right_path: Path,
    out_path: Path,
    *,
    y_band: tuple[float, float] = (0.0, 1.0),
    guide_lines: int = 8,
    quality: int = 92,
) -> dict[str, Any]:
    """Stitch the same horizontal band of facing left/right register pages side by side with row guides."""
    y0, y1 = y_band
    if not (0.0 <= y0 < y1 <= 1.0):
        raise ValueError(f"Invalid y_band {y_band!r}; expected 0.0 <= y0 < y1 <= 1.0")
    Image, ImageDraw = _require_pillow("scan-tools spread")

    with Image.open(left_path) as im_l, Image.open(right_path) as im_r:
        l_rgb = im_l.convert("RGB")
        r_rgb = im_r.convert("RGB")
        l_crop = l_rgb.crop((0, int(l_rgb.height * y0), l_rgb.width, int(l_rgb.height * y1)))
        r_crop = r_rgb.crop((0, int(r_rgb.height * y0), r_rgb.width, int(r_rgb.height * y1)))

        target_h = max(l_crop.height, r_crop.height)
        if l_crop.height != target_h:
            l_crop = l_crop.resize((max(1, round(l_crop.width * target_h / l_crop.height)), target_h))
        if r_crop.height != target_h:
            r_crop = r_crop.resize((max(1, round(r_crop.width * target_h / r_crop.height)), target_h))

        gutter = 14
        header_h = 28
        canvas = Image.new("RGB", (l_crop.width + gutter + r_crop.width, header_h + target_h), (245, 245, 245))
        canvas.paste(l_crop, (0, header_h))
        canvas.paste(r_crop, (l_crop.width + gutter, header_h))

        draw = ImageDraw.Draw(canvas)
        draw.rectangle([0, 0, canvas.width - 1, header_h - 1], fill=(28, 28, 28))
        draw.text((8, 7), f"LEFT: {left_path.name}", fill=(255, 255, 255))
        draw.text((l_crop.width + gutter + 8, 7), f"RIGHT: {right_path.name}", fill=(255, 255, 255))
        # High-contrast gutter bar + alignment ticks
        gx = l_crop.width
        draw.rectangle([gx, header_h, gx + gutter - 1, canvas.height - 1], fill=(40, 40, 40))
        if guide_lines > 0 and target_h >= 40:
            for idx in range(1, guide_lines):
                gy = header_h + int(target_h * idx / guide_lines)
                draw.line([(gx, gy), (gx + gutter - 1, gy)], fill=(255, 196, 0), width=2)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_path, format="JPEG", quality=quality, optimize=True)
        return {
            "left": str(left_path),
            "right": str(right_path),
            "out": str(out_path),
            "y_band": [y0, y1],
            "width": canvas.width,
            "height": canvas.height,
            "out_sha256": _sha256_file(out_path),
        }


def crop_evidence_with_context(
    image_path: Path,
    box: tuple[float, float, float, float],
    out_dir: Path,
    *,
    margin: float = 0.03,
    label: str = "",
    locator: str = "",
    stem: str | None = None,
    quality: int = 92,
) -> dict[str, Any]:
    """Cut a padded evidence crop AND render a marked full-page context overview with SHA-256 provenance."""
    x0, y0, x1, y1 = box
    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
        raise ValueError(f"Normalized box {box!r} out of bounds; require 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1")
    if margin < 0.0 or margin > 0.25:
        raise ValueError(f"Invalid margin {margin}; expected 0.0..0.25")
    Image, ImageDraw = _require_pillow("scan-tools crop")

    src_sha = _sha256_file(image_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", (stem or image_path.stem)).strip("_") or "evidence"
    crop_path = out_dir / f"{base}.crop.jpg"
    context_path = out_dir / f"{base}.context.jpg"
    meta_path = out_dir / f"{base}.provenance.json"

    px0 = max(0.0, x0 - margin)
    py0 = max(0.0, y0 - margin)
    px1 = min(1.0, x1 + margin)
    py1 = min(1.0, y1 + margin)

    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.width, rgb.height
        crop_px = (int(round(px0 * w)), int(round(py0 * h)), int(round(px1 * w)), int(round(py1 * h)))
        cropped = rgb.crop(crop_px)
        cropped.save(crop_path, format="JPEG", quality=quality, optimize=True)

        # Render full-page overview with red highlight box
        ctx = rgb.copy()
        ctx.thumbnail((1600, 1600))
        cw, ch = ctx.width, ctx.height
        draw = ImageDraw.Draw(ctx)
        rect = [int(round(x0 * cw)), int(round(y0 * ch)), int(round(x1 * cw)), int(round(y1 * ch))]
        draw.rectangle(rect, outline=(220, 38, 38), width=max(2, cw // 300))
        ctx.save(context_path, format="JPEG", quality=86, optimize=True)

    meta = {
        "source_file": str(image_path),
        "source_sha256": src_sha,
        "box": [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)],
        "padded_box": [round(px0, 5), round(py0, 5), round(px1, 5), round(py1, 5)],
        "label": label,
        "locator": locator,
        "crop_file": str(crop_path),
        "crop_sha256": _sha256_file(crop_path),
        "context_file": str(context_path),
        "context_sha256": _sha256_file(context_path),
    }
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return meta


def _parse_floats(raw: str, count: int) -> tuple[float, ...]:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != count:
        raise ValueError(f"Expected {count} comma-separated floats, got {raw!r}")
    return tuple(float(p) for p in parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    af = sub.add_parser("audit-frames", help="Audit scan folder for missing frame numbers, duplicates, and corrupt/HTML files")
    af.add_argument("directory", type=Path)
    af.add_argument("--first", type=int, default=None)
    af.add_argument("--last", type=int, default=None)
    af.add_argument("--skip-byte-check", action="store_true")
    af.add_argument("--json", action="store_true")

    sp = sub.add_parser("spread", help="Stitch horizontal band of facing left/right pages side by side")
    sp.add_argument("left", type=Path)
    sp.add_argument("right", type=Path)
    sp.add_argument("--out", type=Path, required=True)
    sp.add_argument("--y-band", default="0,1", help="Normalized vertical band y0,y1 (default 0,1)")
    sp.add_argument("--guides", type=int, default=8, help="Number of horizontal alignment ticks in the gutter")
    sp.add_argument("--json", action="store_true")

    cp = sub.add_parser("crop", help="Cut evidence crop + marked full-page context overview with SHA-256 provenance")
    cp.add_argument("image", type=Path)
    cp.add_argument("--box", required=True, help="Normalized x0,y0,x1,y1 in [0..1]")
    cp.add_argument("--out-dir", type=Path, required=True)
    cp.add_argument("--margin", type=float, default=0.03)
    cp.add_argument("--label", default="")
    cp.add_argument("--locator", default="")
    cp.add_argument("--stem", default=None)
    cp.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "audit-frames":
        res = audit_scan_folder(args.directory, first=args.first, last=args.last, verify_bytes=not args.skip_byte_check)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"Scan Audit: {res['total_files']} files ({res['numbered_frames']} numbered, "
                f"range={res['min_frame']}..{res['max_frame']}), "
                f"missing_ranges={res['missing_ranges']}, corrupt={len(res['corrupt_files'])}"
            )
            for c in res["corrupt_files"]:
                print(f"  CORRUPT: {c['file']} ({c['format']}) — {c['error']}")
        return 0 if res["ok"] else 1

    if args.command == "spread":
        y0, y1 = _parse_floats(args.y_band, 2)
        res = build_facing_spread(args.left, args.right, args.out, y_band=(y0, y1), guide_lines=args.guides)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Built facing spread -> {res['out']} ({res['width']}x{res['height']})")
        return 0

    box = _parse_floats(args.box, 4)
    res = crop_evidence_with_context(
        args.image,
        (box[0], box[1], box[2], box[3]),
        args.out_dir,
        margin=args.margin,
        label=args.label,
        locator=args.locator,
        stem=args.stem,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"Cropped evidence -> {res['crop_file']} + context {res['context_file']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
