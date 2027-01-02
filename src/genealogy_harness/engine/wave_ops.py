#!/usr/bin/env python3
"""Deterministic wave closeout and contribution staging helpers (general harness engine).

Replaces repetitive multi-call coordinator/worker plumbing (`write_file` report +
`write_file` delta + `tree_patch --dry-run` + `check_contribution --strict` +
`private_evidence acquire` + `portal_status record-usage` + `blackboard release` +
next-wave `start-session`/`lease`) with single-call, schema-validated, idempotent CLIs.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from genealogy_harness.engine import integrity
from genealogy_harness.config import contributions_media_dir, resolve_archive_root
from genealogy_harness.engine import blackboard, check_contribution, portal_status, private_evidence, tree_patch
from genealogy_harness.filelock import exclusive_lock

# Accept camelCase person-bearing Codex job IDs as well as lowercase claim IDs.
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]+$")
_SAFE_ASCII_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_DELTA_KEYS = integrity.OPERATIONS


def _today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sanitize_ascii_filename(name: str) -> str:
    """Validate that an evidence filename is a plain ASCII basename (no paths, spaces, or non-ASCII)."""
    clean = str(name or "").strip()
    if not clean or Path(clean).name != clean or not _SAFE_ASCII_NAME_RE.match(clean):
        raise ValueError(
            f"Invalid evidence filename '{name}': must be a plain ASCII basename matching [A-Za-z0-9][A-Za-z0-9._-]*."
        )
    return clean


def _normalize_delta(raw_delta: dict[str, Any], *, run_id: str) -> dict[str, Any]:
    """Fill safe deterministic defaults (`id='auto'`, `checked_date`, `run_id`) without altering claims."""
    integrity.validate_shape(raw_delta)
    today = _today_iso()
    out = {k: v for k, v in raw_delta.items() if k in integrity.METADATA}
    for key in _DELTA_KEYS:
        if key not in raw_delta or raw_delta[key] is None:
            continue
        val = raw_delta[key]
        if not isinstance(val, list):
            raise ValueError(f"Delta field '{key}' must be a list.")
        items: list[dict[str, Any]] = []
        for idx, item in enumerate(val):
            if not isinstance(item, dict):
                raise ValueError(f"Delta {key}[{idx}] must be an object.")
            copy = dict(item)
            if key == "add_sources":
                copy.setdefault("id", "auto")
                stype = str(copy.get("type") or "").strip()
                if stype and stype not in tree_patch.CANONICAL_SOURCE_TYPES:
                    allowed = ", ".join(sorted(tree_patch.CANONICAL_SOURCE_TYPES))
                    raise ValueError(
                        f"add_sources[{idx}] has non-canonical type '{stype}' (allowed: {allowed})."
                    )
                if copy.get("path"):
                    base = Path(str(copy["path"])).name
                    if not base or str(copy["path"]).endswith("/"):
                        raise ValueError(f"add_sources[{idx}].path must point to a specific file, not a directory.")
            elif key == "add_coverage":
                st_low = str(copy.get("status") or "").strip().lower()
                if st_low in ("exhausted_negative", "gap_confirmed") and str(copy.get("evidence_level") or "").strip().lower() != "full_read":
                    raise ValueError(
                        f"add_coverage[{idx}] status='{st_low}' requires an explicit evidence_level "
                        "('full_read' to claim negative exhaustion)."
                    )
                copy.setdefault("id", "auto")
                copy.setdefault("run_id", run_id)
                copy.setdefault("checked_date", today)
            elif key == "add_ceilings":
                copy.setdefault("run_id", run_id)
                if str(copy.get("evidence_level") or "").strip().lower() != "full_read":
                    raise ValueError(
                        f"add_ceilings[{idx}] requires an explicit evidence_level ('full_read' to log a verified ceiling)."
                    )
            elif key in ("add_disambiguations", "add_hypotheses", "add_leads"):
                copy.setdefault("id", "auto")
            items.append(copy)
        out[key] = items
    return out


def _render_report_md(spec: dict[str, Any], delta: dict[str, Any], *, run_id: str) -> str:
    title = str(spec.get("title") or f"Contribution Report — {run_id}").strip()
    summary = str(spec.get("summary") or "").strip()
    lineage = str(spec.get("lineage") or "").strip()
    outcome = str(spec.get("outcome") or "").strip()
    handoff = str(spec.get("handoff") or "").strip()
    findings = spec.get("findings") or []
    new_leads = spec.get("new_leads") or []

    lines = [f"# {title}", ""]
    lines.append(f"- **Run ID:** `{run_id}`")
    lines.append(f"- **Date (UTC):** `{_today_iso()}`")
    if lineage:
        lines.append(f"- **Lineage / Target:** {lineage}")
    if outcome:
        lines.append(f"- **Outcome:** {outcome}")
    lines.append("")

    if summary:
        lines.extend(["## Summary", "", summary, ""])

    if findings:
        lines.extend(["## Findings & Literal Readings", ""])
        for item in findings:
            lines.append(f"- {item}")
        lines.append("")

    counts = {k: len(v) for k, v in delta.items() if isinstance(v, list) and v}
    lines.extend(["## Staged Delta Summary", ""])
    if counts:
        for k, cnt in counts.items():
            lines.append(f"- `{k}`: {cnt}")
    else:
        lines.append("- No tree/registry delta items staged.")
    lines.append("")

    lines.extend(["## New leads", ""])
    if new_leads:
        for lead in new_leads:
            lines.append(f"- {lead}")
    else:
        lines.append("None identified.")
    lines.append("")

    lines.extend(["## Handoff", "", handoff or "Ready for integration.", ""])

    return "\n".join(lines).rstrip() + "\n"


def stage_contribution(
    spec: dict[str, Any],
    *,
    root: Path | str | None = None,
    dry_run_patch: bool = True,
    run_check: bool = True,
    strict_check: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Deterministically stage `report.md`, `proposed-delta.json`, optional `second-reading.md`, and validate."""
    archive_root = resolve_archive_root(root)
    run_id = str(spec.get("run_id") or "").strip()
    if not _RUN_ID_RE.match(run_id):
        raise ValueError(f"Invalid run_id '{run_id}': must match [A-Za-z0-9][A-Za-z0-9_-]+.")

    envelope = {"run_id", "title", "lineage", "outcome", "summary", "handoff", "findings",
                "new_leads", "second_reading_md", "report_md", "delta"}
    flat = {k: v for k, v in spec.items() if k not in envelope}
    if "delta" in spec and flat:
        raise ValueError("Do not mix nested and top-level delta fields")
    raw_delta = spec.get("delta", flat)
    delta = _normalize_delta(raw_delta, run_id=run_id)

    run_dir = archive_root / "research" / "contributions" / run_id
    report_path = run_dir / "report.md"
    delta_path = run_dir / "proposed-delta.json"
    second_path = run_dir / "second-reading.md"

    if not overwrite and (delta_path.exists() or report_path.exists()):
        raise FileExistsError(
            f"Contribution directory already has staged files: {run_dir} (pass overwrite=True / --overwrite to replace)."
        )

    # Pre-validate delta with tree_patch dry-run BEFORE writing files so bad schemas fail cleanly!
    dry_run_summary: dict[str, Any] | None = None
    if dry_run_patch and delta:
        dry_run_summary = tree_patch.apply_patch(
            delta,
            root=archive_root,
            dry_run=True,
            strict_types=True,
            auto_ids=False,
        )

    run_dir.mkdir(parents=True, exist_ok=True)
    report_text = str(spec.get("report_md") or "").strip()
    has_report_input = any(spec.get(k) for k in ("summary", "handoff", "findings", "outcome"))
    if report_text:
        report_text = report_text.rstrip() + "\n"
    elif report_path.exists() and not has_report_input:
        # Restaging only the delta must not replace a report written by hand.
        report_text = report_path.read_text(encoding="utf-8")
    else:
        report_text = _render_report_md(spec, delta, run_id=run_id)
    report_path.write_text(report_text, encoding="utf-8")

    written_delta = False
    if delta:
        delta_path.write_text(json.dumps(delta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written_delta = True

    written_second = False
    second_text = str(spec.get("second_reading_md") or "").strip()
    if second_text:
        second_path.write_text(second_text.rstrip() + "\n", encoding="utf-8")
        written_second = True

    check_report: dict[str, Any] | None = None
    if run_check:
        prev_root = check_contribution.ROOT
        try:
            check_contribution.ROOT = archive_root
            check_report = check_contribution.inspect_contribution(run_dir, validate_patch=True)
        finally:
            check_contribution.ROOT = prev_root

    ok = True
    if check_report is not None:
        if not check_report.get("ok", False):
            ok = False
        if strict_check and (check_report.get("warnings") or check_report.get("needs_second_reading")):
            ok = False

    return {
        "ok": ok,
        "run_id": run_id,
        "run_dir": str(run_dir),
        "report_path": str(report_path),
        "delta_path": str(delta_path) if written_delta else None,
        "second_reading_path": str(second_path) if written_second else None,
        "dry_run_summary": dry_run_summary,
        "check": check_report,
    }


def _wave_close_ledger_path(archive_root: Path, key: str) -> Path:
    safe = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in key.strip())
    cache = blackboard.git_common_dir(archive_root).parent / ".cache"
    return cache / "wave-close" / f"{safe}-{integrity.digest(key)[:16]}.json"


def wave_close(
    *,
    root: Path | str | None = None,
    run_id: str = "",
    idempotency_key: str = "",
    # Portal usage closeout
    origin: str = "",
    queries: int | None = None,
    portal_owner: str = "",
    session_id: str = "",
    generation: str = "",
    portal_status_value: str = "ok",
    portal_note: str = "",
    portal_status_path: Path | None = None,
    # Blackboard release
    unit_id: str = "",
    service: str = "agy",
    # Batch evidence acquisition
    acquire_files: list[dict[str, Any]] | None = None,
    # Optional contribution staging
    stage_spec: dict[str, Any] | None = None,
    stage_overwrite: bool = False,
    stage_strict: bool = False,
    # Optional next-wave open
    next_origin: str = "",
    next_planned_queries: int = 10,
    next_owner: str = "",
    next_archival_id: str = "",
    next_band: str = "",
    next_person_id: str = "",
    next_run_id: str = "",
    next_ttl_minutes: int = 45,
) -> dict[str, Any]:
    """Idempotent, lease-keyed wave closeout replacing 5-8 repetitive coordinator shell commands."""
    archive_root = resolve_archive_root(root)
    pstatus_path = portal_status_path or archive_root / "project/portal-status.json"
    idem_key = idempotency_key.strip() or (f"{run_id}__{unit_id or origin or 'close'}" if run_id else "")

    ledger_state: dict[str, Any] = {}
    ledger_file: Path | None = None
    if idem_key:
        ledger_file = _wave_close_ledger_path(archive_root, idem_key)
        ledger_file.parent.mkdir(parents=True, exist_ok=True)

    def _load_ledger() -> dict[str, Any]:
        if ledger_file and ledger_file.is_file():
            try:
                return json.loads(ledger_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        return {}

    def _save_ledger(state: dict[str, Any]) -> None:
        if not ledger_file:
            return
        state["updated_utc"] = _utc_now()
        tmp = ledger_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(ledger_file)

    lock_path = (ledger_file.parent / ".lock") if ledger_file else (archive_root / ".cache" / "wave-close" / ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    result: dict[str, Any] = {
        "ok": True,
        "run_id": run_id,
        "idempotency_key": idem_key or None,
        "acquired": [],
        "staged": None,
        "portal_recorded": None,
        "lease_released": None,
        "next_session": None,
        "next_lease": None,
    }

    with exclusive_lock(lock_path):
        ledger_state = _load_ledger()
        binding = [run_id, unit_id, generation, origin, session_id, portal_owner, queries, portal_status_value, service]
        if ledger_state.get("binding", binding) != binding:
            raise ValueError("Idempotency key already bound to a different closeout")
        ledger_state["binding"] = binding

        # 1. Batch evidence acquisition (idempotent: skips already-present files; errors never strand portal/lease)
        if acquire_files:
            try:
                if not run_id:
                    raise ValueError("run_id is required when acquiring files.")
                media_dir = archive_root / contributions_media_dir(archive_root) / run_id
                for entry in acquire_files:
                    fname = sanitize_ascii_filename(str(entry.get("name") or ""))
                    dest = media_dir / fname
                    if dest.exists():
                        result["acquired"].append({"name": fname, "status": "already_acquired", "path": str(dest)})
                        continue
                    ref = str(entry.get("reference") or "").strip()
                    pub = str(entry.get("publisher") or "").strip()
                    if not ref or not pub:
                        raise ValueError(f"Acquire entry '{fname}' requires non-empty 'reference' and 'publisher'.")
                    acquired_rec = private_evidence.acquire(
                        archive_root,
                        run_id=run_id,
                        name=fname,
                        reference=ref,
                        publisher=pub,
                        url=entry.get("url"),
                        source_file=entry.get("file") or entry.get("source_file"),
                        skip_manifest=True,
                        verify_image=bool(entry.get("verify_image", False)),
                    )
                    result["acquired"].append({"name": fname, "status": "acquired", "record": acquired_rec})
            except Exception as exc:
                result["acquired"].append({"status": "error", "error": str(exc)})
                result["ok"] = False

        # 2. Optional contribution staging (idempotent ONLY on identical spec digest & overwrite=False; never strands portal/lease)
        if stage_spec is not None:
            spec_digest = integrity.digest(stage_spec)
            prev_staged = ledger_state.get("staged_ok") or {}
            if prev_staged and not stage_overwrite and prev_staged.get("spec_digest") == spec_digest:
                result["staged"] = {"ok": True, "skipped": True, "reason": "idempotent_replay", **prev_staged}
            else:
                spec_copy = dict(stage_spec)
                if run_id and not spec_copy.get("run_id"):
                    spec_copy["run_id"] = run_id
                try:
                    staged = stage_contribution(
                        spec_copy,
                        root=archive_root,
                        dry_run_patch=True,
                        run_check=True,
                        strict_check=stage_strict,
                        overwrite=stage_overwrite,
                    )
                    result["staged"] = staged
                    if staged.get("ok", False):
                        ledger_state["staged_ok"] = {
                            "run_id": staged.get("run_id"),
                            "run_dir": staged.get("run_dir"),
                            "spec_digest": spec_digest,
                        }
                        _save_ledger(ledger_state)
                    else:
                        result["ok"] = False
                except Exception as exc:
                    result["staged"] = {"ok": False, "error": str(exc)}
                    result["ok"] = False

        # 3. Record portal usage (idempotent per idempotency_key so retries never double-count!)
        portal_released_bb = False
        if origin and queries is not None:
            if ledger_state.get("portal_recorded"):
                result["portal_recorded"] = {"skipped": True, "reason": "idempotent_replay", **ledger_state["portal_recorded"]}
                portal_released_bb = bool(ledger_state["portal_recorded"].get("blackboard_released"))
            else:
                rec = portal_status.record_usage(
                    origin,
                    int(queries),
                    owner=portal_owner or run_id,
                    session_id=session_id,
                    status=portal_status_value,
                    note=portal_note,
                    path=pstatus_path,
                )
                portal_released_bb = bool(rec.get("blackboard_released"))
                summary_rec = {
                    "origin": portal_status.normalize_origin(origin),
                    "queries": int(queries),
                    "status": portal_status_value,
                    "stale": bool(rec.get("stale")),
                    "blackboard_released": int(rec.get("blackboard_released") or 0),
                }
                ledger_state["portal_recorded"] = summary_rec
                _save_ledger(ledger_state)
                result["portal_recorded"] = {"skipped": False, **summary_rec, "detail": rec}

        # 4. Release blackboard lease
        if (result["portal_recorded"] or {}).get("stale"):
            result["ok"] = False
        if unit_id and ledger_state.get("lease_released"):
            result["lease_released"] = ledger_state["lease_released"]
        elif unit_id:
            rel = blackboard.release_unit(
                unit_id=unit_id,
                generation=generation,
                service=service,
                run_id=run_id,
                root=archive_root,
            )
            if rel["released"]:
                ledger_state["lease_released"] = rel
            elif portal_released_bb and rel.get("reason") == "not_active":
                # Portal closeout already released leases owned by this run_id; treat as idempotent success.
                rel = {**rel, "released": True, "reason": "already_released_by_portal_close"}
                ledger_state["lease_released"] = rel
            else:
                result["ok"] = False
            _save_ledger(ledger_state)
            result["lease_released"] = rel

        # 5. Optional next-wave start-session (compact 1-line contract) + lease
        if not result["ok"]:
            return result
        reservation = [next_origin, next_owner, next_run_id, next_archival_id, next_band, next_person_id,
                       next_planned_queries, next_ttl_minutes]
        if (next_origin or next_archival_id) and ledger_state.get("opened"):
            if reservation != ledger_state.get("reservation"):
                raise ValueError("Different reservation requested on replay")
            opened = ledger_state["opened"]
            session, lease = opened["next_session"], opened["next_lease"]
            if session:
                active = portal_status.load_status(pstatus_path)["portals"].get(session["origin"], {}).get("active_session") or {}
                if (active.get("session_id") != session["session_id"]
                        or active["expires_utc"] <= _utc_now()):
                    return dict(result, ok=False, reason="next session expired or replaced")
            if lease:
                cur = blackboard.load_state(archive_root).active_leases().get(lease["unit_id"], {})
                if cur.get("generation") != lease["lease"]["generation"]:
                    return dict(result, ok=False, reason="next lease expired or replaced")
            return dict(result, **opened)
        sess: dict[str, Any] | None = None
        if next_origin:
            sess = portal_status.start_session(
                next_origin,
                owner=next_owner or portal_owner or next_run_id or run_id,
                planned_queries=int(next_planned_queries),
                ttl_minutes=int(next_ttl_minutes),
                path=pstatus_path,
            )
            pol = sess.get("policy") or {}
            compact_contract = (
                f"Contract ({sess['origin']}): <= {sess['allowed_queries']} queries, "
                f"min_delay={pol.get('min_delay_seconds', 1.0)}s, max_concurrent={pol.get('max_concurrent', 1)}, "
                "stop immediately on 429/403/CAPTCHA."
            )
            result["next_session"] = {
                "allowed": bool(sess.get("allowed")),
                "session_id": sess.get("session_id"),
                "origin": sess.get("origin"),
                "allowed_queries": sess.get("allowed_queries"),
                "reasons": sess.get("reasons", []),
                "contract": compact_contract,
            }
            if not sess.get("allowed"):
                result["ok"] = False

                if next_archival_id:
                    result["next_lease"] = {"granted": False, "reason": "portal_denied"}
                return result

        nlease = None
        try:
            if next_archival_id:
                nrun = next_run_id or run_id
                nlease = blackboard.lease_unit(
                    archival_id=next_archival_id,
                    band=next_band,
                    person_id=next_person_id,
                    service=service,
                    run_id=nrun,
                    ttl_minutes=int(next_ttl_minutes),
                    root=archive_root,
                )
                result["next_lease"] = nlease
                if not nlease.get("granted"):
                    result["ok"] = False
        finally:
            if next_origin and next_archival_id and not (nlease or {}).get("granted") and sess and sess.get("session_id"):
                portal_status.cancel_session(next_origin, next_owner or portal_owner or next_run_id or run_id,
                                             sess["session_id"], pstatus_path)
                result["next_session"].update(allowed=False, rolled_back=True)
        if result["ok"] and (next_origin or next_archival_id):
            ledger_state["reservation"] = reservation
            ledger_state["opened"] = {key: result[key] for key in ("next_session", "next_lease")}
            _save_ledger(ledger_state)

    try:
        from genealogy_harness.engine import ops_status as _ops_status

        _ops_status.try_write_heartbeat(
            archive_root=archive_root,
            phase="research" if (next_origin or next_archival_id) else "integrate",
            note=f"wave_close ({origin or next_origin or 'open'})",
            preserve_run_id=True,
            only_if_active=True,
            updated_by="wave_ops:wave_close",
        )
        if origin:
            _ops_status.try_finish_worker(
                f"wave-{portal_status.normalize_origin(origin)}-{run_id}",
                archive_root=archive_root,
                status="done" if result.get("ok") else "failed",
                summary=portal_note[:160] if portal_note else f"{origin} wave closed",
            )
        if result.get("ok") and (next_origin or next_archival_id):
            n_orig = portal_status.normalize_origin(next_origin) if next_origin else ""
            n_wid = f"wave-{n_orig or 'unit'}-{next_run_id or run_id}"
            n_task = " · ".join(x for x in (next_archival_id, next_band) if x) or (
                f"{n_orig} browser sweep ({next_planned_queries} planned)" if n_orig else "Assigned research wave"
            )
            _ops_status.try_register_worker(
                n_wid,
                archive_root=archive_root,
                provider=service or "antigravity",
                model="browser" if n_orig else "",
                role="browser" if n_orig else "worker",
                plane=1 if n_orig else 2,
                task=n_task,
                person_id=next_person_id,
                portal=n_orig,
                run_id=next_run_id or run_id,
                ttl_minutes=float(next_ttl_minutes or 45.0),
            )
    except Exception:
        pass

    return result


def main_stage(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministically stage a contribution (report.md + proposed-delta.json) and validate via tree_patch --dry-run + check_contribution."
    )
    parser.add_argument("spec", help="Path to JSON contribution spec file (or '-' for stdin)")
    parser.add_argument("--archive", "--root", dest="root", default=None, help="Archive root directory")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing staged files in run directory")
    parser.add_argument("--strict", action="store_true", help="Fail if check_contribution emits warnings or needs_second_reading")
    parser.add_argument("--no-dry-run", action="store_true", help="Skip tree_patch dry-run preflight")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)

    raw_text = sys.stdin.read() if args.spec == "-" else Path(args.spec).read_text(encoding="utf-8")
    spec = json.loads(raw_text)
    if not isinstance(spec, dict):
        print("Error: contribution spec must be a JSON object.", file=sys.stderr)
        return 2

    try:
        res = stage_contribution(
            spec,
            root=args.root,
            dry_run_patch=not args.no_dry_run,
            run_check=True,
            strict_check=args.strict,
            overwrite=args.overwrite,
        )
    except (OSError, ValueError, FileExistsError) as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"Stage failed: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        tag = "OK" if res["ok"] else "FAILED"
        print(f"Stage [{tag}] {res['run_id']}: {res['run_dir']}")
        if res.get("check"):
            chk = res["check"]
            print(f"  check_contribution: ok={chk['ok']} issues={len(chk['issues'])} warnings={len(chk['warnings'])} needs_2nd={chk['needs_second_reading']}")
            for issue in chk.get("issues") or []:
                print(f"  ISSUE: {issue}")
    return 0 if res["ok"] else 1


def main_wave_close(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Idempotent single-call wave closeout: acquire files, stage delta, record portal usage, release lease, and optionally open next wave."
    )
    parser.add_argument("--archive", "--root", dest="root", default=None, help="Archive root directory")
    parser.add_argument("--run-id", default="", help="Run ID for this wave")
    parser.add_argument("--idempotency-key", default="", help="Explicit idempotency key (default: derived from run-id + unit-id/origin)")
    parser.add_argument("--origin", default="", help="Portal origin to record usage for")
    parser.add_argument("--queries", type=int, default=None, help="Query count to record for --origin")
    parser.add_argument("--session-id", default="")
    parser.add_argument("--generation", default="")
    parser.add_argument("--portal-owner", default="", help="Portal session owner string")
    parser.add_argument("--portal-status", default="ok", help="Portal session outcome status (default: ok)")
    parser.add_argument("--portal-note", default="", help="Portal usage note")
    parser.add_argument("--unit-id", default="", help="Blackboard unit_id to release")
    parser.add_argument("--service", default="agy", help="Service identifier (default: agy)")
    parser.add_argument("--acquire-manifest", default="", help="Path to JSON list of evidence files to acquire")
    parser.add_argument("--stage-spec", default="", help="Path to JSON contribution spec to stage")
    parser.add_argument("--overwrite-stage", action="store_true", help="Allow overwriting existing staged files")
    parser.add_argument("--strict-stage", action="store_true", help="Fail if check_contribution reports warnings")
    parser.add_argument("--next-origin", default="", help="Optional next portal origin to start-session on")
    parser.add_argument("--next-planned-queries", type=int, default=10, help="Planned queries for --next-origin")
    parser.add_argument("--next-owner", default="", help="Owner string for --next-origin")
    parser.add_argument("--next-archival-id", default="", help="Optional next blackboard archival_id to lease")
    parser.add_argument("--next-band", default="", help="Optional band for --next-archival-id")
    parser.add_argument("--next-person-id", default="", help="Optional person_id for --next-archival-id")
    parser.add_argument("--next-run-id", default="", help="Run ID for next wave lease/session")
    parser.add_argument("--next-ttl-minutes", type=int, default=45, help="TTL minutes for next wave lease/session")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)

    acquire_list: list[dict[str, Any]] | None = None
    if args.acquire_manifest:
        raw_acq = json.loads(Path(args.acquire_manifest).read_text(encoding="utf-8"))
        extracted = raw_acq["files"] if isinstance(raw_acq, dict) and "files" in raw_acq else raw_acq
        if not isinstance(extracted, list):
            raise ValueError("acquire-manifest must be a JSON list or an object with a 'files' list")
        acquire_list = extracted

    stage_spec = None
    if args.stage_spec:
        stage_spec = json.loads(Path(args.stage_spec).read_text(encoding="utf-8"))

    try:
        res = wave_close(
            root=args.root,
            run_id=args.run_id,
            idempotency_key=args.idempotency_key,
            origin=args.origin,
            queries=args.queries,
            session_id=args.session_id, generation=args.generation,
            portal_owner=args.portal_owner,
            portal_status_value=args.portal_status,
            portal_note=args.portal_note,
            unit_id=args.unit_id,
            service=args.service,
            acquire_files=acquire_list,
            stage_spec=stage_spec,
            stage_overwrite=args.overwrite_stage,
            stage_strict=args.strict_stage,
            next_origin=args.next_origin,
            next_planned_queries=args.next_planned_queries,
            next_owner=args.next_owner,
            next_archival_id=args.next_archival_id,
            next_band=args.next_band,
            next_person_id=args.next_person_id,
            next_run_id=args.next_run_id,
            next_ttl_minutes=args.next_ttl_minutes,
        )
    except (OSError, ValueError, FileExistsError) as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"wave_close failed: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        tag = "OK" if res["ok"] else "WARN"
        parts = [f"WaveClose [{tag}] run={res['run_id'] or 'n/a'}"]
        if res["acquired"]:
            parts.append(f"acquired={len(res['acquired'])}")
        if res["staged"]:
            parts.append(f"staged={res['staged']['ok']}")
        if res["portal_recorded"]:
            pr = res["portal_recorded"]
            parts.append(f"portal={pr['origin']}({pr['queries']}q, replay={pr['skipped']})")
        if res["lease_released"]:
            parts.append(f"released={res['lease_released']['released']} unit={args.unit_id}")
        print(" | ".join(parts))
        if res["next_session"]:
            print(f"  next_session: allowed={res['next_session']['allowed']} session_id={res['next_session'].get('session_id')} | {res['next_session']['contract']}")
        if res["next_lease"]:
            print(f"  next_lease  : granted={res['next_lease']['granted']} unit={res['next_lease'].get('unit_id')} generation={res['next_lease'].get('lease', {}).get('generation')}")
    return 0 if res["ok"] else 1


def occ_drain(
    root: Path | str | None = None,
    *,
    owner: str = "occ-drain",
    max_deltas: int = 16,
    dry_run: bool = False,
    run_refresh: bool = True,
    recover_stale: bool = True,
) -> dict[str, Any]:
    """Atomically drain verified conflict-free OCC singletons on main using the exclusive integration claim.

    Inspects every conflict-free singleton from `blackboard.build_live_occ_plan`, keeps only
    strictly verified deltas (`check_contribution.ok` and `not needs_second_reading`), acquires
    the exclusive `integration` claim, applies each delta with `--auto-ids --mark-integrated`,
    runs `refresh.py --fast` + `check_project.py --fast`, and always releases the claim in `finally`.
    """
    archive_root = resolve_archive_root(root)
    occ_plan = blackboard.build_live_occ_plan(archive_root)
    singletons = list(occ_plan.get("conflict_free_singletons") or [])

    ready: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    prev_root = check_contribution.ROOT
    try:
        check_contribution.ROOT = archive_root
        for item in singletons:
            if isinstance(item, str):
                raw_ref = item.strip()
                if not raw_ref:
                    continue
                cdir = Path(raw_ref) if Path(raw_ref).is_absolute() else (
                    (archive_root / raw_ref) if "/" in raw_ref else (archive_root / "research" / "contributions" / raw_ref)
                )
            elif isinstance(item, dict):
                rel_dir = str(item.get("contrib_dir") or item.get("dir") or item.get("path") or item.get("run_id") or "").strip()
                if not rel_dir:
                    continue
                cdir = Path(rel_dir) if Path(rel_dir).is_absolute() else (
                    (archive_root / rel_dir) if "/" in rel_dir else (archive_root / "research" / "contributions" / rel_dir)
                )
            else:
                continue
            if cdir.is_file():
                cdir = cdir.parent
            delta_path = cdir / "proposed-delta.json"
            if not delta_path.is_file():
                skipped.append({"dir": str(cdir.name), "reason": "missing_delta"})
                continue
            chk = check_contribution.inspect_contribution(cdir, validate_patch=True)
            if not chk.get("ok"):
                skipped.append({"dir": str(cdir.name), "reason": "check_failed"})
                continue
            if chk.get("needs_second_reading"):
                skipped.append({"dir": str(cdir.name), "reason": "needs_second_reading"})
                continue
            # Never auto-merge a contribution whose existing blind review marked it qualified/rejected
            sr_path = cdir / "second-reading.md"
            if sr_path.is_file():
                sr_txt = sr_path.read_text(encoding="utf-8", errors="ignore")
                found = integrity.dispositions(sr_txt)
                declined = next((d for d in found if d not in {"verified", "approved", "pass", "ok"}), None)
                reason = (
                    f"review_disposition_{declined}" if declined
                    else "review_pending" if integrity.REVIEW_PENDING.search(sr_txt)
                    # One disposition per batch is not yet a verdict on the whole proposal.
                    else "review_has_several_dispositions" if len(found) > 1
                    else ""
                )
                if reason:
                    skipped.append({"dir": str(cdir.name), "reason": reason})
                    continue
            ready.append({"name": cdir.name, "dir": cdir, "delta_path": delta_path})
            if len(ready) >= max(1, int(max_deltas)):
                break
    finally:
        check_contribution.ROOT = prev_root

    result: dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run,
        "scanned_singletons": len(singletons),
        "ready_count": len(ready),
        "ready": [r["name"] for r in ready],
        "merged": [],
        "failed": [],
        "skipped": skipped,
        "refreshed": False,
        "checked": False,
        "skipped_reason": None,
    }
    if not ready or dry_run:
        return result

    tc_cmd_prefix = (
        [sys.executable, str(archive_root / "tools/task_claim.py")]
        if (archive_root / "tools/task_claim.py").is_file()
        else [sys.executable, "-m", "genealogy_harness.engine.task_claim"]
    )
    tp_cmd_prefix = (
        [sys.executable, str(archive_root / "tools/tree_patch.py")]
        if (archive_root / "tools/tree_patch.py").is_file()
        else [sys.executable, "-m", "genealogy_harness.engine.tree_patch"]
    )
    rf_tool = archive_root / "tools/refresh.py"
    cp_tool = archive_root / "tools/check_project.py"
    sub_env = dict(os.environ)
    sub_env["GENEALOGY_ARCHIVE_DIR"] = str(archive_root)

    claim_cmd = [*tc_cmd_prefix, "claim", "integration", "--owner", owner, "--json"]
    if recover_stale:
        claim_cmd.append("--recover-stale")
    claim_proc = subprocess.run(claim_cmd, cwd=archive_root, env=sub_env, capture_output=True, text=True, check=False)
    if claim_proc.returncode != 0:
        result["ok"] = False
        result["skipped_reason"] = (claim_proc.stderr or claim_proc.stdout or "integration_claim_busy").strip()[:240]
        return result
    try:
        claim_payload = json.loads(claim_proc.stdout)
        token = str(claim_payload.get("token") or (claim_payload.get("claim") or {}).get("token") or "").strip()
    except ValueError:
        token = ""
    if not token:
        result["ok"] = False
        result["skipped_reason"] = "missing_integration_token"
        return result

    try:
        for item in ready:
            dry_proc = subprocess.run(
                [*tp_cmd_prefix, str(item["delta_path"]), "--dry-run", "--auto-ids"],
                cwd=archive_root,
                env=sub_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if dry_proc.returncode != 0:
                result["failed"].append({
                    "dir": item["name"],
                    "error": f"dry-run failed: {(dry_proc.stderr or dry_proc.stdout or f'exit {dry_proc.returncode}').strip()[:220]}",
                })
                continue
            tp_proc = subprocess.run(
                [
                    *tp_cmd_prefix,
                    str(item["delta_path"]),
                    "--token",
                    token,
                    "--auto-ids",
                    "--mark-integrated",
                ],
                cwd=archive_root,
                env=sub_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if tp_proc.returncode == 0:
                result["merged"].append(item["name"])
            else:
                result["failed"].append({
                    "dir": item["name"],
                    "error": (tp_proc.stderr or tp_proc.stdout or f"exit {tp_proc.returncode}").strip()[:240],
                })
        if result["merged"] and run_refresh:
            if rf_tool.is_file():
                rf_proc = subprocess.run(
                    [sys.executable, str(rf_tool), "--fast"],
                    cwd=archive_root,
                    env=sub_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                result["refreshed"] = rf_proc.returncode == 0
                if not result["refreshed"]:
                    result["ok"] = False
            if cp_tool.is_file():
                cp_proc = subprocess.run(
                    [sys.executable, str(cp_tool), "--fast"],
                    cwd=archive_root,
                    env=sub_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                result["checked"] = cp_proc.returncode == 0
                if not result["checked"]:
                    result["ok"] = False
        if result["failed"]:
            result["ok"] = False
    finally:
        subprocess.run(
            [*tc_cmd_prefix, "release", "integration", "--token", token],
            cwd=archive_root,
            env=sub_env,
            capture_output=True,
            text=True,
            check=False,
        )
    return result


def main_occ_drain(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Atomically drain verified conflict-free OCC singletons on main and run fast refresh."
    )
    parser.add_argument("--archive", "--root", dest="root", default=None, help="Archive root directory")
    parser.add_argument("--owner", default="occ-drain", help="Owner handle for the temporary integration claim")
    parser.add_argument("--max-deltas", type=int, default=16, help="Max conflict-free deltas to merge per pass")
    parser.add_argument("--dry-run", action="store_true", help="Inspect ready singletons without merging")
    parser.add_argument("--no-refresh", action="store_true", help="Skip refresh.py --fast and check_project.py --fast")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)
    res = occ_drain(
        root=args.root,
        owner=args.owner,
        max_deltas=args.max_deltas,
        dry_run=args.dry_run,
        run_refresh=not args.no_refresh,
    )
    if args.as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        tag = "OK" if res["ok"] else "WARN"
        print(
            f"OCC Drain [{tag}]: scanned={res['scanned_singletons']} ready={res['ready_count']} "
            f"merged={len(res['merged'])} failed={len(res['failed'])} skipped={len(res['skipped'])} "
            f"refreshed={res['refreshed']} checked={res['checked']}"
        )
        if res.get("skipped_reason"):
            print(f"  skipped_reason: {res['skipped_reason']}")
        for m in res["merged"]:
            print(f"  + merged: {m}")
        for f in res["failed"]:
            print(f"  ! failed: {f['dir']}: {f['error']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main_wave_close())
