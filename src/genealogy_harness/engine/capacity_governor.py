"""Adaptive Capacity Governor (Harness v2 — Improvement Round #1).

Replaces static guesswork caps and blunt 24h/72h lockouts with a mathematically
grounded, ToS-compliant 3-mode closed-loop controller across:
  1. Commercial / contractual portals (`fixed` and `guarded` modes)
  2. Stateless open archives (`probing` mode with latency-first BBR + CUBIC recovery)
  3. Multi-provider AI worker scaling & local M4 Max parallelism

Hard safety invariants:
  - NEVER probes above contractual ceilings (`fixed` mode: Archion, DNA sites, Newspapers.com).
  - NEVER bypasses CAPTCHAs/Turnstile/auth or retries 429/403 in the same session.
  - Replaces blunt full-day 403 lockouts with distinguished-cause exponential backoff
    (15m -> 45m -> 2h -> 6h) + single-probe canary recovery at 0.65x AIMD speed,
    escalating to manual hold ONLY on an explicit account notice or >= 4 consecutive failed probes.
  - Separates endpoint classes (`viewer`, `search`, `fts`, `catalog`, `download`, `api`)
    on `guarded` portals so an FTS 429 enforces an initial site-wide safety pause (10m)
    while allowing the image viewer to resume independently afterward.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Any

# Explicit governor mode per portal origin
FIXED_MODE_ORIGINS: frozenset[str] = frozenset({
    "archion.de",
    "gedmatch.com",
    "you.23andme.com",
    "familytreedna.com",
    "newspapers.com",
    "fold3.com",
})

GUARDED_MODE_ORIGINS: frozenset[str] = frozenset({
    "familysearch.org",
    "ancestry.com",
    "data.matricula-online.eu",
    "szukajwarchiwach.gov.pl",
})

VALID_ENDPOINT_CLASSES: frozenset[str] = frozenset({
    "default",
    "viewer",
    "search",
    "fts",
    "catalog",
    "download",
    "api",
})

# Distinguished-cause transient 403 exponential backoff ladder (minutes): 15m -> 45m -> 2h -> 6h
TRANSIENT_403_LADDER_MINUTES: tuple[int, ...] = (15, 45, 120, 360)
MAX_TRANSIENT_403_PROBES_BEFORE_HOLD = 4

# Account-notice patterns that ALWAYS force an immediate manual stop regardless of backoff
_ACCOUNT_NOTICE_RE = re.compile(
    r"\b(account\s+(?:suspended|disabled|terminated|locked|excluded|banned)|"
    r"agb|terms\s+of\s+(?:use|service)\s+violation|direct\s+notice|email\s+from\s+archion|"
    r"permanent\s+ban|excluded\s+from\s+access)\b",
    re.IGNORECASE,
)

# Latency-first & CUBIC constants for `probing` mode
PROBE_MIN_SCALE = 0.35
PROBE_MAX_SCALE = 1.80
PROBE_STEP_UP = 0.10
PROBE_LATENCY_CUT = 0.85        # -15% rate cut on sustained latency spike
PROBE_REFUSAL_CUT = 0.65        # multiplicative decrease on 429/refusal
PROBE_SETTLE_RATIO = 0.82       # steady-state ceiling below discovered W_max
PROBE_MIN_CLEAN_LOADS = 20      # clean loads required before ramping up a step
PROBE_LATENCY_WARN_RATIO = 1.45 # current_ms / baseline_ms threshold (~0.69 inverse)
PROBE_WMAX_HOLD_DAYS = 7.0


def governor_mode(origin: str) -> str:
    """Return 'fixed', 'guarded', or 'probing' for a canonical origin."""
    canon = (origin or "").strip().lower()
    if canon in FIXED_MODE_ORIGINS:
        return "fixed"
    if canon in GUARDED_MODE_ORIGINS:
        return "guarded"
    return "probing"


def normalize_endpoint_class(endpoint_class: str | None) -> str:
    ec = (endpoint_class or "default").strip().lower()
    return ec if ec in VALID_ENDPOINT_CLASSES else "default"


def is_account_notice(note: str) -> bool:
    """True if note describes an explicit operator/account warning requiring hard human stop."""
    return bool(_ACCOUNT_NOTICE_RE.search(note or ""))


def classify_403_backoff(
    origin: str,
    consecutive_403_hits: int,
    *,
    note: str = "",
    site_wide: bool = False,
) -> dict[str, Any]:
    """Compute distinguished-cause backoff for an HTTP 403 / blocked event.

    Returns:
      {
        "action": "backoff" | "manual_hold",
        "cooldown_minutes": int | None,
        "status": "rate_limited" | "blocked",
        "reason": str,
        "probe_scale": float,
      }
    """
    hits = max(1, int(consecutive_403_hits))
    if site_wide or is_account_notice(note):
        return {
            "action": "manual_hold",
            "cooldown_minutes": 72 * 60,
            "status": "blocked",
            "reason": "explicit site-wide block or account notice — manual review required",
            "probe_scale": 0.50,
        }
    if hits >= MAX_TRANSIENT_403_PROBES_BEFORE_HOLD:
        return {
            "action": "manual_hold",
            "cooldown_minutes": 24 * 60,
            "status": "blocked",
            "reason": f"{hits} consecutive 403 probes failed — escalating to human review",
            "probe_scale": 0.50,
        }
    idx = min(hits - 1, len(TRANSIENT_403_LADDER_MINUTES) - 1)
    cd_min = TRANSIENT_403_LADDER_MINUTES[idx]
    return {
        "action": "backoff",
        "cooldown_minutes": cd_min,
        "status": "rate_limited",
        "reason": f"transient/tile 403 hit #{hits} on {origin} — exponential backoff {cd_min}m then 1-load canary probe",
        "probe_scale": 0.65,
    }


def _parse_iso(val: str | None) -> datetime | None:
    if not val or not isinstance(val, str):
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def update_probing_state(
    gov_state: dict[str, Any] | None,
    *,
    origin: str,
    queries: int = 1,
    latency_ms: float | None = None,
    refused: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Update closed-loop latency-first + CUBIC probing state for an origin or endpoint."""
    now = now or datetime.now(timezone.utc)
    mode = governor_mode(origin)
    st = dict(gov_state or {})
    scale = float(st.get("scale", 1.0) or 1.0)
    baseline_ms = float(st.get("baseline_ms") or 0.0)
    ewma_ms = float(st.get("ewma_ms") or 0.0)
    clean_since_step = int(st.get("clean_since_step", 0) or 0)
    w_max = float(st.get("w_max") or 0.0)
    w_max_dt = _parse_iso(st.get("w_max_utc"))

    # Expire old w_max ceiling after hold window so probing can re-test cleanly
    if w_max > 0 and w_max_dt and (now - w_max_dt).total_seconds() > PROBE_WMAX_HOLD_DAYS * 86400:
        w_max = 0.0
        st.pop("w_max", None)
        st.pop("w_max_utc", None)

    if latency_ms is not None and latency_ms > 0:
        lat = float(latency_ms)
        if baseline_ms <= 0:
            baseline_ms = lat
            ewma_ms = lat
        else:
            # Slow downward drift for true low-load baseline, responsive EWMA for current load
            baseline_ms = min(baseline_ms * 1.01, baseline_ms * 0.92 + lat * 0.08)
            if lat < baseline_ms:
                baseline_ms = baseline_ms * 0.8 + lat * 0.2
            ewma_ms = ewma_ms * 0.70 + lat * 0.30

    event = "steady"
    if refused:
        w_max = max(scale, w_max) if w_max <= 0 else min(w_max, scale)
        scale = max(PROBE_MIN_SCALE, round(scale * PROBE_REFUSAL_CUT, 2))
        clean_since_step = 0
        st["w_max"] = round(w_max, 2)
        st["w_max_utc"] = now.isoformat(timespec="seconds")
        event = "refusal_backoff"
    else:
        clean_since_step += max(0, int(queries))
        # Latency-first early warning (before HTTP 429 arrives)
        if baseline_ms > 0 and ewma_ms > baseline_ms * PROBE_LATENCY_WARN_RATIO and queries > 0:
            scale = max(PROBE_MIN_SCALE, round(scale * PROBE_LATENCY_CUT, 2))
            clean_since_step = 0
            event = "latency_backoff"
        elif clean_since_step >= PROBE_MIN_CLEAN_LOADS:
            # Determine legal upper bound for this mode
            if mode == "probing":
                hard_upper = PROBE_MAX_SCALE
                if w_max > 0:
                    hard_upper = min(hard_upper, round(w_max * PROBE_SETTLE_RATIO, 2))
            else:
                # Fixed and guarded modes NEVER probe above 1.0x configured ceiling
                hard_upper = 1.0
            if scale < hard_upper - 1e-6:
                scale = min(hard_upper, round(scale + PROBE_STEP_UP, 2))
                clean_since_step = 0
                event = "ramp_up"

    st.update({
        "mode": mode,
        "scale": round(scale, 2),
        "baseline_ms": round(baseline_ms, 1) if baseline_ms > 0 else None,
        "ewma_ms": round(ewma_ms, 1) if ewma_ms > 0 else None,
        "clean_since_step": clean_since_step,
        "last_event": event,
        "updated_utc": now.isoformat(timespec="seconds"),
    })
    return st


def evaluate_endpoint_isolation(
    rec: dict[str, Any],
    origin: str,
    endpoint_class: str,
    now: datetime,
) -> dict[str, Any]:
    """Determine if a specific endpoint class is isolated from another endpoint's 429 cooldown.

    On `guarded` portals (e.g. familysearch.org):
      - An FTS/search 429 sets an initial 10-minute site-wide safety pause (`site_pause_until_utc`)
        AND a longer endpoint-scoped cooldown on `endpoints[fts]`.
      - Once the 10-minute site-wide pause expires, `viewer` is permitted to resume cleanly
        while `fts` remains cooled down!
    """
    ec = normalize_endpoint_class(endpoint_class)
    mode = governor_mode(origin)
    endpoints = rec.get("endpoints") if isinstance(rec.get("endpoints"), dict) else {}
    ep = endpoints.get(ec) if isinstance(endpoints.get(ec), dict) else {}
    ep_cd = _parse_iso(ep.get("cooldown_until_utc"))
    if ep_cd and ep_cd > now:
        return {
            "endpoint_class": ec,
            "isolated_override": False,
            "endpoint_blocked": True,
            "endpoint_cooldown_until_utc": ep_cd.isoformat(timespec="seconds"),
            "endpoint_scale": float(ep.get("scale", 1.0) or 1.0),
        }

    # Check if site-level rate_limited cooldown was caused purely by another endpoint (e.g. fts/search)
    # and the initial site-wide safety pause has already expired.
    if mode == "guarded" and ec == "viewer" and rec.get("status") == "rate_limited":
        last_429_ep = normalize_endpoint_class(rec.get("last_429_endpoint_class"))
        site_pause_dt = _parse_iso(rec.get("site_pause_until_utc"))
        if last_429_ep in ("fts", "search", "catalog") and (site_pause_dt is None or site_pause_dt <= now):
            return {
                "endpoint_class": ec,
                "isolated_override": True,
                "endpoint_blocked": False,
                "endpoint_cooldown_until_utc": None,
                "endpoint_scale": float(ep.get("scale", 0.85) or 0.85),
                "note": f"viewer decoupled from '{last_429_ep}' 429 after initial site-wide safety pause",
            }

    return {
        "endpoint_class": ec,
        "isolated_override": False,
        "endpoint_blocked": False,
        "endpoint_cooldown_until_utc": None,
        "endpoint_scale": float(ep.get("scale", 1.0) or 1.0),
    }


def recommend_local_lanes(*, min_lanes: int = 2, max_lanes: int = 8) -> dict[str, Any]:
    """Compute safe M4 Max / host local worker concurrency from actual CPU & free RAM."""
    cpus = os.cpu_count() or 4
    total_gb = 16.0
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_sz = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_sz > 0:
            total_gb = (pages * page_sz) / (1024 ** 3)
    except (AttributeError, OSError, ValueError):
        pass

    # Reserve half of cores for browser/LLM subprocesses & UI; budget ~4 GB RAM per local worker
    cpu_bound = max(min_lanes, cpus // 2)
    ram_bound = max(min_lanes, int(total_gb // 6))
    rec = max(min_lanes, min(max_lanes, cpu_bound, ram_bound))
    return {
        "recommended_local_lanes": rec,
        "cpu_count": cpus,
        "total_ram_gb": round(total_gb, 1),
    }


def summarize_governor(portals_data: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """Build a compact dashboard summary of the Adaptive Capacity Governor across key portals."""
    now = now or datetime.now(timezone.utc)
    portals = portals_data.get("portals") if isinstance(portals_data, dict) else {}
    if not isinstance(portals, dict):
        portals = {}

    priority = [
        "archion.de",
        "familysearch.org",
        "ancestry.com",
        "data.matricula-online.eu",
        "newspapers.com",
        "archive.org",
    ]
    rows: list[dict[str, Any]] = []
    for origin in priority:
        rec = portals.get(origin) or {}
        mode = governor_mode(origin)
        gov = rec.get("governor") if isinstance(rec.get("governor"), dict) else {}
        eps = rec.get("endpoints") if isinstance(rec.get("endpoints"), dict) else {}
        ep_summary = {}
        for ec, ep in eps.items():
            if not isinstance(ep, dict):
                continue
            cd = _parse_iso(ep.get("cooldown_until_utc"))
            ep_summary[ec] = {
                "scale": ep.get("scale", 1.0),
                "cooling_down": bool(cd and cd > now),
                "cooldown_until_utc": ep.get("cooldown_until_utc") if (cd and cd > now) else None,
            }
        rows.append({
            "origin": origin,
            "mode": mode,
            "status": rec.get("status", "unknown"),
            "aimd_scale": float(rec.get("aimd_scale", 1.0) or 1.0),
            "governor_scale": float(gov.get("scale", rec.get("aimd_scale", 1.0)) or 1.0),
            "baseline_ms": gov.get("baseline_ms"),
            "ewma_ms": gov.get("ewma_ms"),
            "w_max": gov.get("w_max"),
            "consecutive_403_hits": int(rec.get("consecutive_403_hits", 0) or 0),
            "endpoints": ep_summary,
        })

    return {
        "generated_utc": now.isoformat(timespec="seconds"),
        "local_capacity": recommend_local_lanes(),
        "portals": rows,
    }
