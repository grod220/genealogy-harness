"""Background & one-shot harvester for browser subagent intentional screenshots.

Browser subagents store both automatic per-step frames (``step_<N>.png``) and
intentional zoomed captures (``step_<N>_shot_<...>.png``) inside the same
~64 MB rolling ring buffer (``<brain_dir>/<conv_id>/browser_sandbox/screenshots/``).
On long sweeps (e.g. Archion/Ancestry register bands), later automatic frames
can evict early zoomed captures before the coordinator archives them.

This module decouples screenshot preservation from browser load ceilings:
- ``watch`` runs as a single lightweight daemon (``IsDaemon: true``) per run,
  auto-discovering active browser sandboxes and atomically copying every
  completed non-automatic capture into ``.cache/harvested-shots/<run_id>/<conv_id>/``
  with a SHA-256 manifest.
- ``resolve`` / ``resolve_evicted_source`` transparently resolves any evicted
  ``browser_sandbox/screenshots/<name>`` path back to its SHA-256-verified
  harvested copy (hooked directly into ``private_evidence.acquire``).
- ``collect`` copies all live + harvested captures for a conversation into a
  target evidence directory.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import time
from uuid import uuid4

from genealogy_harness.engine.task_claim import pid_is_alive as _pid_is_alive
from genealogy_harness.filelock import lock_exclusive as _lock_exclusive, unlock as _unlock

AUTO_STEP_RE = re.compile(r"^step_\d+\.png$", re.IGNORECASE)
CAPTURE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
SANDBOX_PATH_RE = re.compile(
    r"(?:^|[\\/])(?P<conv>[^\\/]+)[\\/]browser_sandbox[\\/]screenshots[\\/](?P<name>[^\\/]+)$"
)
RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")

DEFAULT_POLL_INTERVAL = 1.0
DEFAULT_LOOKBACK_SECONDS = 300.0
DEFAULT_MAX_RUNTIME_SECONDS = 16 * 3600.0
HARVEST_SUBDIR = Path(".cache") / "harvested-shots"


def default_brain_dir() -> Path:
    override = os.environ.get("ANTIGRAVITY_BRAIN_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".gemini" / "antigravity" / "brain"


def default_repo_root() -> Path:
    override = (
        os.environ.get("GENEALOGY_ARCHIVE_DIR", "").strip()
        or os.environ.get("GENEALOGY_ARCHIVE_ROOT", "").strip()
    )
    if override:
        return Path(override).expanduser().resolve()
    return Path.cwd().resolve()


def default_harvest_root(repo_root: Path | None = None) -> Path:
    base = repo_root if repo_root is not None else default_repo_root()
    return base / HARVEST_SUBDIR


def is_intentional_capture(filename: str) -> bool:
    """Return True for intentional captures (anything except automatic step_<N>.png)."""
    if not filename or filename.startswith("."):
        return False
    suffix = Path(filename).suffix.lower()
    if suffix not in CAPTURE_EXTENSIONS:
        return False
    return AUTO_STEP_RE.fullmatch(filename) is None


def is_complete_image(path: Path) -> bool:
    """Check magic bytes and end-of-file trailer so partially written files are skipped."""
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size < 16:
        return False
    suffix = path.suffix.lower()
    try:
        with path.open("rb") as fh:
            head = fh.read(16)
            tail_len = min(size, 64)
            fh.seek(size - tail_len)
            tail = fh.read(tail_len)
    except OSError:
        return False

    if suffix == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n") and (b"IEND\xaeB`\x82" in tail)
    if suffix in {".jpg", ".jpeg"}:
        return head.startswith(b"\xff\xd8") and (b"\xff\xd9" in tail)
    if suffix == ".webp":
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
            return False
        riff_size = int.from_bytes(head[4:8], "little")
        return size >= riff_size + 8
    return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(131072), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_and_hash_atomic(src: Path, dst: Path) -> tuple[int, str]:
    """Atomically copy ``src`` to ``dst`` while computing SHA-256 in a single pass."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f".{dst.name}.{uuid4().hex}.tmp"
    h = hashlib.sha256()
    total = 0
    try:
        with src.open("rb") as fin, tmp.open("wb") as fout:
            for chunk in iter(lambda: fin.read(131072), b""):
                fout.write(chunk)
                h.update(chunk)
                total += len(chunk)
        try:
            st = src.stat()
            os.utime(tmp, (st.st_atime, st.st_mtime))
        except OSError:
            pass
        os.replace(tmp, dst)
        return total, h.hexdigest()
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
    try:
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _load_manifest(manifest_path: Path, run_id: str) -> dict:
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("shots"), dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "schema_version": 1,
        "run_id": run_id,
        "updated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "shots": {},
    }


def _discover_screenshot_dirs(
    brain_dir: Path,
    conv_ids: set[str] | None,
    min_mtime: float | None,
    dir_mtimes: dict[str, float],
) -> list[tuple[str, Path]]:
    """Return ``(conv_id, screenshots_dir)`` pairs that should be inspected on this tick."""
    results: list[tuple[str, Path]] = []
    if conv_ids:
        for cid in sorted(conv_ids):
            sdir = brain_dir / cid / "browser_sandbox" / "screenshots"
            try:
                st = sdir.stat()
            except OSError:
                continue
            prev = dir_mtimes.get(cid)
            if prev is None or st.st_mtime != prev:
                results.append((cid, sdir))
                dir_mtimes[cid] = st.st_mtime
        return results

    if not brain_dir.is_dir():
        return results

    try:
        entries = list(os.scandir(brain_dir))
    except OSError:
        return results

    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        cid = entry.name
        sdir = Path(entry.path) / "browser_sandbox" / "screenshots"
        try:
            st = sdir.stat()
        except OSError:
            continue
        prev = dir_mtimes.get(cid)
        if prev is not None:
            if st.st_mtime != prev:
                results.append((cid, sdir))
                dir_mtimes[cid] = st.st_mtime
        else:
            if min_mtime is None or st.st_mtime >= min_mtime:
                results.append((cid, sdir))
                dir_mtimes[cid] = st.st_mtime
    return results


def harvest_once(
    run_id: str,
    brain_dir: Path,
    harvest_root: Path,
    conv_ids: set[str] | None = None,
    min_mtime: float | None = None,
    dir_mtimes: dict[str, float] | None = None,
    seen_keys: set[str] | None = None,
    manifest_cache: dict | None = None,
) -> dict:
    """Scan active browser sandboxes once and preserve any new intentional captures."""
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError(f"Invalid run_id: {run_id!r}")
    run_dir = harvest_root / run_id
    manifest_path = run_dir / "manifest.json"
    manifest = manifest_cache if manifest_cache is not None else _load_manifest(manifest_path, run_id)
    shots = manifest.setdefault("shots", {})
    if seen_keys is None:
        seen_keys = set(shots.keys())
    if dir_mtimes is None:
        dir_mtimes = {}

    dirs = _discover_screenshot_dirs(brain_dir, conv_ids, min_mtime, dir_mtimes)
    harvested_now: list[dict] = []
    deferred_incomplete = 0

    for cid, sdir in dirs:
        try:
            files = sorted(os.scandir(sdir), key=lambda e: e.name)
        except OSError:
            continue
        saw_incomplete = False
        for entry in files:
            name = entry.name
            if not is_intentional_capture(name):
                continue
            key = f"{cid}/{name}"
            if key in seen_keys:
                continue
            src = Path(entry.path)
            if not is_complete_image(src):
                saw_incomplete = True
                deferred_incomplete += 1
                continue
            dst = run_dir / cid / name
            try:
                src_mtime = src.stat().st_mtime
                size_bytes, sha = _copy_and_hash_atomic(src, dst)
            except FileNotFoundError:
                # Evicted between scandir and copy; skip cleanly.
                continue
            except OSError:
                saw_incomplete = True
                deferred_incomplete += 1
                continue

            now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
            rec = {
                "conv_id": cid,
                "filename": name,
                "src_path": str(src),
                "harvested_path": str(dst.resolve()),
                "sha256": sha,
                "bytes": size_bytes,
                "src_mtime_epoch": round(src_mtime, 3),
                "harvested_utc": now_iso,
            }
            shots[key] = rec
            seen_keys.add(key)
            harvested_now.append(rec)

        if saw_incomplete:
            # Force re-scan on the next tick even if dir mtime hasn't changed.
            dir_mtimes.pop(cid, None)

    if harvested_now:
        manifest["updated_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _write_json_atomic(manifest_path, manifest)

    return {
        "run_id": run_id,
        "manifest_path": str(manifest_path),
        "dirs_scanned": len(dirs),
        "harvested_now": len(harvested_now),
        "deferred_incomplete": deferred_incomplete,
        "total_harvested": len(shots),
        "new_files": harvested_now,
    }


def _parse_sandbox_spec(path_or_spec: str, conv_id: str | None = None) -> tuple[str | None, str]:
    """Extract ``(conv_id, filename)`` from a full sandbox path or ``conv/file`` spec."""
    m = SANDBOX_PATH_RE.search(path_or_spec)
    if m:
        return m.group("conv"), m.group("name")
    if "/" in path_or_spec and not path_or_spec.startswith("/"):
        parts = path_or_spec.split("/", 1)
        return parts[0], parts[1]
    return conv_id, Path(path_or_spec).name


def _iter_manifests(harvest_root: Path, run_id: str | None = None) -> list[Path]:
    if run_id:
        mp = harvest_root / run_id / "manifest.json"
        return [mp] if mp.is_file() else []
    if not harvest_root.is_dir():
        return []
    manifests = list(harvest_root.glob("*/manifest.json"))
    manifests.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
    return manifests


def resolve_evicted_source(
    repo_root: Path,
    source_file: str | Path,
    *,
    run_id: str | None = None,
    verify_sha256: bool = True,
) -> dict | None:
    """Resolve an evicted ``browser_sandbox/screenshots/<name>`` path to a harvested copy.

    Returns a dict ``{"harvested_path": Path, "sha256": str, "run_id": str, "conv_id": str,
    "filename": str}`` if a verified copy exists in ``.cache/harvested-shots/``, else ``None``.
    """
    raw = str(source_file)
    m = SANDBOX_PATH_RE.search(raw)
    if not m:
        return None
    conv_id = m.group("conv")
    filename = m.group("name")
    key = f"{conv_id}/{filename}"
    harvest_root = default_harvest_root(repo_root)

    for mp in _iter_manifests(harvest_root, run_id=run_id):
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        shots = data.get("shots", {})
        rec = shots.get(key)
        if not isinstance(rec, dict):
            continue
        hpath = Path(rec.get("harvested_path", ""))
        if not hpath.is_file():
            # Fallback to relative path next to manifest in case repo moved.
            alt = mp.parent / conv_id / filename
            if alt.is_file():
                hpath = alt
            else:
                continue
        recorded_sha = str(rec.get("sha256", "")).strip().lower()
        if verify_sha256 and recorded_sha:
            if _sha256_file(hpath).lower() != recorded_sha:
                continue
        return {
            "harvested_path": hpath,
            "sha256": recorded_sha or _sha256_file(hpath),
            "run_id": str(data.get("run_id") or mp.parent.name),
            "conv_id": conv_id,
            "filename": filename,
        }
    return None


def resolve_shots(
    specs: list[str],
    *,
    brain_dir: Path,
    harvest_root: Path,
    run_id: str | None = None,
    conv_id: str | None = None,
) -> list[dict]:
    """Resolve sandbox screenshot paths/names to live files or harvested fallbacks."""
    out: list[dict] = []
    for spec in specs:
        cid, name = _parse_sandbox_spec(spec, conv_id=conv_id)
        live_path = Path(spec) if Path(spec).is_absolute() else (
            (brain_dir / cid / "browser_sandbox" / "screenshots" / name) if cid else Path(spec)
        )
        if live_path.is_file():
            out.append({
                "requested": spec,
                "conv_id": cid,
                "filename": name,
                "status": "live",
                "resolved_path": str(live_path.resolve()),
                "sha256": _sha256_file(live_path),
            })
            continue

        # Search harvested manifests
        found = None
        for mp in _iter_manifests(harvest_root, run_id=run_id):
            try:
                data = json.loads(mp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            shots = data.get("shots", {})
            rec = None
            if cid:
                rec = shots.get(f"{cid}/{name}")
            else:
                for k, v in shots.items():
                    if isinstance(v, dict) and v.get("filename") == name:
                        rec = v
                        break
            if not isinstance(rec, dict):
                continue
            hpath = Path(rec.get("harvested_path", ""))
            if not hpath.is_file():
                alt = mp.parent / str(rec.get("conv_id", "")) / name
                if alt.is_file():
                    hpath = alt
                else:
                    continue
            recorded_sha = str(rec.get("sha256", "")).strip().lower()
            actual_sha = _sha256_file(hpath)
            if recorded_sha and actual_sha.lower() != recorded_sha:
                continue
            found = {
                "requested": spec,
                "conv_id": rec.get("conv_id") or cid,
                "filename": name,
                "status": "harvested_fallback",
                "run_id": data.get("run_id") or mp.parent.name,
                "resolved_path": str(hpath.resolve()),
                "sha256": actual_sha,
            }
            break

        if found:
            out.append(found)
        else:
            out.append({
                "requested": spec,
                "conv_id": cid,
                "filename": name,
                "status": "missing",
                "resolved_path": None,
                "sha256": None,
            })
    return out


def collect_shots(
    conv_id: str,
    dest_dir: Path,
    *,
    brain_dir: Path,
    harvest_root: Path,
    run_id: str | None = None,
    filenames: list[str] | None = None,
    include_step_files: bool = False,
) -> dict:
    """Copy all intentional shots (live + harvested) for ``conv_id`` into ``dest_dir``."""
    # First run a one-shot harvest if run_id is provided so live shots are also indexed.
    if run_id:
        harvest_once(
            run_id=run_id,
            brain_dir=brain_dir,
            harvest_root=harvest_root,
            conv_ids={conv_id},
            min_mtime=None,
        )

    wanted = set(filenames) if filenames else None
    candidates: dict[str, tuple[str, Path]] = {}
    rejected_paths: set[Path] = set()
    manifest_run_dirs: set[Path] = set()

    # 1. Harvested copies (oldest to newest so newest wins, verified against manifest SHA-256)
    for mp in reversed(_iter_manifests(harvest_root, run_id=run_id)):
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        manifest_run_dirs.add(mp.parent.resolve())
        for rec in data.get("shots", {}).values():
            if not isinstance(rec, dict) or rec.get("conv_id") != conv_id:
                continue
            name = rec.get("filename")
            if not name:
                continue
            hpath = Path(rec.get("harvested_path", ""))
            if not hpath.is_file():
                alt = mp.parent / conv_id / name
                if alt.is_file():
                    hpath = alt
                else:
                    continue
            expected_sha = str(rec.get("sha256") or "").strip().lower()
            if expected_sha:
                try:
                    actual_sha = _sha256_file(hpath).lower()
                except OSError:
                    continue
                if actual_sha != expected_sha:
                    rejected_paths.add(hpath.resolve())
                    continue
            candidates[name] = ("harvested_fallback", hpath)

    # 1b. Direct disk fallback across harvested run subdirs that lack a manifest.json
    # (never bypasses manifest SHA-256 verification for tampered files).
    if harvest_root.is_dir():
        run_dirs = [harvest_root / run_id] if run_id else sorted(
            (p for p in harvest_root.iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
        )
        for rdir in run_dirs:
            if rdir.resolve() in manifest_run_dirs:
                continue
            cdir = rdir / conv_id
            if not cdir.is_dir():
                continue
            for entry in sorted(os.scandir(cdir), key=lambda e: e.name):
                if entry.name in candidates:
                    continue
                epath = Path(entry.path)
                if epath.resolve() in rejected_paths:
                    continue
                allow_name = (
                    is_intentional_capture(entry.name)
                    or include_step_files
                    or (wanted is not None and entry.name in wanted)
                )
                if allow_name and is_complete_image(epath):
                    candidates[entry.name] = ("harvested_disk_fallback", epath)

    # 2. Live sandbox copies (prefer live if present; allow explicit --files or --include-step-files)
    live_dir = brain_dir / conv_id / "browser_sandbox" / "screenshots"
    if live_dir.is_dir():
        for entry in sorted(os.scandir(live_dir), key=lambda e: e.name):
            allow_name = (
                is_intentional_capture(entry.name)
                or include_step_files
                or (wanted is not None and entry.name in wanted)
            )
            if allow_name and is_complete_image(Path(entry.path)):
                candidates[entry.name] = ("live", Path(entry.path))

    dest_dir.mkdir(parents=True, exist_ok=True)
    copied: list[dict] = []
    missing: list[str] = []

    if wanted is not None:
        ordered = sorted(wanted)
    else:
        ordered = sorted(candidates.keys())

    for name in ordered:
        if name not in candidates:
            missing.append(name)
            continue
        source_kind, src = candidates[name]
        dst = dest_dir / name
        size_bytes, sha = _copy_and_hash_atomic(src, dst)
        copied.append({
            "filename": name,
            "source_kind": source_kind,
            "src_path": str(src),
            "dest_path": str(dst.resolve()),
            "bytes": size_bytes,
            "sha256": sha,
        })

    return {
        "conv_id": conv_id,
        "dest_dir": str(dest_dir.resolve()),
        "copied_count": len(copied),
        "missing": missing,
        "files": copied,
    }


def prune_harvested(harvest_root: Path, older_than_days: float) -> dict:
    """Delete harvested run directories older than ``older_than_days``."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=older_than_days)
    cutoff_ts = cutoff.timestamp()
    removed: list[str] = []
    kept: list[str] = []
    if not harvest_root.is_dir():
        return {"removed": removed, "kept": kept}

    for entry in sorted(os.scandir(harvest_root), key=lambda e: e.name):
        if not entry.is_dir(follow_symlinks=False):
            continue
        p = Path(entry.path)
        mp = p / "manifest.json"
        mtime = mp.stat().st_mtime if mp.is_file() else entry.stat().st_mtime
        if mtime < cutoff_ts:
            shutil.rmtree(p, ignore_errors=True)
            removed.append(entry.name)
        else:
            kept.append(entry.name)
    return {"removed": removed, "kept": kept}


def _read_pid_info(pid_file: Path) -> dict | None:
    if not pid_file.is_file():
        return None
    try:
        info = json.loads(pid_file.read_text(encoding="utf-8"))
        pid = int(info.get("pid", 0))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if pid <= 0:
        return None
    info["alive"] = bool(_pid_is_alive(pid))
    return info


def watch_loop(
    run_id: str,
    *,
    brain_dir: Path,
    harvest_root: Path,
    conv_ids: set[str] | None = None,
    interval: float = DEFAULT_POLL_INTERVAL,
    lookback_seconds: float = DEFAULT_LOOKBACK_SECONDS,
    max_runtime_seconds: float = DEFAULT_MAX_RUNTIME_SECONDS,
    allow_multiple: bool = False,
) -> dict:
    """Continuously harvest intentional captures until signalled or max runtime reached."""
    harvest_root.mkdir(parents=True, exist_ok=True)
    lock_file = harvest_root / "harvester.lock"
    pid_file = harvest_root / "harvester.pid"
    lock_fh = lock_file.open("a+", encoding="utf-8")

    if not allow_multiple:
        try:
            _lock_exclusive(lock_fh, blocking=False)
        except OSError as exc:
            if exc.errno not in (
                errno.EACCES,
                errno.EAGAIN,
                errno.EWOULDBLOCK,
                getattr(errno, "EDEADLK", -1),
            ) and not isinstance(exc, (BlockingIOError, PermissionError)):
                lock_fh.close()
                raise
            lock_fh.close()
            existing = _read_pid_info(pid_file)
            return {
                "status": "already_running",
                "run_id": run_id,
                "existing": existing,
            }

    stop_flag = {"stop": False}

    def _handle_signal(_signum, _frame):
        stop_flag["stop"] = True

    old_sigint = signal.getsignal(signal.SIGINT)
    has_sigterm = hasattr(signal, "SIGTERM")
    old_sigterm = signal.getsignal(signal.SIGTERM) if has_sigterm else None
    signal.signal(signal.SIGINT, _handle_signal)
    if has_sigterm:
        signal.signal(signal.SIGTERM, _handle_signal)

    started_wall = time.time()
    min_mtime = None if conv_ids else (started_wall - max(0.0, lookback_seconds))
    dir_mtimes: dict[str, float] = {}
    run_dir = harvest_root / run_id
    manifest = _load_manifest(run_dir / "manifest.json", run_id)
    seen_keys = set(manifest.get("shots", {}).keys())
    total_new = 0
    ticks = 0

    try:
        if not allow_multiple:
            _write_json_atomic(
                pid_file,
                {
                    "pid": os.getpid(),
                    "run_id": run_id,
                    "brain_dir": str(brain_dir),
                    "harvest_root": str(harvest_root),
                    "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                },
            )
        print(
            json.dumps(
                {
                    "event": "harvester_started",
                    "pid": os.getpid(),
                    "run_id": run_id,
                    "brain_dir": str(brain_dir),
                    "harvest_root": str(harvest_root),
                    "conv_filter": sorted(conv_ids) if conv_ids else "auto-discover",
                    "interval_sec": interval,
                }
            ),
            flush=True,
        )

        while not stop_flag["stop"]:
            res = harvest_once(
                run_id=run_id,
                brain_dir=brain_dir,
                harvest_root=harvest_root,
                conv_ids=conv_ids,
                min_mtime=min_mtime,
                dir_mtimes=dir_mtimes,
                seen_keys=seen_keys,
                manifest_cache=manifest,
            )
            ticks += 1
            if res["harvested_now"]:
                total_new += res["harvested_now"]
                for nf in res["new_files"]:
                    print(
                        json.dumps(
                            {
                                "event": "harvested",
                                "run_id": run_id,
                                "conv_id": nf["conv_id"],
                                "filename": nf["filename"],
                                "bytes": nf["bytes"],
                                "sha256": nf["sha256"][:12],
                            }
                        ),
                        flush=True,
                    )
            if max_runtime_seconds > 0 and (time.time() - started_wall) >= max_runtime_seconds:
                break
            if stop_flag["stop"]:
                break
            time.sleep(max(0.05, interval))
    finally:
        signal.signal(signal.SIGINT, old_sigint)
        if has_sigterm:
            signal.signal(signal.SIGTERM, old_sigterm)
        if not allow_multiple:
            try:
                cur = _read_pid_info(pid_file)
                if cur and cur.get("pid") == os.getpid():
                    pid_file.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                _unlock(lock_fh)
            except OSError:
                pass
        lock_fh.close()

    return {
        "status": "stopped",
        "run_id": run_id,
        "ticks": ticks,
        "harvested_session": total_new,
        "total_harvested": len(manifest.get("shots", {})),
    }


def status_summary(harvest_root: Path, run_id: str | None = None) -> dict:
    pid_info = _read_pid_info(harvest_root / "harvester.pid")
    runs: list[dict] = []
    for mp in _iter_manifests(harvest_root, run_id=run_id):
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        shots = data.get("shots", {})
        by_conv: dict[str, int] = {}
        for rec in shots.values():
            if isinstance(rec, dict):
                cid = str(rec.get("conv_id", "unknown"))
                by_conv[cid] = by_conv.get(cid, 0) + 1
        runs.append({
            "run_id": data.get("run_id") or mp.parent.name,
            "updated_utc": data.get("updated_utc"),
            "total_shots": len(shots),
            "by_conv": by_conv,
        })
    return {
        "daemon": pid_info,
        "harvest_root": str(harvest_root),
        "runs": runs,
    }


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="browser_shot_harvester.py",
        description="Preserve intentional browser subagent screenshots before ring-buffer eviction.",
    )
    p.add_argument("--brain-dir", type=Path, default=None, help="Override ~/.gemini/antigravity/brain directory.")
    p.add_argument("--harvest-root", type=Path, default=None, help="Override .cache/harvested-shots directory.")

    sub = p.add_subparsers(dest="command", required=True)

    pw = sub.add_parser("watch", help="Run continuous harvester loop (use with IsDaemon: true).")
    pw.add_argument("--run-id", required=True, help="Run ID under .cache/harvested-shots/<run-id>.")
    pw.add_argument("--conv", action="append", default=[], help="Optional specific conversation ID(s) to watch.")
    pw.add_argument("--interval", type=float, default=DEFAULT_POLL_INTERVAL, help="Poll interval in seconds (default 1.0).")
    pw.add_argument(
        "--lookback-seconds",
        type=float,
        default=DEFAULT_LOOKBACK_SECONDS,
        help="Auto-discover sandboxes touched within this many seconds before startup (default 300).",
    )
    pw.add_argument(
        "--max-runtime-seconds",
        type=float,
        default=DEFAULT_MAX_RUNTIME_SECONDS,
        help="Auto-exit safety ceiling in seconds (default 57600 = 16h; 0 = unlimited).",
    )
    pw.add_argument("--allow-multiple", action="store_true", help="Allow multiple concurrent watch processes.")

    po = sub.add_parser("once", help="Run a single harvest pass.")
    po.add_argument("--run-id", required=True)
    po.add_argument("--conv", action="append", default=[])
    po.add_argument("--lookback-seconds", type=float, default=DEFAULT_LOOKBACK_SECONDS)
    po.add_argument("--all", action="store_true", help="Ignore lookback window and scan all sandboxes.")

    pr = sub.add_parser("resolve", help="Resolve sandbox screenshot path(s) to live or harvested copies.")
    pr.add_argument("specs", nargs="+", help="Sandbox paths, conv/filename specs, or bare filenames.")
    pr.add_argument("--run-id", default=None)
    pr.add_argument("--conv", default=None)

    pc = sub.add_parser("collect", help="Copy all live + harvested shots for a conversation into a folder.")
    pc.add_argument("--conv", required=True)
    pc.add_argument("--to", type=Path, required=True)
    pc.add_argument("--run-id", default=None)
    pc.add_argument("--files", default="", help="Optional comma-separated subset of filenames.")
    pc.add_argument(
        "--include-step-files",
        action="store_true",
        help="Also include live automatic step_<N>.png frames in addition to intentional captures.",
    )

    ps = sub.add_parser("status", help="Show daemon status and harvested shot counts.")
    ps.add_argument("--run-id", default=None)

    pp = sub.add_parser("prune", help="Delete harvested run folders older than N days.")
    pp.add_argument("--older-than-days", type=float, default=14.0)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    brain_dir = args.brain_dir.expanduser().resolve() if args.brain_dir else default_brain_dir()
    harvest_root = args.harvest_root.expanduser().resolve() if args.harvest_root else default_harvest_root()

    if args.command == "watch":
        res = watch_loop(
            args.run_id,
            brain_dir=brain_dir,
            harvest_root=harvest_root,
            conv_ids=set(args.conv) if args.conv else None,
            interval=args.interval,
            lookback_seconds=args.lookback_seconds,
            max_runtime_seconds=args.max_runtime_seconds,
            allow_multiple=args.allow_multiple,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "once":
        min_mtime = None if (args.all or args.conv) else (time.time() - max(0.0, args.lookback_seconds))
        res = harvest_once(
            run_id=args.run_id,
            brain_dir=brain_dir,
            harvest_root=harvest_root,
            conv_ids=set(args.conv) if args.conv else None,
            min_mtime=min_mtime,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "resolve":
        rows = resolve_shots(
            args.specs,
            brain_dir=brain_dir,
            harvest_root=harvest_root,
            run_id=args.run_id,
            conv_id=args.conv,
        )
        print(json.dumps(rows, indent=2))
        return 0 if all(r["status"] != "missing" for r in rows) else 1

    if args.command == "collect":
        filenames = [f.strip() for f in args.files.split(",") if f.strip()] or None
        res = collect_shots(
            args.conv,
            args.to,
            brain_dir=brain_dir,
            harvest_root=harvest_root,
            run_id=args.run_id,
            filenames=filenames,
            include_step_files=bool(args.include_step_files),
        )
        print(json.dumps(res, indent=2))
        return 0 if not res["missing"] else 1

    if args.command == "status":
        print(json.dumps(status_summary(harvest_root, run_id=args.run_id), indent=2))
        return 0

    if args.command == "prune":
        print(json.dumps(prune_harvested(harvest_root, args.older_than_days), indent=2))
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
