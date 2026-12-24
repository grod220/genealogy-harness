"""Chunked serialization, manifest verification, and loading for site/data*.js."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

DATA_JS_PREFIX = "window.FAMILY_DATA = "
DATA_JS_SUFFIX = ";\n"

CHUNK_JS_PREFIX = (
    "(window.__FAMILY_DATA_CHUNK__||"
    "(function(n,p){(window.__FAMILY_CHUNKS__=window.__FAMILY_CHUNKS__||{})[n]=p;}))("
)
CHUNK_JS_SUFFIX = ");\n"

# Ordered (chunk_name, filename, top_level_keys) split out of core site/data.js.
# Core site/data.js retains people, relationships, portraits, cover_evocations,
# oralHistories, journeys, occupations, gazetteer, glossary, eras, input_hashes,
# updated, schema_version, and the chunks manifest.
CHUNK_SPECS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("sources", "data-sources.js", ("sources",)),
    ("documents", "data-documents.js", ("documents",)),
    ("collection", "data-collection.js", ("collection",)),
    ("evocations", "data-evocations.js", ("evocations",)),
    ("progress", "data-progress.js", ("progress",)),
    ("stories", "data-stories.js", ("stories", "highlights")),
    ("research", "data-research.js", ("proof_audit", "history", "person_context", "world_context", "context_media")),
)

DATA_CHUNK_FILES: tuple[str, ...] = tuple(filename for _, filename, _ in CHUNK_SPECS)
CHUNK_BY_NAME: dict[str, tuple[str, tuple[str, ...]]] = {
    name: (filename, keys) for name, filename, keys in CHUNK_SPECS
}
CHUNK_KEY_TO_NAME: dict[str, str] = {
    key: name for name, _, keys in CHUNK_SPECS for key in keys
}

_NESTED_LINE_BREAK_KEYS = frozenset({
    "people",
    "sources",
    "links",
    "edges",
    "entries",
    "branches",
    "generations",
    "worlds",
    "offices",
    "history",
    "perspectives",
})


def _escape_script_close(text: str) -> str:
    return text.replace("</", "<\\/")


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _format_collection(value: Any, *, allow_nested: bool = False) -> str:
    if isinstance(value, list):
        if not value:
            return "[]"
        if all(isinstance(item, (dict, list)) for item in value):
            lines = [_compact(item) for item in value]
            return "[\n" + ",\n".join(lines) + "\n]"
        return _compact(value)
    if isinstance(value, dict):
        if not value:
            return "{}"
        parts = []
        for k, v in value.items():
            key_json = json.dumps(k, ensure_ascii=False)
            if allow_nested and k in _NESTED_LINE_BREAK_KEYS and isinstance(v, (dict, list)) and v:
                val_json = _format_collection(v, allow_nested=False)
            else:
                val_json = _compact(v)
            parts.append(f"{key_json}:{val_json}")
        return "{\n" + ",\n".join(parts) + "\n}"
    return _compact(value)


def format_compact_json_lines(payload: dict[str, Any]) -> str:
    """Serialize a top-level JSON object compactly with one record per line for clean Git diffs."""
    parts = []
    for key, value in payload.items():
        key_json = json.dumps(key, ensure_ascii=False)
        val_json = _format_collection(value, allow_nested=True)
        parts.append(f"{key_json}:{val_json}")
    return _escape_script_close("{\n" + ",\n".join(parts) + "\n}")


def serialize_core_js(core_data: dict[str, Any]) -> str:
    return DATA_JS_PREFIX + format_compact_json_lines(core_data) + DATA_JS_SUFFIX


def serialize_chunk_js(chunk_name: str, chunk_payload: dict[str, Any]) -> str:
    name_json = json.dumps(chunk_name, ensure_ascii=False)
    body = format_compact_json_lines(chunk_payload)
    return f"{CHUNK_JS_PREFIX}{name_json},{body}{CHUNK_JS_SUFFIX}"


def parse_data_js(raw: str) -> dict[str, Any]:
    if not raw.startswith(DATA_JS_PREFIX) or not raw.endswith(DATA_JS_SUFFIX):
        raise ValueError("Invalid data.js wrapper format")
    return json.loads(raw.removeprefix(DATA_JS_PREFIX).removesuffix(DATA_JS_SUFFIX))


def parse_chunk_js(raw: str, expected_name: str | None = None) -> tuple[str, dict[str, Any]]:
    if not raw.startswith(CHUNK_JS_PREFIX) or not raw.endswith(CHUNK_JS_SUFFIX):
        raise ValueError("Invalid data chunk JS wrapper format")
    inner = raw.removeprefix(CHUNK_JS_PREFIX).removesuffix(CHUNK_JS_SUFFIX)
    comma = inner.find(",")
    if comma < 0:
        raise ValueError("Malformed data chunk arguments")
    name = json.loads(inner[:comma])
    if not isinstance(name, str) or not name:
        raise ValueError("Invalid data chunk name")
    if expected_name is not None and name != expected_name:
        raise ValueError(f"Chunk name mismatch: expected {expected_name!r}, got {name!r}")
    payload = json.loads(inner[comma + 1 :])
    if not isinstance(payload, dict):
        raise ValueError(f"Chunk payload for {name!r} must be a JSON object")
    return name, payload


def _write_text_if_changed(path: Path, text: str) -> bool:
    encoded = text.encode("utf-8")
    if path.is_file():
        try:
            if path.read_bytes() == encoded:
                return False
        except OSError:
            pass
    path.write_bytes(encoded)
    return True


def write_site_data(site_dir: Path, full_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Split full_data into site/data.js (core) + site/data-*.js chunks and write deterministically.

    Returns the chunk manifest written into site/data.js['chunks'].
    """
    site_dir = Path(site_dir)
    chunk_manifest: dict[str, dict[str, Any]] = {}
    for name, filename, keys in CHUNK_SPECS:
        chunk_payload = {k: full_data[k] for k in keys if k in full_data}
        chunk_text = serialize_chunk_js(name, chunk_payload)
        chunk_bytes = chunk_text.encode("utf-8")
        _write_text_if_changed(site_dir / filename, chunk_text)
        chunk_manifest[name] = {
            "file": filename,
            "keys": list(chunk_payload.keys()),
            "bytes": len(chunk_bytes),
            "sha256": hashlib.sha256(chunk_bytes).hexdigest(),
        }

    core_data = {k: v for k, v in full_data.items() if k not in CHUNK_KEY_TO_NAME}
    core_data["chunks"] = chunk_manifest
    core_text = serialize_core_js(core_data)
    _write_text_if_changed(site_dir / "data.js", core_text)
    return chunk_manifest


def load_site_data(site_dir: Path, *, verify_chunks: bool = True) -> dict[str, Any]:
    """Load site/data.js and merge all declared data-*.js chunks (backwards-compatible with monolithic data.js)."""
    site_dir = Path(site_dir).resolve()
    data = parse_data_js((site_dir / "data.js").read_text(encoding="utf-8"))
    chunks = data.get("chunks")
    if not chunks:
        return data
    if not isinstance(chunks, dict):
        raise ValueError("data.js 'chunks' field must be an object")

    merged = dict(data)
    for name, meta in chunks.items():
        if not isinstance(meta, dict):
            raise ValueError(f"Invalid chunk manifest entry: {name}")
        filename = meta.get("file")
        if not isinstance(filename, str) or not filename:
            raise ValueError(f"Missing chunk filename for {name}")
        rel = Path(filename)
        if rel.is_absolute() or ".." in rel.parts or len(rel.parts) != 1:
            raise ValueError(f"Invalid chunk filename path: {filename}")
        chunk_path = (site_dir / rel).resolve()
        if not chunk_path.is_relative_to(site_dir) or not chunk_path.is_file():
            raise ValueError(f"Missing data chunk file: {filename}")
        raw_bytes = chunk_path.read_bytes()
        if verify_chunks:
            expected_bytes = meta.get("bytes")
            expected_sha = meta.get("sha256")
            if expected_bytes is not None and len(raw_bytes) != expected_bytes:
                raise ValueError(
                    f"Chunk byte length mismatch for {filename}: expected {expected_bytes}, got {len(raw_bytes)}"
                )
            actual_sha = hashlib.sha256(raw_bytes).hexdigest()
            if expected_sha is not None and actual_sha != expected_sha:
                raise ValueError(
                    f"Chunk SHA-256 mismatch for {filename}: expected {expected_sha}, got {actual_sha}"
                )
        parsed_name, payload = parse_chunk_js(raw_bytes.decode("utf-8"), expected_name=name)
        declared_keys = meta.get("keys")
        if verify_chunks and isinstance(declared_keys, list) and list(payload.keys()) != declared_keys:
            raise ValueError(
                f"Chunk keys mismatch for {parsed_name}: declared {declared_keys}, actual {list(payload.keys())}"
            )
        merged.update(payload)
    return merged


def extract_cover_evocation_ids(site_dir: Path) -> set[str]:
    """Read world coverEvocation IDs referenced in site/js/worlds.js so Home renders immediately from core."""
    worlds_js = Path(site_dir) / "js/worlds.js"
    if not worlds_js.is_file():
        return set()
    text = worlds_js.read_text(encoding="utf-8")
    return set(re.findall(r"coverEvocation:\s*['\"]([^'\"]+)['\"]", text))
