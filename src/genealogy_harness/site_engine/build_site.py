"""Generic offline-capable Family Ledger site builder for any genealogy-harness archive."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from genealogy_harness.config import load_archive_config, resolve_archive_root, resolve_roots
from genealogy_harness.engine.export_gedcom import _redact_living_text, is_living_person

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _apply_living_redaction(
    people: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    *,
    cutoff_years: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    redacted_people: list[dict[str, Any]] = []
    living_names: list[str] = []
    for p in people:
        if is_living_person(p, cutoff_years=cutoff_years, assume_undated_living=False):
            nm = str(p.get("name") or "").strip()
            if nm:
                living_names.append(nm)
            redacted_people.append(
                {
                    "id": p.get("id"),
                    "name": "Living",
                    "living": True,
                    "sex": p.get("sex"),
                    "aliases": [],
                    "events": [],
                    "sources": [],
                }
            )
        else:
            redacted_people.append(p)
    living_names.sort(key=len, reverse=True)
    redacted_sources: list[dict[str, Any]] = []
    for s in sources:
        clean = {k: v for k, v in s.items() if k != "path"}
        if living_names:
            for field in ("title", "review", "citation"):
                if isinstance(clean.get(field), str):
                    clean[field] = _redact_living_text(clean[field], living_names)
        redacted_sources.append(clean)
    return redacted_people, redacted_sources


def build_generic_site(
    archive_root: Path | str | None = None,
    *,
    output_dir: Path | str | None = None,
    force_static: bool = False,
    redact_living: bool | None = None,
) -> dict[str, Any]:
    """Build a standalone, zero-dependency static Family Ledger site into build_output_root."""
    roots = resolve_roots(archive_root)
    root = roots.archive_root
    tree_path = root / "family/tree.json"
    sources_path = root / "family/sources.json"
    if not tree_path.is_file():
        raise FileNotFoundError(f"Missing canonical tree: {tree_path}")

    tree = json.loads(tree_path.read_text(encoding="utf-8"))
    sources_data = json.loads(sources_path.read_text(encoding="utf-8")) if sources_path.is_file() else {"sources": []}
    sources = sources_data.get("sources", []) if isinstance(sources_data, dict) else []
    cfg = load_archive_config(root, tree=tree)

    out = Path(output_dir).expanduser().resolve() if output_dir else roots.build_output_root
    out.mkdir(parents=True, exist_ok=True)

    # Copy generic static shell (index.html + styles.css + app.js) without overwriting custom archive overrides
    for fname in ("index.html", "styles.css", "app.js"):
        src_file = STATIC_DIR / fname
        dest_file = out / fname
        if src_file.is_file() and (force_static or not dest_file.exists()):
            shutil.copyfile(src_file, dest_file)

    cov_count = 0
    cov_path = root / "project/search-coverage.json"
    if cov_path.is_file():
        try:
            cov_count = len(json.loads(cov_path.read_text(encoding="utf-8")).get("entries", []))
        except (OSError, ValueError):
            pass

    do_redact = (
        redact_living
        if redact_living is not None
        else bool((cfg.get("privacy") or {}).get("redact_living_in_site", False))
    )
    cutoff = int((cfg.get("privacy") or {}).get("living_cutoff_years", 110))
    raw_people = tree.get("people", [])
    if do_redact:
        site_people, site_sources = _apply_living_redaction(raw_people, sources, cutoff_years=cutoff)
    else:
        site_people = raw_people
        site_sources = [{k: v for k, v in s.items() if k != "path"} for s in sources]

    payload = {
        "schema_version": 1,
        "updated": tree.get("updated", ""),
        "root": cfg["archive"].get("default_root") or tree.get("root", ""),
        "living_redacted": do_redact,
        "config": {
            "archive": cfg["archive"],
            "perspectives": cfg["perspectives"],
            "primary_root_ids": cfg["primary_root_ids"],
            "worlds": cfg["worlds"],
            "privacy": cfg["privacy"],
        },
        "stats": {
            "people": len(site_people),
            "relationships": len(tree.get("relationships", [])),
            "sources": len(site_sources),
            "coverage_entries": cov_count,
        },
        "people": site_people,
        "relationships": tree.get("relationships", []),
        "sources": site_sources,
    }
    js_blob = "window.FAMILY_DATA = " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";\n"
    (out / "data.js").write_text(js_blob, encoding="utf-8")
    return {"output_dir": str(out), **payload["stats"], "worlds": len(cfg["worlds"]), "living_redacted": do_redact}


def build_site(
    archive_root: Path | str | None = None,
    *,
    data_only: bool = False,
    output_dir: Path | str | None = None,
    force_static: bool = False,
    redact_living: bool | None = None,
    allow_custom_scripts: bool = False,
) -> dict[str, Any]:
    """Run archive-local site/build.py when explicitly trusted/enabled, else build the generic Family Ledger site."""
    root = resolve_archive_root(archive_root)
    cfg = load_archive_config(root)
    local_builder = root / "site/build.py"
    custom_allowed = allow_custom_scripts or bool((cfg.get("site") or {}).get("custom_builder", False))
    if local_builder.is_file() and custom_allowed and output_dir is None and redact_living is None:
        cmd = [sys.executable, str(local_builder)]
        if data_only:
            cmd.append("--data-only")
        subprocess.run(cmd, cwd=root, check=True)
        return {"output_dir": str(root / "site"), "mode": "archive_custom"}
    res = build_generic_site(
        root,
        output_dir=output_dir,
        force_static=force_static,
        redact_living=redact_living,
    )
    res["mode"] = "generic_ledger"
    return res
