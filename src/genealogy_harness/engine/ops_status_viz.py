"""Read-only visualization dataset aggregator for the Operations Status Page (`/api/viz`).

Computes compact, mtime-cached projections from existing archive files without ever writing
to disk or touching `site/`. Archive-agnostic and strictly config-driven (`archive.config.json`).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
from typing import Any

from genealogy_harness.config import parse_subscription_expiry as _parse_subscription_expiry
from genealogy_harness.engine import portal_status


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


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _dir_sig(path: Path, suffix: str = ".json") -> tuple[int, int, int]:
    if not path.is_dir():
        return (0, 0, 0)
    count = 0
    max_mtime = 0
    total_size = 0
    try:
        for entry in os.scandir(path):
            if not entry.is_file() or not entry.name.endswith(suffix):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            count += 1
            if st.st_mtime_ns > max_mtime:
                max_mtime = st.st_mtime_ns
            total_size += st.st_size
    except OSError:
        return (0, 0, 0)
    return (count, max_mtime, total_size)


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def normalize_service(raw: str | None) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return "unknown"
    if s in {"agy", "antigravity"} or s.startswith(("agy", "antigravity", "browser_")):
        return "antigravity"
    if s.startswith("claude"):
        return "claude"
    if s.startswith("codex"):
        return "codex"
    if s.startswith("gemini") or s.startswith("gem"):
        return "gemini"
    return s


def compute_viz_version(archive_root: Path, bb_paths: list[Path]) -> str:
    """Fast stat()-only fingerprint covering every source read by `/api/viz`.

    Includes a 5-minute UTC time bucket so time-relative projections (12h swimlane
    window, Archion `is_today` / `days_remaining`) refresh even when files are quiet.
    """
    time_bucket = int(datetime.now(timezone.utc).timestamp() // 300)
    parts: list[Any] = [
        time_bucket,
        _dir_sig(archive_root / ".cache/run-summaries", ".json"),
        _dir_sig(archive_root / ".cache/run-notes", ".jsonl"),
        _file_sig(archive_root / "project/progress-history.jsonl"),
        _file_sig(archive_root / ".cache/run-velocity.jsonl"),
        _file_sig(archive_root / "project/frontier-ceilings.json"),
        _file_sig(archive_root / "project/portal-status.json"),
        _file_sig(archive_root / "site/portraits.json"),
        _file_sig(archive_root / "site/places.json"),
        _file_sig(archive_root / "archive.config.json"),
        _file_sig(archive_root / ".ledger/local/portals.json"),
        [_file_sig(p) for p in bb_paths],
    ]
    raw = json.dumps(parts, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def _percentile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    idx = max(0, min(len(sorted_vals) - 1, int(len(sorted_vals) * q)))
    return round(sorted_vals[idx], 2)


def _cohort_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rates = sorted(r["rate"] for r in rows if r.get("rate") is not None)
    zeros = sum(1 for v in rates if v == 0.0)
    positives = len(rates) - zeros
    return {
        "count": len(rates),
        "zero_count": zeros,
        "positive_count": positives,
        "median": _percentile(rates, 0.5),
        "iqr_low": _percentile(rates, 0.25),
        "iqr_high": _percentile(rates, 0.75),
        "max": round(rates[-1], 2) if rates else None,
    }


def parse_velocity_full(vel_path: Path) -> dict[str, Any]:
    """Read all finite velocity rows including zeros, preserving metric cohorts."""
    empty_cohort = _cohort_summary([])
    if not vel_path.is_file():
        return {
            "available": False,
            "closures_per_active_hour_low": None,
            "closures_per_active_hour_high": None,
            "median": None,
            "sample_runs": 0,
            "total_runs": 0,
            "zero_runs": 0,
            "positive_runs": 0,
            "cohorts": {"all": empty_cohort, "frontier_v2": empty_cohort, "legacy": empty_cohort},
            "points": [],
        }

    points: list[dict[str, Any]] = []
    try:
        lines = vel_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []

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
        rate: float | None = None
        rate_key = ""
        for key in ("resolved_per_hour", "leaves_per_hour"):
            try:
                cand = float(row.get(key))
            except (TypeError, ValueError):
                continue
            if math.isfinite(cand) and cand >= 0.0:
                rate = round(cand, 3)
                rate_key = key
                break
        if rate is None:
            continue
        metric_tag = str(row.get("metric") or ("legacy" if rate_key == "leaves_per_hour" else "legacy"))
        cohort = "frontier_v2" if metric_tag == "frontier_v2" else "legacy"
        act_h = None
        try:
            ah = float(row.get("active_hours"))
            if math.isfinite(ah) and ah >= 0:
                act_h = round(ah, 2)
        except (TypeError, ValueError):
            pass
        points.append(
            {
                "run_id": str(row.get("run_id") or ""),
                "ts_utc": row.get("ts_utc"),
                "rate": rate,
                "active_hours": act_h,
                "metric": metric_tag,
                "cohort": cohort,
                "resolved_units": row.get("resolved_units"),
                "leaves_closed": row.get("leaves_closed"),
            }
        )

    if not points:
        return {
            "available": False,
            "closures_per_active_hour_low": None,
            "closures_per_active_hour_high": None,
            "median": None,
            "sample_runs": 0,
            "total_runs": 0,
            "zero_runs": 0,
            "positive_runs": 0,
            "cohorts": {"all": empty_cohort, "frontier_v2": empty_cohort, "legacy": empty_cohort},
            "points": [],
        }

    all_c = _cohort_summary(points)
    v2_c = _cohort_summary([p for p in points if p["cohort"] == "frontier_v2"])
    leg_c = _cohort_summary([p for p in points if p["cohort"] == "legacy"])
    return {
        "available": True,
        "closures_per_active_hour_low": round(all_c["iqr_low"], 1) if all_c["iqr_low"] is not None else None,
        "closures_per_active_hour_high": round(all_c["iqr_high"], 1) if all_c["iqr_high"] is not None else None,
        "median": round(all_c["median"], 1) if all_c["median"] is not None else None,
        "sample_runs": all_c["count"],
        "total_runs": all_c["count"],
        "zero_runs": all_c["zero_count"],
        "positive_runs": all_c["positive_count"],
        "cohorts": {"all": all_c, "frontier_v2": v2_c, "legacy": leg_c},
        "points": points,
    }


def _downsample(vals: list[int | float], max_points: int = 18) -> list[int | float]:
    if len(vals) <= max_points:
        return vals
    out: list[int | float] = []
    step = (len(vals) - 1) / float(max_points - 1)
    for i in range(max_points):
        out.append(vals[int(round(i * step))])
    return out


def _perspective_prefixes(configured_perspectives: list[dict[str, Any]]) -> list[tuple[str, str, list[str]]]:
    """Build `(id, label, candidate_key_prefixes)` for each configured primary perspective."""
    out: list[tuple[str, str, list[str]]] = []
    for p in configured_perspectives:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        pid = str(p["id"])
        lbl = str(p.get("label") or pid)
        cands = [pid.lower(), lbl.lower(), lbl.lower()[:4]]
        out.append((pid, lbl, list(dict.fromkeys(c for c in cands if c))))
    return out


def _find_prefixed_metric(row: dict[str, Any], prefixes: list[str], suffix: str) -> Any:
    by_pref: dict[str, Any] = {}
    for k, v in row.items():
        if k.endswith(suffix) and not k.startswith(("combined_", "priority_secondary_")) and v is not None:
            by_pref[k[: -len(suffix)].lower()] = v
    for cand in prefixes:
        if cand in by_pref:
            return by_pref[cand]
    return None


def _build_progress_history(
    path: Path,
    configured_perspectives: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Read `project/progress-history.jsonl`, deduping to latest row per calendar date."""
    if not path.is_file():
        return []
    persps = _perspective_prefixes(configured_perspectives)
    p_a = persps[0][2] if len(persps) >= 1 else ["line_a"]
    p_b = persps[1][2] if len(persps) >= 2 else ["line_b"]
    by_date: dict[str, dict[str, Any]] = {}
    order: list[str] = []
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
        d = str(row.get("date") or "").strip()
        if not d:
            continue
        if d not in by_date:
            order.append(d)
        by_date[d] = {
            "date": d,
            "people": row.get("people"),
            "line_a_pct": _find_prefixed_metric(row, p_a, "_closed_pct"),
            "line_b_pct": _find_prefixed_metric(row, p_b, "_closed_pct"),
            "line_a_anc": _find_prefixed_metric(row, p_a, "_ancestors"),
            "line_b_anc": _find_prefixed_metric(row, p_b, "_ancestors"),
            "priority_pct": row.get("priority_secondary_closed_pct"),
            "priority_anc": row.get("priority_secondary_ancestors"),
        }
    return [by_date[d] for d in order]


def _extract_persp_pcts(
    cur: dict[str, Any],
    configured_perspectives: list[dict[str, Any]],
) -> tuple[float | None, float | None]:
    p_raw = cur.get("perspectives")
    by_id: dict[str, dict[str, Any]] = {}
    if isinstance(p_raw, list):
        for item in p_raw:
            if isinstance(item, dict) and item.get("id"):
                by_id[str(item["id"])] = item
    elif isinstance(p_raw, dict):
        for k, v in p_raw.items():
            if isinstance(v, dict):
                by_id[str(k)] = v
            elif isinstance(v, (int, float)):
                by_id[str(k)] = {"closed_pct": v}

    persps = _perspective_prefixes(configured_perspectives)
    a = by_id.get(persps[0][0], {}).get("closed_pct") if len(persps) >= 1 else None
    b = by_id.get(persps[1][0], {}).get("closed_pct") if len(persps) >= 2 else None
    if a is None and len(persps) >= 1:
        a = _find_prefixed_metric(cur, persps[0][2], "_closed_pct")
    if b is None and len(persps) >= 2:
        b = _find_prefixed_metric(cur, persps[1][2], "_closed_pct")
    return a, b


def _infer_world_for_bio_line(line: dict[str, Any], arch_cfg: dict[str, Any]) -> str:
    """Resolve a biological line's configured world purely from `archive.config.json`."""
    lid = str(line.get("id") or "").lower()
    gp_tokens = {t for t in re.split(r"[^a-z0-9]+", str(line.get("grandparent") or "").lower()) if len(t) >= 4}
    name_tokens = {t for t in re.split(r"[^a-z0-9]+", str(line.get("name") or "").lower()) if len(t) >= 4}
    side = str(line.get("side") or "").lower()
    worlds = [w for w in (arch_cfg.get("worlds") or []) if isinstance(w, dict) and w.get("id")]

    # 1. Exact anchor or progress_root ID match
    for w in worlds:
        anchors = {str(a).lower() for a in (w.get("anchors") or [])}
        proots = {str(r.get("id")).lower() for r in (w.get("progress_roots") or []) if isinstance(r, dict) and r.get("id")}
        if lid and (lid in anchors or lid in proots):
            return str(w["id"])

    # 2. Match via anchor_labels lookup
    for aid, info in (arch_cfg.get("anchor_labels") or {}).items():
        if not isinstance(info, dict) or not info.get("world"):
            continue
        if str(aid).lower() == lid:
            return str(info["world"])

    # 3. Token overlap with world name / short / anchors on matching side
    side_worlds = [w for w in worlds if str(w.get("side") or "").lower() == side] or worlds
    best_wid = ""
    best_score = 0
    for w in side_worlds:
        blob = " ".join(
            [str(w.get("name") or ""), str(w.get("short") or ""), " ".join(str(a) for a in (w.get("anchors") or []))]
        ).lower()
        score = sum(2 for t in gp_tokens if t in blob) + sum(1 for t in name_tokens if t in blob)
        if score > best_score:
            best_score = score
            best_wid = str(w["id"])
    if best_wid:
        return best_wid
    return str(side_worlds[0]["id"]) if side_worlds else ""


def _unmeasured_priority_lines(
    archive_root: Path, arch_cfg: dict[str, Any], measured_ids: set[str]
) -> list[dict[str, Any]]:
    """Count configured priority lines that the latest run summary predates.

    Shares stay unset until a run measures the line, so the page never shows an invented percentage.
    """
    missing = [
        r for r in arch_cfg.get("secondary_roots") or []
        if isinstance(r, dict) and r.get("id") and r.get("root_id") and r.get("priority_line")
        and str(r["id"]) not in measured_ids
    ]
    if not missing:
        return []
    tree = _read_json_safe(archive_root / "family/tree.json") or {}
    people = {str(p["id"]) for p in tree.get("people") or [] if isinstance(p, dict) and p.get("id")}
    parents: dict[str, set[str]] = defaultdict(set)
    for rel in tree.get("relationships") or []:
        if isinstance(rel, dict) and rel.get("type") == "parent" and rel.get("parent") and rel.get("child"):
            parents[str(rel["child"])].add(str(rel["parent"]))
    ceilings = (_read_json_safe(archive_root / "project/frontier-ceilings.json") or {}).get("ceilings") or []
    closed = {str(c.get("person_id")) for c in ceilings if isinstance(c, dict)}

    rows: list[dict[str, Any]] = []
    for r in missing:
        root_id = str(r["root_id"])
        if root_id not in people:
            continue
        seen = {root_id}
        queue = [root_id]
        while queue:
            for parent in parents[queue.pop()] - seen:
                seen.add(parent)
                queue.append(parent)
        ancestors = len(seen) - 1
        name = str(r.get("name") or r["id"])
        rows.append(
            {
                "id": str(r["id"]),
                "root_id": root_id,
                "name": name,
                "short_name": name,
                "anchor": str(r.get("anchor") or ""),
                "family_group_label": str(r.get("family_group_label") or name),
                "world_id": str(r.get("world_id") or ""),
                "kinship": str(r.get("lineage_type") or "step_family"),
                "unmeasured": True,
                "closed_pct": None,
                "open_leaves": sum(1 for pid in seen if not parents[pid] and pid not in closed),
                "needs_proof": 0,
                "ancestors": ancestors,
                "ancestors_start": ancestors,
                "ancestors_spark": [ancestors],
                "earliest_year": None,
                "shallow_wall": False,
            }
        )
    return rows


def _match_line_id(note: dict[str, Any], all_lines: list[dict[str, Any]]) -> str | None:
    """Attribute a run note to a family line only on an explicit id, full line name or whole-word surname.

    Given names and generic words ("Anna" inside "Hannah") must never decide the line.
    """
    if note.get("line_id"):
        return str(note["line_id"])
    hay = f"{note.get('line', '')} {note.get('anchor', '')} {note.get('text', '')}"
    if not hay.strip():
        return None

    def _has(word: str) -> bool:
        return bool(word) and re.search(rf"(?<!\w){re.escape(word)}(?!\w)", hay) is not None

    for ln in all_lines:
        lid = str(ln.get("id") or "")
        if _has(lid) or _has(str(ln.get("name") or "")) or _has(str(ln.get("short_name") or "")):
            return lid
    for ln in all_lines:
        # Descriptive labels such as "Unknown parent (theory)" end in a lowercase or bracketed word, so they have no surname.
        surname = str(ln.get("short_name") or ln.get("name") or "").split(" ")[-1]
        if len(surname) >= 4 and surname[:1].isupper() and _has(surname):
            return str(ln.get("id") or "")
    return None


def _build_portal_heatmap(
    ps_data: dict[str, Any] | None,
    now_dt: datetime,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    raw_portals = (ps_data or {}).get("portals") or {}
    window_start = now_dt - timedelta(hours=12)
    portal_events: list[dict[str, Any]] = []
    heatmaps: list[dict[str, Any]] = []

    today_utc = now_dt.date()
    day_list = [(today_utc - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
    day_idx = {d: i for i, d in enumerate(day_list)}

    archion_by_day: dict[str, int] = defaultdict(int)

    for origin, label, _login_url in portal_status.PRIORITY_AUTH_PORTALS:
        rec = raw_portals.get(origin) or {}
        ulog = rec.get("usage_log") if isinstance(rec.get("usage_log"), list) else []
        grid: list[list[list[int]]] = [[[0, 0] for _ in range(24)] for _ in range(7)]
        for entry in ulog:
            if not isinstance(entry, dict):
                continue
            dt = _parse_iso(entry.get("ts_utc"))
            if dt is None:
                continue
            q = 0
            try:
                q = max(0, int(entry.get("queries") or 0))
            except (TypeError, ValueError):
                q = 0
            st = str(entry.get("status") or "ok").lower()
            sev = 2 if st in {"rate_limited", "turnstile", "auth_expired", "down", "blocked"} else (1 if q > 0 or st == "ok" else 0)
            d_iso = dt.date().isoformat()
            if origin == "archion.de":
                archion_by_day[d_iso] += q
            if d_iso in day_idx:
                cell = grid[day_idx[d_iso]][dt.hour]
                cell[0] += q
                if sev > cell[1]:
                    cell[1] = sev
            if dt >= window_start:
                portal_events.append(
                    {
                        "origin": origin,
                        "label": label,
                        "ts_utc": dt.isoformat(timespec="seconds"),
                        "queries": q,
                        "status": st,
                        "note": str(entry.get("note") or "")[:180],
                    }
                )
        heatmaps.append(
            {
                "origin": origin,
                "label": label,
                "days": day_list,
                "grid": grid,
            }
        )

    portal_events.sort(key=lambda e: e["ts_utc"])
    return portal_events, heatmaps, dict(archion_by_day)


def _build_lease_spans(bb_paths: list[Path], now_dt: datetime, window_hours: float = 12.0) -> list[dict[str, Any]]:
    """Read-only tail scan over all blackboard JSONL files to reconstruct last-12h lease spans."""
    cutoff = now_dt - timedelta(hours=window_hours)
    by_unit: dict[str, dict[str, Any]] = {}
    for path in bb_paths:
        if not path.is_file():
            continue
        try:
            size = path.stat().st_size
            with path.open("rb") as fh:
                if size > 2_000_000:
                    fh.seek(size - 2_000_000)
                    fh.readline()
                raw_lines = fh.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for raw in raw_lines:
            line = raw.strip()
            if not line or '"lease"' not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict) or ev.get("kind") != "lease":
                continue
            ts = _parse_iso(ev.get("ts_utc") or ev.get("leased_utc"))
            exp = _parse_iso(ev.get("expires_utc"))
            if ts is None and exp is None:
                continue
            ref_dt = ts or exp
            if ref_dt is not None and ref_dt < cutoff and (exp is None or exp < cutoff):
                continue
            uid = str(ev.get("unit_id") or "").strip()
            if not uid:
                continue
            svc = normalize_service(ev.get("service"))
            released = bool(ev.get("released", False))
            cur = by_unit.get(uid)
            if cur is None:
                cur = {
                    "unit_id": uid,
                    "service": svc,
                    "run_id": str(ev.get("run_id") or ""),
                    "person_id": str(ev.get("person_id") or ""),
                    "archival_id": str(ev.get("archival_id") or ""),
                    "band": str(ev.get("band") or ""),
                    "start_dt": ts or exp,
                    "end_dt": ts if released else exp,
                    "expires_dt": exp,
                    "released": released,
                }
                by_unit[uid] = cur
            else:
                if ts is not None and (cur["start_dt"] is None or ts < cur["start_dt"]):
                    cur["start_dt"] = ts
                if released:
                    cur["released"] = True
                    if ts is not None:
                        cur["end_dt"] = ts
                elif exp is not None and (cur["expires_dt"] is None or exp > cur["expires_dt"]):
                    cur["expires_dt"] = exp
                    if not cur["released"]:
                        cur["end_dt"] = exp
                if not cur["person_id"] and ev.get("person_id"):
                    cur["person_id"] = str(ev["person_id"])
                if not cur["archival_id"] and ev.get("archival_id"):
                    cur["archival_id"] = str(ev["archival_id"])
                if not cur["band"] and ev.get("band"):
                    cur["band"] = str(ev["band"])

    spans: list[dict[str, Any]] = []
    for rec in by_unit.values():
        st = rec["start_dt"]
        if st is None:
            continue
        rel = bool(rec["released"])
        exp = rec["expires_dt"]
        if rel:
            end = rec["end_dt"] or st
            active = False
            expired_unreleased = False
        elif exp is not None and exp > now_dt:
            end = now_dt
            active = True
            expired_unreleased = False
        else:
            end = exp or (st + timedelta(minutes=15))
            active = False
            expired_unreleased = True
        if end < cutoff:
            continue
        if end < st:
            end = st
        spans.append(
            {
                "unit_id": rec["unit_id"],
                "service": rec["service"],
                "run_id": rec["run_id"],
                "person_id": rec["person_id"],
                "archival_id": rec["archival_id"],
                "band": rec["band"],
                "start_utc": st.isoformat(timespec="seconds"),
                "end_utc": end.isoformat(timespec="seconds"),
                "expires_utc": exp.isoformat(timespec="seconds") if exp else None,
                "active": active,
                "released": rel,
                "expired_unreleased": expired_unreleased,
            }
        )
    spans.sort(key=lambda s: s["start_utc"], reverse=True)
    return spans[:160]


def _parse_notes_file(path: Path, run_id: str) -> list[dict[str, Any]]:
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
            "run_id": run_id,
            "ts_utc": row.get("ts_utc"),
            "kind": str(row.get("kind") or "find"),
            "impact": str(row.get("impact") or "find"),
            "line": str(row.get("line") or ""),
            "anchor": str(row.get("anchor") or ""),
            "text": str(row.get("text") or ""),
            "line_id": row.get("line_id"),
            "person_id": row.get("person_id"),
            "event_year": row.get("event_year"),
            "generation": row.get("generation"),
            "place": row.get("place"),
        }
    return [notes[nid] for nid in order if nid not in retracted and notes[nid].get("text")]


def build_viz_payload(
    archive_root: Path,
    *,
    now: datetime,
    configured_perspectives: list[dict[str, Any]],
    arch_cfg: dict[str, Any],
    local_cfg: dict[str, Any],
    ps_data: dict[str, Any] | None,
    active_run_id: str,
    bb_paths: list[Path],
    viz_version: str,
) -> dict[str, Any]:
    """Assemble the complete read-only `/api/viz` payload."""
    persp_meta = _perspective_prefixes(configured_perspectives)
    label_a = persp_meta[0][1] if len(persp_meta) >= 1 else "Line A"
    label_b = persp_meta[1][1] if len(persp_meta) >= 2 else "Line B"

    # 1. Read all archived run summaries chronologically
    sum_dir = archive_root / ".cache/run-summaries"
    raw_summaries: list[tuple[str, str, dict[str, Any]]] = []
    if sum_dir.is_dir():
        for sf in sum_dir.glob("*.json"):
            sdata = _read_json_safe(sf)
            if not sdata:
                continue
            cur = sdata.get("current") or {}
            ts_str = str(
                cur.get("captured_utc")
                or datetime.fromtimestamp(sf.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
            )
            raw_summaries.append((ts_str, sf.stem, sdata))
    raw_summaries.sort(key=lambda x: x[0])

    bio_history: dict[str, list[dict[str, Any]]] = defaultdict(list)
    inlaw_history: dict[str, list[dict[str, Any]]] = defaultdict(list)
    runs_out: list[dict[str, Any]] = []
    portrait_history: list[dict[str, Any]] = []

    for ts_str, rid, sdata in raw_summaries:
        cur = sdata.get("current") or {}
        ver = sdata.get("verdict") or {}
        deltas = sdata.get("deltas") or {}
        cbs = cur.get("ceilings_by_state") or {}
        pa, pb = _extract_persp_pcts(cur, configured_perspectives)
        runs_out.append(
            {
                "run_id": rid,
                "ts_utc": ts_str,
                "grade": str(ver.get("grade") or ""),
                "tier": str(ver.get("tier") or ""),
                "active_hours": sdata.get("active_hours"),
                "elapsed_hours": sdata.get("elapsed_hours"),
                "combined_pct": cur.get("combined_closed_pct"),
                "line_a_pct": pa,
                "line_b_pct": pb,
                "direct_ancestors": cur.get("direct_ancestors"),
                "ceilings_total": cur.get("ceilings_count"),
                "ceilings_floor": cbs.get("historical_floor"),
                "ceilings_offline": cbs.get("offline_wall"),
                "ceilings_exhausted": cbs.get("online_exhausted"),
                "bio_portraits_covered": cur.get("bio_portraits_covered"),
                "bio_portraits_eligible": cur.get("bio_portraits_eligible"),
                "evidence_files": cur.get("evidence_files"),
                "bio_delta": deltas.get("direct_ancestors"),
                "ceilings_delta": deltas.get("ceilings"),
                "evidence_delta": deltas.get("evidence_files"),
            }
        )
        if cur.get("bio_portraits_covered") is not None:
            portrait_history.append(
                {
                    "run_id": rid,
                    "ts_utc": ts_str,
                    "covered": cur.get("bio_portraits_covered"),
                    "eligible": cur.get("bio_portraits_eligible"),
                }
            )
        for g in cur.get("bio_ggps") or []:
            if isinstance(g, dict) and g.get("id"):
                bio_history[str(g["id"])].append(
                    {"anc": g.get("ancestors"), "closed": g.get("closed_pct"), "open": g.get("open_leaves")}
                )
        for g in cur.get("inlaw_lines") or []:
            if isinstance(g, dict) and g.get("id"):
                inlaw_history[str(g["id"])].append(
                    {"anc": g.get("ancestors"), "closed": g.get("closed_pct"), "open": g.get("open_leaves")}
                )

    latest_cur = raw_summaries[-1][2].get("current") if raw_summaries else {}
    as_of_utc = raw_summaries[-1][0] if raw_summaries else None

    # 2. Lineage ledger rows (biological + adoptive/legal + priority step-family/in-law)
    sec_meta = {str(r.get("id")): r for r in (arch_cfg.get("secondary_roots") or []) if isinstance(r, dict) and r.get("id")}
    bio_lines: list[dict[str, Any]] = []
    for g in (latest_cur or {}).get("bio_ggps") or []:
        if not isinstance(g, dict):
            continue
        lid = str(g.get("id") or "")
        hist = bio_history.get(lid) or []
        anc_series = [h["anc"] for h in hist if h.get("anc") is not None]
        closed_pct = float(g.get("closed_pct") or 0.0)
        anc_now = int(g.get("ancestors") or 0)
        bio_lines.append(
            {
                "id": lid,
                "name": str(g.get("name") or lid),
                "short_name": str(g.get("short_name") or g.get("name") or lid),
                "grandparent": str(g.get("grandparent") or ""),
                "short_gp": str(g.get("short_gp") or ""),
                "side": str(g.get("side") or ""),
                "world_id": _infer_world_for_bio_line(g, arch_cfg),
                "kinship": "biological",
                "closed_pct": round(closed_pct, 1),
                "hard_closed_pct": round(float(g.get("hard_closed_pct") or 0.0), 1),
                "soft_exhausted_pct": round(float(g.get("soft_exhausted_pct") or 0.0), 1),
                "needs_proof_pct": round(float(g.get("needs_proof_pct") or 0.0), 1),
                "open_pct": round(float(g.get("open_pct") or 0.0), 1),
                "open_leaves": int(g.get("open_leaves") or 0),
                "needs_proof": int(g.get("needs_proof") or 0),
                "walls_closed_leaves": int(g.get("walls_closed_leaves") or 0),
                "ancestors": anc_now,
                "ancestors_start": anc_series[0] if anc_series else anc_now,
                "ancestors_spark": _downsample(anc_series, 16) if anc_series else [anc_now],
                "closed_start": hist[0].get("closed") if hist else closed_pct,
                "avg_gen": g.get("avg_gen"),
                "max_gen": g.get("max_gen"),
                "earliest_year": g.get("earliest_year"),
                "shallow_wall": bool(closed_pct >= 99.9 and anc_now <= 3),
            }
        )

    priority_lines: list[dict[str, Any]] = []
    for g in (latest_cur or {}).get("inlaw_lines") or []:
        if not isinstance(g, dict):
            continue
        lid = str(g.get("id") or "")
        meta = sec_meta.get(lid) or {}
        hist = inlaw_history.get(lid) or []
        anc_series = [h["anc"] for h in hist if h.get("anc") is not None]
        closed_pct = float(g.get("closed_pct") or 0.0)
        anc_now = int(g.get("ancestors") or 0)
        priority_lines.append(
            {
                "id": lid,
                "root_id": str(g.get("root_id") or meta.get("root_id") or ""),
                "name": str(g.get("name") or lid),
                "short_name": str(g.get("short_name") or g.get("name") or lid),
                "anchor": str(g.get("anchor") or meta.get("anchor") or ""),
                "family_group_label": str(meta.get("family_group_label") or g.get("name") or lid),
                "world_id": str(meta.get("world_id") or ""),
                "kinship": str(meta.get("lineage_type") or "step_family"),
                "closed_pct": round(closed_pct, 1),
                "hard_closed_pct": round(float(g.get("hard_closed_pct") or 0.0), 1),
                "soft_exhausted_pct": round(float(g.get("soft_exhausted_pct") or 0.0), 1),
                "needs_proof_pct": round(float(g.get("needs_proof_pct") or 0.0), 1),
                "open_pct": round(float(g.get("open_pct") or 0.0), 1),
                "open_leaves": int(g.get("open_leaves") or 0),
                "needs_proof": int(g.get("needs_proof") or 0),
                "walls_closed_leaves": int(g.get("walls_closed_leaves") or 0),
                "ancestors": anc_now,
                "ancestors_start": anc_series[0] if anc_series else anc_now,
                "ancestors_spark": _downsample(anc_series, 16) if anc_series else [anc_now],
                "closed_start": hist[0].get("closed") if hist else closed_pct,
                "avg_gen": g.get("avg_gen"),
                "max_gen": g.get("max_gen"),
                "earliest_year": g.get("earliest_year"),
                "shallow_wall": bool(closed_pct >= 99.9 and anc_now <= 3),
            }
        )

    priority_lines.extend(
        _unmeasured_priority_lines(archive_root, arch_cfg, {ln["id"] for ln in priority_lines})
    )

    adoptive_legal_anchors: list[dict[str, Any]] = []
    for aid, info in (arch_cfg.get("anchor_labels") or {}).items():
        if isinstance(info, dict) and info.get("lineage") == "adoptive_legal":
            adoptive_legal_anchors.append(
                {
                    "id": str(aid),
                    "anchor": str(info.get("anchor") or aid),
                    "world_id": str(info.get("world") or ""),
                    "kinship": "adoptive_legal",
                }
            )

    # 3. Frontier totals + ceiling quality breakdown
    f_states = Counter(((latest_cur or {}).get("frontier") or {}).get("states", {}).values())
    fc_data = _read_json_safe(archive_root / "project/frontier-ceilings.json") or {}
    fc_list = fc_data.get("ceilings") if isinstance(fc_data.get("ceilings"), list) else []
    fc_by_state = Counter()
    fc_by_ev = Counter()
    for item in fc_list:
        if not isinstance(item, dict):
            continue
        fc_by_state[str(item.get("state") or "unknown")] += 1
        fc_by_ev[str(item.get("evidence_level") or "unknown_legacy")] += 1

    # 4. Portal events, 7x24 heatmaps, and subscription pass runway (Archion)
    portal_events, portal_heatmaps, archion_by_day = _build_portal_heatmap(ps_data, now)
    arch_sub = (local_cfg.get("subscriptions") or {}).get("archion") or {}
    exp_d = _parse_subscription_expiry(local_cfg, "archion") if isinstance(arch_sub, dict) else None
    today_d = now.date()
    arch_pol = portal_status.get_rate_policy("archion.de") or {}
    # None means no daily limit: never invent one here, it reads as a rule on the page.
    arch_daily_cap = int(arch_pol.get("max_queries_per_day") or 0) or None
    arch_hourly_cap = int(arch_pol.get("max_queries_per_hour") or 180)
    runway_days: list[dict[str, Any]] = []
    start_d = today_d - timedelta(days=6)
    end_d = exp_d if (exp_d is not None and exp_d >= today_d) else (today_d + timedelta(days=5))
    if (end_d - start_d).days > 20:
        end_d = start_d + timedelta(days=20)
    cur_d = start_d
    past_used: list[int] = []
    while cur_d <= end_d:
        iso = cur_d.isoformat()
        used = int(archion_by_day.get(iso, 0))
        if cur_d < today_d and used > 0:
            past_used.append(used)
        runway_days.append(
            {
                "date": iso,
                "used": used,
                "cap": arch_daily_cap,
                "is_today": cur_d == today_d,
                "is_future": cur_d > today_d,
            }
        )
        cur_d += timedelta(days=1)

    days_left_incl_today = max(0, (exp_d - today_d).days + 1) if exp_d else 0
    today_used = int(archion_by_day.get(today_d.isoformat(), 0))
    avg_daily = round(sum(past_used) / len(past_used)) if past_used else 0
    remaining_full_days = max(0, (exp_d - today_d).days) if exp_d else 0
    est_loads_at_pace = max(0, avg_daily - today_used) + remaining_full_days * avg_daily if exp_d and exp_d >= today_d else 0

    # Derive open biological & priority leaves dynamically (no hardcoded archive line names)
    open_bio_total = sum(int(ln.get("open_leaves") or 0) for ln in bio_lines)
    open_prio_total = sum(int(ln.get("open_leaves") or 0) for ln in priority_lines)
    hours_rem = None
    if exp_d:
        end_dt = datetime(exp_d.year, exp_d.month, exp_d.day, 23, 59, 59, tzinfo=timezone.utc)
        hours_rem = round(max(0.0, (end_dt - now).total_seconds()) / 3600.0, 1)

    archion_runway = {
        "active": bool(arch_sub.get("active", True)) and (exp_d is None or exp_d >= today_d),
        "expires": exp_d.isoformat() if exp_d else None,
        "expires_tz_note": "Date-based expiry (verify exact CET/UTC cutoff)",
        "days_remaining": (exp_d - today_d).days if exp_d else None,
        "days_including_today": days_left_incl_today,
        "hours_remaining": hours_rem,
        "daily_cap": arch_daily_cap,
        "hourly_cap": arch_hourly_cap,
        "avg_recent_daily": avg_daily,
        "today_used": today_used,
        "est_loads_at_pace": est_loads_at_pace,
        "open_bio_leaves": open_bio_total,
        "open_priority_leaves": open_prio_total,
        "days": runway_days,
    }

    # 5. Portraits waffle & stagnation
    port_data = _read_json_safe(archive_root / "site/portraits.json") or {}
    port_list = port_data.get("portraits") if isinstance(port_data.get("portraits"), list) else []
    prov_counts = Counter(str(p.get("provenance") or "unknown") for p in port_list if isinstance(p, dict))
    bio_cov = (latest_cur or {}).get("bio_portraits_covered")
    bio_elig = (latest_cur or {}).get("bio_portraits_eligible")
    stagnant_runs = 0
    if bio_cov is not None and portrait_history:
        for row in reversed(portrait_history):
            if row.get("covered") == bio_cov:
                stagnant_runs += 1
            else:
                break

    portraits_out = {
        "bio_covered": bio_cov,
        "bio_eligible": bio_elig,
        "total_inventory": len(port_list),
        "unique_people": (latest_cur or {}).get("unique_portrait_people"),
        "stagnant_runs": stagnant_runs,
        "by_provenance": dict(prov_counts),
        "history": portrait_history[-16:],
    }

    # 6. Campaign trajectory + velocity
    progress_history = _build_progress_history(
        archive_root / "project/progress-history.jsonl",
        configured_perspectives,
    )
    velocity_full = parse_velocity_full(archive_root / ".cache/run-velocity.jsonl")

    # 7. Ops 12h timeline (lease spans + portal events)
    lease_spans = _build_lease_spans(bb_paths, now, window_hours=12.0)

    # 8. Discoveries across active run + latest archived runs
    notes_all: list[dict[str, Any]] = []
    seen_note_runs: set[str] = set()
    cand_note_runs: list[str] = []
    if active_run_id:
        cand_note_runs.append(active_run_id)
    for _ts, rid, _sd in reversed(raw_summaries[-5:]):
        if rid not in cand_note_runs:
            cand_note_runs.append(rid)
    all_known_lines = bio_lines + priority_lines
    for rid in cand_note_runs:
        if rid in seen_note_runs:
            continue
        seen_note_runs.add(rid)
        npath = archive_root / ".cache/run-notes" / f"{rid}.jsonl"
        for n in _parse_notes_file(npath, rid):
            n["matched_line_id"] = _match_line_id(n, all_known_lines)
            notes_all.append(n)
    notes_all.sort(key=lambda n: str(n.get("ts_utc") or ""), reverse=True)

    # 9. Geography: configured worlds + site/places.json geocoded points
    places_data = _read_json_safe(archive_root / "site/places.json") or {}
    raw_places = places_data.get("places") if isinstance(places_data.get("places"), list) else []
    places_out: list[dict[str, Any]] = []
    places_by_world = Counter()
    for pl in raw_places:
        if not isinstance(pl, dict):
            continue
        lat = pl.get("lat")
        lon = pl.get("lon")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue
        setting = str(pl.get("setting") or "")
        places_by_world[setting] += 1
        places_out.append(
            {
                "id": str(pl.get("id") or ""),
                "name": str(pl.get("name") or ""),
                "modern": str(pl.get("modern") or ""),
                "region": str(pl.get("region") or ""),
                "setting": setting,
                "lat": round(float(lat), 3),
                "lon": round(float(lon), 3),
            }
        )

    worlds_out: list[dict[str, Any]] = []
    for w in arch_cfg.get("worlds") or []:
        if not isinstance(w, dict) or not w.get("id"):
            continue
        wid = str(w["id"])
        w_bio = [ln for ln in bio_lines if ln.get("world_id") == wid]
        earliest_vals = [ln["earliest_year"] for ln in w_bio if isinstance(ln.get("earliest_year"), int)]
        worlds_out.append(
            {
                "id": wid,
                "name": str(w.get("name") or wid),
                "short": str(w.get("short") or w.get("name") or wid),
                "country": str(w.get("country") or ""),
                "side": str(w.get("side") or ""),
                "color": str(w.get("color") or ""),
                "places_count": int(places_by_world.get(wid, 0)),
                "bio_lines_count": len(w_bio),
                "open_leaves": sum(int(ln.get("open_leaves") or 0) for ln in w_bio),
                "needs_proof": sum(int(ln.get("needs_proof") or 0) for ln in w_bio),
                "walls_closed": sum(int(ln.get("walls_closed_leaves") or 0) for ln in w_bio),
                "ancestors": sum(int(ln.get("ancestors") or 0) for ln in w_bio),
                "earliest_year": min(earliest_vals) if earliest_vals else None,
            }
        )

    # Build clean perspective metadata list for UI
    persp_list = [{"id": pid, "label": lbl} for pid, lbl, _ in persp_meta]
    if not persp_list:
        seen_sides: list[str] = []
        for ln in bio_lines:
            s = str(ln.get("side") or "")
            if s and s not in seen_sides:
                seen_sides.append(s)
        persp_list = [{"id": s, "label": s.capitalize()} for s in seen_sides]

    return {
        "viz_version": viz_version,
        "generated_utc": now.isoformat(timespec="seconds"),
        "lineage": {
            "as_of_utc": as_of_utc,
            "perspectives": persp_list,
            "bio_lines": bio_lines,
            "adoptive_legal_anchors": adoptive_legal_anchors,
            "priority_lines": priority_lines,
            "frontier_totals": dict(f_states),
            "ceilings_by_state": dict(fc_by_state) or ((latest_cur or {}).get("ceilings_by_state") or {}),
            "ceilings_by_evidence": dict(fc_by_ev),
        },
        "archion_runway": archion_runway,
        "portraits": portraits_out,
        "campaign": {
            "label_a": label_a,
            "label_b": label_b,
            "progress_history": progress_history,
            "runs": runs_out,
            "velocity": velocity_full,
        },
        "ops_timeline": {
            "window_hours": 12,
            "window_start_utc": (now - timedelta(hours=12)).isoformat(timespec="seconds"),
            "window_end_utc": now.isoformat(timespec="seconds"),
            "portal_events": portal_events[-120:],
            "portal_heatmaps": portal_heatmaps,
            "lease_spans": lease_spans,
        },
        "discoveries": {
            "notes": notes_all[:45],
        },
        "geography": {
            "worlds": worlds_out,
            "places": places_out,
        },
    }
