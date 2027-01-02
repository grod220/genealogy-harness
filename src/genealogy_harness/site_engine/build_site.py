"""Generic offline-capable Family Ledger site builder for any genealogy-harness archive."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from genealogy_harness.config import load_archive_config, resolve_archive_root, resolve_roots
from genealogy_harness.engine.export_gedcom import (
    _collect_living_name_variants,
    _redact_living_text,
    is_living_person,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
_PRIVATE_DATA_CHUNKS = (
    "data-sources.js",
    "data-documents.js",
    "data-research.js",
    "data-portraits.js",
    "data-collection.js",
    "data-stories.js",
    "data-progress.js",
    "data-evocations.js",
)
_PRIVATE_SOURCE_KEYS = frozenset({"path", "local_path", "file", "files", "local_file", "local_files", "localFile"})


def _scrub_obj_strings(obj: Any, living_names: list[str]) -> Any:
    if not living_names:
        return obj
    if isinstance(obj, str):
        return _redact_living_text(obj, living_names)
    if isinstance(obj, list):
        return [_scrub_obj_strings(item, living_names) for item in obj]
    if isinstance(obj, dict):
        return {k: _scrub_obj_strings(v, living_names) for k, v in obj.items()}
    return obj


def _apply_living_redaction(
    people: list[dict[str, Any]],
    relationships: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    *,
    cutoff_years: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, str], list[str]]:
    """Build a privacy-safe public projection with opaque IDs for living people and scrubbed prose."""
    living_by_id: dict[str, bool] = {}
    opaque_id_map: dict[str, str] = {}
    living_counter = 0
    for p in people:
        pid = str(p.get("id") or "")
        is_liv = is_living_person(p, cutoff_years=cutoff_years, assume_undated_living=True)
        living_by_id[pid] = is_liv
        if is_liv:
            living_counter += 1
            opaque_id_map[pid] = f"living-{living_counter:04d}"

    living_names = _collect_living_name_variants(
        people, lambda p: living_by_id.get(str(p.get("id") or ""), True)
    )

    used_sids: set[str] = set()
    redacted_people: list[dict[str, Any]] = []
    for p in people:
        pid = str(p.get("id") or "")
        if living_by_id.get(pid, True):
            redacted_people.append(
                {
                    "id": opaque_id_map[pid],
                    "name": "Living",
                    "living": True,
                    "sex": p.get("sex"),
                    "aliases": [],
                    "events": [],
                    "sources": [],
                }
            )
        else:
            clean_p = dict(p)
            for s in clean_p.get("sources") or []:
                used_sids.add(str(s))
            for ev in clean_p.get("events") or []:
                if not isinstance(ev, dict):
                    continue
                if ev.get("source"):
                    used_sids.add(str(ev["source"]))
                for s in ev.get("sources") or []:
                    used_sids.add(str(s))
            # Scrub ALL arbitrary string fields on deceased records (role_label, aliases, branch, summaries, notes, etc.)
            saved_id = clean_p.get("id")
            clean_p = _scrub_obj_strings(clean_p, living_names)
            clean_p["id"] = saved_id
            redacted_people.append(clean_p)

    redacted_rels: list[dict[str, Any]] = []
    for r in relationships:
        rc = dict(r)
        touches_living = False
        for k in ("parent", "child", "person1", "person2", "shared_parent"):
            val = rc.get(k)
            if isinstance(val, str) and val in opaque_id_map:
                rc[k] = opaque_id_map[val]
                touches_living = True
        if touches_living:
            rc = {
                k: v
                for k, v in rc.items()
                if k in {"type", "parent", "child", "person1", "person2", "shared_parent", "parent_kind", "sibling_kind", "status"}
            }
            rc["sources"] = []
        else:
            if rc.get("source"):
                used_sids.add(str(rc["source"]))
            for s in rc.get("sources") or []:
                used_sids.add(str(s))
        rc = _scrub_obj_strings(rc, living_names)
        redacted_rels.append(rc)

    redacted_sources: list[dict[str, Any]] = []
    for s in sources:
        sid = str(s.get("id") or "")
        if sid and sid not in used_sids:
            continue
        clean = {k: v for k, v in s.items() if k not in _PRIVATE_SOURCE_KEYS}
        clean = _scrub_obj_strings(clean, living_names)
        redacted_sources.append(clean)
    return redacted_people, redacted_rels, redacted_sources, opaque_id_map, living_names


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
    raw_rels = tree.get("relationships", [])
    opaque_id_map: dict[str, str] = {}
    living_names: list[str] = []
    if do_redact:
        # Refuse writing redacted output into an archive's live private custom-site directory
        if output_dir is None and any((out / f).is_file() for f in ("catalog.json", "readings.json", "build.py")):
            raise ValueError(
                f"Refusing to write redacted site into private custom site directory {out}; "
                "pass --out <clean-directory> so private chunks/assets are never co-located."
            )
        # Remove any stale private chunk bundles from previous unredacted builds
        for chunk in _PRIVATE_DATA_CHUNKS:
            (out / chunk).unlink(missing_ok=True)
        site_people, site_rels, site_sources, opaque_id_map, living_names = _apply_living_redaction(
            raw_people, raw_rels, sources, cutoff_years=cutoff
        )
    else:
        site_people = raw_people
        site_rels = raw_rels
        site_sources = [{k: v for k, v in s.items() if k != "path"} for s in sources]

    def _remap_id(val: Any) -> Any:
        return opaque_id_map.get(str(val), val) if do_redact and isinstance(val, str) else val

    pub_perspectives = []
    for per in cfg["perspectives"]:
        pc = dict(per)
        if do_redact and str(pc.get("id") or "") in opaque_id_map:
            pc["id"] = opaque_id_map[str(pc["id"])]
            pc["label"] = "Living"
        pub_perspectives.append(pc)
    pub_primary_roots = [_remap_id(r) for r in cfg["primary_root_ids"]]
    pub_root = _remap_id(cfg["archive"].get("default_root") or tree.get("root", ""))
    pub_archive_cfg = dict(cfg["archive"])
    if do_redact:
        pub_archive_cfg["default_root"] = pub_root
        for k in ("title", "subtitle"):
            if isinstance(pub_archive_cfg.get(k), str):
                pub_archive_cfg[k] = _redact_living_text(pub_archive_cfg[k], living_names)
    opaque_lower_map = {k.lower(): v for k, v in opaque_id_map.items()}
    pub_worlds = []
    for w in cfg["worlds"]:
        wc = dict(w)
        if do_redact:
            if isinstance(wc.get("id"), str) and wc["id"].lower() in opaque_lower_map:
                wc["id"] = opaque_lower_map[wc["id"].lower()]
            if isinstance(wc.get("side"), str):
                wc["side"] = _remap_id(wc["side"])
            if isinstance(wc.get("anchors"), list):
                wc["anchors"] = [_remap_id(a) for a in wc["anchors"]]
            if isinstance(wc.get("progress_roots"), list):
                new_pr = []
                for pr in wc["progress_roots"]:
                    if isinstance(pr, dict):
                        prc = dict(pr)
                        if isinstance(prc.get("id"), str):
                            prc["id"] = _remap_id(prc["id"])
                        new_pr.append(prc)
                    else:
                        new_pr.append(_remap_id(pr))
                wc["progress_roots"] = new_pr
        pub_worlds.append(_scrub_obj_strings(wc, living_names) if do_redact else wc)

    payload = {
        "schema_version": 1,
        "updated": tree.get("updated", ""),
        "root": pub_root,
        "living_redacted": do_redact,
        "config": {
            "archive": pub_archive_cfg,
            "perspectives": pub_perspectives,
            "primary_root_ids": pub_primary_roots,
            "worlds": pub_worlds,
            "privacy": cfg["privacy"],
        },
        "stats": {
            "people": len(site_people),
            "relationships": len(site_rels),
            "sources": len(site_sources),
            "coverage_entries": cov_count,
        },
        "people": site_people,
        "relationships": site_rels,
        "sources": site_sources,
    }
    js_blob = "window.FAMILY_DATA = " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";\n"
    (out / "data.js").write_text(js_blob, encoding="utf-8")
    return {"output_dir": str(out), **payload["stats"], "worlds": len(pub_worlds), "living_redacted": do_redact}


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
    cfg_redact = bool((cfg.get("privacy") or {}).get("redact_living_in_site", False))
    wants_redact = redact_living if redact_living is not None else cfg_redact
    if local_builder.is_file() and custom_allowed and output_dir is None and not wants_redact:
        cmd = [sys.executable, str(local_builder)]
        if data_only:
            cmd.append("--data-only")
        subprocess.run(cmd, cwd=root, check=True)
        return {"output_dir": str(root / "site"), "mode": "archive_custom"}
    res = build_generic_site(
        root,
        output_dir=output_dir,
        force_static=force_static,
        redact_living=wants_redact,
    )
    res["mode"] = "generic_ledger"
    return res
