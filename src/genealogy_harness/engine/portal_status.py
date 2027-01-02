"""TTL-stamped portal health, rate-limit budget, and pre-flight checker for browser/API waves."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Iterable, Iterator
from urllib.parse import urlparse
from uuid import uuid4

from genealogy_harness.config import (
    load_local_portals as _load_local_portals,
    parse_subscription_expiry as _parse_subscription_expiry,
    resolve_archive_root as _resolve_archive_root,
)
from genealogy_harness.filelock import exclusive_lock as _exclusive_lock
ROOT = _resolve_archive_root()
def shared_path(path: Path) -> Path:
    path = Path(path).resolve()
    if path.parts[-2:] == ("project", "portal-status.json") and (path.parents[1] / ".git").is_file():
        from genealogy_harness.engine.blackboard import git_common_dir
        common = git_common_dir(path.parents[1])
        if not common.is_dir():
            raise RuntimeError("Cannot locate common portal state")
        return common.resolve().parent / "project/portal-status.json"
    return path


DEFAULT_PATH = shared_path(ROOT / "project/portal-status.json")
VALID_STATUSES = {"ok", "turnstile", "auth_expired", "down", "rate_limited", "blocked"}
BLOCKING_STATUSES = {"turnstile", "auth_expired", "down", "rate_limited", "blocked"}
# Portals where "blocked" usually means one restricted film/image, not the site.
# Recording a site-wide block there requires an explicit --site-wide flag.
FILM_LEVEL_BLOCK_ORIGINS = {"familysearch.org", "ancestry.com"}
OVERNIGHT_SKIP_ORIGINS = {
    "newspapers.com",
    "babel.hathitrust.org",
    "cdnc.ucr.edu",
    "gedmatch.com",
    "you.23andme.com",
}

ORIGIN_ALIASES: dict[str, str] = {
    "gedmatch": "gedmatch.com",
    "www.gedmatch.com": "gedmatch.com",
    "app.gedmatch.com": "gedmatch.com",
    "beta.gedmatch.com": "gedmatch.com",
    "genesis.gedmatch.com": "gedmatch.com",
    "familysearch": "familysearch.org",
    "www.familysearch.org": "familysearch.org",
    "ident.familysearch.org": "familysearch.org",
    "ancestry": "ancestry.com",
    "www.ancestry.com": "ancestry.com",
    "newspapers": "newspapers.com",
    "www.newspapers.com": "newspapers.com",
    "go.newspapers.com": "newspapers.com",
    "23andme": "you.23andme.com",
    "23andme.com": "you.23andme.com",
    "www.23andme.com": "you.23andme.com",
    "auth.23andme.com": "you.23andme.com",
    "archion": "archion.de",
    "www.archion.de": "archion.de",
    "fold3": "fold3.com",
    "www.fold3.com": "fold3.com",
    "img.fold3.com": "fold3.com",
    "familytreedna": "familytreedna.com",
    "www.familytreedna.com": "familytreedna.com",
    "my.familytreedna.com": "familytreedna.com",
}

RATE_POLICIES: dict[str, dict] = {
    "gedmatch.com": {
        "max_concurrent": 1,
        "max_queries_per_session": 12,
        "max_queries_per_hour": 25,
        "max_queries_per_day": 80,
        "min_delay_seconds": 8,
        "recommended_jitter_seconds": "8-14",
        "session_cooldown_minutes": 5,
        "cooldown_after_429_hours": 4,
        "cooldown_after_turnstile_hours": 12,
        "overnight_allowed": False,
        "forbidden_patterns": [
            "rapid sequential v_compare1.php One-to-One loops",
            "rapid gen_search1.php GEDCOM search bursts",
            "processing/status polling loops",
            "multiple open GEDmatch tabs or parallel sessions",
            "non-browser curl/Python API or cookie-replay requests",
            "chaining GEDCOM/pedigree_graph.php or GEDCOM/pedigree_text.php on HIDDEN/privatized roots",
        ],
    },
    "you.23andme.com": {
        "max_concurrent": 1,
        "max_queries_per_session": 20,
        "max_queries_per_hour": 40,
        "max_queries_per_day": 120,
        "min_delay_seconds": 5,
        "recommended_jitter_seconds": "5-9",
        "session_cooldown_minutes": 5,
        "cooldown_after_429_hours": 3,
        "cooldown_after_turnstile_hours": 12,
        "overnight_allowed": False,
        "forbidden_patterns": [
            "scraping match lists instead of querying local dna/ exports",
            "private API or cookie-replay scripts",
        ],
    },
    "familysearch.org": {
        "max_concurrent": 1,
        "max_queries_per_session": 60,
        "max_queries_per_10_minutes": 25,
        "max_queries_per_hour": 300,
        "max_queries_per_day": None,
        "min_delay_seconds": 1.0,
        "recommended_jitter_seconds": "1-2.5",
        "session_cooldown_minutes": 0,
        "cooldown_after_429_hours": 1,
        "cooldown_after_429_minutes": [10, 30, 120, 360],
        "cooldown_after_turnstile_hours": 2,
        "cooldown_after_turnstile_minutes": [30, 120, 720, 4320],
        "overnight_allowed": True,
        "forbidden_patterns": [
            "two concurrent browser shards on the same OAuth session (kicks back to ident.familysearch.org)",
            "multi-clause OR queries or <4s pacing on Full-Text Search",
        ],
    },
    "ancestry.com": {
        "max_concurrent": 1,
        "max_queries_per_session": 100,
        "max_queries_per_hour": 180,
        "max_queries_per_day": None,
        "min_delay_seconds": 1.0,
        "recommended_jitter_seconds": "1.0-2.5",
        "session_cooldown_minutes": 0,
        "cooldown_after_429_hours": 1,
        "cooldown_after_429_minutes": [10, 30, 120, 360],
        "cooldown_after_turnstile_hours": 2,
        "cooldown_after_turnstile_minutes": [30, 120, 720, 4320],
        "overnight_allowed": True,
        "forbidden_patterns": [
            "2+ concurrent Ancestry browser shards sharing IP/session (triggers HTTP 429 on www.ancestry.com/search/)",
            "concurrent yearbook viewers across multiple tabs",
            "hand-assembling double-underscore location URL parameters such as birth=1890__example+place (HTTP 500)",
        ],
    },
    "newspapers.com": {
        "max_concurrent": 1,
        "max_queries_per_session": 25,
        "max_queries_per_hour": 100,
        "max_queries_per_day": None,
        "min_delay_seconds": 2.5,
        "recommended_jitter_seconds": "2.5-5",
        "session_cooldown_minutes": 1,
        "cooldown_after_429_hours": 2,
        "cooldown_after_429_minutes": [15, 45, 180, 360],
        "cooldown_after_turnstile_hours": 1,
        "cooldown_after_turnstile_minutes": [15, 60, 240, 720],
        "overnight_allowed": False,
        "forbidden_patterns": [
            "Turnstile bypass or unattended overnight runs",
        ],
    },
    "archion.de": {
        "max_concurrent": 1,
        # Equal to the hourly cap, so only the hour and algorithmic AIMD / reactive
        # 429/403/Turnstile cooldowns bound pace (no artificial local daily cap).
        # Per-host pacing is a deployment choice: read each host's own terms and
        # set these from them, not from whether a request was refused. Some
        # hosts restrict automated retrieval by contract rather than by rate
        # limit, and such a restriction returns no status code, so the handlers
        # below cannot detect one. Treat these numbers as operator policy.
        "max_queries_per_session": 180,
        "max_queries_per_hour": 180,
        "max_queries_per_day": None,
        "min_delay_seconds": 1.5,
        "recommended_jitter_seconds": "1.5-3.5",
        "session_cooldown_minutes": 1,
        "cooldown_after_429_hours": 2,
        "cooldown_after_429_minutes": [15, 45, 180, 360],
        "cooldown_after_turnstile_hours": 4,
        "cooldown_after_turnstile_minutes": [30, 120, 720, 4320],
        "overnight_allowed": True,
        "forbidden_patterns": [
            "scripting private tile endpoints",
        ],
    },
    "fold3.com": {
        "max_concurrent": 1,
        "max_queries_per_session": 25,
        "max_queries_per_hour": 100,
        "max_queries_per_day": None,
        "min_delay_seconds": 2.5,
        "recommended_jitter_seconds": "2.5-5",
        "session_cooldown_minutes": 1,
        "cooldown_after_429_hours": 2,
        "cooldown_after_429_minutes": [15, 45, 180, 360],
        "cooldown_after_turnstile_hours": 2,
        "cooldown_after_turnstile_minutes": [30, 120, 720, 4320],
        "overnight_allowed": True,
        "forbidden_patterns": [
            "cookie-replay or private endpoint scraping",
            "downloading or tile-scraping images from img.fold3.com (HTTP 500 / CORS WildcardOriginNotAllowed)",
        ],
    },
    "familytreedna.com": {
        "max_concurrent": 1,
        "max_queries_per_session": 20,
        "max_queries_per_hour": 60,
        "max_queries_per_day": 200,
        "min_delay_seconds": 4,
        "recommended_jitter_seconds": "4-7",
        "session_cooldown_minutes": 5,
        "cooldown_after_429_hours": 3,
        "cooldown_after_turnstile_hours": 12,
        "overnight_allowed": False,
        "forbidden_patterns": [
            "rapid match pagination bursts",
        ],
    },
    "data.matricula-online.eu": {
        "max_concurrent": 1,
        "max_queries_per_session": 120,
        "max_queries_per_hour": 300,
        "max_queries_per_day": None,
        "min_delay_seconds": 1.0,
        "recommended_jitter_seconds": "1.0-2.0",
        "session_cooldown_minutes": 0,
        "cooldown_after_429_hours": 2,
        "cooldown_after_429_minutes": [15, 45, 180, 360],
        "cooldown_after_turnstile_hours": 2,
        "cooldown_after_turnstile_minutes": [30, 120, 720, 4320],
        "overnight_allowed": True,
        "forbidden_patterns": [
            "parallel tile scraping",
        ],
    },
    "szukajwarchiwach.gov.pl": {
        "max_concurrent": 1,
        "max_queries_per_session": 50,
        "max_queries_per_hour": 150,
        "max_queries_per_day": None,
        "min_delay_seconds": 1.5,
        "recommended_jitter_seconds": "1.5-3.0",
        "session_cooldown_minutes": 1,
        "cooldown_after_429_hours": 2,
        "cooldown_after_429_minutes": [15, 45, 180, 360],
        "cooldown_after_turnstile_hours": 2,
        "cooldown_after_turnstile_minutes": [30, 120, 720, 4320],
        "overnight_allowed": True,
        "forbidden_patterns": [
            "automated non-browser scraping (Incapsula on www host)",
        ],
    },
}

PRIORITY_AUTH_PORTALS: tuple[tuple[str, str, str], ...] = (
    ("familysearch.org", "FamilySearch", "https://www.familysearch.org/en/search/"),
    ("archion.de", "Archion", "https://www.archion.de/en/"),
    ("ancestry.com", "Ancestry", "https://www.ancestry.com/search/"),
    ("newspapers.com", "Newspapers.com", "https://www.newspapers.com/search/"),
)

DNA_AUTH_PORTALS: tuple[tuple[str, str, str], ...] = (
    ("you.23andme.com", "23andMe", "https://you.23andme.com/"),
    ("gedmatch.com", "GEDmatch", "https://www.gedmatch.com/"),
    ("familytreedna.com", "FamilyTreeDNA", "https://www.familytreedna.com/"),
)

# Other sites the owner signs in to. They raise an alert only when they have a problem.
ACCOUNT_AUTH_PORTALS: tuple[tuple[str, str, str], ...] = (
    ("fold3.com", "Fold3", "https://www.fold3.com/"),
)

_AUTH_PORTAL_META: dict[str, tuple[str, str]] = {
    origin: (label, url)
    for origin, label, url in (*PRIORITY_AUTH_PORTALS, *DNA_AUTH_PORTALS, *ACCOUNT_AUTH_PORTALS)
}

BROWSER_FAMILY_ALIASES: dict[str, str] = {
    "agy": "antigravity",
    "antigravity": "antigravity",
    "gemini": "antigravity",
    "goal": "antigravity",
    "codex": "codex",
    "cx": "codex",
    "claude": "claude",
    "cl": "claude",
    # Claude drives the owner's regular Chrome, so both names mean one set of cookies.
    "chrome": "claude",
    "mcp": "claude",
}

BROWSER_NAMES: dict[str, str] = {
    "claude": "your regular Chrome (used by Claude)",
    "codex": "the Codex Chrome profile",
    "antigravity": "the Antigravity browser pane (Gemini)",
}

# Each browser keeps its own sign-in, so these statuses are judged per browser family.
# Every other status (rate limits, bot checks, outages, blocks) belongs to the account or site.
SIGN_IN_STATUSES = {"ok", "auth_expired", "auth_recheck", "unknown"}
SIGNED_OUT_STATUSES = {"auth_expired", "auth_recheck"}
_BROWSER_FIELDS = ("status", "checked_utc", "note", "user_signed_in_utc", "auth_alert_sent_utc")
RECENT_BROWSER_HOURS = 12.0

DEFAULT_KEEPALIVE_IDLE_MINUTES: dict[str, float] = {
    "familysearch.org": 20.0,
}


VALID_BROWSER_OWNERS: frozenset[str] = frozenset(BROWSER_FAMILY_ALIASES.values())


def canonical_browser_family(owner_or_service: str | None) -> str:
    """Map an owner/service handle (e.g. 'agy-w1', 'codex-gander') to its browser profile family."""
    raw = (owner_or_service or "").strip().lower()
    if not raw:
        return ""
    if raw in BROWSER_FAMILY_ALIASES:
        return BROWSER_FAMILY_ALIASES[raw]
    head = re.split(r"[-_:/\s]+", raw, maxsplit=1)[0]
    return BROWSER_FAMILY_ALIASES.get(head, "")


def browser_name(family: str | None) -> str:
    """Name a browser family the way the owner would recognise it."""
    return BROWSER_NAMES.get(canonical_browser_family(family), "your browser")


def _archive_root_for_status_path(path: Path) -> Path:
    resolved = shared_path(path)
    return resolved.parent.parent if resolved.parent.name == "project" else resolved.parent


def _local_portals_for_status_path(path: Path) -> dict[str, Any]:
    """Load local portals.json (honoring GENEALOGY_LOCAL_STATE_DIR on the default archive while staying hermetic in temp tests)."""
    resolved = shared_path(path)
    if resolved == DEFAULT_PATH:
        return _load_local_portals(ROOT)
    archive_root = _archive_root_for_status_path(resolved)
    local_file = archive_root / ".ledger/local/portals.json"
    if not local_file.is_file():
        return {"schema_version": 1, "subscriptions": {}, "preferences": {}}
    try:
        data = json.loads(local_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"schema_version": 1, "subscriptions": {}, "preferences": {}}
    except (OSError, ValueError):
        return {"schema_version": 1, "subscriptions": {}, "preferences": {}}


def configured_browser_owner(origin_or_url: str, local_cfg: dict[str, Any] | None) -> str | None:
    """Return the configured canonical browser profile owner for `origin`, if single-owner enforcement is on."""
    prefs = (local_cfg or {}).get("preferences") or {}
    if not prefs.get("enforce_single_browser_owner"):
        return None
    canon = normalize_origin(origin_or_url)
    owners_raw = prefs.get("portal_browser_owners") or {}
    if isinstance(owners_raw, dict):
        for k, v in owners_raw.items():
            if normalize_origin(str(k)) == canon and str(v or "").strip():
                fam = canonical_browser_family(str(v))
                return fam or str(v).strip().lower()
    if canon in RATE_POLICIES or canon in _AUTH_PORTAL_META:
        mode = canonical_browser_family(str(prefs.get("browser_mode") or ""))
        if mode:
            return mode
    return None


def save_site_needs(needs: dict[str, dict[str, int]], path: Path = DEFAULT_PATH, *, now: datetime | None = None) -> None:
    """Save how many queued targets use each site, as `{origin: {"uses": n, "only": n}}`.

    `only` counts the targets that list no other site.
    """
    target = _archive_root_for_status_path(path) / SITE_NEEDS_REL
    target.parent.mkdir(parents=True, exist_ok=True)
    now_dt = now or datetime.now(timezone.utc)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"saved_utc": now_dt.isoformat(timespec="seconds"), "sites": needs}), encoding="utf-8")
    os.replace(tmp, target)


def load_site_needs(path: Path = DEFAULT_PATH, *, now: datetime | None = None) -> dict[str, dict[str, int]] | None:
    """Return the saved counts, or None when they are missing, unreadable or too old to trust."""
    try:
        data = json.loads((_archive_root_for_status_path(path) / SITE_NEEDS_REL).read_text(encoding="utf-8"))
        saved = _parse_iso(data["saved_utc"])
        if saved is None or (now or datetime.now(timezone.utc)) - saved > timedelta(hours=SITE_NEEDS_MAX_AGE_HOURS):
            return None
        return {str(o): {k: int(c.get(k, 0)) for k in ("uses", "only")} for o, c in data["sites"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def site_is_needed(origin: str, needs: dict[str, dict[str, int]] | None) -> bool:
    """Whether queued work uses the site. Without counts, only the priority sites qualify."""
    if needs is None:
        return origin in {o for o, _, _ in PRIORITY_AUTH_PORTALS}
    return (needs.get(origin) or {}).get("uses", 0) > 0


def _browser_scope(path: Path, now: datetime) -> tuple[dict[str, Any], datetime]:
    """Return the local settings and how far back past work still shows which browser a site uses."""
    since = now - timedelta(hours=RECENT_BROWSER_HOURS)
    try:
        run = json.loads((_archive_root_for_status_path(path) / ".cache/run-status.json").read_text(encoding="utf-8"))
        started, beat = _parse_iso(run.get("started_utc")), _parse_iso(run.get("heartbeat_utc"))
        if started and beat and beat >= since and run.get("phase") not in {"completed", "idle"}:
            since = min(since, started)
    except (OSError, ValueError, AttributeError):
        pass
    return _local_portals_for_status_path(path), since


def _legacy_family(origin: str, rec: dict, local_cfg: dict[str, Any]) -> str:
    """The browser an older record without `browsers` describes."""
    return (
        canonical_browser_family(rec.get("last_owner_service"))
        or canonical_browser_family(rec.get("last_owner"))
        or configured_browser_owner(origin, local_cfg)
        or ""
    )


def browsers_in_use(origin: str, rec: dict, scope: tuple[dict[str, Any], datetime], now: datetime) -> list[str]:
    """Return the browser families that will work the site next, most certain first.

    An active or waiting session decides. Otherwise it is the family that worked the site
    last, within this run or RECENT_BROWSER_HOURS, and then the configured owner.
    """
    local_cfg, since = scope
    active = rec.get("active_session")
    expires = _parse_iso(active.get("expires_utc")) if isinstance(active, dict) else None
    owners = [active.get("owner")] if expires is not None and expires > now else []
    owners += [w["owner"] for w in _prune_wait_queue(rec.get("wait_queue"), now)]
    families = list(dict.fromkeys(f for f in map(canonical_browser_family, owners) if f))
    if families:
        return families
    browsers = rec.get("browsers") or {}
    worked = [(_parse_iso(b.get("checked_utc")), f) for f, b in browsers.items() if not b.get("user_signed_in_utc")]
    worked += [
        (_parse_iso(e.get("ts_utc")), canonical_browser_family(e.get("owner")))
        for e in rec.get("usage_log") or []
        if e.get("client", "browser") == "browser" and not e.get("ignored_transition")
    ]
    last = max(((ts, f) for ts, f in worked if ts and f), default=None)
    if last and last[0] >= since:
        return [last[1]]
    if not browsers:
        family = _legacy_family(origin, rec, local_cfg)
    else:
        family = configured_browser_owner(origin, local_cfg) or (last[1] if last else next(iter(browsers)))
    family = family or canonical_browser_family((local_cfg.get("preferences") or {}).get("browser_mode"))
    return [family] if family else []


def _browser_view(origin: str, rec: dict, family: str, local_cfg: dict[str, Any], now: datetime) -> dict:
    """Return the record as one browser sees it: its own sign-in state under the shared limits.

    A browser nobody has checked reads as `unknown`, which asks for one live check.
    """
    if not family:
        return rec
    status = rec.get("status") or "unknown"
    browsers = rec.get("browsers") or {}
    own = browsers.get(family)
    if status == "rate_limited":
        pause_end = _parse_iso(rec.get("cooldown_until_utc"))
        if pause_end is None or pause_end > now or (own or {}).get("status") not in SIGNED_OUT_STATUSES:
            return rec
    elif status not in SIGN_IN_STATUSES:
        return rec
    if not browsers and (
        _legacy_family(origin, rec, local_cfg) in {"", family} or (status == "ok" and rec.get("auth_required") is False)
    ):
        return rec
    own = own or {"status": "unknown"}
    return {**rec, **{k: own.get(k) for k in _BROWSER_FIELDS}, "note": own.get("note") or ""}


def _usable_view(
    origin: str, rec: dict, scope: tuple[dict[str, Any], datetime], now: datetime, owner: str = ""
) -> tuple[str, dict]:
    """Return the caller's browser and its view, or without a caller the first browser in use that is not signed out."""
    caller = canonical_browser_family(owner)
    families = [caller] if caller else browsers_in_use(origin, rec, scope, now) or [""]
    views = [(f, _browser_view(origin, rec, f, scope[0], now)) for f in families]
    return next((v for v in views if v[1].get("status") not in SIGNED_OUT_STATUSES), views[0])


def sign_in_views(
    origin: str, rec: dict, scope: tuple[dict[str, Any], datetime], now: datetime, owner: str = ""
) -> list[tuple[str, dict]]:
    """Return the browsers to ask about: those in use and signed out, or else the one in use.

    A browser whose sign-in the owner just reported stays listed until it is checked itself.
    """
    caller = canonical_browser_family(owner)
    families = [caller] if caller else browsers_in_use(origin, rec, scope, now) or [""]
    views = {f: _browser_view(origin, rec, f, scope[0], now) for f in families}
    rows = [(f, v) for f, v in views.items() if v.get("status") in SIGNED_OUT_STATUSES] or [(families[0], views[families[0]])]
    for family in [] if caller else rec.get("browsers") or {}:
        view = _browser_view(origin, rec, family, scope[0], now)
        if family not in dict(rows) and view.get("status") == "auth_recheck" and view.get("user_signed_in_utc"):
            rows.append((family, view))
    return rows


def _record_sign_in(
    origin: str, rec: dict, prev: dict, family: str, local_cfg: dict[str, Any], now: datetime, *,
    status: str, note: str = "", reported: bool = False,
) -> dict:
    """Store one browser's sign-in state and return its state before this report.

    `prev` is the record before this report. `reported` marks the owner's word, not a live check.
    """
    before = _browser_view(origin, prev, family, local_cfg, now)
    if not family:
        return before
    if "browsers" not in rec:
        if status == "ok" and not rec.get("auth_required") and origin not in {o for o, _, _ in sign_in_portals(local_cfg)}:
            return before  # an open site has no sign-in to track
        # Keep what an older record knew about the browser it described.
        home = _legacy_family(origin, prev, local_cfg)
        known = home and prev.get("status") in SIGN_IN_STATUSES - {"unknown"}
        rec["browsers"] = {home: {k: prev[k] for k in _BROWSER_FIELDS if prev.get(k)}} if known else {}
    now_iso = now.isoformat(timespec="seconds")
    entry = {"status": status, "checked_utc": now_iso, "note": note, "user_signed_in_utc": now_iso if reported else ""}
    if before.get("status") == status == "auth_expired":
        entry["auth_alert_sent_utc"] = before.get("auth_alert_sent_utc")
    rec["browsers"][family] = {k: v for k, v in entry.items() if v}
    return before


def _alert_signed_out(origin: str, family: str, note: str, path: Path, now: datetime) -> dict[str, Any] | None:
    """Send the sign-out alert and remember it on that browser's entry."""
    res = _maybe_notify_auth_expired(origin, note=note, path=path, now=now, family=family)
    if res and res.get("sent"):
        with _portal_status_lock(path):
            data = load_status(path)
            rec = data.get("portals", {}).get(origin)
            target = (rec.get("browsers") or {}).get(family, rec) if isinstance(rec, dict) else {}
            if target.get("status") == "auth_expired":
                target["auth_alert_sent_utc"] = now.isoformat(timespec="seconds")
                save_status(data, path)
    return res


def _maybe_notify_auth_expired(
    origin: str,
    note: str,
    path: Path,
    now: datetime | None = None,
    family: str = "",
) -> dict[str, Any] | None:
    """Best-effort, deduplicated operator alert when the browser in use finds itself signed out."""
    canon = normalize_origin(origin)
    if canon not in _AUTH_PORTAL_META and canon not in RATE_POLICIES:
        return None
    if not site_is_needed(canon, load_site_needs(path, now=now)):
        return None
    now_dt = now or datetime.now(timezone.utc)
    scope = _browser_scope(path, now_dt)
    in_use = browsers_in_use(canon, load_status(path).get("portals", {}).get(canon) or {}, scope, now_dt)
    if family and in_use and family not in in_use:
        return None
    local_cfg = scope[0]
    notif_cfg = (local_cfg.get("preferences") or {}).get("notifications") or {}
    if not isinstance(notif_cfg, dict) or not notif_cfg.get("enabled"):
        return None
    label, login_url = _AUTH_PORTAL_META.get(canon, (canon, CANONICAL_RECHECK_URLS.get(canon, f"https://{canon}/")))
    try:
        from genealogy_harness.engine import session_guard

        archive_root = _archive_root_for_status_path(path)
        return session_guard.notify_auth_expired(
            canon,
            label=label,
            login_url=login_url,
            note=note,
            browser=family,
            browser_label=browser_name(family) if family else "",
            notifications_cfg=notif_cfg,
            state_dir=archive_root / ".cache/session-guard",
            now=now,
        )
    except Exception:
        return None


def evaluate_keepalive(
    path: Path = DEFAULT_PATH,
    *,
    origins: list[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Identify signed-in short-TTL portals that are idle long enough for a 0-query keepalive ping."""
    now_dt = now or datetime.now(timezone.utc)
    data = load_status(path)
    portals = data.get("portals", {})
    scope = _browser_scope(path, now_dt)
    local_cfg = scope[0]
    prefs = local_cfg.get("preferences") or {}

    thresholds: dict[str, float] = dict(DEFAULT_KEEPALIVE_IDLE_MINUTES)
    custom = prefs.get("keepalive_idle_minutes")
    if isinstance(custom, dict):
        for k, v in custom.items():
            try:
                thresholds[normalize_origin(str(k))] = float(v)
            except (TypeError, ValueError):
                continue

    selected = (
        [normalize_origin(o) for o in origins]
        if origins
        else sorted(k for k, v in thresholds.items() if v > 0)
    )

    due: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for origin in selected:
        thresh = float(thresholds.get(origin, 0.0) or 0.0)
        if thresh <= 0:
            continue
        family, rec = _usable_view(origin, portals.get(origin) or {}, scope, now_dt)
        status = str(rec.get("status") or "unknown").lower()
        if status != "ok":
            skipped.append({"origin": origin, "reason": f"status={status}"})
            continue
        active = rec.get("active_session")
        active_dt = _parse_iso(active.get("expires_utc")) if isinstance(active, dict) else None
        if isinstance(active, dict) and active_dt is not None and active_dt > now_dt:
            skipped.append({"origin": origin, "reason": "active_session"})
            continue
        cd_dt = _parse_iso(rec.get("cooldown_until_utc"))
        if cd_dt is not None and cd_dt > now_dt:
            skipped.append({"origin": origin, "reason": "cooldown_active"})
            continue

        last_candidates = [_parse_iso(rec.get("last_browser_ok_utc"))]
        usage_log = rec.get("usage_log") if isinstance(rec.get("usage_log"), list) else []
        for entry in reversed(usage_log):
            if (
                isinstance(entry, dict)
                and entry.get("status") == "ok"
                and not entry.get("ignored_transition")
                and str(entry.get("client") or "browser") == "browser"
            ):
                last_candidates.append(_parse_iso(entry.get("ts_utc")))
                break
        if not any(last_candidates):
            last_candidates.append(_parse_iso(rec.get("checked_utc")))
        last_dt = max((dt for dt in last_candidates if dt is not None), default=None)
        if last_dt is None:
            skipped.append({"origin": origin, "reason": "never_checked"})
            continue

        idle_min = max(0.0, (now_dt - last_dt).total_seconds() / 60.0)
        ttl_min = float(rec.get("ttl_hours", 6.0) or 6.0) * 60.0
        if idle_min >= ttl_min:
            skipped.append({"origin": origin, "reason": "ttl_expired_use_auth_preflight"})
            continue
        if idle_min < thresh:
            skipped.append({"origin": origin, "reason": f"fresh ({round(idle_min, 1)}m < {thresh}m)"})
            continue

        url = CANONICAL_RECHECK_URLS.get(origin) or _AUTH_PORTAL_META.get(origin, (origin, f"https://{origin}/"))[1]
        owner_fam = family or configured_browser_owner(origin, local_cfg)
        owner_tag = owner_fam or "warm"
        due.append(
            {
                "origin": origin,
                "url": url,
                "idle_minutes": round(idle_min, 1),
                "threshold_minutes": thresh,
                "browser_owner": owner_fam,
                "action": (
                    f"Reserve a metered slot (`start-session {origin} --owner <run> --queries 1`), "
                    f"reload {url} once in the {owner_tag} browser (0 searches), then run "
                    f"`record-usage {origin} --queries 0 --owner <run> --session-id <sid> --status ok --note keepalive`"
                ),
            }
        )

    return {
        "checked_utc": now_dt.isoformat(timespec="seconds"),
        "due": due,
        "skipped": skipped,
    }


def sign_in_portals(local_cfg: dict[str, Any] | None = None) -> list[tuple[str, str, str]]:
    """Every site the owner signs in to: the built-in lists plus active local subscriptions."""
    rows = {origin: (origin, label, url) for origin, (label, url) in _AUTH_PORTAL_META.items()}
    for name, sub in ((local_cfg or {}).get("subscriptions") or {}).items():
        origin = normalize_origin(str(name))
        if origin and origin not in rows and isinstance(sub, dict) and sub.get("active", True):
            rows[origin] = (origin, origin, CANONICAL_RECHECK_URLS.get(origin, f"https://{origin}/"))
    return list(rows.values())


def _current_status(rec: dict, now: datetime, origin: str) -> tuple[str, datetime | None]:
    """Return the status in effect now and the end of its cooldown."""
    cooldown = _parse_iso(rec.get("cooldown_until_utc"))
    if rec.get("status") == "turnstile":
        cooldown = _turnstile_effective_cooldown(rec, cooldown, origin=origin) or cooldown
    elif rec.get("status") == "down":
        cooldown = _down_effective_cooldown(rec, cooldown) or cooldown
    return _effective_status(rec, now, cooldown, origin=origin), cooldown


def due_rechecks(
    path: Path = DEFAULT_PATH,
    *,
    waiting: Iterable[str] = (),
    now: datetime | None = None,
    owner: str = "",
) -> list[dict[str, Any]]:
    """List sites that need one live page load before anyone treats them as closed.

    Covers sign-in sites that queued work uses and whose pause has ended, plus any site
    where the owner just reported signing in. `waiting` names sites with waiting targets,
    so it also catches one whose last good check has expired. A row is `held` once it has
    been due for RECHECK_GRACE_MINUTES and nobody has checked it or put it off with a
    reason. Blocked sites never appear: a block is a decision, not a pause. Each row names
    the `browser` that must do the check. `owner` limits the list to that caller's browser.
    """
    now_dt = now or datetime.now(timezone.utc)
    portals = load_status(path).get("portals", {})
    scope = _browser_scope(path, now_dt)
    sites = {o: (label, url) for o, label, url in sign_in_portals(scope[0])}
    waiting_set = {normalize_origin(o) for o in waiting}
    needs = load_site_needs(path, now=now_dt)
    rows: list[dict[str, Any]] = []
    checks = [
        (origin, family, rec)
        for origin in [*sites, *sorted(waiting_set - set(sites))]
        if isinstance(portals.get(origin), dict)
        for family, rec in sign_in_views(origin, portals[origin], scope, now_dt, owner)
    ]
    for origin, family, rec in checks:
        status, cooldown = _current_status(rec, now_dt, origin)
        reported = status == "auth_recheck" and bool(rec.get("user_signed_in_utc"))
        if not reported and origin not in waiting_set and not site_is_needed(origin, needs):
            continue
        checked = _parse_iso(rec.get("checked_utc"))
        if status == "turnstile_recheck":
            due, reason = cooldown, "the pause after its last bot check has ended"
        elif status == "down_recheck":
            due, reason = cooldown, "the pause after its last outage has ended"
        elif reported:
            due, reason = _parse_iso(rec["user_signed_in_utc"]), "you reported signing in"
        elif status == "auth_recheck":
            due = checked + timedelta(hours=DEFAULT_AUTH_RECHECK_HOURS) if checked else None
            reason = "it was signed out when last checked"
        elif origin in waiting_set and evaluate_portals(origins=[origin], path=path, now=now_dt, owner=family)["stale"]:
            status = "check_lapsed"
            ttl_end = checked + timedelta(hours=float(rec.get("ttl_hours", 6) or 6)) if checked else None
            due = max((d for d in (ttl_end, cooldown) if d is not None), default=None)
            reason = "its last good check has expired" if checked else "nobody has checked it in that browser yet"
        else:
            continue
        put_off = rec.get("recheck_put_off") or {}
        until, since = _parse_iso(put_off.get("until_utc")), _parse_iso(put_off.get("set_utc"))
        # A newer check or a reported sign-in cancels an older decision to wait.
        waiting_by_choice = bool(until and until > now_dt and since and (checked is None or since >= checked))
        overdue = max(0.0, (now_dt - due).total_seconds() / 60.0) if due else 0.0
        label, url = sites.get(origin, (origin, CANONICAL_RECHECK_URLS.get(origin, f"https://{origin}/")))
        rows.append(
            {
                "origin": origin,
                "label": label,
                "url": url,
                "browser": family,
                "browser_label": browser_name(family),
                "kind": status,
                "reason": reason,
                "due_utc": due.isoformat(timespec="seconds") if due else None,
                "overdue_minutes": round(overdue, 1),
                "put_off_until_utc": until.isoformat(timespec="seconds") if waiting_by_choice and until else None,
                "put_off_reason": str(put_off.get("reason") or "") if waiting_by_choice else "",
                "waiting_targets": ((needs or {}).get(origin) or {}).get("uses", 0),
                "held": overdue >= RECHECK_GRACE_MINUTES and not waiting_by_choice,
            }
        )
    return sorted(rows, key=lambda r: (not r["held"], -r["overdue_minutes"], r["origin"]))


def put_off_recheck(
    origin: str,
    reason: str,
    *,
    hours: float = 6.0,
    path: Path = DEFAULT_PATH,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record why a due recheck is waiting, so it stops holding browser work."""
    canon = normalize_origin(origin)
    if not reason.strip():
        raise ValueError("Give a reason for putting off the recheck")
    if not 0 < hours <= MAX_RECHECK_PUT_OFF_HOURS:
        raise ValueError(f"Hours must be above 0 and at most {MAX_RECHECK_PUT_OFF_HOURS:g}")
    now_dt = now or datetime.now(timezone.utc)
    with _portal_status_lock(path):
        data = load_status(path)
        rec = data.setdefault("portals", {}).get(canon)
        if not isinstance(rec, dict):
            raise ValueError(f"No recorded status for {canon}")
        rec["recheck_put_off"] = {
            "reason": reason.strip(),
            "set_utc": now_dt.isoformat(timespec="seconds"),
            "until_utc": (now_dt + timedelta(hours=hours)).isoformat(timespec="seconds"),
        }
        save_status(data, path)
        return dict(rec["recheck_put_off"], origin=canon)


def auth_preflight(
    path: Path = DEFAULT_PATH,
    *,
    include_dna: bool = False,
    stale_ok_hours: float | None = None,
    stale_auth_hours: float = 1.0,
    now: datetime | None = None,
    owner: str = "",
) -> dict[str, Any]:
    """Check sign-in status right before a run starts.

    Priority portals always appear. Any other sign-in site appears when it has a problem.
    A signed-out site asks for the owner only when queued work uses it. The rest go in
    `signed_out_idle`. Each row names the `browser` it is about: the one that will work the
    site, or the caller's own when `owner` is given.

    Returns structured `action_required`, `verify_live`, `deferred`, and `ready` lists so
    the agent can immediately tell the user on turn 1 whether any portal login
    action item exists before launching an overnight/timed run.
    """
    now_dt = now or datetime.now(timezone.utc)
    targets = list(PRIORITY_AUTH_PORTALS) + (list(DNA_AUTH_PORTALS) if include_dna else [])
    data = load_status(path)
    raw_portals = data.get("portals", {})
    scope = _browser_scope(path, now_dt)
    views = {
        row[0]: sign_in_views(row[0], raw_portals.get(row[0]) or {}, scope, now_dt, owner)
        for row in [*targets, *sign_in_portals(scope[0])]
    }
    listed = {o for o, _, _ in targets}
    for row in sign_in_portals(scope[0]):
        if row[0] not in listed and any(_current_status(rec, now_dt, row[0])[0] in {
            "auth_expired", "auth_recheck", "turnstile_recheck", "down_recheck",
        } for _, rec in views[row[0]]):
            targets.append(row)
    origins = [o for o, _, _ in targets]
    needs = load_site_needs(path, now=now_dt)
    signed_out_idle: list[dict[str, Any]] = []
    action_required: list[dict[str, Any]] = []
    verify_live: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    ready: list[dict[str, Any]] = []

    for origin, label, login_url, family, rec in [(*t, *view) for t in targets for view in views[t[0]]]:
        ev = evaluate_portals(origins=[origin], path=path, now=now_dt, owner=family)
        eval_row = next(iter(ev["needs_user"]), None) or next(({"status": r["kind"]} for r in ev["recheck_due"]), {})
        eff_status = str(eval_row.get("status") or rec.get("status") or "unknown").lower()
        note = str(eval_row.get("note") or rec.get("note") or "").strip()
        checked_raw = str(rec.get("checked_utc") or "").strip()
        age_hours: float | None = None
        if checked_raw:
            try:
                checked_dt = datetime.fromisoformat(checked_raw.replace("Z", "+00:00"))
                age_hours = round(max(0.0, (now_dt - checked_dt).total_seconds()) / 3600.0, 1)
            except ValueError:
                age_hours = None

        entry = {
            "origin": origin,
            "label": label,
            "login_url": login_url,
            "browser": family,
            "browser_label": browser_name(family),
            "status": eff_status,
            "note": note,
            "user_signed_in_utc": rec.get("user_signed_in_utc"),
            "checked_age_hours": age_hours,
            "waiting_targets": None if needs is None else (needs.get(origin) or {}).get("uses", 0),
            "only_here_targets": None if needs is None else (needs.get(origin) or {}).get("only", 0),
        }
        ttl_hours = float(rec.get("ttl_hours", 6.0) or 6.0)
        eff_stale_ok = ttl_hours if stale_ok_hours is None else float(stale_ok_hours)
        cd_raw = eval_row.get("cooldown_until_utc") or rec.get("cooldown_until_utc")
        cd_dt = _parse_iso(cd_raw)
        if eff_status in {"turnstile", "cooldown", "down", "rate_limited"} or (
            eff_status == "blocked" and cd_dt is not None and cd_dt > now_dt
        ):
            entry["cooldown_until_utc"] = cd_raw
            entry["action"] = "Wait for the portal cooldown or availability to change"
            deferred.append(entry)
        elif (
            eff_status in {"auth_expired", "auth_recheck"}
            and not rec.get("user_signed_in_utc")
            and not site_is_needed(origin, needs)
        ):
            entry["action"] = "None. No queued work uses this site"
            signed_out_idle.append(entry)
        elif eff_status == "turnstile_recheck":
            entry["action"] = f"Run one live check on {login_url} after the expired security cooldown"
            verify_live.append(entry)
        elif eff_status in {"auth_expired", "blocked"}:
            if age_hours is None or age_hours >= stale_auth_hours:
                entry["action"] = (
                    f"Run 1-probe live browser check on {login_url} before asking user "
                    f"(cached {eff_status} is {age_hours if age_hours is not None else '?'}h old)"
                )
                verify_live.append(entry)
            else:
                entry["action"] = (
                    f"Sign in to {label} at {login_url} with {browser_name(family)}"
                    if eff_status == "auth_expired"
                    else f"Clear {eff_status} check on {label} at {login_url}"
                )
                action_required.append(entry)
        elif eff_status in {"auth_recheck", "down_recheck", "recheck", "unknown"} or (
            eff_status == "ok" and (age_hours is None or age_hours >= eff_stale_ok)
        ):
            entry["action"] = f"Run 1-probe live browser auth check on {login_url}"
            verify_live.append(entry)
        else:
            ready.append(entry)

    keepalive = evaluate_keepalive(path=path, origins=origins, now=now_dt)
    local_cfg = scope[0]
    return {
        "checked_utc": now_dt.isoformat(),
        "has_user_action": bool(action_required),
        "action_required": action_required,
        "verify_live": verify_live,
        "deferred": deferred,
        "signed_out_idle": signed_out_idle,
        "ready": ready,
        "keepalive_due": keepalive["due"],
        "enforce_single_browser_owner": bool((local_cfg.get("preferences") or {}).get("enforce_single_browser_owner")),
    }


def normalize_origin(origin_or_url: str) -> str:
    raw = (origin_or_url or "").strip().lower()
    if "://" in raw:
        host = (urlparse(raw).hostname or "").lower()
    else:
        host = raw.split("/", 1)[0].split(":", 1)[0].lower()
    return ORIGIN_ALIASES.get(host, host)


def get_rate_policy(origin_or_url: str) -> dict | None:
    canon = normalize_origin(origin_or_url)
    pol = RATE_POLICIES.get(canon)
    return dict(pol) if pol else None


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


WAIT_QUEUE_TTL_MINUTES = 60
ANTI_CHAIN_YIELD_WINDOW_MINUTES = 15
_KNOWN_SERVICE_PREFIXES = ("agy", "codex", "claude", "gemini", "bt")

# TCP-style AIMD adaptive rate control (Jacobson 1988):
# Run at full 1.0x speed normally; multiplicatively decrease on real 429/Turnstile hits;
# additively recover back to 1.0x on each subsequent clean `ok` session.
AIMD_DECREASE_FACTOR = 0.65
AIMD_INCREASE_STEP = 0.20
AIMD_MIN_SCALE = 0.35


def _aimd_scale(rec: dict) -> float:
    raw = rec.get("aimd_scale")
    if raw is None:
        return 1.0
    try:
        return max(AIMD_MIN_SCALE, min(1.0, round(float(raw), 2)))
    except (TypeError, ValueError):
        return 1.0


def _rate_limit_cooldown_minutes(policy: dict, consecutive_hits: int) -> float:
    """Progressive exponential backoff on consecutive HTTP 429s; falls back to cooldown_after_429_hours."""
    schedule = policy.get("cooldown_after_429_minutes")
    if isinstance(schedule, (list, tuple)) and schedule:
        idx = min(max(1, int(consecutive_hits)) - 1, len(schedule) - 1)
        return float(schedule[idx])
    return float(policy.get("cooldown_after_429_hours", 6)) * 60.0


def _service_of_owner(owner: str | None) -> str:
    """Normalize an owner handle (e.g. 'agy-w1', 'codex-4h-foo') to its cooperating service key."""
    raw = (owner or "").strip().lower()
    if not raw:
        return ""
    head = re.split(r"[-_:/\s]+", raw, maxsplit=1)[0]
    if head in _KNOWN_SERVICE_PREFIXES:
        return head
    return raw


@contextmanager
def _portal_status_lock(path: Path) -> Iterator[None]:
    """Cooperative file lock guarding read-modify-write updates to portal-status.json across harnesses."""
    path = shared_path(path)
    lock_path = path.parent / f".{path.name}.lock"
    with _exclusive_lock(lock_path):
        yield


def _prune_wait_queue(wait_queue: list[dict] | None, now: datetime) -> list[dict]:
    if not isinstance(wait_queue, list):
        return []
    cutoff = now - timedelta(minutes=WAIT_QUEUE_TTL_MINUTES)
    kept: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in wait_queue:
        if not isinstance(item, dict):
            continue
        ts = _parse_iso(item.get("ts_utc"))
        if ts is None or ts < cutoff:
            continue
        owner = str(item.get("owner") or "").strip()
        svc = str(item.get("service") or _service_of_owner(owner)).strip()
        if not owner or not svc:
            continue
        key = (svc, owner)
        if key in seen:
            continue
        seen.add(key)
        kept.append({"owner": owner, "service": svc, "ts_utc": ts.isoformat(timespec="seconds")})
    return kept


def load_status(path: Path = DEFAULT_PATH) -> dict:
    path = shared_path(path)
    if not path.is_file():
        template = path.parent / "portal-status.template.json"
        if template.is_file():
            try:
                data = json.loads(template.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("portals"), dict):
                    data.setdefault("schema_version", 1)
                    data["updated_utc"] = datetime.now(timezone.utc).isoformat()
                    return data
            except (OSError, ValueError):
                pass
        return {"schema_version": 1, "updated_utc": datetime.now(timezone.utc).isoformat(), "portals": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_status(data: dict, path: Path = DEFAULT_PATH) -> None:
    path = shared_path(path)
    data["updated_utc"] = datetime.now(timezone.utc).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
    try:
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _prune_usage_log(usage_log: list[dict], now: datetime, keep_days: int = 7) -> list[dict]:
    cutoff = now - timedelta(days=keep_days)
    kept: list[dict] = []
    for item in usage_log:
        dt = _parse_iso(item.get("ts_utc"))
        if dt is not None and dt >= cutoff:
            kept.append(item)
    return kept


def _usage_totals(usage_log: list[dict], now: datetime) -> tuple[int, int]:
    hour_cutoff = now - timedelta(hours=1)
    day_cutoff = now - timedelta(hours=24)
    last_hour = 0
    last_24h = 0
    for item in usage_log:
        dt = _parse_iso(item.get("ts_utc"))
        if dt is None:
            continue
        q = int(item.get("queries", 0))
        if dt >= day_cutoff:
            last_24h += q
        if dt >= hour_cutoff:
            last_hour += q
    return last_hour, last_24h


def _burst_wait(usage_log: list[dict], cap: int, now: datetime, minutes: int = 10) -> tuple[int, datetime | None]:
    """Queries recorded in the last `minutes`, and when that total falls below `cap` (None if it already is)."""
    window = timedelta(minutes=minutes)
    hits = sorted(
        (dt, int(item.get("queries", 0)))
        for item in usage_log
        if (dt := _parse_iso(item.get("ts_utc"))) is not None and dt > now - window
    )
    total = left = sum(q for _, q in hits)
    until = None
    for dt, q in hits:
        if left < cap:
            break
        left -= q
        until = dt + window
    return total, until


def render_prompt_guardrail(origin: str, max_queries: int, policy: dict, session_allowance: int | None = None) -> str:
    """Return a concise, strict pacing contract block to paste into browser subagent prompts."""
    canon = normalize_origin(origin)
    delay = policy["min_delay_seconds"]
    jitter = policy.get("recommended_jitter_seconds", f"{delay}-{delay + 7}")
    forbidden = "; ".join(policy.get("forbidden_patterns", []))
    lines = [
        f"STRICT PORTAL RATE-LIMIT CONTRACT ({origin}):",
        # `max_queries` is what THIS request reserved, which is 1 when the caller asked for
        # no particular number (e.g. `portal_status.py budget`). Rendering that alone told
        # workers they had a single query left on a portal that allowed sixty, and at least
        # one wave under-researched because of it. Show the session allowance whenever it is
        # larger than the reservation.
        (
            f"- Hard query cap for this entire session: <= {max_queries} tool/search submissions or pedigree page loads (dashboard check = 0)."
            if not session_allowance or session_allowance <= max_queries
            else (
                f"- Query budget: this request reserved {max_queries}, but THIS SESSION IS ALLOWED UP TO {session_allowance} "
                f"tool/search submissions or pedigree page loads (dashboard check = 0). Reserve what you will actually use: "
                f"opening a record detail page is one of these and is usually worth it."
            )
        ),
        f"- Mandatory human-paced throttle: wait at least {delay} seconds (prefer {jitter}s varied pause) BEFORE every navigation, form submission, or next-page click.",
        *(
            [f"- Never make more than {policy['max_queries_per_10_minutes']} loads in any 10 minutes."]
            if policy.get("max_queries_per_10_minutes")
            else []
        ),
        f"- Single-tab serial access only (max_concurrent={policy['max_concurrent']}); NEVER open extra tabs or fire parallel requests.",
        f"- Prefer single-page high-leverage views/exports; FORBIDDEN: {forbidden or 'automated polling or burst loops'}.",
        "- IMMEDIATE HARD STOP: if you observe HTTP 429, HTTP 403, any rate-limit/bot/security banner, CAPTCHA/Turnstile, or repeated slow error, STOP IMMEDIATELY without retrying, do not refresh, and report the exact message so cooldown can be logged.",
        "- NO BOT-CHECK REGEXES IN CLICK SCRIPTS (host static-filter guard): NEVER put anti-bot keywords (`turnstile`, `captcha`, `cloudflare`, `verify you are human`, `recaptcha`, `hcaptcha`) inside any Playwright `script` that calls `.click()` — the host static safety filter rejects `.click()` + those strings in 0ms before navigation as false-positive `BOT_CHECK_DETECTED`. Return plain `{status, url, title, text: bodyText.slice(0, 800)}` and inspect for challenges in your model turn.",
        "- For an ordinary sign-in redirect, follow Portal sign-in recovery in project/agent-workflow.md.",
    ]
    if canon == "newspapers.com":
        lines.append(
            f"- Query boolean limit: Newspapers.com rejects >{NEWSPAPERS_MAX_OR_OPERATORS} OR operators "
            f"('Keyword contains too many OR operators'); keep <={NEWSPAPERS_SAFE_OR_OPERATORS} OR clauses per query "
            "(validate/split via `genealogy portals check-query`)."
        )
    elif canon == "fold3.com":
        lines.append(
            "- Image endpoint broken: `img.fold3.com` returns CORS `WildcardOriginNotAllowed` on DeepZoom viewer tiles "
            "and HTTP 500 on JPG downloads. Use Fold3 ONLY for search/index & NARA catalog metadata discovery (publication/roll/page/URL); "
            "NEVER attempt image downloads or tile scraping on `img.fold3.com` — pull scans from open NARA/Internet Archive or another mirror instead."
        )
    elif canon == "gedmatch.com":
        lines.append(
            "- Broken GEDCOM pedigree endpoints: NEVER chain `individual_detail` -> `GEDCOM/pedigree_graph.php` "
            "(throws JS `apextree` `endsWith` TypeError) or `GEDCOM/pedigree_text.php` (returns server `(64) ERROR: Database read error` on privatized/HIDDEN roots such as `I01`); "
            "inspect at most 1 GEDCOM detail page or pivot directly to `People Who Match Both` / `One-to-Many` / `Surname` search."
        )
    elif canon == "ancestry.com":
        lines.extend(
            [
                "- Single-shard concurrency limit: run <= 1 Ancestry browser shard at a time "
                "(2+ concurrent shards trigger shared-session HTTP 429 on `www.ancestry.com/search/`); "
                "merge Ancestry search targets into 1 sequential shard and pace yearbook pagination.",
                "- Search query URLs: Use the search form UI instead of hand-assembling double-underscore "
                "location URL parameters (e.g., `birth=1890__example+place` triggers HTTP 500).",
            ]
        )
    elif canon == "familysearch.org":
        lines.extend(
            [
                "- Single-session concurrency limit: <= 1 FamilySearch browser shard at a time "
                "(2 concurrent shards kick both back to `ident.familysearch.org`).",
                "- Full-Text Search pacing: Keep FTS queries simple <= 2 terms, avoid multi-clause OR queries, "
                "pace >= 4s between FTS calls.",
                "- Catalog/film-first vs. indexed personas search: Prefer direct Catalog/DGS film URLs over "
                "`/search/record/results?count=100` (`/service/search/hr/v2/personas`), which throttles to HTTP 429 "
                "far earlier; if indexed search is unavoidable, keep `count<=20` and pace >= 2s between queries.",
                "- For an ordinary sign-in page at `ident.familysearch.org`, recover sign-in in the same session. "
                "If recovery fails, report the catalog/film locator and actual images inspected "
                "(zero if the viewer never opened) and record usage with `--status auth_expired`.",
                "- `blob:` Download fallback: FamilySearch `?view=explore` and `?view=index` Download buttons "
                "emit in-memory `blob:` URLs that may not write a native file in embedded browsers. "
                "Click Download in case a direct file lands AND always capture clean zoomed full-page screenshots "
                "of every positive primary record.",
                "- Single-film 'Image Restricted' / 'unavailable for online viewing' notices are film-level offline walls ONLY: "
                "NEVER record `--status blocked` on `familysearch.org` for a single restricted film (record `--status ok` and log "
                "the restricted film in coverage/backlog so other FamilySearch films stay unblocked).",
                "- Single-tab & endpoint hygiene: close any extra/stale FamilySearch tabs before recycling a worker "
                "(2 open tabs cause OAuth token kicks to `ident.familysearch.org` + HTTP 429s); avoid `/en/library/books/` "
                "(triggers `rms/group-service` 403/Turnstile) and prefer direct DGS/ARK film URLs over Catalog v3 searches.",
                "- Session longevity: when signing in on `ident.familysearch.org`, ensure 'Keep me signed in for 2 weeks' is checked; "
                "between waves during long runs, perform a 0-query keepalive reload on `https://www.familysearch.org/en/search/` "
                "whenever `portal_status.py keepalive-due` flags it.",
            ]
        )
    return "\n".join(lines)


NEWSPAPERS_MAX_OR_OPERATORS = 4
NEWSPAPERS_SAFE_OR_OPERATORS = 3
_QUOTED_PHRASE_RE = re.compile(r'"[^"]*"')
_STANDALONE_OR_RE = re.compile(r"(?<![A-Za-z0-9_])OR(?![A-Za-z0-9_])")


def _mask_quoted_phrases(query: str) -> tuple[str, list[str]]:
    phrases: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        idx = len(phrases)
        phrases.append(match.group(0))
        return f"\x00Q{idx}\x00"

    return _QUOTED_PHRASE_RE.sub(_repl, query), phrases


def _unmask_quoted_phrases(text: str, phrases: list[str]) -> str:
    for idx, phrase in enumerate(phrases):
        text = text.replace(f"\x00Q{idx}\x00", phrase)
    return text


def count_newspapers_or_operators(query: str) -> int:
    """Count standalone boolean `OR` operators outside double-quoted phrases."""
    masked, _ = _mask_quoted_phrases((query or "").strip())
    return len(_STANDALONE_OR_RE.findall(masked))


def _split_top_level_or(masked: str) -> list[str]:
    """Split a masked query string on `OR` operators at parenthesis depth 0."""
    parts: list[str] = []
    depth = 0
    start = 0
    i = 0
    n = len(masked)
    while i < n:
        ch = masked[i]
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif depth == 0 and masked[i : i + 2] == "OR":
            prev_ok = i == 0 or not (masked[i - 1].isalnum() or masked[i - 1] == "_")
            next_ok = i + 2 == n or not (masked[i + 2].isalnum() or masked[i + 2] == "_")
            if prev_ok and next_ok:
                parts.append(masked[start:i].strip())
                i += 2
                start = i
                continue
        i += 1
    parts.append(masked[start:].strip())
    return [p for p in parts if p]


def _find_outer_or_groups(masked: str) -> list[tuple[int, int, str]]:
    """Return `(start, end, inner)` spans for top-level parenthesized groups containing `OR`."""
    groups: list[tuple[int, int, str]] = []
    depth = 0
    open_idx = -1
    for idx, ch in enumerate(masked):
        if ch == "(":
            if depth == 0:
                open_idx = idx
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
            if depth == 0 and open_idx >= 0:
                inner = masked[open_idx + 1 : idx]
                if _STANDALONE_OR_RE.search(inner):
                    groups.append((open_idx, idx + 1, inner))
                open_idx = -1
    return groups


def split_newspapers_query(query: str, *, max_or: int = NEWSPAPERS_SAFE_OR_OPERATORS) -> list[str]:
    """Split a Newspapers.com boolean query so every chunk has `<= max_or` `OR` operators (FRIC-180)."""
    if max_or < 0:
        raise ValueError("max_or must be >= 0")
    cleaned = re.sub(r"\s+", " ", (query or "").strip())
    if not cleaned:
        return []
    if count_newspapers_or_operators(cleaned) <= max_or:
        return [cleaned]

    masked, phrases = _mask_quoted_phrases(cleaned)

    def _split_masked(expr: str) -> list[str]:
        expr = expr.strip()
        total_ors = len(_STANDALONE_OR_RE.findall(expr))
        if total_ors <= max_or:
            return [expr]

        top_terms = _split_top_level_or(expr)
        if len(top_terms) > 1:
            step = max(1, max_or + 1)
            out: list[str] = []
            for idx in range(0, len(top_terms), step):
                joined = " OR ".join(top_terms[idx : idx + step])
                out.extend(_split_masked(joined))
            return out

        groups = _find_outer_or_groups(expr)
        if not groups:
            return [expr]
        # Pick the parenthesized group with the highest internal OR count
        best = max(groups, key=lambda g: len(_STANDALONE_OR_RE.findall(g[2])))
        g_start, g_end, g_inner = best
        alts = _split_top_level_or(g_inner)
        if len(alts) <= 1:
            # Nested parentheses inside the group: split inner expression while preserving outer wrapper
            prefix = expr[:g_start]
            suffix = expr[g_end:]
            out = []
            for sub in _split_masked(g_inner):
                wrapped = f"({sub})" if _STANDALONE_OR_RE.search(sub) else sub
                out.extend(_split_masked(f"{prefix}{wrapped}{suffix}".strip()))
            return out

        group_ors = len(alts) - 1
        other_ors = total_ors - group_ors
        if other_ors < max_or:
            chunk_size = (max_or - other_ors) + 1
        else:
            chunk_size = max(1, min(len(alts) - 1, (max_or // 2) + 1 if max_or >= 1 else 1))
        prefix = expr[:g_start]
        suffix = expr[g_end:]
        out = []
        for idx in range(0, len(alts), chunk_size):
            chunk = alts[idx : idx + chunk_size]
            frag = f"({' OR '.join(chunk)})" if len(chunk) > 1 else chunk[0]
            candidate = re.sub(r"\s+", " ", f"{prefix}{frag}{suffix}".strip())
            out.extend(_split_masked(candidate))
        return out

    raw_chunks = _split_masked(masked)
    results: list[str] = []
    for ch in raw_chunks:
        restored = re.sub(r"\s+", " ", _unmask_quoted_phrases(ch, phrases)).strip()
        if restored and restored not in results:
            results.append(restored)
    return results


def validate_newspapers_query(
    query: str,
    *,
    max_or: int = NEWSPAPERS_MAX_OR_OPERATORS,
    split_max_or: int = NEWSPAPERS_SAFE_OR_OPERATORS,
) -> dict:
    """Validate a Newspapers.com query against the >4 OR limit and emit safe split queries if needed."""
    cleaned = re.sub(r"\s+", " ", (query or "").strip())
    or_count = count_newspapers_or_operators(cleaned)
    valid = bool(cleaned) and or_count <= max_or
    reason = None
    if not cleaned:
        reason = "empty query"
    elif or_count > max_or:
        reason = (
            f"Query contains {or_count} OR operators (Newspapers.com rejects >{max_or} OR operators; "
            f"split into <={split_max_or} OR clauses per query)"
        )
    suggested = [cleaned] if valid else split_newspapers_query(cleaned, max_or=split_max_or)
    return {
        "origin": "newspapers.com",
        "query": cleaned,
        "valid": valid,
        "or_count": or_count,
        "max_or": max_or,
        "safe_split_max_or": split_max_or,
        "reason": reason,
        "suggested_queries": suggested,
    }


COOLDOWN_TIMER_GUIDANCE = (
    "When waiting on a portal cooldown or overnight wakeup, ALWAYS schedule the timer with "
    "TimerCondition='never' (NEVER 'any' while subagents are active) and verify active timers "
    "via manage_task(action='list') before ending the turn (FRIC-307)."
)

_BROWSER_PIPE_ERROR_RE = re.compile(
    r"(?:"
    r"native\s+pipe(?:\s+path)?(?:\s+is)?\s+unavailable|"
    r"in[- ]app\s+browser.*unavailable|"
    r"cua\s+iab.*(?:unavailable|failed|could\s+not\s+open)|"
    r"conversation\s+is\s+not\s+open\s+in\s+any\s+hub\s+window|"
    r"browser\s+adapter.*(?:pipe|unavailable)|"
    r"failed\s+to\s+start\s+helper.*(?:no such file or directory|ENOENT)|"
    r"broken\s+pipe.*browser"
    r")",
    re.I,
)

_CHROME_STATE_CHANGED_RE = re.compile(
    r"(?:"
    r"changed[- ]app(?:\s+state)?|"
    r"user\s+changed\s+the\s+app|"
    r"native\s+chrome.*(?:state\s+changed|rejected|window\s+changed)|"
    r"desktop\s+chrome.*changed|"
    r"named\s+chrome\s+(?:tab|browser).*unavailable|"
    r"native_chrome_state_changed|"
    r"desktop_chrome_focus_contention"
    r")",
    re.I,
)

_SCREEN_STREAM_FAILURE_RE = re.compile(
    r"(?:"
    r"screencapturekit|"
    r"screen\s+stream.*(?:fail|interrupt|unavailable)|"
    r"audio/video\s+capture\s+failure|"
    r"native_screen_stream_interruption"
    r")",
    re.I,
)

_CUA_ROUND_LIMIT_RE = re.compile(
    r"(?:"
    r"(?:10\s+)?interaction[- ]round\s+limit|"
    r"action\s+round\s+limit|"
    r"cua_ax_action_round_limit"
    r")",
    re.I,
)


def diagnose_browser_pipe(
    error_text: str = "",
    *,
    pipe_path: str | None = None,
    env: dict[str, str] | None = None,
) -> dict:
    """Classify native browser pipe / desktop CUA failures and recommend fallback (FRIC-340/344/367-369)."""
    env_map = env if env is not None else dict(os.environ)
    raw_err = (error_text or "").strip()
    candidate_pipe = (
        (pipe_path or "").strip()
        or env_map.get("CODEX_BROWSER_PIPE", "").strip()
        or env_map.get("IAB_NATIVE_PIPE", "").strip()
    )
    matched_err = bool(raw_err and _BROWSER_PIPE_ERROR_RE.search(raw_err))
    pipe_missing = bool(candidate_pipe and not Path(candidate_pipe).exists())
    unavailable = matched_err or pipe_missing

    if unavailable:
        reasons: list[str] = []
        if matched_err:
            reasons.append("matched native browser pipe / headless adapter unavailability signature")
        if pipe_missing:
            reasons.append(f"configured native pipe path does not exist: {candidate_pipe}")
        return {
            "browser_pipe_available": False,
            "recommended_mode": "cli_open",
            "failure_class": "native_browser_pipe_unavailable",
            "should_retry_browser": False,
            "do_not_infer_from_thumbnail": True,
            "do_not_mark_portal_blocked": True,
            "pipe_path": candidate_pipe or None,
            "reasons": reasons,
            "guidance": (
                "Native browser pipe is unavailable (FRIC-340/FRIC-344). Do NOT retry the broken adapter or mark "
                "the portal blocked in portal-status.json; switch this run to `cli_open` (Tier 1/2 open archives "
                "and public inventories), leave interactive viewer checks explicitly unread/outstanding for a "
                "working `browser_portal` session, and never infer interior dates/contents from a cover thumbnail."
            ),
        }

    matched_chrome_changed = bool(raw_err and _CHROME_STATE_CHANGED_RE.search(raw_err))
    matched_stream_fail = bool(raw_err and _SCREEN_STREAM_FAILURE_RE.search(raw_err))
    if matched_chrome_changed or matched_stream_fail:
        reasons = []
        if matched_chrome_changed:
            reasons.append("desktop Chrome focus/app-state changed while profile was in active use")
        if matched_stream_fail:
            reasons.append("ScreenCaptureKit screen stream interrupted before completing viewer read")
        failure_class = (
            "native_chrome_state_changed" if matched_chrome_changed else "native_screen_stream_interruption"
        )
        guidance = (
            "Leave the user's active Chrome tab alone (FRIC-369/FRIC-358); do NOT steal focus or retry tab "
            "creation in a loop. Pivot this run to `cli_open` while the Chrome profile is in use and do NOT "
            "mark the portal blocked in portal-status.json."
            if matched_chrome_changed
            else (
                "ScreenCaptureKit / native screen stream failed (FRIC-368/FRIC-330). Do NOT mark the portal "
                "blocked; pivot to `cli_open` for open holdings, bound coverage to observed pages, and reopen "
                "the viewer in a later browser session to rederive the frame control before retrying."
            )
        )
        return {
            "browser_pipe_available": False,
            "recommended_mode": "cli_open",
            "failure_class": failure_class,
            "should_retry_browser": False,
            "do_not_infer_from_thumbnail": True,
            "do_not_mark_portal_blocked": True,
            "pipe_path": candidate_pipe or None,
            "reasons": reasons,
            "guidance": guidance,
        }

    if raw_err and _CUA_ROUND_LIMIT_RE.search(raw_err):
        return {
            "browser_pipe_available": True,
            "recommended_mode": "browser_portal",
            "failure_class": "cua_ax_action_round_limit",
            "should_retry_browser": True,
            "max_actions_per_batch": 3,
            "do_not_infer_from_thumbnail": True,
            "do_not_mark_portal_blocked": True,
            "pipe_path": candidate_pipe or None,
            "reasons": ["native CUA hit the 10-round AX/menu interaction limit"],
            "guidance": (
                "Native CUA reached the 10 interaction-round limit (FRIC-367). Reset the browser controller, "
                "keep each native interaction group small (<= 3 actions per batch), return a filtered AX state, "
                "use small evidence crops, and split Finder transfers into selection, destination, and paste."
            ),
        }

    return {
        "browser_pipe_available": True,
        "recommended_mode": "browser_portal",
        "failure_class": None,
        "should_retry_browser": True,
        "do_not_infer_from_thumbnail": True,
        "do_not_mark_portal_blocked": False,
        "pipe_path": candidate_pipe or None,
        "reasons": [],
        "guidance": "No native browser pipe failure detected; proceed with normal portal preflight.",
    }


DEFAULT_TURNSTILE_COOLDOWN_HOURS = 6.0
DEFAULT_AUTH_RECHECK_HOURS = 12.0
RECHECK_GRACE_MINUTES = 30.0
SITE_NEEDS_REL = Path(".cache/site-needs.json")
SITE_NEEDS_MAX_AGE_HOURS = 72.0
MAX_RECHECK_PUT_OFF_HOURS = 72.0
VALID_CLIENTS = {"browser", "cli", "private_browser"}

CANONICAL_RECHECK_URLS: dict[str, str] = {
    "ancestry.com": "https://www.ancestry.com/search/",
    "familysearch.org": "https://www.familysearch.org/en/search/",
    "archion.de": "https://www.archion.de/en/",
    "newspapers.com": "https://www.newspapers.com/search/",
}

_CHALLENGE_NOTE_RE = re.compile(
    r"\b(?:turnstile|recaptcha|hcaptcha|captcha|cloudflare|cf-mitigated|managed\s+challenge|"
    r"security\s+verification|anubis|imperva|just\s+a\s+moment|bot\s+check|are\s+you\s+human|"
    r"verify\s+you\s+are\s+human)\b",
    re.I,
)
_SITE_WIDE_403_RE = re.compile(r"\b(?:whole[-\s]site|site[-\s]wide|account[-\s]wide)\s+(?:403|block|ban)\b", re.I)


def is_ia_lending_restricted(metadata: dict | None) -> bool:
    """Return True when Internet Archive item metadata explicitly marks a lending-only item."""
    if not isinstance(metadata, dict):
        return False
    inner = metadata.get("metadata") if isinstance(metadata.get("metadata"), dict) else metadata
    val = inner.get("access-restricted-item")
    if val is True or (isinstance(val, str) and val.strip().lower() in {"true", "1", "yes"}):
        return True
    if inner.get("lending___status") or inner.get("borrowable") in {True, "true", "1"}:
        return True
    cols = inner.get("collection")
    if isinstance(cols, str):
        cols = [cols]
    if isinstance(cols, list) and any(str(c).strip().lower() in {"inlibrary", "printdisabled"} for c in cols):
        return True
    return False
_CLI_403_NOTE_RE = re.compile(
    r"(?:\bterminal\s+request\b|\bdirect\s+(?:https?|open|public|publisher|fetch)\b|"
    r"\bweb\s+reader\b|\bcurl\b|\burllib\b|\bheadless\s+(?:fetch|request)\b|\bcli_open\b)",
    re.I,
)


def _turnstile_cooldown_minutes(origin: str, consecutive_hits: int) -> float:
    """Progressive Turnstile backoff in minutes.

    High-velocity signed-in research portals use a step ladder (e.g. 30m -> 2h -> 12h -> 72h)
    so transient burst/JS bot checks recover cleanly after a polite cool-off while persistent
    challenges escalate steeply. Other origins keep their strict hour-based ladder
    (1st hit -> base 6-12h, 2nd -> 12-36h, 3rd+ -> 72h).
    """
    pol = get_rate_policy(origin) or {}
    hits = max(1, int(consecutive_hits or 1))
    ladder = pol.get("cooldown_after_turnstile_minutes")
    if isinstance(ladder, (list, tuple)) and ladder:
        idx = min(hits - 1, len(ladder) - 1)
        return float(ladder[idx])
    base = float(pol.get("cooldown_after_turnstile_hours", DEFAULT_TURNSTILE_COOLDOWN_HOURS))
    if hits == 1:
        return base * 60.0
    if hits == 2:
        return max(12.0, base * 3.0) * 60.0
    return 72.0 * 60.0


def _turnstile_cooldown_hours(origin: str, consecutive_hits: int) -> float:
    """Progressive Turnstile backoff in hours (derived from _turnstile_cooldown_minutes)."""
    return _turnstile_cooldown_minutes(origin, consecutive_hits) / 60.0


DOWN_COOLDOWN_MINUTES = (5.0, 15.0, 45.0, 120.0)


def _down_cooldown_hours(consecutive_hits: int) -> float:
    """Progressive server-outage (HTTP 503/504) backoff: 5m -> 15m -> 45m -> 120m."""
    hits = max(1, int(consecutive_hits or 1))
    idx = min(hits - 1, len(DOWN_COOLDOWN_MINUTES) - 1)
    return DOWN_COOLDOWN_MINUTES[idx] / 60.0


def _turnstile_effective_cooldown(record: dict, cooldown: datetime | None, origin: str = "") -> datetime | None:
    checked_dt = _parse_iso(record.get("checked_utc"))
    hits = max(1, int(record.get("consecutive_turnstile_hits", 1) or 1))
    floor_h = _turnstile_cooldown_hours(origin, hits)
    floor_dt = (checked_dt + timedelta(hours=floor_h)) if checked_dt is not None else None
    candidates = [d for d in (cooldown, floor_dt) if d is not None]
    return max(candidates) if candidates else None


def _down_effective_cooldown(record: dict, cooldown: datetime | None) -> datetime | None:
    checked_dt = _parse_iso(record.get("checked_utc"))
    hits = max(1, int(record.get("consecutive_down_hits", 1) or 1))
    floor_h = _down_cooldown_hours(hits)
    floor_dt = (checked_dt + timedelta(hours=floor_h)) if checked_dt is not None else None
    candidates = [d for d in (cooldown, floor_dt) if d is not None]
    return max(candidates) if candidates else None


def _auth_recheck_due(record: dict, now: datetime) -> bool:
    checked_dt = _parse_iso(record.get("checked_utc"))
    if checked_dt is None:
        return False
    return (checked_dt + timedelta(hours=DEFAULT_AUTH_RECHECK_HOURS)) <= now


def _effective_status(
    record: dict,
    now: datetime,
    cooldown: datetime | None,
    origin: str = "",
    *,
    overnight: bool = False,
) -> str:
    status = record.get("status", "unknown")
    if status == "rate_limited" and cooldown is not None and cooldown <= now:
        return "cooldown_expired"
    if status == "turnstile":
        eff_cd = _turnstile_effective_cooldown(record, cooldown, origin=origin)
        if eff_cd is not None and eff_cd <= now:
            return "turnstile_recheck"
        return "turnstile"
    if status == "down":
        eff_cd = _down_effective_cooldown(record, cooldown)
        if eff_cd is not None and eff_cd <= now:
            return "down_recheck"
        return "down"
    if status == "auth_expired":
        if not overnight and _auth_recheck_due(record, now):
            return "auth_recheck"
        return "auth_expired"
    return status


def evaluate_budget(
    origin_or_url: str,
    requested_queries: int = 1,
    path: Path = DEFAULT_PATH,
    now: datetime | None = None,
    overnight: bool = False,
    *,
    reauth: bool = False,
    client: str = "browser",
    owner: str = "",
    force_owner: bool = False,
    endpoint_class: str = "default",
) -> dict:
    """Check whether a portal session is permitted right now under status, lock, cooldown, and rolling caps."""
    from genealogy_harness.engine import capacity_governor as cg

    if client not in VALID_CLIENTS:
        raise ValueError(f"Invalid client '{client}' (allowed: {', '.join(sorted(VALID_CLIENTS))})")
    now = now or datetime.now(timezone.utc)
    origin = normalize_origin(origin_or_url)
    ec = cg.normalize_endpoint_class(endpoint_class)
    gov_mode = cg.governor_mode(origin)
    data = load_status(path)
    scope = _browser_scope(path, now)
    local_cfg = scope[0]
    _, rec = _usable_view(
        origin, data.get("portals", {}).get(origin, {}), scope, now, owner if client == "browser" else ""
    )
    local_prefs = (local_cfg.get("preferences") or {}) if isinstance(local_cfg, dict) else {}
    cooperative_handoff = bool(local_prefs.get("cooperative_browser_handoff", False))
    expected_browser_owner = configured_browser_owner(origin, local_cfg) if client == "browser" else None
    policy = get_rate_policy(origin) or {
        "max_concurrent": 1,
        "max_queries_per_session": 15,
        "max_queries_per_hour": 45,
        "max_queries_per_day": 150,
        "min_delay_seconds": 3,
        "recommended_jitter_seconds": "3-6",
        "session_cooldown_minutes": 5,
        "cooldown_after_429_hours": 6,
        "overnight_allowed": True,
        "forbidden_patterns": [],
    }

    active = rec.get("active_session")
    active_dt = _parse_iso(active.get("expires_utc")) if isinstance(active, dict) else None
    active_held = isinstance(active, dict) and active_dt is not None and active_dt > now

    reasons: list[str] = []
    if client == "browser" and expected_browser_owner and not force_owner and (owner or "").strip():
        req_family = canonical_browser_family(owner)
        if req_family != expected_browser_owner:
            # Cooperative lease-based handoff (opt-in via portals.json): when no active session
            # is held by the primary browser owner, allow another recognized browser service
            # to take a clean exclusive lease instead of stranding the portal idle.
            if not (cooperative_handoff and req_family and not active_held):
                req_label = req_family or "unrecognized"
                reasons.append(
                    f"browser_owner_mismatch: '{origin}' browser session is owned by '{expected_browser_owner}' "
                    f"(requested by '{req_label}' via owner='{owner}'); refusing cross-browser or unrecognized "
                    "owner login to prevent session invalidation (use cli_open, prefix owner with the owning "
                    "service, or pass --force-owner to intentionally transfer)"
                )
    cooldown_dt = _parse_iso(rec.get("cooldown_until_utc"))
    raw_status = rec.get("status", "unknown")
    if raw_status == "turnstile":
        eff_turnstile_cd = _turnstile_effective_cooldown(rec, cooldown_dt, origin=origin)
        if eff_turnstile_cd is not None:
            cooldown_dt = eff_turnstile_cd
    elif raw_status == "down":
        eff_down_cd = _down_effective_cooldown(rec, cooldown_dt)
        if eff_down_cd is not None:
            cooldown_dt = eff_down_cd
    status = _effective_status(rec, now, cooldown_dt, origin=origin, overnight=overnight)
    ep_iso = cg.evaluate_endpoint_isolation(rec, origin, ec, now)
    if client == "cli" and rec.get("cli_status") == "blocked":
        reasons.append(
            f"cli/non-browser HTTP access is blocked on this origin ({rec.get('cli_note', 'use browser_portal')})"
        )
    if ep_iso["endpoint_blocked"]:
        reasons.append(
            f"endpoint '{ec}' in cooldown until {ep_iso['endpoint_cooldown_until_utc']} "
            f"(other endpoint classes such as 'viewer' remain independently evaluable)"
        )
    if status in BLOCKING_STATUSES and not (reauth and status == "auth_expired") and not ep_iso["isolated_override"]:
        reasons.append(f"portal status is '{status}' ({rec.get('note', 'no note')})")
    if overnight and (
        not policy.get("overnight_allowed", True) or (reauth and origin in OVERNIGHT_SKIP_ORIGINS)
    ):
        reasons.append("portal is disallowed during unattended overnight waves")

    if active_held:
        reasons.append(
            f"active session lock held by '{active.get('owner', 'unknown')}' until {active.get('expires_utc')}"
        )

    # FairPortalScheduler anti-chaining yield rule (RFC-021 / FRIC-379):
    # When the portal is free and a peer service is waiting in wait_queue, the service that just
    # released the slot yields 1 turn instead of monopolizing back-to-back sessions.
    req_service = _service_of_owner(owner)
    wait_queue = _prune_wait_queue(rec.get("wait_queue"), now)
    if client == "browser" and expected_browser_owner:
        wait_queue = [
            w
            for w in wait_queue
            if canonical_browser_family(w.get("owner") or w.get("service")) == expected_browser_owner
        ]
    if not active_held and req_service and wait_queue:
        last_svc = str(rec.get("last_owner_service") or _service_of_owner(rec.get("last_owner"))).strip()
        last_rel = _parse_iso(rec.get("last_released_utc"))
        within_yield_window = (
            last_rel is None or (now - last_rel) <= timedelta(minutes=ANTI_CHAIN_YIELD_WINDOW_MINUTES)
        )
        if last_svc and last_svc == req_service and within_yield_window:
            peer = next((w for w in wait_queue if w.get("service") != req_service), None)
            if peer is not None:
                reasons.append(
                    f"anti_chain_yield_to:{peer['service']} "
                    f"(fairness yield for waiting peer '{peer['owner']}'; FRIC-379)"
                )

    if cooldown_dt is not None and cooldown_dt > now and not ep_iso["isolated_override"]:
        remaining_min = int((cooldown_dt - now).total_seconds() // 60) + 1
        cd_iso = cooldown_dt.isoformat(timespec="seconds")
        reasons.append(f"in cooldown until {cd_iso} (~{remaining_min} min remaining)")

    usage_log = rec.get("usage_log", []) if isinstance(rec.get("usage_log"), list) else []
    last_hour, last_24h = _usage_totals(usage_log, now)
    aimd_scale = _aimd_scale(rec)
    gov_rec = rec.get("governor") if isinstance(rec.get("governor"), dict) else {}
    gov_scale = float(gov_rec.get("scale", aimd_scale) or aimd_scale)
    eff_scale = gov_scale if gov_mode == "probing" else min(aimd_scale, float(ep_iso.get("endpoint_scale", 1.0) or 1.0))
    eff_hour_cap = max(1, int(round(int(policy["max_queries_per_hour"]) * eff_scale)))
    eff_session_cap = max(1, int(round(int(policy["max_queries_per_session"]) * eff_scale)))
    rem_hour = max(0, eff_hour_cap - last_hour)
    raw_day_cap = policy.get("max_queries_per_day")
    if raw_day_cap is not None and int(raw_day_cap) > 0:
        rem_day: int | None = max(0, int(raw_day_cap) - last_24h)
        max_session = eff_session_cap
        allowed_queries = min(max_session, rem_hour, rem_day)
    else:
        rem_day = None
        max_session = eff_session_cap
        allowed_queries = min(max_session, rem_hour)

    # Back-to-back sessions can each stay inside the session and hourly caps and still burst.
    burst_cap = policy.get("max_queries_per_10_minutes")
    if burst_cap:
        last_10_min, wait_until = _burst_wait(usage_log, int(burst_cap), now)
        if wait_until is not None:
            reasons.append(
                f"10-minute query budget exhausted ({last_10_min}/{burst_cap}), "
                f"wait until {wait_until.isoformat(timespec='seconds')}"
            )

    eff_policy = dict(policy)
    if eff_scale < 1.0:
        eff_policy["min_delay_seconds"] = round(min(12.0, float(policy["min_delay_seconds"]) / eff_scale), 1)
        eff_policy["max_queries_per_session"] = eff_session_cap
        eff_policy["max_queries_per_hour"] = eff_hour_cap
    elif eff_scale > 1.0 and gov_mode == "probing":
        eff_policy["min_delay_seconds"] = round(max(0.4, float(policy["min_delay_seconds"]) / eff_scale), 2)
        eff_policy["max_queries_per_session"] = eff_session_cap
        eff_policy["max_queries_per_hour"] = eff_hour_cap

    if rem_hour <= 0:
        reasons.append(f"hourly query budget exhausted ({last_hour}/{eff_hour_cap}, aimd_scale={aimd_scale:.2f})")
    if rem_day is not None and rem_day <= 0:
        reasons.append(f"daily 24h query budget exhausted ({last_24h}/{policy['max_queries_per_day']})")
    if requested_queries > allowed_queries and allowed_queries > 0:
        rem_day_str = str(rem_day) if rem_day is not None else "AIMD"
        reasons.append(
            f"requested {requested_queries} queries exceeds current allowed cap ({allowed_queries}; "
            f"session<={max_session}, rem_hour={rem_hour}, rem_day={rem_day_str}, aimd_scale={aimd_scale:.2f})"
        )

    allowed = (len(reasons) == 0) and (allowed_queries >= max(1, requested_queries))
    effective_cap = min(max(1, requested_queries), allowed_queries) if allowed else allowed_queries
    next_allowed_dt = max(
        [d for d in (active_dt, cooldown_dt) if d is not None and d > now],
        default=None,
    )
    in_cooldown = cooldown_dt is not None and cooldown_dt > now
    guardrail = render_prompt_guardrail(origin, max(1, effective_cap), eff_policy, session_allowance=allowed_queries)
    if aimd_scale < 1.0:
        guardrail += (
            f"\n- ADAPTIVE AIMD PACING (scale={aimd_scale:.2f}x after recent throttle): "
            f"effective cap={eff_session_cap}/sess, {eff_hour_cap}/hr, min_delay={eff_policy['min_delay_seconds']}s; "
            "a clean `--status ok` session additively recovers speed (+0.20x)."
        )
    if status == "turnstile_recheck":
        canon_url = CANONICAL_RECHECK_URLS.get(origin)
        probe_target = (
            f"the canonical search/home URL first ({canon_url}) rather than immediately re-hitting a deep imageviewer URL"
            if canon_url
            else "ONE ordinary target page cleanly"
        )
        guardrail += (
            f"\n- TURNSTILE COOLDOWN EXPIRED (single-probe recheck): Load {probe_target}. "
            "If it loads normally with NO Cloudflare/Turnstile/CAPTCHA/bot interstitial, proceed within your "
            "AIMD-paced session cap and record `--status ok` (resets backoff). If ANY Turnstile/CAPTCHA/security gate "
            "appears again, STOP IMMEDIATELY (0 clicks, 0 retries, 0 waiting/bypassing) and record "
            "`--status turnstile` (escalates cooldown backoff)."
        )
    elif status == "down_recheck":
        guardrail += (
            "\n- OUTAGE COOLDOWN EXPIRED (single-probe recheck): Load ONE ordinary target page cleanly. "
            "If the host responds normally, proceed and record `--status ok` (resets outage backoff). "
            "If it still times out or returns 5xx, stop immediately and record `--status down` (escalates backoff)."
        )
    elif status == "auth_recheck":
        guardrail += (
            "\n- STALE AUTH_EXPIRED (>=12h old — single-probe recheck): Open ONE ordinary landing page in the "
            "signed-in Hub browser. If already signed in, proceed normally and record `--status ok`. If still "
            "signed out, run routine sign-in recovery once or re-record `--status auth_expired` (NEVER let an "
            "isolated/private signed-out browser overwrite a signed-in Hub session — pass `--client private_browser`)."
        )
    elif status == "unknown" and client == "browser" and origin in data.get("portals", {}):
        guardrail += (
            "\n- SIGN-IN NOT CHECKED IN THIS BROWSER: Load "
            f"{CANONICAL_RECHECK_URLS.get(origin, 'ONE ordinary landing page')} once. If this browser is signed in, "
            "proceed and record `--status ok`. If not, stop and record `--status auth_expired`. Other browsers keep "
            "their own sign-in."
        )
    return {
        "origin": origin,
        "status": status,
        "allowed": allowed,
        "requested_queries": requested_queries,
        "allowed_queries": allowed_queries,
        "usage_last_hour": last_hour,
        "usage_last_24h": last_24h,
        "remaining_hour": rem_hour,
        "remaining_24h": rem_day,
        "aimd_scale": aimd_scale,
        "governor_mode": gov_mode,
        "governor_scale": round(eff_scale, 2),
        "endpoint_class": ec,
        "endpoint_isolated": bool(ep_iso["isolated_override"]),
        "browser_owner": expected_browser_owner,
        "next_allowed_utc": next_allowed_dt.isoformat(timespec="seconds") if next_allowed_dt else None,
        "reasons": reasons,
        "policy": eff_policy,
        "prompt_guardrail": guardrail,
        "wakeup_timer_guidance": COOLDOWN_TIMER_GUIDANCE if in_cooldown else None,
    }


def start_session(
    origin_or_url: str,
    owner: str,
    planned_queries: int | None = None,
    ttl_minutes: int = 45,
    path: Path = DEFAULT_PATH,
    now: datetime | None = None,
    overnight: bool = False,
    *,
    reauth: bool = False,
    client: str = "browser",
    force_owner: bool = False,
    endpoint_class: str = "default",
) -> dict:
    """Acquire a metered portal slot with FairPortalScheduler anti-chaining yield (RFC-021 / FRIC-379)."""
    now = now or datetime.now(timezone.utc)
    origin = normalize_origin(origin_or_url)
    req_service = _service_of_owner(owner)
    with _portal_status_lock(path):
        eval_req = 1 if planned_queries is None else max(1, int(planned_queries))
        check = evaluate_budget(
            origin,
            requested_queries=eval_req,
            path=path,
            now=now,
            overnight=overnight,
            reauth=reauth,
            client=client,
            owner=owner,
            force_owner=force_owner,
            endpoint_class=endpoint_class,
        )
        if not check["allowed"]:
            # If blocked by an active session or anti-chain yield (and NOT a browser-owner mismatch),
            # register requester in wait_queue so the current holder yields fairly on next release.
            if (
                owner
                and not any(r.startswith("browser_owner_mismatch:") for r in check["reasons"])
                and any(
                    r.startswith("active session lock held by") or r.startswith("anti_chain_yield_to:")
                    for r in check["reasons"]
                )
            ):
                data = load_status(path)
                rec = data.get("portals", {}).get(origin)
                if isinstance(rec, dict):
                    wq = _prune_wait_queue(rec.get("wait_queue"), now)
                    if not any(w["owner"] == owner for w in wq):
                        wq.append({"owner": owner, "service": req_service, "ts_utc": now.isoformat(timespec="seconds")})
                        rec["wait_queue"] = wq
                        save_status(data, path)
            return check
        eff_planned = (
            max(1, int(check.get("allowed_queries") or 5))
            if planned_queries is None
            else min(max(1, int(planned_queries)), max(1, int(check.get("allowed_queries") or planned_queries)))
        )
        if planned_queries is None and eff_planned != eval_req:
            check = evaluate_budget(
                origin,
                requested_queries=eff_planned,
                path=path,
                now=now,
                overnight=overnight,
                reauth=reauth,
                client=client,
                owner=owner,
                force_owner=force_owner,
            )
            if not check["allowed"]:
                return check
        data = load_status(path)
        rec = data.setdefault("portals", {}).setdefault(
            origin,
            {
                "status": "ok",
                "auth_required": True,
                "ttl_hours": 12.0,
                "checked_utc": now.isoformat(timespec="seconds"),
                "note": "",
            },
        )
        wq = [w for w in _prune_wait_queue(rec.get("wait_queue"), now) if w["owner"] != owner]
        if wq:
            rec["wait_queue"] = wq
        else:
            rec.pop("wait_queue", None)
        expires = now + timedelta(minutes=max(5, ttl_minutes))
        check["session_id"] = uuid4().hex
        rec["active_session"] = {
            "session_id": check["session_id"],
            "owner": owner,
            "service": req_service,
            "started_utc": now.isoformat(timespec="seconds"),
            "expires_utc": expires.isoformat(timespec="seconds"),
            "planned_queries": eff_planned,
            "endpoint_class": check.get("endpoint_class", "default"),
            "logged_loads": 0,
        }
        save_status(data, path)
        check["active_session"] = rec["active_session"]
        check["planned_queries"] = eff_planned
        if reauth:
            check["prompt_guardrail"] += (
                "\n- Sign-in-only slot. Verify the expected account, record the outcome, "
                "and acquire a normal slot before running research queries."
            )
        return check


def cancel_session(origin, owner, session_id, path=DEFAULT_PATH):
    """Roll back a reservation that never started work."""
    with _portal_status_lock(path):
        data = load_status(path)
        rec = data["portals"].get(normalize_origin(origin), {})
        active = rec.get("active_session") or {}
        if session_id and active.get("session_id") == session_id and active.get("owner") == owner:
            rec.pop("active_session")
            save_status(data, path)
            return True
        return False


def record_load(
    origin_or_url: str,
    owner: str = "",
    *,
    session_id: str = "",
    count: int = 1,
    endpoint_class: str = "default",
    latency_ms: float | None = None,
    ttl_minutes: int = 45,
    path: Path = DEFAULT_PATH,
    now: datetime | None = None,
    client: str = "browser",
) -> dict:
    """Stream per-load timestamp into usage_log, renew active_session lease, and feed latency governor.

    Eliminates end-of-session burst-accounting dead zones (where 160 loads all stamped at minute 89
    artificially block the next hour) and prevents mid-session lease expiry during long register sweeps.
    """
    from genealogy_harness.engine import capacity_governor as cg

    if count < 0:
        raise ValueError("count must be >= 0")
    now = now or datetime.now(timezone.utc)
    origin = normalize_origin(origin_or_url)
    ec = cg.normalize_endpoint_class(endpoint_class)
    with _portal_status_lock(path):
        data = load_status(path)
        rec = data.setdefault("portals", {}).setdefault(
            origin,
            {
                "status": "ok",
                "auth_required": True,
                "ttl_hours": 12.0,
                "checked_utc": now.isoformat(timespec="seconds"),
                "note": "",
            },
        )
        usage_log = _prune_usage_log(
            rec.get("usage_log", []) if isinstance(rec.get("usage_log"), list) else [],
            now,
        )
        active = rec.get("active_session") or {}
        lease_renewed = False
        if active:
            sid_ok = (not session_id) or (session_id == active.get("session_id", ""))
            owner_ok = (not owner) or (owner == active.get("owner", ""))
            if sid_ok and owner_ok:
                active["expires_utc"] = (now + timedelta(minutes=max(5, ttl_minutes))).isoformat(timespec="seconds")
                active["logged_loads"] = int(active.get("logged_loads", 0) or 0) + count
                active["last_load_utc"] = now.isoformat(timespec="seconds")
                lease_renewed = True
        if count > 0:
            entry: dict[str, Any] = {
                "ts_utc": now.isoformat(timespec="seconds"),
                "queries": count,
                "owner": owner or active.get("owner", ""),
                "status": "ok",
                "client": client,
                "endpoint_class": ec,
                "streamed": True,
            }
            if latency_ms is not None:
                entry["latency_ms"] = round(float(latency_ms), 1)
            usage_log.append(entry)
        rec["usage_log"] = usage_log
        rec["governor"] = cg.update_probing_state(
            rec.get("governor"),
            origin=origin,
            queries=count,
            latency_ms=latency_ms,
            refused=False,
            now=now,
        )
        save_status(data, path)
        last_hour, last_24h = _usage_totals(usage_log, now)
        return {
            "origin": origin,
            "logged_count": count,
            "endpoint_class": ec,
            "lease_renewed": lease_renewed,
            "session_logged_total": int(active.get("logged_loads", 0) or 0) if lease_renewed else count,
            "expires_utc": active.get("expires_utc") if lease_renewed else None,
            "usage_last_hour": last_hour,
            "usage_last_24h": last_24h,
            "governor": rec["governor"],
        }


def record_usage(
    origin_or_url: str,
    queries: int,
    owner: str = "",
    status: str = "ok",
    note: str = "",
    path: Path = DEFAULT_PATH,
    now: datetime | None = None,
    site_wide: bool = False,
    client: str = "browser",
    session_id: str = "",
    endpoint_class: str = "default",
    latency_ms: float | None = None,
) -> dict:
    """Log query count, release active_session lock, and apply mandatory session or 429 cooldown."""
    with _portal_status_lock(path):
        out_rec, pending_notify = _record_usage_unlocked(
            origin_or_url,
            queries,
            owner=owner,
            status=status,
            note=note,
            path=path,
            now=now,
            site_wide=site_wide,
            client=client,
            session_id=session_id,
            endpoint_class=endpoint_class,
            latency_ms=latency_ms,
        )
    if out_rec.get("lock_released") and out_rec.get("_released_owner"):
        rel_owner = str(out_rec.pop("_released_owner") or "").strip()
        try:
            from genealogy_harness.engine import blackboard as _bb

            bb_res = _bb.release_by_run(rel_owner, root=_archive_root_for_status_path(path), now=now)
            if bb_res.get("released_count"):
                out_rec["blackboard_released"] = int(bb_res["released_count"])
        except Exception:
            pass
    else:
        out_rec.pop("_released_owner", None)
    if pending_notify is not None:
        notif_origin, notif_family, notif_note, notif_now = pending_notify
        notif_res = _alert_signed_out(notif_origin, notif_family, notif_note, path, notif_now)
        if notif_res is not None:
            out_rec["notification"] = notif_res
    return out_rec


def _record_usage_unlocked(
    origin_or_url: str,
    queries: int,
    owner: str = "",
    status: str = "ok",
    note: str = "",
    path: Path = DEFAULT_PATH,
    now: datetime | None = None,
    site_wide: bool = False,
    client: str = "browser",
    session_id: str = "",
    endpoint_class: str = "default",
    latency_ms: float | None = None,
) -> tuple[dict, tuple[str, str, str, datetime] | None]:
    from genealogy_harness.engine import capacity_governor as cg

    ec = cg.normalize_endpoint_class(endpoint_class)
    if ec == "default" and status == "rate_limited" and re.search(
        r"(?:/personas|/search/|full[- ]?text|\bfts\b|search\s+api)", note or "", re.I
    ):
        ec = "search"
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid portal status '{status}' (allowed: {', '.join(sorted(VALID_STATUSES))})")
    if client not in VALID_CLIENTS:
        raise ValueError(f"Invalid client '{client}' (allowed: {', '.join(sorted(VALID_CLIENTS))})")
    # Always classify bot/CAPTCHA challenges BEFORE any film-level rewrite so a
    # Turnstile/CAPTCHA hit on FamilySearch or Ancestry is never downgraded to 'ok'.
    if status == "blocked" and not site_wide and _CHALLENGE_NOTE_RE.search(note or ""):
        status = "turnstile"
        note = f"[reclassified from blocked -> turnstile] {note}".strip()
    elif (
        status == "blocked"
        and normalize_origin(origin_or_url) in FILM_LEVEL_BLOCK_ORIGINS
        and not site_wide
        and client != "cli"
        and not _CLI_403_NOTE_RE.search(note or "")
        and not _SITE_WIDE_403_RE.search(note or "")
    ):
        # A single "Image Restricted" film is a film-level wall, not a site-wide portal block.
        status = "ok"
        note = f"[film-level restriction, portal not blocked] {note}".strip()
    if queries < 0:
        raise ValueError("queries must be >= 0")
    now = now or datetime.now(timezone.utc)
    origin = normalize_origin(origin_or_url)
    policy = get_rate_policy(origin) or {
        "session_cooldown_minutes": 5,
        "cooldown_after_429_hours": 6,
    }
    data = load_status(path)
    prev_exists = origin in data.get("portals", {})
    prev = dict(data.get("portals", {}).get(origin) or {})
    previous_status = prev.get("status")
    rec = data.setdefault("portals", {}).setdefault(
        origin,
        {
            "status": "ok" if (status == "blocked" and (client == "cli" or (not site_wide and _CLI_403_NOTE_RE.search(note or "")))) else status,
            "auth_required": True,
            "ttl_hours": 12.0,
            "checked_utc": now.isoformat(timespec="seconds"),
            "note": "",
        },
    )
    usage_log = _prune_usage_log(
        rec.get("usage_log", []) if isinstance(rec.get("usage_log"), list) else [],
        now,
    )
    active = rec.get("active_session") or {}
    active_expired = bool(active) and ((_parse_iso(active.get("expires_utc")) or now) <= now)
    if active:
        sid_given = bool(session_id)
        owner_given = bool(owner)
        sid_ok = (session_id == active.get("session_id", "")) if sid_given else True
        owner_ok = (owner == active.get("owner", "")) if owner_given else True
        # Matching owner/session cleanly releases even if the nominal session TTL elapsed
        # without any successor claiming the portal; mismatched callers stay stale.
        stale = not ((sid_given or owner_given) and sid_ok and owner_ok)
    else:
        stale = bool(session_id)
    cooldown = _parse_iso(rec.get("cooldown_until_utc"))
    protected = cooldown and cooldown > now and rec.get("status") in BLOCKING_STATUSES
    # Late reports count toward query caps. Only a current holder can release a slot.
    if (stale and status != "rate_limited") or (protected and status == "ok"):
        already_streamed = int(active.get("logged_loads") or 0) if (active and not stale) else 0
        delta_queries = max(0, int(queries) - already_streamed)
        if delta_queries > 0 or not already_streamed:
            usage_log.append({"ts_utc": now.isoformat(timespec="seconds"), "queries": delta_queries,
                              "owner": owner, "status": status, "ignored_transition": True})
        rec["usage_log"] = usage_log
        lock_released = False
        released_owner = ""
        if active and not stale:
            released_owner = str(active.get("owner") or "")
            rec.pop("active_session", None)
            lock_released = True
        elif active and active_expired:
            # Prune dead expired locks so they do not linger in portal-status.json.
            rec.pop("active_session", None)
        save_status(data, path)
        hourly, daily = _usage_totals(usage_log, now)
        out = {
            "origin": origin, "status": rec["status"], "recorded_queries": delta_queries,
            "usage_last_hour": hourly, "usage_last_24h": daily, "stale": stale,
            "lock_released": lock_released,
            "_released_owner": released_owner,
            "ignored_transition": True, "cooldown_until_utc": rec.get("cooldown_until_utc"),
        }
        if stale and active and not active_expired:
            out["active_session_owner"] = active.get("owner", "")
        return out, None
    # 1) Never let a CLI/terminal HTTP 403 poison real browser_portal access
    is_cli_403 = status == "blocked" and not site_wide and (
        client == "cli" or bool(_CLI_403_NOTE_RE.search(note or ""))
    )
    if is_cli_403:
        rec["cli_status"] = "blocked"
        rec["cli_checked_utc"] = now.isoformat(timespec="seconds")
        rec["cli_note"] = note or "Non-browser/CLI HTTP 403; use real browser_portal."
        lock_released = bool(rec.pop("active_session", None))
        usage_log.append(
            {
                "ts_utc": now.isoformat(timespec="seconds"),
                "queries": queries,
                "owner": owner,
                "status": "cli_blocked",
                "client": "cli",
                "note": note,
            }
        )
        rec["usage_log"] = usage_log
        if not prev_exists:
            rec["status"] = "ok"
            rec["note"] = "CLI HTTP 403 recorded in cli_status; browser_portal remains available."
        save_status(data, path)
        last_hour, last_24h = _usage_totals(usage_log, now)
        return {
            "origin": origin,
            "status": rec["status"],
            "cli_status": rec["cli_status"],
            "stale": stale,
            "lock_released": lock_released,
            "recorded_queries": queries,
            "usage_last_hour": last_hour,
            "usage_last_24h": last_24h,
            "cooldown_until_utc": rec.get("cooldown_until_utc"),
            "note": rec.get("cli_note", ""),
        }, None

    # 2) Never let an isolated/private signed-out browser overwrite a live signed-in Hub browser's 'ok' status
    if client == "private_browser" and status == "auth_expired" and rec.get("status") == "ok":
        rec["private_browser_note"] = note or "Isolated/private browser was signed out; main Hub browser status preserved."
        lock_released = bool(rec.pop("active_session", None))
        usage_log.append(
            {
                "ts_utc": now.isoformat(timespec="seconds"),
                "queries": queries,
                "owner": owner,
                "status": "private_auth_expired",
                "client": client,
                "note": note,
            }
        )
        rec["usage_log"] = usage_log
        save_status(data, path)
        last_hour, last_24h = _usage_totals(usage_log, now)
        return {
            "origin": origin,
            "status": rec["status"],
            "stale": stale,
            "lock_released": lock_released,
            "recorded_queries": queries,
            "usage_last_hour": last_hour,
            "usage_last_24h": last_24h,
            "cooldown_until_utc": rec.get("cooldown_until_utc"),
            "note": rec.get("private_browser_note", ""),
        }, None

    # Avoid double-counting loads already streamed via record_load() during this active session
    already_streamed = 0
    if active and not stale:
        already_streamed = max(0, int(active.get("logged_loads", 0) or 0))
    net_queries = max(0, queries - already_streamed)

    if net_queries > 0 or status != "ok":
        started_dt = _parse_iso(active.get("started_utc")) if (active and not stale) else None
        elapsed_sec = (now - started_dt).total_seconds() if started_dt is not None else 0.0
        # Spread unstreamed multi-minute session loads evenly across [started_utc, now]
        # so rolling 1h counters decay smoothly in real time instead of creating 60m burst dead zones.
        if net_queries >= 4 and started_dt is not None and elapsed_sec >= 120.0:
            n_buckets = max(2, min(12, int(elapsed_sec // 300) + 1, net_queries))
            base_q, rem_q = divmod(net_queries, n_buckets)
            for idx in range(n_buckets):
                q_part = base_q + (1 if idx >= n_buckets - rem_q else 0)
                if q_part <= 0:
                    continue
                is_last = idx == n_buckets - 1
                ts_dt = now if is_last else (started_dt + timedelta(seconds=(elapsed_sec * idx) / (n_buckets - 1)))
                bucket_entry: dict[str, Any] = {
                    "ts_utc": ts_dt.isoformat(timespec="seconds"),
                    "queries": q_part,
                    "owner": owner,
                    "status": status if is_last else "ok",
                    "client": client,
                    "endpoint_class": ec,
                    "note": note if is_last else "",
                }
                if not is_last:
                    bucket_entry["distributed"] = True
                usage_log.append(bucket_entry)
        else:
            usage_log.append(
                {
                    "ts_utc": now.isoformat(timespec="seconds"),
                    "queries": net_queries,
                    "owner": owner,
                    "status": status,
                    "client": client,
                    "endpoint_class": ec,
                    "note": note,
                }
            )
    rec["usage_log"] = usage_log
    rec["governor"] = cg.update_probing_state(
        rec.get("governor"),
        origin=origin,
        queries=net_queries,
        latency_ms=latency_ms,
        refused=(status in ("rate_limited", "turnstile", "blocked")),
        now=now,
    )
    eff_status = status
    _is_transient_403 = bool(
        status == "blocked"
        and not site_wide
        and re.search(r"\b(403|tile|forbidden|transient|waf|edge|access\s+denied)\b", note or "", re.I)
    )
    if _is_transient_403:
        hits_403 = int(rec.get("consecutive_403_hits", 0) or 0) + 1
        rec["consecutive_403_hits"] = hits_403
        cls_403 = cg.classify_403_backoff(origin, hits_403, note=note, site_wide=site_wide)
        eff_status = cls_403["status"]
        rec["aimd_scale"] = max(AIMD_MIN_SCALE, min(_aimd_scale(rec), float(cls_403["probe_scale"])))
        rec["cooldown_until_utc"] = (now + timedelta(minutes=int(cls_403["cooldown_minutes"]))).isoformat(timespec="seconds")
        rec["last_403_classification"] = cls_403["reason"]
        if not note:
            note = cls_403["reason"]
    rec["status"] = eff_status
    rec["checked_utc"] = now.isoformat(timespec="seconds")
    scope = _browser_scope(path, now)
    family = canonical_browser_family(owner or active.get("owner")) or sign_in_views(origin, prev, scope, now)[0][0]
    before: dict = {}
    if client == "browser" and eff_status in {"ok", "auth_expired"}:
        before = _record_sign_in(origin, rec, prev, family, scope[0], now, status=eff_status, note=note)
    if eff_status == "ok" and client == "browser":
        rec["last_browser_ok_utc"] = now.isoformat(timespec="seconds")
        rec.pop("auth_alert_sent_utc", None)
    if note or eff_status == "turnstile":
        rec["note"] = note or "Security challenge reported during the portal session."
    elif previous_status == "turnstile" and eff_status == "ok":
        rec.pop("note", None)
    prev_active = None if stale else rec.pop("active_session", None)
    lock_released = prev_active is not None
    eff_owner = owner or (prev_active.get("owner", "") if isinstance(prev_active, dict) else "")
    if eff_owner and not stale:
        rec["last_owner"] = eff_owner
        rec["last_owner_service"] = _service_of_owner(eff_owner)
        rec["last_released_utc"] = now.isoformat(timespec="seconds")
    wq = _prune_wait_queue(rec.get("wait_queue"), now)
    if wq:
        rec["wait_queue"] = wq
    else:
        rec.pop("wait_queue", None)

    if status == "rate_limited":
        prev_429 = int(rec.get("consecutive_429_hits", 0) or 0)
        hits_429 = prev_429 + 1
        rec["consecutive_429_hits"] = hits_429
        rec["aimd_scale"] = max(AIMD_MIN_SCALE, round(_aimd_scale(rec) * AIMD_DECREASE_FACTOR, 2))
        cd_minutes = _rate_limit_cooldown_minutes(policy, hits_429)
        cd_iso = (now + timedelta(minutes=cd_minutes)).isoformat(timespec="seconds")
        rec["cooldown_until_utc"] = cd_iso
        # Endpoint-class isolation metadata (guarded portals): initial 10m site-wide safety pause,
        # while the offending endpoint class holds the full exponential cooldown.
        rec["last_429_endpoint_class"] = ec
        rec["site_pause_until_utc"] = (now + timedelta(minutes=min(10, cd_minutes))).isoformat(timespec="seconds")
        eps = rec.setdefault("endpoints", {})
        ep_rec = eps.setdefault(ec, {})
        ep_rec["scale"] = rec["aimd_scale"]
        ep_rec["cooldown_until_utc"] = cd_iso
        ep_rec["consecutive_429_hits"] = int(ep_rec.get("consecutive_429_hits", 0) or 0) + 1
    elif status == "turnstile":
        prev_hits = int(rec.get("consecutive_turnstile_hits", 0) or 0)
        hits = prev_hits + 1
        rec["consecutive_turnstile_hits"] = hits
        rec["aimd_scale"] = max(AIMD_MIN_SCALE, round(_aimd_scale(rec) * AIMD_DECREASE_FACTOR, 2))
        cd_hours = _turnstile_cooldown_hours(origin, hits)
        rec["cooldown_until_utc"] = (now + timedelta(hours=cd_hours)).isoformat(timespec="seconds")
    elif status == "down":
        prev_down = int(rec.get("consecutive_down_hits", 0) or 0)
        down_hits = prev_down + 1
        rec["consecutive_down_hits"] = down_hits
        cd_hours = _down_cooldown_hours(down_hits)
        rec["cooldown_until_utc"] = (now + timedelta(hours=cd_hours)).isoformat(timespec="seconds")
    elif status == "blocked":
        if not _is_transient_403:
            rec["cooldown_until_utc"] = (now + timedelta(hours=72)).isoformat(timespec="seconds")
    else:
        if status == "ok":
            rec["consecutive_turnstile_hits"] = 0
            rec["consecutive_down_hits"] = 0
            rec["consecutive_429_hits"] = 0
            rec["consecutive_403_hits"] = 0
            rec.pop("last_403_classification", None)
            if queries > 0:
                rec["aimd_scale"] = min(1.0, round(_aimd_scale(rec) + AIMD_INCREASE_STEP, 2))
            if ec != "default" and isinstance(rec.get("endpoints"), dict) and ec in rec["endpoints"]:
                rec["endpoints"][ec]["scale"] = min(1.0, round(float(rec["endpoints"][ec].get("scale", 0.65) or 0.65) + AIMD_INCREASE_STEP, 2))
                rec["endpoints"][ec]["consecutive_429_hits"] = 0
                rec["endpoints"][ec].pop("cooldown_until_utc", None)
            if client == "cli":
                rec.pop("cli_status", None)
                rec.pop("cli_note", None)
        if queries > 0:
            cd_min = float(policy.get("session_cooldown_minutes", 5))
            if cd_min > 0:
                rec["cooldown_until_utc"] = (now + timedelta(minutes=cd_min)).isoformat(timespec="seconds")
            else:
                rec.pop("cooldown_until_utc", None)

    if protected and cooldown is not None and (_parse_iso(rec.get("cooldown_until_utc")) or now) < cooldown:
        rec["cooldown_until_utc"] = cooldown.isoformat(timespec="seconds")
    save_status(data, path)
    last_hour, last_24h = _usage_totals(usage_log, now)
    out_rec = {
        "origin": origin,
        "status": rec["status"],
        "stale": stale,
        "lock_released": lock_released,
        "_released_owner": eff_owner if lock_released else "",
        "recorded_queries": queries,
        "usage_last_hour": last_hour,
        "usage_last_24h": last_24h,
        "cooldown_until_utc": rec.get("cooldown_until_utc"),
        "note": rec.get("note", ""),
    }
    if rec["status"] in {"turnstile", "rate_limited", "down"} and rec.get("cooldown_until_utc"):
        out_rec["recheck_after_utc"] = rec["cooldown_until_utc"]
        out_rec["wakeup_timer_guidance"] = COOLDOWN_TIMER_GUIDANCE
        if rec["status"] == "turnstile":
            out_rec["consecutive_turnstile_hits"] = int(rec.get("consecutive_turnstile_hits", 1) or 1)
            if origin in CANONICAL_RECHECK_URLS:
                out_rec["canonical_recheck_url"] = CANONICAL_RECHECK_URLS[origin]
    pending_notify: tuple[str, str, str, datetime] | None = None
    if (
        rec["status"] == "auth_expired"
        and client == "browser"
        and not stale
        and (before.get("status") != "auth_expired" or not before.get("auth_alert_sent_utc"))
    ):
        pending_notify = (origin, family, rec.get("note", ""), now)
    return out_rec, pending_notify


def clear_cooldown(
    origin_or_url: str,
    note: str = "",
    ttl_hours: float = 12.0,
    path: Path = DEFAULT_PATH,
    now: datetime | None = None,
) -> dict:
    """Explicitly mark a portal ok and clear cooldown/lock after confirmed user unblock."""
    now = now or datetime.now(timezone.utc)
    origin = normalize_origin(origin_or_url)
    with _portal_status_lock(path):
        data = load_status(path)
        rec = data.setdefault("portals", {}).setdefault(origin, {"auth_required": True})
        prev = dict(rec)
        scope = _browser_scope(path, now)
        family = sign_in_views(origin, prev, scope, now)[0][0]
        own = (rec.get("browsers") or {}).get(family, {}).get("status")
        # Lifting a shared pause says nothing about a browser that was signed out before it.
        if prev.get("status", "unknown") in SIGN_IN_STATUSES or own not in SIGNED_OUT_STATUSES:
            _record_sign_in(origin, rec, prev, family, scope[0], now, status="ok", note=note)
        rec["status"] = "ok"
        rec["ttl_hours"] = ttl_hours
        rec["checked_utc"] = now.isoformat(timespec="seconds")
        rec["last_browser_ok_utc"] = now.isoformat(timespec="seconds")
        rec.pop("auth_alert_sent_utc", None)
        rec["consecutive_turnstile_hits"] = 0
        rec["consecutive_down_hits"] = 0
        rec["consecutive_429_hits"] = 0
        rec["aimd_scale"] = 1.0
        if note:
            rec["note"] = note
        rec.pop("cooldown_until_utc", None)
        rec.pop("active_session", None)
        save_status(data, path)
        return rec


def evaluate_portals(
    origins: list[str] | None = None,
    overnight: bool = False,
    path: Path = DEFAULT_PATH,
    now: datetime | None = None,
    *,
    browser_urls: list[str] | None = None,
    owner: str = "",
) -> dict:
    """Sort sites by readiness for the caller's browser (`owner`), or for the browser in use when none is given."""
    now = now or datetime.now(timezone.utc)
    data = load_status(path)
    portals = data.get("portals", {})
    selected = list(dict.fromkeys(normalize_origin(o) for o in origins)) if origins else sorted(portals)
    familysearch_signed_out = any(
        urlparse(url).hostname == "ident.familysearch.org" for url in browser_urls or []
    )
    if familysearch_signed_out and "familysearch.org" not in selected:
        selected.append("familysearch.org")

    ready: list[str] = []
    needs_user: list[dict] = []
    stale: list[str] = []
    turnstile_recheck: list[str] = []
    recheck_due: list[dict] = []

    scope = _browser_scope(path, now)
    for origin in selected:
        family, rec = _usable_view(origin, portals.get(origin, {}), scope, now, owner)
        cooldown_dt = _parse_iso(rec.get("cooldown_until_utc"))
        if rec.get("status") == "turnstile":
            eff_ts_cd = _turnstile_effective_cooldown(rec, cooldown_dt, origin=origin)
            if eff_ts_cd is not None:
                cooldown_dt = eff_ts_cd
        elif rec.get("status") == "down":
            eff_down_cd = _down_effective_cooldown(rec, cooldown_dt)
            if eff_down_cd is not None:
                cooldown_dt = eff_down_cd
        status = _effective_status(rec, now, cooldown_dt, origin=origin, overnight=overnight)
        auth_required = rec.get("auth_required", True)
        ttl_h = float(rec.get("ttl_hours", 6))
        checked_raw = rec.get("checked_utc")
        expired = True
        if auth_required is False and status == "ok":
            # Public no-login portals (e.g. data.matricula-online.eu) never expire on an auth-check TTL;
            # they still honor rate_limited / down / turnstile / blocked / cooldown states above.
            expired = False
        elif checked_raw:
            checked_dt = _parse_iso(checked_raw)
            if checked_dt is not None:
                expired = (now - checked_dt) > timedelta(hours=ttl_h)
        last_ok_dt = _parse_iso(rec.get("last_browser_ok_utc"))
        fresh_browser_ok = last_ok_dt is not None and (now - last_ok_dt) <= timedelta(hours=ttl_h)
        if overnight and origin in OVERNIGHT_SKIP_ORIGINS:
            needs_user.append({"origin": origin, "status": "turnstile_overnight_skip", "note": rec.get("note", "")})
            continue
        if status in BLOCKING_STATUSES:
            entry: dict = {"origin": origin, "status": status, "note": rec.get("note", "")}
            if status == "auth_expired" and family:
                entry["browser"] = family
            if status in {"turnstile", "down"} and cooldown_dt is not None and cooldown_dt > now:
                entry["cooldown_until_utc"] = cooldown_dt.isoformat(timespec="seconds")
                entry["remaining_hours"] = round(max(0.0, (cooldown_dt - now).total_seconds() / 3600.0), 1)
                if status == "turnstile":
                    entry["consecutive_turnstile_hits"] = max(1, int(rec.get("consecutive_turnstile_hits", 1) or 1))
                else:
                    entry["consecutive_down_hits"] = max(1, int(rec.get("consecutive_down_hits", 1) or 1))
            needs_user.append(entry)
            continue
        if cooldown_dt is not None and cooldown_dt > now:
            needs_user.append(
                {
                    "origin": origin,
                    "status": "cooldown",
                    "note": f"Cooldown active until {cooldown_dt.isoformat(timespec='seconds')}",
                }
            )
            continue
        if origin == "familysearch.org" and familysearch_signed_out:
            needs_user.append({
                "origin": origin,
                "status": "auth_expired",
                "note": "Current browser is at FamilySearch Identity. Try portal sign-in recovery before dispatch.",
            })
            continue
        if status == "turnstile_recheck":
            turnstile_recheck.append(origin)
            recheck_due.append({"origin": origin, "kind": "turnstile_recheck"})
            stale.append(origin)
        elif status in {"down_recheck", "auth_recheck"}:
            recheck_due.append({"origin": origin, "kind": status})
            stale.append(origin)
        elif status == "cooldown_expired":
            if fresh_browser_ok:
                ready.append(origin)
            else:
                stale.append(origin)
        elif expired:
            stale.append(origin)
        else:
            ready.append(origin)

    return {
        "ready": ready,
        "needs_user": needs_user,
        "stale": stale,
        "turnstile_recheck": turnstile_recheck,
        "recheck_due": recheck_due,
    }


def set_portal(
    origin: str,
    status: str,
    note: str = "",
    ttl_hours: float = 6.0,
    auth_required: bool = False,
    path: Path = DEFAULT_PATH,
    owner: str = "",
) -> dict:
    """Record an observed status. Without an `owner`, a sign-in result belongs to the browser the alert names."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid portal status '{status}' (allowed: {', '.join(sorted(VALID_STATUSES))})")
    canon = normalize_origin(origin)
    with _portal_status_lock(path):
        data = load_status(path)
        prev = data.setdefault("portals", {}).get(canon, {})
        rec = dict(prev)
        now_dt = datetime.now(timezone.utc)
        rec.update(
            {
                "status": status,
                "auth_required": auth_required or bool(prev.get("auth_required", False)),
                "ttl_hours": ttl_hours,
                "checked_utc": now_dt.isoformat(timespec="seconds"),
                "note": note or prev.get("note", ""),
            }
        )
        if status == "turnstile":
            hits = int(prev.get("consecutive_turnstile_hits", 0) or 0) + 1
            rec["consecutive_turnstile_hits"] = hits
            cd_hours = _turnstile_cooldown_hours(canon, hits)
            rec["cooldown_until_utc"] = (now_dt + timedelta(hours=cd_hours)).isoformat(timespec="seconds")
        elif status == "down":
            down_hits = int(prev.get("consecutive_down_hits", 0) or 0) + 1
            rec["consecutive_down_hits"] = down_hits
            cd_hours = _down_cooldown_hours(down_hits)
            rec["cooldown_until_utc"] = (now_dt + timedelta(hours=cd_hours)).isoformat(timespec="seconds")
        elif status == "ok":
            rec["consecutive_turnstile_hits"] = 0
            rec["consecutive_down_hits"] = 0
            rec.pop("cooldown_until_utc", None)
            rec.pop("user_signed_in_utc", None)
            rec.pop("auth_alert_sent_utc", None)
        scope = _browser_scope(path, now_dt)
        family = canonical_browser_family(owner) or sign_in_views(canon, prev, scope, now_dt)[0][0]
        before: dict = {}
        if status in {"ok", "auth_expired"}:
            before = _record_sign_in(canon, rec, prev, family, scope[0], now_dt, status=status, note=note)
        data["portals"][canon] = rec
        save_status(data, path)
    if status == "auth_expired" and (before.get("status") != "auth_expired" or not before.get("auth_alert_sent_utc")):
        _alert_signed_out(canon, family, rec.get("note", ""), path, now_dt)
    return rec


def ack_signin(
    origin: str,
    *,
    browser: str = "",
    path: Path = DEFAULT_PATH,
    now: datetime | None = None,
) -> dict:
    """Record user-reported sign-in so the ops banner clears immediately pending live verification.

    It applies to `browser`, or to the browser the alert names. Only that browser can confirm it.
    """
    canon = normalize_origin(origin)
    if not canon:
        raise ValueError(f"Invalid portal origin: {origin!r}")
    if browser and not canonical_browser_family(browser):
        raise ValueError(f"Unknown browser: {browser!r}")
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat(timespec="seconds")
    with _portal_status_lock(path):
        data = load_status(path)
        portals = data.setdefault("portals", {})
        prev = portals.get(canon, {}) if isinstance(portals.get(canon), dict) else {}
        rec = dict(prev)
        scope = _browser_scope(path, now_dt)
        family = canonical_browser_family(browser) or sign_in_views(canon, prev, scope, now_dt)[0][0]
        note = "User reported sign-in via Research Ops; verifying live on next wave."
        if family:
            _record_sign_in(canon, rec, prev, family, scope[0], now_dt, status="auth_recheck", note=note, reported=True)
            if rec.get("status") in {None, "auth_expired"}:
                rec["status"] = "auth_recheck"
        else:
            rec.update(status="auth_recheck", user_signed_in_utc=now_iso, checked_utc=now_iso, note=note)
            rec.pop("auth_alert_sent_utc", None)
        portals[canon] = rec
        save_status(data, path)
    return {
        "origin": canon,
        "status": "auth_recheck",
        "user_signed_in_utc": now_iso,
        "browser": family,
        "browser_label": browser_name(family),
    }


def _live_check_note(res: dict) -> str:
    """One-line reminder for the compact contract when the first page load is a check."""
    if res.get("status") == "turnstile_recheck":
        canon = CANONICAL_RECHECK_URLS.get(res["origin"], "canonical home/search page")
        return f" [TURNSTILE RECHECK: probe {canon} first; stop immediately on gate]"
    if "SIGN-IN NOT CHECKED IN THIS BROWSER" in res.get("prompt_guardrail", ""):
        canon = CANONICAL_RECHECK_URLS.get(res["origin"], "the home page")
        return f" [SIGN-IN CHECK: this browser has not been checked; load {canon} first and record ok or auth_expired]"
    return ""


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv:
        raw_argv = ["preflight"]
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    pf = sub.add_parser("preflight", aliases=["summary", "status"], help="Check portal readiness before launching a parallel wave")
    pf.add_argument("--origins", nargs="*", default=None)
    pf.add_argument("--overnight", action="store_true", help="Flag Turnstile/strict portals as skip-overnight")
    pf.add_argument("--browser-url", action="append", metavar="URL",
                    help="Observed address in the reused browser tab (read-only; detects FamilySearch Identity)")
    pf.add_argument("--owner", default="", help="Judge sign-in for this caller's browser (default: the browser in use)")
    pf.add_argument("--path", type=Path, default=DEFAULT_PATH)
    pf.add_argument("--json", action="store_true")

    apf = sub.add_parser("auth-preflight", help="Step-0 check of priority portal auth status to immediately flag login action items to the user")
    apf.add_argument("--include-dna", action="store_true", help="Also check DNA portals (23andMe, GEDmatch, FTDNA)")
    apf.add_argument(
        "--stale-hours",
        type=float,
        default=None,
        help="Override per-portal TTL when flagging 'ok' portals for a 1-probe live check (default: each portal's own ttl_hours so preflight matches evaluate_portals)",
    )
    apf.add_argument("--strict-exit", action="store_true", help="Exit 2 when user login action is required")
    apf.add_argument("--owner", default="", help="Judge sign-in for this caller's browser (default: the browser in use)")
    apf.add_argument("--path", type=Path, default=DEFAULT_PATH)
    apf.add_argument("--json", action="store_true")

    rd = sub.add_parser("recheck-due", help="List sites that need one live page load now (exit 2 when any is overdue)")
    rd.add_argument("--owner", default="", help="List only checks this caller's browser must do")
    rd.add_argument("--path", type=Path, default=DEFAULT_PATH)
    rd.add_argument("--json", action="store_true")

    po = sub.add_parser("put-off-recheck", help="Record why a due recheck is waiting, so it stops holding browser work")
    po.add_argument("origin")
    po.add_argument("--reason", required=True)
    po.add_argument("--hours", type=float, default=6.0)
    po.add_argument("--path", type=Path, default=DEFAULT_PATH)

    st = sub.add_parser("set", help="Record an observed portal status")
    st.add_argument("origin")
    st.add_argument("status", choices=sorted(VALID_STATUSES))
    st.add_argument("--note", default="")
    st.add_argument("--ttl-hours", type=float, default=6.0)
    st.add_argument("--auth-required", action="store_true")
    st.add_argument(
        "--owner",
        default="claude" if os.environ.get("CLAUDECODE") else "",
        help="Who looked, e.g. codex or agy-w1. A sign-in result applies to that browser only "
        "(default: claude inside Claude Code, else the browser the alert names)",
    )
    st.add_argument("--path", type=Path, default=DEFAULT_PATH)

    si = sub.add_parser("signed-in", help="Note that you signed in to a site, so that browser is checked next")
    si.add_argument("origin")
    si.add_argument("--browser", default="", help="claude, codex or antigravity (default: the browser the alert names)")
    si.add_argument("--path", type=Path, default=DEFAULT_PATH)

    bg = sub.add_parser("budget", help="Check rate-limit budget and emit browser pacing contract")
    bg.add_argument("origin")
    bg.add_argument("--queries", type=int, default=1)
    bg.add_argument("--owner", default="")
    bg.add_argument("--overnight", action="store_true")
    bg.add_argument("--force-owner", action="store_true", help="Override single-browser-owner guardrail for intentional transfer")
    bg.add_argument("--client", choices=sorted(VALID_CLIENTS), default="browser")
    bg.add_argument("--endpoint-class", default="default", help="Endpoint class: default, viewer, search, fts, catalog, download, api")
    bg.add_argument("--path", type=Path, default=DEFAULT_PATH)
    bg.add_argument("--quiet-banner", action="store_true", help="Emit 1-line compact rate-limit summary instead of full banner")
    bg.add_argument("--json", action="store_true")

    ss = sub.add_parser("start-session", help="Acquire an exclusive metered portal session slot")
    ss.add_argument("origin")
    ss.add_argument("--owner", required=True)
    ss.add_argument(
        "--queries",
        "--planned-queries",
        dest="queries",
        type=int,
        default=None,
        help="Planned query budget (default: auto-size to live allowed_queries, FRIC-434)",
    )
    ss.add_argument("--ttl-minutes", type=int, default=45)
    ss.add_argument("--overnight", action="store_true")
    ss.add_argument("--reauth", action="store_true", help="Reserve a sign-in-only slot, even when login has expired")
    ss.add_argument("--force-owner", action="store_true", help="Override single-browser-owner guardrail for intentional transfer")
    ss.add_argument("--client", choices=sorted(VALID_CLIENTS), default="browser")
    ss.add_argument("--endpoint-class", default="default", help="Endpoint class: default, viewer, search, fts, catalog, download, api")
    ss.add_argument("--path", type=Path, default=DEFAULT_PATH)
    ss.add_argument("--quiet-banner", action="store_true", help="Emit 1-line compact rate-limit summary instead of full banner")
    ss.add_argument("--json", action="store_true")

    ru = sub.add_parser("record-usage", help="Record completed portal queries and enforce cooldown")
    ru.add_argument("--session-id", default="")
    ru.add_argument("origin")
    ru.add_argument("--queries", type=int, required=True)
    ru.add_argument("--owner", default="")
    ru.add_argument("--status", "--outcome", dest="status", choices=sorted(VALID_STATUSES), default="ok")
    ru.add_argument("--note", default="")
    ru.add_argument("--site-wide", action="store_true",
                    help="Confirm a site-wide block on FamilySearch/Ancestry (otherwise a film-level note)")
    ru.add_argument("--client", choices=sorted(VALID_CLIENTS), default="browser",
                    help="Client context: browser (Hub signed-in), cli (curl/Python), or private_browser (isolated)")
    ru.add_argument("--endpoint-class", default="default", help="Endpoint class: default, viewer, search, fts, catalog, download, api")
    ru.add_argument("--latency-ms", type=float, default=None, help="Optional median/observed request latency in ms")
    ru.add_argument("--path", type=Path, default=DEFAULT_PATH)
    ru.add_argument("--json", action="store_true")

    rl = sub.add_parser("record-load", help="Stream a per-load timestamp into usage_log & renew active session lease")
    rl.add_argument("origin")
    rl.add_argument("--owner", default="")
    rl.add_argument("--session-id", default="")
    rl.add_argument("--count", type=int, default=1)
    rl.add_argument("--endpoint-class", default="default")
    rl.add_argument("--latency-ms", type=float, default=None)
    rl.add_argument("--ttl-minutes", type=int, default=45)
    rl.add_argument("--client", choices=sorted(VALID_CLIENTS), default="browser")
    rl.add_argument("--path", type=Path, default=DEFAULT_PATH)
    rl.add_argument("--json", action="store_true")

    cc = sub.add_parser("clear-cooldown", help="Clear portal cooldown/block after user confirms unblock")
    cc.add_argument("origin")
    cc.add_argument("--note", default="")
    cc.add_argument("--ttl-hours", type=float, default=12.0)
    cc.add_argument("--path", type=Path, default=DEFAULT_PATH)

    cq = sub.add_parser("check-query", help="Validate/split a Newspapers.com boolean query against the >4 OR limit")
    cq.add_argument("query", help="Search query string")
    cq.add_argument("--max-or", type=int, default=NEWSPAPERS_MAX_OR_OPERATORS)
    cq.add_argument("--split-max-or", type=int, default=NEWSPAPERS_SAFE_OR_OPERATORS)
    cq.add_argument("--json", action="store_true")

    bp = sub.add_parser("check-browser-pipe", help="Diagnose native browser pipe availability and open-API fallback")
    bp.add_argument("--error", default="", help="Observed browser/IAB adapter error message")
    bp.add_argument("--pipe-path", default=None, help="Optional native browser pipe socket path to check")
    bp.add_argument("--json", action="store_true")

    kd = sub.add_parser("keepalive-due", help="Check whether any signed-in short-TTL portal needs a 0-query idle keepalive refresh")
    kd.add_argument("--origins", nargs="*", default=None)
    kd.add_argument("--path", type=Path, default=DEFAULT_PATH)
    kd.add_argument("--json", action="store_true")

    cfg_p = sub.add_parser("configure", help="Configure local portal subscriptions & browser mode in .ledger/local/portals.json")
    cfg_p.add_argument("origin", nargs="?", default=None, help="Optional portal origin (e.g. archion.de, ancestry.com, familysearch.org)")
    cfg_p.add_argument("--expires", default=None, help="Optional subscription expiry date (YYYY-MM-DD)")
    cfg_p.add_argument("--plan", default=None, help="Optional plan description (e.g. monthly-pass, free)")
    cfg_p.add_argument("--inactive", action="store_true", help="Mark this portal subscription inactive")
    cfg_p.add_argument("--browser-mode", choices=["auto", "antigravity", "mcp", "open"], default=None, help="Preferred browser integration mode")
    cfg_p.add_argument("--enforce-single-owner", dest="enforce_single_owner", action="store_true", default=None, help="Enforce single browser profile owner per commercial portal")
    cfg_p.add_argument("--no-enforce-single-owner", dest="enforce_single_owner", action="store_false", help="Disable single browser profile owner guardrail")
    cfg_p.add_argument("--portal-owner", action="append", default=[], metavar="ORIGIN=FAMILY", help="Assign canonical browser family for an origin (e.g. archion.de=antigravity)")
    cfg_p.add_argument("--keepalive-minutes", action="append", default=[], metavar="ORIGIN=MINUTES", help="Configure idle keepalive minutes for an origin (0 disables)")
    cfg_p.add_argument("--notify-macos", dest="notify_macos", action="store_true", default=None, help="Enable macOS Notification Center alerts on auth_expired")
    cfg_p.add_argument("--no-notify-macos", dest="notify_macos", action="store_false", help="Disable macOS Notification Center alerts")
    cfg_p.add_argument("--notify-imessage", default=None, help="Optional iMessage recipient for auth_expired alerts (empty string clears)")
    cfg_p.add_argument("--notify-ntfy", default=None, help="Optional ntfy.sh / webhook URL for auth_expired alerts (empty string clears)")
    cfg_p.add_argument("--notify-cooldown-minutes", type=float, default=None, help="Dedup cooldown between repeat auth_expired alerts per portal")
    cfg_p.add_argument("--json", action="store_true")

    args = parser.parse_args(raw_argv)
    if args.command == "recheck-due":
        due = due_rechecks(args.path, owner=args.owner)
        if args.json:
            print(json.dumps(due, indent=2, ensure_ascii=False))
        else:
            for row in due:
                state = (
                    f"put off until {row['put_off_until_utc']}: {row['put_off_reason']}" if row["put_off_until_utc"]
                    else "OVERDUE" if row["held"] else "due"
                )
                print(f"  - {row['label']} ({row['origin']}): {row['reason']} [{state}]. Load {row['url']} once in {row['browser_label']}.")
            if not due:
                print("No site is waiting for a recheck.")
        return 2 if any(row["held"] for row in due) else 0

    if args.command == "signed-in":
        try:
            res = ack_signin(args.origin, browser=args.browser, path=args.path)
        except ValueError as error:
            parser.error(str(error))
        print(f"Sign-in noted for {res['origin']} in {res['browser_label']}. That browser is checked next.")
        return 0

    if args.command == "put-off-recheck":
        try:
            res = put_off_recheck(args.origin, args.reason, hours=args.hours, path=args.path)
        except ValueError as error:
            parser.error(str(error))
        print(f"{res['origin']} recheck put off until {res['until_utc']}: {res['reason']}")
        return 0

    if args.command == "auth-preflight":
        res = auth_preflight(
            path=args.path, include_dna=args.include_dna, stale_ok_hours=args.stale_hours, owner=args.owner
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if res["action_required"]:
                print("PORTAL AUTH PREFLIGHT — NON-BLOCKING LOGIN NOTICE (skipped automatically while all other lanes run):")
                for row in res["action_required"]:
                    note_bit = f" — {row['note'][:110]}" if row["note"] else ""
                    action = "LOGIN NEEDED" if row["status"] == "auth_expired" else "ACCESS BLOCKED"
                    queued = f", {row['waiting_targets']} queued target(s) use it" if row["waiting_targets"] else ""
                    print(f"  - [{action}] {row['label']} ({row['origin']}, {row['status']}{queued}) in {row['browser_label']}: {row['login_url']}{note_bit}")
            elif res["verify_live"] or res["deferred"]:
                print("PORTAL AUTH PREFLIGHT — no confirmed login action needed.")
            else:
                print("PORTAL AUTH PREFLIGHT — ALL CLEAR (no user login action needed).")
            if res["verify_live"]:
                print("  1-probe live browser auth check recommended:")
                for row in res["verify_live"]:
                    age_s = f", checked {row['checked_age_hours']}h ago" if row["checked_age_hours"] is not None else ""
                    print(f"  - [VERIFY LIVE] {row['label']} ({row['origin']}, {row['status']}{age_s}) in {row['browser_label']}: {row['login_url']}")
            for row in res["deferred"]:
                until = f" until {row['cooldown_until_utc']}" if row["cooldown_until_utc"] else ""
                print(f"  - [DEFERRED] {row['label']} ({row['origin']}, {row['status']}){until}")
            if res["signed_out_idle"]:
                names = ", ".join(r["label"] for r in res["signed_out_idle"])
                print(f"  Signed out, but no queued work uses it: {names}")
            if res["ready"]:
                ok_list = ", ".join(f"{r['label']} ({r['status']})" for r in res["ready"])
                print(f"  Ready: {ok_list}")
            if res.get("keepalive_due"):
                for row in res["keepalive_due"]:
                    print(
                        f"  - [KEEPALIVE DUE] {row['origin']} idle {row['idle_minutes']}m "
                        f"(>={row['threshold_minutes']}m): 0-query reload {row['url']}"
                    )
        return 2 if (args.strict_exit and res["has_user_action"]) else 0

    if args.command == "keepalive-due":
        res = evaluate_keepalive(path=args.path, origins=args.origins)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if res["due"]:
                print(f"Portal Keepalive Due ({len(res['due'])}):")
                for row in res["due"]:
                    print(f"  - {row['origin']} (idle {row['idle_minutes']}m >= {row['threshold_minutes']}m): {row['action']}")
            else:
                print("Portal Keepalive — none due.")
        return 0

    if args.command == "configure":
        from genealogy_harness.config import resolve_roots as _resolve_roots
        roots = _resolve_roots(ROOT)
        portals_file = roots.local_state_root / "portals.json"
        portals_file.parent.mkdir(parents=True, exist_ok=True)
        local_data = _load_local_portals(roots.archive_root)
        local_data.setdefault("schema_version", 1)
        subs = local_data.setdefault("subscriptions", {})
        prefs = local_data.setdefault("preferences", {})
        if args.browser_mode:
            prefs["browser_mode"] = args.browser_mode
        if args.enforce_single_owner is not None:
            prefs["enforce_single_browser_owner"] = bool(args.enforce_single_owner)
        if args.portal_owner:
            owners = dict(prefs.get("portal_browser_owners") or {})
            for spec in args.portal_owner:
                if "=" not in spec:
                    raise ValueError(f"Invalid --portal-owner {spec!r}; expected ORIGIN=FAMILY")
                raw_o, raw_f = spec.split("=", 1)
                fam = canonical_browser_family(raw_f)
                if not fam or fam not in VALID_BROWSER_OWNERS:
                    raise ValueError(
                        f"Invalid browser owner family {raw_f!r} (allowed: {', '.join(sorted(VALID_BROWSER_OWNERS))})"
                    )
                owners[normalize_origin(raw_o)] = fam
            prefs["portal_browser_owners"] = owners
        if args.keepalive_minutes:
            ka = dict(prefs.get("keepalive_idle_minutes") or {})
            for spec in args.keepalive_minutes:
                if "=" not in spec:
                    raise ValueError(f"Invalid --keepalive-minutes {spec!r}; expected ORIGIN=MINUTES")
                raw_o, raw_m = spec.split("=", 1)
                ka[normalize_origin(raw_o)] = float(raw_m)
            prefs["keepalive_idle_minutes"] = ka
        if (
            args.notify_macos is not None
            or args.notify_imessage is not None
            or args.notify_ntfy is not None
            or args.notify_cooldown_minutes is not None
        ):
            notif = dict(prefs.get("notifications") or {})
            if args.notify_macos is not None:
                notif["macos"] = bool(args.notify_macos)
            if args.notify_imessage is not None:
                if args.notify_imessage.strip():
                    notif["imessage_to"] = args.notify_imessage.strip()
                else:
                    notif.pop("imessage_to", None)
            if args.notify_ntfy is not None:
                if args.notify_ntfy.strip():
                    notif["ntfy_url"] = args.notify_ntfy.strip()
                else:
                    notif.pop("ntfy_url", None)
            if args.notify_cooldown_minutes is not None:
                notif["cooldown_minutes"] = float(args.notify_cooldown_minutes)
            notif["enabled"] = bool(
                notif.get("macos") or notif.get("imessage_to") or notif.get("ntfy_url")
            )
            prefs["notifications"] = notif
        if args.origin:
            canon = normalize_origin(args.origin)
            entry = dict(subs.get(canon) or {})
            entry["active"] = not args.inactive
            if args.expires:
                date.fromisoformat(args.expires)  # validate ISO date
                entry["expires"] = args.expires
            if args.plan is not None:
                entry["plan"] = args.plan
            subs[canon] = entry
        portals_file.write_text(json.dumps(local_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if args.json:
            redacted = json.loads(json.dumps(local_data))
            rn = (redacted.get("preferences") or {}).get("notifications")
            if isinstance(rn, dict):
                if rn.get("imessage_to"):
                    rn["imessage_to"] = "[redacted]"
                if rn.get("ntfy_url"):
                    rn["ntfy_url"] = "[redacted]"
            print(json.dumps({"path": str(portals_file), "config": redacted}, indent=2, ensure_ascii=False))
        else:
            print(f"Updated local portal config: {portals_file}")
            print(f"  browser_mode  : {prefs.get('browser_mode', 'auto')}")
            print(f"  single_owner  : {bool(prefs.get('enforce_single_browser_owner'))}")
            if prefs.get("portal_browser_owners"):
                print(f"  portal_owners : {prefs['portal_browser_owners']}")
            if prefs.get("notifications"):
                n = prefs["notifications"]
                print(
                    f"  notifications : enabled={bool(n.get('enabled'))} macos={bool(n.get('macos'))} "
                    f"imessage={bool(n.get('imessage_to'))} ntfy={bool(n.get('ntfy_url'))}"
                )
            print(f"  subscriptions : {', '.join(sorted(subs)) or '(none)'}")
        return 0
    if args.command == "check-browser-pipe":
        diag = diagnose_browser_pipe(args.error, pipe_path=args.pipe_path)
        if args.json:
            print(json.dumps(diag, indent=2, ensure_ascii=False))
        else:
            tag = "AVAILABLE" if diag["browser_pipe_available"] else "UNAVAILABLE -> cli_open"
            print(f"Browser Pipe [{tag}]: {diag['guidance']}")
        return 0 if diag["browser_pipe_available"] else 2
    if args.command == "check-query":
        res = validate_newspapers_query(args.query, max_or=args.max_or, split_max_or=args.split_max_or)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            tag = "OK" if res["valid"] else "INVALID"
            print(f"Newspapers.com Query [{tag}] or_count={res['or_count']} (max={res['max_or']})")
            if res["reason"]:
                print(f"  - {res['reason']}")
            for idx, sq in enumerate(res["suggested_queries"], 1):
                print(f"  [{idx}] {sq}")
        return 0 if res["valid"] else 2
    if args.command == "set":
        rec = set_portal(
            args.origin,
            args.status,
            note=args.note,
            ttl_hours=args.ttl_hours,
            auth_required=args.auth_required,
            path=args.path,
            owner=args.owner,
        )
        print(json.dumps({normalize_origin(args.origin): rec}, indent=2))
        return 0

    if args.command == "clear-cooldown":
        rec = clear_cooldown(args.origin, note=args.note, ttl_hours=args.ttl_hours, path=args.path)
        print(json.dumps({normalize_origin(args.origin): rec}, indent=2))
        return 0

    if args.command == "budget":
        res = evaluate_budget(
            args.origin,
            requested_queries=args.queries,
            path=args.path,
            overnight=args.overnight,
            client=args.client,
            owner=args.owner,
            force_owner=args.force_owner,
            endpoint_class=args.endpoint_class,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            verdict = "ALLOWED" if res["allowed"] else "DENIED"
            day_cap_lbl = res["policy"].get("max_queries_per_day") or "AIMD"
            print(
                f"Portal Budget [{verdict}] {res['origin']}: allowed_queries={res['allowed_queries']} "
                f"(max_concurrent={res['policy']['max_concurrent']}, "
                f"last_1h={res['usage_last_hour']}/{res['policy']['max_queries_per_hour']}, "
                f"last_24h={res['usage_last_24h']}/{day_cap_lbl}, "
                f"min_delay={res['policy']['min_delay_seconds']}s)"
            )
            for reason in res["reasons"]:
                print(f"  - BLOCKED: {reason}")
            if res.get("wakeup_timer_guidance"):
                print(f"  - TIMER RULE: {res['wakeup_timer_guidance']}")
            if res["allowed"]:
                quiet = bool(getattr(args, "quiet_banner", False) or os.environ.get("GENEALOGY_QUIET_PORTAL_BANNER") == "1")
                if quiet:
                    pol = res["policy"]
                    recheck_note = _live_check_note(res)
                    print(
                        f"Contract ({res['origin']}): <= {res['allowed_queries']} queries, "
                        f"min_delay={pol['min_delay_seconds']}s, max_concurrent={pol['max_concurrent']}, "
                        f"stop immediately on 429/403/CAPTCHA; NEVER put bot/CAPTCHA keywords in `.click()` scripts "
                        f"(return plain status/title/text instead).{recheck_note}"
                    )
                else:
                    print("\n" + res["prompt_guardrail"])
        return 0 if res["allowed"] else 2

    if args.command == "start-session":
        res = start_session(
            args.origin,
            owner=args.owner,
            planned_queries=args.queries,
            ttl_minutes=args.ttl_minutes,
            path=args.path,
            overnight=args.overnight,
            reauth=args.reauth,
            client=args.client,
            force_owner=args.force_owner,
            endpoint_class=args.endpoint_class,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            verdict = "LOCKED" if res["allowed"] else "DENIED"
            eff_q = (
                res.get("planned_queries")
                or (res.get("active_session") or {}).get("planned_queries")
                or res.get("allowed_queries")
                or args.queries
                or 5
            )
            print(f"Portal Session [{verdict}] {res['origin']} owner={args.owner} planned_queries={eff_q} session_id={res.get('session_id', '')}")
            for reason in res["reasons"]:
                print(f"  - BLOCKED: {reason}")
            if res.get("wakeup_timer_guidance"):
                print(f"  - TIMER RULE: {res['wakeup_timer_guidance']}")
            if res["allowed"]:
                quiet = bool(getattr(args, "quiet_banner", False) or os.environ.get("GENEALOGY_QUIET_PORTAL_BANNER") == "1")
                if quiet:
                    pol = res.get("policy") or {}
                    recheck_note = _live_check_note(res)
                    print(
                        f"Contract ({res['origin']}): <= {eff_q} queries, "
                        f"min_delay={pol.get('min_delay_seconds', '?')}s, "
                        f"max_concurrent={pol.get('max_concurrent', 1)}, stop immediately on 429/403/CAPTCHA; "
                        f"NEVER put bot/CAPTCHA keywords in `.click()` scripts (return plain status/title/text instead).{recheck_note}"
                    )
                else:
                    print("\n" + res["prompt_guardrail"])
        return 0 if res["allowed"] else 2

    if args.command == "record-load":
        res = record_load(
            args.origin,
            owner=args.owner,
            session_id=args.session_id,
            count=args.count,
            endpoint_class=args.endpoint_class,
            latency_ms=args.latency_ms,
            ttl_minutes=args.ttl_minutes,
            path=args.path,
            client=args.client,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(
                f"Streamed {res['logged_count']} load(s) on {res['origin']} "
                f"[endpoint={res['endpoint_class']}, lease_renewed={res['lease_renewed']}, "
                f"session_logged={res['session_logged_total']}, 1h={res['usage_last_hour']}, 24h={res['usage_last_24h']}]"
            )
        return 0

    if args.command == "record-usage":
        res = record_usage(
            args.origin,
            queries=args.queries,
            owner=args.owner,
            session_id=args.session_id,
            status=args.status,
            note=args.note,
            path=args.path,
            site_wide=args.site_wide,
            client=args.client,
            endpoint_class=args.endpoint_class,
            latency_ms=args.latency_ms,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(
                f"Recorded {res['recorded_queries']} queries on {res['origin']} "
                f"[status={res['status']}, lock_released={res.get('lock_released', False)}, "
                f"1h={res['usage_last_hour']}, 24h={res['usage_last_24h']}, "
                f"cooldown_until={res['cooldown_until_utc']}]"
            )
            if res.get("status") in {"turnstile", "rate_limited"} and res.get("recheck_after_utc"):
                canon = res.get("canonical_recheck_url") or "canonical home/search URL"
                hits = res.get("consecutive_turnstile_hits")
                hit_tag = f" (hit #{hits})" if hits else ""
                print(
                    f"  Next: schedule TimerCondition='never' wakeup at {res['recheck_after_utc']} "
                    f"for a single-probe recheck on {canon}{hit_tag}; do NOT park permanently on a first transient hit."
                )
            if res.get("stale"):
                holder = res.get("active_session_owner")
                holder_msg = f" (still held by owner={holder!r})" if holder else ""
                print(
                    f"WARNING: stale/mismatched session report for {res['origin']}{holder_msg} — "
                    "active_session lock was NOT released; pass the matching --session-id or --owner.",
                    file=sys.stderr,
                )
        return 2 if res.get("stale") else 0

    report = evaluate_portals(
        origins=args.origins, overnight=args.overnight, path=args.path, browser_urls=args.browser_url, owner=args.owner
    )
    local_cfg = _load_local_portals(args.path.parent.parent if args.path.parent.name == "project" else ROOT)
    local_subs = local_cfg.get("subscriptions") or {}
    local_prefs = local_cfg.get("preferences") or {}
    sub_summary: dict[str, dict] = {}
    today_d = date.today()
    for skey, sdata in local_subs.items():
        if not isinstance(sdata, dict):
            continue
        exp = _parse_subscription_expiry(local_cfg, skey)
        days_left = (exp - today_d).days if exp else None
        sub_summary[normalize_origin(skey)] = {
            "active": bool(sdata.get("active", True)) and (days_left is None or days_left >= 0),
            "expires": exp.isoformat() if exp else None,
            "days_remaining": days_left,
            "plan": sdata.get("plan") or "",
        }
    report["local_browser_mode"] = local_prefs.get("browser_mode", "auto")
    report["enforce_single_browser_owner"] = bool(local_prefs.get("enforce_single_browser_owner"))
    report["local_subscriptions"] = sub_summary
    report["keepalive_due"] = evaluate_keepalive(path=args.path, origins=args.origins)["due"]
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"Portal Preflight — Ready ({len(report['ready'])}): {', '.join(report['ready']) or 'none'}")
    if report.get("recheck_due"):
        priority_recheck = [
            f"{r['origin']} ({r['kind']})"
            for r in report["recheck_due"]
            if get_rate_policy(r["origin"]) is not None or r["origin"] in sub_summary
        ]
        other_cnt = len(report["recheck_due"]) - len(priority_recheck)
        if priority_recheck:
            suffix = f" (+{other_cnt} other hosts)" if other_cnt > 0 else ""
            print(f"Recheck ready (single-probe): {', '.join(priority_recheck)}{suffix}")
        else:
            sample = [f"{r['origin']} ({r['kind']})" for r in report["recheck_due"][:6]]
            suffix = f" (+{other_cnt - len(sample)} more)" if other_cnt > len(sample) else ""
            print(f"Recheck ready (single-probe): {', '.join(sample)}{suffix}")
    if sub_summary:
        parts = []
        for orig, info in sorted(sub_summary.items()):
            tag = "active" if info["active"] else "expired/inactive"
            if info["days_remaining"] is not None:
                tag += f", {info['days_remaining']}d left"
            parts.append(f"{orig} ({tag})")
        print(f"Configured subscriptions ({report['local_browser_mode']}): {', '.join(parts)}")
    else:
        print(f"Browser mode: {report['local_browser_mode']} (no local subscriptions in .ledger/local/portals.json)")
    if report["needs_user"]:
        print("Access needs attention (attempt routine sign-in recovery for auth_expired before handoff):")
        for item in report["needs_user"]:
            cd_hint = ""
            if item.get("status") in {"turnstile", "down"} and item.get("cooldown_until_utc"):
                hits = item.get("consecutive_turnstile_hits") or item.get("consecutive_down_hits") or 1
                rem_h = float(item.get("remaining_hours") or 0.0)
                rem_label = f"~{max(1, int(round(rem_h * 60)))}m" if rem_h < 1.0 else f"~{rem_h}h"
                cd_hint = (
                    f" [cooldown {rem_label} remaining until {item['cooldown_until_utc']}, "
                    f"hit #{hits}; auto single-probe recheck after expiry]"
                )
            where = f" in {browser_name(item['browser'])}" if item.get("browser") else ""
            print(f"  - {item['origin']} [{item['status']}{where}]: {item['note']}{cd_hint}")
    if report.get("turnstile_recheck"):
        print(f"Turnstile cooldown expired (safe single-probe recheck): {', '.join(report['turnstile_recheck'])}")
    other_recheck = [
        f"{r['origin']} ({r['kind']})"
        for r in (report.get("recheck_due") or [])
        if r.get("kind") != "turnstile_recheck"
    ]
    if other_recheck:
        print(f"Outage/Auth cooldown expired (safe single-probe recheck): {', '.join(other_recheck)}")
    if report["stale"]:
        print(f"Stale TTL (re-verify): {', '.join(report['stale'])}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as err:
        sys.exit(str(err))
