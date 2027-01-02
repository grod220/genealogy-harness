"""CLI entrypoint for `genealogy` / `genealogy-harness`."""

from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any
import unicodedata

from . import __version__
from .config import (
    ARCHIVE_CONFIG_FILENAME,
    LOCAL_PORTALS_REL,
    load_archive_config,
    load_local_portals,
    resolve_archive_root,
    resolve_roots,
)
from .gedcom_import import import_gedcom_into_archive
from . import pii_guard
from .site_engine.build_site import build_site
from .site_engine.serve import serve_directory

ENGINE_DIR = Path(__file__).resolve().parent / "engine"

ENGINE_COMMANDS: dict[str, tuple[str, str]] = {
    "audit": ("tree_audit.py", "Run genealogical DAG, chronology, and epistemic audit"),
    "patch": ("tree_patch.py", "Validate and atomically apply a proposed-delta.json patch"),
    "claim": ("task_claim.py", "Claim/release research tasks or integration lock tokens"),
    "check-contrib": ("check_contribution.py", "Validate staged contributions and compute OCC merge plans"),
    "checkpoint": ("checkpoint.py", "Commit scoped research contribution files without touching other work"),
    "acquire": ("private_evidence.py", "Download, verify, and register local archival evidence files"),
    "coverage": ("search_log.py", "Query or validate negative/positive archival search coverage"),
    "disambiguate": ("disambiguate.py", "Check or manage namesake disambiguation exclusions"),
    "hypotheses": ("hypotheses.py", "Track discriminating tests for open genealogical hypotheses"),
    "film-map": ("film_map.py", "Look up or register mapped microfilm landmarks"),
    "portals": ("portal_status.py", "Check portal health, subscriptions, AIMD rate limits, and session slots"),
    "subscriptions": ("sub_budget.py", "Enforce AI subscription headroom caps, zero credit spillover, and provider load balancing"),
    "image-broker": ("image_broker.py", "Bounded per-job image delivery broker and per-frame evidence ledger"),
    "blind-stage": ("blind_stage.py", "Stage neutral-named, metadata-stripped copies of scans for blind second readings"),
    "wave-close": ("wave_ops.py", "Idempotent single-call wave closeout (acquire, stage, portal usage, lease release)"),
    "harvester": ("browser_shot_harvester.py", "Background screenshot mirror & eviction recovery for long browser sweeps"),
    "claim-verifier": ("claim_verifier.py", "Compile neutral verification packets and route blind second readings"),
    "intervals": ("interval_ledger.py", "Inspect canonical searched/remaining year and frame intervals"),
    "route": ("route_compiler.py", "Compile ranked archival research routes for a target person"),
    "ops-status": ("ops_status.py", "Inspect or serve the local read-only operations status monitor"),
    "blackboard": ("blackboard.py", "Manage local multi-agent leases and negative-band broadcasts"),
    "brief": ("brief_compiler.py", "Compile a bounded, token-budgeted dossier for one ancestor"),
    "variants": ("query_variants.py", "Generate historical spelling and OCR query variants"),
    "export-gedcom": ("export_gedcom.py", "Export canonical tree to GEDCOM 7.0 or 5.5.1 (optional --no-living)"),
    "antenati": ("antenati.py", "Fetch and register open Italian Antenati civil register scans"),
    "open-archives": ("open_archives.py", "Discover open primary archives, APIs/IIIF endpoints, and gated hosts across 30+ countries"),
    "check-updates": ("collection_updates.py", "Cross-reference newly updated archive collections against open tasks, ceilings, and frontier leaves"),
    "htr-search": ("htr_search.py", "Fuzzy multilingual HTR/OCR search across PAGE/ALTO XML, JSON, TXT with --known CSV recall canary"),
    "scan-tools": ("scan_tools.py", "Audit scan folders for missing/corrupt frames, stitch facing-page spreads, and cut provenance-linked crops"),
    "friction": ("friction_log.py", "Log structured workflow friction for harness self-improvement"),
}

_DELEGATABLE_ENGINE_MODULES = frozenset({
    "antenati.py",
    "blackboard.py",
    "blind_stage.py",
    "brief_compiler.py",
    "browser_shot_harvester.py",
    "check_contribution.py",
    "checkpoint.py",
    "claim_verifier.py",
    "collection_updates.py",
    "disambiguate.py",
    "epistemic.py",
    "export_gedcom.py",
    "film_map.py",
    "friction_log.py",
    "htr_search.py",
    "hypotheses.py",
    "image_broker.py",
    "interval_ledger.py",
    "open_archives.py",
    "ops_status.py",
    "portal_status.py",
    "private_evidence.py",
    "query_variants.py",
    "rolling_scheduler.py",
    "route_compiler.py",
    "scan_tools.py",
    "search_log.py",
    "session_guard.py",
    "site_build_lock.py",
    "sub_budget.py",
    "task_claim.py",
    "town_indexer.py",
    "tree_audit.py",
    "tree_patch.py",
    "wave_ops.py",
})

_DELEGATABLE_SITE_MODULES = frozenset({
    "data_chunks.py",
    "provenance.py",
    "serve.py",
    "style_check.py",
})


def _slug_id(name: str) -> str:
    nfkd = unicodedata.normalize("NFKD", name or "")
    folded = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    tokens = re.findall(r"[A-Za-z0-9]+", folded)
    if not tokens:
        return "rootPerson"
    base = tokens[0].lower() + "".join(t.capitalize() for t in tokens[1:])
    return base if base[0].isalpha() else "p" + base


def _extract_archive_flag(argv: list[str]) -> tuple[str | None, list[str]]:
    """Extract `--archive DIR` or `--archive=DIR` from anywhere in argv without losing other flags."""
    archive_arg: str | None = None
    cleaned: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--archive" and i + 1 < len(argv):
            archive_arg = argv[i + 1]
            i += 2
            continue
        if tok.startswith("--archive="):
            archive_arg = tok.split("=", 1)[1]
            i += 1
            continue
        cleaned.append(tok)
        i += 1
    return archive_arg, cleaned


def _run_engine_script(script_name: str, extra_args: list[str], archive: str | None) -> int:
    root = resolve_archive_root(archive)
    mod_name = f"genealogy_harness.engine.{Path(script_name).stem}"
    env = dict(os.environ)
    env["GENEALOGY_ARCHIVE_DIR"] = str(root)
    env["PYTHONSAFEPATH"] = "1"
    src_root = str(Path(__file__).resolve().parents[1])
    eng_path = str(ENGINE_DIR)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (src_root, eng_path, existing_pp) if p)
    proc = subprocess.run([sys.executable, "-m", mod_name, *extra_args], cwd=root, env=env)
    return proc.returncode


def _check_archive_drift(archive_root: Path) -> list[dict[str, Any]]:
    """Detect duplicated engine/site modules inside an archive that should be thin shims."""
    drifted: list[dict[str, Any]] = []
    for folder, names in (("tools", _DELEGATABLE_ENGINE_MODULES), ("site", _DELEGATABLE_SITE_MODULES)):
        base = archive_root / folder
        if not base.is_dir():
            continue
        for fname in sorted(names):
            cand = base / fname
            if not cand.is_file():
                continue
            text = cand.read_text(encoding="utf-8", errors="ignore")
            lines = text.splitlines()
            is_shim = "genealogy_harness" in text and len(lines) <= 40
            if not is_shim:
                drifted.append(
                    {
                        "path": f"{folder}/{fname}",
                        "lines": len(lines),
                        "status": "duplicated_copy",
                        "hint": f"Replace {folder}/{fname} with a thin delegation shim importing genealogy_harness",
                    }
                )
    return drifted


def _cmd_doctor(args: argparse.Namespace) -> int:
    roots = resolve_roots(args.archive)
    cfg = load_archive_config(roots.archive_root)
    local_portals = load_local_portals(roots.archive_root)
    drift = _check_archive_drift(roots.archive_root) if args.drift else []
    report: dict[str, Any] = {
        "harness_version": __version__,
        "python": sys.version.split()[0],
        "roots": {
            "engine_root": str(roots.engine_root),
            "archive_root": str(roots.archive_root),
            "local_state_root": str(roots.local_state_root),
            "build_output_root": str(roots.build_output_root),
        },
        "archive_config_found": cfg["config_path"] is not None,
        "harness_compat": cfg["harness_compat"],
        "harness_compat_ok": cfg["harness_compat_ok"],
        "harness_compat_message": cfg["harness_compat_message"],
        "archive_title": cfg["archive"]["title"],
        "default_root": cfg["archive"]["default_root"],
        "primary_root_ids": cfg["primary_root_ids"],
        "worlds_count": len(cfg["worlds"]),
        "secondary_roots_count": len(cfg["secondary_roots"]),
        "contributions_media_dir": cfg["paths"]["contributions_media_dir"],
        "local_subscriptions": sorted((local_portals.get("subscriptions") or {}).keys()),
        "browser_mode": (local_portals.get("preferences") or {}).get("browser_mode", "auto"),
    }
    if args.drift:
        report["drift"] = drift
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"genealogy-harness v{__version__} (Python {report['python']})")
        print(f"  engine_root      : {report['roots']['engine_root']}")
        print(f"  archive_root     : {report['roots']['archive_root']}")
        print(f"  local_state_root : {report['roots']['local_state_root']}")
        print(f"  build_output_root: {report['roots']['build_output_root']}")
        print(f"  archive_config   : {'present' if report['archive_config_found'] else 'auto-derived defaults'}")
        print(f"  harness_compat   : {report['harness_compat']} — {report['harness_compat_message']}")
        print(f"  title / root     : {report['archive_title']} ({report['default_root'] or 'unset'})")
        print(f"  worlds / 2nd     : {report['worlds_count']} worlds, {report['secondary_roots_count']} secondary roots")
        print(f"  evidence media   : {report['contributions_media_dir']}")
        print(f"  local portals    : {', '.join(report['local_subscriptions']) or '(none configured)'}")
        print(f"  browser_mode     : {report['browser_mode']}")
        if args.drift:
            if drift:
                print(f"  delegation drift : {len(drift)} duplicated module(s):")
                for item in drift:
                    print(f"    - {item['path']} ({item['lines']}L): {item['hint']}")
            else:
                print("  delegation drift : CLEAN (0 duplicated engine/site modules)")
    if not cfg["harness_compat_ok"]:
        return 1
    if args.drift and drift:
        return 1
    return 0


def _cmd_config(args: argparse.Namespace) -> int:
    cfg = load_archive_config(args.archive)
    print(json.dumps(cfg, indent=2, ensure_ascii=False))
    return 0


def _init_git_repo(target: Path) -> bool:
    if not shutil.which("git"):
        sys.stderr.write("Warning: `git` not found on PATH; skipping repository initialization.\n")
        return False
    proc = subprocess.run(["git", "init", "-q", "-b", "main"], cwd=target, capture_output=True, text=True)
    if proc.returncode == 0:
        return True
    # Fallback for Git < 2.28 where `git init -b` is unavailable
    subprocess.run(["git", "init", "-q"], cwd=target, check=True)
    subprocess.run(["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=target, check=True)
    return True


def _cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.path).expanduser().resolve()
    existing_canonical = [
        rel
        for rel in (
            ARCHIVE_CONFIG_FILENAME,
            "family/tree.json",
            "family/sources.json",
            "project/search-coverage.json",
            "project/hypotheses.json",
            "project/disambiguation.json",
            "project/frontier-ceilings.json",
            "project/research-leads.md",
            "AGENTS.md",
        )
        if (target / rel).exists()
    ]
    if existing_canonical and not args.force:
        sys.stderr.write(
            f"Archive already has existing files at {target} ({', '.join(existing_canonical)}); "
            "pass --force to back up and overwrite.\n"
        )
        return 1

    # Validate external intake files BEFORE creating scaffold directories (avoid half-built directories on error)
    gedcom_path: Path | None = None
    notes_path: Path | None = None
    if args.gedcom:
        gedcom_path = Path(args.gedcom).expanduser().resolve()
        if not gedcom_path.is_file():
            sys.stderr.write(f"Error: GEDCOM file not found: {gedcom_path}\n")
            return 1
    if args.notes:
        notes_path = Path(args.notes).expanduser().resolve()
        if not notes_path.is_file():
            sys.stderr.write(f"Error: notes file not found: {notes_path}\n")
            return 1

    today = date.today().isoformat()
    existed_before = target.exists()

    try:
        target.mkdir(parents=True, exist_ok=True)
        for rel in ("family", "project", "notes", "documents/contributions", "research/contributions", ".ledger/local"):
            (target / rel).mkdir(parents=True, exist_ok=True)

        # Back up any existing canonical files before --force replacement
        if existing_canonical and args.force:
            from datetime import datetime, timezone
            import uuid

            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
            backup_dir = target / ".ledger/local/backups" / f"init-{stamp}"
            for rel in existing_canonical:
                src_f = target / rel
                if src_f.is_file():
                    dst_f = backup_dir / rel
                    dst_f.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_f, dst_f)

        notes_rel: str | None = None
        if notes_path is not None:
            dest_notes = target / "notes" / notes_path.name
            shutil.copyfile(notes_path, dest_notes)
            notes_rel = f"notes/{notes_path.name}"

        if gedcom_path is not None:
            ged_info = import_gedcom_into_archive(
                gedcom_path,
                target,
                root_name=args.root_name,
                force=bool(args.force) or not (target / "family/tree.json").exists(),
            )
            root_id = ged_info["root"]
            focal_name = ged_info["root_name"]
            if notes_rel:
                # Attach initial notes/transcript file as an additional source when both --gedcom and --notes are passed
                sources_file = target / "family/sources.json"
                sdata = json.loads(sources_file.read_text(encoding="utf-8"))
                next_num = len(sdata.get("sources", [])) + 1
                sdata.setdefault("sources", []).append(
                    {
                        "id": f"S{next_num:03d}",
                        "title": f"Initial family intake notes ({today})",
                        "type": "family recollection",
                        "path": notes_rel,
                        "review": "Attached during archive initialization alongside GEDCOM import.",
                    }
                )
                sources_file.write_text(json.dumps(sdata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        else:
            focal_name = args.root_name or "Archive Owner"
            root_id = args.root_id or _slug_id(focal_name)
            tree = {
                "schema_version": 2,
                "updated": today,
                "root": root_id,
                "description": f"Private evidence-linked family archive ({args.title}).",
                "people": [
                    {
                        "id": root_id,
                        "name": focal_name,
                        "branch": "self",
                        "living": True,
                        "aliases": [],
                        "events": [],
                        "sources": ["S001"],
                    }
                ],
                "relationships": [],
            }
            src_entry: dict[str, Any] = {
                "id": "S001",
                "title": f"Initial family intake notes ({today})",
                "type": "family recollection",
                "review": "Seeded during archive initialization; verify claims against primary records.",
            }
            if notes_rel:
                src_entry["path"] = notes_rel
            sources = {"updated": today, "sources": [src_entry]}
            (target / "family/tree.json").write_text(json.dumps(tree, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            (target / "family/sources.json").write_text(json.dumps(sources, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception as exc:
        if not existed_before and target.exists():
            shutil.rmtree(target, ignore_errors=True)
        sys.stderr.write(f"Error initializing archive: {exc}\n")
        return 1

    cfg = {
        "schema_version": 1,
        "harness_compat": ">=0.2,<1.0",
        "archive": {
            "title": args.title,
            "subtitle": args.subtitle or f"{focal_name} Family Archive",
            "default_root": root_id,
        },
        "perspectives": [{"id": root_id, "label": focal_name.split()[0], "tier": "primary_bio"}],
        "secondary_roots": [],
        "thin_bio_anchors": [],
        "worlds": [],
        "paths": {"contributions_media_dir": "documents/contributions"},
        "privacy": {"living_cutoff_years": 110},
    }
    gitignore = "\n".join(
        [
            ".DS_Store",
            "__pycache__/",
            "*.pyc",
            ".env",
            ".env.*",
            "/.ledger/",
            "/.cache/",
            "/.playwright-cli/",
            "/.playwright-mcp/",
            "*.har",
            "cookies*.json",
            "/dna/",
            "/documents/**",
            "!/documents/**/",
            "!/documents/**/*.md",
            "!/documents/**/provenance.json",
            "/site/data.js",
            "/site/data-*.js",
            "/family/index.html",
            "/project/portal-status.json",
            "/project/.*.lock",
            "",
        ]
    )
    agents_md = f"""# {args.title} — Genealogy Research Agent Playbook

This private family archive is powered by `genealogy-harness` (CLI: `genealogy`).

## Day-0 Intake (Prompt, GEDCOM, or Oral-History Recording)
If the user begins with a free-form story, family memory, or interview transcript:
1. Save raw notes or transcript under `notes/` (keep audio/video originals under `documents/` — gitignored).
2. Extract people, dates, places, and relationships into a staged `research/contributions/<run-id>/proposed-delta.json` tagged `status: "likely", basis: "family_memory"` (never `verified` until corroborated by primary records).
3. Validate via `genealogy patch <delta.json> --dry-run --auto-ids`, claim the integration lock (`genealogy claim claim integration --owner agent`), apply with `--token <TOKEN>`, release the claim, and rebuild the site (`genealogy build-site`).

## Core Rules
1. **Epistemic integrity:** Read original records before promoting claims. Separate confidence (`verified`, `documented`, `strongly_supported`, `likely`, `candidate`, `disputed`) from evidence basis (`original_record`, `parish_transcription`, `indirect_records`, `family_memory`, `secondary_compilation`). Never copy unverified user trees as proof.
2. **Never commit secrets or originals:** Credentials, cookies, raw DNA (`/dna/`), local scans (`/documents/`), browser artifacts, and local portal state (`/.ledger/`, `project/portal-status.json`) stay strictly local.
3. **Log every sweep (especially negative ones):** Before searching a film or register, check `genealogy coverage check` and `genealogy disambiguate check` so you never repeat exhausted searches.
4. **Stage & integrate deltas cleanly:** Write proposed updates into `research/contributions/<run-id>/proposed-delta.json`, validate via `genealogy patch <file> --dry-run --auto-ids`, claim `integration` (`genealogy claim claim integration --owner <agent>`) on `main`, apply with `--token <TOKEN> --mark-integrated`, then release (`genealogy claim release integration --token <TOKEN>`).
5. **Respectful 3-mode browser access:**
   - *Mode 1 (Built-in browser agent, e.g. Antigravity):* Use your signed-in browser directly, honoring `genealogy portals` pacing & cooldowns.
   - *Mode 2 (Playwright / Chrome DevTools MCP, e.g. Claude Code / Codex):* Attach to the user's signed-in browser session—never replay cookies or bypass CAPTCHAs/WAFs.
   - *Mode 3 (Open-Archives + Human-in-the-loop):* Sweep free open archives via CLI/HTTP (`genealogy open-archives lookup <place>`, `genealogy open-archives check <url>`, `genealogy antenati`, etc.) and present exact commercial portal URLs for the user to inspect manually.
6. **AI subscription headroom & load balancing:** Never exhaust an AI subscription window to `0%` or spill into paid credits during autonomous waves. Enforce the `90%` hard cap (`>= 10%` interactive reserve) via `genealogy subscriptions recommend` and dynamically shift open-archive worker load to the highest-headroom provider (e.g., Gemini when Codex is capped/throttled).

## Daily Commands
- `genealogy doctor` — inspect archive config, compatibility, and local portal state
- `genealogy portals preflight` — check portal health, subscriptions, and pacing budgets
- `genealogy open-archives lookup <place>` — find free open national/regional archives & skip WAF/PoW-gated hosts
- `genealogy subscriptions recommend` — check AI subscription headroom caps and provider load-balance focus
- `genealogy audit --strict --compact` — verify tree chronology and DAG integrity
- `genealogy brief --person <id>` — compile a bounded dossier for one ancestor
- `genealogy claim claim integration --owner <agent>` — acquire integration write lock on `main`
- `genealogy patch <delta.json> --dry-run --auto-ids` — validate a structured patch
- `genealogy build-site && genealogy serve --open` — preview your local Family Ledger website
"""
    claude_md = "# Genealogy Archive Instructions\n\n@AGENTS.md\n"
    local_portals = {
        "schema_version": 1,
        "subscriptions": {},
        "preferences": {"browser_mode": "auto"},
    }

    (target / ARCHIVE_CONFIG_FILENAME).write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (target / "project/search-coverage.json").write_text(json.dumps({"schema_version": 1, "entries": []}, indent=2) + "\n", encoding="utf-8")
    (target / "project/disambiguations.json").write_text(json.dumps({"schema_version": 1, "entries": []}, indent=2) + "\n", encoding="utf-8")
    (target / "project/hypotheses.json").write_text(json.dumps({"schema_version": 1, "hypotheses": []}, indent=2) + "\n", encoding="utf-8")
    (target / "project/frontier-ceilings.json").write_text(json.dumps({"schema_version": 1, "ceilings": []}, indent=2) + "\n", encoding="utf-8")
    (target / "project/tasks.json").write_text(json.dumps({"schema_version": 1, "tasks": []}, indent=2) + "\n", encoding="utf-8")
    (target / "project/research-leads.md").write_text("# Research Leads\n\n", encoding="utf-8")
    (target / ".gitignore").write_text(gitignore, encoding="utf-8")
    (target / "AGENTS.md").write_text(agents_md, encoding="utf-8")
    (target / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
    (target / LOCAL_PORTALS_REL).write_text(json.dumps(local_portals, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    site_info = build_site(target)
    if not args.no_git and not (target / ".git").exists():
        _init_git_repo(target)

    print(f"Initialized private family archive at {target}")
    print(f"  root person : {focal_name} ({root_id})")
    print(f"  site built  : {site_info['output_dir']} ({site_info.get('people', '?')} people, {site_info.get('worlds', 0)} worlds)")
    print(f"  next step   : cd {target} && genealogy serve --open")
    return 0


def _cmd_import_gedcom(args: argparse.Namespace) -> int:
    root = resolve_archive_root(args.archive)
    try:
        info = import_gedcom_into_archive(
            Path(args.gedcom).expanduser().resolve(),
            root,
            root_name=args.root_name,
            force=args.force,
        )
    except (FileExistsError, FileNotFoundError, ValueError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1
    print(json.dumps(info, indent=2))
    return 0


def _cmd_build_site(args: argparse.Namespace) -> int:
    redact = True if args.redact_living else (False if args.include_living else None)
    res = build_site(
        args.archive,
        data_only=args.data_only,
        output_dir=args.out,
        force_static=args.force_static,
        redact_living=redact,
        allow_custom_scripts=args.allow_custom_scripts,
    )
    print(json.dumps(res, indent=2))
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    roots = resolve_roots(args.archive)
    cfg = load_archive_config(roots.archive_root)
    local_serve = roots.archive_root / "site/serve.py"
    custom_allowed = args.allow_custom_scripts or bool((cfg.get("site") or {}).get("custom_server", False))
    if local_serve.is_file() and custom_allowed:
        cmd = [sys.executable, str(local_serve), "--port", str(args.port)]
        if args.open:
            cmd.append("--open")
        return subprocess.call(cmd, cwd=roots.archive_root)
    site_dir = roots.build_output_root
    if args.rebuild or not (site_dir / "data.js").is_file():
        build_site(roots.archive_root, output_dir=site_dir)
    return serve_directory(
        site_dir,
        roots.archive_root / "documents",
        port=args.port,
        open_browser=args.open,
    )


def _format_engine_epilog() -> str:
    lines = ["Research engine subcommands (accept `--archive DIR` or `--archive=DIR` anywhere):"]
    for name in sorted(ENGINE_COMMANDS):
        lines.append(f"  {name:<15} {ENGINE_COMMANDS[name][1]}")
    lines.append(f"  {'stage':<15} Deterministically stage a contribution (report.md + proposed-delta.json) and validate")
    lines.append(f"  {'occ-drain':<15} Atomically drain verified conflict-free OCC singletons on main")
    lines.append(f"  {'mcp-serve':<15} Run the read-only stdio MCP server for local archive queries")
    lines.append(f"  {'telemetry':<15} Timestamped per-turn multi-provider token burn telemetry (`telemetry burn`)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    # Support `--archive DIR <engine-cmd> ...` as well as `<engine-cmd> ... --archive DIR`
    archive_global, cleaned_argv = _extract_archive_flag(raw_argv)
    if cleaned_argv and cleaned_argv[0] in ENGINE_COMMANDS:
        cmd_name = cleaned_argv[0]
        rest = cleaned_argv[1:]
        return _run_engine_script(ENGINE_COMMANDS[cmd_name][0], rest, archive_global)
    if cleaned_argv and cleaned_argv[0] == "stage":
        from .engine import wave_ops as _wave_ops

        rest = list(cleaned_argv[1:])
        if archive_global:
            rest = ["--archive", archive_global, *rest]
        return _wave_ops.main_stage(rest)
    if cleaned_argv and cleaned_argv[0] == "occ-drain":
        from .engine import wave_ops as _wave_ops

        rest = list(cleaned_argv[1:])
        if archive_global:
            rest = ["--archive", archive_global, *rest]
        return _wave_ops.main_occ_drain(rest)
    if cleaned_argv and cleaned_argv[0] == "mcp-serve":
        from . import mcp_server as _mcp_server

        rest = list(cleaned_argv[1:])
        if archive_global:
            rest = ["--archive", archive_global, *rest]
        return _mcp_server.main(rest)
    if cleaned_argv and cleaned_argv[0] == "telemetry":
        from .telemetry import burn as _telemetry_burn

        return _telemetry_burn.main(cleaned_argv[1:])

    parser = argparse.ArgumentParser(
        prog="genealogy",
        description="genealogy-harness CLI — evidence-first genealogy research engine & Family Ledger builder",
        epilog=_format_engine_epilog(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"genealogy-harness {__version__}")
    parser.add_argument("--archive", default=None, help="Path to private archive root (optional global flag)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Inspect engine/archive/local roots, compatibility, and active config")
    p_doc.add_argument("--archive", default=None, help="Path to private archive root")
    p_doc.add_argument("--drift", action="store_true", help="Check for duplicated engine/site files that should delegate to genealogy-harness")
    p_doc.add_argument("--json", action="store_true", help="Emit JSON output")
    p_doc.set_defaults(func=_cmd_doctor)

    p_cfg = sub.add_parser("config", help="Print resolved archive.config.json (with auto-derived defaults)")
    p_cfg.add_argument("--archive", default=None, help="Path to private archive root")
    p_cfg.set_defaults(func=_cmd_config)

    p_init = sub.add_parser("init", help="Scaffold a new private family archive repository")
    p_init.add_argument("path", help="Destination directory for the new private archive")
    p_init.add_argument("--title", default="The Family Ledger", help="Archive title")
    p_init.add_argument("--subtitle", default="", help="Archive subtitle")
    p_init.add_argument("--root-name", default=None, help="Full name of the initial focal person (inferred from GEDCOM when --gedcom is set)")
    p_init.add_argument("--root-id", default="", help="Optional stable person ID for the focal person")
    p_init.add_argument("--gedcom", default=None, help="Optional GEDCOM (.ged) file to seed the archive")
    p_init.add_argument("--notes", default=None, help="Optional initial notes/transcript file to attach as a source")
    p_init.add_argument("--no-git", action="store_true", help="Skip `git init`")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing scaffold files")
    p_init.set_defaults(func=_cmd_init)

    p_ged = sub.add_parser("import-gedcom", help="Import a GEDCOM file into an existing archive")
    p_ged.add_argument("gedcom", help="Path to .ged file")
    p_ged.add_argument("--archive", default=None, help="Path to private archive root")
    p_ged.add_argument("--root-name", default=None, help="Preferred focal person name")
    p_ged.add_argument("--force", action="store_true", help="Back up and overwrite existing family/tree.json")
    p_ged.set_defaults(func=_cmd_import_gedcom)

    p_bs = sub.add_parser("build-site", help="Build the offline Family Ledger static site")
    p_bs.add_argument("--archive", default=None, help="Path to private archive root")
    p_bs.add_argument("--out", default=None, help="Optional custom output directory")
    p_bs.add_argument("--data-only", action="store_true", help="Fast data-only rebuild (custom archive builders)")
    p_bs.add_argument("--force-static", action="store_true", help="Overwrite static shell files (index.html/styles.css/app.js)")
    p_bs.add_argument("--redact-living", action="store_true", help="Redact living individuals from generated data.js")
    p_bs.add_argument("--include-living", action="store_true", help="Include living individuals in owner-local data.js")
    p_bs.add_argument("--allow-custom-scripts", action="store_true", help="Allow executing archive-local site/build.py")
    p_bs.set_defaults(func=_cmd_build_site)

    p_srv = sub.add_parser("serve", help="Serve the local Family Ledger on 127.0.0.1")
    p_srv.add_argument("--archive", default=None, help="Path to private archive root")
    p_srv.add_argument("--port", type=int, default=8765, help="Loopback port (default 8765)")
    p_srv.add_argument("--open", action="store_true", help="Open the local edition in your default browser")
    p_srv.add_argument("--rebuild", action="store_true", help="Rebuild data.js before serving")
    p_srv.add_argument("--allow-custom-scripts", action="store_true", help="Allow executing archive-local site/serve.py")
    p_srv.set_defaults(func=_cmd_serve)

    p_pii = sub.add_parser("pii-check", help="Scan a directory, git history, .whl, or .tar.gz for PII/secrets")
    p_pii.add_argument("target", nargs="?", default=".", help="Directory, .whl, or .tar.gz file to scan")
    p_pii.add_argument("--denylist", default=None, help="Optional private denylist file")
    p_pii.add_argument("--staged", action="store_true", help="Scan git-staged index blobs only")
    p_pii.add_argument("--history", action="store_true", help="Scan reachable git commits and blobs")
    p_pii.add_argument("--rev-range", default=None, help="Optional git revision range for --history (e.g. origin/main..HEAD)")
    p_pii.add_argument("--export-denylist", default=None, help="Generate a rarity-filtered denylist from TARGET archive")

    args = parser.parse_args(cleaned_argv)
    if getattr(args, "archive", None) is None and archive_global is not None:
        args.archive = archive_global

    if args.command == "pii-check":
        pii_argv = [args.target]
        if args.denylist:
            pii_argv += ["--denylist", args.denylist]
        if args.staged:
            pii_argv.append("--staged")
        if args.history:
            pii_argv.append("--history")
        if args.rev_range:
            pii_argv += ["--rev-range", args.rev_range]
        if args.export_denylist:
            pii_argv += ["--export-denylist", args.export_denylist]
        return pii_guard.main(pii_argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
