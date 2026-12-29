"""Read-only Run Results aggregator for the Research Ops `/results` view (`/api/results.json`).

Computes Baseline → Now impact deltas, breakthrough highlights, exact new ancestors added
grouped by branch/priority line, proof upgrades, priority-line progress, and merged deltas
ledger strictly read-only from existing archive files with mtime + TTL caching.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any

from genealogy_harness.config import (
    load_archive_config as _load_archive_config,
    resolve_archive_root as _resolve_archive_root,
)

_SAFE_RUN_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")
_YEAR_RE = re.compile(r"\b(1[0-9]{3}|20[0-2][0-9])\b")
_PROOF_UPGRADE_STATUSES = frozenset({"documented", "verified", "strongly_supported"})


def _build_config_branch_rules(
    cfg: dict[str, Any],
    sum_cur: dict[str, Any] | None,
) -> list[tuple[str, str]]:
    """Build archive-agnostic keyword -> friendly branch group rules from archive config & summary."""
    rules: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    persp_labels: dict[str, str] = {}
    for p in cfg.get("perspectives") or []:
        if isinstance(p, dict) and p.get("id"):
            persp_labels[str(p["id"])] = str(p.get("label") or p["id"])

    def _add(key: str, label: str) -> None:
        k = re.sub(r"[^a-z0-9]+", " ", str(key or "").lower()).strip()
        if len(k) < 3 or k in seen_keys:
            return
        seen_keys.add(k)
        rules.append((k, label))

    for ggp in ((sum_cur or {}).get("bio_ggps") or []):
        if not isinstance(ggp, dict):
            continue
        side_lbl = persp_labels.get(str(ggp.get("side") or ""), "")
        short = str(ggp.get("short_name") or ggp.get("name") or ggp.get("id") or "").strip()
        if not short:
            continue
        grp = f"{side_lbl} — {short}" if side_lbl else short
        for token in (ggp.get("id"), short, ggp.get("name")):
            if token:
                _add(str(token), grp)
                parts = str(token).split()
                if len(parts) > 1 and len(parts[-1]) >= 4:
                    _add(parts[-1], grp)

    for sr in cfg.get("secondary_roots") or []:
        if not isinstance(sr, dict):
            continue
        grp_lbl = str(sr.get("family_group_label") or sr.get("name") or sr.get("id") or "").strip()
        if not grp_lbl:
            continue
        for token in (sr.get("id"), sr.get("root_id"), sr.get("name"), grp_lbl):
            if token:
                _add(str(token), grp_lbl)

    for w in cfg.get("worlds") or []:
        if not isinstance(w, dict):
            continue
        short = str(w.get("short") or w.get("name") or w.get("id") or "").strip()
        side_lbl = persp_labels.get(str(w.get("side") or ""), "")
        if not short:
            continue
        grp = f"{side_lbl} — {short}" if side_lbl else short
        for token in (w.get("id"), short, w.get("name")):
            if token:
                _add(str(token), grp)

    for aid, ainfo in (cfg.get("anchor_labels") or {}).items():
        if not isinstance(ainfo, dict):
            continue
        lbl = str(ainfo.get("anchor") or aid).strip()
        lin = str(ainfo.get("lineage") or "").strip().lower()
        if lin == "adoptive_legal":
            grp = f"{lbl} (Adoptive/Legal)"
            _add(str(aid), grp)

    # Match longer/more-specific phrases first
    rules.sort(key=lambda kv: -len(kv[0]))
    return rules


def _safe_run_id(run_id: str | None) -> str:
    raw = (run_id or "").strip()
    if not raw:
        return ""
    return _SAFE_RUN_ID_RE.sub("_", raw).strip(".") or ""


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _extract_year(val: Any) -> str:
    if not val:
        return ""
    m = _YEAR_RE.search(str(val))
    return m.group(1) if m else ""


def _person_lifespan_and_place(person: dict[str, Any]) -> tuple[str, str]:
    events = person.get("events") if isinstance(person.get("events"), list) else []
    birth_y = ""
    death_y = ""
    bap_y = ""
    bur_y = ""
    place = ""
    for ev in events:
        if not isinstance(ev, dict):
            continue
        etype = str(ev.get("type") or ev.get("event") or "").strip().lower()
        yr = _extract_year(ev.get("date") or ev.get("year") or ev.get("when"))
        pl = str(ev.get("place") or ev.get("location") or "").strip()
        if etype in {"birth", "born"}:
            if yr and not birth_y:
                birth_y = yr
            if pl and not place:
                place = pl
        elif etype in {"baptism", "christening", "bap"}:
            if yr and not bap_y:
                bap_y = yr
            if pl and not place:
                place = pl
        elif etype in {"death", "died"}:
            if yr and not death_y:
                death_y = yr
            if pl and not place:
                place = pl
        elif etype in {"burial", "buried"}:
            if yr and not bur_y:
                bur_y = yr
            if pl and not place:
                place = pl
        elif not place and pl:
            place = pl

    start = birth_y or (f"bp. {bap_y}" if bap_y else "")
    end = death_y or (f"bur. {bur_y}" if bur_y else "")
    if start and end:
        lifespan = f"{start}–{end}"
    elif start:
        lifespan = f"b. {start}" if not start.startswith("bp.") else start
    elif end:
        lifespan = f"d. {end}" if not end.startswith("bur.") else end
    else:
        lifespan = ""
    if len(place) > 70:
        place = place[:67].rstrip() + "…"
    return lifespan, place


def _friendly_group_label(
    person: dict[str, Any],
    line_map: dict[str, str],
    branch_rules: list[tuple[str, str]] | None = None,
) -> str:
    pid = str(person.get("id") or "")
    if pid in line_map:
        return line_map[pid]
    raw_branch = str(person.get("branch") or "").strip()
    hay = f"{pid} {raw_branch} {person.get('name') or ''} {person.get('summary') or ''}".lower()
    for ev in (person.get("events") or [])[:4]:
        if isinstance(ev, dict):
            hay += f" {str(ev.get('place') or '').lower()}"
    hay_norm = re.sub(r"[^a-z0-9]+", " ", hay)
    for key, label in (branch_rules or ()):
        if key in hay_norm:
            return label
    if raw_branch:
        clean = raw_branch.replace("-", " ").replace("_", " ").strip()
        return clean[:1].upper() + clean[1:]
    return "Other Added People"


def _parse_run_notes(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    notes: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    retracted: set[str] = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        if (row.get("action") == "retract" and row.get("retracted_id")) or (
            row.get("kind") == "retract" and row.get("retract_id")
        ):
            retracted.add(str(row.get("retracted_id") or row.get("retract_id")))
            continue
        nid = str(row.get("id") or f"n{len(order) + 1}")
        if nid not in notes:
            order.append(nid)
        notes[nid] = {
            "id": nid,
            "ts_utc": row.get("ts_utc"),
            "kind": str(row.get("kind") or "find"),
            "impact": str(row.get("impact") or "find"),
            "line": str(row.get("line") or ""),
            "anchor": str(row.get("anchor") or ""),
            "text": str(row.get("text") or ""),
            "person_id": row.get("person_id"),
            "event_year": row.get("event_year"),
            "generation": row.get("generation"),
            "place": row.get("place"),
        }
    out = [notes[nid] for nid in order if nid not in retracted and notes[nid].get("text")]
    out.sort(key=lambda r: str(r.get("ts_utc") or ""), reverse=True)
    return out


def _scan_integrated_deltas(
    archive_root: Path,
    *,
    since_date: str,
    since_ts: float,
    until_ts: float | None = None,
    max_deltas: int = 250,
    max_delta_reads: int = 120,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], set[str], dict[str, str]]:
    """Fast mtime-prefiltered scan of `.integrated.json` contributions for this run window.

    Returns (merged_deltas, proof_upgrades, ceilings_advanced, added_source_ids, person_to_contrib).
    """
    croot = archive_root / "research/contributions"
    if not croot.is_dir():
        return [], [], [], set(), {}

    # Exact timestamp filter (with small tolerance for filesystem clock granularity).
    min_mtime = max(0.0, since_ts - 5.0) if since_ts > 0 else 0.0
    candidates: list[tuple[float, Path]] = []
    try:
        for entry in os.scandir(croot):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            int_path = Path(entry.path) / ".integrated.json"
            if int_path.is_file():
                try:
                    ist = int_path.stat()
                except OSError:
                    continue
                if min_mtime and ist.st_mtime < min_mtime:
                    continue
                if until_ts is not None and ist.st_mtime > until_ts:
                    continue
                candidates.append((ist.st_mtime, int_path))
    except OSError:
        return [], [], [], set(), {}

    candidates.sort(key=lambda x: x[0], reverse=True)
    merged_deltas: list[dict[str, Any]] = []
    proof_upgrades: list[dict[str, Any]] = []
    ceilings_advanced: list[dict[str, Any]] = []
    added_sources: set[str] = set()
    person_to_contrib: dict[str, str] = {}
    delta_reads = 0

    for mtime, int_path in candidates:
        if len(merged_deltas) >= max_deltas:
            break
        data = _read_json_safe(int_path)
        if not data:
            continue
        int_date = str(data.get("integrated_date") or "").strip()
        if since_date and int_date and int_date < since_date:
            continue
        int_dt = _parse_iso(data.get("integrated_utc") or data.get("ts_utc"))
        eff_ts = int_dt.timestamp() if int_dt is not None else mtime
        if since_ts > 0 and eff_ts < (since_ts - 5.0):
            continue
        if until_ts is not None and eff_ts > until_ts:
            continue
        contrib_id = int_path.parent.name
        op_counts = data.get("operation_counts") if isinstance(data.get("operation_counts"), dict) else {}
        add_people = [str(x) for x in (data.get("added_people") or []) if x]
        add_srcs = [str(x) for x in (data.get("added_sources") or []) if x]
        add_cov = [str(x) for x in (data.get("added_coverage") or []) if x]
        added_sources.update(add_srcs)
        for pid in add_people:
            person_to_contrib.setdefault(pid, contrib_id)

        ts_iso = datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(timespec="seconds")
        merged_deltas.append(
            {
                "id": contrib_id,
                "integrated_date": int_date or ts_iso[:10],
                "ts_utc": ts_iso,
                "reviewer": str(data.get("reviewer") or "").strip() or None,
                "added_people_count": len(add_people),
                "added_sources_count": len(add_srcs),
                "added_coverage_count": len(add_cov),
                "operation_counts": {str(k): int(v) for k, v in op_counts.items() if isinstance(v, (int, float))},
                "added_people_ids": add_people[:20],
            }
        )

        # Inspect proposed-delta.json only when relationship/ceiling ops exist (keeps load fast)
        has_rel_or_ceil = any(
            int(op_counts.get(k) or 0) > 0
            for k in (
                "add_relationships",
                "update_relationships",
                "add_relationship",
                "update_relationship",
                "add_ceilings",
                "update_ceilings",
                "add_hypotheses",
                "update_hypotheses",
                "add_leads",
            )
        )
        if has_rel_or_ceil and delta_reads < max_delta_reads:
            patch_name = str(data.get("patch_file") or "proposed-delta.json").strip()
            pfile = int_path.parent / patch_name
            if not pfile.is_file():
                pfile = int_path.parent / "delta.json"
            pdata = _read_json_safe(pfile)
            delta_reads += 1
            if pdata:
                for rel_key in ("add_relationships", "update_relationships"):
                    rows = pdata.get(rel_key)
                    if not isinstance(rows, list):
                        continue
                    for r in rows:
                        if not isinstance(r, dict):
                            continue
                        status = str(r.get("status") or "").strip().lower()
                        if status in _PROOF_UPGRADE_STATUSES:
                            proof_upgrades.append(
                                {
                                    "contribution_id": contrib_id,
                                    "action": "added" if rel_key == "add_relationships" else "upgraded",
                                    "type": str(r.get("type") or "relationship"),
                                    "parent": str(r.get("parent") or r.get("person_a") or r.get("from") or ""),
                                    "child": str(r.get("child") or r.get("person_b") or r.get("to") or ""),
                                    "status": status,
                                    "basis": str(r.get("basis") or ""),
                                    "sources_count": len(r.get("sources") or []) if isinstance(r.get("sources"), list) else 0,
                                    "note": str(r.get("note") or "")[:240],
                                    "ts_utc": ts_iso,
                                }
                            )
                for ck in ("add_ceilings", "update_ceilings", "add_hypotheses", "update_hypotheses"):
                    rows = pdata.get(ck)
                    if not isinstance(rows, list):
                        continue
                    for c in rows:
                        if not isinstance(c, dict):
                            continue
                        ceilings_advanced.append(
                            {
                                "contribution_id": contrib_id,
                                "kind": "hypothesis" if "hypothes" in ck else "ceiling",
                                "label": str(c.get("title") or c.get("name") or c.get("person_id") or c.get("id") or "Untitled"),
                                "state": str(c.get("state") or c.get("status") or ""),
                                "note": str(c.get("note") or c.get("summary") or c.get("reason") or "")[:200],
                                "ts_utc": ts_iso,
                            }
                        )

    return merged_deltas, proof_upgrades, ceilings_advanced, added_sources, person_to_contrib


def _build_priority_lines(
    base_data: dict[str, Any] | None,
    sum_cur: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Build config-driven Priority Line Progress rows (biological perspectives + secondary priority lines)."""
    out: list[dict[str, Any]] = []
    base_p = {str(x.get("id")): x for x in ((base_data or {}).get("perspectives") or []) if isinstance(x, dict) and x.get("id")}
    cur_p = {str(x.get("id")): x for x in ((sum_cur or {}).get("perspectives") or []) if isinstance(x, dict) and x.get("id")}
    if not cur_p:
        cur_p = base_p

    # Biological perspectives first
    for pid in list(dict.fromkeys(list(cur_p.keys()) + list(base_p.keys()))):
        b = base_p.get(pid) or {}
        c = cur_p.get(pid) or b
        b_pct = b.get("closed_pct")
        c_pct = c.get("closed_pct")
        d_pp = round(float(c_pct) - float(b_pct), 1) if (b_pct is not None and c_pct is not None) else None
        b_anc = b.get("direct_ancestors")
        c_anc = c.get("direct_ancestors")
        d_anc = (int(c_anc) - int(b_anc)) if (b_anc is not None and c_anc is not None) else None
        out.append(
            {
                "id": pid,
                "label": str(c.get("label") or b.get("label") or pid),
                "kind": "biological",
                "closed_pct_before": b_pct,
                "closed_pct_now": c_pct,
                "delta_pp": d_pp,
                "ancestors_before": b_anc,
                "ancestors_now": c_anc,
                "ancestors_delta": d_anc,
                "open_leaves": None,
                "needs_proof": None,
            }
        )

    # Priority secondary / step-family / in-law lines
    base_in = {str(x.get("id")): x for x in ((base_data or {}).get("inlaw_lines") or []) if isinstance(x, dict) and x.get("id")}
    cur_in = {str(x.get("id")): x for x in ((sum_cur or {}).get("inlaw_lines") or []) if isinstance(x, dict) and x.get("id")}
    if not cur_in:
        cur_in = base_in

    for lid in list(dict.fromkeys(list(cur_in.keys()) + list(base_in.keys()))):
        b = base_in.get(lid) or {}
        c = cur_in.get(lid) or b
        b_pct = b.get("closed_pct")
        c_pct = c.get("closed_pct")
        d_pp = round(float(c_pct) - float(b_pct), 1) if (b_pct is not None and c_pct is not None) else None
        b_anc = b.get("ancestors")
        c_anc = c.get("ancestors")
        d_anc = (int(c_anc) - int(b_anc)) if (b_anc is not None and c_anc is not None) else None
        out.append(
            {
                "id": lid,
                "label": str(c.get("short_name") or c.get("name") or b.get("short_name") or lid),
                "kind": "priority_inlaw",
                "closed_pct_before": b_pct,
                "closed_pct_now": c_pct,
                "delta_pp": d_pp,
                "ancestors_before": b_anc,
                "ancestors_now": c_anc,
                "ancestors_delta": d_anc,
                "open_leaves": c.get("open_leaves"),
                "needs_proof": c.get("needs_proof"),
            }
        )
    return out


class RunResultsCache:
    """Thread-safe mtime + TTL cache for `/api/results.json`."""

    def __init__(self, archive_root: Path | None = None, ttl_sec: float = 15.0) -> None:
        self.archive_root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
        self.ttl_sec = ttl_sec
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, tuple[Any, ...], dict[str, Any]]] = {}

    def _resolve_run_id(self, requested: str | None) -> str:
        if requested and requested.strip():
            return _safe_run_id(requested)
        hb = _read_json_safe(self.archive_root / ".cache/run-status.json") or {}
        if hb.get("run_id"):
            return _safe_run_id(str(hb["run_id"]))
        cr = self.archive_root / ".cache/current-run"
        if cr.is_file():
            try:
                txt = cr.read_text(encoding="utf-8").strip()
                if txt:
                    return _safe_run_id(txt)
            except OSError:
                pass
        base_dir = self.archive_root / ".cache/run-baselines"
        if base_dir.is_dir():
            files = sorted(base_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            if files:
                return files[0].stem
        return ""

    def get(self, *, run_id: str | None = None, now: datetime | None = None) -> dict[str, Any]:
        eff_run = self._resolve_run_id(run_id)
        now_dt = now or datetime.now(timezone.utc)
        now_ts = time.monotonic()

        tree_p = self.archive_root / "family/tree.json"
        src_p = self.archive_root / "family/sources.json"
        port_p = self.archive_root / "site/portraits.json"
        base_p = self.archive_root / ".cache/run-baselines" / f"{eff_run}.json" if eff_run else self.archive_root / ".cache/run-baselines/_none"
        notes_p = self.archive_root / ".cache/run-notes" / f"{eff_run}.jsonl" if eff_run else self.archive_root / ".cache/run-notes/_none"
        sum_p = self.archive_root / ".cache/run-summaries" / f"{eff_run}.json" if eff_run else self.archive_root / ".cache/run-summaries/_none"
        hb_p = self.archive_root / ".cache/run-status.json"

        sig = (
            _file_sig(tree_p),
            _file_sig(src_p),
            _file_sig(port_p),
            _file_sig(base_p),
            _file_sig(notes_p),
            _file_sig(sum_p),
            _file_sig(hb_p),
        )
        with self._lock:
            hit = self._cache.get(eff_run)
            if hit is not None:
                c_ts, c_sig, c_payload = hit
                if c_sig == sig and (now_ts - c_ts) < self.ttl_sec:
                    return c_payload

        payload = build_results_payload(self.archive_root, run_id=eff_run or None, now=now_dt)
        with self._lock:
            self._cache[eff_run] = (now_ts, sig, payload)
        return payload


def build_results_payload(
    archive_root: Path | None = None,
    *,
    run_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute the full read-only Run Results payload for `/results`."""
    root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
    now_dt = now or datetime.now(timezone.utc)

    hb = _read_json_safe(root / ".cache/run-status.json") or {}
    eff_run = _safe_run_id(run_id) or _safe_run_id(str(hb.get("run_id") or ""))
    if not eff_run:
        cr = root / ".cache/current-run"
        if cr.is_file():
            try:
                eff_run = _safe_run_id(cr.read_text(encoding="utf-8").strip())
            except OSError:
                eff_run = ""

    base_data = _read_json_safe(root / ".cache/run-baselines" / f"{eff_run}.json") if eff_run else None
    sum_data = _read_json_safe(root / ".cache/run-summaries" / f"{eff_run}.json") if eff_run else None
    sum_cur = (sum_data or {}).get("current") if isinstance((sum_data or {}).get("current"), dict) else None
    sum_deltas = (sum_data or {}).get("deltas") if isinstance((sum_data or {}).get("deltas"), dict) else {}

    tree_data = _read_json_safe(root / "family/tree.json") or {}
    people_list = tree_data.get("people") if isinstance(tree_data.get("people"), list) else []
    people_by_id: dict[str, dict[str, Any]] = {
        str(p["id"]): p for p in people_list if isinstance(p, dict) and p.get("id")
    }
    src_data = _read_json_safe(root / "family/sources.json") or {}
    live_sources_count = len(src_data.get("sources") or []) if isinstance(src_data.get("sources"), list) else None
    port_data = _read_json_safe(root / "site/portraits.json") or {}
    live_portraits_count = len(port_data.get("portraits") or []) if isinstance(port_data.get("portraits"), list) else None

    base_dt = _parse_iso((base_data or {}).get("captured_utc")) or _parse_iso(hb.get("started_utc"))
    since_date = base_dt.strftime("%Y-%m-%d") if base_dt else now_dt.strftime("%Y-%m-%d")
    since_ts = base_dt.timestamp() if base_dt else (now_dt.timestamp() - 24 * 3600.0)
    end_dt = _parse_iso((sum_cur or {}).get("captured_utc")) if sum_data else None
    until_ts = (end_dt.timestamp() + 60.0) if end_dt is not None else None

    merged_deltas, proof_upgrades, ceilings_advanced, added_src_ids, person_to_contrib = _scan_integrated_deltas(
        root,
        since_date=since_date,
        since_ts=since_ts,
        until_ts=until_ts,
    )

    # Exact new people added since baseline snapshot_ids
    snap_ids = (base_data or {}).get("snapshot_ids") if isinstance((base_data or {}).get("snapshot_ids"), dict) else {}
    base_people_ids = {str(x) for x in (snap_ids.get("people") or []) if x}
    new_people_raw: list[dict[str, Any]] = []
    if base_people_ids:
        new_people_raw = [p for pid, p in people_by_id.items() if pid not in base_people_ids]
        run_people = sum_deltas.get("people")
        if until_ts is not None and run_people is not None and len(new_people_raw) > int(run_people):
            # The tree has grown since this run closed: keep only people merged inside its own window.
            new_people_raw = [p for p in new_people_raw if str(p["id"]) in person_to_contrib]
    else:
        # Fallback when no baseline snapshot_ids exist: use added_people from today's .integrated.json
        seen: set[str] = set()
        for d in merged_deltas:
            for pid in d.get("added_people_ids") or []:
                if pid in people_by_id and pid not in seen:
                    seen.add(pid)
                    new_people_raw.append(people_by_id[pid])

    try:
        archive_cfg = _load_archive_config(root) or {}
    except Exception:
        archive_cfg = {}
    branch_rules = _build_config_branch_rules(archive_cfg, sum_cur)

    # Build person_id -> friendly line label map from archive config & summary
    name_by_id = {pid: str(p.get("name") or pid) for pid, p in people_by_id.items()}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in new_people_raw:
        pid = str(p.get("id") or "")
        lifespan, place = _person_lifespan_and_place(p)
        grp = _friendly_group_label(p, {}, branch_rules=branch_rules)
        grouped[grp].append(
            {
                "id": pid,
                "name": str(p.get("name") or pid),
                "sex": str(p.get("sex") or ""),
                "branch": str(p.get("branch") or ""),
                "lifespan": lifespan,
                "place": place,
                "sources_count": len(p.get("sources") or []) if isinstance(p.get("sources"), list) else 0,
                "contribution_id": person_to_contrib.get(pid),
                "summary": str(p.get("summary") or "")[:180],
            }
        )

    new_people_groups = []
    for grp_label, rows in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        rows.sort(key=lambda r: (r.get("lifespan") or "9999", r.get("name") or ""))
        new_people_groups.append({"label": grp_label, "count": len(rows), "people": rows})

    # Resolve human names on proof upgrades
    for up in proof_upgrades:
        up["parent_name"] = name_by_id.get(up["parent"], up["parent"])
        up["child_name"] = name_by_id.get(up["child"], up["child"])

    # Run notes (primary source for Breakthroughs & Story Highlights)
    notes = _parse_run_notes(root / ".cache/run-notes" / f"{eff_run}.jsonl") if eff_run else []
    highlights = list(notes)
    if not highlights and sum_data:
        for idx, b in enumerate(sum_data.get("highlights_bullets") or []):
            highlights.append(
                {
                    "id": f"sum-{idx}",
                    "ts_utc": (sum_cur or {}).get("captured_utc"),
                    "kind": "breakthrough",
                    "impact": "story",
                    "line": "",
                    "anchor": "",
                    "text": str(b),
                }
            )

    # Headline metrics
    base_people_cnt = (base_data or {}).get("people_count")
    people_added = len(new_people_raw) if base_people_ids else (
        (len(people_by_id) - int(base_people_cnt)) if base_people_cnt is not None else len(new_people_raw)
    )
    finished = until_ts is not None
    if finished and sum_deltas.get("people") is not None:
        people_added = int(sum_deltas["people"])
    people_now = (sum_cur or {}).get("people_count") if finished else None
    if people_now is None:
        people_now = len(people_by_id)
    priority_lines = _build_priority_lines(base_data, sum_cur)
    bio_rows = [r for r in priority_lines if r["kind"] == "biological"]
    inlaw_rows = [r for r in priority_lines if r["kind"] == "priority_inlaw"]

    bio_splits = [
        {"id": r["id"], "label": r["label"], "added": r.get("ancestors_delta")}
        for r in bio_rows
        if r.get("ancestors_delta") is not None
    ]
    bio_added = sum_deltas.get("direct_ancestors")
    if bio_added is None and bio_splits:
        bio_added = sum(int(s["added"] or 0) for s in bio_splits)

    priority_added = sum_deltas.get("inlaw_ancestors")
    if priority_added is None:
        inlaw_deltas = [int(r["ancestors_delta"]) for r in inlaw_rows if r.get("ancestors_delta") is not None]
        priority_added = sum(inlaw_deltas) if inlaw_deltas else None

    base_port_cnt = (base_data or {}).get("portraits_count")
    portraits_added = (
        (int(live_portraits_count) - int(base_port_cnt))
        if (live_portraits_count is not None and base_port_cnt is not None)
        else sum_deltas.get("portraits")
    )
    portraits_now = live_portraits_count
    if finished and sum_deltas.get("portraits") is not None:
        portraits_added = sum_deltas["portraits"]
        portraits_now = (sum_cur or {}).get("portraits_count", live_portraits_count)

    sources_added = len(added_src_ids)
    combined_before = (base_data or {}).get("combined_closed_pct")
    combined_now = (sum_cur or {}).get("combined_closed_pct")
    if combined_now is None:
        combined_now = combined_before

    # Available runs for quick switcher
    avail_runs: list[str] = []
    bdir = root / ".cache/run-baselines"
    if bdir.is_dir():
        for bf in sorted(bdir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:15]:
            avail_runs.append(bf.stem)
    if eff_run and eff_run not in avail_runs:
        avail_runs.insert(0, eff_run)

    arch_title = str((archive_cfg.get("archive") or {}).get("title") or "Family Archive")
    verdict = (sum_data or {}).get("verdict") if isinstance((sum_data or {}).get("verdict"), dict) else {}

    return {
        "generated_utc": now_dt.isoformat(timespec="seconds"),
        "archive_title": arch_title,
        "run_id": eff_run or None,
        "phase": str(hb.get("phase") or ("completed" if sum_data else "unknown")),
        "started_utc": (base_data or {}).get("captured_utc") or hb.get("started_utc"),
        "updated_utc": hb.get("heartbeat_utc") or (sum_cur or {}).get("captured_utc"),
        "has_baseline": bool(base_data),
        "has_summary": bool(sum_data),
        "verdict": {
            "grade": str(verdict.get("grade") or ""),
            "tier": str(verdict.get("tier") or ""),
            "summary": str(verdict.get("summary") or ""),
        },
        "available_runs": avail_runs,
        "headline": {
            "people_before": base_people_cnt,
            "people_now": people_now,
            "people_added": people_added,
            "bio_ancestors_added": bio_added,
            "bio_splits": bio_splits,
            "priority_ancestors_added": priority_added,
            "proof_upgrades_count": len(proof_upgrades),
            "sources_now": live_sources_count,
            "sources_added": sources_added,
            "portraits_now": portraits_now,
            "portraits_added": portraits_added,
            "deltas_merged": len(merged_deltas),
            "combined_closed_pct_before": combined_before,
            "combined_closed_pct_now": combined_now,
            "ceilings_added": (
                sum_deltas.get("ceilings")
                if sum_deltas.get("ceilings") is not None
                else len(ceilings_advanced)
            ),
        },
        "highlights": highlights,
        "new_people_count": len(new_people_raw),
        "new_people_groups": new_people_groups,
        "proof_upgrades_total": len(proof_upgrades),
        "proof_upgrades": proof_upgrades[:60],
        "ceilings_advanced_total": len(ceilings_advanced),
        "ceilings_advanced": ceilings_advanced[:40],
        "priority_lines": priority_lines,
        "merged_deltas": merged_deltas,
    }
