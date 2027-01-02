#!/usr/bin/env python3
"""Subscription headroom guard, zero-credit-spillover enforcer, and multi-provider load balancer.

Prevents autonomous/background research waves from exhausting rolling AI subscription
windows to 0% or silently spilling into paid credits. Enforces a hard utilization cap
(default 90%, preserving >=10% interactive reserve), soft-throttles near the ceiling
(default 80%), and dynamically load-balances Plane 2 open-archive capacity across
healthy providers (e.g., shifting primary focus to Gemini when Codex is full/throttled,
or vice versa).

Privacy & safety invariants:
- Never stores or emits provider account IDs, auth tokens, cookies, or prompt text.
- Stores only machine-local, gitignored numeric headroom/cooldown state in
  `<LOCAL_STATE_ROOT>/sub-budget.json`.
- Live Codex probing uses the official read-only `codex app-server` JSON-RPC
  `account/rateLimits/read` method (zero inference tokens, zero credits), falling back
  to `~/.codex/sessions/**/*.jsonl` rate_limits snapshots when offline.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
import hashlib
from datetime import datetime, timedelta, timezone
import json
import os
import re
import glob
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Protocol

try:
    from genealogy_harness.config import resolve_roots
    from genealogy_harness.filelock import exclusive_lock
except Exception:  # pragma: no cover - fallback when run outside installed package
    resolve_roots = None  # type: ignore[assignment]

    @contextmanager
    def exclusive_lock(lock_path: Path, *, blocking: bool = True) -> Iterator[Any]:  # type: ignore[misc]
        raise RuntimeError(f"genealogy_harness.filelock is required to lock {lock_path}")
        yield None  # pragma: no cover

SCHEMA_VERSION = 1
STATE_FILENAME = "sub-budget.json"

DEFAULT_HARD_CAP_PERCENT = 90.0
DEFAULT_THROTTLE_PERCENT = 80.0
DEFAULT_WARM_PERCENT = 60.0
DEFAULT_STALE_TELEMETRY_HOURS = 24.0
# Manual usage readings without a reset time are trusted for this long, then dispatch
# falls back to best effort (react to real quota errors via cooldowns).
DEFAULT_MANUAL_READING_TTL_HOURS = 5.0
DEFAULT_CODEX_SERVICE_TIER = "default"
DEFAULT_CODEX_REASONING_EFFORT = "medium"
DEFAULT_MAX_PER_PROVIDER_WORKERS = 3
DEFAULT_CLAUDE_MAX_WORKERS = 4
DEFAULT_MAX_SOLO_WORKERS_METERED = 3
DEFAULT_MAX_SOLO_WORKERS_UNMETERED = 2
DEFAULT_MAX_SOLO_WORKERS_THROTTLED = 1
DEFAULT_PACE_GUARD_ENABLED = True
DEFAULT_PACE_MARGIN_PERCENT = 12.0
DEFAULT_PACE_MIN_WINDOW_MINUTES = 1440
DEFAULT_PACE_THROTTLED_MAX_WORKERS = 1

KNOWN_PROVIDERS = ("gemini", "codex", "claude")

DEFAULT_PROVIDER_CONFIGS: dict[str, dict[str, Any]] = {
    "gemini": {
        "enabled": True,
        "plane2_role": "primary",
        "capacity_weight": 1.2,
        "max_workers": DEFAULT_MAX_PER_PROVIDER_WORKERS,
        "throttled_max_workers": 2,
        "hard_cap_percent": DEFAULT_HARD_CAP_PERCENT,
        "throttle_percent": DEFAULT_THROTTLE_PERCENT,
        "allow_paid_credits": False,
        "paused": False,
        "runner_hint": "Antigravity subagents (Gemini Helium T2 / flash browsers / flash_lite T1)",
    },
    "codex": {
        "enabled": True,
        "plane2_role": "primary",
        "capacity_weight": 1.3,
        "max_workers": DEFAULT_MAX_PER_PROVIDER_WORKERS,
        "throttled_max_workers": 2,
        "hard_cap_percent": DEFAULT_HARD_CAP_PERCENT,
        "throttle_percent": DEFAULT_THROTTLE_PERCENT,
        "allow_paid_credits": False,
        "paused": False,
        "runner_hint": "tools/codex_wave.py --auto-wave / --verify-dir (service_tier=default, reasoning=medium)",
    },
    "claude": {
        "enabled": True,
        "plane2_role": "overflow",
        "capacity_weight": 1.5,
        "max_workers": DEFAULT_CLAUDE_MAX_WORKERS,
        "allow_high_concurrency": True,
        "throttled_max_workers": 2,
        "hard_cap_percent": DEFAULT_HARD_CAP_PERCENT,
        "throttle_percent": DEFAULT_THROTTLE_PERCENT,
        "allow_paid_credits": False,
        "paused": False,
        "runner_hint": "tools/claude_wave.py --persons <pids> (sonnet/medium workhorse, opus/medium verifier)",
    },
}


class ProviderAdapter(Protocol):
    """Provider-agnostic quota & availability adapter contract."""

    name: str

    def probe(
        self,
        pstate: dict[str, Any],
        *,
        offline: bool,
        now_ts: float,
        stale_hours: float,
        **kwargs: Any,
    ) -> dict[str, Any]: ...


class ManualOrCliAdapter:
    """Generic adapter for providers without a live quota RPC (uses CLI presence + manual seeds)."""

    def __init__(self, name: str, cli_bin: str | None = None) -> None:
        self.name = name
        self.cli_bin = cli_bin

    def probe(
        self,
        pstate: dict[str, Any],
        *,
        offline: bool,
        now_ts: float,
        stale_hours: float,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del offline
        cli_ready = True
        cli_detail = "available"
        avail_override = kwargs.get("cli_available_override")
        if avail_override is not None:
            cli_ready = bool(avail_override)
            cli_detail = "available" if cli_ready else f"{self.name} CLI not found on PATH"
        elif self.cli_bin:
            resolved = shutil.which(self.cli_bin)
            cli_ready = resolved is not None
            cli_detail = f"available ({resolved})" if cli_ready else f"{self.cli_bin} CLI not found on PATH"

        used_pct: float | None = None
        resets_at: float | None = None
        telemetry_source = "policy_default"
        telemetry_stale = False
        reasons: list[str] = []
        m_resets = _parse_iso_ts(pstate.get("manual_resets_at"))
        m_used = _parse_float(pstate.get("manual_used_percent"))
        m_recorded = _parse_iso_ts(pstate.get("manual_recorded_at"))
        if m_used is not None and m_resets is not None and m_resets <= now_ts:
            # Window has reset since the reading: the reading no longer describes current usage.
            m_used = None
            reasons.append(f"{self.name} manual usage reading expired at window reset")
        if m_used is not None and m_resets is None:
            # Without a known reset time, a reading is trusted only for a short window
            # (most rolling quota windows are <= 5h); after that, fall back to best effort.
            ttl_hours = float(kwargs.get("manual_reading_ttl_hours") or DEFAULT_MANUAL_READING_TTL_HOURS)
            if m_recorded is None or (now_ts - m_recorded) > ttl_hours * 3600.0:
                m_used = None
                reasons.append(f"{self.name} manual usage reading older than {ttl_hours:.0f}h (no reset time recorded)")
        if m_used is not None:
            used_pct = m_used
            resets_at = m_resets
            telemetry_source = "manual_state"
        else:
            # No live quota feed and no fresh reading: dispatch best-effort at normal caps and
            # react to real quota/rate-limit errors (`record-limit --cooldown-minutes N`).
            telemetry_source = "unknown_best_effort"
            reasons.append(
                f"no {self.name} usage reading; best-effort dispatch (on a quota error, run "
                f"`sub_budget.py record-limit {self.name} --cooldown-minutes N`)"
            )

        return {
            "cli_ready": cli_ready,
            "cli_detail": cli_detail,
            "used_percent": used_pct,
            "resets_at": resets_at,
            "ordinary_usage_allowed": None,
            "credit_balance": None,
            "credit_spend_detected": False,
            "credit_delta": 0.0,
            "credit_wall": False,
            "telemetry_source": telemetry_source,
            "telemetry_stale": telemetry_stale,
            "snapshot": None,
            "reasons": reasons,
        }


class CodexAppServerAdapter:
    """Adapter for Codex CLI via read-only `codex app-server` JSON-RPC + local rollout fallback."""

    name = "codex"

    def probe(
        self,
        pstate: dict[str, Any],
        *,
        offline: bool,
        now_ts: float,
        stale_hours: float,
        **kwargs: Any,
    ) -> dict[str, Any]:
        codex_bin = str(kwargs.get("codex_bin") or "codex")
        codex_dir = kwargs.get("codex_dir")
        snap_override = kwargs.get("codex_snapshot_override")
        login_override = kwargs.get("codex_logged_in_override")

        if login_override is not None:
            cli_ready, cli_detail = login_override
        else:
            cli_ready, cli_detail = check_codex_cli_login(codex_bin)

        reasons: list[str] = []
        used_pct: float | None = None
        resets_at: float | None = None
        ordinary_allowed: bool | None = None
        credit_balance: float | None = None
        credit_spend_detected = False
        credit_delta = 0.0
        credit_wall = False
        telemetry_source = "policy_default"
        telemetry_stale = False
        snapshot: dict[str, Any] | None = None

        if cli_ready:
            if isinstance(snap_override, dict):
                snapshot = snap_override
                telemetry_source = str(snap_override.get("source") or "override")
            else:
                if not offline:
                    snapshot, probe_msg = probe_codex_app_server(codex_bin=codex_bin, now_ts=now_ts)
                    if snapshot is None:
                        reasons.append(f"live probe unavailable ({probe_msg}); falling back to local sessions")
                if snapshot is None:
                    snapshot, fb_msg = probe_codex_sessions_fallback(codex_dir=codex_dir, now_ts=now_ts)
                    cached_snap = pstate.get("last_snapshot")
                    if snapshot is None and isinstance(cached_snap, dict):
                        snapshot = cached_snap
                        telemetry_source = "cached_state"
                    elif snapshot is None:
                        reasons.append(f"local session fallback unavailable ({fb_msg})")

            if isinstance(snapshot, dict):
                if telemetry_source != "cached_state":
                    telemetry_source = str(snapshot.get("source") or telemetry_source)
                pstate["last_snapshot"] = snapshot
                used_pct = _parse_float(snapshot.get("used_percent"))
                resets_at = _parse_float(snapshot.get("resets_at"))
                ordinary_allowed = snapshot.get("ordinary_usage_allowed")
                credits = snapshot.get("credits") if isinstance(snapshot.get("credits"), dict) else None
                if credits is not None:
                    credit_balance = _parse_float(credits.get("balance"))
                credit_spend_detected, credit_delta = _update_codex_credit_baseline(pstate, snapshot, now_ts=now_ts)

                obs_ts = _parse_float(snapshot.get("observed_ts"))
                if telemetry_source != "codex_app_server" or obs_ts is not None:
                    if snapshot.get("all_windows_expired") or (resets_at is not None and resets_at <= now_ts):
                        telemetry_stale = True
                        reasons.append("previous Codex rate-limit window expired; fresh live probe needed")
                    elif obs_ts is None or obs_ts > now_ts + 60 or (now_ts - obs_ts) > stale_hours * 3600.0:
                        telemetry_stale = True
                        reasons.append(f"Codex rollout telemetry older than {stale_hours:.0f}h")

                if ordinary_allowed is False:
                    credit_wall = True
                    reasons.append("ordinaryUsageAllowed=false (subscription allowance exhausted; further runs bill paid credits)")
                if snapshot.get("spend_control_reached") is True:
                    credit_wall = True
                    reasons.append("spendControlReached=true")
                if snapshot.get("rate_limit_reached_type"):
                    credit_wall = True
                    reasons.append(f"rateLimitReachedType={snapshot['rate_limit_reached_type']}")
                if used_pct is not None and used_pct >= 100.0:
                    credit_wall = True
                    reasons.append(f"window utilization {used_pct:.1f}% >= 100% (credit spillover zone)")
                if credit_spend_detected:
                    credit_wall = True
                    reasons.append(f"paid credit balance dropped by {credit_delta:.2f} in current window")
            else:
                telemetry_stale = True
                reasons.append("no Codex rate-limit telemetry available")

        return {
            "cli_ready": cli_ready,
            "cli_detail": cli_detail,
            "used_percent": used_pct,
            "resets_at": resets_at,
            "ordinary_usage_allowed": ordinary_allowed,
            "credit_balance": credit_balance,
            "credit_spend_detected": credit_spend_detected,
            "credit_delta": credit_delta,
            "credit_wall": credit_wall,
            "telemetry_source": telemetry_source,
            "telemetry_stale": telemetry_stale,
            "snapshot": snapshot,
            "reasons": reasons,
        }


class OpencodeCliAdapter(ManualOrCliAdapter):
    """Adapter for OpenCode CLI (checks OPENCODE_BIN, PATH, and Desktop CLI install)."""

    def __init__(self) -> None:
        super().__init__("opencode", cli_bin="opencode")

    @staticmethod
    def _find_opencode_bin() -> str | None:
        env_bin = os.environ.get("OPENCODE_BIN", "").strip()
        if env_bin and Path(env_bin).is_file():
            return env_bin
        for name in ("opencode", "opencode-cli"):
            found = shutil.which(name)
            if found:
                return found
        desktop_glob = str(
            Path.home()
            / "Library/Application Support/ai.opencode.desktop/cli/*/opencode-cli"
        )
        for match in sorted(glob.glob(desktop_glob), reverse=True):
            if Path(match).is_file() and os.access(match, os.X_OK):
                return match
        return None

    def probe(
        self,
        pstate: dict[str, Any],
        *,
        offline: bool,
        now_ts: float,
        stale_hours: float,
        **kwargs: Any,
    ) -> dict[str, Any]:
        avail_override = kwargs.get("cli_available_override")
        if avail_override is None:
            resolved = self._find_opencode_bin()
            kwargs = {**kwargs, "cli_available_override": resolved is not None}
            res = super().probe(pstate, offline=offline, now_ts=now_ts, stale_hours=stale_hours, **kwargs)
            res["cli_detail"] = f"available ({resolved})" if resolved else "opencode CLI not found on PATH or Desktop app"
            return res
        return super().probe(pstate, offline=offline, now_ts=now_ts, stale_hours=stale_hours, **kwargs)


def probe_agy_usage(
    agy_bin: str = "agy",
    *,
    now_ts: float | None = None,
    timeout_sec: float = 8.0,
) -> tuple[dict[str, Any] | None, str]:
    """Read live Antigravity/Gemini account quota via official `agy usage --json` (0 tokens)."""
    if os.environ.get("GENEALOGY_DISABLE_LIVE_QUOTA_PROBES") == "1":
        return None, "live quota probes disabled"
    resolved = shutil.which(agy_bin)
    if not resolved:
        return None, f"{agy_bin} CLI not found on PATH"
    now = _now_ts() if now_ts is None else float(now_ts)
    try:
        proc = subprocess.run(
            [resolved, "usage", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"agy usage failed: {exc}"
    if proc.returncode != 0 or not proc.stdout.strip():
        return None, f"agy usage exited {proc.returncode}"
    try:
        payload = json.loads(proc.stdout)
    except ValueError as exc:
        return None, f"agy usage JSON parse error: {exc}"
    groups = (((payload.get("command") or {}).get("data") or {}).get("groups")) or []
    target_group = None
    for grp in groups:
        if isinstance(grp, dict) and "gemini" in str(grp.get("name") or "").lower():
            target_group = grp
            break
    if target_group is None and groups and isinstance(groups[0], dict):
        target_group = groups[0]
    if not isinstance(target_group, dict):
        return None, "agy usage returned no quota groups"
    windows: list[dict[str, Any]] = []
    for b in target_group.get("buckets") or []:
        if not isinstance(b, dict):
            continue
        rem = _parse_float(b.get("remaining_fraction"))
        if rem is None:
            continue
        used_pct = round(max(0.0, min(100.0, (1.0 - rem) * 100.0)), 1)
        win_tag = str(b.get("window") or "").strip().lower()
        win_min = 300 if "5h" in win_tag else (10080 if "week" in win_tag else None)
        resets_ts = _parse_iso_ts(b.get("reset_time"))
        windows.append({
            "id": str(b.get("id") or win_tag or "bucket"),
            "window": win_tag,
            "used_percent": used_pct,
            "remaining_percent": round(max(0.0, min(100.0, rem * 100.0)), 1),
            "resets_at": resets_ts,
            "window_minutes": win_min,
        })
    if not windows:
        return None, "agy usage returned no numeric buckets"
    controlling = max(windows, key=lambda w: float(w["used_percent"]))
    return (
        {
            "source": "agy_usage_cli",
            "observed_ts": now,
            "used_percent": controlling["used_percent"],
            "resets_at": controlling["resets_at"],
            "window_minutes": controlling["window_minutes"],
            "controlling_window": controlling["id"],
            "windows": windows,
        },
        "ok",
    )


def probe_claude_rate_limits(
    claude_bin: str = "claude",
    *,
    now_ts: float | None = None,
    timeout_sec: float = 15.0,
) -> tuple[dict[str, Any] | None, str]:
    """Read live Claude subscription rate limits via official CLI `rate_limit_event` stream-json."""
    if os.environ.get("GENEALOGY_DISABLE_LIVE_QUOTA_PROBES") == "1":
        return None, "live quota probes disabled"
    resolved = shutil.which(claude_bin)
    if not resolved:
        return None, f"{claude_bin} CLI not found on PATH"
    now = _now_ts() if now_ts is None else float(now_ts)
    try:
        proc = subprocess.run(
            [
                resolved,
                "-p",
                "--model",
                "haiku",
                "--output-format",
                "stream-json",
                "--verbose",
                "--no-session-persistence",
                "ok",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"claude probe failed: {exc}"
    info: dict[str, Any] | None = None
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line or "rate_limit_event" not in line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if obj.get("type") == "rate_limit_event" and isinstance(obj.get("rate_limit_info"), dict):
            info = obj["rate_limit_info"]
    if not isinstance(info, dict):
        return None, "claude stream-json returned no rate_limit_event"
    windows: list[dict[str, Any]] = []
    unified = info.get("unifiedWindows")
    if isinstance(unified, dict):
        for wname, wobj in unified.items():
            if not isinstance(wobj, dict):
                continue
            util = _parse_float(wobj.get("utilization"))
            if util is None:
                continue
            used_pct = round(max(0.0, min(100.0, util * 100.0 if util <= 1.05 else util)), 1)
            resets_ts = _parse_iso_ts(wobj.get("resetsAt") or wobj.get("resets_at"))
            wlow = str(wname).lower()
            win_min = 300 if ("five" in wlow or "5h" in wlow) else (10080 if ("seven" in wlow or "week" in wlow) else None)
            windows.append({
                "id": str(wname),
                "window": wlow,
                "used_percent": used_pct,
                "resets_at": resets_ts,
                "window_minutes": win_min,
                "status": str(wobj.get("status") or ""),
            })
    if not windows:
        return None, "claude rate_limit_event had no numeric unifiedWindows"
    controlling = max(windows, key=lambda w: float(w["used_percent"]))
    return (
        {
            "source": "claude_stream_json",
            "observed_ts": now,
            "used_percent": controlling["used_percent"],
            "resets_at": controlling["resets_at"],
            "window_minutes": controlling["window_minutes"],
            "controlling_window": controlling["id"],
            "is_using_overage": bool(info.get("isUsingOverage", False)),
            "overage_status": str(info.get("overageStatus") or ""),
            "status": str(info.get("status") or ""),
            "windows": windows,
        },
        "ok",
    )


class GeminiAgyUsageAdapter(ManualOrCliAdapter):
    """Live quota adapter for Gemini/Antigravity via official `agy usage --json` (0 tokens, 5m cache)."""

    LIVE_CACHE_TTL_SEC = 300.0

    def __init__(self) -> None:
        super().__init__("gemini", cli_bin=None)

    def probe(
        self,
        pstate: dict[str, Any],
        *,
        offline: bool,
        now_ts: float,
        stale_hours: float,
        **kwargs: Any,
    ) -> dict[str, Any]:
        base = super().probe(pstate, offline=offline, now_ts=now_ts, stale_hours=stale_hours, **kwargs)
        if base.get("telemetry_source") == "manual_state":
            return base
        snap = pstate.get("last_snapshot") if isinstance(pstate.get("last_snapshot"), dict) else None
        obs_ts = _parse_float((snap or {}).get("observed_ts"))
        resets_at = _parse_float((snap or {}).get("resets_at"))
        snap_expired = bool(resets_at is not None and resets_at <= now_ts)
        snap_fresh_for_live = bool(
            snap is not None
            and not snap_expired
            and obs_ts is not None
            and (now_ts - obs_ts) <= self.LIVE_CACHE_TTL_SEC
        )
        if not offline and not snap_fresh_for_live:
            live_snap, _msg = probe_agy_usage(now_ts=now_ts)
            if isinstance(live_snap, dict):
                snap = live_snap
                pstate["last_snapshot"] = live_snap
                obs_ts = _parse_float(live_snap.get("observed_ts"))
                resets_at = _parse_float(live_snap.get("resets_at"))
                snap_expired = bool(resets_at is not None and resets_at <= now_ts)
        if isinstance(snap, dict) and _parse_float(snap.get("used_percent")) is not None and not snap_expired:
            age_h = ((now_ts - obs_ts) / 3600.0) if obs_ts is not None else 0.0
            if age_h <= stale_hours:
                used = float(snap["used_percent"])
                return {
                    **base,
                    "used_percent": used,
                    "resets_at": resets_at,
                    "credit_wall": used >= 100.0,
                    "telemetry_source": str(snap.get("source") or "agy_usage_cli"),
                    "telemetry_stale": False,
                    "snapshot": snap,
                    "reasons": [],
                }
        return base


class ClaudeRateLimitAdapter(ManualOrCliAdapter):
    """Live quota adapter for Claude Code via official CLI `rate_limit_event` (15m cached)."""

    LIVE_CACHE_TTL_SEC = 900.0

    def __init__(self) -> None:
        super().__init__("claude", cli_bin="claude")

    def probe(
        self,
        pstate: dict[str, Any],
        *,
        offline: bool,
        now_ts: float,
        stale_hours: float,
        **kwargs: Any,
    ) -> dict[str, Any]:
        base = super().probe(pstate, offline=offline, now_ts=now_ts, stale_hours=stale_hours, **kwargs)
        if not base.get("cli_ready") or base.get("telemetry_source") == "manual_state":
            return base
        snap = pstate.get("last_snapshot") if isinstance(pstate.get("last_snapshot"), dict) else None
        obs_ts = _parse_float((snap or {}).get("observed_ts"))
        resets_at = _parse_float((snap or {}).get("resets_at"))
        snap_expired = bool(resets_at is not None and resets_at <= now_ts)
        snap_fresh_for_live = bool(
            snap is not None
            and not snap_expired
            and obs_ts is not None
            and (now_ts - obs_ts) <= self.LIVE_CACHE_TTL_SEC
        )
        if not offline and not snap_fresh_for_live and kwargs.get("cli_available_override") is None:
            live_snap, _msg = probe_claude_rate_limits(now_ts=now_ts)
            if isinstance(live_snap, dict):
                snap = live_snap
                pstate["last_snapshot"] = live_snap
                obs_ts = _parse_float(live_snap.get("observed_ts"))
                resets_at = _parse_float(live_snap.get("resets_at"))
                snap_expired = bool(resets_at is not None and resets_at <= now_ts)
        if isinstance(snap, dict) and _parse_float(snap.get("used_percent")) is not None and not snap_expired:
            age_h = ((now_ts - obs_ts) / 3600.0) if obs_ts is not None else 0.0
            if age_h <= stale_hours:
                used = float(snap["used_percent"])
                overage = bool(snap.get("is_using_overage")) or str(snap.get("status") or "").lower() == "rejected"
                return {
                    **base,
                    "used_percent": used,
                    "resets_at": resets_at,
                    "credit_wall": overage or used >= 100.0,
                    "telemetry_source": str(snap.get("source") or "claude_stream_json"),
                    "telemetry_stale": False,
                    "snapshot": snap,
                    "reasons": (["claude overage/rejected rate limit active"] if overage else []),
                }
        return base


PROVIDER_ADAPTERS: dict[str, ProviderAdapter] = {
    "gemini": GeminiAgyUsageAdapter(),
    "codex": CodexAppServerAdapter(),
    "claude": ClaudeRateLimitAdapter(),
    "opencode": OpencodeCliAdapter(),
}


def register_provider_adapter(name: str, adapter: ProviderAdapter) -> None:
    """Register or override a provider quota adapter without editing core budget policy."""
    PROVIDER_ADAPTERS[name.strip().lower()] = adapter


def get_provider_adapter(name: str) -> ProviderAdapter:
    key = name.strip().lower()
    if key in PROVIDER_ADAPTERS:
        return PROVIDER_ADAPTERS[key]
    return ManualOrCliAdapter(key, cli_bin=None)


def _now_ts() -> float:
    return time.time()


def _fmt_utc(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat(timespec="seconds")


def _parse_iso_ts(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if float(raw) > 0 else None
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _parse_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val


def resolve_state_path(archive_root: Path | str | None = None, state_path: Path | str | None = None) -> Path:
    """Resolve the machine-local gitignored state path (`<LOCAL_STATE_ROOT>/sub-budget.json`)."""
    if state_path is not None:
        return Path(state_path).expanduser().resolve()
    env_override = os.environ.get("SUB_BUDGET_STATE_PATH", "").strip()
    if env_override:
        return Path(env_override).expanduser().resolve()
    if resolve_roots is not None:
        roots = resolve_roots(archive_root)
        # Linked worktrees run against one subscription and share the same admission locks.
        if not os.environ.get("GENEALOGY_LOCAL_STATE_DIR") and (roots.archive_root / ".git").is_file():
            raw = subprocess.check_output(
                ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                cwd=roots.archive_root, text=True, timeout=5,
            ).strip()
            roots = resolve_roots(Path(raw).parent)
        return roots.local_state_root / STATE_FILENAME
    base = Path(archive_root).expanduser().resolve() if archive_root else Path.cwd().resolve()
    return base / ".ledger" / "local" / STATE_FILENAME


def _default_state() -> dict[str, Any]:
    providers: dict[str, Any] = {}
    for name, cfg in DEFAULT_PROVIDER_CONFIGS.items():
        providers[name] = {
            **cfg,
            "manual_used_percent": None,
            "manual_resets_at": None,
            "cooldown_until": None,
            "cooldown_reason": None,
            "last_snapshot": None,
            "credit_baseline": None,
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "policy": {
            "hard_cap_percent": DEFAULT_HARD_CAP_PERCENT,
            "throttle_percent": DEFAULT_THROTTLE_PERCENT,
            "warm_percent": DEFAULT_WARM_PERCENT,
            "max_per_provider_workers": DEFAULT_MAX_PER_PROVIDER_WORKERS,
            "max_solo_workers_metered": DEFAULT_MAX_SOLO_WORKERS_METERED,
            "max_solo_workers_unmetered": DEFAULT_MAX_SOLO_WORKERS_UNMETERED,
            "max_solo_workers_throttled": DEFAULT_MAX_SOLO_WORKERS_THROTTLED,
            "pace_guard_enabled": DEFAULT_PACE_GUARD_ENABLED,
            "pace_margin_percent": DEFAULT_PACE_MARGIN_PERCENT,
            "pace_min_window_minutes": DEFAULT_PACE_MIN_WINDOW_MINUTES,
            "pace_throttled_max_workers": DEFAULT_PACE_THROTTLED_MAX_WORKERS,
            "allow_paid_credits": False,
            "codex_service_tier": DEFAULT_CODEX_SERVICE_TIER,
            "codex_reasoning_effort": DEFAULT_CODEX_REASONING_EFFORT,
            "stale_telemetry_hours": DEFAULT_STALE_TELEMETRY_HOURS,
        },
        "providers": providers,
    }


def _merge_defaults(raw: dict[str, Any] | None) -> dict[str, Any]:
    state = _default_state()
    if not isinstance(raw, dict):
        return state
    if isinstance(raw.get("policy"), dict):
        state["policy"].update(raw["policy"])
    raw_providers = raw.get("providers")
    if isinstance(raw_providers, dict):
        for name, pdata in raw_providers.items():
            if not isinstance(pdata, dict):
                continue
            key = str(name).strip().lower()
            if key in state["providers"]:
                state["providers"][key].update(pdata)
            else:
                state["providers"][key] = {
                    "enabled": True,
                    "plane2_role": "overflow",
                    "capacity_weight": 1.0,
                    "max_workers": 4,
                    "throttled_max_workers": 1,
                    "hard_cap_percent": float(state["policy"]["hard_cap_percent"]),
                    "throttle_percent": float(state["policy"]["throttle_percent"]),
                    "allow_paid_credits": False,
                    "paused": False,
                    "runner_hint": f"{key} worker",
                    "manual_used_percent": None,
                    "manual_resets_at": None,
                    "cooldown_until": None,
                    "cooldown_reason": None,
                    "last_snapshot": None,
                    "credit_baseline": None,
                    **pdata,
                }
    return state


def load_state(archive_root: Path | str | None = None, state_path: Path | str | None = None) -> dict[str, Any]:
    path = resolve_state_path(archive_root=archive_root, state_path=state_path)
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("providers", {}), dict):
            raise ValueError(f"Invalid subscription state: {path}")
        return _merge_defaults(raw)
    return _default_state()


def save_state(
    state: dict[str, Any],
    *,
    archive_root: Path | str | None = None,
    state_path: Path | str | None = None,
    clear_cooldown: str = "",
    telemetry_only: bool = False,
) -> Path:
    path = resolve_state_path(archive_root=archive_root, state_path=state_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    def _atomic_write() -> None:
        # A slow live probe must not undo a concurrent pause, manual reading or quota stop.
        current = load_state(state_path=path)
        merged = _merge_defaults(state)
        if telemetry_only:
            for key, previous in current["providers"].items():
                incoming = merged["providers"].get(key, {})
                old_ts = _parse_float((previous.get("last_snapshot") or {}).get("observed_ts")) or 0
                new_ts = _parse_float((incoming.get("last_snapshot") or {}).get("observed_ts")) or 0
                if new_ts >= old_ts:
                    for field in ("last_snapshot", "credit_baseline"):
                        if incoming.get(field) is not None:
                            previous[field] = incoming[field]
                if (_parse_iso_ts(incoming.get("cooldown_until")) or 0) > (_parse_iso_ts(previous.get("cooldown_until")) or 0):
                    previous.update(cooldown_until=incoming["cooldown_until"], cooldown_reason=incoming.get("cooldown_reason"))
            merged = current
        for key, previous in current["providers"].items():
            if clear_cooldown == key:
                continue
            old_until = _parse_iso_ts(previous.get("cooldown_until")) or 0
            incoming = merged["providers"].get(key, {})
            if old_until > (_parse_iso_ts(incoming.get("cooldown_until")) or 0):
                if key not in merged["providers"]:
                    merged["providers"][key] = previous
                else:
                    incoming.update(cooldown_until=previous["cooldown_until"], cooldown_reason=previous.get("cooldown_reason"))
        payload = json.dumps(merged, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    if exclusive_lock is not None:
        lock_path = path.with_suffix(path.suffix + ".lock")
        with exclusive_lock(lock_path):
            _atomic_write()
    else:
        _atomic_write()
    return path


def _normalize_codex_window(win: Any) -> dict[str, Any] | None:
    if not isinstance(win, dict):
        return None
    used = _parse_float(win.get("usedPercent") if "usedPercent" in win else win.get("used_percent"))
    if used is None:
        return None
    mins = _parse_float(
        win.get("windowDurationMins") if "windowDurationMins" in win else win.get("window_minutes")
    )
    resets = _parse_float(win.get("resetsAt") if "resetsAt" in win else win.get("resets_at"))
    return {
        "used_percent": round(used, 2),
        "window_minutes": int(mins) if mins is not None else None,
        "resets_at": int(resets) if resets is not None else None,
        "resets_at_utc": _fmt_utc(resets) if resets is not None else None,
    }


def _normalize_codex_credits(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    has_credits = raw.get("hasCredits") if "hasCredits" in raw else raw.get("has_credits")
    unlimited = raw.get("unlimited")
    balance = _parse_float(raw.get("balance"))
    return {
        "has_credits": bool(has_credits) if has_credits is not None else None,
        "unlimited": bool(unlimited) if unlimited is not None else None,
        "balance": round(balance, 4) if balance is not None else None,
    }


def normalize_codex_rate_limits_payload(
    payload: dict[str, Any],
    *,
    source: str,
    observed_ts: float | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Normalize either an `account/rateLimits/read` result or a session rollout `rate_limits` dict.

    Strictly strips `accountId`, reset credit IDs, and any other identifying strings.
    """
    now = _now_ts() if now_ts is None else float(now_ts)
    observed = now if observed_ts is None else float(observed_ts)

    ordinary_allowed: bool | None = None
    if "ordinaryUsageAllowed" in payload and isinstance(payload.get("ordinaryUsageAllowed"), bool):
        ordinary_allowed = bool(payload["ordinaryUsageAllowed"])

    rl_blocks: list[dict[str, Any]] = []
    if isinstance(payload.get("rateLimits"), dict):
        rl_blocks.append(payload["rateLimits"])
    if isinstance(payload.get("rateLimitsByLimitId"), dict):
        for blk in payload["rateLimitsByLimitId"].values():
            if isinstance(blk, dict):
                rl_blocks.append(blk)
    if not rl_blocks and any(k in payload for k in ("primary", "secondary", "credits", "plan_type", "planType")):
        rl_blocks.append(payload)

    windows: list[dict[str, Any]] = []
    seen_win: set[tuple[str, int | None, int | None, float]] = set()
    credits: dict[str, Any] | None = None
    plan_type: str | None = None
    rate_limit_reached_type: str | None = None
    spend_control_reached: bool | None = None

    for blk in rl_blocks:
        lid = str(blk.get("limitId") or blk.get("limit_id") or "codex").strip()
        if plan_type is None:
            pt = blk.get("planType") or blk.get("plan_type")
            if isinstance(pt, str) and pt.strip():
                plan_type = pt.strip()
        if rate_limit_reached_type is None:
            rlrt = blk.get("rateLimitReachedType") or blk.get("rate_limit_reached_type")
            if isinstance(rlrt, str) and rlrt.strip():
                rate_limit_reached_type = rlrt.strip()
        if spend_control_reached is None:
            scr = blk.get("spendControlReached") if "spendControlReached" in blk else blk.get("spend_control_reached")
            if isinstance(scr, bool):
                spend_control_reached = scr
        if credits is None:
            credits = _normalize_codex_credits(blk.get("credits"))
        for slot_name in ("primary", "secondary"):
            norm = _normalize_codex_window(blk.get(slot_name))
            if norm is None:
                continue
            key = (f"{lid}:{slot_name}", norm["window_minutes"], norm["resets_at"], norm["used_percent"])
            if key in seen_win:
                continue
            seen_win.add(key)
            expired = bool(norm["resets_at"] is not None and norm["resets_at"] <= now)
            windows.append({"label": f"{lid}:{slot_name}", "expired": expired, **norm})

    active_windows = [w for w in windows if not w["expired"]]
    governing: dict[str, Any] | None = None
    if active_windows:
        governing = max(active_windows, key=lambda w: (w["used_percent"], -(w["resets_at"] or 0)))

    return {
        "provider": "codex",
        "source": source,
        "observed_ts": round(observed, 3),
        "observed_utc": _fmt_utc(observed),
        "plan_type": plan_type,
        "ordinary_usage_allowed": ordinary_allowed,
        "rate_limit_reached_type": rate_limit_reached_type,
        "spend_control_reached": spend_control_reached,
        "used_percent": governing["used_percent"] if governing else None,
        "window_minutes": governing["window_minutes"] if governing else None,
        "resets_at": governing["resets_at"] if governing else None,
        "resets_at_utc": governing["resets_at_utc"] if governing else None,
        "all_windows_expired": bool(windows and not active_windows),
        "windows": windows,
        "credits": credits,
    }


def probe_codex_app_server(
    codex_bin: str = "codex",
    *,
    timeout_sec: float = 6.0,
    now_ts: float | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Query live Codex subscription rate limits via read-only `codex app-server` JSON-RPC.

    Uses zero inference tokens and zero paid credits.
    """
    resolved = shutil.which(codex_bin)
    if resolved is None:
        return None, f"Codex CLI '{codex_bin}' not found on PATH."

    proc: subprocess.Popen[str] | None = None
    watchdog: threading.Timer | None = None
    try:
        proc = subprocess.Popen(
            [resolved, "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        # readline() can block indefinitely if the app-server never responds.
        watchdog = threading.Timer(max(1.0, float(timeout_sec)), proc.kill)
        watchdog.daemon = True
        watchdog.start()
        assert proc.stdin is not None and proc.stdout is not None

        def _send(obj: dict[str, Any]) -> None:
            assert proc is not None and proc.stdin is not None
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "genealogy_sub_budget", "version": "1.0"}},
            }
        )

        sent_read = False
        deadline = time.monotonic() + max(1.0, float(timeout_sec))
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("id") == 1 and not sent_read:
                _send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
                _send({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read", "params": {}})
                sent_read = True
            elif msg.get("id") == 2:
                if "error" in msg and msg["error"]:
                    return None, f"codex app-server error: {msg['error']}"
                result = msg.get("result")
                if not isinstance(result, dict):
                    return None, "codex app-server returned empty rateLimits result."
                snap = normalize_codex_rate_limits_payload(
                    result,
                    source="codex_app_server",
                    observed_ts=_now_ts() if now_ts is None else now_ts,
                    now_ts=now_ts,
                )
                return snap, "ok"
        return None, f"codex app-server timed out after {timeout_sec:.1f}s waiting for account/rateLimits/read."
    except (OSError, ValueError) as exc:
        return None, f"codex app-server probe failed: {exc}"
    finally:
        if watchdog is not None:
            watchdog.cancel()
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1)
                except Exception:
                    pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass


def probe_codex_sessions_fallback(
    codex_dir: Path | None = None,
    *,
    max_files: int = 20,
    now_ts: float | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Read the most recent `rate_limits` snapshot from `~/.codex/sessions/**/*.jsonl`."""
    base = (codex_dir or (Path.home() / ".codex")) / "sessions"
    if not base.is_dir():
        return None, f"No Codex sessions directory found at {base}."
    try:
        candidates = sorted(
            base.rglob("*.jsonl"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:max_files]
    except OSError as exc:
        return None, f"Failed to scan Codex sessions: {exc}"

    best_ts: float = -1.0
    best_payload: dict[str, Any] | None = None
    for fpath in candidates:
        try:
            with fpath.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if "rate_limits" not in line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    payload = obj.get("payload") if isinstance(obj, dict) else None
                    rl = payload.get("rate_limits") if isinstance(payload, dict) else None
                    if not isinstance(rl, dict):
                        continue
                    ts = _parse_iso_ts(obj.get("timestamp")) or fpath.stat().st_mtime
                    if ts >= best_ts:
                        best_ts = ts
                        best_payload = rl
        except OSError:
            continue

    if best_payload is None:
        return None, "No rate_limits events found in recent Codex sessions."
    snap = normalize_codex_rate_limits_payload(
        best_payload,
        source="codex_session_rollout",
        observed_ts=best_ts,
        now_ts=now_ts,
    )
    return snap, "ok"


def check_codex_cli_login(codex_bin: str = "codex") -> tuple[bool, str]:
    resolved = shutil.which(codex_bin)
    if resolved is None:
        return False, f"Codex CLI binary '{codex_bin}' not found on PATH."
    try:
        proc = subprocess.run(
            [resolved, "login", "status"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Codex login check failed: {exc}"
    detail = " ".join(((proc.stdout or "") + " " + (proc.stderr or "")).split()).strip()
    if proc.returncode == 0 and ("logged in" in detail.lower() or "authenticated" in detail.lower() or not detail):
        return True, detail or f"Authenticated ({resolved})"
    return False, detail or f"Not logged in (exit {proc.returncode})"


def _update_codex_credit_baseline(
    prov_state: dict[str, Any],
    snapshot: dict[str, Any] | None,
    *,
    now_ts: float,
) -> tuple[bool, float]:
    """Compare current Codex credit balance against stored baseline for the same reset window.

    Returns `(credit_spend_detected, credit_delta)`.
    """
    if not isinstance(snapshot, dict):
        return False, 0.0
    credits = snapshot.get("credits")
    if not isinstance(credits, dict):
        return False, 0.0
    if credits.get("unlimited") is True:
        return False, 0.0
    bal = _parse_float(credits.get("balance"))
    if bal is None:
        return False, 0.0

    win_reset = snapshot.get("resets_at")
    baseline = prov_state.get("credit_baseline")
    if not isinstance(baseline, dict) or baseline.get("resets_at") != win_reset:
        prov_state["credit_baseline"] = {
            "resets_at": win_reset,
            "balance": round(bal, 4),
            "recorded_utc": _fmt_utc(now_ts),
        }
        return False, 0.0

    base_bal = _parse_float(baseline.get("balance"))
    if base_bal is None:
        prov_state["credit_baseline"]["balance"] = round(bal, 4)
        return False, 0.0

    # If balance increased (user topped up credits), raise the baseline.
    if bal > base_bal + 1e-6:
        prov_state["credit_baseline"] = {
            "resets_at": win_reset,
            "balance": round(bal, 4),
            "recorded_utc": _fmt_utc(now_ts),
        }
        return False, 0.0

    delta = round(base_bal - bal, 4)
    if delta > 1e-4:
        return True, delta
    return False, 0.0


def evaluate_provider(
    provider: str,
    *,
    state: dict[str, Any],
    offline: bool = False,
    codex_bin: str = "codex",
    codex_dir: Path | None = None,
    codex_snapshot_override: dict[str, Any] | None = None,
    codex_logged_in_override: tuple[bool, str] | None = None,
    claude_available_override: bool | None = None,
    allow_credits_override: bool = False,
    override_headroom: bool = False,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Evaluate a single AI subscription provider against headroom & credit-protection policy."""
    now = _now_ts() if now_ts is None else float(now_ts)
    pkey = provider.strip().lower()
    policy = state.get("policy") or {}
    pstate = (state.get("providers") or {}).get(pkey)
    if not isinstance(pstate, dict):
        pstate = {
            "enabled": False,
            "plane2_role": "overflow",
            "capacity_weight": 1.0,
            "max_workers": 4,
            "throttled_max_workers": 1,
            "hard_cap_percent": float(policy.get("hard_cap_percent", DEFAULT_HARD_CAP_PERCENT)),
            "throttle_percent": float(policy.get("throttle_percent", DEFAULT_THROTTLE_PERCENT)),
            "allow_paid_credits": False,
            "paused": False,
            "runner_hint": f"{pkey} worker",
        }

    hard_cap = min(DEFAULT_HARD_CAP_PERCENT, float(pstate.get("hard_cap_percent", DEFAULT_HARD_CAP_PERCENT)),
                   float(policy.get("hard_cap_percent", DEFAULT_HARD_CAP_PERCENT)))
    throttle = min(DEFAULT_THROTTLE_PERCENT, float(pstate.get("throttle_percent", DEFAULT_THROTTLE_PERCENT)),
                   float(policy.get("throttle_percent", DEFAULT_THROTTLE_PERCENT)))
    global_per_provider_cap = max(1, int(policy.get("max_per_provider_workers", DEFAULT_MAX_PER_PROVIDER_WORKERS)))
    raw_provider_max = max(1, int(pstate.get("max_workers", global_per_provider_cap)))
    if pstate.get("allow_high_concurrency"):
        max_workers = max(1, min(raw_provider_max, 8))
    else:
        max_workers = max(1, min(raw_provider_max, global_per_provider_cap))
    throttled_max = max(1, min(2, max_workers, int(pstate.get("throttled_max_workers", 2))))
    solo_max_override = (
        max(1, min(max_workers, int(pstate["solo_max_workers"])))
        if pstate.get("solo_max_workers") is not None
        else None
    )
    allow_credits = bool(allow_credits_override)  # per-invocation authorization only
    stale_hours = float(policy.get("stale_telemetry_hours", DEFAULT_STALE_TELEMETRY_HOURS))

    adapter = get_provider_adapter(pkey)
    probe_res = adapter.probe(
        pstate,
        offline=offline,
        now_ts=now,
        stale_hours=stale_hours,
        manual_reading_ttl_hours=float(policy.get("manual_reading_ttl_hours", DEFAULT_MANUAL_READING_TTL_HOURS)),
        codex_bin=codex_bin,
        codex_dir=codex_dir,
        codex_snapshot_override=codex_snapshot_override if pkey == "codex" else None,
        codex_logged_in_override=codex_logged_in_override if pkey == "codex" else None,
        cli_available_override=claude_available_override if pkey == "claude" else None,
    )
    reasons: list[str] = list(probe_res.get("reasons") or [])
    used_pct: float | None = probe_res.get("used_percent")
    resets_at: float | None = probe_res.get("resets_at")
    ordinary_allowed: bool | None = probe_res.get("ordinary_usage_allowed")
    credit_balance: float | None = probe_res.get("credit_balance")
    credit_spend_detected = bool(probe_res.get("credit_spend_detected", False))
    credit_delta = float(probe_res.get("credit_delta", 0.0) or 0.0)
    credit_wall = bool(probe_res.get("credit_wall", False))
    telemetry_source = str(probe_res.get("telemetry_source") or "policy_default")
    telemetry_stale = bool(probe_res.get("telemetry_stale", False))
    cli_ready = bool(probe_res.get("cli_ready", True))
    cli_detail = str(probe_res.get("cli_detail") or "available")

    # Linear time-to-reset pace metrics for multi-day rolling windows (e.g., Codex 7-day window)
    raw_snap = probe_res.get("snapshot")
    snap_obj = raw_snap if isinstance(raw_snap, dict) else {}
    window_minutes = _parse_float(snap_obj.get("window_minutes"))
    pace_guard_enabled = bool(pstate.get("pace_guard_enabled", policy.get("pace_guard_enabled", DEFAULT_PACE_GUARD_ENABLED)))
    pace_margin_pct = float(pstate.get("pace_margin_percent", policy.get("pace_margin_percent", DEFAULT_PACE_MARGIN_PERCENT)))
    pace_min_window = float(policy.get("pace_min_window_minutes", DEFAULT_PACE_MIN_WINDOW_MINUTES))
    pace_throttled_max = max(1, min(max_workers, int(pstate.get("pace_throttled_max_workers", policy.get("pace_throttled_max_workers", DEFAULT_PACE_THROTTLED_MAX_WORKERS)))))
    pace_expected_pct: float | None = None
    pace_ahead_pct: float | None = None
    daily_budget_remaining_pct: float | None = None
    remaining_days: float | None = None
    if (
        used_pct is not None
        and resets_at is not None
        and resets_at > now
        and window_minutes is not None
        and window_minutes >= pace_min_window
    ):
        window_sec = window_minutes * 60.0
        remaining_sec = max(0.0, resets_at - now)
        remaining_days = remaining_sec / 86400.0
        elapsed_ratio = max(0.0, min(1.0, (window_sec - remaining_sec) / window_sec))
        pace_expected_pct = round(elapsed_ratio * hard_cap, 2)
        pace_ahead_pct = round(used_pct - pace_expected_pct, 2)
        daily_budget_remaining_pct = round(max(0.0, hard_cap - used_pct) / max(0.25, remaining_days), 2)

    # Check active cooldown
    cooldown_until = _parse_iso_ts(pstate.get("cooldown_until"))
    cooldown_active = bool(cooldown_until is not None and cooldown_until > now)
    cooldown_reason = str(pstate.get("cooldown_reason") or "").strip() if cooldown_active else None

    # Determine status & allowed workers
    status = "healthy"
    eligible = True
    recommended_workers = max_workers

    if not pstate.get("enabled", True):
        status = "disabled"
        eligible = False
        recommended_workers = 0
        reasons.append("provider disabled in local sub-budget.json")
    elif pstate.get("paused", False):
        status = "paused"
        eligible = False
        recommended_workers = 0
        reasons.append("provider manually paused in local sub-budget.json")
    elif not cli_ready:
        status = "unavailable"
        eligible = False
        recommended_workers = 0
        reasons.append(cli_detail)
    elif cooldown_active:
        status = "blocked_cooldown"
        eligible = False
        recommended_workers = 0
        until_str = _fmt_utc(cooldown_until)
        reasons.append(f"cooldown active until {until_str}" + (f" ({cooldown_reason})" if cooldown_reason else ""))
    else:
        if credit_wall and not allow_credits:
            status = "blocked_credits"
            eligible = False
            recommended_workers = 0
        elif used_pct is not None and used_pct >= hard_cap and not override_headroom:
            status = "blocked_headroom"
            eligible = False
            recommended_workers = 0
            reasons.append(
                f"utilization {used_pct:.1f}% >= {hard_cap:.1f}% hard cap "
                f"(preserving >= {max(0.0, 100.0 - hard_cap):.0f}% interactive reserve)"
            )
        elif not telemetry_stale and used_pct is not None and used_pct >= throttle:
            status = "throttled"
            eligible = True
            recommended_workers = throttled_max
            reasons.append(
                f"utilization {used_pct:.1f}% in conserve band [{throttle:.0f}%..{hard_cap:.0f}%); "
                f"clamping to <= {throttled_max} workers and spilling overflow to higher-headroom provider"
            )
        elif telemetry_stale:
            status = "throttled_stale"
            eligible = True
            recommended_workers = 1
            reasons.append(f"stale/missing {pkey} rate-limit telemetry; fail-safe cap at 1 worker until live probe succeeds")
        elif (
            pace_guard_enabled
            and not override_headroom
            and pace_expected_pct is not None
            and pace_ahead_pct is not None
            and daily_budget_remaining_pct is not None
            and remaining_days is not None
            and pace_ahead_pct > pace_margin_pct
        ):
            status = "throttled_pace"
            eligible = True
            recommended_workers = pace_throttled_max
            reasons.append(
                f"weekly pace ahead by +{pace_ahead_pct:.1f}% ({used_pct:.1f}% used vs {pace_expected_pct:.1f}% linear target "
                f"with {remaining_days:.1f}d left; ~{daily_budget_remaining_pct:.1f}%/day left to {hard_cap:.0f}% cap); "
                f"clamping to <= {pace_throttled_max} specialist worker"
            )

    remaining_pct = round(max(0.0, 100.0 - used_pct), 2) if used_pct is not None else None
    headroom_to_cap = round(max(0.0, hard_cap - used_pct), 2) if used_pct is not None else None

    return {
        "provider": pkey,
        "status": status,
        "eligible": eligible,
        "plane2_role": str(pstate.get("plane2_role") or "primary"),
        "capacity_weight": float(pstate.get("capacity_weight", 1.0)),
        "used_percent": used_pct,
        "remaining_percent": remaining_pct,
        "headroom_to_cap_percent": headroom_to_cap,
        "hard_cap_percent": hard_cap,
        "throttle_percent": throttle,
        "pace_expected_percent": pace_expected_pct,
        "pace_ahead_percent": pace_ahead_pct,
        "daily_budget_remaining_percent": daily_budget_remaining_pct,
        "max_workers": max_workers,
        "solo_max_workers": solo_max_override,
        "recommended_max_workers": recommended_workers,
        "ordinary_usage_allowed": ordinary_allowed,
        "credit_balance": credit_balance,
        "credit_spend_detected": credit_spend_detected,
        "credit_delta": credit_delta,
        "resets_at": int(resets_at) if resets_at is not None else None,
        "resets_at_utc": _fmt_utc(resets_at) if resets_at is not None else None,
        "cooldown_until_utc": _fmt_utc(cooldown_until) if cooldown_active else None,
        "telemetry_source": telemetry_source,
        "telemetry_stale": telemetry_stale,
        "runner_hint": str(pstate.get("runner_hint") or f"{pkey} worker"),
        "reasons": reasons,
    }


def evaluate_all_providers(
    *,
    archive_root: Path | str | None = None,
    state_path: Path | str | None = None,
    offline: bool = False,
    persist: bool = True,
    codex_bin: str = "codex",
    codex_dir: Path | None = None,
    codex_snapshot_override: dict[str, Any] | None = None,
    codex_logged_in_override: tuple[bool, str] | None = None,
    claude_available_override: bool | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    now = _now_ts() if now_ts is None else float(now_ts)
    state = load_state(archive_root=archive_root, state_path=state_path)
    evaluations: dict[str, dict[str, Any]] = {}
    provider_keys = list(dict.fromkeys([*KNOWN_PROVIDERS, *(state.get("providers") or {}).keys()]))
    for pkey in provider_keys:
        evaluations[pkey] = evaluate_provider(
            pkey,
            state=state,
            offline=offline,
            codex_bin=codex_bin,
            codex_dir=codex_dir,
            codex_snapshot_override=codex_snapshot_override if pkey == "codex" else None,
            codex_logged_in_override=codex_logged_in_override if pkey == "codex" else None,
            claude_available_override=claude_available_override if pkey == "claude" else None,
            now_ts=now,
        )
    if persist:
        try:
            save_state(state, archive_root=archive_root, state_path=state_path, telemetry_only=True)
        except OSError:
            pass
    return {
        "checked_utc": _fmt_utc(now),
        "policy": state["policy"],
        "providers": evaluations,
    }


def _provider_score(ev: dict[str, Any], *, browser_active: bool = False) -> float:
    if not ev.get("eligible") or int(ev.get("recommended_max_workers") or 0) <= 0:
        return 0.0
    hard_cap = max(1.0, float(ev.get("hard_cap_percent") or DEFAULT_HARD_CAP_PERCENT))
    used = _parse_float(ev.get("used_percent"))
    headroom_ratio = max(0.0, (hard_cap - used) / hard_cap) if used is not None else 1.0
    weight = max(0.1, float(ev.get("capacity_weight") or 1.0))
    status_mult = 0.4 if str(ev.get("status") or "").startswith("throttled") else 1.0
    # When Plane 1 browser subagents are actively running on Gemini, discount Gemini's
    # Plane 2 weight so Claude/Codex absorb open-archive sweeps and relieve Gemini turn burn.
    browser_mult = 0.60 if (browser_active and str(ev.get("provider") or "") == "gemini") else 1.0
    return weight * headroom_ratio * status_mult * browser_mult


def _solo_worker_cap(ev: dict[str, Any], policy: dict[str, Any]) -> int:
    """Single-provider collapse guard: prevent any lone surviving provider from absorbing all slots."""
    base_cap = int(ev.get("recommended_max_workers") or 0)
    if base_cap <= 0:
        return 0
    used = _parse_float(ev.get("used_percent"))
    warm = float(policy.get("warm_percent", DEFAULT_WARM_PERCENT))
    throttle = float(ev.get("throttle_percent") or policy.get("throttle_percent", DEFAULT_THROTTLE_PERCENT))
    if str(ev.get("status") or "").startswith("throttled") or (used is not None and used >= throttle):
        solo_limit = DEFAULT_MAX_SOLO_WORKERS_THROTTLED
    elif ev.get("solo_max_workers") is not None:
        solo_limit = int(ev["solo_max_workers"])
    elif used is None or used >= warm:
        solo_limit = min(DEFAULT_MAX_SOLO_WORKERS_UNMETERED, int(policy.get("max_solo_workers_unmetered", DEFAULT_MAX_SOLO_WORKERS_UNMETERED)))
    else:
        solo_limit = int(policy.get("max_solo_workers_metered", DEFAULT_MAX_SOLO_WORKERS_METERED))
    return max(1, min(base_cap, max(1, solo_limit)))


def is_provider_rate_limit(rc: int, stdout: str, stderr: str) -> bool:
    """Recognize provider errors without mistaking quoted code or an archive 429 for a quota hit."""
    if rc in (0, 124):
        return False
    for stream in (stderr, stdout):
        for raw in (stream or "").splitlines()[-30:]:
            line = raw.strip().lower()
            if "rate_limit_patterns" in line or line.startswith(('"', "'")) and line.endswith(","):
                continue
            if re.search(r"(?:archive|portal|host|https?://).*?(?:429|rate limit|too many requests)", line):
                continue
            if re.search(r"rate[ _-]limit(?:ed|[ _-](?:exceeded|reached|error))?|too many requests|"
                         r"quota[ _-]exceeded|allowance exhausted|insufficient_quota|"
                         r"(?:usage|subscription|request|credit) limit(?: reached| exceeded)?|"
                         r"hit your (?:\w+ )?limit|\d+-hour limit reached", line):
                return True
    return False


def is_provider_unreachable(rc: int, stdout: str, stderr: str) -> bool:
    """Recognize local/upstream AI provider transport refusals without false-triggering on archive URLs."""
    if rc in (0, 124):
        return False
    for stream in (stderr, stdout):
        for raw in (stream or "").splitlines()[-30:]:
            line = raw.strip().lower()
            if not line or (line.startswith(('"', "'")) and line.endswith(",")):
                continue
            if re.search(r"(?:archive|portal|host|https?://).*?(?:econnrefused|unable to connect|connection refused)", line):
                continue
            if re.search(
                r"\beconnrefused\b|unable to connect\.\s*is the computer able to access the url\?|"
                r"connectionrefused|connection refused(?:\s+by\s+provider)?",
                line,
            ):
                return True
    return False


def record_provider_limit(
    provider: str, *, archive_root=None, state_path=None, reason: str = "worker quota limit"
) -> None:
    """Persist the first genuine provider refusal, extending the stop on repeat hits."""
    path = resolve_state_path(archive_root, state_path)
    provider = provider.strip().lower()
    with exclusive_lock(path.with_suffix(".admission.lock")):
        state = load_state(state_path=path)
        row = state["providers"].setdefault(provider, {"enabled": True, "plane2_role": "overflow"})
        now = _now_ts()
        previous = _parse_iso_ts(row.get("cooldown_until")) or 0
        until = now + (7200 if previous and previous >= now - 3600 else 3600)
        row.update(cooldown_until=_fmt_utc(max(previous, until)), cooldown_reason=reason)
        save_state(state, state_path=path)


@contextmanager
def worker_slot(
    provider: str, *, archive_root=None, state_path=None, hosts: Iterable[str] = (),
    solo: bool | None = True, **probe_options: Any,
) -> Iterator[str]:
    """Hold provider capacity and host locks for one worker. Yield an empty denial on success.

    Slots are OS locks, so a supervisor crash cannot strand a persistent counter.
    Probe all slots under a short admission lock so a reduced cap counts occupants
    even if an earlier worker happens to hold a high-numbered slot.

    When `solo=None`, auto-detect whether another primary provider is currently
    eligible in cached state (preserving the solo-provider collapse guard whenever
    other primary providers are offline/capped while allowing multi-provider waves
    to use `recommended_max_workers` without artificial `provider_busy` denials).
    """
    path = resolve_state_path(archive_root, state_path)
    provider = provider.strip().lower()
    locks = path.parent / "worker-slots"

    # Never hold the admission lock across a remote probe. Re-evaluate the
    # newest saved snapshot and any concurrent pause under the lock below.
    if provider in {"codex", "claude"}:
        state = load_state(state_path=path)
        row = state["providers"].get(provider) or {}
        if (_parse_iso_ts(row.get("cooldown_until")) or 0) > _now_ts():
            yield "blocked_cooldown"
            return
        if provider == "codex" or not probe_options.get("offline", False):
            ev = evaluate_provider(provider, state=state, **probe_options)
            save_state(state, state_path=path, telemetry_only=True)
            if not ev["eligible"]:
                yield ev["status"]
                return
            if provider == "codex":
                probe_options["codex_logged_in_override"] = (True, "checked")
            elif provider == "claude":
                probe_options["claude_available_override"] = True
            probe_options["offline"] = True

    def digest(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()[:24]

    with ExitStack() as held:
        denial = ""
        with exclusive_lock(path.with_suffix(".admission.lock")):
            state = load_state(state_path=path)
            state["providers"].setdefault(provider, {"enabled": True, "plane2_role": "overflow"})
            if provider == "codex":
                latest = state["providers"][provider].get("last_snapshot")
                probe_options["codex_snapshot_override"] = dict(latest or {}, source="cached_state")
            ev = evaluate_provider(provider, state=state, **probe_options)
            if solo is None:
                other_primary_eligible = False
                for other_name, other_cfg in (state.get("providers") or {}).items():
                    if other_name == provider or not isinstance(other_cfg, dict):
                        continue
                    if not other_cfg.get("enabled", True):
                        continue
                    if str(other_cfg.get("plane2_role") or "overflow").strip().lower() != "primary":
                        continue
                    other_opts: dict[str, Any] = {"offline": True}
                    if other_name == "codex":
                        other_opts["codex_snapshot_override"] = dict(other_cfg.get("last_snapshot") or {}, source="cached_state")
                        other_opts["codex_logged_in_override"] = (True, "cached")
                    elif other_name == "claude":
                        other_opts["claude_available_override"] = True
                    if evaluate_provider(other_name, state=state, **other_opts)["eligible"]:
                        other_primary_eligible = True
                        break
                effective_solo = not other_primary_eligible
            else:
                effective_solo = bool(solo)
            cap = _solo_worker_cap(ev, state["policy"]) if effective_solo else ev["recommended_max_workers"]
            if not ev["eligible"] or cap < 1:
                denial = ev["status"]
            else:
                occupied = 0
                reserved = False
                for idx in range(max(DEFAULT_MAX_PER_PROVIDER_WORKERS, 8, cap)):
                    slot = locks / f"{digest(provider)}-{idx}.lock"
                    try:
                        if not reserved:
                            held.enter_context(exclusive_lock(slot, blocking=False))
                            reserved = True
                        else:
                            with exclusive_lock(slot, blocking=False):
                                pass
                    except (BlockingIOError, PermissionError):
                        occupied += 1
                if not reserved or occupied >= cap:
                    denial = "provider_busy"
                else:
                    for host in sorted(set(hosts)):
                        try:
                            lock = locks / f"host-{digest(host.strip().lower())}.lock"
                            held.enter_context(exclusive_lock(lock, blocking=False))
                        except (BlockingIOError, PermissionError):
                            denial = "host_busy"
                            break
        if denial:
            held.close()
        yield denial


def _parse_provider_list(values: Iterable[str] | None) -> set[str]:
    out: set[str] = set()
    for raw in values or ():
        for part in str(raw).split(","):
            pkey = part.strip().lower()
            if pkey:
                out.add(pkey)
    return out


def recommend_plane2_routing(
    *,
    total_slots: int = 6,
    archive_root: Path | str | None = None,
    state_path: Path | str | None = None,
    offline: bool = False,
    persist: bool = True,
    codex_bin: str = "codex",
    codex_dir: Path | None = None,
    codex_snapshot_override: dict[str, Any] | None = None,
    codex_logged_in_override: tuple[bool, str] | None = None,
    claude_available_override: bool | None = None,
    exclude_providers: Iterable[str] | None = None,
    browser_active: bool = False,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Compute capacity-aware Plane 2 slot allocation and primary focus across providers."""
    report = evaluate_all_providers(
        archive_root=archive_root,
        state_path=state_path,
        offline=offline,
        persist=persist,
        codex_bin=codex_bin,
        codex_dir=codex_dir,
        codex_snapshot_override=codex_snapshot_override,
        codex_logged_in_override=codex_logged_in_override,
        claude_available_override=claude_available_override,
        now_ts=now_ts,
    )
    providers = report["providers"]
    excluded = _parse_provider_list(exclude_providers)
    if excluded:
        for pkey in sorted(excluded):
            if pkey in providers:
                ev = dict(providers[pkey])
                reasons = list(ev.get("reasons") or [])
                reasons.append("excluded explicitly for this run (--exclude-provider)")
                ev["status"] = "excluded_by_run"
                ev["eligible"] = False
                ev["recommended_max_workers"] = 0
                ev["reasons"] = reasons
                providers[pkey] = ev
    slots_target = max(1, int(total_slots))

    primary_pool = [
        ev for ev in providers.values()
        if ev["eligible"] and ev["recommended_max_workers"] > 0 and ev.get("plane2_role") != "overflow"
    ]
    overflow_pool = [
        ev for ev in providers.values()
        if ev["eligible"] and ev["recommended_max_workers"] > 0 and ev.get("plane2_role") == "overflow"
    ]

    use_browser_discount = bool(browser_active) and any(
        ev["provider"] != "gemini" for ev in primary_pool
    )
    primary_pool.sort(key=lambda e: (-_provider_score(e, browser_active=use_browser_discount), e["provider"]))
    overflow_pool.sort(key=lambda e: (-_provider_score(e), e["provider"]))

    allocations: dict[str, int] = {k: 0 for k in providers}
    remaining = slots_target
    policy = report["policy"]
    solo_guard_applied = False

    if primary_pool:
        if len(primary_pool) == 1:
            only = primary_pool[0]
            solo_cap = _solo_worker_cap(only, policy)
            take = min(remaining, solo_cap)
            allocations[only["provider"]] = take
            if solo_cap < remaining:
                solo_guard_applied = True
            remaining -= take
        else:
            scores = {e["provider"]: _provider_score(e, browser_active=use_browser_discount) for e in primary_pool}
            total_score = sum(scores.values()) or 1.0
            # First pass: proportional integer allocation capped by each provider's recommended_max_workers
            remainders: list[tuple[float, str]] = []
            for ev in primary_pool:
                pkey = ev["provider"]
                raw_share = slots_target * (scores[pkey] / total_score)
                cap = int(ev["recommended_max_workers"])
                take = min(cap, int(raw_share))
                allocations[pkey] = take
                remaining -= take
                remainders.append((raw_share - int(raw_share), pkey))
            # Distribute leftover slots by largest fractional remainder (then highest score)
            remainders.sort(key=lambda pair: (-pair[0], -scores[pair[1]], pair[1]))
            while remaining > 0:
                progressed = False
                for _, pkey in remainders:
                    if remaining <= 0:
                        break
                    cap = int(providers[pkey]["recommended_max_workers"])
                    if allocations[pkey] < cap:
                        allocations[pkey] += 1
                        remaining -= 1
                        progressed = True
                if not progressed:
                    break

    # Spill into overflow pool ONLY when primary pool has zero eligible providers
    # (never bypass the solo-provider collapse guard by dumping extra load onto overflow)
    if not primary_pool:
        if len(overflow_pool) == 1:
            only_ov = overflow_pool[0]
            solo_cap = _solo_worker_cap(only_ov, policy)
            take = min(remaining, solo_cap)
            allocations[only_ov["provider"]] = take
            if solo_cap < remaining:
                solo_guard_applied = True
            remaining -= take
        else:
            for ev in overflow_pool:
                if remaining <= 0:
                    break
                cap = int(ev["recommended_max_workers"])
                take = min(remaining, cap)
                if take > 0:
                    allocations[ev["provider"]] += take
                    remaining -= take

    active_allocs = [(k, v) for k, v in allocations.items() if v > 0]
    active_allocs.sort(key=lambda kv: (-kv[1], -_provider_score(providers[kv[0]]), kv[0]))

    if active_allocs:
        focus = active_allocs[0][0]
        action = "run_load_balanced"
    else:
        focus = "none"
        action = "pause_autonomous_waves"

    # Compute earliest known reset across blocked providers
    reset_candidates = [
        ev["resets_at"]
        for ev in providers.values()
        if not ev["eligible"] and ev.get("resets_at") is not None
    ]
    earliest_reset_utc = _fmt_utc(min(reset_candidates)) if reset_candidates else None

    blocked_notes = [
        f"{k}: {ev['status']}" + (f" ({'; '.join(ev['reasons'])})" if ev["reasons"] else "")
        for k, ev in providers.items()
        if not ev["eligible"]
    ]

    summary_parts = [f"{k}={v}" for k, v in active_allocs]
    if focus == "none":
        rationale = "All AI subscriptions are at/above headroom cap, in cooldown, or paused. Pause autonomous Plane 2 waves."
    elif len(active_allocs) == 1:
        guard_note = "; solo-provider collapse guard active" if solo_guard_applied else ""
        rationale = (
            f"Primary Plane 2 focus: {focus} ({active_allocs[0][1]} slots{guard_note} — {providers[focus]['runner_hint']})."
        )
    else:
        rationale = (
            f"Load-balanced Plane 2 focus: {focus} ({', '.join(summary_parts)})."
        )

    verifier_providers = recommend_verifier_providers(providers)
    verifier_routing = recommend_verifier_routing(providers)

    return {
        "checked_utc": report["checked_utc"],
        "policy": report["policy"],
        "total_slots_requested": slots_target,
        "total_slots_allocated": sum(allocations.values()),
        "focus": focus,
        "action": action,
        "allocations": allocations,
        "verifier_providers": verifier_providers,
        "verifier_routing": verifier_routing,
        "excluded_providers": sorted(excluded),
        "solo_guard_applied": solo_guard_applied,
        "rationale": rationale,
        "blocked_notes": blocked_notes,
        "earliest_blocked_reset_utc": earliest_reset_utc,
        "providers": providers,
    }


def recommend_verifier_providers(providers: dict[str, dict[str, Any]]) -> list[str]:
    """Rank healthy non-Gemini providers for Plane 4 cross-model blind verification.

    Prefers healthy overflow providers (especially `claude` and `codex`) so blind
    second readings relieve Gemini browser burn while keeping genuine model diversity.
    """
    preferred_order = {"claude": 0, "codex": 1}
    candidates = [
        ev for pkey, ev in providers.items()
        if pkey != "gemini" and ev.get("eligible") and int(ev.get("recommended_max_workers") or 0) > 0
        and pkey in preferred_order
    ]
    candidates.sort(
        key=lambda ev: (
            0 if ev.get("status") == "healthy" else 1,
            preferred_order.get(ev["provider"], 9),
            -_provider_score(ev),
        )
    )
    return [ev["provider"] for ev in candidates]


def recommend_verifier_routing(providers: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """Return modality-aware Plane 4 cross-model blind-verifier rankings.

    - ``visual``: prefers ``claude`` (Opus visual/paleographic audits) then ``codex``.
    - ``text``: prefers ``codex`` first whenever Codex is healthy and below the warm
      utilization threshold, offloading text-only blind reviews away from Gemini/Claude.
    """
    visual = recommend_verifier_providers(providers)
    codex_ev = providers.get("codex") or {}
    codex_used = _parse_float(codex_ev.get("used_percent"))
    codex_abundant = (
        codex_ev.get("eligible")
        and int(codex_ev.get("recommended_max_workers") or 0) > 0
        and codex_ev.get("status") == "healthy"
        and (codex_used is None or codex_used < DEFAULT_WARM_PERCENT)
    )
    if codex_abundant and "codex" in visual:
        text = ["codex"] + [p for p in visual if p != "codex"]
    else:
        text = list(visual)
    return {"visual": visual, "text": text}


def record_wave_audit(
    provider: str,
    *,
    pre_snapshot: dict[str, Any] | None = None,
    archive_root: Path | str | None = None,
    state_path: Path | str | None = None,
    codex_bin: str = "codex",
    offline: bool = False,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Capture fresh post-wave telemetry for `provider` and flag any cap crossing or credit burn."""
    now = _now_ts() if now_ts is None else float(now_ts)
    pkey = provider.strip().lower()
    state = load_state(archive_root=archive_root, state_path=state_path)
    ev = evaluate_provider(
        pkey,
        state=state,
        offline=offline,
        codex_bin=codex_bin,
        now_ts=now,
    )
    pre_bal = _parse_float(((pre_snapshot or {}).get("credits") or {}).get("balance")) if isinstance(pre_snapshot, dict) else None
    post_bal = ev.get("credit_balance")
    wave_credit_delta = 0.0
    if pre_bal is not None and post_bal is not None and post_bal < pre_bal - 1e-4:
        wave_credit_delta = round(pre_bal - post_bal, 4)

    # If wave burned credits or hit cap, persist an explicit cooldown until reset
    pstate = state["providers"].get(pkey)
    if isinstance(pstate, dict):
        if wave_credit_delta > 0:
            reset_ts = ev.get("resets_at") or (now + 3600 * 6)
            pstate["cooldown_until"] = _fmt_utc(reset_ts)
            pstate["cooldown_reason"] = f"paid credit burn detected ({wave_credit_delta:.2f} credits during wave)"
        try:
            save_state(state, archive_root=archive_root, state_path=state_path, telemetry_only=True)
        except OSError:
            pass

    return {
        "provider": pkey,
        "checked_utc": _fmt_utc(now),
        "status": ev["status"],
        "used_percent": ev["used_percent"],
        "hard_cap_percent": ev["hard_cap_percent"],
        "ordinary_usage_allowed": ev["ordinary_usage_allowed"],
        "credit_balance_before": pre_bal,
        "credit_balance_after": post_bal,
        "wave_credit_delta": wave_credit_delta,
        "resets_at_utc": ev["resets_at_utc"],
        "reasons": ev["reasons"],
    }


def format_status_text(report: dict[str, Any]) -> str:
    pol = report["policy"]
    lines = [
        (
            f"Subscription Headroom Policy: hard_cap={pol['hard_cap_percent']:.0f}% "
            f"(>= {100.0 - float(pol['hard_cap_percent']):.0f}% interactive reserve), "
            f"throttle={pol['throttle_percent']:.0f}%, allow_paid_credits={pol['allow_paid_credits']}"
        ),
    ]
    for pkey, ev in report["providers"].items():
        used_str = f"{ev['used_percent']:.1f}%" if ev["used_percent"] is not None else "unmetered"
        bal_str = f", credits={ev['credit_balance']:.2f}" if ev.get("credit_balance") is not None else ""
        rst_str = f", resets={ev['resets_at_utc']}" if ev.get("resets_at_utc") else ""
        cd_str = f", cooldown_until={ev['cooldown_until_utc']}" if ev.get("cooldown_until_utc") else ""
        pace_str = (
            f", pace={ev['pace_ahead_percent']:+.1f}% (~{ev['daily_budget_remaining_percent']:.1f}%/d)"
            if ev.get("daily_budget_remaining_percent") is not None and ev.get("pace_ahead_percent") is not None
            else ""
        )
        lines.append(
            f"  - {pkey:8s} [{ev['status']:16s}] used={used_str:9s} "
            f"max_workers={ev['recommended_max_workers']}/{ev['max_workers']} "
            f"(role={ev['plane2_role']}, src={ev['telemetry_source']}{pace_str}{bal_str}{rst_str}{cd_str})"
        )
        for reason in ev.get("reasons") or []:
            lines.append(f"      reason: {reason}")
    return "\n".join(lines)


def format_recommend_text(rec: dict[str, Any]) -> str:
    alloc_str = ", ".join(f"{k}={v}" for k, v in rec["allocations"].items() if v > 0) or "none (0 slots)"
    lines = [
        f"Plane 2 Load-Balance Recommendation ({rec['checked_utc']}):",
        f"  focus       : {rec['focus']} ({rec['action']})",
        f"  allocations : {alloc_str} (requested={rec['total_slots_requested']}, allocated={rec['total_slots_allocated']})",
        f"  rationale   : {rec['rationale']}",
    ]
    if rec.get("verifier_providers"):
        vr = rec.get("verifier_routing") or {}
        text_v = vr.get("text") or []
        if text_v and text_v != rec["verifier_providers"]:
            lines.append(
                f"  verifiers   : {', '.join(rec['verifier_providers'])} (visual) | "
                f"{', '.join(text_v)} (text-only Plane 4 blind readings)"
            )
        else:
            lines.append(f"  verifiers   : {', '.join(rec['verifier_providers'])} (Plane 4 cross-model blind readings)")
    if rec.get("blocked_notes"):
        for note in rec["blocked_notes"]:
            lines.append(f"  blocked     : {note}")
    if rec.get("earliest_blocked_reset_utc"):
        lines.append(f"  next reset  : {rec['earliest_blocked_reset_utc']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", default=None, help="Archive root override")
    parser.add_argument("--state-path", default=None, help="Explicit sub-budget.json path override")
    parser.add_argument("--codex-bin", default="codex", help="Codex CLI binary name/path")
    parser.add_argument("--offline", action="store_true", help="Skip live app-server probe; read local snapshots only")
    sub = parser.add_subparsers(dest="command", required=True)

    st = sub.add_parser("status", help="Show live subscription headroom, credit status, and caps across providers")
    st.add_argument("--json", action="store_true", dest="as_json")

    ck = sub.add_parser("check", help="Gate check for a single provider (exit 0 if eligible, 2 if blocked)")
    ck.add_argument("provider", help="Provider name (e.g. gemini, codex, claude, or custom)")
    ck.add_argument("--workers", type=int, default=6, help="Requested worker count")
    ck.add_argument("--allow-credits", action="store_true", help="Explicitly allow paid credit spend")
    ck.add_argument("--override-headroom", action="store_true", help="Explicitly override the hard utilization cap")
    ck.add_argument("--json", action="store_true", dest="as_json")

    rc = sub.add_parser("recommend", help="Compute capacity-aware Plane 2 load-balanced focus and slot split")
    rc.add_argument("--slots", type=int, default=6, help="Total Plane 2 open-archive slots to allocate")
    rc.add_argument(
        "--exclude-provider",
        action="append",
        default=None,
        metavar="PROVIDER",
        help="Explicitly exclude provider(s) for this run (repeatable or comma-separated, e.g. --exclude-provider gemini)",
    )
    rc.add_argument("--json", action="store_true", dest="as_json")

    cf = sub.add_parser("configure", help="Update local provider or global headroom settings in sub-budget.json")
    cf.add_argument("provider", help="Provider name or 'global'")
    cf.add_argument("--hard-cap", type=float, default=None, help="Hard utilization cap percent (default: 90)")
    cf.add_argument("--throttle", type=float, default=None, help="Soft-throttle percent (default: 80)")
    cf.add_argument("--weight", type=float, default=None, help="Load-balance capacity weight")
    cf.add_argument("--max-workers", type=int, default=None, help="Max concurrent workers when healthy")
    cf.add_argument("--solo-max-workers", type=int, default=None, help="Provider-specific solo worker cap when healthy (e.g. high-allowance opencode)")
    cf.add_argument("--allow-high-concurrency", action="store_true", help="Allow provider max-workers above global default cap (up to 8)")
    cf.add_argument("--pace-margin", type=float, default=None, help="Multi-day linear pace margin percent above linear target (default: 12)")
    cf.add_argument("--runner-hint", default=None, help="Runner command hint shown in recommendations")
    cf.add_argument("--max-solo-metered", type=int, default=None, help="Global solo-provider cap when metered < warm%%")
    cf.add_argument("--max-solo-unmetered", type=int, default=None, help="Global solo-provider cap when unmetered or warm")
    cf.add_argument("--role", choices=["primary", "overflow"], default=None, help="Plane 2 routing role")
    cf_enable = cf.add_mutually_exclusive_group()
    cf_enable.add_argument("--disable", action="store_true", help="Disable this provider in local sub-budget.json")
    cf_enable.add_argument("--enable", action="store_true", help="Re-enable this provider in local sub-budget.json")
    cf.add_argument("--pause", action="store_true", help="Pause autonomous runs on this provider")
    cf.add_argument("--resume", action="store_true", help="Resume autonomous runs on this provider")
    cf.add_argument("--clear-cooldown", action="store_true", help="Clear any recorded cooldown on this provider")
    cf.add_argument("--json", action="store_true", dest="as_json")

    rl = sub.add_parser("record-limit", help="Record a quota/rate-limit hit or manual utilization reading for a provider")
    rl.add_argument("provider", help="Provider name (e.g. gemini, codex, claude, or custom)")
    rl.add_argument("--used-pct", type=float, default=None, help="Observed utilization percent (0-100)")
    rl.add_argument("--cooldown-minutes", type=float, default=None, help="Pause autonomous dispatch on this provider for N minutes")
    rl.add_argument("--resets-at", default=None, help="ISO-8601 UTC timestamp when window resets")
    rl.add_argument("--note", default="", help="Reason/context for the limit")
    rl.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)

    if args.command == "status":
        report = evaluate_all_providers(
            archive_root=args.archive,
            state_path=args.state_path,
            offline=args.offline,
            codex_bin=args.codex_bin,
        )
        if args.as_json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print(format_status_text(report))
        return 0

    if args.command == "check":
        state = load_state(archive_root=args.archive, state_path=args.state_path)
        ev = evaluate_provider(
            args.provider,
            state=state,
            offline=args.offline,
            codex_bin=args.codex_bin,
            allow_credits_override=args.allow_credits,
            override_headroom=args.override_headroom,
        )
        try:
            save_state(state, archive_root=args.archive, state_path=args.state_path, telemetry_only=True)
        except OSError:
            pass
        granted = min(max(1, int(args.workers)), int(ev["recommended_max_workers"])) if ev["eligible"] else 0
        payload = {**ev, "requested_workers": int(args.workers), "granted_workers": granted}
        if args.as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            verdict = f"ALLOW ({granted}/{args.workers} workers)" if ev["eligible"] else "BLOCKED (0 workers)"
            print(f"{args.provider}: {verdict} — status={ev['status']}, used={ev['used_percent']}")
            for r in ev["reasons"]:
                print(f"  reason: {r}")
        return 0 if ev["eligible"] and granted > 0 else 2

    if args.command == "recommend":
        rec = recommend_plane2_routing(
            total_slots=args.slots,
            archive_root=args.archive,
            state_path=args.state_path,
            offline=args.offline,
            codex_bin=args.codex_bin,
            exclude_providers=args.exclude_provider,
        )
        if args.as_json:
            print(json.dumps(rec, indent=2, ensure_ascii=False))
        else:
            print(format_recommend_text(rec))
        return 0 if rec["total_slots_allocated"] > 0 else 2

    if args.command == "configure":
        state = load_state(archive_root=args.archive, state_path=args.state_path)
        if args.provider == "global":
            if args.hard_cap is not None:
                state["policy"]["hard_cap_percent"] = max(10.0, min(99.0, float(args.hard_cap)))
            if args.throttle is not None:
                state["policy"]["throttle_percent"] = max(5.0, min(95.0, float(args.throttle)))
            if args.max_workers is not None:
                state["policy"]["max_per_provider_workers"] = max(1, int(args.max_workers))
            if args.max_solo_metered is not None:
                state["policy"]["max_solo_workers_metered"] = max(1, int(args.max_solo_metered))
            if args.max_solo_unmetered is not None:
                state["policy"]["max_solo_workers_unmetered"] = max(1, int(args.max_solo_unmetered))
            if args.pace_margin is not None:
                state["policy"]["pace_margin_percent"] = max(0.0, min(50.0, float(args.pace_margin)))
        else:
            pkey = args.provider.strip().lower()
            pstate = state["providers"].setdefault(
                pkey,
                {
                    "enabled": True,
                    "plane2_role": "overflow",
                    "capacity_weight": 1.0,
                    "max_workers": int(state["policy"].get("max_per_provider_workers", DEFAULT_MAX_PER_PROVIDER_WORKERS)),
                    "throttled_max_workers": 1,
                    "hard_cap_percent": float(state["policy"]["hard_cap_percent"]),
                    "throttle_percent": float(state["policy"]["throttle_percent"]),
                    "allow_paid_credits": False,
                    "paused": False,
                    "runner_hint": f"{pkey} worker",
                    "manual_used_percent": None,
                    "manual_resets_at": None,
                    "cooldown_until": None,
                    "cooldown_reason": None,
                    "last_snapshot": None,
                    "credit_baseline": None,
                },
            )
            if args.hard_cap is not None:
                pstate["hard_cap_percent"] = max(10.0, min(99.0, float(args.hard_cap)))
            if args.throttle is not None:
                pstate["throttle_percent"] = max(5.0, min(95.0, float(args.throttle)))
            if args.weight is not None:
                pstate["capacity_weight"] = max(0.1, float(args.weight))
            if args.max_workers is not None:
                pstate["max_workers"] = max(1, int(args.max_workers))
            if args.solo_max_workers is not None:
                pstate["solo_max_workers"] = max(1, int(args.solo_max_workers))
            if args.allow_high_concurrency:
                pstate["allow_high_concurrency"] = True
            if args.pace_margin is not None:
                pstate["pace_margin_percent"] = max(0.0, min(50.0, float(args.pace_margin)))
            if args.runner_hint is not None:
                pstate["runner_hint"] = str(args.runner_hint)
            if args.role is not None:
                pstate["plane2_role"] = args.role
            if args.disable:
                pstate["enabled"] = False
            if args.enable:
                pstate["enabled"] = True
            if args.pause:
                pstate["paused"] = True
            if args.resume:
                pstate["paused"] = False
            if args.clear_cooldown:
                pstate["cooldown_until"] = None
                pstate["cooldown_reason"] = None
        saved = save_state(state, archive_root=args.archive, state_path=args.state_path,
                           clear_cooldown=args.provider.lower() if args.clear_cooldown else "")
        out = {"saved": str(saved), "target": args.provider, "state": state["policy"] if args.provider == "global" else state["providers"][args.provider]}
        if args.as_json:
            print(json.dumps(out, indent=2, ensure_ascii=False))
        else:
            print(f"Updated {args.provider} subscription budget config in {saved}")
        return 0

    if args.command == "record-limit":
        now = _now_ts()
        state = load_state(archive_root=args.archive, state_path=args.state_path)
        pkey = args.provider.strip().lower()
        pstate = state["providers"].setdefault(
            pkey,
            {
                "enabled": True,
                "plane2_role": "overflow",
                "capacity_weight": 1.0,
                "max_workers": int(state["policy"].get("max_per_provider_workers", DEFAULT_MAX_PER_PROVIDER_WORKERS)),
                "throttled_max_workers": 1,
                "hard_cap_percent": float(state["policy"]["hard_cap_percent"]),
                "throttle_percent": float(state["policy"]["throttle_percent"]),
                "allow_paid_credits": False,
                "paused": False,
                "runner_hint": f"{pkey} worker",
                "manual_used_percent": None,
                "manual_resets_at": None,
                "cooldown_until": None,
                "cooldown_reason": None,
                "last_snapshot": None,
                "credit_baseline": None,
            },
        )
        if args.used_pct is not None:
            pstate["manual_used_percent"] = max(0.0, min(100.0, float(args.used_pct)))
            pstate["manual_recorded_at"] = _fmt_utc(now)
            if not args.resets_at:
                pstate["manual_resets_at"] = None
        if args.resets_at:
            ts = _parse_iso_ts(args.resets_at)
            if ts is None:
                print(f"Error: invalid --resets-at ISO timestamp: {args.resets_at}", file=sys.stderr)
                return 2
            pstate["manual_resets_at"] = _fmt_utc(ts)
        cleared_provider = ""
        if args.cooldown_minutes is not None and args.cooldown_minutes > 0:
            until = datetime.fromtimestamp(now, tz=timezone.utc) + timedelta(minutes=float(args.cooldown_minutes))
            pstate["cooldown_until"] = until.isoformat(timespec="seconds")
            pstate["cooldown_reason"] = args.note.strip() or "recorded rate/quota limit"
        elif args.cooldown_minutes is not None and args.cooldown_minutes <= 0:
            pstate["cooldown_until"] = None
            pstate["cooldown_reason"] = None
            cleared_provider = pkey
        saved = save_state(state, archive_root=args.archive, state_path=args.state_path, clear_cooldown=cleared_provider)
        if args.as_json:
            print(json.dumps({"saved": str(saved), "provider": args.provider, "state": pstate}, indent=2, ensure_ascii=False))
        else:
            print(f"Recorded limit state for {args.provider} in {saved}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
