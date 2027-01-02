#!/usr/bin/env python3
"""Bounded image-delivery broker and per-frame evidence ledger (general harness engine).

Enforces mechanical per-job image and byte budgets BEFORE bytes enter model context,
and tracks an explicit per-frame evidence level (`unread`, `unreadable`, `sheet_triage`,
`full_read`) so low-resolution contact-sheet skimming can prioritize reading without
ever being misclassified as exhaustive negative proof or a verified ceiling.

Storage layout (outside worker working trees, gitignored):
  `<archive_root>/.cache/image-broker/<run_id>/`
    - `ledger.json`       (locked frame ledger + budget counters)
    - `store/<frame_id>*` (immutable raw copies registered by scraper scripts)
    - `sheets/`           (labeled high-legibility contact sheets for triage)
    - `delivered/`        (budget-checked frames/crops authorized for model reads)
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
from typing import Any

from genealogy_harness.config import resolve_archive_root
from genealogy_harness.filelock import exclusive_lock

VALID_EVIDENCE_LEVELS = ("unread", "unreadable", "sheet_triage", "crop_read", "full_read")
EVIDENCE_RANK = {
    "unread": 0,
    "unreadable": 1,
    "sheet_triage": 2,
    "crop_read": 3,
    "full_read": 4,
}

DEFAULT_MAX_FULL_IMAGES = 12
DEFAULT_MAX_SHEETS = 8
DEFAULT_MAX_CROPS = 24
DEFAULT_MAX_DELIVERED_BYTES = 35_000_000
BUDGET_EXCEEDED_EXIT_CODE = 3

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _probe_image_dims(path: Path) -> tuple[int | None, int | None]:
    try:
        from PIL import Image  # type: ignore[import-not-found]

        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except Exception:
        pass
    # Fallback 1: macOS sips
    sips_bin = shutil.which("sips")
    if sips_bin:
        try:
            proc = subprocess.run(
                [sips_bin, "-g", "pixelWidth", "-g", "pixelHeight", str(path)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                wm = re.search(r"pixelWidth:\s*(\d+)", proc.stdout)
                hm = re.search(r"pixelHeight:\s*(\d+)", proc.stdout)
                if wm and hm:
                    return int(wm.group(1)), int(hm.group(1))
        except Exception:
            pass
    # Fallback 2: ffprobe
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        try:
            proc = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=width,height",
                    "-of",
                    "csv=p=0:s=x",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0 and "x" in proc.stdout:
                w_s, h_s = proc.stdout.strip().splitlines()[0].split("x", 1)
                return int(w_s), int(h_s)
        except Exception:
            pass
    return None, None


def _render_sheet_pillow(
    batch: list[str],
    frames: dict[str, dict[str, Any]],
    sheet_path: Path,
    *,
    cols: int,
    cell_w: int,
    cell_h: int,
    quality: int,
) -> None:
    from PIL import Image, ImageDraw  # type: ignore[import-not-found]

    label_bar = 32
    grid_rows = math.ceil(len(batch) / max(1, int(cols)))
    canvas = Image.new("RGB", (int(cols) * cell_w, grid_rows * (cell_h + label_bar)), (245, 245, 245))
    draw = ImageDraw.Draw(canvas)
    for idx, fid in enumerate(batch):
        r = idx // int(cols)
        c = idx % int(cols)
        x0 = c * cell_w
        y0 = r * (cell_h + label_bar)
        rec = frames[fid]
        src_img = Path(rec["store_path"])
        with Image.open(src_img) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((cell_w - 8, cell_h - 8))
            canvas.paste(rgb, (x0 + 4, y0 + label_bar + 4))
        draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + label_bar - 1], fill=(25, 25, 25))
        draw.text((x0 + 8, y0 + 8), f"{fid} | {rec['original_name'][:48]}", fill=(255, 255, 255))
    canvas.save(sheet_path, format="JPEG", quality=int(quality), optimize=True)


def _render_sheet_ffmpeg(
    batch: list[str],
    frames: dict[str, dict[str, Any]],
    sheet_path: Path,
    *,
    cols: int,
    cell_w: int,
    cell_h: int,
) -> None:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("Neither Pillow (PIL) nor ffmpeg is available to render contact sheets.")
    # Ensure even tile dimensions for yuvj420p JPEG encoding.
    tw = cell_w - (cell_w % 2)
    th = cell_h - (cell_h % 2)
    n = len(batch)
    grid_cols = max(1, min(int(cols), n))
    grid_rows = math.ceil(n / grid_cols)
    cmd: list[str] = [ffmpeg_bin, "-y", "-loglevel", "error"]
    for fid in batch:
        cmd.extend(["-i", str(frames[fid]["store_path"])])

    if n == 1:
        vf = (
            f"scale={tw}:{th}:force_original_aspect_ratio=decrease,"
            f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=0xF5F5F5"
        )
        cmd.extend(["-vf", vf, "-frames:v", "1", "-q:v", "3", str(sheet_path)])
    else:
        filter_parts: list[str] = []
        layout_parts: list[str] = []
        inputs_tags: list[str] = []
        for idx in range(n):
            filter_parts.append(
                f"[{idx}:v]scale={tw}:{th}:force_original_aspect_ratio=decrease,"
                f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=0xF5F5F5,setsar=1[t{idx}]"
            )
            inputs_tags.append(f"[t{idx}]")
            r = idx // grid_cols
            c = idx % grid_cols
            layout_parts.append(f"{c * tw}_{r * th}")
        total_cells = grid_cols * grid_rows
        for pad_idx in range(n, total_cells):
            filter_parts.append(f"color=c=0xF5F5F5:s={tw}x{th}:d=1,setsar=1[t{pad_idx}]")
            inputs_tags.append(f"[t{pad_idx}]")
            r = pad_idx // grid_cols
            c = pad_idx % grid_cols
            layout_parts.append(f"{c * tw}_{r * th}")
        fc = (
            ";".join(filter_parts)
            + f";{''.join(inputs_tags)}xstack=inputs={total_cells}:layout={'|'.join(layout_parts)}:fill=0xF5F5F5[out]"
        )
        cmd.extend(["-filter_complex", fc, "-map", "[out]", "-frames:v", "1", "-q:v", "3", str(sheet_path)])

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0 or not sheet_path.is_file():
        raise RuntimeError(f"ffmpeg contact sheet failed: {proc.stderr.strip()[:300]}")


def _crop_image(src: Path, out_path: Path, box: tuple[int, int, int, int]) -> None:
    x, y, w, h = (max(0, int(box[0])), max(0, int(box[1])), max(1, int(box[2])), max(1, int(box[3])))
    try:
        from PIL import Image  # type: ignore[import-not-found]

        with Image.open(src) as im:
            rgb = im.convert("RGB")
            cropped = rgb.crop((x, y, min(rgb.width, x + w), min(rgb.height, y + h)))
            cropped.save(out_path, format="JPEG", quality=92)
        return
    except ImportError:
        pass
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("Neither Pillow (PIL) nor ffmpeg is available to crop images.")
    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-vf",
        f"crop=min({w}\\,iw-{x}):min({h}\\,ih-{y}):{x}:{y}",
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"ffmpeg crop failed: {proc.stderr.strip()[:300]}")


def broker_dir(run_id: str, archive_root: Path | str | None = None) -> Path:
    root = resolve_archive_root(archive_root)
    safe_run = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in str(run_id).strip())
    if not safe_run:
        raise ValueError("run_id must be non-empty")
    return root / ".cache" / "image-broker" / safe_run


def ledger_path(run_id: str, archive_root: Path | str | None = None) -> Path:
    return broker_dir(run_id, archive_root) / "ledger.json"


def _load_ledger_unlocked(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Image broker ledger not initialized: {path} (run 'init' or 'register' first)")
    return json.loads(path.read_text(encoding="utf-8"))


def _save_ledger_unlocked(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def init_broker(
    run_id: str,
    *,
    archive_root: Path | str | None = None,
    max_full_images: int = DEFAULT_MAX_FULL_IMAGES,
    max_sheets: int = DEFAULT_MAX_SHEETS,
    max_crops: int = DEFAULT_MAX_CROPS,
    max_delivered_bytes: int = DEFAULT_MAX_DELIVERED_BYTES,
    reset: bool = False,
) -> dict[str, Any]:
    bdir = broker_dir(run_id, archive_root)
    lpath = bdir / "ledger.json"
    bdir.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(bdir / ".lock"):
        if lpath.is_file() and not reset:
            data = _load_ledger_unlocked(lpath)
            data["budget"]["max_full_images"] = max(1, int(max_full_images))
            data["budget"]["max_sheets"] = max(0, int(max_sheets))
            data["budget"]["max_crops"] = max(0, int(max_crops))
            data["budget"]["max_delivered_bytes"] = max(100_000, int(max_delivered_bytes))
            data["updated_utc"] = _utc_now()
            _save_ledger_unlocked(lpath, data)
            return data
        data = {
            "schema_version": 1,
            "run_id": run_id,
            "created_utc": _utc_now(),
            "updated_utc": _utc_now(),
            "budget": {
                "max_full_images": max(1, int(max_full_images)),
                "max_sheets": max(0, int(max_sheets)),
                "max_crops": max(0, int(max_crops)),
                "max_delivered_bytes": max(100_000, int(max_delivered_bytes)),
                "full_images_used": 0,
                "sheets_used": 0,
                "crops_used": 0,
                "delivered_bytes_used": 0,
                "budget_denials": 0,
            },
            "frames": {},
            "sheets": [],
            "deliveries": [],
            "reject_samples": [],
        }
        (bdir / "store").mkdir(parents=True, exist_ok=True)
        (bdir / "sheets").mkdir(parents=True, exist_ok=True)
        (bdir / "delivered").mkdir(parents=True, exist_ok=True)
        _save_ledger_unlocked(lpath, data)
        return data


def _collect_input_images(inputs: list[Path]) -> list[Path]:
    found: list[Path] = []
    for raw in inputs:
        p = Path(raw).expanduser().resolve()
        if p.is_dir():
            for child in sorted(p.iterdir()):
                if child.is_file() and child.suffix.lower() in IMAGE_EXTENSIONS:
                    found.append(child)
        elif p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS:
            found.append(p)
        else:
            raise FileNotFoundError(f"Image input not found or unsupported format: {raw}")
    return found


def register_frames(
    run_id: str,
    inputs: list[Path | str],
    *,
    archive_root: Path | str | None = None,
    max_full_images: int = DEFAULT_MAX_FULL_IMAGES,
    max_sheets: int = DEFAULT_MAX_SHEETS,
    max_crops: int = DEFAULT_MAX_CROPS,
    max_delivered_bytes: int = DEFAULT_MAX_DELIVERED_BYTES,
    move: bool = False,
) -> dict[str, Any]:
    """Copy or move raw candidate scans into the broker store and initialize them as `unread`."""
    bdir = broker_dir(run_id, archive_root)
    lpath = bdir / "ledger.json"
    if not lpath.is_file():
        init_broker(
            run_id,
            archive_root=archive_root,
            max_full_images=max_full_images,
            max_sheets=max_sheets,
            max_crops=max_crops,
            max_delivered_bytes=max_delivered_bytes,
        )
    paths = _collect_input_images([Path(p) for p in inputs])
    with exclusive_lock(bdir / ".lock"):
        data = _load_ledger_unlocked(lpath)
        frames: dict[str, dict[str, Any]] = data["frames"]
        existing_hashes = {v["sha256"]: k for k, v in frames.items() if isinstance(v, dict) and v.get("sha256")}
        added: list[dict[str, Any]] = []
        skipped: list[str] = []
        store_dir = bdir / "store"
        store_dir.mkdir(parents=True, exist_ok=True)

        next_idx = len(frames) + 1
        for src in paths:
            digest = _sha256_file(src)
            if digest in existing_hashes:
                skipped.append(existing_hashes[digest])
                continue
            fid = f"F{next_idx:04d}"
            while fid in frames:
                next_idx += 1
                fid = f"F{next_idx:04d}"
            next_idx += 1
            ext = src.suffix.lower() or ".jpg"
            dst = store_dir / f"{fid}{ext}"
            if move:
                shutil.move(str(src), str(dst))
            else:
                shutil.copy2(src, dst)
            w, h = _probe_image_dims(dst)
            rec = {
                "frame_id": fid,
                "original_name": src.name,
                "store_path": str(dst),
                "bytes": dst.stat().st_size,
                "sha256": digest,
                "width": w,
                "height": h,
                "evidence_level": "unread",
                "registered_utc": _utc_now(),
            }
            frames[fid] = rec
            added.append({"frame_id": fid, "original_name": src.name, "bytes": rec["bytes"], "width": w, "height": h})

        data["updated_utc"] = _utc_now()
        _save_ledger_unlocked(lpath, data)
        return {
            "run_id": run_id,
            "registered": len(added),
            "deduplicated": len(skipped),
            "total_frames": len(frames),
            "frames": added,
        }


def _budget_telemetry(budget: dict[str, Any]) -> dict[str, Any]:
    """Return structured remaining-budget fields + crop-switch advisory (FRIC-429)."""
    full_rem = max(0, int(budget["max_full_images"]) - int(budget["full_images_used"]))
    sheets_rem = max(0, int(budget["max_sheets"]) - int(budget["sheets_used"]))
    crops_rem = max(0, int(budget["max_crops"]) - int(budget["crops_used"]))
    bytes_rem = max(0, int(budget["max_delivered_bytes"]) - int(budget["delivered_bytes_used"]))
    crop_recommended = (full_rem <= 3) or (bytes_rem < 8 * 1024 * 1024)
    out: dict[str, Any] = {
        "full_images_remaining": full_rem,
        "sheets_remaining": sheets_rem,
        "crops_remaining": crops_rem,
        "bytes_remaining": bytes_rem,
        "remaining_mb": round(bytes_rem / (1024 * 1024), 2),
        "crop_recommended": crop_recommended,
    }
    if crop_recommended:
        out["budget_warning"] = (
            f"Low full-image/byte headroom ({full_rem} full imgs, {out['remaining_mb']} MB left); "
            f"prefer `deliver --box x,y,w,h` crops ({crops_rem} crops left) for remaining reads."
        )
    return out


def build_contact_sheets(
    run_id: str,
    *,
    archive_root: Path | str | None = None,
    frame_ids: list[str] | None = None,
    cols: int = 2,
    rows: int = 2,
    tile_width: int = 900,
    max_tile_height: int = 900,
    quality: int = 85,
) -> dict[str, Any]:
    """Pack frames into labeled high-legibility contact sheets, debiting sheet budget first."""
    bdir = broker_dir(run_id, archive_root)
    lpath = bdir / "ledger.json"
    with exclusive_lock(bdir / ".lock"):
        data = _load_ledger_unlocked(lpath)
        budget = data["budget"]
        frames: dict[str, dict[str, Any]] = data["frames"]
        if frame_ids:
            selected = [fid for fid in frame_ids if fid in frames]
            missing = [fid for fid in frame_ids if fid not in frames]
            if missing:
                raise KeyError(f"Unknown frame ID(s): {', '.join(missing)}")
        else:
            selected = [fid for fid, rec in sorted(frames.items()) if rec.get("evidence_level") == "unread"]

        if not selected:
            return {"run_id": run_id, "sheets": [], "note": "no matching unread frames"}

        per_sheet = max(1, int(cols) * int(rows))
        needed_sheets = math.ceil(len(selected) / per_sheet)
        remaining_sheets = int(budget["max_sheets"]) - int(budget["sheets_used"])
        if needed_sheets > remaining_sheets:
            budget["budget_denials"] = int(budget.get("budget_denials", 0)) + 1
            data["updated_utc"] = _utc_now()
            _save_ledger_unlocked(lpath, data)
            raise PermissionError(
                f"BUDGET_EXCEEDED: requested {needed_sheets} sheet(s) for {len(selected)} frame(s), "
                f"only {remaining_sheets}/{budget['max_sheets']} sheet(s) remain in broker budget."
            )

        sheets_dir = bdir / "sheets"
        sheets_dir.mkdir(parents=True, exist_ok=True)
        created: list[dict[str, Any]] = []
        cell_w = max(320, int(tile_width))
        cell_h = max(320, int(max_tile_height))

        for chunk_idx in range(needed_sheets):
            batch = selected[chunk_idx * per_sheet : (chunk_idx + 1) * per_sheet]
            sheet_num = int(budget["sheets_used"]) + 1
            sheet_id = f"S{sheet_num:03d}"
            sheet_path = sheets_dir / f"{sheet_id}.jpg"
            cell_map: list[dict[str, Any]] = []

            for idx, fid in enumerate(batch):
                rec = frames[fid]
                cell_map.append({"cell": idx + 1, "frame_id": fid, "original_name": rec["original_name"]})
                if EVIDENCE_RANK.get(rec.get("evidence_level", "unread"), 0) < EVIDENCE_RANK["sheet_triage"]:
                    rec["evidence_level"] = "sheet_triage"

            try:
                _render_sheet_pillow(
                    batch,
                    frames,
                    sheet_path,
                    cols=int(cols),
                    cell_w=cell_w,
                    cell_h=cell_h,
                    quality=int(quality),
                )
                engine = "pillow"
            except ImportError:
                _render_sheet_ffmpeg(
                    batch,
                    frames,
                    sheet_path,
                    cols=int(cols),
                    cell_w=cell_w,
                    cell_h=cell_h,
                )
                engine = "ffmpeg"

            size_bytes = sheet_path.stat().st_size
            if int(budget["delivered_bytes_used"]) + size_bytes > int(budget["max_delivered_bytes"]):
                sheet_path.unlink(missing_ok=True)
                budget["budget_denials"] = int(budget.get("budget_denials", 0)) + 1
                data["updated_utc"] = _utc_now()
                _save_ledger_unlocked(lpath, data)
                raise PermissionError(
                    f"BUDGET_EXCEEDED: sheet {sheet_id} ({size_bytes} bytes) exceeds remaining byte budget."
                )

            budget["sheets_used"] = sheet_num
            budget["delivered_bytes_used"] = int(budget["delivered_bytes_used"]) + size_bytes
            sheet_rec = {
                "sheet_id": sheet_id,
                "path": str(sheet_path),
                "bytes": size_bytes,
                "engine": engine,
                "cells": cell_map,
                "created_utc": _utc_now(),
            }
            data["sheets"].append(sheet_rec)
            created.append(sheet_rec)

        data["updated_utc"] = _utc_now()
        _save_ledger_unlocked(lpath, data)
        return {
            "run_id": run_id,
            "sheets_created": len(created),
            **_budget_telemetry(budget),
            "sheets": created,
        }


def deliver_frame(
    run_id: str,
    frame_id: str,
    *,
    archive_root: Path | str | None = None,
    box: tuple[int, int, int, int] | None = None,
    context_pad: int = 0,
    mark_unreadable: bool = False,
) -> dict[str, Any]:
    """Mechanically debit job budget BEFORE delivering a full-res frame or crop to the worker."""
    bdir = broker_dir(run_id, archive_root)
    lpath = bdir / "ledger.json"
    with exclusive_lock(bdir / ".lock"):
        data = _load_ledger_unlocked(lpath)
        budget = data["budget"]
        frames: dict[str, dict[str, Any]] = data["frames"]
        if frame_id not in frames:
            raise KeyError(f"Unknown frame_id '{frame_id}' in run '{run_id}'")
        rec = frames[frame_id]

        if mark_unreadable:
            rec["evidence_level"] = "unreadable"
            data["updated_utc"] = _utc_now()
            _save_ledger_unlocked(lpath, data)
            return {"run_id": run_id, "frame_id": frame_id, "evidence_level": "unreadable", "delivered_path": None}

        is_crop = box is not None
        if is_crop:
            if int(budget["crops_used"]) >= int(budget["max_crops"]):
                budget["budget_denials"] = int(budget.get("budget_denials", 0)) + 1
                data["updated_utc"] = _utc_now()
                _save_ledger_unlocked(lpath, data)
                raise PermissionError(
                    f"BUDGET_EXCEEDED: crop cap reached ({budget['crops_used']}/{budget['max_crops']}). "
                    "Stop requesting crops and finish with current evidence."
                )
        else:
            if int(budget["full_images_used"]) >= int(budget["max_full_images"]):
                budget["budget_denials"] = int(budget.get("budget_denials", 0)) + 1
                data["updated_utc"] = _utc_now()
                _save_ledger_unlocked(lpath, data)
                raise PermissionError(
                    f"BUDGET_EXCEEDED: full-image cap reached ({budget['full_images_used']}/{budget['max_full_images']}). "
                    "Stop ingesting raw frames; spawn a fresh micro-reader or stage current findings."
                )

        src = Path(rec["store_path"])
        delivered_dir = bdir / "delivered"
        delivered_dir.mkdir(parents=True, exist_ok=True)
        effective_box: tuple[int, int, int, int] | None = None
        pad = max(0, int(context_pad or 0))
        if is_crop:
            assert box is not None
            rx, ry, rw, rh = (max(0, int(box[0])), max(0, int(box[1])), max(1, int(box[2])), max(1, int(box[3])))
            if pad > 0:
                img_w = int(rec.get("width") or 0)
                img_h = int(rec.get("height") or 0)
                x0 = max(0, rx - pad)
                y0 = max(0, ry - pad)
                x1 = rx + rw + pad
                y1 = ry + rh + pad
                if img_w > 0:
                    x1 = min(img_w, x1)
                if img_h > 0:
                    y1 = min(img_h, y1)
                effective_box = (x0, y0, max(1, x1 - x0), max(1, y1 - y0))
            else:
                effective_box = (rx, ry, rw, rh)
            x, y, w, h = effective_box
            out_name = f"{frame_id}_crop_{x}_{y}_{w}_{h}.jpg"
            out_path = delivered_dir / out_name
            _crop_image(src, out_path, effective_box)
        else:
            out_path = delivered_dir / f"{frame_id}{src.suffix.lower() or '.jpg'}"
            shutil.copy2(src, out_path)

        size_bytes = out_path.stat().st_size
        if int(budget["delivered_bytes_used"]) + size_bytes > int(budget["max_delivered_bytes"]):
            out_path.unlink(missing_ok=True)
            budget["budget_denials"] = int(budget.get("budget_denials", 0)) + 1
            data["updated_utc"] = _utc_now()
            _save_ledger_unlocked(lpath, data)
            raise PermissionError(
                f"BUDGET_EXCEEDED: delivering {frame_id} ({size_bytes} bytes) exceeds byte cap "
                f"({budget['delivered_bytes_used']}/{budget['max_delivered_bytes']})."
            )

        if is_crop:
            budget["crops_used"] = int(budget["crops_used"]) + 1
            if rec.get("evidence_level") not in {"full_read", "unreadable"}:
                rec["evidence_level"] = "crop_read"
        else:
            budget["full_images_used"] = int(budget["full_images_used"]) + 1
            if rec.get("evidence_level") != "unreadable":
                rec["evidence_level"] = "full_read"
        budget["delivered_bytes_used"] = int(budget["delivered_bytes_used"]) + size_bytes

        delivery_rec = {
            "frame_id": frame_id,
            "kind": "crop" if is_crop else "full",
            "box": list(effective_box) if effective_box is not None else None,
            "requested_box": list(box) if box is not None else None,
            "context_pad": pad if is_crop else 0,
            "path": str(out_path),
            "bytes": size_bytes,
            "delivered_utc": _utc_now(),
        }
        data["deliveries"].append(delivery_rec)
        data["updated_utc"] = _utc_now()
        _save_ledger_unlocked(lpath, data)
        out_res: dict[str, Any] = {
            "run_id": run_id,
            "frame_id": frame_id,
            "evidence_level": str(rec.get("evidence_level") or ("crop_read" if is_crop else "full_read")),
            "delivered_path": str(out_path),
            "bytes": size_bytes,
            **_budget_telemetry(budget),
        }
        if is_crop and effective_box is not None:
            out_res["effective_box"] = list(effective_box)
            out_res["context_pad"] = pad
        return out_res


def sample_rejects(
    run_id: str,
    *,
    archive_root: Path | str | None = None,
    count: int = 2,
    seed: int | None = None,
) -> dict[str, Any]:
    """Select `sheet_triage`-only rejected frames for full-resolution recall canary verification."""
    bdir = broker_dir(run_id, archive_root)
    lpath = bdir / "ledger.json"
    with exclusive_lock(bdir / ".lock"):
        data = _load_ledger_unlocked(lpath)
        triage_only = [
            fid for fid, rec in sorted(data["frames"].items())
            if rec.get("evidence_level") == "sheet_triage"
        ]
        rng = random.Random(seed)
        chosen = rng.sample(triage_only, min(max(0, int(count)), len(triage_only)))
        sample_rec = {
            "sampled_utc": _utc_now(),
            "pool_size": len(triage_only),
            "frame_ids": chosen,
        }
        data.setdefault("reject_samples", []).append(sample_rec)
        data["updated_utc"] = _utc_now()
        _save_ledger_unlocked(lpath, data)
        return {"run_id": run_id, **sample_rec}


def broker_status(run_id: str, *, archive_root: Path | str | None = None) -> dict[str, Any]:
    lpath = ledger_path(run_id, archive_root)
    data = _load_ledger_unlocked(lpath)
    counts = {lvl: 0 for lvl in VALID_EVIDENCE_LEVELS}
    for rec in data["frames"].values():
        lvl = str(rec.get("evidence_level") or "unread")
        counts[lvl] = counts.get(lvl, 0) + 1
    return {
        "run_id": run_id,
        "ledger_path": str(lpath),
        "total_frames": len(data["frames"]),
        "evidence_levels": counts,
        "budget": data["budget"],
        "remaining": _budget_telemetry(data["budget"]),
        "sheets_count": len(data.get("sheets") or []),
        "deliveries_count": len(data.get("deliveries") or []),
        "reject_samples_count": len(data.get("reject_samples") or []),
    }


def _parse_box(raw: str | None) -> tuple[int, int, int, int] | None:
    if not raw:
        return None
    parts = [int(x.strip()) for x in raw.split(",")]
    if len(parts) != 4:
        raise ValueError("--box must be 'x,y,w,h'")
    return (parts[0], parts[1], parts[2], parts[3])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", default=None, help="Archive root override")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize a bounded image-broker job ledger")
    p_init.add_argument("--run-id", required=True)
    p_init.add_argument("--max-full", type=int, default=DEFAULT_MAX_FULL_IMAGES)
    p_init.add_argument("--max-sheets", type=int, default=DEFAULT_MAX_SHEETS)
    p_init.add_argument("--max-crops", type=int, default=DEFAULT_MAX_CROPS)
    p_init.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_DELIVERED_BYTES)
    p_init.add_argument("--reset", action="store_true")

    p_reg = sub.add_parser("register", help="Register raw images/folders into broker store as unread")
    p_reg.add_argument("--run-id", required=True)
    p_reg.add_argument("--max-full", type=int, default=DEFAULT_MAX_FULL_IMAGES)
    p_reg.add_argument("--max-sheets", type=int, default=DEFAULT_MAX_SHEETS)
    p_reg.add_argument("--max-crops", type=int, default=DEFAULT_MAX_CROPS)
    p_reg.add_argument("--move", action="store_true", help="Move files out of staging dir into broker store")
    p_reg.add_argument("inputs", nargs="+")

    p_sh = sub.add_parser("sheet", help="Render labeled contact sheets (debits sheet budget)")
    p_sh.add_argument("--run-id", required=True)
    p_sh.add_argument("--frames", default="", help="Comma-separated frame IDs (default: all unread)")
    p_sh.add_argument("--cols", type=int, default=2)
    p_sh.add_argument("--rows", type=int, default=2)
    p_sh.add_argument("--tile-width", type=int, default=900)
    p_sh.add_argument("--max-tile-height", type=int, default=900)

    p_del = sub.add_parser("deliver", help="Deliver a full-res frame or crop (debits job budget first)")
    p_del.add_argument("--run-id", required=True)
    p_del.add_argument("--frame", required=True)
    p_del.add_argument("--box", default=None, help="Optional crop box 'x,y,w,h'")
    p_del.add_argument("--context-pad", type=int, default=0,
                       help="Expand --box by N pixels on each side to preserve adjacent rows/column headers for paleography")
    p_del.add_argument("--mark-unreadable", action="store_true")

    p_sr = sub.add_parser("sample-rejects", help="Sample sheet_triage-only rejected frames for recall auditing")
    p_sr.add_argument("--run-id", required=True)
    p_sr.add_argument("--count", type=int, default=2)
    p_sr.add_argument("--seed", type=int, default=None)

    p_st = sub.add_parser("status", help="Inspect remaining broker budget and per-frame evidence ledger")
    p_st.add_argument("--run-id", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            out = init_broker(
                args.run_id,
                archive_root=args.archive,
                max_full_images=args.max_full,
                max_sheets=args.max_sheets,
                max_crops=args.max_crops,
                max_delivered_bytes=args.max_bytes,
                reset=args.reset,
            )
        elif args.command == "register":
            out = register_frames(
                args.run_id,
                args.inputs,
                archive_root=args.archive,
                max_full_images=args.max_full,
                max_sheets=args.max_sheets,
                max_crops=args.max_crops,
                move=args.move,
            )
        elif args.command == "sheet":
            fids = [x.strip() for x in args.frames.split(",") if x.strip()] or None
            out = build_contact_sheets(
                args.run_id,
                archive_root=args.archive,
                frame_ids=fids,
                cols=args.cols,
                rows=args.rows,
                tile_width=args.tile_width,
                max_tile_height=args.max_tile_height,
            )
        elif args.command == "deliver":
            out = deliver_frame(
                args.run_id,
                args.frame,
                archive_root=args.archive,
                box=_parse_box(args.box),
                context_pad=args.context_pad,
                mark_unreadable=args.mark_unreadable,
            )
        elif args.command == "sample-rejects":
            out = sample_rejects(args.run_id, archive_root=args.archive, count=args.count, seed=args.seed)
        elif args.command == "status":
            out = broker_status(args.run_id, archive_root=args.archive)
        else:
            return 2
    except PermissionError as exc:
        print(json.dumps({"error": "BUDGET_EXCEEDED", "detail": str(exc)}, indent=2), file=sys.stderr)
        return BUDGET_EXCEEDED_EXIT_CODE
    except (FileNotFoundError, KeyError, ValueError) as exc:
        print(json.dumps({"error": type(exc).__name__, "detail": str(exc)}, indent=2), file=sys.stderr)
        return 2

    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
