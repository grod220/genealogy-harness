"""Read-only local Operations Status Page aggregator, coordinator heartbeat, and localhost server.

Renders a live, self-contained status page completely outside `site/` (strictly in memory,
bound to `127.0.0.1` by default) so operator telemetry can never leak into portable family
exports. All heavy disk reads (e.g., multi-MB blackboard logs, contribution scans, tree/source
counts, and token telemetry) are cached by file mtime or short TTL so 10-second polling stays
near-instant and strictly read-only.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from genealogy_harness.config import (
    load_archive_config as _load_archive_config,
    load_local_portals as _load_local_portals,
    parse_subscription_expiry as _parse_subscription_expiry,
    resolve_archive_root as _resolve_archive_root,
)
from genealogy_harness.engine import blackboard, check_contribution, portal_status, session_guard
from genealogy_harness.filelock import exclusive_lock as _exclusive_lock

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
HEARTBEAT_REL = Path(".cache") / "run-status.json"
STALE_HEARTBEAT_MINUTES = 20.0
VALID_PHASES = frozenset({
    "preflight",
    "research",
    "verify",
    "integrate",
    "closeout",
    "completed",
    "idle",
    "unknown",
})
_SAFE_RUN_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")
_STOP_REASON_RE = re.compile(r"stop:\s*(.+?)\)(?:\*\*|:|\s*$)", re.I)
_WAVES_RE = re.compile(r"(\d+)\s+waves?\b", re.I)


def _safe_run_id(run_id: str) -> str:
    return _SAFE_RUN_ID_RE.sub("-", (run_id or "").strip()).strip("-")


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


def _format_age(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    sec = max(0.0, float(seconds))
    if sec < 60:
        return f"{int(round(sec))}s ago"
    mins = sec / 60.0
    if mins < 60:
        return f"{int(round(mins))}m ago"
    hrs = mins / 60.0
    if hrs < 48:
        return f"{hrs:.1f}h ago"
    days = hrs / 24.0
    return f"{days:.1f}d ago"


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _read_json_safe(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return (data if isinstance(data, dict) else None), None
    except (OSError, ValueError) as exc:
        return None, str(exc)[:120]


def heartbeat_path(archive_root: Path | None = None) -> Path:
    root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
    return root / HEARTBEAT_REL


def read_heartbeat(archive_root: Path | None = None) -> dict[str, Any]:
    data, _ = _read_json_safe(heartbeat_path(archive_root))
    return data or {}


def write_heartbeat(
    *,
    archive_root: Path | None = None,
    run_id: str | None = None,
    phase: str | None = None,
    wave: int | None = None,
    started_utc: str | None = None,
    planned_end_utc: str | None = None,
    waiting_on_user: str | None = None,
    clear_waiting: bool = False,
    next_step: str | None = None,
    note: str | None = None,
    updated_by: str = "",
    terminal_outcome: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically write/merge `.cache/run-status.json` for coordinator phase & liveness tracking."""
    root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
    hb_file = heartbeat_path(root)
    hb_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file = hb_file.parent / ".run-status.lock"
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat(timespec="seconds")

    norm_phase = (phase or "").strip().lower()
    if norm_phase and norm_phase not in VALID_PHASES:
        raise ValueError(f"Invalid phase {phase!r} (allowed: {', '.join(sorted(VALID_PHASES))})")

    with _exclusive_lock(lock_file):
        prev, _ = _read_json_safe(hb_file)
        prev = prev or {}
        eff_run = (run_id or "").strip() or str(prev.get("run_id") or "").strip()
        if not eff_run:
            cur_file = root / ".cache/current-run"
            if cur_file.is_file():
                try:
                    eff_run = cur_file.read_text(encoding="utf-8").strip()
                except OSError:
                    eff_run = ""

        # Reset run-scoped fields when starting a brand-new run_id
        same_run = bool(eff_run and eff_run == str(prev.get("run_id") or "").strip())
        state: dict[str, Any] = dict(prev) if same_run else {}
        state["schema_version"] = 1
        state["run_id"] = eff_run
        state["heartbeat_utc"] = now_iso
        if started_utc:
            state["started_utc"] = started_utc
        elif not state.get("started_utc"):
            state["started_utc"] = now_iso
        if norm_phase:
            state["phase"] = norm_phase
        elif not state.get("phase"):
            state["phase"] = "unknown"
        if wave is not None:
            state["wave"] = int(wave)
        if planned_end_utc is not None:
            state["planned_end_utc"] = planned_end_utc or None
        if clear_waiting:
            state["waiting_on_user"] = None
        elif waiting_on_user is not None:
            state["waiting_on_user"] = waiting_on_user.strip() or None
        if next_step is not None:
            state["next_step"] = next_step.strip() or None
        if note is not None:
            state["note"] = note.strip() or None
        if updated_by:
            state["updated_by"] = updated_by
        if terminal_outcome is not None:
            state["terminal_outcome"] = terminal_outcome.strip() or None
        elif norm_phase in {"preflight", "research", "verify", "integrate"}:
            state.pop("terminal_outcome", None)

        tmp = hb_file.parent / f".{hb_file.name}.{uuid4().hex}.tmp"
        try:
            tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, hb_file)
        finally:
            tmp.unlink(missing_ok=True)
        return state


def try_write_heartbeat(**kwargs: Any) -> dict[str, Any] | None:
    """Best-effort wrapper around `write_heartbeat` for hooks that must never break callers."""
    try:
        return write_heartbeat(**kwargs)
    except Exception:
        return None


def _parse_run_notes(path: Path) -> list[dict[str, Any]]:
    """Read `.cache/run-notes/<run-id>.jsonl`, honoring retractions."""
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
        if row.get("action") == "retract" and row.get("retracted_id"):
            retracted.add(str(row["retracted_id"]))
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
        }
    return [notes[nid] for nid in order if nid not in retracted and notes[nid].get("text")]


def _summarize_archived_report(run_id: str, path: Path) -> dict[str, Any] | None:
    data, err = _read_json_safe(path)
    if not data or err:
        return None
    cur = data.get("current") or {}
    verdict = data.get("verdict") or {}
    deltas = data.get("deltas") or {}
    md = str(data.get("markdown") or "")

    stop_reason = ""
    m_stop = _STOP_REASON_RE.search(md)
    if m_stop:
        stop_reason = m_stop.group(1).strip()
    waves: int | None = None
    m_w = _WAVES_RE.search(md)
    if m_w:
        try:
            waves = int(m_w.group(1))
        except ValueError:
            waves = None

    return {
        "run_id": run_id,
        "ts_utc": cur.get("captured_utc") or datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
        "verdict_label": str(verdict.get("tier") or ""),
        "verdict_grade": str(verdict.get("grade") or ""),
        "verdict_summary": str(verdict.get("summary") or ""),
        "worked": list(verdict.get("worked") or []),
        "dragged": list(verdict.get("dragged") or []),
        "stop_reason": stop_reason,
        "waves": waves,
        "elapsed_hours": data.get("elapsed_hours"),
        "active_hours": data.get("active_hours"),
        "headline_metrics": {
            "combined_pct": cur.get("combined_closed_pct"),
            "line_a_pct": next(
                (v for k, v in cur.items() if k.endswith("_closed_pct") and k != "combined_closed_pct"),
                None,
            ),
            "line_b_pct": (
                [v for k, v in cur.items() if k.endswith("_closed_pct") and k != "combined_closed_pct"][1]
                if len([v for k, v in cur.items() if k.endswith("_closed_pct") and k != "combined_closed_pct"]) > 1
                else None
            ),
            "direct_bio_ancestors": cur.get("direct_ancestors"),
            "bio_delta": deltas.get("direct_ancestors", 0),
            "total_delta": deltas.get("people", 0),
            "portraits_covered": cur.get("bio_portraits_covered"),
            "portraits_eligible": cur.get("bio_portraits_eligible"),
            "portraits_delta": deltas.get("bio_portraits", 0),
            "ceilings": cur.get("ceilings_count"),
            "ceilings_delta": deltas.get("ceilings", 0),
            "evidence_files": cur.get("evidence_files"),
            "evidence_delta": deltas.get("evidence_files", 0),
        },
        "highlights_bullets": list(data.get("highlights_bullets") or []),
        "wall_bullets": list(data.get("wall_bullets") or []),
        "needs_input_bullets": list(data.get("needs_input_bullets") or []),
        "next_best_strike": str(data.get("next_best_strike") or ""),
        "markdown": md,
    }


def _velocity_range(vel_path: Path) -> dict[str, Any]:
    if not vel_path.is_file():
        return {"available": False, "closures_per_active_hour_low": None, "closures_per_active_hour_high": None, "sample_runs": 0}
    rates: list[float] = []
    try:
        for raw in vel_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            r = row.get("resolved_per_hour")
            if r is None or float(r) <= 0:
                r = row.get("leaves_per_hour")
            try:
                val = float(r)
            except (TypeError, ValueError):
                continue
            if val > 0:
                rates.append(val)
    except OSError:
        return {"available": False, "closures_per_active_hour_low": None, "closures_per_active_hour_high": None, "sample_runs": 0}
    if not rates:
        return {"available": False, "closures_per_active_hour_low": None, "closures_per_active_hour_high": None, "sample_runs": 0}
    rates.sort()
    n = len(rates)
    low = rates[max(0, int(n * 0.25))]
    high = rates[min(n - 1, int(n * 0.75))]
    return {
        "available": True,
        "closures_per_active_hour_low": round(low, 1),
        "closures_per_active_hour_high": round(high, 1),
        "sample_runs": n,
    }


class OpsStatusCollector:
    """Thread-safe, mtime- and TTL-cached read-only aggregator for the Operations Status Page."""

    def __init__(self, archive_root: Path | None = None) -> None:
        self.archive_root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
        self._lock = threading.Lock()
        self._bb_cache: tuple[tuple[tuple[int, int] | None, tuple[int, int] | None] | None, Any, float] = (None, None, 0.0)
        self._queue_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self._tree_counts_cache: tuple[tuple[Any, ...], dict[str, int]] = ((), {})
        self._burn_cache: tuple[float, dict[str, dict[str, Any]]] = (0.0, {})

    def _get_blackboard(self, now_ts: float) -> tuple[Any | None, dict[str, Any]]:
        bb_path, _ = blackboard.blackboard_paths(self.archive_root)
        fallback_path = self.archive_root / ".cache/nexus-blackboard.jsonl"
        sig_primary = _file_sig(bb_path)
        sig_fallback = _file_sig(fallback_path) if fallback_path != bb_path else None
        sig = (sig_primary, sig_fallback)
        mtimes = [s[0] / 1e9 for s in (sig_primary, sig_fallback) if s is not None]
        src_age = (now_ts - max(mtimes)) if mtimes else None
        with self._lock:
            cached_sig, cached_state, _ = self._bb_cache
            if (sig_primary is not None or sig_fallback is not None) and sig == cached_sig and cached_state is not None:
                return cached_state, {
                    "name": "nexus-blackboard.jsonl",
                    "age_label": _format_age(src_age),
                    "age_sec": round(src_age, 1) if src_age is not None else None,
                    "ok": True,
                    "cached": True,
                    "error": None,
                }
        try:
            state = blackboard.load_state(self.archive_root)
            with self._lock:
                self._bb_cache = (sig, state, now_ts)
            return state, {
                "name": "nexus-blackboard.jsonl",
                "age_label": _format_age(src_age),
                "age_sec": round(src_age, 1) if src_age is not None else None,
                "ok": True,
                "cached": False,
                "error": None,
            }
        except Exception as exc:
            return None, {
                "name": "nexus-blackboard.jsonl",
                "age_label": _format_age(src_age),
                "age_sec": round(src_age, 1) if src_age is not None else None,
                "ok": False,
                "cached": False,
                "error": str(exc)[:120],
            }

    def _get_queue(self, now_ts: float, ttl_sec: float = 30.0) -> tuple[dict[str, Any], dict[str, Any]]:
        with self._lock:
            ts, cached = self._queue_cache
            if cached and (now_ts - ts) < ttl_sec:
                age = round(now_ts - ts, 1)
                return dict(cached, source_age_sec=age), {
                    "name": "contribution-queue",
                    "age_label": _format_age(age),
                    "ok": True,
                    "cached": True,
                    "error": None,
                }
        try:
            plan = blackboard.build_live_occ_plan(self.archive_root)
            actionable = int(plan.get("active_pending_deltas") or 0)
            held = int(plan.get("needs_blind_review_count") or 0)
            payload = {
                "unintegrated_actionable": actionable,
                "held_for_review": held,
                "singletons": int(plan.get("conflict_free_singleton_count") or 0),
                "source_age_sec": 0.0,
            }
            with self._lock:
                self._queue_cache = (now_ts, payload)
            return payload, {
                "name": "contribution-queue",
                "age_label": "0s ago",
                "ok": True,
                "cached": False,
                "error": None,
            }
        except Exception as exc:
            return {"unintegrated_actionable": None, "held_for_review": None, "source_age_sec": None}, {
                "name": "contribution-queue",
                "age_label": "error",
                "ok": False,
                "cached": False,
                "error": str(exc)[:120],
            }

    def _get_live_counts(self) -> dict[str, int]:
        tree_p = self.archive_root / "family/tree.json"
        src_p = self.archive_root / "family/sources.json"
        ceil_p = self.archive_root / "project/frontier-ceilings.json"
        port_p = self.archive_root / "site/portraits.json"
        ev_p = self.archive_root / "project/private-evidence-manifest.json"
        sig = (_file_sig(tree_p), _file_sig(src_p), _file_sig(ceil_p), _file_sig(port_p), _file_sig(ev_p))
        with self._lock:
            cached_sig, cached_counts = self._tree_counts_cache
            if sig == cached_sig and cached_counts:
                return dict(cached_counts)
        counts: dict[str, int] = {}
        t_data, _ = _read_json_safe(tree_p)
        if t_data:
            counts["people_count"] = len(t_data.get("people") or [])
        s_data, _ = _read_json_safe(src_p)
        if s_data:
            counts["sources_count"] = len(s_data.get("sources") or [])
        c_data, _ = _read_json_safe(ceil_p)
        if c_data:
            entries = c_data.get("ceilings") if isinstance(c_data.get("ceilings"), (dict, list)) else c_data.get("entries")
            counts["ceilings_count"] = len(entries or [])
        p_data, _ = _read_json_safe(port_p)
        if p_data:
            raw_plist = p_data.get("portraits")
            plist = raw_plist if isinstance(raw_plist, list) else []
            counts["portraits_count"] = len(plist)
        e_data, _ = _read_json_safe(ev_p)
        if e_data:
            raw_files = e_data.get("files")
            files = raw_files if isinstance(raw_files, (dict, list)) else []
            counts["evidence_files"] = len(files)
        with self._lock:
            self._tree_counts_cache = (sig, counts)
        return counts

    def _get_recent_burn_5h(self, now_ts: float, ttl_sec: float = 60.0) -> dict[str, dict[str, Any]]:
        with self._lock:
            ts, cached = self._burn_cache
            if cached and (now_ts - ts) < ttl_sec:
                return cached
        rollup: dict[str, dict[str, Any]] = {}
        try:
            from genealogy_harness.telemetry import burn

            data = burn.collect_burn(window_hours=5.0)
            for row in data.get("provider_totals") or []:
                prov = str(row.get("provider") or "").lower()
                if not prov:
                    continue
                rollup[prov] = {
                    "turns_5h": int(row.get("turns") or 0),
                    "fresh_in_5h": int(row.get("fresh_input") or 0),
                    "output_5h": int(row.get("output") or 0),
                    "unsplit_5h": int(row.get("unsplit_total") or 0),
                }
        except Exception:
            rollup = {}
        with self._lock:
            self._burn_cache = (now_ts, rollup)
        return rollup

    def _recent_contributions(self, now_ts: float, limit: int = 8) -> list[dict[str, Any]]:
        croot = self.archive_root / "research/contributions"
        if not croot.is_dir():
            return []
        items: list[tuple[float, Path]] = []
        try:
            for entry in os.scandir(croot):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                try:
                    mtime = entry.stat().st_mtime
                except OSError:
                    continue
                items.append((mtime, Path(entry.path)))
        except OSError:
            return []
        items.sort(key=lambda x: x[0], reverse=True)
        out: list[dict[str, Any]] = []
        for mtime, cdir in items[:limit]:
            out.append(
                {
                    "run_id": cdir.name,
                    "updated_age_label": _format_age(now_ts - mtime),
                    "has_delta": (cdir / "proposed-delta.json").is_file() or (cdir / "delta.json").is_file(),
                    "has_second_reading": (cdir / "second-reading.md").is_file(),
                }
            )
        return out

    def collect(self, *, selected_run: str | None = None, now: datetime | None = None) -> dict[str, Any]:
        """Return the complete read-only JSON payload for `/api/status`."""
        now_dt = now or datetime.now(timezone.utc)
        now_ts = now_dt.timestamp()
        sources_meta: list[dict[str, Any]] = []

        # 0. Archive metadata + local portal config
        label_a, label_b = "Line A", "Line B"
        try:
            arch_cfg = _load_archive_config(self.archive_root)
            arch_title = str((arch_cfg.get("archive") or {}).get("title") or "Family Archive")
            persp = [p for p in (arch_cfg.get("perspectives") or []) if isinstance(p, dict) and p.get("label")]
            if len(persp) >= 1:
                label_a = str(persp[0]["label"])
            if len(persp) >= 2:
                label_b = str(persp[1]["label"])
        except Exception:
            arch_title = "Family Archive"
        local_cfg = _load_local_portals(self.archive_root)
        local_prefs = local_cfg.get("preferences") or {}

        # 1. Portal status & auth preflight (priority portals ONLY — filters out stale Dec 7 low-priority portals)
        ps_path = self.archive_root / "project/portal-status.json"
        ps_sig = _file_sig(ps_path)
        ps_age = (now_ts - (ps_sig[0] / 1e9)) if ps_sig else None
        ps_data, ps_err = _read_json_safe(ps_path)
        sources_meta.append(
            {
                "name": "portal-status.json",
                "age_label": _format_age(ps_age),
                "ok": ps_err is None and ps_data is not None,
                "cached": False,
                "error": ps_err,
            }
        )
        raw_portals = (ps_data or {}).get("portals") or {}
        try:
            apf = portal_status.auth_preflight(path=ps_path, include_dna=False, now=now_dt)
        except Exception:
            apf = {"action_required": [], "verify_live": [], "deferred": [], "ready": [], "keepalive_due": []}
        keepalive_origins = {str(k.get("origin")) for k in (apf.get("keepalive_due") or [])}

        portals_out: list[dict[str, Any]] = []
        banner_items: list[dict[str, Any]] = []
        for origin, label, login_url in portal_status.PRIORITY_AUTH_PORTALS:
            rec = raw_portals.get(origin) or {}
            pol = portal_status.get_rate_policy(origin) or {}
            cd_dt = _parse_iso(rec.get("cooldown_until_utc"))
            if rec.get("status") == "turnstile":
                eff_cd = portal_status._turnstile_effective_cooldown(rec, cd_dt, origin=origin)
                if eff_cd is not None:
                    cd_dt = eff_cd
            elif rec.get("status") == "down":
                eff_cd = portal_status._down_effective_cooldown(rec, cd_dt)
                if eff_cd is not None:
                    cd_dt = eff_cd
            eff_status = portal_status._effective_status(rec, now_dt, cd_dt, origin=origin)
            checked_dt = _parse_iso(rec.get("checked_utc"))
            checked_age_sec = (now_dt - checked_dt).total_seconds() if checked_dt else None
            cd_rem_min = (
                round(max(0.0, (cd_dt - now_dt).total_seconds()) / 60.0, 1)
                if (cd_dt is not None and cd_dt > now_dt)
                else None
            )
            raw_usage_log = rec.get("usage_log")
            usage_log: list[dict[str, Any]] = raw_usage_log if isinstance(raw_usage_log, list) else []
            last_h, last_24h = portal_status._usage_totals(usage_log, now_dt)

            active_raw = rec.get("active_session")
            active_out = None
            if isinstance(active_raw, dict):
                exp_dt = _parse_iso(active_raw.get("expires_utc"))
                if exp_dt is not None and exp_dt > now_dt:
                    st_dt = _parse_iso(active_raw.get("started_utc"))
                    active_out = {
                        "owner": str(active_raw.get("owner") or "unknown"),
                        "service": str(active_raw.get("service") or portal_status._service_of_owner(active_raw.get("owner"))),
                        "age_minutes": round(max(0.0, (now_dt - st_dt).total_seconds()) / 60.0, 1) if st_dt else None,
                        "expires_in_minutes": round(max(0.0, (exp_dt - now_dt).total_seconds()) / 60.0, 1),
                        "planned_queries": active_raw.get("planned_queries"),
                    }

            status_labels = {
                "ok": "Last confirmed OK",
                "auth_expired": "Sign-in expired",
                "auth_recheck": "Auth recheck due",
                "turnstile": "Security cooldown",
                "turnstile_recheck": "Recheck ready",
                "rate_limited": "Rate-limit cooldown",
                "cooldown_expired": "Cooldown cleared",
                "down": "Portal unavailable",
                "down_recheck": "Outage recheck ready",
                "blocked": "Access blocked",
            }
            browser_owner = portal_status.configured_browser_owner(origin, local_cfg)
            portals_out.append(
                {
                    "origin": origin,
                    "label": label,
                    "status": eff_status,
                    "status_label": status_labels.get(eff_status, eff_status),
                    "browser_owner": browser_owner,
                    "login_url": login_url,
                    "checked_age_label": _format_age(checked_age_sec),
                    "cooldown_until_utc": cd_dt.isoformat(timespec="seconds") if (cd_dt and cd_dt > now_dt) else None,
                    "cooldown_remaining_min": cd_rem_min,
                    "keepalive_due": origin in keepalive_origins,
                    "active_session": active_out,
                    "usage_last_hour": last_h,
                    "max_queries_per_hour": pol.get("max_queries_per_hour"),
                    "usage_last_24h": last_24h,
                    "max_queries_per_day": pol.get("max_queries_per_day"),
                }
            )

        # Confirmed priority login actions -> Top Action Banner
        for row in apf.get("action_required") or []:
            orig = str(row.get("origin") or "")
            owner_fam = portal_status.configured_browser_owner(orig, local_cfg) or str(local_prefs.get("browser_mode") or "browser")
            banner_items.append(
                {
                    "kind": str(row.get("status") or "auth_expired"),
                    "severity": "action",
                    "title": f"{row.get('label') or orig} sign-in needed",
                    "detail": f"Sign in inside {owner_fam} browser. Other lanes continue running automatically.",
                    "url": str(row.get("login_url") or ""),
                    "owner": owner_fam,
                    "age_label": f"{row.get('checked_age_hours')}h ago" if row.get("checked_age_hours") is not None else "",
                }
            )

        # 2. Subscriptions countdown (e.g., Archion pass)
        subs_out: list[dict[str, Any]] = []
        today_d = now_dt.date()
        for skey, sdata in sorted((local_cfg.get("subscriptions") or {}).items()):
            if not isinstance(sdata, dict):
                continue
            exp_d = _parse_subscription_expiry(local_cfg, skey)
            canon = portal_status.normalize_origin(skey)
            days_left = (exp_d - today_d).days if exp_d else None
            hours_left: float | None = None
            if exp_d:
                end_dt = datetime(exp_d.year, exp_d.month, exp_d.day, 23, 59, 59, tzinfo=timezone.utc)
                hours_left = round(max(0.0, (end_dt - now_dt).total_seconds()) / 3600.0, 1)
            subs_out.append(
                {
                    "origin": canon,
                    "label": f"{skey.title()} Pass",
                    "expires": exp_d.isoformat() if exp_d else None,
                    "days_remaining": days_left,
                    "hours_remaining": hours_left,
                    "active": bool(sdata.get("active", True)) and (days_left is None or days_left >= 0),
                    "urgent": days_left is not None and 0 <= days_left <= 10,
                }
            )

        # 3. Coordinator heartbeat + active run + timed-run clock + baseline deltas
        hb_file = heartbeat_path(self.archive_root)
        hb_sig = _file_sig(hb_file)
        hb = read_heartbeat(self.archive_root)
        sources_meta.append(
            {
                "name": "run-status.json",
                "age_label": _format_age((now_ts - (hb_sig[0] / 1e9)) if hb_sig else None) if hb_sig else "not written yet",
                "ok": True,
                "cached": False,
                "error": None,
            }
        )
        cur_run_file = self.archive_root / ".cache/current-run"
        cur_run_txt = ""
        if cur_run_file.is_file():
            try:
                cur_run_txt = cur_run_file.read_text(encoding="utf-8").strip()
            except OSError:
                cur_run_txt = ""

        active_run_id = str(hb.get("run_id") or cur_run_txt or "").strip()
        base_data: dict[str, Any] | None = None
        if active_run_id:
            base_path = self.archive_root / ".cache/run-baselines" / f"{_safe_run_id(active_run_id)}.json"
            base_data, _ = _read_json_safe(base_path)

        # Check timed-run state for explicit stop deadline
        timed_end_utc: str | None = hb.get("planned_end_utc")
        timed_wave: int | None = hb.get("wave")
        if active_run_id:
            tr_path = self.archive_root / ".cache/timed-runs" / f"{_safe_run_id(active_run_id)}.json"
            tr_data, _ = _read_json_safe(tr_path)
            if tr_data:
                if tr_data.get("until") and not timed_end_utc:
                    try:
                        timed_end_utc = datetime.fromtimestamp(float(tr_data["until"]), tz=timezone.utc).isoformat(timespec="seconds")
                    except (TypeError, ValueError):
                        pass
                if timed_wave is None and isinstance(tr_data.get("waves"), list):
                    timed_wave = len(tr_data["waves"])

        started_dt = _parse_iso(hb.get("started_utc")) or _parse_iso((base_data or {}).get("captured_utc"))
        hb_dt = _parse_iso(hb.get("heartbeat_utc"))
        hb_age_min = round(max(0.0, (now_dt - hb_dt).total_seconds()) / 60.0, 1) if hb_dt else None
        phase = str(hb.get("phase") or ("completed" if (active_run_id and (self.archive_root / ".cache/run-summaries" / f"{_safe_run_id(active_run_id)}.json").is_file() and not any(p["active_session"] for p in portals_out)) else "unknown"))
        any_active_portal = any(p["active_session"] is not None for p in portals_out)

        # 4. Blackboard active leases (mtime-cached)
        bb_state, bb_src = self._get_blackboard(now_ts)
        sources_meta.append(bb_src)
        active_leases_out: list[dict[str, Any]] = []
        bb_stats = {"active_leases": 0, "negative_bands": 0, "clues": 0, "source_age_sec": bb_src.get("age_sec")}
        if bb_state is not None:
            leases_map = bb_state.active_leases(now=now_dt)
            bb_stats["active_leases"] = len(leases_map)
            bb_stats["negative_bands"] = len(getattr(bb_state, "negative_bands", {}) or {})
            bb_stats["clues"] = len(getattr(bb_state, "clues", {}) or {})
            for _uid, ldata in sorted(leases_map.items(), key=lambda kv: str(kv[1].get("leased_utc") or ""), reverse=True):
                l_start = _parse_iso(ldata.get("leased_utc") or ldata.get("ts_utc"))
                l_exp = _parse_iso(ldata.get("expires_utc"))
                active_leases_out.append(
                    {
                        "service": str(ldata.get("service") or "unknown"),
                        "run_id": str(ldata.get("run_id") or ""),
                        "person_id": str(ldata.get("person_id") or ""),
                        "archival_id": str(ldata.get("archival_id") or ""),
                        "band": str(ldata.get("band") or ""),
                        "age_minutes": round(max(0.0, (now_dt - l_start).total_seconds()) / 60.0, 1) if l_start else None,
                        "expires_in_minutes": round(max(0.0, (l_exp - now_dt).total_seconds()) / 60.0, 1) if l_exp else None,
                        "label": "Assigned (live step unknown)",
                    }
                )

        run_active = phase not in {"completed", "idle"} and (any_active_portal or bool(active_leases_out) or (hb_age_min is not None and hb_age_min < 60.0))
        hb_stale = bool(run_active and hb_age_min is not None and hb_age_min >= STALE_HEARTBEAT_MINUTES)
        if hb_stale:
            banner_items.append(
                {
                    "kind": "stale_heartbeat",
                    "severity": "warning",
                    "title": f"No recent coordinator update ({int(round(hb_age_min or 0))}m)",
                    "detail": "Long register sweeps can be quiet; check active portal locks below before assuming a stall.",
                    "url": "",
                    "owner": "",
                    "age_label": f"{int(round(hb_age_min or 0))}m",
                }
            )
        if hb.get("waiting_on_user"):
            banner_items.append(
                {
                    "kind": "waiting_on_user",
                    "severity": "action",
                    "title": "Coordinator flagged a user check",
                    "detail": str(hb["waiting_on_user"]),
                    "url": "",
                    "owner": "",
                    "age_label": _format_age((hb_age_min * 60.0) if hb_age_min is not None else None),
                }
            )

        planned_dt = _parse_iso(timed_end_utc)
        rem_min = round(max(0.0, (planned_dt - now_dt).total_seconds()) / 60.0, 1) if planned_dt else None
        elapsed_min = round(max(0.0, (now_dt - started_dt).total_seconds()) / 60.0, 1) if started_dt else None

        # Baseline deltas
        live_counts = self._get_live_counts()
        deltas_out = {
            "available": bool(base_data),
            "people_delta": (live_counts.get("people_count", 0) - int(base_data.get("people_count", 0))) if (base_data and "people_count" in live_counts) else None,
            "bio_ancestors_delta": None,
            "ceilings_delta": (live_counts.get("ceilings_count", 0) - int(base_data.get("ceilings_count", 0))) if (base_data and "ceilings_count" in live_counts) else None,
            "originals_delta": (live_counts.get("evidence_files", 0) - int(base_data.get("evidence_files", 0))) if (base_data and "evidence_files" in live_counts) else None,
            "portraits_delta": (live_counts.get("portraits_count", 0) - int(base_data.get("portraits_count", 0))) if (base_data and "portraits_count" in live_counts) else None,
            "sources_delta": None,
        }

        queue_out, queue_src = self._get_queue(now_ts)
        sources_meta.append(queue_src)
        vel_out = _velocity_range(self.archive_root / ".cache/run-velocity.jsonl")

        # 5. Sleep guard, power, downtime, and providers
        sg_status = session_guard.awake_status(state_dir=self.archive_root / ".cache/session-guard", now=now_dt)
        pwr = sg_status.get("power") or session_guard.power_status()
        if pwr.get("warning"):
            banner_items.append(
                {
                    "kind": "battery_warning",
                    "severity": "warning",
                    "title": f"Running on battery ({pwr.get('battery_pct') or '?'}%)",
                    "detail": str(pwr["warning"]),
                    "url": "",
                    "owner": "",
                    "age_label": "now",
                }
            )
        dt_7d = session_guard.downtime_summary(days=7.0, state_dir=self.archive_root / ".cache/session-guard", now=now_dt)

        providers_out: list[dict[str, Any]] = []
        burn_5h = self._get_recent_burn_5h(now_ts)
        try:
            from genealogy_harness.engine import sub_budget

            sb_raw = sub_budget.evaluate_all_providers(
                archive_root=self.archive_root,
                offline=True,
                persist=False,
                now_ts=now_ts,
            )
            raw_sb_provs = sb_raw.get("providers")
            sb_eval: dict[str, Any] = raw_sb_provs if isinstance(raw_sb_provs, dict) else sb_raw
            for pname in ("gemini", "claude", "codex"):
                pinfo = sb_eval.get(pname) or {}
                b = burn_5h.get(pname) or {}
                providers_out.append(
                    {
                        "name": pname,
                        "status": str(pinfo.get("status") or "unknown"),
                        "used_pct": pinfo.get("used_percent"),
                        "resets_at": pinfo.get("resets_at_utc") or pinfo.get("resets_at"),
                        "turns_5h": b.get("turns_5h"),
                        "fresh_in_5h": b.get("fresh_in_5h"),
                        "output_5h": b.get("output_5h"),
                    }
                )
        except Exception:
            for pname in ("gemini", "claude", "codex"):
                b = burn_5h.get(pname) or {}
                providers_out.append(
                    {
                        "name": pname,
                        "status": "unknown",
                        "used_pct": None,
                        "resets_at": None,
                        "turns_5h": b.get("turns_5h"),
                        "fresh_in_5h": b.get("fresh_in_5h"),
                        "output_5h": b.get("output_5h"),
                    }
                )

        # 6. Run results, live notes, and concluded closeout summary
        sum_dir = self.archive_root / ".cache/run-summaries"
        available_runs: list[dict[str, Any]] = []
        summary_paths: dict[str, Path] = {}
        if sum_dir.is_dir():
            cand_files = sorted(sum_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            for sf in cand_files[:15]:
                rid = sf.stem
                summary_paths[rid] = sf
                sdata, _ = _read_json_safe(sf)
                ver = (sdata or {}).get("verdict") or {}
                cur_s = (sdata or {}).get("current") or {}
                available_runs.append(
                    {
                        "run_id": rid,
                        "ts_utc": cur_s.get("captured_utc") or datetime.fromtimestamp(sf.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
                        "grade": str(ver.get("grade") or ""),
                        "verdict_label": str(ver.get("tier") or ""),
                        "has_summary": True,
                    }
                )

        eff_selected = (selected_run or "").strip()
        if eff_selected and _safe_run_id(eff_selected) in summary_paths:
            eff_selected = _safe_run_id(eff_selected)
        elif active_run_id and _safe_run_id(active_run_id) in summary_paths:
            eff_selected = _safe_run_id(active_run_id)
        elif active_run_id:
            eff_selected = _safe_run_id(active_run_id)
        elif available_runs:
            eff_selected = available_runs[0]["run_id"]
        else:
            eff_selected = ""

        if active_run_id and _safe_run_id(active_run_id) not in summary_paths:
            available_runs.insert(
                0,
                {
                    "run_id": _safe_run_id(active_run_id),
                    "ts_utc": hb.get("heartbeat_utc") or (base_data or {}).get("captured_utc"),
                    "grade": "",
                    "verdict_label": "In Progress" if run_active else "Active",
                    "has_summary": False,
                },
            )

        selected_summary = (
            _summarize_archived_report(eff_selected, summary_paths[eff_selected])
            if eff_selected in summary_paths
            else None
        )
        if selected_summary and isinstance(selected_summary.get("headline_metrics"), dict):
            selected_summary["headline_metrics"]["label_a"] = label_a
            selected_summary["headline_metrics"]["label_b"] = label_b
        # If the active run already has a concluded summary, enrich baseline deltas from it
        if selected_summary and eff_selected == _safe_run_id(active_run_id):
            hm = selected_summary.get("headline_metrics") or {}
            if deltas_out["bio_ancestors_delta"] is None and hm.get("bio_delta") is not None:
                deltas_out["bio_ancestors_delta"] = hm["bio_delta"]
            if deltas_out["people_delta"] is None and hm.get("total_delta") is not None:
                deltas_out["people_delta"] = hm["total_delta"]
            if deltas_out["ceilings_delta"] is None and hm.get("ceilings_delta") is not None:
                deltas_out["ceilings_delta"] = hm["ceilings_delta"]
            if deltas_out["originals_delta"] is None and hm.get("evidence_delta") is not None:
                deltas_out["originals_delta"] = hm["evidence_delta"]
            if deltas_out["portraits_delta"] is None and hm.get("portraits_delta") is not None:
                deltas_out["portraits_delta"] = hm["portraits_delta"]

        live_notes = (
            _parse_run_notes(self.archive_root / ".cache/run-notes" / f"{eff_selected}.jsonl")
            if eff_selected
            else []
        )

        # Finalize top banner verdict
        has_action = any(i["severity"] == "action" for i in banner_items)
        has_warn = any(i["severity"] == "warning" for i in banner_items)
        if has_action:
            banner_state = "action_needed"
            action_cnt = sum(1 for i in banner_items if i["severity"] == "action")
            banner_headline = f"{action_cnt} portal action{'s' if action_cnt != 1 else ''} waiting for you"
            banner_subline = "All other portals and open-archive workers keep running automatically."
        elif has_warn:
            banner_state = "warning"
            warn_cnt = sum(1 for i in banner_items if i["severity"] == "warning")
            banner_headline = f"{warn_cnt} non-blocking warning{'s' if warn_cnt != 1 else ''}"
            banner_subline = "Active research continues; review the notice below when convenient."
        else:
            banner_state = "all_clear"
            banner_headline = "Nothing needed — all clear"
            if run_active:
                banner_subline = "Priority portals are healthy or in automatic cooldown; active run is moving."
            elif selected_summary:
                banner_subline = f"Latest run ({eff_selected}) concluded cleanly; full results are below."
            else:
                banner_subline = "Priority portals are healthy or in automatic cooldown."

        return {
            "generated_utc": now_dt.isoformat(timespec="seconds"),
            "archive_title": arch_title,
            "banner": {
                "state": banner_state,
                "headline": banner_headline,
                "subline": banner_subline,
                "items": banner_items,
            },
            "run": {
                "run_id": active_run_id or None,
                "active": run_active,
                "wave": timed_wave,
                "phase": phase,
                "started_utc": started_dt.isoformat(timespec="seconds") if started_dt else None,
                "elapsed_minutes": elapsed_min,
                "heartbeat_utc": hb_dt.isoformat(timespec="seconds") if hb_dt else None,
                "heartbeat_age_minutes": hb_age_min,
                "heartbeat_stale": hb_stale,
                "heartbeat_note": hb.get("note"),
                "next_step": hb.get("next_step"),
                "waiting_on_user": hb.get("waiting_on_user"),
                "clock_mode": "timed" if timed_end_utc else "open_ended",
                "planned_end_utc": timed_end_utc,
                "remaining_minutes": rem_min,
                "deltas": deltas_out,
                "velocity": vel_out,
                "queue": queue_out,
            },
            "subscriptions": subs_out,
            "portals": portals_out,
            "agents": {
                "active_leases": active_leases_out,
                "recent_contributions": self._recent_contributions(now_ts),
                "blackboard_stats": bb_stats,
            },
            "results": {
                "selected_run_id": eff_selected or None,
                "available_runs": available_runs,
                "live_notes": live_notes,
                "summary": selected_summary,
            },
            "system": {
                "sleep_guard": {
                    "active": bool(sg_status.get("active")),
                    "caffeinate_pid": sg_status.get("caffeinate_pid"),
                    "run_id": sg_status.get("run_id") or "",
                    "remaining_minutes": sg_status.get("remaining_minutes"),
                    "expires_utc": sg_status.get("expires_utc"),
                    "note": "Sleep-guard 16h safety ceiling (not run end time)",
                },
                "power": pwr,
                "providers": providers_out,
                "downtime_7d": dt_7d,
                "sources": sources_meta,
            },
        }


def collect_status(
    archive_root: Path | None = None,
    *,
    selected_run: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    return OpsStatusCollector(archive_root).collect(selected_run=selected_run, now=now)


def render_html() -> str:
    from genealogy_harness.engine import ops_status_ui

    return ops_status_ui.STATUS_PAGE_HTML


def make_server(
    archive_root: Path | None = None,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> ThreadingHTTPServer:
    collector = OpsStatusCollector(archive_root)

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_bytes(self, body: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            route = parsed.path.rstrip("/") or "/"
            if route == "/":
                self._send_bytes(render_html().encode("utf-8"), "text/html; charset=utf-8")
                return
            if route == "/api/status":
                qs = parse_qs(parsed.query)
                sel = (qs.get("run") or [""])[0].strip() or None
                payload = collector.collect(selected_run=sel)
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self._send_bytes(raw, "application/json; charset=utf-8")
                return
            if route == "/health":
                self._send_bytes(b'{"ok":true}', "application/json; charset=utf-8")
                return
            self._send_bytes(b'{"error":"not_found"}', "application/json; charset=utf-8", status=HTTPStatus.NOT_FOUND)

    return ThreadingHTTPServer((host, int(port)), _Handler)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv:
        raw_argv = ["snapshot"]

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sv = sub.add_parser("serve", help="Run the local read-only Operations Status Page on 127.0.0.1")
    sv.add_argument("--host", default=DEFAULT_HOST)
    sv.add_argument("--port", type=int, default=DEFAULT_PORT)
    sv.add_argument("--root", type=Path, default=None)

    sn = sub.add_parser("snapshot", help="Print a one-shot status summary or JSON snapshot")
    sn.add_argument("--run-id", default=None)
    sn.add_argument("--root", type=Path, default=None)
    sn.add_argument("--json", action="store_true")

    hb = sub.add_parser("heartbeat", help="Atomically update `.cache/run-status.json` coordinator heartbeat")
    hb.add_argument("--run-id", default=None)
    hb.add_argument("--phase", choices=sorted(VALID_PHASES), default=None)
    hb.add_argument("--wave", type=int, default=None)
    hb.add_argument("--planned-end", default=None)
    hb.add_argument("--waiting", default=None)
    hb.add_argument("--clear-waiting", action="store_true")
    hb.add_argument("--next-step", default=None)
    hb.add_argument("--note", default=None)
    hb.add_argument("--updated-by", default="cli")
    hb.add_argument("--root", type=Path, default=None)
    hb.add_argument("--json", action="store_true")

    args = parser.parse_args(raw_argv)

    if args.command == "heartbeat":
        state = write_heartbeat(
            archive_root=args.root,
            run_id=args.run_id,
            phase=args.phase,
            wave=args.wave,
            planned_end_utc=args.planned_end,
            waiting_on_user=args.waiting,
            clear_waiting=args.clear_waiting,
            next_step=args.next_step,
            note=args.note,
            updated_by=args.updated_by,
        )
        if args.json:
            print(json.dumps(state, indent=2, ensure_ascii=False))
        else:
            print(
                f"Heartbeat updated: run={state.get('run_id') or '-'} "
                f"phase={state.get('phase')} wave={state.get('wave')} ts={state.get('heartbeat_utc')}"
            )
        return 0

    if args.command == "snapshot":
        payload = collect_status(args.root, selected_run=args.run_id)
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            b = payload["banner"]
            r = payload["run"]
            print(f"[{b['state'].upper()}] {b['headline']} — {b['subline']}")
            print(
                f"Run: {r.get('run_id') or 'none'} | phase={r.get('phase')} | active={r.get('active')} "
                f"| leases={payload['agents']['blackboard_stats']['active_leases']} "
                f"| queue={r['queue'].get('unintegrated_actionable')} actionable"
            )
            for p in payload["portals"]:
                act = f" [ACTIVE: {p['active_session']['owner']}]" if p.get("active_session") else ""
                print(f"  - {p['label']:15s}: {p['status_label']} ({p['checked_age_label']}) owner={p.get('browser_owner') or '-'}{act}")
        return 0

    if args.command == "serve":
        srv = make_server(args.root, host=args.host, port=args.port)
        actual_port = srv.server_address[1]
        print(f"Operations Status Page listening at http://{args.host}:{actual_port}/ (read-only, outside site/)", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as err:
        sys.exit(str(err))
