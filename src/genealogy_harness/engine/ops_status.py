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
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse
import urllib.error
import urllib.request
from uuid import uuid4

from genealogy_harness.config import (
    load_archive_config as _load_archive_config,
    load_local_portals as _load_local_portals,
    parse_subscription_expiry as _parse_subscription_expiry,
    resolve_archive_root as _resolve_archive_root,
)
from genealogy_harness.engine import blackboard, check_contribution, ops_status_fleet, ops_status_results, ops_status_viz, portal_status, session_guard

register_worker = ops_status_fleet.register_worker
update_worker = ops_status_fleet.update_worker
finish_worker = ops_status_fleet.finish_worker
try_register_worker = ops_status_fleet.try_register_worker
try_update_worker = ops_status_fleet.try_update_worker
try_finish_worker = ops_status_fleet.try_finish_worker
from genealogy_harness.filelock import exclusive_lock as _exclusive_lock

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
HEARTBEAT_REL = Path(".cache") / "run-status.json"
SERVER_STATE_REL = Path(".cache") / "ops-status" / "server.json"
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
_LOCAL_TIME_RE = re.compile(
    r"^(?:(?P<day>today|tomorrow)\s+|(?P<ymd>\d{4}-\d{2}-\d{2})(?:[T\s]+))?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?(?::(?P<second>\d{2}))?\s*(?P<ampm>a\.?m\.?|p\.?m\.?)?$",
    re.I,
)


def _format_local_clock_label(dt_local: datetime) -> str:
    """Format a timezone-aware local datetime as a short human label like '5:00 PM CET'."""
    hour12 = dt_local.hour % 12 or 12
    ampm = "AM" if dt_local.hour < 12 else "PM"
    tz_label = dt_local.tzname() or dt_local.strftime("%z") or "local"
    return f"{hour12}:{dt_local.minute:02d} {ampm} {tz_label}"


def resolve_local_stop_time(
    spec: str,
    *,
    now: datetime | None = None,
    closeout_lead_minutes: int = 20,
) -> dict[str, Any]:
    """Resolve a human wall-clock stop time strictly against the host OS local timezone.

    Never relies on external/LLM prompt timezone metadata. Accepts forms such as
    '17:00', '5pm', '5:00 PM', '2026-12-29 17:00', 'tomorrow 8:00 AM', or full
    ISO-8601 timestamps with an explicit offset.
    """
    raw = str(spec or "").strip()
    if not raw:
        raise ValueError("Stop time specification cannot be empty")
    local_now = now.astimezone() if (now is not None and now.tzinfo is not None) else (
        now.replace(tzinfo=datetime.now().astimezone().tzinfo) if now is not None else datetime.now().astimezone()
    )
    local_tz = local_now.tzinfo or timezone.utc

    target_local: datetime | None = None
    # 1. Explicit ISO-8601 with timezone offset / Z
    if "T" in raw and (raw.endswith("Z") or re.search(r"[+-]\d{2}:?\d{2}$", raw)):
        parsed = _parse_iso(raw)
        if parsed is not None:
            target_local = parsed.astimezone(local_tz)

    # 2. Local wall-clock specification resolved in the host OS timezone
    if target_local is None:
        # "5pm today" means the same as "today 5pm".
        m = _LOCAL_TIME_RE.match(re.sub(r"^(.+?)\s+(today|tomorrow)$", r"\2 \1", raw, flags=re.I))
        if not m:
            raise ValueError(
                f"Could not parse local stop time {raw!r}; expected e.g. '17:00', '5:00 PM', "
                "'tomorrow 8am', or '2026-12-29 17:00'"
            )
        hour = int(m.group("hour"))
        minute = int(m.group("minute") or 0)
        second = int(m.group("second") or 0)
        ampm = (m.group("ampm") or "").replace(".", "").lower()
        if ampm:
            if not (1 <= hour <= 12):
                raise ValueError(f"Invalid 12-hour value {hour} in {raw!r}")
            if ampm == "am":
                hour = 0 if hour == 12 else hour
            else:
                hour = 12 if hour == 12 else hour + 12
        else:
            if not (0 <= hour <= 23):
                raise ValueError(f"Invalid 24-hour value {hour} in {raw!r}")
        if not (0 <= minute <= 59 and 0 <= second <= 59):
            raise ValueError(f"Invalid minute/second in {raw!r}")

        day_kw = (m.group("day") or "").lower()
        ymd = m.group("ymd")
        if ymd:
            base_date = date.fromisoformat(ymd)
        elif day_kw == "tomorrow":
            base_date = local_now.date() + timedelta(days=1)
        else:
            base_date = local_now.date()
        target_local = datetime(
            base_date.year,
            base_date.month,
            base_date.day,
            hour,
            minute,
            second,
            tzinfo=local_tz,
        )

    target_utc = target_local.astimezone(timezone.utc)
    delta_sec = int(round((target_utc - local_now.astimezone(timezone.utc)).total_seconds()))
    lead_sec = max(0, int(closeout_lead_minutes) * 60)
    alarm_sec = max(0, delta_sec - lead_sec) if delta_sec > 0 else 0
    off_str = local_now.strftime("%z")
    if len(off_str) == 5:
        off_str = f"{off_str[:3]}:{off_str[3:]}"
    return {
        "spec": raw,
        "host_tz_name": local_now.tzname() or off_str or "local",
        "host_utc_offset": off_str or "+00:00",
        "host_now_local": local_now.isoformat(timespec="seconds"),
        "planned_end_local": target_local.isoformat(timespec="seconds"),
        "planned_end_local_label": _format_local_clock_label(target_local),
        "planned_end_utc": target_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seconds_until_end": delta_sec,
        "closeout_lead_minutes": int(closeout_lead_minutes),
        "closeout_alarm_seconds": alarm_sec,
        "already_past": delta_sec <= 0,
    }


def _safe_run_id(run_id: str | None) -> str:
    """Normalize run IDs identically to `tools/run_summary.py._safe_run_id`."""
    raw = (run_id or "").strip()
    if not raw:
        return ""
    cleaned = _SAFE_RUN_ID_RE.sub("_", raw).strip(".")
    return cleaned or ""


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


def format_browser_owner(raw: str | None) -> str:
    """Return a clear, user-facing browser owner label for sign-in prompts and portal cards."""
    s = (raw or "").strip().lower()
    if s.startswith("desktop"):
        s = "chrome"
    elif s in {"built-in", "builtin"}:
        s = "antigravity"
    if not s or portal_status.canonical_browser_family(s):
        return portal_status.browser_name(s)
    return s.replace("_", " ").replace("-", " ").title()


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
    waiting_on_user: str | list[str] | None = None,
    clear_waiting: bool = False,
    next_step: str | None = None,
    note: str | None = None,
    updated_by: str = "",
    terminal_outcome: str | None = None,
    preserve_run_id: bool = False,
    only_if_active: bool = False,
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
        if only_if_active and str(prev.get("phase") or "").strip().lower() in {"completed", "idle"}:
            return prev

        prev_run = str(prev.get("run_id") or "").strip()
        if preserve_run_id and prev_run:
            eff_run = prev_run
        else:
            eff_run = (run_id or "").strip() or prev_run
        if not eff_run:
            cur_file = root / ".cache/current-run"
            if cur_file.is_file():
                try:
                    eff_run = cur_file.read_text(encoding="utf-8").strip()
                except OSError:
                    eff_run = ""

        # Reset run-scoped fields when starting a brand-new run_id
        same_run = bool(eff_run and eff_run == prev_run)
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
            if isinstance(waiting_on_user, (list, tuple)):
                joined = " · ".join(str(x).strip() for x in waiting_on_user if str(x).strip())
                state["waiting_on_user"] = joined or None
            else:
                state["waiting_on_user"] = str(waiting_on_user).strip() or None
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
            "line_id": row.get("line_id"),
            "person_id": row.get("person_id"),
            "event_year": row.get("event_year"),
            "generation": row.get("generation"),
            "place": row.get("place"),
        }
    return [notes[nid] for nid in order if nid not in retracted and notes[nid].get("text")]


def _extract_perspective_lines(
    cur: dict[str, Any],
    configured_perspectives: list[dict[str, Any]],
) -> tuple[str, Any, str, Any]:
    """Bind primary perspective labels to their exact percentages via perspective IDs (never dict key order)."""
    label_a, label_b = "Line A", "Line B"
    pct_a: Any = None
    pct_b: Any = None
    raw_persp = cur.get("perspectives")
    persp_map: dict[str, Any] = {}
    if isinstance(raw_persp, dict):
        persp_map = raw_persp
    elif isinstance(raw_persp, list):
        for item in raw_persp:
            if isinstance(item, dict) and item.get("id"):
                persp_map[str(item["id"])] = item

    def _pct_from_entry(entry: Any) -> Any:
        if isinstance(entry, dict):
            for k in ("closed_pct", "online_closed_pct", "pct"):
                if entry.get(k) is not None:
                    return entry[k]
        elif isinstance(entry, (int, float)):
            return entry
        return None

    primary = [p for p in configured_perspectives if isinstance(p, dict) and p.get("id")]
    if len(primary) >= 1:
        label_a = str(primary[0].get("label") or label_a)
        pct_a = _pct_from_entry(persp_map.get(str(primary[0]["id"])))
    if len(primary) >= 2:
        label_b = str(primary[1].get("label") or label_b)
        pct_b = _pct_from_entry(persp_map.get(str(primary[1]["id"])))

    if pct_a is None or pct_b is None:
        by_prefix: dict[str, Any] = {}
        ordered_vals: list[Any] = []
        for k, v in cur.items():
            if k.endswith("_closed_pct") and k != "combined_closed_pct" and v is not None:
                by_prefix[k[: -len("_closed_pct")].lower()] = v
                ordered_vals.append(v)
        if pct_a is None:
            for cand in (label_a.lower(), label_a.lower()[:4], "line_a"):
                if cand in by_prefix:
                    pct_a = by_prefix[cand]
                    break
            if pct_a is None and ordered_vals:
                pct_a = ordered_vals[0]
        if pct_b is None:
            for cand in (label_b.lower(), label_b.lower()[:4], "line_b"):
                if cand in by_prefix:
                    pct_b = by_prefix[cand]
                    break
            if pct_b is None and len(ordered_vals) > 1:
                pct_b = ordered_vals[1]
    return label_a, pct_a, label_b, pct_b


def _summarize_archived_report(
    run_id: str,
    path: Path,
    configured_perspectives: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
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

    label_a, pct_a, label_b, pct_b = _extract_perspective_lines(cur, configured_perspectives or [])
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
            "label_a": label_a,
            "line_a_pct": pct_a,
            "label_b": label_b,
            "line_b_pct": pct_b,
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
    full = ops_status_viz.parse_velocity_full(vel_path)
    return {k: v for k, v in full.items() if k != "points"}


class OpsStatusCollector:
    """Thread-safe, mtime- and stale-while-revalidate cached read-only aggregator for the Operations Status Page."""

    def __init__(self, archive_root: Path | None = None) -> None:
        self.archive_root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
        self._lock = threading.Lock()
        self._bb_refresh_lock = threading.Lock()
        self._queue_refresh_lock = threading.Lock()
        self._burn_refresh_lock = threading.Lock()
        self._power_refresh_lock = threading.Lock()
        self._providers_refresh_lock = threading.Lock()
        self._viz_refresh_lock = threading.Lock()
        self._refreshing: set[str] = set()
        self._bb_cache: tuple[tuple[Any, ...] | None, Any, float] = (None, None, 0.0)
        self._queue_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self._tree_counts_cache: tuple[tuple[Any, ...], dict[str, int]] = ((), {})
        self._burn_cache: tuple[float, dict[str, dict[str, Any]]] = (0.0, {})
        self._power_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self._providers_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self._portal_file_cache: tuple[tuple[int, int] | None, dict[str, Any] | None, str | None] = (None, None, None)
        self._apf_cache: tuple[tuple[Any, ...] | None, dict[str, Any] | None, str | None] = (None, None, None)
        self._vel_cache: tuple[tuple[int, int] | None, dict[str, Any]] = (None, {})
        self._summary_index_cache: tuple[tuple[int, int, int], dict[str, Path], list[dict[str, Any]]] = ((0, 0, 0), {}, [])
        self._viz_cache: tuple[str, dict[str, Any]] = ("", {})
        self._rolling_v2_lock = threading.Lock()
        self._rolling_v2_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self._person_resolver = ops_status_fleet.PersonLineResolver(self.archive_root)
        self._proc_cache: tuple[float, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = (0.0, ([], []))
        self._results_cache = ops_status_results.RunResultsCache(self.archive_root, ttl_sec=15.0)

    def collect_results(self, *, run_id: str | None = None, now: datetime | None = None) -> dict[str, Any]:
        """Return the mtime- and TTL-cached read-only JSON payload for `/api/results.json`."""
        return self._results_cache.get(run_id=run_id, now=now)

    def _trigger_bg_refresh(self, key: str, fn: Any) -> None:
        with self._lock:
            if key in self._refreshing:
                return
            self._refreshing.add(key)

        def _worker() -> None:
            try:
                fn()
            finally:
                with self._lock:
                    self._refreshing.discard(key)

        threading.Thread(target=_worker, daemon=True).start()

    def _readonly_blackboard_candidates(self) -> list[Path]:
        """Compute blackboard replay paths strictly read-only (never touches `.cache` or writes probe files)."""
        cdir = blackboard.git_common_dir(self.archive_root)
        candidates = [
            cdir / "nexus-blackboard.jsonl",
            cdir.parent / ".cache/nexus-blackboard.jsonl",
            self.archive_root / ".cache/nexus-blackboard.jsonl",
        ]
        seen: set[Path] = set()
        out: list[Path] = []
        for p in candidates:
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                out.append(rp)
        return out

    def _get_blackboard(self, now_ts: float) -> tuple[Any | None, dict[str, Any]]:
        cand_paths = self._readonly_blackboard_candidates()
        sigs = tuple(_file_sig(p) for p in cand_paths)
        mtimes = [s[0] / 1e9 for s in sigs if s is not None]
        src_age = (now_ts - max(mtimes)) if mtimes else None
        with self._lock:
            cached_sig, cached_state, _ = self._bb_cache
            if any(s is not None for s in sigs) and sigs == cached_sig and cached_state is not None:
                return cached_state, {
                    "name": "nexus-blackboard.jsonl",
                    "age_label": _format_age(src_age),
                    "age_sec": round(src_age, 1) if src_age is not None else None,
                    "ok": True,
                    "cached": True,
                    "error": None,
                }
        with self._bb_refresh_lock:
            with self._lock:
                cached_sig, cached_state, _ = self._bb_cache
                if any(s is not None for s in sigs) and sigs == cached_sig and cached_state is not None:
                    return cached_state, {
                        "name": "nexus-blackboard.jsonl",
                        "age_label": _format_age(src_age),
                        "age_sec": round(src_age, 1) if src_age is not None else None,
                        "ok": True,
                        "cached": True,
                        "error": None,
                    }
            try:
                state = blackboard.load_state(self.archive_root, readonly=True)
                with self._lock:
                    self._bb_cache = (sigs, state, now_ts)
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

    def _compute_queue(self, now_ts: float) -> tuple[dict[str, Any], str | None]:
        with self._queue_refresh_lock:
            try:
                plan = blackboard.build_live_occ_plan(self.archive_root)
                payload = {
                    "unintegrated_actionable": int(plan.get("active_pending_deltas") or 0),
                    "held_for_review": int(plan.get("needs_blind_review_count") or 0),
                    "held_total": int(plan.get("held_count") or 0),
                    "singletons": int(plan.get("conflict_free_singleton_count") or 0),
                    "source_age_sec": 0.0,
                }
                with self._lock:
                    self._queue_cache = (time.time(), payload)
                return payload, None
            except Exception as exc:
                return {"unintegrated_actionable": None, "held_for_review": None, "singletons": None, "source_age_sec": None}, str(exc)[:120]

    def _get_queue(self, now_ts: float, ttl_sec: float = 30.0) -> tuple[dict[str, Any], dict[str, Any]]:
        with self._lock:
            ts, cached = self._queue_cache
        if cached:
            age = max(0.0, round(time.time() - ts, 1))
            if age >= ttl_sec:
                self._trigger_bg_refresh("queue", lambda: self._compute_queue(time.time()))
            return dict(cached, source_age_sec=age), {
                "name": "contribution-queue",
                "age_label": _format_age(age),
                "ok": True,
                "cached": True,
                "error": None,
            }
        payload, err = self._compute_queue(now_ts)
        return payload, {
            "name": "contribution-queue",
            "age_label": "error" if err else "0s ago",
            "ok": err is None,
            "cached": False,
            "error": err,
        }

    def _get_power(self, now_ts: float, ttl_sec: float = 15.0) -> dict[str, Any]:
        with self._lock:
            ts, cached = self._power_cache
        if cached and (now_ts - ts) < ttl_sec:
            return dict(cached)
        with self._power_refresh_lock:
            with self._lock:
                ts, cached = self._power_cache
                if cached and (now_ts - ts) < ttl_sec:
                    return dict(cached)
            pwr = session_guard.power_status()
            with self._lock:
                self._power_cache = (now_ts, pwr)
            return dict(pwr)

    def _get_provider_budgets(self, now_ts: float, ttl_sec: float = 30.0) -> dict[str, Any]:
        with self._lock:
            ts, cached = self._providers_cache
        if cached and (now_ts - ts) < ttl_sec:
            return dict(cached)
        with self._providers_refresh_lock:
            with self._lock:
                ts, cached = self._providers_cache
                if cached and (now_ts - ts) < ttl_sec:
                    return dict(cached)
            sb_eval: dict[str, Any] = {}
            try:
                from genealogy_harness.engine import sub_budget

                sb_raw = sub_budget.evaluate_all_providers(
                    archive_root=self.archive_root,
                    offline=True,
                    persist=False,
                    codex_logged_in_override=(True, "ops_status_readonly"),
                    claude_available_override=True,
                    now_ts=now_ts,
                )
                raw_sb_provs = sb_raw.get("providers")
                sb_eval = raw_sb_provs if isinstance(raw_sb_provs, dict) else sb_raw
            except Exception:
                sb_eval = {}
            with self._lock:
                self._providers_cache = (now_ts, sb_eval)
            return dict(sb_eval)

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

    def _compute_burn_5h(self) -> dict[str, dict[str, Any]]:
        with self._burn_refresh_lock:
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
                self._burn_cache = (time.time(), rollup)
            return rollup

    def _get_recent_burn_5h(self, now_ts: float, ttl_sec: float = 60.0) -> dict[str, dict[str, Any]]:
        with self._lock:
            ts, cached = self._burn_cache
        if cached:
            if (time.time() - ts) >= ttl_sec:
                self._trigger_bg_refresh("burn", self._compute_burn_5h)
            return cached
        return self._compute_burn_5h()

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

    def _get_portals_raw(self) -> tuple[dict[str, Any] | None, str | None, tuple[int, int] | None, bool]:
        ps_path = self.archive_root / "project/portal-status.json"
        ps_sig = _file_sig(ps_path)
        with self._lock:
            c_sig, c_data, c_err = self._portal_file_cache
            if ps_sig is not None and ps_sig == c_sig:
                return c_data, c_err, ps_sig, True
        ps_data, ps_err = _read_json_safe(ps_path)
        with self._lock:
            self._portal_file_cache = (ps_sig, ps_data, ps_err)
        return ps_data, ps_err, ps_sig, False

    def _get_velocity(self) -> dict[str, Any]:
        vel_path = self.archive_root / ".cache/run-velocity.jsonl"
        vsig = _file_sig(vel_path)
        with self._lock:
            c_sig, c_val = self._vel_cache
            if vsig is not None and vsig == c_sig and c_val:
                return dict(c_val)
        val = _velocity_range(vel_path)
        with self._lock:
            self._vel_cache = (vsig, val)
        return dict(val)

    def _get_summary_index(self) -> tuple[dict[str, Path], list[dict[str, Any]]]:
        sum_dir = self.archive_root / ".cache/run-summaries"
        dsig = ops_status_viz._dir_sig(sum_dir, ".json")
        with self._lock:
            c_sig, c_paths, c_avail = self._summary_index_cache
            if dsig == c_sig and c_sig[0] > 0:
                return dict(c_paths), [dict(x) for x in c_avail]
        summary_paths: dict[str, Path] = {}
        available_runs: list[dict[str, Any]] = []
        if sum_dir.is_dir():
            cand_files = sorted(sum_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            for sf in cand_files:
                summary_paths[sf.stem] = sf
            for sf in cand_files[:15]:
                rid = sf.stem
                sdata, _ = _read_json_safe(sf)
                ver = (sdata or {}).get("verdict") or {}
                cur_s = (sdata or {}).get("current") or {}
                available_runs.append(
                    {
                        "run_id": rid,
                        "ts_utc": cur_s.get("captured_utc")
                        or datetime.fromtimestamp(sf.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
                        "grade": str(ver.get("grade") or ""),
                        "verdict_label": str(ver.get("tier") or ""),
                        "has_summary": True,
                    }
                )
        with self._lock:
            self._summary_index_cache = (dsig, summary_paths, available_runs)
        return dict(summary_paths), [dict(x) for x in available_runs]

    def _get_live_processes(self, now_ts: float, ttl_sec: float = 5.0) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        with self._lock:
            ts, cached = self._proc_cache
        if ts > 0.0 and (now_ts - ts) < ttl_sec:
            return cached
        res = ops_status_fleet.scan_live_processes(self.archive_root)
        with self._lock:
            self._proc_cache = (now_ts, res)
        return res

    def _get_rolling_v2(self, now_ts: float, ttl_sec: float = 60.0) -> dict[str, Any]:
        """Stale-while-revalidate cache for Harness v2 rolling scheduler & docket snapshot."""
        with self._lock:
            ts, cached = self._rolling_v2_cache
        if cached and (now_ts - ts) < ttl_sec:
            return cached

        def _refresh() -> None:
            with self._rolling_v2_lock:
                try:
                    from genealogy_harness.engine import capacity_governor as cg
                    from genealogy_harness.engine import portal_status as ps
                    from genealogy_harness.engine import rolling_scheduler as rs

                    snap = rs.build_rolling_snapshot(self.archive_root, include_blackboard=False)
                    ps_path = self.archive_root / "project/portal-status.json"
                    snap["capacity_governor"] = cg.summarize_governor(ps.load_status(ps_path))
                except Exception as exc:
                    snap = {"error": str(exc)[:160]}
                with self._lock:
                    self._rolling_v2_cache = (time.time(), snap)

        if cached:
            self._trigger_bg_refresh("rolling_v2", _refresh)
            return cached
        # Never block initial /api/status render: kick off bg build and return warming stub
        self._trigger_bg_refresh("rolling_v2", _refresh)
        return {"warming": True}

    def collect_viz(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Return the mtime-cached read-only JSON payload for `/api/viz`."""
        now_dt = now or datetime.now(timezone.utc)
        bb_paths = self._readonly_blackboard_candidates()
        viz_ver = ops_status_viz.compute_viz_version(self.archive_root, bb_paths)
        with self._lock:
            c_ver, c_payload = self._viz_cache
            if c_ver == viz_ver and c_payload:
                return c_payload
        with self._viz_refresh_lock:
            with self._lock:
                c_ver, c_payload = self._viz_cache
                if c_ver == viz_ver and c_payload:
                    return c_payload
            try:
                arch_cfg = _load_archive_config(self.archive_root)
            except Exception:
                arch_cfg = {}
            configured_perspectives = [
                p for p in (arch_cfg.get("perspectives") or []) if isinstance(p, dict) and p.get("id")
            ]
            local_cfg = _load_local_portals(self.archive_root)
            ps_data, _ps_err, _ps_sig, _ps_cached = self._get_portals_raw()
            hb = read_heartbeat(self.archive_root)
            cur_run_file = self.archive_root / ".cache/current-run"
            cur_run_txt = ""
            if cur_run_file.is_file():
                try:
                    cur_run_txt = cur_run_file.read_text(encoding="utf-8").strip()
                except OSError:
                    cur_run_txt = ""
            active_run_id = str(hb.get("run_id") or cur_run_txt or "").strip()
            payload = ops_status_viz.build_viz_payload(
                self.archive_root,
                now=now_dt,
                configured_perspectives=configured_perspectives,
                arch_cfg=arch_cfg,
                local_cfg=local_cfg,
                ps_data=ps_data,
                active_run_id=active_run_id,
                bb_paths=bb_paths,
                viz_version=viz_ver,
            )
            anchors = (payload.get("lineage") or {}).get("adoptive_legal_anchors") or []
            if anchors:
                self._person_resolver.ensure_fresh(arch_cfg)
                for anchor in anchors:
                    anchor["name"] = self._person_resolver.resolve(anchor.get("id")).get("person_name", "")
            with self._lock:
                self._viz_cache = (viz_ver, payload)
            return payload

    def collect(self, *, selected_run: str | None = None, now: datetime | None = None) -> dict[str, Any]:
        """Return the complete read-only JSON payload for `/api/status`."""
        now_dt = now or datetime.now(timezone.utc)
        now_ts = now_dt.timestamp()
        sources_meta: list[dict[str, Any]] = []

        # 0. Archive metadata + local portal config
        arch_cfg: dict[str, Any] = {}
        configured_perspectives: list[dict[str, Any]] = []
        try:
            arch_cfg = _load_archive_config(self.archive_root)
            arch_title = str((arch_cfg.get("archive") or {}).get("title") or "Family Archive")
            configured_perspectives = [
                p for p in (arch_cfg.get("perspectives") or []) if isinstance(p, dict) and p.get("id")
            ]
        except Exception:
            arch_title = "Family Archive"
        local_cfg = _load_local_portals(self.archive_root)

        # 1. Portal status & auth preflight (priority portals ONLY — mtime-cached JSON read)
        ps_path = self.archive_root / "project/portal-status.json"
        ps_data, ps_err, ps_sig, ps_cached = self._get_portals_raw()
        ps_age = (now_ts - (ps_sig[0] / 1e9)) if ps_sig else None
        sources_meta.append(
            {
                "name": "portal-status.json",
                "age_label": _format_age(ps_age),
                "ok": ps_err is None and ps_data is not None,
                "cached": ps_cached,
                "error": ps_err,
            }
        )
        raw_portals = (ps_data or {}).get("portals") or {}
        apf_error: str | None = None
        apf_key = (ps_sig, int(now_ts // 15))
        with self._lock:
            c_apf_key, c_apf, c_apf_err = self._apf_cache
        if ps_sig is not None and c_apf_key == apf_key and c_apf is not None:
            apf = c_apf
            apf_error = c_apf_err
        else:
            try:
                apf = portal_status.auth_preflight(path=ps_path, include_dna=False, now=now_dt)
            except Exception as exc:
                apf_error = str(exc)[:120]
                apf = {"action_required": [], "verify_live": [], "deferred": [], "ready": [], "keepalive_due": []}
            with self._lock:
                self._apf_cache = (apf_key, apf, apf_error)
        keepalive_origins = {str(k.get("origin")) for k in (apf.get("keepalive_due") or [])}

        portals_out: list[dict[str, Any]] = []
        banner_items: list[dict[str, Any]] = []
        if ps_err or apf_error:
            banner_items.append(
                {
                    "kind": "portal_data_error",
                    "severity": "warning",
                    "title": "Portal status unavailable",
                    "detail": str(ps_err or apf_error),
                    "url": "",
                    "owner": "",
                    "age_label": "now",
                }
            )
        browser_scope = portal_status._browser_scope(ps_path, now_dt)
        for origin, label, login_url in portal_status.PRIORITY_AUTH_PORTALS:
            site_rec = raw_portals.get(origin) or {}
            family, rec = portal_status.sign_in_views(origin, site_rec, browser_scope, now_dt)[0]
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
                        "service": ops_status_viz.normalize_service(
                            active_raw.get("service") or portal_status._service_of_owner(active_raw.get("owner"))
                        ),
                        "started_utc": st_dt.isoformat(timespec="seconds") if st_dt else None,
                        "expires_utc": exp_dt.isoformat(timespec="seconds"),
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
                "unknown": "Not checked yet",
            }
            browser_owner = family or portal_status.configured_browser_owner(origin, local_cfg)
            browser_owner_label = format_browser_owner(browser_owner)
            aimd_scale = portal_status._aimd_scale(rec)
            raw_hr_cap = pol.get("max_queries_per_hour")
            eff_hr_cap = max(1, int(round(int(raw_hr_cap) * aimd_scale))) if raw_hr_cap else None
            user_signed_in_utc = str(rec.get("user_signed_in_utc") or "").strip() or None
            turnstile_hits = int(rec.get("consecutive_turnstile_hits") or 0)
            portals_out.append(
                {
                    "origin": origin,
                    "label": label,
                    "status": eff_status,
                    "status_label": status_labels.get(eff_status, eff_status),
                    "browser_owner": browser_owner,
                    "browser_owner_label": browser_owner_label,
                    "browsers": [
                        {"label": format_browser_owner(f), "status_label": status_labels.get(str(b.get("status")), "Not checked yet")}
                        for f, b in (site_rec.get("browsers") or {}).items()
                    ],
                    "login_url": login_url,
                    "checked_age_label": _format_age(checked_age_sec),
                    "cooldown_until_utc": cd_dt.isoformat(timespec="seconds") if (cd_dt and cd_dt > now_dt) else None,
                    "cooldown_remaining_min": cd_rem_min,
                    "keepalive_due": origin in keepalive_origins,
                    "user_signed_in_utc": user_signed_in_utc,
                    "consecutive_turnstile_hits": turnstile_hits,
                    "active_session": active_out,
                    "usage_last_hour": last_h,
                    "max_queries_per_hour": eff_hr_cap,
                    "aimd_scale": aimd_scale,
                    "usage_last_24h": last_24h,
                    "max_queries_per_day": pol.get("max_queries_per_day"),
                }
            )
            auto_retry_tag = (
                f"No action needed · Can be checked in {int(round(cd_rem_min))}m"
                if cd_rem_min and cd_rem_min > 0
                else "No action needed"
            )
            if eff_status == "down":
                banner_items.append(
                    {
                        "kind": eff_status,
                        "origin": origin,
                        "severity": "info",
                        "badge": auto_retry_tag,
                        "title": f"{label} temporarily paused (upstream error)",
                        "detail": "Transient upstream error (HTTP 503/504). Agents check it again when the pause ends.",
                        "url": "",
                        "owner": browser_owner,
                        "owner_label": browser_owner_label,
                        "age_label": _format_age(checked_age_sec),
                    }
                )
            elif eff_status == "rate_limited":
                banner_items.append(
                    {
                        "kind": eff_status,
                        "origin": origin,
                        "severity": "info",
                        "badge": auto_retry_tag,
                        "title": f"{label} cooling down (rate limit)",
                        "detail": "Automatic exponential cool-off after HTTP 429; resumes automatically.",
                        "url": "",
                        "owner": browser_owner,
                        "owner_label": browser_owner_label,
                        "age_label": _format_age(checked_age_sec),
                    }
                )
            elif eff_status == "turnstile" and turnstile_hits <= 1:
                banner_items.append(
                    {
                        "kind": eff_status,
                        "origin": origin,
                        "severity": "info",
                        "badge": auto_retry_tag,
                        "title": f"{label} cooling down (security check)",
                        "detail": "Paused after one security check. Agents check it again when the pause ends.",
                        "url": "",
                        "owner": browser_owner,
                        "owner_label": browser_owner_label,
                        "age_label": _format_age(checked_age_sec),
                    }
                )

        def queued_work(row: dict[str, Any]) -> str:
            uses, only = row.get("waiting_targets"), row.get("only_here_targets")
            if not uses:
                return ""
            tail = f", and {only} {'has' if only == 1 else 'have'} no other site" if only else ""
            return f" {uses} queued task{'' if uses == 1 else 's'} can use it{tail}."

        for row in apf.get("signed_out_idle") or []:
            banner_items.append(
                {
                    "kind": "signed_out_idle",
                    "origin": str(row.get("origin") or ""),
                    "severity": "info",
                    "badge": "No action needed",
                    "title": f"{row.get('label') or row.get('origin')} is signed out",
                    "detail": "No queued task uses it.",
                    "url": "",
                    "owner": "",
                    "age_label": f"{row.get('checked_age_hours')}h ago" if row.get("checked_age_hours") is not None else "",
                }
            )
        # Confirmed priority login/block actions -> Top Action Banner
        for row in apf.get("action_required") or []:
            orig = str(row.get("origin") or "")
            row_st = str(row.get("status") or "auth_expired")
            owner_fam, owner_lbl = row["browser"], row["browser_label"]
            if row_st == "blocked":
                title_s = f"{row.get('label') or orig} access blocked"
                detail_s = f"Check access state in {owner_lbl}; other lanes continue automatically."
            else:
                title_s = f"{row.get('label') or orig} sign-in needed"
                detail_s = f"Sign in with {owner_lbl}.{queued_work(row)} Other lanes continue running automatically."
            banner_items.append(
                {
                    "kind": row_st,
                    "origin": orig,
                    "severity": "action",
                    "title": title_s,
                    "detail": detail_s,
                    "url": str(row.get("login_url") or ""),
                    "owner": owner_fam,
                    "owner_label": owner_lbl,
                    "age_label": f"{row.get('checked_age_hours')}h ago" if row.get("checked_age_hours") is not None else "",
                }
            )
        verify_live_rows = apf.get("verify_live") or []
        auth_verify_rows = [r for r in verify_live_rows if str(r.get("status") or "") in {"auth_expired", "auth_recheck"}]
        for row in auth_verify_rows:
            orig = str(row.get("origin") or "")
            owner_fam, owner_lbl = row["browser"], row["browser_label"]
            if str(row.get("status") or "") == "auth_recheck" and row.get("user_signed_in_utc"):
                banner_items.append(
                    {
                        "kind": "signin_reported",
                        "origin": orig,
                        "severity": "info",
                        "badge": "Sign-in reported",
                        "title": f"{row.get('label') or orig}: Sign-in reported — verifying live on next wave",
                        "detail": f"Reported in {owner_lbl}. Agents check it at the start of the next wave.",
                        "url": "",
                        "owner": owner_fam,
                        "owner_label": owner_lbl,
                        "age_label": f"{row.get('checked_age_hours')}h ago" if row.get("checked_age_hours") is not None else "",
                    }
                )
                continue
            confirmed = str(row.get("status") or "") == "auth_expired"
            banner_items.append(
                {
                    "kind": "auth_recheck",
                    "origin": orig,
                    "severity": "action",
                    "title": f"{row.get('label') or orig} sign-in {'needed' if confirmed else 'unverified'}",
                    "detail": f"Signed out when checked {row.get('checked_age_hours')}h ago. Sign in with {owner_lbl}.{queued_work(row)}",
                    "url": str(row.get("login_url") or ""),
                    "owner": owner_fam,
                    "owner_label": owner_lbl,
                    "age_label": f"{row.get('checked_age_hours')}h ago" if row.get("checked_age_hours") is not None else "",
                }
            )
        # Stale-TTL portals whose last known status is still "ok" are an
        # agent-internal 1-probe preflight reminder, not a user-facing warning
        # or sign-in failure; keep them in the portals table without raising a
        # top-level Warning banner or a misleading "Open at ..." login button.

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
            for _uid, ldata in sorted(leases_map.items(), key=lambda kv: str(kv[1].get("leased_utc") or kv[1].get("ts_utc") or ""), reverse=True):
                l_start = _parse_iso(ldata.get("leased_utc") or ldata.get("ts_utc"))
                l_exp = _parse_iso(ldata.get("expires_utc"))
                active_leases_out.append(
                    {
                        "service": ops_status_viz.normalize_service(ldata.get("service")),
                        "run_id": str(ldata.get("run_id") or ""),
                        "person_id": str(ldata.get("person_id") or ""),
                        "archival_id": str(ldata.get("archival_id") or ""),
                        "band": str(ldata.get("band") or ""),
                        "leased_utc": l_start.isoformat(timespec="seconds") if l_start else None,
                        "expires_utc": l_exp.isoformat(timespec="seconds") if l_exp else None,
                        "age_minutes": round(max(0.0, (now_dt - l_start).total_seconds()) / 60.0, 1) if l_start else None,
                        "expires_in_minutes": round(max(0.0, (l_exp - now_dt).total_seconds()) / 60.0, 1) if l_exp else None,
                        "label": "Assigned (live step unknown)",
                    }
                )

        def _belongs_to_run(tag: str) -> bool:
            if not active_run_id:
                return True
            t = (tag or "").strip().lower()
            rid = active_run_id.strip().lower()
            return bool(t and (t == rid or t.startswith(rid) or rid in t))

        # Check sleep guard early so active awake_guard protects against false "completed" banners
        sg_status = session_guard.awake_status(
            state_dir=self.archive_root / ".cache/session-guard", now=now_dt, prune=False
        )
        sg_run_id = str(sg_status.get("run_id") or "").strip()
        sg_active_for_run = bool(
            sg_status.get("active")
            and (not active_run_id or not sg_run_id or _belongs_to_run(sg_run_id))
        )

        matching_active_portal = any(
            p["active_session"] is not None and _belongs_to_run(p["active_session"].get("owner", ""))
            for p in portals_out
        )
        matching_leases = [l for l in active_leases_out if _belongs_to_run(l.get("run_id", ""))]
        run_active = (
            any_active_portal
            or bool(active_leases_out)
            or sg_active_for_run
            or (
                phase not in {"completed", "idle"}
                and (
                    matching_active_portal
                    or bool(matching_leases)
                    or (hb_age_min is not None and hb_age_min < 60.0)
                )
            )
        )
        run_finished = bool(
            not run_active
            and phase in {"completed", "idle"}
            and not any_active_portal
            and not active_leases_out
            and not sg_active_for_run
        )

        # Multi-signal liveness: newest observed timestamp across coordinator, active portal sessions, and active leases
        activity_signals: list[tuple[datetime, str]] = []
        if hb_dt is not None:
            activity_signals.append((hb_dt, "coordinator heartbeat"))
        for p in portals_out:
            s_act = p.get("active_session")
            if isinstance(s_act, dict):
                s_dt = _parse_iso(s_act.get("started_utc"))
                if s_dt is not None:
                    activity_signals.append((s_dt, f"{p['label']} session"))
        for l_row in active_leases_out:
            l_dt = _parse_iso(l_row.get("leased_utc"))
            if l_dt is not None:
                activity_signals.append((l_dt, f"{l_row['service']} lease"))
        if active_run_id:
            active_notes_preview = _parse_run_notes(self.archive_root / ".cache/run-notes" / f"{_safe_run_id(active_run_id)}.jsonl")
            for n_row in active_notes_preview:
                n_dt = _parse_iso(n_row.get("ts_utc"))
                if n_dt is not None:
                    activity_signals.append((n_dt, "discovery note"))

        last_act_dt: datetime | None = None
        last_act_src: str | None = None
        if activity_signals:
            last_act_dt, last_act_src = max(activity_signals, key=lambda x: x[0])
        last_act_age_min = round(max(0.0, (now_dt - last_act_dt).total_seconds()) / 60.0, 1) if last_act_dt else None

        hb_stale = bool(
            run_active
            and hb_age_min is not None
            and hb_age_min >= STALE_HEARTBEAT_MINUTES
            and (last_act_age_min is None or last_act_age_min >= STALE_HEARTBEAT_MINUTES)
        )
        if hb_stale:
            banner_items.append(
                {
                    "kind": "stale_heartbeat",
                    "severity": "warning",
                    "title": f"No recent activity ({int(round(last_act_age_min or hb_age_min or 0))}m)",
                    "detail": "Neither coordinator nor portal sessions reported recently; verify active workers.",
                    "url": "",
                    "owner": "",
                    "age_label": f"{int(round(last_act_age_min or hb_age_min or 0))}m",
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
        rem_min = round((planned_dt - now_dt).total_seconds() / 60.0, 1) if planned_dt else None
        elapsed_min = round(max(0.0, (now_dt - started_dt).total_seconds()) / 60.0, 1) if started_dt else None
        host_local_now = now_dt.astimezone()
        host_tz_name = host_local_now.tzname() or host_local_now.strftime("%z") or "local"
        host_off_raw = host_local_now.strftime("%z")
        host_utc_offset = f"{host_off_raw[:3]}:{host_off_raw[3:]}" if len(host_off_raw) == 5 else (host_off_raw or "+00:00")
        planned_local_dt = planned_dt.astimezone(host_local_now.tzinfo) if planned_dt else None
        planned_end_local_label = _format_local_clock_label(planned_local_dt) if planned_local_dt else None
        if run_active and rem_min is not None and rem_min < 0 and phase not in {"closeout", "completed", "idle"}:
            over_m = int(round(abs(rem_min)))
            banner_items.append(
                {
                    "kind": "past_planned_end",
                    "severity": "warning",
                    "title": f"Past planned stop time ({planned_end_local_label or timed_end_utc})",
                    "detail": f"Run is {over_m}m past its target stop time in host local timezone ({host_tz_name}); wrap up active waves and close out.",
                    "url": "",
                    "owner": "",
                    "age_label": f"{over_m}m",
                }
            )

        # Baseline deltas (separate bio_portraits vs total_portraits_inventory)
        live_counts = self._get_live_counts()
        tot_port_delta = (
            (live_counts.get("portraits_count", 0) - int(base_data.get("portraits_count", 0)))
            if (base_data and "portraits_count" in live_counts)
            else None
        )
        deltas_out = {
            "available": bool(base_data),
            "people_delta": (live_counts.get("people_count", 0) - int(base_data.get("people_count", 0))) if (base_data and "people_count" in live_counts) else None,
            "bio_ancestors_delta": None,
            "ceilings_delta": (live_counts.get("ceilings_count", 0) - int(base_data.get("ceilings_count", 0))) if (base_data and "ceilings_count" in live_counts) else None,
            "originals_delta": (live_counts.get("evidence_files", 0) - int(base_data.get("evidence_files", 0))) if (base_data and "evidence_files" in live_counts) else None,
            "portraits_delta": tot_port_delta,
            "total_portraits_delta": tot_port_delta,
            "bio_portraits_delta": None,
            "sources_delta": None,
        }

        queue_out, queue_src = self._get_queue(now_ts)
        q_act = queue_out.get("unintegrated_actionable")
        q_sing = queue_out.get("singletons")
        queue_out["actionable_limit"] = 20
        queue_out["singleton_limit"] = 8
        queue_out["over_backpressure"] = bool(q_act is not None and q_act >= 20)
        queue_out["singletons_ready_to_drain"] = bool(q_sing is not None and q_sing >= 8)
        sources_meta.append(queue_src)
        vel_out = self._get_velocity()

        # 5. Cached power, downtime, and cached providers (sleep guard already read above)
        pwr = self._get_power(now_ts)
        batt_pct = pwr.get("battery_pct")
        sg_battery_risk = bool(run_active and pwr.get("on_ac") is False and sg_status.get("active"))
        if pwr.get("warning") and isinstance(batt_pct, (int, float)) and batt_pct <= 25:
            banner_items.append(
                {
                    "kind": "battery_warning",
                    "severity": "warning",
                    "title": f"Low battery ({int(batt_pct)}%)",
                    "detail": str(pwr["warning"]),
                    "url": "",
                    "owner": "",
                    "age_label": "now",
                }
            )
        elif sg_battery_risk and isinstance(batt_pct, (int, float)) and batt_pct <= 25:
            pct_s = f" ({int(batt_pct)}%)" if isinstance(batt_pct, (int, float)) else ""
            banner_items.append(
                {
                    "kind": "battery_sleep_risk",
                    "severity": "warning",
                    "title": f"Active run on battery{pct_s} — sleep guard limited to AC",
                    "detail": "macOS caffeinate only prevents idle system sleep on AC power; plug in to prevent pauses.",
                    "url": "",
                    "owner": "",
                    "age_label": "now",
                }
            )
        dt_7d = session_guard.downtime_summary(days=7.0, state_dir=self.archive_root / ".cache/session-guard", now=now_dt)

        providers_out: list[dict[str, Any]] = []
        burn_5h = self._get_recent_burn_5h(now_ts)
        sb_eval = self._get_provider_budgets(now_ts)
        for pname in ("gemini", "claude", "codex"):
            pinfo = sb_eval.get(pname) or {}
            b = burn_5h.get(pname) or {}
            used_val = pinfo.get("used_percent")
            win_min = pinfo.get("window_minutes") or (pinfo.get("snapshot") or {}).get("window_minutes")
            if win_min and float(win_min) >= 7200:
                win_lbl = "7-day"
            elif win_min and float(win_min) <= 360:
                win_lbl = "5-hour"
            elif pname == "codex":
                win_lbl = "7-day"
            else:
                win_lbl = "metered" if used_val is not None else "unmetered"
            providers_out.append(
                {
                    "name": pname,
                    "status": str(pinfo.get("status") or "unknown"),
                    "metered": used_val is not None,
                    "used_pct": used_val,
                    "window_label": win_lbl,
                    "soft_cap_pct": 80,
                    "hard_cap_pct": 90,
                    "pace_delta_pct": pinfo.get("pace_delta_pct"),
                    "resets_at": pinfo.get("resets_at_utc") or pinfo.get("resets_at"),
                    "turns_5h": b.get("turns_5h"),
                    "fresh_in_5h": b.get("fresh_in_5h"),
                    "output_5h": b.get("output_5h"),
                    "unsplit_5h": b.get("unsplit_5h"),
                }
            )

        # 6. Run results, live notes, and concluded closeout summary (mtime-cached directory index)
        summary_paths, available_runs = self._get_summary_index()

        requested_run = (selected_run or "").strip()
        if requested_run:
            norm_req = _safe_run_id(requested_run)
            if norm_req in summary_paths:
                eff_selected = norm_req
                if not any(r["run_id"] == norm_req for r in available_runs):
                    sf = summary_paths[norm_req]
                    sdata, _ = _read_json_safe(sf)
                    ver = (sdata or {}).get("verdict") or {}
                    cur_s = (sdata or {}).get("current") or {}
                    available_runs.append(
                        {
                            "run_id": norm_req,
                            "ts_utc": cur_s.get("captured_utc") or datetime.fromtimestamp(sf.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
                            "grade": str(ver.get("grade") or ""),
                            "verdict_label": str(ver.get("tier") or ""),
                            "has_summary": True,
                        }
                    )
            elif active_run_id and norm_req == _safe_run_id(active_run_id):
                eff_selected = norm_req
            else:
                raise KeyError(f"Unknown run_id: {requested_run}")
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
            _summarize_archived_report(eff_selected, summary_paths[eff_selected], configured_perspectives)
            if eff_selected in summary_paths
            else None
        )
        # Keep banner & run-stage bound to active/latest run — never let `?run=` history browsing overwrite them
        latest_run_id = _safe_run_id(active_run_id) if active_run_id else (available_runs[0]["run_id"] if available_runs else "")
        latest_summary = (
            selected_summary
            if (eff_selected == latest_run_id)
            else (
                _summarize_archived_report(latest_run_id, summary_paths[latest_run_id], configured_perspectives)
                if latest_run_id in summary_paths
                else None
            )
        )
        if latest_summary and latest_run_id == _safe_run_id(active_run_id):
            hm = latest_summary.get("headline_metrics") or {}
            if phase in {"completed", "closeout"} and not run_active:
                if latest_summary.get("elapsed_hours") is not None:
                    elapsed_min = round(float(latest_summary["elapsed_hours"]) * 60.0, 1)
                if timed_wave is None and latest_summary.get("waves") is not None:
                    timed_wave = latest_summary["waves"]
                deltas_out = {
                    "available": True,
                    "people_delta": hm.get("total_delta"),
                    "bio_ancestors_delta": hm.get("bio_delta"),
                    "ceilings_delta": hm.get("ceilings_delta"),
                    "originals_delta": hm.get("evidence_delta"),
                    "portraits_delta": hm.get("portraits_delta"),
                    "bio_portraits_delta": hm.get("portraits_delta"),
                    "total_portraits_delta": tot_port_delta,
                    "sources_delta": None,
                }
            else:
                if deltas_out["bio_ancestors_delta"] is None and hm.get("bio_delta") is not None:
                    deltas_out["bio_ancestors_delta"] = hm["bio_delta"]
                if deltas_out["bio_portraits_delta"] is None and hm.get("portraits_delta") is not None:
                    deltas_out["bio_portraits_delta"] = hm["portraits_delta"]

        live_notes = (
            _parse_run_notes(self.archive_root / ".cache/run-notes" / f"{eff_selected}.jsonl")
            if eff_selected
            else []
        )

        # Due rechecks are work for the agents. They become a warning only when a live run skips one.
        try:
            due_rows = portal_status.due_rechecks(ps_path, now=now_dt)
        except Exception as exc:
            due_rows = []
            sources_meta.append({"name": "site rechecks", "age_label": "now", "ok": False, "cached": False, "error": str(exc)[:120]})
        for row in due_rows:
            if row["kind"] == "auth_recheck":
                continue  # already listed above as a sign-in item
            skipped = bool(row["held"] and run_active)
            if row["put_off_until_utc"]:
                detail_s = f"Agents put this off: {row['put_off_reason']}"
            elif skipped:
                detail_s = f"Due {_format_age(row['overdue_minutes'] * 60)}. Browser work is held until an agent loads it once."
            else:
                detail_s = "The next wave loads it once before other browser work."
            banner_items.append(
                {
                    "kind": row["kind"],
                    "origin": row["origin"],
                    "severity": "warning" if skipped else "info",
                    "badge": "No action needed",
                    "title": f"{row['label']} recheck {'overdue' if skipped else 'due'}",
                    "detail": detail_s,
                    "url": "",
                    "owner": "",
                    "age_label": _format_age(row["overdue_minutes"] * 60),
                }
            )

        # Surface any failed sources as a warning so the banner never claims "all clear" over broken reads
        failed_sources = [s["name"] for s in sources_meta if not s.get("ok")]
        if failed_sources and not any(i["kind"] == "portal_data_error" for i in banner_items):
            banner_items.append(
                {
                    "kind": "source_error",
                    "severity": "warning",
                    "title": f"Data source read error ({len(failed_sources)})",
                    "detail": f"Could not read: {', '.join(failed_sources)}.",
                    "url": "",
                    "owner": "",
                    "age_label": "now",
                }
            )

        # Finalize top banner verdict
        action_items = [i for i in banner_items if i["severity"] == "action"]
        warn_items = [i for i in banner_items if i["severity"] == "warning"]
        if action_items:
            banner_state = "action_needed"
            if len(action_items) == 1:
                banner_headline = action_items[0]["title"]
            else:
                kinds = {i["kind"] for i in action_items}
                if kinds <= {"auth_expired", "auth_recheck", "blocked"}:
                    banner_headline = f"{len(action_items)} portal items need attention"
                else:
                    banner_headline = f"{len(action_items)} items need your attention"
            banner_subline = "All other portals and open-archive workers keep running automatically."
        elif warn_items:
            banner_state = "warning"
            warn_cnt = len(warn_items)
            banner_headline = f"{warn_cnt} non-blocking warning{'s' if warn_cnt != 1 else ''}"
            banner_subline = "Active research continues; review the notice below when convenient."
        else:
            banner_state = "all_clear"
            banner_headline = "Nothing needed — all clear"
            if run_active:
                banner_subline = "Priority portals are healthy or in automatic cooldown; active run is moving."
            elif latest_summary:
                v_grade = latest_summary.get("verdict_grade") or ""
                v_lbl = latest_summary.get("verdict_label") or "completed"
                v_tag = f"({v_lbl} {v_grade})".strip() if (v_lbl or v_grade) else ""
                banner_subline = f"Latest run {latest_run_id} finished {v_tag}; full results are below."
            else:
                banner_subline = "Priority portals are healthy or in automatic cooldown."

        viz_ver = ops_status_viz.compute_viz_version(self.archive_root, self._readonly_blackboard_candidates())
        fleet_out = ops_status_fleet.collect_live_fleet(
            self.archive_root,
            now_dt=now_dt,
            arch_cfg=arch_cfg,
            portals_out=portals_out,
            active_leases_out=active_leases_out,
            active_run_id=active_run_id,
            resolver=self._person_resolver,
            live_procs=self._get_live_processes(now_ts),
        )

        return {
            "generated_utc": now_dt.isoformat(timespec="seconds"),
            "viz_version": viz_ver,
            "archive_title": arch_title,
            "fleet": fleet_out,
            "rolling_v2": self._get_rolling_v2(now_ts),
            "banner": {
                "state": banner_state,
                "headline": banner_headline,
                "subline": banner_subline,
                "items": banner_items,
            },
            "run": {
                "run_id": active_run_id or None,
                "active": run_active,
                "finished": run_finished,
                "wave": timed_wave,
                "phase": phase,
                "started_utc": started_dt.isoformat(timespec="seconds") if started_dt else None,
                "elapsed_minutes": elapsed_min,
                "heartbeat_utc": hb_dt.isoformat(timespec="seconds") if hb_dt else None,
                "heartbeat_age_minutes": hb_age_min,
                "heartbeat_stale": hb_stale,
                "last_activity_utc": last_act_dt.isoformat(timespec="seconds") if last_act_dt else None,
                "last_activity_age_minutes": last_act_age_min,
                "last_activity_source": last_act_src,
                "heartbeat_note": hb.get("note"),
                "next_step": hb.get("next_step"),
                "waiting_on_user": hb.get("waiting_on_user"),
                "clock_mode": "timed" if timed_end_utc else "open_ended",
                "host_tz_name": host_tz_name,
                "host_utc_offset": host_utc_offset,
                "planned_end_utc": timed_end_utc,
                "planned_end_local": planned_local_dt.isoformat(timespec="seconds") if planned_local_dt else None,
                "planned_end_local_label": planned_end_local_label,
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
                    "battery_risk": sg_battery_risk,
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


def collect_viz(
    archive_root: Path | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    return OpsStatusCollector(archive_root).collect_viz(now=now)


def collect_results(
    archive_root: Path | None = None,
    *,
    run_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    return OpsStatusCollector(archive_root).collect_results(run_id=run_id, now=now)


def render_html() -> str:
    from genealogy_harness.engine import ops_status_ui

    return ops_status_ui.STATUS_PAGE_HTML


def _allowed_host_headers(host: str, port: int) -> set[str]:
    norm_host = (host or DEFAULT_HOST).strip().lower()
    allowed: set[str] = set()
    if norm_host in LOOPBACK_HOSTS:
        for h in ("127.0.0.1", "localhost", "[::1]"):
            allowed.add(f"{h}:{port}")
            if port == 80:
                allowed.add(h)
    else:
        allowed.add(f"{norm_host}:{port}")
        if port == 80:
            allowed.add(norm_host)
    return allowed


def make_server(
    archive_root: Path | None = None,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    allow_remote: bool = False,
    auth_token: str = "",
) -> ThreadingHTTPServer:
    norm_host = (host or DEFAULT_HOST).strip().lower()
    eff_token = (auth_token or os.environ.get("OPS_STATUS_AUTH_TOKEN") or "").strip()
    if norm_host not in LOOPBACK_HOSTS:
        if not allow_remote or not eff_token:
            raise ValueError(
                "Non-loopback host binding requires --allow-remote AND a non-empty --auth-token "
                "(or OPS_STATUS_AUTH_TOKEN) to protect private archive telemetry."
            )

    collector = OpsStatusCollector(archive_root)
    server_holder: list[ThreadingHTTPServer] = []

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_bytes(self, body: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _check_access(self) -> bool:
            bound_port = server_holder[0].server_address[1] if server_holder else int(port)
            allowed = _allowed_host_headers(norm_host, bound_port)
            req_host = (self.headers.get("Host") or "").strip().lower()
            if req_host not in allowed:
                self._send_bytes(b'{"error":"forbidden_host"}', "application/json; charset=utf-8", status=HTTPStatus.FORBIDDEN)
                return False
            if eff_token:
                auth_hdr = (self.headers.get("Authorization") or "").strip()
                if auth_hdr != f"Bearer {eff_token}":
                    self._send_bytes(b'{"error":"unauthorized"}', "application/json; charset=utf-8", status=HTTPStatus.UNAUTHORIZED)
                    return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            try:
                if not self._check_access():
                    return
                parsed = urlparse(self.path)
                route = parsed.path.rstrip("/") or "/"
                if route in {"/", "/results"}:
                    self._send_bytes(render_html().encode("utf-8"), "text/html; charset=utf-8")
                    return
                if route in {"/api/results.json", "/api/results"}:
                    qs = parse_qs(parsed.query)
                    sel = (qs.get("run") or [""])[0].strip() or None
                    payload = collector.collect_results(run_id=sel)
                    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
                    self._send_bytes(raw, "application/json; charset=utf-8")
                    return
                if route == "/api/status":
                    qs = parse_qs(parsed.query)
                    sel = (qs.get("run") or [""])[0].strip() or None
                    try:
                        payload = collector.collect(selected_run=sel)
                    except KeyError as exc:
                        err = json.dumps({"error": "unknown_run", "detail": str(exc)}).encode("utf-8")
                        self._send_bytes(err, "application/json; charset=utf-8", status=HTTPStatus.NOT_FOUND)
                        return
                    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
                    self._send_bytes(raw, "application/json; charset=utf-8")
                    return
                if route == "/api/viz":
                    payload = collector.collect_viz()
                    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
                    self._send_bytes(raw, "application/json; charset=utf-8")
                    return
                if route == "/health":
                    self._send_bytes(b'{"ok":true}', "application/json; charset=utf-8")
                    return
                self._send_bytes(b'{"error":"not_found"}', "application/json; charset=utf-8", status=HTTPStatus.NOT_FOUND)
            except Exception as exc:
                err = json.dumps({"error": "internal_error", "detail": str(exc)[:160]}).encode("utf-8")
                self._send_bytes(err, "application/json; charset=utf-8", status=HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self) -> None:  # noqa: N802
            try:
                if not self._check_access():
                    return
                client_ip = (self.client_address[0] if self.client_address else "").strip().lower()
                if client_ip not in LOOPBACK_HOSTS and not client_ip.startswith("::ffff:127."):
                    self._send_bytes(b'{"error":"loopback_only"}', "application/json; charset=utf-8", status=HTTPStatus.FORBIDDEN)
                    return
                parsed = urlparse(self.path)
                route = parsed.path.rstrip("/") or "/"
                if route != "/api/portal/ack-signin":
                    self._send_bytes(b'{"error":"not_found"}', "application/json; charset=utf-8", status=HTTPStatus.NOT_FOUND)
                    return
                origin_hdr = (self.headers.get("Origin") or "").strip()
                if origin_hdr:
                    oh = urlparse(origin_hdr)
                    bound_port = server_holder[0].server_address[1] if server_holder else int(port)
                    allowed_hosts = _allowed_host_headers(norm_host, bound_port)
                    if (oh.netloc or "").strip().lower() not in allowed_hosts:
                        self._send_bytes(b'{"error":"cross_origin_forbidden"}', "application/json; charset=utf-8", status=HTTPStatus.FORBIDDEN)
                        return
                length = int(self.headers.get("Content-Length") or "0")
                if length <= 0 or length > 4096:
                    self._send_bytes(b'{"error":"invalid_body"}', "application/json; charset=utf-8", status=HTTPStatus.BAD_REQUEST)
                    return
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                body = body if isinstance(body, dict) else {}
                raw_origin = str(body.get("origin") or "").strip()
                canon = portal_status.normalize_origin(raw_origin)
                local_cfg = _load_local_portals(collector.archive_root)
                allowed_origins = {o for o, _lbl, _url in portal_status.sign_in_portals(local_cfg)}
                if not canon or canon not in allowed_origins:
                    self._send_bytes(b'{"error":"invalid_origin"}', "application/json; charset=utf-8", status=HTTPStatus.BAD_REQUEST)
                    return
                ps_path = collector.archive_root / "project/portal-status.json"
                res = portal_status.ack_signin(canon, browser=str(body.get("browser") or ""), path=ps_path)
                raw = json.dumps({"ok": True, **res}, ensure_ascii=False).encode("utf-8")
                self._send_bytes(raw, "application/json; charset=utf-8")
            except ValueError:
                self._send_bytes(b'{"error":"invalid_json"}', "application/json; charset=utf-8", status=HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                err = json.dumps({"error": "internal_error", "detail": str(exc)[:160]}).encode("utf-8")
                self._send_bytes(err, "application/json; charset=utf-8", status=HTTPStatus.INTERNAL_SERVER_ERROR)

    import socketserver

    class _FastThreadingHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True

        def server_bind(self) -> None:
            # Skip HTTPServer's socket.getfqdn() reverse-DNS lookup, which can stall 30s+ on macOS loopback.
            socketserver.TCPServer.server_bind(self)
            bound_host, bound_port = self.server_address[:2]
            self.server_name = str(bound_host)
            self.server_port = int(bound_port)

    srv = _FastThreadingHTTPServer((host, int(port)), _Handler)
    server_holder.append(srv)
    return srv


def _health_ok(host: str, port: int, timeout: float = 0.75) -> bool:
    import http.client
    conn: http.client.HTTPConnection | None = None
    try:
        conn = http.client.HTTPConnection(host, int(port), timeout=timeout)
        conn.request("GET", "/health", headers={"Host": f"{host}:{int(port)}"})
        resp = conn.getresponse()
        body = resp.read()
        if resp.status != 200:
            return False
        data = json.loads(body.decode("utf-8"))
        return bool(isinstance(data, dict) and data.get("ok"))
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def ensure_server(
    archive_root: Path | None = None,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    wait_seconds: float = 3.0,
) -> dict[str, Any]:
    """Ensure a local read-only Operations Status Page is running on `host:port` (idempotent)."""
    norm_host = (host or DEFAULT_HOST).strip().lower()
    if norm_host not in LOOPBACK_HOSTS:
        raise ValueError("ensure_server only supports loopback hosts (127.0.0.1, localhost, ::1)")
    root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
    url = f"http://{norm_host}:{int(port)}/"
    state_file = root / SERVER_STATE_REL
    state_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file = state_file.parent / ".server.lock"

    with _exclusive_lock(lock_file):
        if _health_ok(norm_host, int(port)):
            prev, _ = _read_json_safe(state_file)
            return {
                "ok": True,
                "already_running": True,
                "url": url,
                "pid": (prev or {}).get("pid"),
                "host": norm_host,
                "port": int(port),
            }
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "genealogy_harness.engine.ops_status",
                "serve",
                "--host",
                norm_host,
                "--port",
                str(int(port)),
                "--root",
                str(root),
            ],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def _write_server_state() -> None:
            ident = session_guard._process_identity(proc.pid)
            rec = {
                "pid": proc.pid,
                "lstart": ident[0] if ident else "",
                "comm": ident[1] if ident else "",
                "host": norm_host,
                "port": int(port),
                "url": url,
                "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            tmp = state_file.parent / f".{state_file.name}.{uuid4().hex}.tmp"
            try:
                tmp.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
                os.replace(tmp, state_file)
            finally:
                tmp.unlink(missing_ok=True)

        _write_server_state()

    deadline = time.monotonic() + max(0.5, float(wait_seconds))
    while time.monotonic() < deadline:
        if _health_ok(norm_host, int(port), timeout=0.5):
            # Re-capture settled (lstart, comm) after exec completes so stop_server always matches.
            with _exclusive_lock(lock_file):
                _write_server_state()
            return {
                "ok": True,
                "already_running": False,
                "url": url,
                "pid": proc.pid,
                "host": norm_host,
                "port": int(port),
            }
        time.sleep(0.1)
    return {
        "ok": False,
        "already_running": False,
        "url": url,
        "pid": proc.pid,
        "host": norm_host,
        "port": int(port),
        "error": "health_timeout",
    }


def stop_server(archive_root: Path | None = None) -> dict[str, Any]:
    """Stop a background server launched by `ensure_server`, verifying PID identity before signaling."""
    root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
    state_file = root / SERVER_STATE_REL
    state_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file = state_file.parent / ".server.lock"
    with _exclusive_lock(lock_file):
        raw, _ = _read_json_safe(state_file)
        raw = raw or {}
        pid = int(raw.get("pid") or 0)
        terminated = False
        if pid > 0:
            ident = session_guard._process_identity(pid)
            rec_lstart = str(raw.get("lstart") or "").strip()
            rec_comm = str(raw.get("comm") or "").strip().lower()
            rec_host = str(raw.get("host") or DEFAULT_HOST).strip().lower()
            rec_port = int(raw.get("port") or 0)
            posix_ok = (
                ident is not None
                and (not rec_lstart or ident[0] == rec_lstart)
                and (not rec_comm or ident[1] == rec_comm)
            )
            # On Windows (where POSIX `ps` is unavailable so _process_identity returns None),
            # confirm the recorded loopback health endpoint is still serving before terminating.
            win_ok = (
                os.name == "nt"
                and ident is None
                and not rec_lstart
                and not rec_comm
                and rec_port > 0
                and _health_ok(rec_host, rec_port, timeout=0.5)
            )
            if posix_ok or win_ok:
                try:
                    os.kill(pid, signal.SIGTERM)
                    terminated = True
                except OSError:
                    terminated = False
        state_file.unlink(missing_ok=True)
        return {"stopped": bool(raw), "terminated_pid": pid if terminated else None}


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv:
        raw_argv = ["snapshot"]

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sv = sub.add_parser("serve", help="Run the local read-only Operations Status Page on 127.0.0.1")
    sv.add_argument("--host", default=DEFAULT_HOST)
    sv.add_argument("--port", type=int, default=DEFAULT_PORT)
    sv.add_argument("--allow-remote", action="store_true", help="Permit binding to a non-loopback host (requires --auth-token)")
    sv.add_argument("--auth-token", default="", help="Bearer token required when binding non-loopback")
    sv.add_argument("--root", type=Path, default=None)

    en = sub.add_parser("ensure", help="Idempotently start the local status server in the background and print its URL")
    en.add_argument("--host", default=DEFAULT_HOST)
    en.add_argument("--port", type=int, default=DEFAULT_PORT)
    en.add_argument("--root", type=Path, default=None)
    en.add_argument("--json", action="store_true")

    sp = sub.add_parser("stop", help="Stop a background Operations Status Page started by `ensure`")
    sp.add_argument("--root", type=Path, default=None)
    sp.add_argument("--json", action="store_true")

    sn = sub.add_parser("snapshot", help="Print a one-shot status summary or JSON snapshot")
    sn.add_argument("--run-id", default=None)
    sn.add_argument("--root", type=Path, default=None)
    sn.add_argument("--json", action="store_true")

    hb = sub.add_parser("heartbeat", help="Atomically update `.cache/run-status.json` coordinator heartbeat")
    hb.add_argument("--run-id", default=None)
    hb.add_argument("--phase", choices=sorted(VALID_PHASES), default=None)
    hb.add_argument("--wave", type=int, default=None)
    hb.add_argument("--planned-end", default=None)
    hb.add_argument(
        "--until-local",
        default=None,
        help="Resolve a wall-clock stop time (e.g. '17:00', '5:00 PM', 'tomorrow 8am') strictly in the host OS local timezone.",
    )
    hb.add_argument("--closeout-lead-minutes", type=int, default=20)
    hb.add_argument("--waiting", default=None)
    hb.add_argument("--clear-waiting", action="store_true")
    hb.add_argument("--next-step", default=None)
    hb.add_argument("--note", default=None)
    hb.add_argument("--updated-by", default="cli")
    hb.add_argument("--root", type=Path, default=None)
    hb.add_argument("--json", action="store_true")

    ls = sub.add_parser("local-stop", help="Resolve a wall-clock stop time strictly against the host Mac/OS local timezone")
    ls.add_argument("spec", help="Local wall-clock time such as '5:00 PM', '17:00', or 'tomorrow 8am'")
    ls.add_argument("--closeout-lead-minutes", type=int, default=20)
    ls.add_argument("--json", action="store_true")

    wk = sub.add_parser("worker", help="Register, update, finish, or list live worker threads in `.cache/ops-workers.json`")
    wk.add_argument("action", choices=["start", "update", "end", "list"])
    wk.add_argument("--id", dest="worker_id", default="")
    wk.add_argument("--provider", default="unknown")
    wk.add_argument("--model", default="")
    wk.add_argument("--role", default="")
    wk.add_argument("--plane", type=int, default=None)
    wk.add_argument("--task", default="")
    wk.add_argument("--person-id", default="")
    wk.add_argument("--portal", default="")
    wk.add_argument("--run-id", default="")
    wk.add_argument("--pid", type=int, default=None)
    wk.add_argument("--status", default="done")
    wk.add_argument("--summary", default="")
    wk.add_argument("--ttl-minutes", type=float, default=90.0)
    wk.add_argument("--root", type=Path, default=None)
    wk.add_argument("--json", action="store_true")

    args = parser.parse_args(raw_argv)

    if args.command == "worker":
        if args.action == "list":
            data = ops_status_fleet.read_workers_readonly(args.root)
            print(json.dumps(data, indent=2, ensure_ascii=False))
            return 0
        if args.action == "start":
            rec = register_worker(
                args.worker_id,
                archive_root=args.root,
                provider=args.provider,
                model=args.model,
                role=args.role,
                plane=args.plane,
                task=args.task,
                person_id=args.person_id,
                portal=args.portal,
                run_id=args.run_id,
                pid=args.pid,
                ttl_minutes=args.ttl_minutes,
            )
            print(json.dumps(rec, indent=2, ensure_ascii=False) if args.json else f"Worker started: {rec['worker_id']} ({rec['provider']} P{rec['plane']})")
            return 0
        if args.action == "update":
            rec = update_worker(
                args.worker_id,
                archive_root=args.root,
                task=args.task or None,
                person_id=args.person_id or None,
                portal=args.portal or None,
            )
            print(json.dumps(rec, indent=2, ensure_ascii=False) if args.json else f"Worker updated: {args.worker_id}")
            return 0
        rec = finish_worker(
            args.worker_id,
            archive_root=args.root,
            status=args.status,
            summary=args.summary,
        )
        print(json.dumps(rec, indent=2, ensure_ascii=False) if args.json else f"Worker finished: {args.worker_id} ({args.status})")
        return 0

    if args.command == "local-stop":
        info = resolve_local_stop_time(args.spec, closeout_lead_minutes=args.closeout_lead_minutes)
        if args.json:
            print(json.dumps(info, indent=2, ensure_ascii=False))
        else:
            print(
                f"Host local clock: {info['host_now_local']} ({info['host_tz_name']} {info['host_utc_offset']})\n"
                f"Target stop:      {info['planned_end_local_label']} -> {info['planned_end_utc']} "
                f"(in {info['seconds_until_end']}s; closeout alarm in {info['closeout_alarm_seconds']}s)"
            )
        return 0

    if args.command == "heartbeat":
        resolved_local: dict[str, Any] | None = None
        planned_end_arg = args.planned_end
        if args.until_local:
            resolved_local = resolve_local_stop_time(
                args.until_local,
                closeout_lead_minutes=args.closeout_lead_minutes,
            )
            planned_end_arg = resolved_local["planned_end_utc"]
        state = write_heartbeat(
            archive_root=args.root,
            run_id=args.run_id,
            phase=args.phase,
            wave=args.wave,
            planned_end_utc=planned_end_arg,
            waiting_on_user=args.waiting,
            clear_waiting=args.clear_waiting,
            next_step=args.next_step,
            note=args.note,
            updated_by=args.updated_by,
        )
        if resolved_local is not None:
            state["resolved_local_stop"] = resolved_local
        if args.json:
            print(json.dumps(state, indent=2, ensure_ascii=False))
        else:
            extra = (
                f" stop={resolved_local['planned_end_local_label']} ({resolved_local['planned_end_utc']}, "
                f"alarm={resolved_local['closeout_alarm_seconds']}s)"
                if resolved_local
                else ""
            )
            print(
                f"Heartbeat updated: run={state.get('run_id') or '-'} "
                f"phase={state.get('phase')} wave={state.get('wave')} ts={state.get('heartbeat_utc')}{extra}"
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

    if args.command == "ensure":
        res = ensure_server(args.root, host=args.host, port=args.port)
        if args.json:
            print(json.dumps(res, indent=2))
        elif res.get("ok"):
            tag = "already running" if res.get("already_running") else f"started pid={res.get('pid')}"
            print(f"Operations Status Page ({tag}): {res['url']}")
        else:
            print(f"Operations Status Page failed to start: {res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1

    if args.command == "stop":
        res = stop_server(args.root)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            if res.get("terminated_pid"):
                print(f"Operations Status Page STOPPED (pid={res['terminated_pid']})")
            else:
                print("Operations Status Page STOPPED (no active background server)")
        return 0

    if args.command == "serve":
        srv = make_server(
            args.root,
            host=args.host,
            port=args.port,
            allow_remote=args.allow_remote,
            auth_token=args.auth_token,
        )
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
