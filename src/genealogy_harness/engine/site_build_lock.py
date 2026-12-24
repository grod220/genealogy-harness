"""Cooperative cross-process lock coordinating site builds/checks with evocation writers.

Uses kernel-managed fcntl.flock on <root>/.cache/site-build.lock so:
  - Crashed or killed processes never leave stale lockfiles behind.
  - Same-thread nested acquisitions are re-entrant without deadlocking.
  - Child subprocesses spawned while a parent holds the lock (such as
    refresh.py -> publishing/export.py) recognize the inherited
    SITE_BUILD_LOCK_HELD marker for that exact lock path and pass through.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import threading
import time
from typing import Iterator

from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
from genealogy_harness.filelock import lock_exclusive as _lock_exclusive, unlock as _unlock
ROOT = _resolve_archive_root()
LOCK_ENV_VAR = "SITE_BUILD_LOCK_HELD"

_MAP_LOCK = threading.Lock()
_PATH_LOCKS: dict[Path, threading.RLock] = {}
_DEPTH: dict[Path, int] = {}
_FDS: dict[Path, int] = {}
_PREV_ENV: dict[Path, str | None] = {}


def lock_path_for(root: Path = ROOT) -> Path:
    return (Path(root).resolve() / ".cache" / "site-build.lock").resolve()


def _env_held_paths() -> list[str]:
    raw = os.environ.get(LOCK_ENV_VAR, "")
    return [part for part in raw.split(os.pathsep) if part]


def _get_rlock(lock_file: Path) -> threading.RLock:
    with _MAP_LOCK:
        rlock = _PATH_LOCKS.get(lock_file)
        if rlock is None:
            rlock = threading.RLock()
            _PATH_LOCKS[lock_file] = rlock
        return rlock


def read_lock_info(root: Path = ROOT) -> dict:
    """Best-effort read of the current lock holder metadata (informational only)."""
    lock_file = lock_path_for(root)
    if not lock_file.is_file():
        return {}
    try:
        raw = lock_file.read_text(encoding="utf-8").strip()
        return json.loads(raw) if raw else {}
    except (OSError, json.JSONDecodeError):
        return {}


def is_site_build_locked(root: Path = ROOT) -> bool:
    """Return True if another process or thread currently holds the site build lock."""
    lock_file = lock_path_for(root)
    with _MAP_LOCK:
        if _DEPTH.get(lock_file, 0) > 0:
            return True
    if str(lock_file) in _env_held_paths():
        return True
    if not lock_file.exists():
        return False
    fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o666)
    try:
        try:
            _lock_exclusive(fd, blocking=False)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                return True
            raise
        _unlock(fd)
        return False
    finally:
        os.close(fd)


@contextmanager
def site_build_lock(
    root: Path = ROOT,
    *,
    holder: str = "site-build",
    timeout: float = 180.0,
    poll_interval: float = 0.05,
) -> Iterator[Path]:
    """Acquire the cooperative exclusive site-build lock for `root`."""
    lock_file = lock_path_for(root)
    with _MAP_LOCK:
        local_depth = _DEPTH.get(lock_file, 0)
    if local_depth == 0 and str(lock_file) in _env_held_paths():
        # Ancestor process already holds this exact flock; do not deadlock.
        yield lock_file
        return

    rlock = _get_rlock(lock_file)
    deadline = None if timeout is None else (time.monotonic() + max(0.0, timeout))
    if deadline is None:
        rlock.acquire()
    else:
        remaining = max(0.0, deadline - time.monotonic())
        if not rlock.acquire(timeout=remaining):
            raise TimeoutError(f"Timed out waiting for in-process site build lock: {lock_file}")

    acquired_new_flock = False
    try:
        with _MAP_LOCK:
            depth = _DEPTH.get(lock_file, 0)
        if depth == 0:
            lock_file.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o666)
            try:
                while True:
                    try:
                        _lock_exclusive(fd, blocking=False)
                        break
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                            raise
                        if deadline is not None and time.monotonic() >= deadline:
                            info = read_lock_info(root)
                            holder_desc = f" (held by {info})" if info else ""
                            raise TimeoutError(
                                f"Timed out waiting for site build lock {lock_file}{holder_desc}"
                            ) from exc
                        time.sleep(poll_interval)
                payload = json.dumps(
                    {
                        "pid": os.getpid(),
                        "holder": holder,
                        "acquired_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                os.ftruncate(fd, 0)
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, payload)
                acquired_new_flock = True
                with _MAP_LOCK:
                    _FDS[lock_file] = fd
                    prev_env = os.environ.get(LOCK_ENV_VAR)
                    _PREV_ENV[lock_file] = prev_env
                    parts = _env_held_paths()
                    if str(lock_file) not in parts:
                        parts.append(str(lock_file))
                    os.environ[LOCK_ENV_VAR] = os.pathsep.join(parts)
            except BaseException:
                if not acquired_new_flock:
                    os.close(fd)
                raise

        with _MAP_LOCK:
            _DEPTH[lock_file] = _DEPTH.get(lock_file, 0) + 1

        try:
            yield lock_file
        finally:
            fd_to_close: int | None = None
            with _MAP_LOCK:
                new_depth = _DEPTH.get(lock_file, 1) - 1
                if new_depth <= 0:
                    _DEPTH.pop(lock_file, None)
                    fd_to_close = _FDS.pop(lock_file, None)
                    prev_env = _PREV_ENV.pop(lock_file, None)
                    if prev_env is None:
                        os.environ.pop(LOCK_ENV_VAR, None)
                    else:
                        os.environ[LOCK_ENV_VAR] = prev_env
                else:
                    _DEPTH[lock_file] = new_depth
            if fd_to_close is not None:
                try:
                    os.ftruncate(fd_to_close, 0)
                except OSError:
                    pass
                try:
                    _unlock(fd_to_close)
                finally:
                    os.close(fd_to_close)
    finally:
        rlock.release()
