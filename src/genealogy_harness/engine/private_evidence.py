"""Inventory, verify and attach private evidence to a research checkout."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
from unicodedata import normalize
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from uuid import uuid4


from genealogy_harness.config import (
    contributions_media_dir as _contributions_media_dir,
    load_archive_config as _load_archive_config,
    resolve_archive_root as _resolve_archive_root,
)
from genealogy_harness.filelock import lock_exclusive as _lock_exclusive, unlock as _unlock
ROOT = _resolve_archive_root()
MANIFEST = ROOT / "project/private-evidence-manifest.json"
DEFAULT_MIN_FREE_BYTES = 256 * 1024 * 1024  # 256 MiB safety margin before raster/TIFF writes
DEFAULT_WARN_FREE_BYTES = 512 * 1024 * 1024  # 512 MiB low-space warning threshold
EVIDENCE_DIRECTORIES = {"documents", "dna", "archive"}
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"})
VISUAL_EXTENSIONS = IMAGE_EXTENSIONS | frozenset({".pdf", ".tif", ".tiff", ".jp2"})
# Contribution run IDs: claim IDs are lowercase, but batch/auto-wave job IDs embed camelCase person IDs
# (e.g. `codex-w6-cli-1-samplePersonAlpha`). Accept both; still forbid paths, dots and spaces.
RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]+")


def _build_portrait_genre_re() -> re.Pattern[str]:
    base_parts = [
        r"yearbook", r"bench", r"bar[_-]of", r"directory", r"atlas", r"naturaliz",
        r"declar", r"petit", r"passport", r"memorial", r"biograph", r"county[_-]hist",
        r"stories[_-]chapter", r"album", r"senior[_-]class",
    ]
    try:
        extra = (_load_archive_config(ROOT).get("evidence") or {}).get("portrait_genre_patterns") or []
        base_parts.extend(str(p) for p in extra if str(p).strip())
    except Exception:
        pass
    return re.compile("(?:" + "|".join(base_parts) + ")", re.I)


PORTRAIT_GENRE_PDF_RE = _build_portrait_genre_re()
SCRATCH_SUBDIRS = frozenset({"screen", "crops", "rgb"})
CACHE_SUBDIRS = frozenset({
    ".cache",
    ".swift-cache",
    "swift-cache",
    "ModuleCache.noindex",
    "__pycache__",
})
IN_FLIGHT_TEMP_SUFFIXES = frozenset({".crdownload", ".part"})
COMPILER_CACHE_SUFFIXES = frozenset({".pcm", ".swiftmodule", ".swiftdoc", ".swiftsourceinfo", ".dia"})

_JPEG_SOF_MARKERS = frozenset({
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
})
_JPEG_STANDALONE_MARKERS = frozenset({0x00, 0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9})


def _parse_jpeg(data: bytes) -> tuple[int, int, bool, str | None]:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return 0, 0, False, "Invalid JPEG SOI header"
    pos = 2
    width = height = 0
    saw_eoi = False
    n = len(data)
    while pos < n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            saw_eoi = True
            break
        if marker in _JPEG_STANDALONE_MARKERS:
            continue
        if marker == 0xDA:  # Start of Scan; EOI follows entropy-coded stream
            if data.rfind(b"\xff\xd9", pos) != -1:
                saw_eoi = True
            break
        if pos + 2 > n:
            return width, height, False, "Truncated JPEG segment length"
        seg_len = struct.unpack(">H", data[pos:pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            return width, height, False, "Truncated JPEG segment payload"
        if marker in _JPEG_SOF_MARKERS and seg_len >= 7:
            height, width = struct.unpack(">HH", data[pos + 3:pos + 7])
        pos += seg_len
    if not saw_eoi and data.rfind(b"\xff\xd9", 2) != -1:
        saw_eoi = True
    if width <= 0 or height <= 0:
        return width, height, saw_eoi, "Missing or zero JPEG dimensions"
    if not saw_eoi:
        return width, height, False, "Truncated JPEG (missing EOI 0xFFD9 trailer)"
    return width, height, True, None


def _parse_png(data: bytes) -> tuple[int, int, bool, str | None]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return 0, 0, False, "Invalid PNG signature or IHDR header"
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        return width, height, False, "Zero PNG dimensions"
    pos = 8
    n = len(data)
    saw_iend = False
    while pos + 12 <= n:
        chunk_len = struct.unpack(">I", data[pos:pos + 4])[0]
        chunk_type = data[pos + 4:pos + 8]
        chunk_end = pos + 12 + chunk_len
        if chunk_end > n:
            return width, height, False, "Truncated PNG chunk"
        if chunk_type == b"IEND":
            saw_iend = True
            break
        pos = chunk_end
    if not saw_iend:
        return width, height, False, "Truncated PNG (missing IEND trailer)"
    return width, height, True, None


def _parse_gif(data: bytes) -> tuple[int, int, bool, str | None]:
    if len(data) < 10 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return 0, 0, False, "Invalid GIF header"
    width, height = struct.unpack("<HH", data[6:10])
    if width <= 0 or height <= 0:
        return width, height, False, "Zero GIF dimensions"
    complete = data.rstrip(b"\x00").endswith(b";")
    if not complete:
        return width, height, False, "Truncated GIF (missing ';' trailer)"
    return width, height, True, None


def _parse_webp(data: bytes) -> tuple[int, int, bool, str | None]:
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return 0, 0, False, "Invalid WebP RIFF header"
    riff_size = struct.unpack("<I", data[4:8])[0]
    complete = len(data) >= riff_size + 8
    tag = data[12:16]
    width = height = 0
    if tag == b"VP8X" and len(data) >= 30:
        width = 1 + (data[24] | (data[25] << 8) | (data[26] << 16))
        height = 1 + (data[27] | (data[28] << 8) | (data[29] << 16))
    elif tag == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        bits = struct.unpack("<I", data[21:25])[0]
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
    elif tag == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
        w_raw, h_raw = struct.unpack("<HH", data[26:30])
        width = w_raw & 0x3FFF
        height = h_raw & 0x3FFF
    else:
        return 0, 0, complete, f"Unsupported or malformed WebP chunk {tag!r}"
    if width <= 0 or height <= 0:
        return width, height, complete, "Zero WebP dimensions"
    if not complete:
        return width, height, False, f"Truncated WebP (expected >= {riff_size + 8} bytes, got {len(data)})"
    return width, height, True, None


_AVIF_CODEC_BRANDS = frozenset({b"avif", b"avis"})
_NON_AVIF_HEIF_BRANDS = frozenset({b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis"})


def _is_avif_header(data: bytes) -> bool:
    """Return True if data starts with an ISO-BMFF ftyp box identifying AVIF (avif/avis/mif1)."""
    if len(data) < 12 or data[4:8] != b"ftyp":
        return False
    raw_size = struct.unpack(">I", data[0:4])[0]
    if raw_size == 1:
        if len(data) < 20:
            return False
        ftyp_end = struct.unpack(">Q", data[8:16])[0]
        payload_start = 16
    else:
        ftyp_end = len(data) if raw_size == 0 else raw_size
        payload_start = 8
    if len(data) < payload_start + 4:
        return False
    major = data[payload_start:payload_start + 4]
    if major in _AVIF_CODEC_BRANDS:
        return True
    compat_end = min(len(data), ftyp_end)
    compat = {
        data[i:i + 4]
        for i in range(payload_start + 8, compat_end - 3, 4)
    }
    if compat & _AVIF_CODEC_BRANDS:
        return True
    if major == b"mif1" and not (compat & _NON_AVIF_HEIF_BRANDS):
        return True
    return False


def _iter_isobmff_boxes(data: bytes, start: int, end: int):
    """Yield (box_type, payload_start, box_end, error) for sequential ISO-BMFF boxes."""
    pos = start
    while pos < end:
        if end - pos < 8:
            yield b"", pos, end, f"Truncated AVIF box header at offset {pos}"
            return
        size, box_type = struct.unpack(">I4s", data[pos:pos + 8])
        hdr_len = 8
        if size == 1:
            if end - pos < 16:
                yield box_type, pos + 8, end, f"Truncated AVIF extended box {box_type!r} at offset {pos}"
                return
            size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
            hdr_len = 16
        if size == 0:
            box_end = end
        else:
            if size < hdr_len:
                yield box_type, pos + hdr_len, end, f"Malformed AVIF box {box_type!r} (size {size} < {hdr_len})"
                return
            box_end = pos + size
        if box_end > end:
            yield box_type, pos + hdr_len, box_end, (
                f"Truncated AVIF box {box_type!r} (expected >= {box_end} bytes, got {end})"
            )
            return
        yield box_type, pos + hdr_len, box_end, None
        pos = box_end


def _extract_avif_meta_dims(data: bytes, start: int, end: int) -> tuple[int, int, bool]:
    """Extract max (width, height) from meta -> iprp -> ipco -> ispe and detect meta/idat."""
    if end - start < 4:
        return 0, 0, False
    width = height = 0
    saw_idat = False
    for m_type, m_start, m_end, m_err in _iter_isobmff_boxes(data, start + 4, end):
        if m_err:
            break
        if m_type == b"idat":
            saw_idat = True
        elif m_type == b"iprp":
            for p_type, p_start, p_end, p_err in _iter_isobmff_boxes(data, m_start, m_end):
                if p_err:
                    break
                if p_type == b"ipco":
                    for c_type, c_start, c_end, c_err in _iter_isobmff_boxes(data, p_start, p_end):
                        if c_err:
                            break
                        if c_type == b"ispe" and c_end - c_start >= 12:
                            w, h = struct.unpack(">II", data[c_start + 4:c_start + 12])
                            if w > 0 and h > 0 and w * h > width * height:
                                width, height = w, h
    return width, height, saw_idat


def _extract_avif_moov_dims(data: bytes, start: int, end: int) -> tuple[int, int]:
    """Fallback dimension extraction from moov -> trak -> mdia -> minf -> stbl -> stsd -> av01."""
    width = height = 0
    for t_type, t_start, t_end, t_err in _iter_isobmff_boxes(data, start, end):
        if t_err or t_type != b"trak":
            continue
        for md_type, md_start, md_end, md_err in _iter_isobmff_boxes(data, t_start, t_end):
            if md_err or md_type != b"mdia":
                continue
            for mi_type, mi_start, mi_end, mi_err in _iter_isobmff_boxes(data, md_start, md_end):
                if mi_err or mi_type != b"minf":
                    continue
                for sb_type, sb_start, sb_end, sb_err in _iter_isobmff_boxes(data, mi_start, mi_end):
                    if sb_err or sb_type != b"stbl":
                        continue
                    for st_type, st_start, st_end, st_err in _iter_isobmff_boxes(data, sb_start, sb_end):
                        if st_err or st_type != b"stsd" or st_end - st_start < 8:
                            continue
                        for e_type, e_start, e_end, e_err in _iter_isobmff_boxes(data, st_start + 8, st_end):
                            if e_err:
                                break
                            if e_type == b"av01" and e_end - e_start >= 28:
                                w, h = struct.unpack(">HH", data[e_start + 24:e_start + 28])
                                if w > 0 and h > 0 and w * h > width * height:
                                    width, height = w, h
    return width, height


def _parse_avif(data: bytes) -> tuple[int, int, bool, str | None]:
    if not _is_avif_header(data):
        return 0, 0, False, "Invalid AVIF ISO-BMFF ftyp header"
    n = len(data)
    width = height = 0
    saw_mdat = False
    saw_idat = False
    first_box = True
    for box_type, p_start, box_end, err in _iter_isobmff_boxes(data, 0, n):
        if err:
            return width, height, False, err
        if first_box:
            first_box = False
            if box_type != b"ftyp" or box_end - p_start < 8:
                return 0, 0, False, "Invalid AVIF ftyp box"
            continue
        if box_type == b"meta":
            w, h, has_idat = _extract_avif_meta_dims(data, p_start, box_end)
            if has_idat:
                saw_idat = True
            if w > 0 and h > 0 and w * h > width * height:
                width, height = w, h
        elif box_type == b"moov":
            w, h = _extract_avif_moov_dims(data, p_start, box_end)
            if w > 0 and h > 0 and w * h > width * height:
                width, height = w, h
        elif box_type == b"mdat":
            saw_mdat = True
    if width <= 0 or height <= 0:
        return width, height, False, "Missing or zero AVIF dimensions (no ispe/av01 box)"
    if not (saw_mdat or saw_idat):
        return width, height, False, "Truncated AVIF (missing mdat/idat image payload)"
    return width, height, True, None


_LOGIN_WALL_RE = re.compile(
    r"please\s+(?:log|sign)\s?in\b|(?:log|sign)\s+in\s+to\s+(?:continue|view|access)|"
    r"access\s+(?:is\s+|was\s+)?denied|permission\s+denied|403\s+forbidden|401\s+unauthorized|"
    r"zaloguj\s+si[eę]|(?:odmowa|brak)\s+dost[eę]pu|bitte\s+(?:melden\s+sie\s+sich|loggen\s+sie\s+sich)|"
    r"zugriff\s+verweigert|acceso\s+denegado|accesso\s+negato|acc[eè]s\s+refus[eé]|"
    r"доступ\s+(?:запрещ[её]н|заборонено)",
    re.IGNORECASE,
)
_XML_S3_ERROR_RE = re.compile(rb"^\s*(?:\xef\xbb\xbf)?(?:<\?xml[^>]*\?>\s*)?<Error[\s>]", re.S)
_JSON_ERROR_KEYS = frozenset({
    "error", "errors", "message", "messages", "status", "statuscode", "code", "errorcode",
    "success", "ok", "timestamp", "time", "path", "type", "title", "detail", "details",
    "description", "reason", "requestid", "traceid", "hint", "instance", "method", "host",
})
_JSON_PAYLOAD_KEYS = frozenset({"data", "result", "records", "items", "people", "sources"})
_ARTIFACT_EXT_MAP = {
    ".jpg": "jpeg", ".jpeg": "jpeg", ".jfif": "jpeg",
    ".png": "png", ".gif": "gif", ".webp": "webp",
    ".tif": "tiff", ".tiff": "tiff",
    ".pdf": "pdf",
    ".zip": "zip", ".docx": "zip", ".xlsx": "zip",
    ".heic": "heif", ".heif": "heif", ".avif": "avif",
    ".wav": "wav", ".mp4": "mp4", ".m4a": "mp4",
}


def _is_all_zeros(data: bytes) -> bool:
    return bool(data) and all(b == 0 for b in data[:65536]) and data == b"\x00" * len(data)


def _isobmff_truncated(data: bytes) -> bool:
    """Return True if a top-level ISOBMFF box (HEIC/AVIF/MP4/M4A) extends past EOF."""
    at = 0
    size = len(data)
    while at + 8 <= size:
        length = int.from_bytes(data[at : at + 4], "big")
        box_type = data[at + 4 : at + 8]
        if not all(32 <= b < 127 or b == 0xA9 for b in box_type):
            return False
        if length == 1:
            if at + 16 > size:
                return True
            length = int.from_bytes(data[at + 8 : at + 16], "big")
        elif length == 0:
            return False
        if length < 8:
            return False
        at += length
    return at > size


def _tiff_truncated(data: bytes) -> bool:
    """Return True if any TIFF IFD, strip, or tile points past EOF."""
    size = len(data)
    if size < 8:
        return True
    order = "<" if data[:2] == b"II" else ">"
    try:
        first_ifd = struct.unpack_from(order + "I", data, 4)[0]
    except struct.error:
        return True
    todo = [first_ifd]
    seen: set[int] = set()
    budget = size
    while todo:
        at = todo.pop()
        if not at or at in seen:
            continue
        seen.add(at)
        if at + 2 > size:
            return True
        count = struct.unpack_from(order + "H", data, at)[0]
        end = at + 2 + 12 * count
        if end > size:
            return True
        lists: dict[int, list[int]] = {}
        budget -= 12 * count
        for entry in range(at + 2, end, 12):
            if budget < 0:
                return False
            tag, kind, length = struct.unpack_from(order + "HHI", data, entry)
            if tag not in {273, 279, 324, 325, 330} or kind not in {3, 4, 13}:
                continue
            width = 2 if kind == 3 else 4
            fmt = order + ("H" if kind == 3 else "I")
            if width * length <= 4:
                start = entry + 8
            else:
                start = struct.unpack_from(order + "I", data, entry + 8)[0]
            if start + width * length > size:
                return True
            budget -= width * length
            vals = [struct.unpack_from(fmt, data, start + i * width)[0] for i in range(length)]
            if tag == 330:
                todo.extend(vals)
            else:
                lists[tag] = vals
        for off_tag, len_tag in ((273, 279), (324, 325)):
            for off, byte_len in zip(lists.get(off_tag, ()), lists.get(len_tag, ())):
                if off + byte_len > size:
                    return True
        if end + 4 <= size:
            nxt = struct.unpack_from(order + "I", data, end)[0]
            if nxt:
                todo.append(nxt)
    return False


def _detect_json_error_reply(data: bytes) -> str | None:
    """Return a diagnostic message if bytes look like a short API JSON error reply."""
    if not data or len(data) > 65536:
        return None
    stripped = data.lstrip()
    if not stripped.startswith(b"{"):
        return None
    try:
        obj = json.loads(stripped.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(obj, dict) or not obj:
        return None
    low_keys = {str(k).lower().replace("_", "").replace("-", "") for k in obj}
    if low_keys & _JSON_PAYLOAD_KEYS:
        # Only flag if payload is empty/null alongside an explicit error key
        if not any(obj.get(k) for k in obj if str(k).lower() in _JSON_PAYLOAD_KEYS):
            if low_keys & {"error", "errors", "errorcode", "message"}:
                return "JSON error response saved as archival artifact"
        return None
    if low_keys <= _JSON_ERROR_KEYS and (
        low_keys & {"error", "errors", "errorcode", "status", "statuscode"}
        or obj.get("ok") is False
        or obj.get("success") is False
    ):
        msg = obj.get("error") or obj.get("message") or obj.get("detail") or obj.get("status")
        return f"JSON API error reply saved instead of artifact ({str(msg)[:80]})"
    return None


def inspect_artifact(
    path: Path,
    *,
    expected_sha256: str | None = None,
    require_complete: bool = True,
) -> dict:
    """Forensically inspect any archival artifact (image, PDF, TIFF, ZIP, HEIC/MP4, WAV, or data file).

    Pure stdlib: verifies magic bytes, catches truncated files (JPEG EOI, PNG IEND, PDF %%EOF,
    TIFF IFD/strip bounds, ZIP EOCD, WebP/WAV RIFF length, ISOBMFF boxes), detects all-zero files,
    disguised HTML login/403 walls, S3 <Error> XML responses, and JSON API error payloads.
    """
    target = Path(path)
    if not target.is_file():
        return {
            "path": str(target), "ok": False, "format": None, "bytes": 0,
            "complete": False, "sha256": None, "sha256_match": None,
            "warnings": [], "error": f"File not found: {target}",
        }
    data = target.read_bytes()
    size = len(data)
    sha = hashlib.sha256(data).hexdigest()
    sha_match = None
    if expected_sha256 is not None:
        sha_match = sha.lower() == expected_sha256.strip().lower()
    warnings: list[str] = []

    if size == 0:
        return {
            "path": str(target), "ok": False, "format": None, "bytes": 0,
            "complete": False, "sha256": sha, "sha256_match": sha_match,
            "warnings": warnings, "error": "Artifact file is empty (0 bytes)",
        }
    if _is_all_zeros(data):
        return {
            "path": str(target), "ok": False, "format": "zeros", "bytes": size,
            "complete": False, "sha256": sha, "sha256_match": sha_match,
            "warnings": warnings, "error": "Artifact contains only null (0x00) bytes",
        }

    suffix = target.suffix.lower()
    expected_fmt = _ARTIFACT_EXT_MAP.get(suffix)
    head = data[:512]
    head_l = head.lstrip().lower()

    # Catch S3/object-store XML errors or HTML login walls saved under binary/data extensions
    if _XML_S3_ERROR_RE.match(head):
        return {
            "path": str(target), "ok": False, "format": "xml_error", "bytes": size,
            "complete": False, "sha256": sha, "sha256_match": sha_match,
            "warnings": warnings, "error": "File is an XML <Error> reply (expired or denied archive URL)",
        }
    if head_l.startswith((b"<!doctype html", b"<html", b"<head", b"<body")) or (
        head_l.startswith(b"<?xml") and b"<html" in head_l
    ):
        text_sample = data[:16384].decode("utf-8", errors="ignore")
        is_login = bool(_LOGIN_WALL_RE.search(text_sample))
        if suffix not in {".html", ".htm", ".xhtml"}:
            err = (
                "HTML login/access-denied page saved under non-HTML extension"
                if is_login
                else "HTML web page saved instead of archival binary/document"
            )
            return {
                "path": str(target), "ok": False, "format": "html", "bytes": size,
                "complete": False, "sha256": sha, "sha256_match": sha_match,
                "warnings": warnings, "error": err,
            }
        if is_login:
            warnings.append("HTML document contains login/access-denied language")

    # Catch JSON API error replies disguised as .json/.csv/.tsv/.ged/binary
    json_err = _detect_json_error_reply(data)
    if json_err is not None:
        return {
            "path": str(target), "ok": False, "format": "json_error", "bytes": size,
            "complete": False, "sha256": sha, "sha256_match": sha_match,
            "warnings": warnings, "error": json_err,
        }

    # Delegate standard raster images to inspect_image for full dimension + trailer parsing
    if (
        data[:2] == b"\xff\xd8"
        or data[:8] == b"\x89PNG\r\n\x1a\n"
        or data[:6] in (b"GIF87a", b"GIF89a")
        or (size >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        or _is_avif_header(data)
    ):
        img = inspect_image(target, expected_sha256=expected_sha256, require_complete=require_complete)
        if expected_fmt and img["format"] and expected_fmt != img["format"]:
            warnings.append(f"Extension {suffix} does not match detected format {img['format']}")
        img["warnings"] = warnings
        return img

    fmt = "other"
    complete = True
    error: str | None = None

    if data.startswith(b"%PDF-"):
        fmt = "pdf"
        if b"%%EOF" not in data[-2048:]:
            complete = False
            error = "Truncated PDF (missing %%EOF trailer)"
    elif data[:4] in (b"II*\x00", b"MM\x00*"):
        fmt = "tiff"
        if _tiff_truncated(data):
            complete = False
            error = "Truncated TIFF (IFD/strip/tile extends past EOF)"
    elif data[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        fmt = "zip"
        if b"PK\x05\x06" not in data[-65557:]:
            complete = False
            error = "Truncated ZIP archive (missing End of Central Directory)"
    elif size >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        fmt = "heif" if brand in {b"heic", b"heix", b"hevc", b"mif1", b"msf1"} else "mp4"
        if _isobmff_truncated(data):
            complete = False
            error = f"Truncated {fmt.upper()} container (top-level box extends past EOF)"
    elif size >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        fmt = "wav"
        riff_len = struct.unpack_from("<I", data, 4)[0] + 8
        if size < riff_len:
            complete = False
            error = f"Truncated WAV audio ({size} < declared {riff_len} bytes)"
    elif expected_fmt in {"jpeg", "png", "gif", "webp", "pdf", "tiff", "zip", "heif", "avif"}:
        complete = False
        error = f"File extension {suffix} expects {expected_fmt}, but magic bytes do not match"

    if expected_fmt and fmt not in {"other", expected_fmt}:
        warnings.append(f"Extension {suffix} does not match detected format {fmt}")

    if not require_complete and not complete and error and "Truncated" in error:
        warnings.append(error)
        error = None

    if sha_match is False and expected_sha256 is not None:
        sha_err = f"SHA-256 mismatch (expected {expected_sha256.strip().lower()}, got {sha})"
        error = f"{error}; {sha_err}" if error else sha_err

    ok = error is None and (complete or not require_complete) and (sha_match is not False)
    return {
        "path": str(target),
        "ok": ok,
        "format": fmt,
        "bytes": size,
        "complete": complete,
        "sha256": sha,
        "sha256_match": sha_match,
        "warnings": warnings,
        "error": error,
    }


def inspect_artifacts_batch(
    paths: list[Path],
    *,
    expected_sha256: str | None = None,
    require_complete: bool = True,
) -> dict:
    """Inspect multiple artifacts and annotate byte-identical copies with `duplicate_of`."""
    seen_sha: dict[str, str] = {}
    files: list[dict] = []
    for p in paths:
        rec = inspect_artifact(p, expected_sha256=expected_sha256, require_complete=require_complete)
        sha = rec.get("sha256")
        if sha and rec.get("bytes", 0) > 0:
            if sha in seen_sha:
                rec["duplicate_of"] = seen_sha[sha]
            else:
                seen_sha[sha] = rec["path"]
        files.append(rec)
    return {
        "ok": all(r["ok"] for r in files),
        "duplicate_count": sum(1 for r in files if r.get("duplicate_of")),
        "files": files,
    }


def inspect_image(path: Path, *, expected_sha256: str | None = None,
                  require_complete: bool = True) -> dict:
    """Verify image magic bytes, non-zero dimensions, completeness, and optional SHA-256.

    Pure stdlib (no Pillow dependency) so native Chrome downloads and browser
    pageAssets bundles can be validated even after download-event timeouts (FRIC-014/017/021).
    """
    target = Path(path)
    if not target.is_file():
        return {
            "path": str(target), "ok": False, "format": None, "width": 0, "height": 0,
            "bytes": 0, "complete": False, "sha256": None, "sha256_match": None,
            "error": f"File not found: {target}",
        }
    data = target.read_bytes()
    size = len(data)
    sha = hashlib.sha256(data).hexdigest()
    sha_match = None
    if expected_sha256 is not None:
        sha_match = sha.lower() == expected_sha256.strip().lower()
    if size == 0:
        return {
            "path": str(target), "ok": False, "format": None, "width": 0, "height": 0,
            "bytes": 0, "complete": False, "sha256": sha, "sha256_match": sha_match,
            "error": "Image file is empty (0 bytes)",
        }

    head_stripped = data[:128].lstrip().lower()
    if head_stripped.startswith((b"<!doctype", b"<html", b"<?xml")):
        sample = data[:16384].decode("utf-8", errors="ignore")
        err_msg = (
            "File contains an HTML login/access-denied page rather than binary image data"
            if _LOGIN_WALL_RE.search(sample)
            else "File contains HTML/XML rather than binary image data"
        )
        return {
            "path": str(target), "ok": False, "format": "html", "width": 0, "height": 0,
            "bytes": size, "complete": False, "sha256": sha, "sha256_match": sha_match,
            "error": err_msg,
        }
    if _is_all_zeros(data):
        return {
            "path": str(target), "ok": False, "format": "zeros", "width": 0, "height": 0,
            "bytes": size, "complete": False, "sha256": sha, "sha256_match": sha_match,
            "error": "Image file contains only null (0x00) bytes",
        }

    fmt = "unknown"
    width = height = 0
    complete = False
    error: str | None = None
    if data[:2] == b"\xff\xd8":
        fmt = "jpeg"
        width, height, complete, error = _parse_jpeg(data)
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        fmt = "png"
        width, height, complete, error = _parse_png(data)
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        fmt = "gif"
        width, height, complete, error = _parse_gif(data)
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        fmt = "webp"
        width, height, complete, error = _parse_webp(data)
    elif _is_avif_header(data):
        fmt = "avif"
        width, height, complete, error = _parse_avif(data)
    else:
        error = "Unrecognized image magic bytes (expected JPEG, PNG, WebP, GIF, or AVIF)"

    if not require_complete and not complete and width > 0 and height > 0 and error and "Truncated" in error:
        error = None

    if sha_match is False and expected_sha256 is not None:
        sha_err = f"SHA-256 mismatch (expected {expected_sha256.strip().lower()}, got {sha})"
        error = f"{error}; {sha_err}" if error else sha_err

    ok = error is None and width > 0 and height > 0 and (complete or not require_complete) and (sha_match is not False)
    return {
        "path": str(target), "ok": ok, "format": fmt, "width": width, "height": height,
        "bytes": size, "complete": complete, "sha256": sha, "sha256_match": sha_match,
        "error": error,
    }


def verify_image_or_raise(path: Path, *, expected_sha256: str | None = None,
                          require_complete: bool = True) -> dict:
    info = inspect_image(path, expected_sha256=expected_sha256, require_complete=require_complete)
    if not info["ok"]:
        raise ValueError(f"Image verification failed for {Path(path).name}: {info['error']}")
    return info


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def relative_path(value):
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError(f"Unsafe evidence path: {value}")
    if path.parts[0] not in EVIDENCE_DIRECTORIES:
        raise ValueError(f"Unexpected evidence directory: {value}")
    return path


def _contrib_prefixes(root: Path) -> tuple[tuple[str, ...], ...]:
    return (
        Path(_contributions_media_dir(root)).parts,
        ("documents", "contributions"),
        ("documents", "family-history", "contributions"),
    )


def is_ignored_evidence_path(
    path: Path,
    root: Path,
    *,
    contrib_prefixes: tuple[tuple[str, ...], ...] | None = None,
) -> bool:
    """Return True for OS metadata, in-flight temp files, compiler/tool caches, and contribution scratch dirs.

    Excludes .DS_Store, hidden atomic .*.tmp files, in-flight browser downloads
    (.crdownload/.part), compiler/tool cache directories (.cache/, .swift-cache/,
    swift-cache/, ModuleCache.noindex/, __pycache__/) and compiler cache binaries
    (.pcm/.swiftmodule/.swiftdoc/.swiftsourceinfo/.dia) anywhere under evidence
    directories, plus temporary screening/preprocessing subdirs (screen/, crops/,
    rgb/) under the configured contributions media directory so parallel waves do
    not fail evidence completeness checks or pollute the evidence manifest.
    """
    name = path.name
    if name == ".DS_Store":
        return True
    if name.startswith(".") and name.endswith(".tmp"):
        return True
    suffix = path.suffix.lower()
    if suffix in IN_FLIGHT_TEMP_SUFFIXES or suffix in COMPILER_CACHE_SUFFIXES:
        return True
    try:
        rel = path.relative_to(root)
    except ValueError:
        return False
    parts = rel.parts
    if any(part in CACHE_SUBDIRS for part in parts[:-1]):
        return True
    prefixes = contrib_prefixes if contrib_prefixes is not None else _contrib_prefixes(root)
    for pref in prefixes:
        n = len(pref)
        if len(parts) >= n + 2 and parts[:n] == pref and any(part in SCRATCH_SUBDIRS for part in parts[n + 1 : -1]):
            return True
    return False


def _is_ignored_filename(name: str) -> bool:
    if name == ".DS_Store":
        return True
    if name.startswith(".") and name.endswith(".tmp"):
        return True
    dot = name.rfind(".")
    if dot > 0:
        suffix = name[dot:].lower()
        if suffix in IN_FLIGHT_TEMP_SUFFIXES or suffix in COMPILER_CACHE_SUFFIXES:
            return True
    return False


def evidence_files(root):
    root_path = Path(root)
    prefixes = _contrib_prefixes(root_path)
    files: list[Path] = []
    for directory in EVIDENCE_DIRECTORIES:
        base = root_path / directory
        if not base.is_dir():
            continue
        # Stack carries (dir_str, rel_parts_tuple, in_contrib_run) so we never call Path.relative_to() per file.
        base_parts = (directory,)
        stack: list[tuple[str, tuple[str, ...]]] = [(str(base), base_parts)]
        while stack:
            cur_dir, rel_parts = stack.pop()
            skip_scratch = any(
                len(rel_parts) >= len(pref) + 1 and rel_parts[: len(pref)] == pref
                for pref in prefixes
            )
            try:
                with os.scandir(cur_dir) as it:
                    for entry in it:
                        name = entry.name
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if name in CACHE_SUBDIRS:
                                    continue
                                if skip_scratch and name in SCRATCH_SUBDIRS:
                                    continue
                                stack.append((entry.path, rel_parts + (name,)))
                            elif entry.is_file(follow_symlinks=True):
                                if not _is_ignored_filename(name):
                                    files.append(Path(entry.path))
                        except OSError:
                            continue
            except OSError:
                continue
    return sorted(files)


def evidence_path_index(paths, *, source):
    """Use canonical Unicode equivalence for comparison, keeping original spellings."""
    by_normalized_path = {}
    for path in paths:
        key = path if path.isascii() else normalize("NFC", path)
        if key in by_normalized_path:
            previous = by_normalized_path[key]
            if previous == path:
                raise ValueError(f"Duplicate evidence paths in {source}: {path}")
            raise ValueError(
                f"Unicode normalization collision in {source}: {ascii(previous)} and {ascii(path)}"
            )
        by_normalized_path[key] = path
    return by_normalized_path


def _stat_cache_path(target_root: Path) -> Path:
    return Path(target_root) / ".cache/evidence-stat-cache.json"


def _load_stat_cache(cache_path: Path) -> dict[str, list]:
    if not cache_path.is_file():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        files = raw.get("files", {}) if isinstance(raw, dict) else {}
        if isinstance(files, dict):
            return {
                str(k): v
                for k, v in files.items()
                if isinstance(v, list) and len(v) == 3 and isinstance(v[0], int) and isinstance(v[1], int) and isinstance(v[2], str)
            }
    except (OSError, ValueError):
        pass
    return {}


def _load_manifest_seed(manifest_path: Path) -> tuple[int | None, dict[str, tuple[int, str]]]:
    """Return `(captured_ns, {rel_path: (bytes, sha256)})` from an existing manifest for cold-cache bootstrap."""
    if not manifest_path.is_file():
        return None, {}
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None, {}
        captured_raw = raw.get("captured_utc")
        captured_ns: int | None = None
        if isinstance(captured_raw, str) and captured_raw.strip():
            dt = datetime.fromisoformat(captured_raw.strip().replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            captured_ns = int(dt.timestamp() * 1_000_000_000)
        seed: dict[str, tuple[int, str]] = {}
        for rec in raw.get("files", []):
            if isinstance(rec, dict) and rec.get("path") and isinstance(rec.get("bytes"), int) and isinstance(rec.get("sha256"), str):
                seed[str(rec["path"])] = (int(rec["bytes"]), str(rec["sha256"]))
        return captured_ns, seed
    except (OSError, ValueError):
        return None, {}


def inventory(root=None, manifest_path=None, *, full: bool = False, exclude_prefixes=None):
    target_root = Path(root) if root is not None else ROOT
    target_manifest = Path(manifest_path) if manifest_path is not None else (
        target_root / "project/private-evidence-manifest.json" if root is not None else MANIFEST
    )
    norm_excludes = [
        p.strip().lstrip("./").rstrip("/")
        for p in (exclude_prefixes or [])
        if str(p).strip()
    ]
    cache_path = _stat_cache_path(target_root)
    with evidence_lock(target_root):
        stat_cache = {} if full else _load_stat_cache(cache_path)
        captured_ns, manifest_seed = (None, {}) if full else _load_manifest_seed(target_manifest)
        new_cache: dict[str, list] = {}
        records = []
        reused = 0
        hashed = 0
        excluded = 0
        for path in evidence_files(target_root):
            try:
                st = path.stat()
                size = st.st_size
                mtime_ns = st.st_mtime_ns
            except FileNotFoundError:
                continue
            rel = path.relative_to(target_root).as_posix()
            if norm_excludes and any(rel == pref or rel.startswith(pref + "/") for pref in norm_excludes):
                excluded += 1
                continue
            sha: str | None = None
            if not full:
                cached = stat_cache.get(rel)
                if cached is not None and cached[0] == size and cached[1] == mtime_ns:
                    seed_entry = manifest_seed.get(rel)
                    if seed_entry is None or (seed_entry[0] == size and seed_entry[1] == cached[2]):
                        sha = cached[2]
                if sha is None and captured_ns is not None:
                    seed_entry = manifest_seed.get(rel)
                    # Bootstrap safely from an existing manifest when file size matches and mtime
                    # strictly predates manifest capture (with a 2-second filesystem clock margin).
                    if seed_entry is not None and seed_entry[0] == size and mtime_ns <= captured_ns - 2_000_000_000:
                        sha = seed_entry[1]
            if sha is not None:
                reused += 1
            else:
                try:
                    sha = digest(path)
                except FileNotFoundError:
                    continue
                hashed += 1
            new_cache[rel] = [size, mtime_ns, sha]
            records.append({"path": rel, "bytes": size, "sha256": sha})
        payload = {
            "captured_utc": datetime.now(timezone.utc).isoformat(),
            "purpose": "Private evidence inventory for attachment and integrity checks. "
                       "Publisher and archival references remain in acquisition provenance.",
            "files": records,
        }
        write_json(target_manifest, payload)
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            write_json(cache_path, {"schema_version": 1, "files": new_cache})
        except OSError:
            pass
    mode = "full" if full else f"incremental: {reused} cached, {hashed} hashed"
    print(f"Inventoried {len(records)} evidence files ({mode})")
    return records


def is_contribution_provenance_path(rel_path: str) -> bool:
    """Return True iff rel_path is a contribution provenance.json ledger file."""
    parts = Path(rel_path).parts
    if not parts or parts[-1] != "provenance.json":
        return False
    return (
        (len(parts) == 5 and parts[:3] == ("documents", "family-history", "contributions"))
        or (len(parts) == 4 and parts[:2] == ("documents", "contributions"))
    )


def verify(records, root, *, skip_provenance_drift=False, use_stat_cache=False):
    root_path = Path(root)
    cache_path = _stat_cache_path(root_path)
    stat_cache = _load_stat_cache(cache_path) if use_stat_cache else {}
    cache_dirty = False
    failures = []
    drifted_provenance = []
    for record in records:
        rel_str = record["path"]
        path = root_path / relative_path(rel_str)
        if not path.is_file():
            failures.append(f"Missing: {rel_str}")
            continue
        st = path.stat()
        if st.st_size != record["bytes"]:
            matched = False
        else:
            cached = stat_cache.get(rel_str) if use_stat_cache else None
            if cached is not None and cached[0] == st.st_size and cached[1] == st.st_mtime_ns and cached[2] == record["sha256"]:
                matched = True
            else:
                actual_sha = digest(path)
                matched = actual_sha == record["sha256"]
                if matched and use_stat_cache:
                    stat_cache[rel_str] = [st.st_size, st.st_mtime_ns, actual_sha]
                    cache_dirty = True
        if not matched:
            if skip_provenance_drift and is_contribution_provenance_path(rel_str):
                drifted_provenance.append(rel_str)
                continue
            hint = ""
            if is_contribution_provenance_path(rel_str):
                run_id = Path(rel_str).parts[-2]
                hint = (
                    f" (concurrent provenance.json update; pass --include-run {run_id} "
                    f"to import this run or --tolerate-unrelated-provenance-drift if unrelated)"
                )
            failures.append(f"Hash mismatch: {rel_str}{hint}")
    if failures:
        raise ValueError("\n".join(failures))
    if cache_dirty:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            write_json(cache_path, {"schema_version": 1, "files": stat_cache})
        except OSError:
            pass
    return drifted_provenance


def import_contribution(source_root, run_id, root=None, *, allow_provenance_update=False):
    target_root = Path(root) if root is not None else ROOT
    source_root = Path(source_root)
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError("Use the run ID returned by the task claim")
    relative = Path(_contributions_media_dir(target_root)) / run_id
    source_directory = source_root / relative
    if not source_directory.is_dir():
        raise ValueError(f"Contribution evidence directory is missing: {relative}")
    source_prefixes = _contrib_prefixes(source_root)
    files = sorted(path for path in source_directory.rglob("*")
                   if path.is_file() and not is_ignored_evidence_path(path, source_root, contrib_prefixes=source_prefixes))
    records = [{"path": (relative / path.relative_to(source_directory)).as_posix(),
                "bytes": path.stat().st_size, "sha256": digest(path)}
               for path in files]
    existing = []
    for record in records:
        dest = target_root / record["path"]
        if not dest.exists():
            continue
        if allow_provenance_update and is_contribution_provenance_path(record["path"]):
            continue
        existing.append(record)
    verify(existing, target_root)
    imported = 0
    for source, record in zip(files, records):
        destination = target_root / record["path"]
        is_prov = is_contribution_provenance_path(record["path"])
        if destination.exists():
            if not (allow_provenance_update and is_prov):
                continue
            if not destination.is_symlink() and destination.stat().st_size == record["bytes"] and digest(destination) == record["sha256"]:
                continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.parent / f".{destination.name}.{uuid4().hex}.tmp"
        try:
            shutil.copy2(source, temporary)
            if digest(temporary) != record["sha256"]:
                raise ValueError(f"Source changed during import: {record['path']}")
            if allow_provenance_update and is_prov:
                # Replace stale/symlinked provenance.json atomically when importing an updated run.
                temporary.replace(destination)
            else:
                # Publish the completed copy exclusively, preserving a concurrent file.
                os.link(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        imported += 1
    print(f"Imported {imported} contribution files for {run_id}. Refresh the evidence inventory.")
    return imported


def attach_evidence(
    root,
    source_root,
    *,
    manifest_path=None,
    include_runs=(),
    tolerate_unrelated_provenance_drift=False,
):
    """Attach inventoried originals via symlinks plus optional newly-acquired --include-run folders.

    Preserves strict SHA-256 hash checks on every original media file:
    - Inventoried originals in source_root are strictly SHA-256 verified before symlinking.
    - Contribution runs named via include_runs are copied atomically into root (even if acquired
      with --skip-manifest or if their provenance.json grew since an earlier concurrent inventory).
    - When tolerate_unrelated_provenance_drift=True, hash drift limited strictly to unrelated
      contributions/*/provenance.json files is warned and skipped rather than blocking attach.
    """
    target_root = Path(root).resolve()
    src_root = Path(source_root).resolve(strict=True)
    if src_root == target_root:
        raise ValueError("Source must be the evidence checkout outside this checkout")
    target_manifest = Path(manifest_path) if manifest_path is not None else (
        target_root / "project/private-evidence-manifest.json"
    )
    records = json.loads(target_manifest.read_text())["files"]
    paths = [relative_path(record["path"]) for record in records]
    if len(paths) != len(set(paths)):
        raise ValueError("Duplicate evidence paths in manifest")

    contrib_base = _contributions_media_dir(target_root)
    include_run_list = list(dict.fromkeys(include_runs or ()))
    for run_id in include_run_list:
        if not RUN_ID_RE.fullmatch(run_id):
            raise ValueError(f"Invalid --include-run ID: {run_id}")
        rel_dir = Path(contrib_base) / run_id
        if not (src_root / rel_dir).is_dir():
            raise ValueError(f"Included contribution evidence directory is missing in source checkout: {rel_dir}")

    include_prov_paths = {
        f"{contrib_base}/{run_id}/provenance.json"
        for run_id in include_run_list
    }
    records_to_verify = [r for r in records if r["path"] not in include_prov_paths]
    drifted_prov = verify(
        records_to_verify,
        src_root,
        skip_provenance_drift=tolerate_unrelated_provenance_drift,
    )
    skipped_paths = set(drifted_prov) | include_prov_paths

    # Check every existing destination before creating any links.
    existing = [
        record for record in records
        if record["path"] not in skipped_paths and (target_root / record["path"]).exists()
    ]
    verify(existing, target_root)

    attached = 0
    for relative in paths:
        if relative.as_posix() in skipped_paths:
            continue
        destination = target_root / relative
        if destination.exists():
            continue
        if destination.is_symlink():
            raise ValueError(f"Broken existing symlink requires inspection: {relative}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.symlink_to(src_root / relative)
        attached += 1

    imported_total = 0
    for run_id in include_run_list:
        imported_total += import_contribution(
            src_root,
            run_id,
            root=target_root,
            allow_provenance_update=True,
        )

    if drifted_prov:
        print(
            f"Warning: skipped {len(drifted_prov)} unrelated drifted provenance.json file(s): "
            + ", ".join(drifted_prov),
            file=sys.stderr,
        )
    print(f"Attached {attached} evidence files from {src_root}")
    return {
        "attached": attached,
        "imported_files": imported_total,
        "included_runs": include_run_list,
        "skipped_drifted_provenance": drifted_prov,
    }


def find_worktree_owner_root(root: Path = ROOT) -> Path | None:
    """If root is a linked Git worktree, return the main checkout root holding the owner archive."""
    root_path = Path(root).resolve()
    dot_git = root_path / ".git"
    if not dot_git.is_file():
        return None
    owner_candidate: Path | None = None
    try:
        first_line = dot_git.read_text(encoding="utf-8").splitlines()[0].strip()
        if first_line.startswith("gitdir:"):
            raw_gitdir = first_line.split(":", 1)[1].strip()
            gitdir = Path(raw_gitdir)
            if not gitdir.is_absolute():
                gitdir = (root_path / gitdir).resolve()
            else:
                gitdir = gitdir.resolve()
            commondir_file = gitdir / "commondir"
            if commondir_file.is_file():
                rel_common = commondir_file.read_text(encoding="utf-8").strip()
                common_git = (gitdir / rel_common).resolve()
                owner_candidate = common_git.parent
            elif gitdir.parent.name == "worktrees":
                owner_candidate = gitdir.parent.parent.parent
    except (OSError, IndexError):
        owner_candidate = None

    if owner_candidate is None:
        try:
            common = subprocess.check_output(
                ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                cwd=root_path,
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            if common:
                owner_candidate = Path(common).resolve().parent
        except (OSError, subprocess.CalledProcessError):
            return None

    if owner_candidate is None or owner_candidate == root_path:
        return None
    if not (owner_candidate / "project/private-evidence-manifest.json").is_file():
        return None
    return owner_candidate


def _evidence_lock_path(root):
    root_path = Path(root).resolve()
    try:
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=root_path,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        git_dir = Path(common) if Path(common).is_absolute() else (root_path / common).resolve()
    except (OSError, subprocess.CalledProcessError):
        git_dir = root_path / ".git"
    primary = git_dir / "evidence.lock"
    try:
        git_dir.mkdir(parents=True, exist_ok=True)
        with primary.open("a"):
            pass
        return primary
    except OSError:
        # Sandboxed workers (e.g., workspace-write where .git is read-only) fall back to .cache.
        fallback_dir = git_dir.parent / ".cache"
        fallback = fallback_dir / "evidence.lock"
        try:
            fallback_dir.mkdir(parents=True, exist_ok=True)
            with fallback.open("a"):
                pass
            return fallback
        except OSError:
            return primary


def preflight_evidence_lock(root):
    """Verify the shared .git/evidence.lock can be opened for writing before copying bytes."""
    lock_path = _evidence_lock_path(root)
    try:
        with lock_path.open("a"):
            pass
    except OSError as exc:
        raise PermissionError(
            f"Cannot open shared evidence lock for writing ({lock_path}): {exc}. "
            "Verify local bytes/SHA-256 and hand off file, URL, checksum, and reference "
            "to the coordinator for lock-protected registration."
        ) from exc
    return lock_path


@contextmanager
def evidence_lock(root):
    """Serialize provenance and manifest edits between concurrent agents."""
    with _evidence_lock_path(root).open("w") as handle:
        _lock_exclusive(handle)
        try:
            yield
        finally:
            _unlock(handle)


def _existing_ancestor(path: Path) -> Path:
    cur = Path(path).expanduser().resolve()
    while not cur.exists() and cur.parent != cur:
        cur = cur.parent
    return cur


def check_disk_space(
    target_path: Path,
    *,
    required_bytes: int = 0,
    min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
    warn_free_bytes: int = DEFAULT_WARN_FREE_BYTES,
) -> dict:
    """Preflight free disk space before large archive/TIFF/raster writes."""
    probe = _existing_ancestor(Path(target_path))
    usage = shutil.disk_usage(probe)
    req = max(0, int(required_bytes))
    min_free = max(0, int(min_free_bytes))
    warn_free = max(min_free, int(warn_free_bytes))
    needed_floor = req + min_free
    ok = usage.free >= needed_floor
    warning = ok and usage.free < (req + warn_free)
    free_mb = round(usage.free / (1024 * 1024), 1)
    needed_mb = round(needed_floor / (1024 * 1024), 1)
    if not ok:
        msg = (
            f"Insufficient free disk space on {probe}: {free_mb} MiB free, "
            f"need >= {needed_mb} MiB (payload {round(req / (1024 * 1024), 1)} MiB + "
            f"{round(min_free / (1024 * 1024), 1)} MiB safety margin)."
        )
    elif warning:
        msg = (
            f"Low disk space warning on {probe}: {free_mb} MiB free "
            f"(warn threshold {round((req + warn_free) / (1024 * 1024), 1)} MiB)."
        )
    else:
        msg = f"Disk space OK on {probe}: {free_mb} MiB free."
    return {
        "ok": ok,
        "warning": warning,
        "path": str(probe),
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "required_bytes": req,
        "min_free_bytes": min_free,
        "message": msg,
    }


def require_disk_space(
    target_path: Path,
    *,
    required_bytes: int = 0,
    min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
    warn_free_bytes: int = DEFAULT_WARN_FREE_BYTES,
) -> dict:
    """Raise ENOSPC before starting a write if free space is below required_bytes + min_free_bytes."""
    info = check_disk_space(
        target_path,
        required_bytes=required_bytes,
        min_free_bytes=min_free_bytes,
        warn_free_bytes=warn_free_bytes,
    )
    if not info["ok"]:
        raise OSError(errno.ENOSPC, info["message"], str(target_path))
    if info["warning"]:
        print(f"Warning: {info['message']}", file=sys.stderr)
    return info


def write_json(path, payload):
    temporary = path.parent / f".{path.name}.{uuid4().hex}.tmp"
    try:
        temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def default_request_headers(url, extra_headers=()):
    headers = {"User-Agent": BROWSER_USER_AGENT}
    if "antenati.cultura.gov.it" in (url or ""):
        headers["Referer"] = "https://antenati.cultura.gov.it/"
    for header in extra_headers:
        key, value = header.split(":", 1)
        headers[key.strip()] = value.strip()
    return headers


def upsert_manifest_entries(manifest_path, entries):
    inventory_data = json.loads(manifest_path.read_text())
    by_path = {item["path"]: item for item in inventory_data.get("files", [])}
    for entry in entries:
        by_path[entry["path"]] = entry
    inventory_data["files"] = [by_path[p] for p in sorted(by_path)]
    write_json(manifest_path, inventory_data)


def _trigger_visual_index(root: Path, rel_path: str, *, auto_index: bool = True, wait: bool = False) -> dict:
    """Best-effort, non-blocking M4 Max visual_ledger + caption_pairer indexing on acquired files.

    Never fails an acquisition if Swift/Apple Vision/corpus DB are unavailable.
    """
    if not auto_index:
        return {"triggered": False, "reason": "disabled"}
    ext = Path(rel_path).suffix.lower()
    if ext not in VISUAL_EXTENSIONS:
        return {"triggered": False, "reason": "non_visual"}
    vl_script = next(
        (
            cand
            for cand in (
                Path(__file__).resolve().parent / "visual_ledger.py",
                root / "tools/visual_ledger.py",
                ROOT / "tools/visual_ledger.py",
            )
            if cand.is_file()
        ),
        None,
    )
    if vl_script is None:
        return {"triggered": False, "reason": "missing_visual_ledger"}
    has_repo_ctx = (root / "family/tree.json").is_file() or (root / ".cache/corpus.db").is_file()
    if not has_repo_ctx:
        owner = find_worktree_owner_root(root)
        has_repo_ctx = bool(owner and ((owner / "family/tree.json").is_file() or (owner / ".cache/corpus.db").is_file()))
    if not has_repo_ctx:
        return {"triggered": False, "reason": "no_repo_index_context"}
    has_scanner = bool(shutil.which("swiftc")) or (root / ".cache/visual_ledger/visual_scan").is_file()
    if not has_scanner:
        return {"triggered": False, "reason": "scanner_unavailable"}

    cmd = [sys.executable, str(vl_script), "--root", str(root), "scan", rel_path, "--index"]
    if ext == ".pdf" and PORTRAIT_GENRE_PDF_RE.search(rel_path):
        cmd.append("--portrait-mode")
    try:
        if wait:
            proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=120)
            return {"triggered": True, "blocking": True, "returncode": proc.returncode, "cmd": cmd}
        subprocess.Popen(
            cmd,
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"triggered": True, "blocking": False, "cmd": cmd}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"triggered": False, "reason": f"spawn_failed:{exc}"}


def _provenance_lists(provenance, relative_path):
    """Whether the folder's provenance.json already has a row for this file."""
    if not provenance.exists():
        return False
    data = json.loads(provenance.read_text())
    rows = data.get("files", []) if isinstance(data, dict) else data
    return any(isinstance(row, dict) and row.get("path") == relative_path for row in rows)


def acquire(root, run_id, name, reference, publisher, url=None, source_file=None,
            headers=(), skip_manifest=False, verify_image=False, expected_sha256=None,
            auto_index=True, min_free_bytes=DEFAULT_MIN_FREE_BYTES):
    """Save one original straight into the run's evidence folder with provenance.

    Pass --url alone to download directly, --file alone to copy a local file,
    or BOTH --file and --url to copy a local file while recording its publisher URL.
    Pass verify_image=True to verify image magic bytes, non-zero dimensions, and
    completeness before publishing; pass expected_sha256 to enforce byte equality.
    """
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError("Use the run ID returned by the task claim")
    if Path(name).name != name or name.startswith("."):
        raise ValueError(f"Use a plain file name: {name}")
    if not url and not source_file:
        raise ValueError("Give --url, --file, or both (--file to copy locally and --url to record provenance)")
    effective_source = source_file
    harvested_fallback = None
    if source_file and not Path(source_file).is_file():
        from .browser_shot_harvester import resolve_evicted_source

        harvested_fallback = resolve_evicted_source(root, source_file)
        if harvested_fallback is not None:
            effective_source = str(harvested_fallback["harvested_path"])
    relative = Path(_contributions_media_dir(root)) / run_id / name
    destination = root / relative
    provenance = destination.parent / "provenance.json"
    # A file copied into the evidence folder by hand has no provenance row yet.
    # Register it when the caller names the same bytes, instead of refusing.
    adopting = destination.exists()
    if adopting and not (
        effective_source
        and not _provenance_lists(provenance, relative.as_posix())
        and digest(Path(effective_source)) == digest(destination)
    ):
        raise ValueError(f"Already acquired: {relative}")
    est_bytes = 0
    if effective_source:
        src_path = Path(effective_source)
        if src_path.is_file():
            est_bytes = src_path.stat().st_size
    require_disk_space(destination.parent, required_bytes=est_bytes, min_free_bytes=min_free_bytes)
    preflight_evidence_lock(root)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.parent / f".{name}.{uuid4().hex}.tmp"
    manifest = root / "project/private-evidence-manifest.json"
    try:
        if effective_source:
            shutil.copy2(effective_source, temporary)
        else:
            if not url:
                raise ValueError("URL is required when no local source file is provided")
            request = Request(url, headers=default_request_headers(url, headers))
            with urlopen(request, timeout=60) as response:
                content_len = response.headers.get("Content-Length") if hasattr(response, "headers") else None
                if content_len and str(content_len).isdigit():
                    require_disk_space(
                        destination.parent,
                        required_bytes=int(content_len),
                        min_free_bytes=min_free_bytes,
                    )
                with temporary.open("wb") as out:
                    shutil.copyfileobj(response, out)
        if temporary.stat().st_size == 0:
            raise ValueError("Acquired file is empty")
        if verify_image and Path(name).suffix.lower() in IMAGE_EXTENSIONS:
            verify_image_or_raise(temporary, expected_sha256=expected_sha256)
        elif expected_sha256 is not None:
            actual = digest(temporary)
            if actual.lower() != expected_sha256.strip().lower():
                raise ValueError(
                    f"SHA-256 mismatch for {name}: expected {expected_sha256.strip().lower()}, got {actual}"
                )
        record = {"path": relative.as_posix(), "publisher": publisher,
                  "url": url, "reference": reference,
                  "acquired": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "bytes": temporary.stat().st_size, "sha256": digest(temporary)}
        if source_file:
            record["copied_from"] = Path(source_file).name
        if harvested_fallback is not None:
            record["harvested_fallback"] = True
            record["harvested_run_id"] = harvested_fallback["run_id"]
        with evidence_lock(root):
            if adopting:
                if _provenance_lists(provenance, relative.as_posix()):
                    raise ValueError(f"Already acquired: {relative}")
            elif destination.exists():
                raise ValueError(f"Already acquired: {relative}")
            else:
                os.link(temporary, destination)  # Exclusive: never overwrite an original.
            try:
                data = json.loads(provenance.read_text()) if provenance.exists() else {
                    "run_id": run_id, "files": []}
                (data["files"] if isinstance(data, dict) else data).append(record)
                write_json(provenance, data)
                if manifest.exists() and not skip_manifest:
                    prov_rel = provenance.relative_to(root).as_posix()
                    upsert_manifest_entries(manifest, [
                        {key: record[key] for key in ("path", "bytes", "sha256")},
                        {"path": prov_rel, "bytes": provenance.stat().st_size, "sha256": digest(provenance)},
                    ])
            except BaseException:
                if not adopting:
                    destination.unlink(missing_ok=True)
                raise
    finally:
        temporary.unlink(missing_ok=True)
    fallback_note = f" [harvester-fallback:{harvested_fallback['run_id']}]" if harvested_fallback is not None else ""
    print(f"{'Registered existing' if adopting else 'Acquired'} {relative} ({record['bytes']} bytes){fallback_note}")
    _trigger_visual_index(root, relative.as_posix(), auto_index=auto_index, wait=False)
    return record


def current_branch(root):
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=root, text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except subprocess.CalledProcessError:
        return ""


def integration_claim_active(root):
    try:
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=root, text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except subprocess.CalledProcessError:
        return False
    base = Path(common) if Path(common).is_absolute() else root / common
    return (base / "agent-claims" / "integration").is_dir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inv = commands.add_parser("inventory", help="Inventory private evidence files (incremental by default)")
    inv.add_argument("--full", action="store_true", help="Ignore stat cache and re-hash every file from scratch")
    inv.add_argument(
        "--exclude-prefix",
        action="append",
        default=[],
        help="Repeatable repo-relative path prefix to skip (e.g. active in-flight worker contribution directories)",
    )
    save = commands.add_parser("acquire", help="Save an original straight into a run's evidence folder")
    save.add_argument("--run-id", required=True)
    save.add_argument("--name", required=True, help="Descriptive file name, e.g. SanMarco_Morti_1822_p46_act86.jpg")
    save.add_argument("--reference", required=True, help="Collection, register, act and page or image")
    save.add_argument("--publisher", required=True)
    save.add_argument("--url", help="Download the original from this URL")
    save.add_argument("--file", dest="source_file", type=Path, help="Copy an original already downloaded")
    save.add_argument("--header", action="append", default=[], help="Extra request header 'Name: value'")
    save.add_argument("--no-checkpoint", action="store_true", help="Skip committing provenance (now the safe default)")
    save.add_argument("--checkpoint", action="store_true", help="Explicitly commit provenance (on main, requires active integration claim)")
    save.add_argument("--skip-manifest", action="store_true", help="Record run provenance.json only; defer project/private-evidence-manifest.json update to integration")
    save.add_argument("--verify-image", action="store_true", help="Verify image magic bytes, non-zero dimensions, and completeness before archiving")
    save.add_argument("--expected-sha256", help="Require acquired file bytes to match this SHA-256 hex digest")
    save.add_argument("--no-index", action="store_true", help="Skip non-blocking background visual_ledger indexing after acquisition")
    vimg = commands.add_parser("verify-image", help="Verify downloaded image bytes, non-zero dimensions, trailer completeness, and optional SHA-256")
    vimg.add_argument("paths", nargs="+", type=Path, help="Image file path(s) to verify")
    vimg.add_argument("--sha256", dest="expected_sha256", help="Expected SHA-256 hex digest")
    vimg.add_argument("--allow-truncated", action="store_true", help="Allow valid headers even if EOF/IEND trailer is missing")
    vimg.add_argument("--json", action="store_true", help="Emit structured JSON report")
    vart = commands.add_parser(
        "verify-artifact",
        help="Forensically verify images, PDFs, TIFFs, ZIPs, HEIC/MP4, WAV, and data files for truncation, login walls, or duplicates",
    )
    vart.add_argument("paths", nargs="+", type=Path, help="Artifact file path(s) to verify")
    vart.add_argument("--sha256", dest="expected_sha256", help="Expected SHA-256 hex digest")
    vart.add_argument("--allow-truncated", action="store_true", help="Allow truncated trailers as warnings instead of failures")
    vart.add_argument("--json", action="store_true", help="Emit structured JSON report")
    chk = commands.add_parser("check", help="Verify private evidence manifest (uses stat cache unless --full)")
    chk.add_argument("--full", action="store_true", help="Ignore stat cache and re-hash every file from scratch")
    chk.add_argument(
        "--ignore-untracked-contributions",
        action="store_true",
        help="Skip untracked contribution media runs that have no files in Git HEAD or index",
    )
    attach = commands.add_parser("attach")
    attach.add_argument("--from", dest="source_root", required=True, type=Path)
    attach.add_argument(
        "--include-run",
        dest="include_runs",
        action="append",
        default=[],
        help="Also atomically import newly-acquired (--skip-manifest or updated) contribution run ID(s) from source_root",
    )
    attach.add_argument(
        "--tolerate-unrelated-provenance-drift",
        action="store_true",
        help="Warn and skip symlinking unrelated contributions/*/provenance.json files whose bytes drifted concurrently (never weakens original media verification)",
    )
    import_parser = commands.add_parser("import")
    import_parser.add_argument("--from", dest="source_root", required=True, type=Path)
    import_parser.add_argument("--run-id", required=True)
    dchk = commands.add_parser("disk-check", help="Preflight free disk space before large archive/TIFF writes (FRIC-324/325/327)")
    dchk.add_argument("--path", type=Path, default=ROOT)
    dchk.add_argument("--required-mb", type=float, default=0.0)
    dchk.add_argument("--min-free-mb", type=float, default=DEFAULT_MIN_FREE_BYTES / (1024 * 1024))
    dchk.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.command == "disk-check":
        info = check_disk_space(
            args.path,
            required_bytes=int(max(0.0, args.required_mb) * 1024 * 1024),
            min_free_bytes=int(max(0.0, args.min_free_mb) * 1024 * 1024),
        )
        if args.json:
            print(json.dumps(info, indent=2))
        else:
            tag = "OK" if info["ok"] else "INSUFFICIENT"
            print(f"Disk Check [{tag}]: {info['message']}")
        if not info["ok"]:
            sys.exit(2)
        return

    if args.command == "inventory":
        inventory(full=args.full, exclude_prefixes=args.exclude_prefix)
        return

    if args.command == "verify-artifact":
        batch = inspect_artifacts_batch(
            args.paths,
            expected_sha256=args.expected_sha256,
            require_complete=not args.allow_truncated,
        )
        if args.json:
            print(json.dumps(batch, indent=2, ensure_ascii=False))
        else:
            for r in batch["files"]:
                status = "OK" if r["ok"] else "FAIL"
                dup = f" [duplicate_of={r['duplicate_of']}]" if r.get("duplicate_of") else ""
                detail = f" — {r['error']}" if r.get("error") else ""
                print(
                    f"{status}: {r['path']} ({r['format']}, {r['bytes']} bytes, "
                    f"sha256={r['sha256'][:12] if r['sha256'] else 'none'}){dup}{detail}"
                )
                for w in r.get("warnings") or []:
                    print(f"  WARN: {w}")
        if not batch["ok"]:
            sys.exit(1)
        return

    if args.command == "verify-image":
        results = [
            inspect_image(p, expected_sha256=args.expected_sha256,
                          require_complete=not args.allow_truncated)
            for p in args.paths
        ]
        all_ok = all(r["ok"] for r in results)
        if args.json:
            print(json.dumps({"ok": all_ok, "files": results}, indent=2, ensure_ascii=False))
        else:
            for r in results:
                status = "OK" if r["ok"] else "FAIL"
                dims = f"{r['width']}x{r['height']}" if r["width"] and r["height"] else "0x0"
                detail = f" — {r['error']}" if r["error"] else ""
                print(f"{status}: {r['path']} ({r['format']} {dims}, {r['bytes']} bytes, sha256={r['sha256'][:12] if r['sha256'] else 'none'}){detail}")
        if not all_ok:
            sys.exit(1)
        return

    if args.command == "acquire":
        try:
            root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True, stderr=subprocess.DEVNULL).strip())
        except (OSError, subprocess.SubprocessError):
            root = ROOT
        if args.checkpoint and not args.no_checkpoint:
            branch = current_branch(root)
            if branch == "main" and not integration_claim_active(root):
                raise ValueError(
                    "Refusing to checkpoint on main without an active 'integration' claim; "
                    "omit --checkpoint or acquire from an isolated research/* worktree."
                )
        acquire(root, args.run_id, args.name, args.reference, args.publisher,
                args.url, args.source_file, args.header, skip_manifest=args.skip_manifest,
                verify_image=args.verify_image, expected_sha256=args.expected_sha256,
                auto_index=not args.no_index)
        if args.checkpoint and not args.no_checkpoint:
            try:
                from genealogy_harness.engine import checkpoint as _checkpoint
            except ImportError:
                import checkpoint as _checkpoint
            commit = _checkpoint.checkpoint(root, [args.run_id])
            print(f"Checkpoint committed {commit[:12]}" if commit else "Nothing to checkpoint")
        return

    if args.command == "import":
        source_root = args.source_root.resolve(strict=True)
        if source_root == ROOT:
            raise ValueError("Import source must be another checkout")
        import_contribution(source_root, args.run_id)
        return

    if args.command == "check":
        with evidence_lock(ROOT):
            records = json.loads(MANIFEST.read_text())["files"]
            expected = evidence_path_index(
                (relative_path(record["path"]).as_posix() for record in records), source="manifest"
            )
            ignore_untracked = bool(getattr(args, "ignore_untracked_contributions", False))
            drifted_prov = verify(
                records,
                ROOT,
                skip_provenance_drift=ignore_untracked,
                use_stat_cache=not args.full,
            )
            current = evidence_path_index(
                (path.relative_to(ROOT).as_posix() for path in evidence_files(ROOT)), source="filesystem"
            )
        extra = [path for key, path in current.items() if key not in expected]
        if ignore_untracked and extra:
            media_dir = Path(_contributions_media_dir(ROOT)).as_posix()
            contrib_prefix = media_dir + "/"
            tracked_runs: set[str] = set()
            proc = subprocess.run(
                ["git", "-C", str(ROOT), "ls-files", "--", "research/contributions", media_dir],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise ValueError("Cannot identify untracked contributions without a working Git index")
            for line in proc.stdout.splitlines():
                parts = Path(line.strip()).parts
                if len(parts) >= 3 and parts[0] == "research" and parts[1] == "contributions":
                    tracked_runs.add(parts[2])
                elif line.strip().startswith(contrib_prefix):
                    rem = line.strip()[len(contrib_prefix):].split("/", 1)[0]
                    if rem:
                        tracked_runs.add(rem)
            filtered_extra = []
            for p in extra:
                if p.startswith(contrib_prefix):
                    run_name = p[len(contrib_prefix):].split("/", 1)[0]
                    if run_name and run_name not in tracked_runs:
                        continue
                filtered_extra.append(p)
            extra = filtered_extra
        if extra:
            raise ValueError("Evidence files need inventory: " + ", ".join(sorted(extra)))
        mode = "full" if args.full else "incremental"
        print(f"Verified {len(records)} evidence files ({mode})")
        return

    attach_evidence(
        ROOT,
        args.source_root,
        manifest_path=MANIFEST,
        include_runs=args.include_runs,
        tolerate_unrelated_provenance_drift=args.tolerate_unrelated_provenance_drift,
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError,
            subprocess.CalledProcessError) as error:
        sys.exit(str(error))
