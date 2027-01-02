"""Leak-proof blind image staging for independent paleographic & source verification.

Copies record images to an isolated directory under shuffled neutral filenames
(`scan_01.png`, `scan_02.jpg`, ...) with embedded metadata stripped (JPEG COM/EXIF/XMP/IPTC,
PNG tEXt/iTXt/zTXt/eXIf/tIME, WebP EXIF/XMP) in pure Python stdlib. Writes the reverse
filename key outside the staged image directory so Phase-1 blind readers never see
hypothesis-leaking filenames, captions, or embedded text chunks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import shutil
import struct
import sys
from typing import Any

from genealogy_harness.config import resolve_archive_root as _resolve_archive_root

SANITIZABLE_IMAGE_EXTS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})
PASSTHROUGH_VISUAL_EXTS: frozenset[str] = frozenset({".pdf", ".tif", ".tiff"})
ALL_VISUAL_EXTS: frozenset[str] = SANITIZABLE_IMAGE_EXTS | PASSTHROUGH_VISUAL_EXTS

_PNG_DROP_CHUNKS: frozenset[bytes] = frozenset({b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME"})
_JPEG_KEEP_APP_MARKERS: frozenset[int] = frozenset({0xE0, 0xE2, 0xEE})  # JFIF, ICC_PROFILE, Adobe


def clean_jpeg(data: bytes) -> bytes:
    """Strip JPEG comments (0xFE) and metadata APPn segments (EXIF/XMP/IPTC), preserving pixel & color data."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ValueError("Invalid JPEG header")
    out = bytearray(data[:2])
    i = 2
    n_len = len(data)
    while i < n_len:
        if data[i] != 0xFF:
            raise ValueError("Corrupt JPEG marker alignment")
        while i < n_len and data[i] == 0xFF:
            i += 1
        if i >= n_len:
            raise ValueError("Truncated JPEG marker")
        marker = data[i]
        i += 1
        if marker == 0xD9:  # EOI
            out += b"\xff\xd9"
            return bytes(out)
        if marker == 0xDA:  # SOS — entropy-coded scan data through EOF
            out += b"\xff\xda" + data[i:]
            return bytes(out)
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            out += bytes((0xFF, marker))
            continue
        if i + 2 > n_len:
            raise ValueError("Truncated JPEG segment length")
        seg_len = struct.unpack(">H", data[i : i + 2])[0]
        if seg_len < 2 or i + seg_len > n_len:
            raise ValueError("Invalid JPEG segment length")
        drop = marker == 0xFE or (0xE0 <= marker <= 0xEF and marker not in _JPEG_KEEP_APP_MARKERS)
        if not drop:
            out += bytes((0xFF, marker)) + data[i : i + seg_len]
        i += seg_len
    raise ValueError("Truncated JPEG stream (missing SOS/EOI)")


def clean_png(data: bytes) -> bytes:
    """Strip PNG text, EXIF, and timestamp chunks (tEXt, iTXt, zTXt, eXIf, tIME)."""
    sig = b"\x89PNG\r\n\x1a\n"
    if len(data) < 8 or data[:8] != sig:
        raise ValueError("Invalid PNG signature")
    out = bytearray(sig)
    i = 8
    n_len = len(data)
    saw_iend = False
    while i + 12 <= n_len:
        chunk_len = struct.unpack(">I", data[i : i + 4])[0]
        chunk_type = data[i + 4 : i + 8]
        end = i + 12 + chunk_len
        if end > n_len:
            raise ValueError("Truncated PNG chunk")
        if chunk_type not in _PNG_DROP_CHUNKS:
            out += data[i:end]
        if chunk_type == b"IEND":
            saw_iend = True
            break
        i = end
    if not saw_iend:
        raise ValueError("Truncated PNG stream (missing IEND)")
    return bytes(out)


def clean_webp(data: bytes) -> bytes:
    """Strip EXIF and XMP RIFF chunks from WebP files and clear VP8X metadata flags."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("Invalid WebP RIFF header")
    body = bytearray()
    i = 12
    n_len = len(data)
    while i + 8 <= n_len:
        fourcc = data[i : i + 4]
        chunk_len = struct.unpack("<I", data[i + 4 : i + 8])[0]
        padded = chunk_len + (chunk_len & 1)
        if i + 8 + chunk_len > n_len:
            raise ValueError("Truncated WebP chunk")
        payload = bytearray(data[i + 8 : i + 8 + chunk_len])
        if fourcc not in (b"EXIF", b"XMP "):
            if fourcc == b"VP8X" and len(payload) >= 1:
                # Bit 3 (0x08) = EXIF present, Bit 2 (0x04) = XMP present
                payload[0] &= ~(0x08 | 0x04)
            body += fourcc + struct.pack("<I", chunk_len) + payload
            if chunk_len & 1:
                body += b"\x00"
        i += 8 + padded
    riff_size = 4 + len(body)
    return b"RIFF" + struct.pack("<I", riff_size) + b"WEBP" + bytes(body)


def sanitize_image_bytes(data: bytes) -> tuple[bytes, str]:
    """Detect JPEG, PNG, or WebP magic bytes, strip metadata, and return (clean_bytes, canonical_ext)."""
    if data[:2] == b"\xff\xd8":
        return clean_jpeg(data), ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return clean_png(data), ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return clean_webp(data), ".webp"
    raise ValueError("Unsupported image format for byte-level metadata stripping (expected JPEG, PNG, or WebP)")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def stage_blind_images(
    pages: list[Path],
    out_dir: Path,
    key_path: Path,
    *,
    root: Path | None = None,
    seed: int | str | None = None,
    overwrite: bool = False,
    allow_passthrough: bool = False,
) -> dict[str, Any]:
    """Stage neutral-named, metadata-stripped copies of `pages` in `out_dir` and write reverse key to `key_path`."""
    out_resolved = Path(out_dir).expanduser().resolve()
    key_resolved = Path(key_path).expanduser().resolve()
    if key_resolved == out_resolved or key_resolved.is_relative_to(out_resolved):
        raise ValueError("Blind key file must live outside the staged reader directory.")
    if not pages:
        raise ValueError("At least one source image is required for blind staging.")

    unique_pages: list[Path] = []
    seen_resolved: set[Path] = set()
    for p in pages:
        rp = Path(p).expanduser().resolve()
        if not rp.is_file():
            raise ValueError(f"Source file does not exist: {p}")
        if rp not in seen_resolved:
            seen_resolved.add(rp)
            unique_pages.append(rp)

    if overwrite:
        if out_resolved.exists():
            shutil.rmtree(out_resolved)
        key_resolved.unlink(missing_ok=True)
    else:
        if key_resolved.exists():
            raise ValueError(f"Key file already exists: {key_resolved}")
        if out_resolved.exists() and any(out_resolved.iterdir()):
            raise ValueError(f"Output directory is not empty: {out_resolved}")

    ordered = list(unique_pages)
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    rng.shuffle(ordered)

    prepared: list[tuple[Path, bytes, str, bool, str]] = []
    for src in ordered:
        raw = src.read_bytes()
        orig_sha = _sha256_bytes(raw)
        try:
            cleaned, ext = sanitize_image_bytes(raw)
            stripped = True
        except ValueError:
            if not allow_passthrough or src.suffix.lower() not in PASSTHROUGH_VISUAL_EXTS:
                raise
            cleaned = raw
            ext = src.suffix.lower()
            stripped = False
        prepared.append((src, cleaned, ext, stripped, orig_sha))

    out_resolved.mkdir(parents=True, exist_ok=True)
    width = max(2, len(str(len(prepared))))
    mapping: dict[str, dict[str, Any]] = {}
    staged_paths: list[str] = []

    root_resolved = Path(root).expanduser().resolve() if root is not None else None
    for idx, (src, cleaned, ext, stripped, orig_sha) in enumerate(prepared, start=1):
        neutral_name = f"scan_{idx:0{width}d}{ext}"
        dest = out_resolved / neutral_name
        dest.write_bytes(cleaned)
        orig_rel = (
            str(src.relative_to(root_resolved))
            if root_resolved is not None and src.is_relative_to(root_resolved)
            else str(src)
        )
        staged_rel = (
            str(dest.relative_to(root_resolved))
            if root_resolved is not None and dest.is_relative_to(root_resolved)
            else str(dest)
        )
        staged_paths.append(staged_rel)
        mapping[neutral_name] = {
            "staged_path": staged_rel,
            "original_path": orig_rel,
            "sha256_original": orig_sha,
            "sha256_staged": _sha256_bytes(cleaned),
            "metadata_stripped": stripped,
        }

    key_payload = {
        "schema_version": 1,
        "out_dir": (
            str(out_resolved.relative_to(root_resolved))
            if root_resolved is not None and out_resolved.is_relative_to(root_resolved)
            else str(out_resolved)
        ),
        "count": len(mapping),
        "items": mapping,
    }
    key_resolved.parent.mkdir(parents=True, exist_ok=True)
    key_resolved.write_text(json.dumps(key_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {
        "out_dir": key_payload["out_dir"],
        "key_path": (
            str(key_resolved.relative_to(root_resolved))
            if root_resolved is not None and key_resolved.is_relative_to(root_resolved)
            else str(key_resolved)
        ),
        "count": len(mapping),
        "staged_paths": staged_paths,
        "items": mapping,
    }


def discover_contribution_visuals(
    root: Path,
    contrib_dir: Path,
    *,
    cited_paths: list[str] | None = None,
    include_passthrough: bool = False,
) -> list[Path]:
    """Collect deduplicated visual files attached to a contribution folder."""
    root_resolved = Path(root).expanduser().resolve()
    contrib_resolved = Path(contrib_dir).expanduser().resolve()
    allowed_exts = ALL_VISUAL_EXTS if include_passthrough else SANITIZABLE_IMAGE_EXTS
    found: list[Path] = []
    seen: set[Path] = set()

    def _maybe_add(candidate: Path) -> None:
        if not candidate.is_file():
            return
        if candidate.suffix.lower() not in allowed_exts:
            return
        rp = candidate.resolve()
        if rp not in seen:
            seen.add(rp)
            found.append(rp)

    for raw in cited_paths or ():
        p = Path(raw)
        if not p.is_absolute():
            p = root_resolved / p
        _maybe_add(p)

    try:
        from genealogy_harness.config import contributions_media_dir as _cmdir

        media_rel = _cmdir(root_resolved)
    except Exception:
        media_rel = "documents/contributions"
    search_dirs = [contrib_resolved, root_resolved / media_rel / contrib_resolved.name]
    legacy_dir = root_resolved / "documents/family-history/contributions" / contrib_resolved.name
    if legacy_dir not in search_dirs:
        search_dirs.append(legacy_dir)
    for base in search_dirs:
        if not base.is_dir():
            continue
        for child in sorted(base.rglob("*")):
            if child.is_file() and not child.name.startswith("."):
                _maybe_add(child)
    return found


def visuals_named_for_blind_reader(contrib_dir: Path, visuals: list[Path]) -> list[Path]:
    """Visuals whose file names appear under the report's `## For the blind reader` heading, or all of them if none do."""
    report = Path(contrib_dir) / "report.md"
    if not report.is_file():
        return visuals
    text = report.read_text(encoding="utf-8", errors="replace")
    section = re.search(r"(?ims)^##+[ \t]+For the blind reader[ \t]*$(.*?)(?=^#|\Z)", text)
    if section is None:
        return visuals
    return [
        path for path in visuals if re.search(rf"(?<![\w.-]){re.escape(path.name)}(?!\w)", section.group(1))
    ] or visuals


def stage_contribution_blind_bundle(
    root: Path,
    contrib_dir: Path,
    *,
    cited_paths: list[str] | None = None,
    stage_base: Path | None = None,
    seed: int | str | None = None,
    allow_passthrough: bool = True,
) -> dict[str, Any] | None:
    """Stage the scans the report lists for the blind reader, or every scan, for `contrib_dir` into `.cache/blind-stage/<run_id>/images/` with an external `key.json`."""
    root_resolved = Path(root).expanduser().resolve()
    contrib_resolved = Path(contrib_dir).expanduser().resolve()
    visuals = discover_contribution_visuals(
        root_resolved,
        contrib_resolved,
        cited_paths=cited_paths,
        include_passthrough=allow_passthrough,
    )
    if not visuals:
        return None
    chosen = visuals_named_for_blind_reader(contrib_resolved, visuals)
    base = (Path(stage_base).expanduser().resolve() if stage_base is not None else (root_resolved / ".cache/blind-stage"))
    bundle_dir = base / contrib_resolved.name
    images_dir = bundle_dir / "images"
    key_path = bundle_dir / "key.json"
    bundle = stage_blind_images(
        chosen,
        images_dir,
        key_path,
        root=root_resolved,
        seed=seed if seed is not None else contrib_resolved.name,
        overwrite=True,
        allow_passthrough=allow_passthrough,
    )
    if len(chosen) < len(visuals):
        # The author picked these scans, so the key names the rest for the comparison step.
        key = json.loads(key_path.read_text(encoding="utf-8"))
        key["not_staged"] = [str(path) for path in visuals if path not in chosen]
        key_path.write_text(json.dumps(key, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return bundle


def render_phase1_blind_prompt(staged_paths: list[str]) -> str:
    """Render a zero-context Phase-1 literal transcription prompt for neutral-named scans."""
    bullets = "\n".join(f"- `{p}`" for p in staged_paths)
    return (
        "# Phase 1 — Blind Literal Source Reading\n\n"
        "Inspect ONLY the neutral-named scan file(s) below. Do NOT search the workspace, "
        "do NOT open any report, provenance, delta, or key file, and do NOT guess identities beyond what is written.\n\n"
        f"{bullets}\n\n"
        "For each scan, write:\n"
        "1. Neutral scan filename and exact page/act/column/row locator visible on the image\n"
        "2. Verbatim original-language transcription (preserving abbreviations, month signs like 7bris/8bris/9bris, "
        "stricken text, margin notes, and uncertain letterforms in brackets)\n"
        "3. Plain-English translation and informant/record-type observations\n"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_stage = sub.add_parser("stage", help="Stage neutral-named, metadata-stripped copies of record scans")
    p_stage.add_argument("pages", nargs="*", type=Path, help="Image paths to stage (or omit when using --contrib-dir)")
    p_stage.add_argument("--contrib-dir", type=Path, default=None, help="Stage all scans attached to a contribution directory")
    p_stage.add_argument("--out", type=Path, default=None, help="Output directory for neutral scans")
    p_stage.add_argument("--key", type=Path, default=None, help="Output JSON key path (must be outside --out)")
    p_stage.add_argument("--seed", default=None, help="Optional deterministic shuffle seed")
    p_stage.add_argument("--overwrite", action="store_true", help="Replace any existing staged directory & key")
    p_stage.add_argument("--allow-passthrough", action="store_true", help="Allow PDF/TIFF copy under neutral names")
    p_stage.add_argument("--json", action="store_true")

    p_rev = sub.add_parser("reveal", help="Display the neutral-to-original filename mapping from a key file")
    p_rev.add_argument("--key", required=True, type=Path, help="Path to key.json")
    p_rev.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "reveal":
        key_data = json.loads(Path(args.key).read_text(encoding="utf-8"))
        if args.json:
            print(json.dumps(key_data, indent=2, ensure_ascii=False))
            return 0
        items = key_data.get("items", {})
        print(f"Blind Stage Key ({len(items)} scan(s)):")
        for neutral, meta in sorted(items.items()):
            stripped = "stripped" if meta.get("metadata_stripped") else "passthrough"
            print(f"  - {neutral} -> {meta.get('original_path')} [{stripped}]")
        return 0

    root = _resolve_archive_root()
    if args.contrib_dir is not None:
        res = stage_contribution_blind_bundle(
            root,
            args.contrib_dir,
            seed=args.seed,
            allow_passthrough=bool(args.allow_passthrough),
        )
        if res is None:
            print(f"No visual scans found for contribution: {args.contrib_dir}")
            return 1
    else:
        if not args.pages or args.out is None or args.key is None:
            raise ValueError("Provide `--out DIR --key KEY.json FILE ...` or `--contrib-dir DIR`.")
        res = stage_blind_images(
            args.pages,
            args.out,
            args.key,
            root=root,
            seed=args.seed,
            overwrite=args.overwrite,
            allow_passthrough=args.allow_passthrough,
        )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"Staged {res['count']} blind scan(s) in {res['out_dir']} "
            f"(key saved outside reader dir at {res['key_path']})"
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
