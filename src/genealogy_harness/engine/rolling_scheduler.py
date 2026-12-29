"""Continuous 4-Queue Rolling Scheduler & Idle-Portal Watchdog (Harness v2 — Module E).

Replaces synchronous wave barriers (`36.8-49.1%` idle waste in RFC-008) with
four decoupled, event-driven rolling queues:
  1. `acquire` : Standing per-portal queues fed by Record-First Docket Cards
                 (`route_compiler.py`) with per-page resume checkpoints.
  2. `extract` : Offline local swarm queue fed by `town_indexer.py` (public-
                 domain town books + 39k local scan index + `$0` frontier joins).
  3. `verify`  : Claim-level cross-model blind verification queue fed by
                 `claim_verifier.py` + `route_compiler.py` ready-to-close queue.
  4. `commit`  : Continuous OCC micro-batch publisher + Weekly Net Burn-Down
                 Scoreboard & 4-portal concurrency telemetry.

Read-only with respect to canonical archive data (`family/*`, `project/*`).
Resume checkpoints live exclusively in gitignored `.cache/portal-checkpoints.json`.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from genealogy_harness.config import resolve_archive_root as resolve_root
from genealogy_harness.engine import portal_status as ps
from genealogy_harness.engine import route_compiler as rc

STANDING_PORTALS: tuple[str, ...] = (
    "archion.de",
    "familysearch.org",
    "ancestry.com",
    "data.matricula-online.eu",
    "newspapers.com",
    "gpa.eastview.com",
)

CORE_FOUR_PORTALS: tuple[str, ...] = (
    "archion.de",
    "familysearch.org",
    "ancestry.com",
    "data.matricula-online.eu",
)

CHECKPOINT_REL = Path(".cache/portal-checkpoints.json")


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


def _checkpoint_path(root: Path) -> Path:
    return root / CHECKPOINT_REL


def load_checkpoints(root: Path) -> dict[str, dict[str, Any]]:
    p = _checkpoint_path(root)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data.get("portals", {}) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_checkpoint(
    root: Path,
    *,
    portal: str,
    docket_id: str,
    volume: str,
    page: str,
    note: str = "",
    loads_done: int = 0,
    owner: str = "",
) -> dict[str, Any]:
    origin = ps.normalize_origin(portal)
    p = _checkpoint_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    cur = load_checkpoints(root)
    entry = {
        "portal": origin,
        "docket_id": docket_id,
        "volume": volume,
        "page": str(page),
        "loads_done": int(loads_done),
        "owner": owner,
        "note": note,
        "updated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    cur[origin] = entry
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"schema_version": 1, "portals": cur}, indent=2), encoding="utf-8")
    tmp.replace(p)
    return entry


def clear_checkpoint(root: Path, portal: str) -> bool:
    origin = ps.normalize_origin(portal)
    p = _checkpoint_path(root)
    cur = load_checkpoints(root)
    if origin not in cur:
        return False
    cur.pop(origin, None)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"schema_version": 1, "portals": cur}, indent=2), encoding="utf-8")
    tmp.replace(p)
    return True


def _compute_portal_concurrency_7d(portal_data: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Measure how many of the last 168 UTC hours had 1, 2, 3, or 4 core portals active simultaneously."""
    cutoff = now - timedelta(hours=168)
    portals = portal_data.get("portals") or {}
    hour_portals: dict[str, set[str]] = {}
    loads_7d: dict[str, int] = {}
    for origin in CORE_FOUR_PORTALS:
        rec = portals.get(origin) or {}
        tot = 0
        for row in rec.get("usage_log") or []:
            ts = _parse_iso(row.get("ts_utc"))
            if ts is None or ts < cutoff:
                continue
            q = int(row.get("queries") or 0)
            tot += q
            if q > 0:
                hkey = ts.strftime("%Y-%m-%dT%H")
                hour_portals.setdefault(hkey, set()).add(origin)
        loads_7d[origin] = tot
    counts = Counter(len(v) for v in hour_portals.values())
    active_hours = len(hour_portals)
    hours_4 = counts.get(4, 0)
    hours_3plus = counts.get(3, 0) + hours_4
    return {
        "window_hours": 168,
        "active_hours_any": active_hours,
        "hours_4_portals_simultaneous": hours_4,
        "hours_3plus_portals": hours_3plus,
        "pct_4_portal_concurrency": round(100.0 * hours_4 / 168.0, 1),
        "pct_3plus_portal_concurrency": round(100.0 * hours_3plus / 168.0, 1),
        "loads_7d_by_portal": loads_7d,
        "total_core_loads_7d": sum(loads_7d.values()),
    }


def evaluate_watchdog(
    root: Path,
    *,
    idle_minutes: float = 10.0,
    compiled_routes: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Detect healthy, unlocked standing portals sitting idle while docket work awaits."""
    now_dt = now or datetime.now(timezone.utc)
    ps_path = root / "project/portal-status.json"
    ev = ps.evaluate_portals(origins=list(STANDING_PORTALS), path=ps_path, now=now_dt)
    raw = ps.load_status(ps_path)
    local_cfg = ps._local_portals_for_status_path(ps_path)
    portals = raw.get("portals") or {}
    checkpoints = load_checkpoints(root)
    compiled = compiled_routes if compiled_routes is not None else rc.compile_routes(root)
    dockets = compiled.get("dockets") or []

    # Map portal -> top docket cards (note: Ancestry & FamilySearch share public_domain/US fallback)
    def _top_dockets_for(origin: str) -> list[dict[str, Any]]:
        direct = [d for d in dockets if d["portal"] == origin]
        if direct:
            return direct[:3]
        if origin in {"ancestry.com", "familysearch.org"}:
            return [d for d in dockets if origin in (d.get("alt_portals") or [])][:3]
        return []

    ready_set = set(ev.get("ready") or [])
    stale_set = set(ev.get("stale") or [])
    needs_map = {n["origin"]: n for n in (ev.get("needs_user") or []) if isinstance(n, dict) and n.get("origin")}

    lanes: list[dict[str, Any]] = []
    idle_alerts: list[dict[str, Any]] = []

    for origin in STANDING_PORTALS:
        rec = portals.get(origin) or {}
        active = rec.get("active_session")
        active_exp = _parse_iso(active.get("expires_utc")) if isinstance(active, dict) else None
        is_busy = isinstance(active, dict) and active_exp is not None and active_exp > now_dt
        last_rel = _parse_iso(rec.get("last_released_utc") or rec.get("checked_utc"))
        idle_min = round(max(0.0, (now_dt - last_rel).total_seconds() / 60.0), 1) if last_rel else None
        top_d = _top_dockets_for(origin)
        ckpt = checkpoints.get(origin)

        if origin in needs_map:
            state = str(needs_map[origin].get("status") or "blocked")
        elif origin in stale_set:
            state = "stale_recheck"
        elif is_busy:
            state = "active"
        elif origin in ready_set:
            state = "idle_ready"
        else:
            state = "unknown"

        lane_info = {
            "portal": origin,
            "state": state,
            "auth_required": rec.get("auth_required", True),
            "browser_owner": ps.configured_browser_owner(origin, local_cfg) or "any",
            "active_owner": (active.get("owner") if is_busy else ""),
            "active_expires_utc": (active.get("expires_utc") if is_busy else ""),
            "idle_minutes": 0.0 if is_busy else idle_min,
            "docket_backlog_count": len([d for d in dockets if d["portal"] == origin]),
            "top_docket": (
                {
                    "docket_id": top_d[0]["docket_id"],
                    "volume_or_town": top_d[0]["volume_or_town"],
                    "leaf_count": top_d[0]["leaf_count"],
                    "questions_per_100_loads": top_d[0]["questions_per_100_loads"],
                    "unread_years": top_d[0]["unread_years"][:2],
                }
                if top_d
                else None
            ),
            "resume_checkpoint": ckpt,
        }
        lanes.append(lane_info)

        if state == "idle_ready" and top_d and (idle_min is None or idle_min >= idle_minutes):
            idle_alerts.append({
                "portal": origin,
                "browser_owner": lane_info["browser_owner"],
                "idle_minutes": idle_min,
                "top_docket_id": top_d[0]["docket_id"],
                "volume_or_town": top_d[0]["volume_or_town"],
                "waiting_leaves": top_d[0]["leaf_count"],
                "resume_page": (ckpt.get("page") if ckpt else None),
                "action": (
                    f"Resume {origin} on {ckpt['volume']} p.{ckpt['page']}"
                    if ckpt
                    else f"Launch standing browser lane on {origin} for {top_d[0]['volume_or_town']} ({top_d[0]['leaf_count']} leaves)"
                ),
            })

    return {
        "checked_utc": now_dt.isoformat(timespec="seconds"),
        "idle_threshold_minutes": idle_minutes,
        "lanes": lanes,
        "idle_alerts": idle_alerts,
        "concurrency_7d": _compute_portal_concurrency_7d(raw, now_dt),
    }


def _safe_extract_queue(root: Path, compiled: dict[str, Any]) -> dict[str, Any]:
    """Gather Queue 2 (Offline Local Swarm: town_indexer ledger + top public-domain town books)."""
    pd_dockets = [d for d in (compiled.get("dockets") or []) if d["portal"] == "public_domain_town_books"]
    out: dict[str, Any] = {
        "public_domain_town_dockets": len(pd_dockets),
        "public_domain_leaves": sum(d["leaf_count"] for d in pd_dockets),
        "top_town_targets": [
            {
                "town": d["volume_or_town"].split(":")[-1],
                "leaf_count": d["leaf_count"],
                "min_gen": d["min_gen"],
                "unread_years": d["unread_years"][:2],
            }
            for d in pd_dockets[:8]
        ],
        "event_ledger": None,
    }
    try:
        from genealogy_harness.engine import town_indexer as ti

        db_path = root / ".cache/event_ledger.db"
        if db_path.is_file() and hasattr(ti, "connect") and hasattr(ti, "stats"):
            conn = ti.connect(db_path)
            try:
                st = ti.stats(conn)
                out["event_ledger"] = st if isinstance(st, dict) else None
            finally:
                conn.close()
    except Exception:
        pass
    return out


def _safe_verify_queue(root: Path, compiled: dict[str, Any]) -> dict[str, Any]:
    """Gather Queue 3 (Claim-Level Blind Verification + Ready-to-Close Adjudication)."""
    rtc = compiled.get("ready_to_close") or []
    out: dict[str, Any] = {
        "ready_to_close_count": len(rtc),
        "top_ready_to_close": rtc[:10],
        "claim_packets": None,
        "pending_claim_clusters": 0,
    }
    try:
        from genealogy_harness.engine import claim_verifier as cv

        if hasattr(cv, "build_verification_queue"):
            vq = cv.build_verification_queue(root)
            out["claim_packets"] = vq.get("summary") if isinstance(vq, dict) else None
            out["pending_claim_clusters"] = int((vq.get("summary") or {}).get("pending", 0)) if isinstance(vq, dict) else 0
    except Exception:
        pass
    return out


def _safe_commit_and_burndown(root: Path) -> dict[str, Any]:
    """Gather Queue 4 (OCC ready singletons + Weekly Net Burn-Down Scoreboard)."""
    burndown: dict[str, Any] = {
        "occ_ready_singletons": 0,
        "progress_7d": {},
    }
    # Check progress-history.jsonl for 7d delta
    hist_path = root / "project/progress-history.jsonl"
    if hist_path.is_file():
        try:
            rows = [json.loads(l) for l in hist_path.read_text(encoding="utf-8").splitlines() if l.strip()]
            if rows:
                latest = rows[-1]
                latest_dt = latest.get("date", "")
                # Find snapshot ~7 days earlier
                prior = rows[0]
                for r in reversed(rows):
                    d = str(r.get("date") or "")
                    if d and latest_dt and d <= (datetime.fromisoformat(latest_dt) - timedelta(days=7)).strftime("%Y-%m-%d"):
                        prior = r
                        break
                burndown["progress_7d"] = {
                    "from_date": prior.get("date"),
                    "to_date": latest.get("date"),
                    "people_delta": int(latest.get("people") or 0) - int(prior.get("people") or 0),
                    "closed_pct": latest.get("combined_closed_pct") or latest.get("clement_closed_pct"),
                    "closed_delta": round(
                        float(latest.get("combined_closed_pct") or latest.get("clement_closed_pct") or 0)
                        - float(prior.get("combined_closed_pct") or prior.get("clement_closed_pct") or 0),
                        2,
                    ),
                    "secondary_closed_pct": latest.get("priority_secondary_closed_pct"),
                }
        except Exception:
            pass

    # Ceiling provenance summary
    ceil_path = root / "project/frontier-ceilings.json"
    if ceil_path.is_file():
        try:
            raw_c = json.loads(ceil_path.read_text(encoding="utf-8")).get("ceilings", {})
            vals = raw_c.values() if isinstance(raw_c, dict) else raw_c
            c_full = sum(1 for v in vals if isinstance(v, dict) and v.get("evidence_level") == "full_read")
            c_tot = len(raw_c) if hasattr(raw_c, "__len__") else 0
            burndown["ceilings_total"] = c_tot
            burndown["ceilings_full_read"] = c_full
            burndown["ceilings_legacy"] = max(0, c_tot - c_full)
        except Exception:
            pass

    return burndown


def build_rolling_snapshot(
    root: Path | None = None,
    *,
    idle_minutes: float = 10.0,
    now: datetime | None = None,
    include_blackboard: bool = True,
) -> dict[str, Any]:
    """Build the complete 4-Queue Rolling Engine snapshot for CLI dispatch & ops_status.py."""
    root_path = Path(root) if root else resolve_root()
    compiled = rc.compile_routes(root_path, include_blackboard=include_blackboard)
    watchdog = evaluate_watchdog(root_path, idle_minutes=idle_minutes, compiled_routes=compiled, now=now)
    extract_q = _safe_extract_queue(root_path, compiled)
    verify_q = _safe_verify_queue(root_path, compiled)
    commit_q = _safe_commit_and_burndown(root_path)

    return {
        "schema_version": 2,
        "generated_utc": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "docket_summary": compiled.get("summary") or {},
        "ledger_stats": compiled.get("ledger_stats") or {},
        "queues": {
            "acquire": watchdog,
            "extract": extract_q,
            "verify": verify_q,
            "commit": commit_q,
        },
        "top_archion_dockets": [d for d in (compiled.get("dockets") or []) if d["portal"] == "archion.de"][:10],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Continuous 4-Queue Rolling Scheduler & Idle-Portal Watchdog (Harness v2)")
    ap.add_argument("--root", default="", help="Override archive root path")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="Show full 4-queue rolling engine snapshot")
    p_st.add_argument("--idle-minutes", type=float, default=10.0)
    p_st.add_argument("--json", action="store_true")

    p_wd = sub.add_parser("watchdog", help="Check standing portals for idle alerts")
    p_wd.add_argument("--idle-minutes", type=float, default=10.0)
    p_wd.add_argument("--json", action="store_true")

    p_cs = sub.add_parser("checkpoint-save", help="Save per-page resume checkpoint for a standing portal lane")
    p_cs.add_argument("--portal", required=True)
    p_cs.add_argument("--docket-id", required=True)
    p_cs.add_argument("--volume", required=True)
    p_cs.add_argument("--page", required=True)
    p_cs.add_argument("--loads-done", type=int, default=0)
    p_cs.add_argument("--owner", default="")
    p_cs.add_argument("--note", default="")

    p_cshow = sub.add_parser("checkpoint-show", help="Display saved portal resume checkpoints")
    p_cshow.add_argument("--json", action="store_true")

    p_cclr = sub.add_parser("checkpoint-clear", help="Clear resume checkpoint for a portal")
    p_cclr.add_argument("--portal", required=True)

    args = ap.parse_args(argv)
    root = Path(args.root) if args.root else resolve_root()

    if args.cmd == "checkpoint-save":
        ent = save_checkpoint(
            root,
            portal=args.portal,
            docket_id=args.docket_id,
            volume=args.volume,
            page=args.page,
            loads_done=args.loads_done,
            owner=args.owner,
            note=args.note,
        )
        print(json.dumps(ent, indent=2))
        return 0

    if args.cmd == "checkpoint-show":
        ckpts = load_checkpoints(root)
        if args.json:
            print(json.dumps(ckpts, indent=2))
        elif not ckpts:
            print("No active portal resume checkpoints.")
        else:
            for origin, c in sorted(ckpts.items()):
                print(f"  {origin:26s} | {c['volume']} p.{c['page']} (loads={c['loads_done']}, docket={c['docket_id']})")
        return 0

    if args.cmd == "checkpoint-clear":
        removed = clear_checkpoint(root, args.portal)
        print(f"Cleared checkpoint for {args.portal}: {removed}")
        return 0

    if args.cmd == "watchdog":
        wd = evaluate_watchdog(root, idle_minutes=args.idle_minutes)
        if args.json:
            print(json.dumps(wd, indent=2))
        else:
            c7 = wd["concurrency_7d"]
            print(f"Standing Portal Watchdog ({wd['checked_utc']}) — 7d 4-portal concurrency: {c7['pct_4_portal_concurrency']}% ({c7['hours_4_portals_simultaneous']}/168h)")
            for l in wd["lanes"]:
                td = l["top_docket"]
                td_str = f"{td['volume_or_town']} ({td['leaf_count']}L)" if td else "none"
                print(f"  {l['portal']:26s} | {l['state']:13s} | idle={str(l['idle_minutes']):>6s}m | next={td_str}")
            if wd["idle_alerts"]:
                print(f"\nIDLE ALERTS ({len(wd['idle_alerts'])}):")
                for a in wd["idle_alerts"]:
                    print(f"  [!] {a['action']} (idle {a['idle_minutes']}m)")
        return 0

    if args.cmd == "status":
        snap = build_rolling_snapshot(root, idle_minutes=args.idle_minutes)
        if args.json:
            print(json.dumps(snap, indent=2))
        else:
            ds = snap["docket_summary"]
            q1 = snap["queues"]["acquire"]
            q2 = snap["queues"]["extract"]
            q3 = snap["queues"]["verify"]
            q4 = snap["queues"]["commit"]
            c7 = q1["concurrency_7d"]
            print(f"=== Harness v2 Rolling Engine ({snap['generated_utc']}) ===")
            print(f"Dockets : {ds.get('total_dockets', 0)} cards covering {ds.get('total_online_leaves', 0)} open/proof leaves ({ds.get('multi_leaf_dockets', 0)} shared)")
            print(f"Q1 Acq  : {len(q1['idle_alerts'])} idle-portal alert(s) | 7d 4-portal concurrency={c7['pct_4_portal_concurrency']}% ({c7['total_core_loads_7d']:,} core loads)")
            for l in q1["lanes"]:
                td = l["top_docket"]
                td_s = f"{td['volume_or_town']} ({td['leaf_count']}L, Q/100L={td['questions_per_100_loads']})" if td else "-"
                print(f"   - {l['portal']:26s} [{l['state']:13s}] idle={str(l['idle_minutes']):>5s}m | {td_s}")
            print(f"Q2 Ext  : {q2['public_domain_town_dockets']} public-domain town dockets ({q2['public_domain_leaves']} leaves) | event_ledger={q2['event_ledger']}")
            print(f"Q3 Ver  : {q3['ready_to_close_count']} ready-to-close leaves | pending_claim_clusters={q3['pending_claim_clusters']}")
            p7 = q4.get("progress_7d") or {}
            print(f"Q4 Cmt  : ceilings={q4.get('ceilings_full_read', 0)} full_read / {q4.get('ceilings_legacy', 0)} legacy | 7d ppl={p7.get('people_delta', 0):+d}, bio={p7.get('clement_closed_pct')}% ({p7.get('clement_closed_delta', 0):+.2f}pp)")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
