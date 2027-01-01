"""Sleep guard (`caffeinate`) and deduplicated `auth_expired` alerts for long research runs.

Prevents macOS sleep from invalidating signed viewer tiles (e.g., Archion post-sleep 403s)
or stalling git checkpoints, and notifies the operator when a priority portal genuinely
requires a manual sign-in without exposing credentials to agents.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from typing import Any
from uuid import uuid4

from genealogy_harness.config import (
    load_local_portals as _load_local_portals,
    resolve_archive_root as _resolve_archive_root,
)
from genealogy_harness.engine.task_claim import pid_is_alive as _pid_is_alive
from genealogy_harness.filelock import exclusive_lock as _exclusive_lock

DEFAULT_MAX_HOURS = 16.0
DEFAULT_NOTIFY_COOLDOWN_MINUTES = 30.0
STATE_SUBDIR = Path(".cache") / "session-guard"
CAFFEINATE_BIN = "/usr/bin/caffeinate"
OSASCRIPT_BIN = "/usr/bin/osascript"
PMSET_BIN = "/usr/bin/pmset"
VALID_DOWNTIME_CAUSES = frozenset({
    "sleep",
    "login",
    "rate_limit",
    "turnstile",
    "focus",
    "provider_quota",
    "outage",
    "other",
})
_BATT_PCT_RE = re.compile(r"(\d{1,3})%")


def default_state_dir(archive_root: Path | None = None) -> Path:
    root = archive_root if archive_root is not None else _resolve_archive_root()
    return Path(root).resolve() / STATE_SUBDIR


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


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
    try:
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _caffeinate_path() -> str | None:
    if sys.platform != "darwin":
        return None
    if Path(CAFFEINATE_BIN).is_file():
        return CAFFEINATE_BIN
    return shutil.which("caffeinate")


def _osascript_path() -> str | None:
    if sys.platform != "darwin":
        return None
    if Path(OSASCRIPT_BIN).is_file():
        return OSASCRIPT_BIN
    return shutil.which("osascript")


def _pmset_path() -> str | None:
    if sys.platform != "darwin":
        return None
    if Path(PMSET_BIN).is_file():
        return PMSET_BIN
    return shutil.which("pmset")


def parse_pmset_batt(raw: str) -> dict[str, Any]:
    """Parse `pmset -g batt` output into structured AC/battery state."""
    text = raw or ""
    lower = text.lower()
    on_ac: bool | None = None
    if "'ac power'" in lower:
        on_ac = True
    elif "'battery power'" in lower:
        on_ac = False
    m_pct = _BATT_PCT_RE.search(text)
    pct = int(m_pct.group(1)) if m_pct else None
    charging = (
        "; charging;" in lower or lower.endswith("; charging")
    ) and "not charging" not in lower and "discharging" not in lower
    warning: str | None = None
    if on_ac is False:
        pct_s = f" ({pct}%)" if pct is not None else ""
        warning = (
            f"Laptop is on BATTERY power{pct_s} — caffeinate -s only prevents system sleep on AC power "
            "and cannot prevent a flat battery or lid-close sleep. Plug into AC power for unattended runs."
        )
    return {
        "supported": True,
        "on_ac": on_ac,
        "battery_pct": pct,
        "charging": charging,
        "warning": warning,
    }


def power_status() -> dict[str, Any]:
    """Query macOS `pmset -g batt` to detect unplugged/battery state (graceful fallback off-macOS)."""
    pmset = _pmset_path()
    if not pmset:
        return {"supported": False, "on_ac": None, "battery_pct": None, "charging": False, "warning": None}
    try:
        proc = subprocess.run([pmset, "-g", "batt"], capture_output=True, text=True, timeout=3, check=False)
        if proc.returncode != 0:
            return {"supported": True, "on_ac": None, "battery_pct": None, "charging": False, "warning": None}
        return parse_pmset_batt(proc.stdout)
    except (OSError, subprocess.SubprocessError):
        return {"supported": True, "on_ac": None, "battery_pct": None, "charging": False, "warning": None}


def log_downtime(
    cause: str,
    minutes: float,
    *,
    origin: str = "",
    note: str = "",
    state_dir: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Append a blocked/lost research-time event to `.cache/session-guard/downtime.jsonl`."""
    norm_cause = (cause or "").strip().lower()
    if norm_cause not in VALID_DOWNTIME_CAUSES:
        raise ValueError(
            f"Invalid downtime cause {cause!r} (allowed: {', '.join(sorted(VALID_DOWNTIME_CAUSES))})"
        )
    mins_raw = float(minutes)
    if not math.isfinite(mins_raw) or mins_raw < 0:
        raise ValueError("minutes must be a finite number >= 0")
    mins = round(mins_raw, 2)
    sdir = Path(state_dir) if state_dir is not None else default_state_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    lock_path = sdir / ".downtime.lock"
    log_path = sdir / "downtime.jsonl"
    now_dt = now or datetime.now(timezone.utc)
    entry = {
        "ts_utc": now_dt.isoformat(timespec="seconds"),
        "cause": norm_cause,
        "minutes": mins,
        "origin": (origin or "").strip().lower(),
        "note": " ".join((note or "").split()).strip()[:200],
    }
    with _exclusive_lock(lock_path):
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def downtime_summary(
    *,
    days: float = 7.0,
    state_dir: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Aggregate logged blocked/lost research minutes by cause over the trailing window."""
    sdir = Path(state_dir) if state_dir is not None else default_state_dir()
    log_path = sdir / "downtime.jsonl"
    now_dt = now or datetime.now(timezone.utc)
    cutoff = now_dt - timedelta(days=max(0.0, float(days)))
    by_cause: dict[str, dict[str, Any]] = {}
    total_minutes = 0.0
    total_events = 0
    if log_path.is_file():
        for raw_line in log_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            ts = _parse_iso(row.get("ts_utc"))
            if ts is not None and ts < cutoff:
                continue
            cause = str(row.get("cause") or "other").strip().lower()
            try:
                mins = float(row.get("minutes") or 0.0)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(mins) or mins < 0:
                continue
            bucket = by_cause.setdefault(cause, {"events": 0, "minutes": 0.0})
            bucket["events"] += 1
            bucket["minutes"] = round(bucket["minutes"] + mins, 2)
            total_minutes = round(total_minutes + mins, 2)
            total_events += 1
    ranked = [
        {"cause": k, "events": v["events"], "minutes": v["minutes"], "hours": round(v["minutes"] / 60.0, 2)}
        for k, v in sorted(by_cause.items(), key=lambda kv: (-kv[1]["minutes"], kv[0]))
    ]
    return {
        "window_days": float(days),
        "total_events": total_events,
        "total_minutes": total_minutes,
        "total_hours": round(total_minutes / 60.0, 2),
        "by_cause": ranked,
        "log_path": str(log_path),
    }


def _process_identity(pid: int) -> tuple[str, str] | None:
    """Return `(lstart, basename_comm)` for `pid` on POSIX, or None if unreadable/not running."""
    if pid <= 0 or not _pid_is_alive(pid):
        return None
    ps_bin = "/bin/ps" if Path("/bin/ps").is_file() else shutil.which("ps")
    if not ps_bin:
        return None
    try:
        proc = subprocess.run(
            [ps_bin, "-o", "lstart=,comm=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        line = (proc.stdout or "").strip()
        if proc.returncode != 0 or not line:
            return None
        # `lstart` is 5 space-separated fields on macOS/BSD (`Mon Dec 28 19:00:00 2026`), followed by comm
        parts = line.split(None, 5)
        if len(parts) < 6:
            return None
        lstart = " ".join(parts[:5])
        comm = Path(parts[5].strip()).name.lower()
        return lstart, comm
    except (OSError, subprocess.SubprocessError):
        return None


def _matches_recorded_caffeinate(raw: dict[str, Any]) -> bool:
    """Verify the PID in `awake.json` is still the exact `caffeinate` process we spawned."""
    pid = int(raw.get("caffeinate_pid") or 0)
    if pid <= 0 or not _pid_is_alive(pid):
        return False
    rec_lstart = str(raw.get("caffeinate_lstart") or "").strip()
    rec_comm = str(raw.get("caffeinate_comm") or "caffeinate").strip().lower()
    ident = _process_identity(pid)
    if ident is None:
        # Fallback only if `ps` is unavailable AND no recorded lstart exists (e.g., mocked tests)
        return not rec_lstart
    live_lstart, live_comm = ident
    if live_comm != rec_comm:
        return False
    if rec_lstart and live_lstart != rec_lstart:
        return False
    return True


def awake_status(
    *,
    state_dir: Path | None = None,
    now: datetime | None = None,
    prune: bool = True,
) -> dict[str, Any]:
    """Return current sleep-guard status; pass `prune=False` for strictly non-mutating reads."""
    sdir = Path(state_dir) if state_dir is not None else default_state_dir()
    state_file = sdir / "awake.json"
    now_dt = now or datetime.now(timezone.utc)
    supported = _caffeinate_path() is not None
    pwr = power_status()
    raw = _read_json(state_file)
    if not raw:
        return {
            "active": False,
            "supported": supported,
            "power": pwr,
            "state_file": str(state_file),
        }
    pid = int(raw.get("caffeinate_pid") or 0)
    expires_dt = _parse_iso(raw.get("expires_utc"))
    alive = _matches_recorded_caffeinate(raw)
    expired = expires_dt is not None and expires_dt <= now_dt
    if not alive or expired:
        cleaned = False
        if prune:
            lock_path = sdir / ".awake.lock"
            sdir.mkdir(parents=True, exist_ok=True)
            with _exclusive_lock(lock_path):
                cur = _read_json(state_file)
                if cur and cur.get("caffeinate_pid") == raw.get("caffeinate_pid") and cur.get("started_utc") == raw.get("started_utc"):
                    state_file.unlink(missing_ok=True)
                    cleaned = True
        return {
            "active": False,
            "supported": supported,
            "cleaned_stale": cleaned,
            "power": pwr,
            "state_file": str(state_file),
        }
    remaining_min = (
        round(max(0.0, (expires_dt - now_dt).total_seconds()) / 60.0, 1)
        if expires_dt is not None
        else None
    )
    return {
        "active": True,
        "supported": supported,
        "caffeinate_pid": pid,
        "run_id": raw.get("run_id") or "",
        "started_utc": raw.get("started_utc"),
        "expires_utc": raw.get("expires_utc"),
        "remaining_minutes": remaining_min,
        "power": pwr,
        "state_file": str(state_file),
    }


def start_awake(
    *,
    run_id: str = "",
    max_hours: float = DEFAULT_MAX_HOURS,
    state_dir: Path | None = None,
    foreground: bool = False,
    require_ac: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Ensure a single macOS `caffeinate -dims` assertion is active for up to `max_hours`."""
    if not math.isfinite(float(max_hours)) or max_hours <= 0:
        raise ValueError("max_hours must be > 0")
    sdir = Path(state_dir) if state_dir is not None else default_state_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    lock_path = sdir / ".awake.lock"
    state_file = sdir / "awake.json"
    now_dt = now or datetime.now(timezone.utc)
    pwr = power_status()

    if require_ac and pwr.get("on_ac") is not True:
        return {
            "active": False,
            "supported": _caffeinate_path() is not None,
            "reason": "on_battery_ac_required",
            "power": pwr,
            "state_file": str(state_file),
        }

    caff = _caffeinate_path()
    if not caff:
        return {
            "active": False,
            "supported": False,
            "reason": "caffeinate_unavailable",
            "power": pwr,
            "state_file": str(state_file),
        }

    fg_proc: subprocess.Popen[Any] | None = None
    fg_record: dict[str, Any] | None = None
    with _exclusive_lock(lock_path):
        existing = awake_status(state_dir=sdir, now=now_dt, prune=False)
        req_minutes = round(float(max_hours) * 60.0, 1)
        existing_rem = existing.get("remaining_minutes")
        if existing.get("active") and (existing_rem is None or float(existing_rem) >= req_minutes - 5.0):
            existing["already_running"] = True
            return existing
        if existing.get("active"):
            # Replace an expiring guard whose remaining window is shorter than requested.
            old_raw = _read_json(state_file)
            old_pid = int(old_raw.get("caffeinate_pid") or 0)
            if old_pid > 0 and _matches_recorded_caffeinate(old_raw):
                try:
                    os.kill(old_pid, signal.SIGTERM)
                except OSError:
                    pass

        max_seconds = max(60, int(round(float(max_hours) * 3600.0)))
        expires_dt = now_dt + timedelta(seconds=max_seconds)
        cmd = [caff, "-dims", "-t", str(max_seconds)]

        if foreground:
            fg_proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
            ident = _process_identity(fg_proc.pid)
            fg_record = {
                "caffeinate_pid": fg_proc.pid,
                "caffeinate_lstart": ident[0] if ident else "",
                "caffeinate_comm": ident[1] if ident else "caffeinate",
                "parent_pid": os.getpid(),
                "run_id": run_id,
                "started_utc": now_dt.isoformat(timespec="seconds"),
                "expires_utc": expires_dt.isoformat(timespec="seconds"),
                "max_hours": round(float(max_hours), 2),
                "mode": "foreground",
            }
            _atomic_write_json(state_file, fg_record)
        else:
            proc = subprocess.Popen(
                cmd,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            ident = _process_identity(proc.pid)
            record = {
                "caffeinate_pid": proc.pid,
                "caffeinate_lstart": ident[0] if ident else "",
                "caffeinate_comm": ident[1] if ident else "caffeinate",
                "parent_pid": os.getpid(),
                "run_id": run_id,
                "started_utc": now_dt.isoformat(timespec="seconds"),
                "expires_utc": expires_dt.isoformat(timespec="seconds"),
                "max_hours": round(float(max_hours), 2),
                "mode": "background",
            }
            _atomic_write_json(state_file, record)
            return {
                "active": True,
                "supported": True,
                "already_running": False,
                "caffeinate_pid": proc.pid,
                "run_id": run_id,
                "started_utc": record["started_utc"],
                "expires_utc": record["expires_utc"],
                "power": pwr,
                "state_file": str(state_file),
            }

    # Foreground wait happens OUTSIDE `.awake.lock` so `stop` and `status` never deadlock!
    assert fg_proc is not None and fg_record is not None

    def _handle_sig(_signum: int, _frame: Any) -> None:
        try:
            fg_proc.terminate()
        except OSError:
            pass

    is_main = threading.current_thread() is threading.main_thread()
    prev_term = signal.signal(signal.SIGTERM, _handle_sig) if is_main else None
    prev_int = signal.signal(signal.SIGINT, _handle_sig) if is_main else None
    try:
        fg_proc.wait()
    finally:
        if is_main and prev_term is not None:
            signal.signal(signal.SIGTERM, prev_term)
        if is_main and prev_int is not None:
            signal.signal(signal.SIGINT, prev_int)
        with _exclusive_lock(lock_path):
            cur = _read_json(state_file)
            if (
                cur
                and cur.get("caffeinate_pid") == fg_record["caffeinate_pid"]
                and cur.get("started_utc") == fg_record["started_utc"]
            ):
                state_file.unlink(missing_ok=True)
    return {
        "active": False,
        "supported": True,
        "stopped": True,
        "caffeinate_pid": fg_proc.pid,
        "run_id": run_id,
        "power": pwr,
        "state_file": str(state_file),
    }


def stop_awake(*, state_dir: Path | None = None) -> dict[str, Any]:
    """Terminate any verified active sleep-guard `caffeinate` process and clear its state file."""
    sdir = Path(state_dir) if state_dir is not None else default_state_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    lock_path = sdir / ".awake.lock"
    state_file = sdir / "awake.json"
    with _exclusive_lock(lock_path):
        raw = _read_json(state_file)
        pid = int(raw.get("caffeinate_pid") or 0)
        terminated = False
        pid_mismatch = False
        if pid > 0 and _pid_is_alive(pid):
            if _matches_recorded_caffeinate(raw):
                try:
                    os.kill(pid, signal.SIGTERM)
                    terminated = True
                except OSError:
                    terminated = False
            else:
                pid_mismatch = True
        state_file.unlink(missing_ok=True)
        return {
            "active": False,
            "stopped": bool(raw),
            "terminated_pid": pid if terminated else None,
            "skipped_pid_mismatch": pid_mismatch,
            "state_file": str(state_file),
        }


def run_awake(command: list[str]) -> int:
    """Run `command` under `caffeinate -dims` on macOS (or directly elsewhere)."""
    if not command:
        raise ValueError("command must be non-empty")
    caff = _caffeinate_path()
    full_cmd = [caff, "-dims", "--", *command] if caff else list(command)
    return subprocess.call(full_cmd)


def _send_macos_notification(title: str, body: str) -> tuple[bool, str]:
    osa = _osascript_path()
    if not osa:
        return False, "osascript_unavailable"
    script = (
        "on run argv\n"
        "  display notification (item 1 of argv) with title (item 2 of argv) sound name \"Glass\"\n"
        "end run\n"
    )
    try:
        proc = subprocess.run(
            [osa, "-e", script, body, title],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return True, "ok"
        return False, (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()[:160]
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)[:160]


def _send_imessage(recipient: str, text: str) -> tuple[bool, str]:
    osa = _osascript_path()
    if not osa:
        return False, "osascript_unavailable"
    script = (
        "on run argv\n"
        "  set targetHandle to item 1 of argv\n"
        "  set msgBody to item 2 of argv\n"
        "  tell application \"Messages\"\n"
        "    set targetService to 1st account whose service type = iMessage\n"
        "    set targetBuddy to participant targetHandle of targetService\n"
        "    send msgBody to targetBuddy\n"
        "  end tell\n"
        "end run\n"
    )
    try:
        proc = subprocess.run(
            [osa, "-e", script, recipient, text],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if proc.returncode == 0:
            return True, "ok"
        return False, (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()[:160]
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)[:160]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        return None


def _send_ntfy(url: str, title: str, body: str) -> tuple[bool, str]:
    if not url.startswith("https://"):
        return False, "ntfy_requires_https"
    req = urllib.request.Request(
        url,
        data=body.encode("utf-8"),
        headers={"Title": title, "Priority": "high"},
        method="POST",
    )
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=5) as resp:
            code = getattr(resp, "status", 200)
            return (200 <= int(code) < 300), f"http_{code}"
    except (OSError, urllib.error.URLError, ValueError) as exc:
        return False, str(exc)[:160]


def notify_auth_expired(
    origin: str,
    *,
    label: str = "",
    login_url: str = "",
    note: str = "",
    browser: str = "",
    browser_label: str = "",
    notifications_cfg: dict[str, Any] | None = None,
    state_dir: Path | None = None,
    cooldown_minutes: float | None = None,
    force: bool = False,
    dry_run: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Send a best-effort alert when a portal genuinely enters `auth_expired`, deduplicated per site and browser."""
    if os.environ.get("GENEALOGY_DISABLE_NOTIFICATIONS") == "1" and not force:
        return {"sent": False, "origin": origin, "reason": "disabled_by_env", "channels": {}}

    cfg = dict(notifications_cfg or {})
    if not cfg.get("enabled") and not force:
        return {"sent": False, "origin": origin, "reason": "notifications_disabled", "channels": {}}

    sdir = Path(state_dir) if state_dir is not None else default_state_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    lock_path = sdir / ".notify.lock"
    state_file = sdir / "notify-state.json"
    now_dt = now or datetime.now(timezone.utc)
    eff_cd = float(
        cooldown_minutes
        if cooldown_minutes is not None
        else cfg.get("cooldown_minutes", DEFAULT_NOTIFY_COOLDOWN_MINUTES)
    )

    display = (label or origin).strip()
    title = f"Portal login needed: {display}"
    # Privacy rule: outbound alerts include ONLY portal label, browser name and canonical login URL (never free-form notes).
    parts = [f"{display} ({origin}) is signed out in {browser_label}." if browser_label else f"{display} ({origin}) session expired."]
    dedup_key = f"{origin}|{browser}" if browser else origin
    if login_url:
        parts.append(f"Sign in: {login_url}")
    body = " ".join(parts)

    with _exclusive_lock(lock_path):
        state = _read_json(state_file) or {}
        raw_last_map = state.get("last_sent_utc")
        last_map: dict[str, Any] = raw_last_map if isinstance(raw_last_map, dict) else {}
        last_dt = _parse_iso(last_map.get(dedup_key))
        if not force and last_dt is not None and (now_dt - last_dt) < timedelta(minutes=eff_cd):
            rem = round((timedelta(minutes=eff_cd) - (now_dt - last_dt)).total_seconds() / 60.0, 1)
            return {
                "sent": False,
                "origin": origin,
                "reason": "dedup_cooldown",
                "remaining_minutes": rem,
                "channels": {},
            }

        planned_channels: list[str] = []
        if cfg.get("macos", True):
            planned_channels.append("macos")
        imsg = str(cfg.get("imessage_to") or "").strip()
        if imsg:
            planned_channels.append("imessage")
        ntfy = str(cfg.get("ntfy_url") or "").strip()
        if ntfy:
            planned_channels.append("ntfy")

        if dry_run:
            return {
                "sent": False,
                "dry_run": True,
                "origin": origin,
                "title": title,
                "body": body,
                "planned_channels": planned_channels,
                "channels": {},
            }

        results: dict[str, dict[str, Any]] = {}
        any_ok = False
        if "macos" in planned_channels:
            ok, detail = _send_macos_notification(title, body)
            results["macos"] = {"ok": ok, "detail": detail}
            any_ok = any_ok or ok
        if "imessage" in planned_channels:
            ok, detail = _send_imessage(imsg, f"{title}\n{body}")
            results["imessage"] = {"ok": ok, "detail": detail}
            any_ok = any_ok or ok
        if "ntfy" in planned_channels:
            ok, detail = _send_ntfy(ntfy, title, body)
            results["ntfy"] = {"ok": ok, "detail": detail}
            any_ok = any_ok or ok

        if any_ok:
            last_map[dedup_key] = now_dt.isoformat(timespec="seconds")
            state["last_sent_utc"] = last_map
            _atomic_write_json(state_file, state)

        return {
            "sent": any_ok,
            "origin": origin,
            "title": title,
            "body": body,
            "channels": results,
        }


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv:
        raw_argv = ["status"]

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    aw = sub.add_parser("awake", help="Start or verify a single macOS caffeinate sleep-guard assertion")
    aw.add_argument("--run-id", default="", help="Optional run identifier recorded in state file")
    aw.add_argument("--max-hours", type=float, default=DEFAULT_MAX_HOURS, help="Auto-release ceiling in hours")
    aw.add_argument("--foreground", action="store_true", help="Stay attached in foreground (for IsDaemon usage)")
    aw.add_argument("--require-ac", action="store_true", help="Exit 2 instead of starting if running on battery power")
    aw.add_argument("--state-dir", type=Path, default=None)
    aw.add_argument("--json", action="store_true")

    st = sub.add_parser("status", help="Show active sleep-guard and power status")
    st.add_argument("--state-dir", type=Path, default=None)
    st.add_argument("--json", action="store_true")

    sp = sub.add_parser("stop", help="Stop any active sleep-guard assertion")
    sp.add_argument("--state-dir", type=Path, default=None)
    sp.add_argument("--json", action="store_true")

    rn = sub.add_parser("run", help="Run a command wrapped in caffeinate -dims")
    rn.add_argument("cmd", nargs=argparse.REMAINDER, help="Command to run (prefix with --)")

    nt = sub.add_parser("notify", help="Send (or dry-run) an auth_expired alert using local portal preferences")
    nt.add_argument("origin", help="Portal origin (e.g. familysearch.org)")
    nt.add_argument("--label", default="")
    nt.add_argument("--login-url", default="")
    nt.add_argument("--note", default="")
    nt.add_argument("--force", action="store_true", help="Bypass dedup cooldown and enabled flag")
    nt.add_argument("--dry-run", action="store_true", help="Print planned notification without sending")
    nt.add_argument("--state-dir", type=Path, default=None)
    nt.add_argument("--json", action="store_true")

    ld = sub.add_parser("log-downtime", help="Record blocked/lost research minutes by cause")
    ld.add_argument("--cause", required=True, choices=sorted(VALID_DOWNTIME_CAUSES))
    ld.add_argument("--minutes", type=float, required=True)
    ld.add_argument("--origin", default="")
    ld.add_argument("--note", default="")
    ld.add_argument("--state-dir", type=Path, default=None)
    ld.add_argument("--json", action="store_true")

    ds = sub.add_parser("downtime-summary", help="Summarize logged blocked/lost research minutes by cause")
    ds.add_argument("--days", type=float, default=7.0)
    ds.add_argument("--state-dir", type=Path, default=None)
    ds.add_argument("--json", action="store_true")

    args = parser.parse_args(raw_argv)

    if args.command == "run":
        cmd = list(args.cmd)
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        if not cmd:
            parser.error("run requires a command after --")
        return run_awake(cmd)

    if args.command == "awake":
        res = start_awake(
            run_id=args.run_id,
            max_hours=args.max_hours,
            state_dir=args.state_dir,
            foreground=args.foreground,
            require_ac=args.require_ac,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            if res.get("active"):
                extra = " (already running)" if res.get("already_running") else ""
                print(
                    f"Session Guard AWAKE{extra}: pid={res.get('caffeinate_pid')} "
                    f"run={res.get('run_id') or '-'} expires={res.get('expires_utc')}"
                )
            else:
                print(f"Session Guard NOT ACTIVE: {res.get('reason') or 'stopped'}")
            warn = (res.get("power") or {}).get("warning")
            if warn:
                print(f"WARNING: {warn}", file=sys.stderr)
        return 2 if res.get("reason") == "on_battery_ac_required" else 0

    if args.command == "status":
        res = awake_status(state_dir=args.state_dir)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            pwr = res.get("power") or {}
            pwr_tag = ""
            if pwr.get("on_ac") is True:
                pct = f" {pwr['battery_pct']}%" if pwr.get("battery_pct") is not None else ""
                pwr_tag = f" [AC Power{pct}]"
            elif pwr.get("on_ac") is False:
                pct = f" {pwr['battery_pct']}%" if pwr.get("battery_pct") is not None else ""
                pwr_tag = f" [BATTERY{pct}]"
            if res.get("active"):
                print(
                    f"Session Guard AWAKE{pwr_tag}: pid={res.get('caffeinate_pid')} "
                    f"run={res.get('run_id') or '-'} remaining={res.get('remaining_minutes')}m "
                    f"(expires {res.get('expires_utc')})"
                )
            else:
                print(f"Session Guard INACTIVE{pwr_tag} (supported={res.get('supported')})")
            if pwr.get("warning"):
                print(f"WARNING: {pwr['warning']}", file=sys.stderr)
        return 0

    if args.command == "log-downtime":
        entry = log_downtime(
            args.cause,
            args.minutes,
            origin=args.origin,
            note=args.note,
            state_dir=args.state_dir,
        )
        if args.json:
            print(json.dumps(entry, indent=2))
        else:
            orig_s = f" origin={entry['origin']}" if entry["origin"] else ""
            print(f"Logged downtime: cause={entry['cause']} minutes={entry['minutes']}{orig_s}")
        return 0

    if args.command == "downtime-summary":
        summary = downtime_summary(days=args.days, state_dir=args.state_dir)
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(
                f"Downtime Summary (last {summary['window_days']:g}d): "
                f"{summary['total_minutes']}m ({summary['total_hours']}h) across {summary['total_events']} events"
            )
            for row in summary["by_cause"]:
                print(f"  - {row['cause']:15s}: {row['minutes']:6.1f}m ({row['hours']:.2f}h, {row['events']} events)")
        return 0

    if args.command == "stop":
        res = stop_awake(state_dir=args.state_dir)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            if res.get("terminated_pid"):
                print(f"Session Guard STOPPED: terminated caffeinate pid={res['terminated_pid']}")
            else:
                print("Session Guard STOPPED (no active caffeinate process)")
        return 0

    if args.command == "notify":
        local_cfg = _load_local_portals(_resolve_archive_root())
        notif_cfg = (local_cfg.get("preferences") or {}).get("notifications") or {}
        res = notify_auth_expired(
            args.origin,
            label=args.label,
            login_url=args.login_url,
            note=args.note,
            notifications_cfg=notif_cfg,
            state_dir=args.state_dir,
            force=args.force,
            dry_run=args.dry_run,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            if res.get("dry_run"):
                print(f"DRY RUN [{res['origin']}]: {res['title']} — {res['body']} (channels={res['planned_channels']})")
            elif res.get("sent"):
                print(f"SENT [{res['origin']}]: {res['title']} (channels={list(res['channels'].keys())})")
            else:
                print(f"SKIPPED [{res['origin']}]: {res.get('reason') or res.get('channels')}")
        return 0

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as err:
        sys.exit(str(err))
