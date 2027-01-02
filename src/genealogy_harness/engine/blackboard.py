#!/usr/bin/env python3
"""Common-dir CRDT Blackboard & OCC Delta Partitioner (graduated from RFC-021 Component C).

Provides cross-service, cross-worktree awareness across Antigravity (`agy`), Codex (`codex`),
and Claude Code (`claude`) by appending idempotent CRDT events to `<git-common-dir>/nexus-blackboard.jsonl`
under a cooperative `fcntl.flock` lock, and partitions staged `proposed-delta.json` payloads via
Optimistic Concurrency Control (Union-Find connected components + deterministic content hashes).

Zero external dependencies; Python 3.9+ compatible.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import io
import os
from uuid import uuid4
from genealogy_harness.engine import integrity
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Iterator
import unicodedata

from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
from genealogy_harness.filelock import exclusive_lock as _exclusive_lock
ROOT = _resolve_archive_root()
DEFAULT_LEASE_TTL_MINUTES = 120
MAX_LEASE_TTL_MINUTES = 240
AUTO_ID_PLACEHOLDERS = frozenset({"", "auto", "new", "tbd"})


def git_common_dir(root: Path = ROOT) -> Path:
    """Resolve the shared `.git` common directory visible to primary checkout and all linked worktrees."""
    base = Path(root).resolve()
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=base,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        p = Path(out)
        if not p.is_absolute():
            p = (base / p).resolve()
        return p
    except (OSError, subprocess.CalledProcessError):
        return base / ".git"


def _shared_cache_dir(root: Path = ROOT) -> Path:
    """Return a shared writable `.cache` directory (main checkout `.cache` when writable, else `root/.cache`)."""
    cdir = git_common_dir(root)
    primary_cache = cdir.parent / ".cache"
    if _can_write_dir(primary_cache):
        return primary_cache
    return Path(root).resolve() / ".cache"


def _can_write_dir(directory: Path) -> bool:
    """Return True if `directory` can be created/written to (False inside read-only `.git` sandboxes)."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".bb-write-probe"
        with probe.open("a", encoding="utf-8"):
            pass
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _all_blackboard_event_paths(root: Path = ROOT) -> list[Path]:
    """Return all candidate blackboard JSONL paths (`.git` common dir + `.cache` fallback) in deterministic order."""
    cdir = git_common_dir(root)
    candidates = [
        cdir / "nexus-blackboard.jsonl",
        cdir.parent / ".cache" / "nexus-blackboard.jsonl",
        Path(root).resolve() / ".cache" / "nexus-blackboard.jsonl",
    ]
    seen: list[Path] = []
    for p in candidates:
        rp = p.resolve()
        if rp not in seen:
            seen.append(rp)
    return seen


def blackboard_paths(root: Path = ROOT) -> tuple[Path, Path]:
    """Return `(events_jsonl_path, lock_path)` in the shared git common dir, falling back to `.cache` if `.git` is read-only."""
    cdir = git_common_dir(root)
    # Writable and read-only Git checkouts must serialize on the same mutex.
    cache_dir = cdir.parent / ".cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    events = cdir if _can_write_dir(cdir) else cache_dir
    return events / "nexus-blackboard.jsonl", cache_dir / "nexus-blackboard.lock"


@contextmanager
def _blackboard_lock(lock_path: Path) -> Iterator[None]:
    with _exclusive_lock(lock_path):
        yield


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def canonical_work_unit_id(archival_id: str, band: str = "", surname_skel: str = "") -> str:
    """Deterministic 16-hex work-unit ID invariant to retries, timestamps, or AI service prefix."""
    norm_id = re.sub(r"\s+", " ", (archival_id or "").strip().lower())
    norm_band = re.sub(r"\s+", "", (band or "").strip().lower())
    payload = f"{norm_id}|{norm_band}|{(surname_skel or '').strip().upper()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def source_content_hash(src: dict[str, Any]) -> str:
    """Deterministic SHA-256 fingerprint for a source record, replacing placeholder `id='auto'`."""
    return "src:" + integrity.digest({k: v for k, v in src.items() if k not in {"id", "alias"}})


def source_title_url_hash(src: dict[str, Any]) -> str:
    """Secondary match hash on `(title, url)` for detecting already-merged sources even when citation/path normalized."""
    title = re.sub(r"\s+", " ", str(src.get("title") or "").strip().lower())
    url = str(src.get("url") or "").strip().lower().rstrip("/")
    if not title and not url:
        return ""
    return "srctu:" + hashlib.sha256(f"{title}|{url}".encode("utf-8")).hexdigest()[:12]


def coverage_content_hash(cov: dict[str, Any]) -> str:
    """Deterministic SHA-256 fingerprint for a search-coverage record."""
    return "cov:" + integrity.digest({k: v for k, v in cov.items() if k != "id"})


@dataclass
class BlackboardState:
    """Commutative, associative, idempotent CRDT join-semilattice state for cross-service awareness."""

    leases: dict[str, dict[str, Any]] = field(default_factory=dict)
    negative_bands: dict[str, dict[str, Any]] = field(default_factory=dict)
    clues: dict[str, dict[str, Any]] = field(default_factory=dict)
    version_epoch: int = 0

    def apply_event(self, ev: dict[str, Any]) -> bool:
        """Idempotently merge one CRDT event. Returns True if state changed."""
        if not isinstance(ev, dict):
            return False
        etype = ev.get("kind")
        if etype == "lease":
            uid = str(ev.get("unit_id") or "").strip()
            if not uid:
                return False
            raw_clk = ev.get("clock") or [0, ""]
            clk = (int(raw_clk[0]), str(raw_clk[1]))
            cur = self.leases.get(uid)
            cur_clk = (int(cur["clock"][0]), str(cur["clock"][1])) if cur and cur.get("clock") else None
            if cur is None or cur_clk is None or cur_clk < clk:
                ev_ts = str(ev.get("ts_utc") or "")
                ev_leased = str(ev.get("leased_utc") or "")
                prev_leased = str((cur or {}).get("leased_utc") or (cur or {}).get("ts_utc") or "")
                eff_leased = ev_leased or (prev_leased if bool(ev.get("released", False)) else ev_ts) or ev_ts
                self.leases[uid] = {
                    "unit_id": uid,
                    "generation": ev.get("generation"),
                    "service": str(ev.get("service") or ""),
                    "run_id": str(ev.get("run_id") or ""),
                    "person_id": str(ev.get("person_id") or ""),
                    "archival_id": str(ev.get("archival_id") or ""),
                    "band": str(ev.get("band") or ""),
                    "released": bool(ev.get("released", False)),
                    "ts_utc": ev_ts,
                    "leased_utc": eff_leased,
                    "expires_utc": str(ev.get("expires_utc") or ""),
                    "clock": [clk[0], clk[1]],
                }
                self.version_epoch = max(self.version_epoch, clk[0])
                return True
            return False

        if etype == "negative_band":
            uid = str(ev.get("unit_id") or "").strip()
            if not uid:
                return False
            candidate = {
                "unit_id": uid,
                "archival_id": str(ev.get("archival_id") or ""),
                "band": str(ev.get("band") or ""),
                "surname_skel": str(ev.get("surname_skel") or ""),
                "service": str(ev.get("service") or ""),
                "run_id": str(ev.get("run_id") or ""),
                "scope": str(ev.get("scope") or ""),
                "evidence_hash": str(ev.get("evidence_hash") or ""),
                "evidence_level": str(ev.get("evidence_level") or ""),
            }
            cur = self.negative_bands.get(uid)
            # Deterministic tie-break on (evidence_hash, service, run_id) preserves commutativity
            if cur is None or (candidate["evidence_hash"], candidate["service"], candidate["run_id"]) > (
                cur["evidence_hash"], cur["service"], cur["run_id"]
            ):
                self.negative_bands[uid] = candidate
                return True
            return False

        if etype == "clue":
            cid = str(ev.get("clue_id") or "").strip()
            if not cid:
                return False
            candidate = {
                "clue_id": cid,
                "person_id": str(ev.get("person_id") or ""),
                "service": str(ev.get("service") or ""),
                "run_id": str(ev.get("run_id") or ""),
                "summary": str(ev.get("summary") or ""),
                "artifact_sha256": str(ev.get("artifact_sha256") or ""),
            }
            cur = self.clues.get(cid)
            if cur is None or (candidate["artifact_sha256"], candidate["service"], candidate["run_id"]) > (
                cur["artifact_sha256"], cur["service"], cur["run_id"]
            ):
                self.clues[cid] = candidate
                return True
            return False

        return False

    def merge(self, other: "BlackboardState") -> "BlackboardState":
        """Join-semilattice merge (commutative, associative, idempotent)."""
        merged = BlackboardState(version_epoch=max(self.version_epoch, other.version_epoch))
        for src in (self, other):
            for lease in src.leases.values():
                merged.apply_event({"kind": "lease", **lease})
            for nb in src.negative_bands.values():
                merged.apply_event({"kind": "negative_band", **nb})
            for cl in src.clues.values():
                merged.apply_event({"kind": "clue", **cl})
        return merged

    def active_leases(self, now: datetime | None = None) -> dict[str, dict[str, Any]]:
        now = now or datetime.now(timezone.utc)
        out: dict[str, dict[str, Any]] = {}
        for uid, lease in self.leases.items():
            if lease.get("released"):
                continue
            exp = _parse_iso(lease.get("expires_utc"))
            if exp is not None and exp <= now:
                continue
            out[uid] = lease
        return out

    def active_leased_persons(self, now: datetime | None = None) -> set[str]:
        return {
            lease["person_id"]
            for lease in self.active_leases(now=now).values()
            if lease.get("person_id")
        }


_CHECKPOINT_VERSION = 2
_CHECKPOINT_MIN_BYTES = 16384


def _checkpoint_path(root: Path) -> Path:
    events_path, _ = blackboard_paths(root)
    return events_path.with_suffix(".checkpoint.json")


def _readonly_checkpoint_path(event_paths: list[Path]) -> Path | None:
    """Locate an existing checkpoint beside event_paths without writing probe files or creating dirs."""
    for p in event_paths:
        cand = p.with_suffix(".checkpoint.json")
        if cand.is_file():
            return cand
    return None


def _apply_tail_lines(state: BlackboardState, raw_bytes: bytes) -> int:
    """Apply only complete newline-terminated JSONL lines; return number of bytes consumed."""
    last_nl = raw_bytes.rfind(b"\n")
    if last_nl < 0:
        return 0
    consumed = last_nl + 1
    for line in raw_bytes[:consumed].decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        state.apply_event(ev)
    return consumed


def load_state(root: Path = ROOT, *, readonly: bool = False) -> BlackboardState:
    """Load the shared CRDT state with incremental byte-offset checkpointing over append-only logs.

    When `readonly=True`, never creates directories, write-probe files, or checkpoint files on disk.
    """
    event_paths = [p for p in _all_blackboard_event_paths(root) if p.is_file()]
    if not event_paths:
        return BlackboardState()

    ckpt_file = _readonly_checkpoint_path(event_paths) if readonly else _checkpoint_path(root)
    ckpt_files: dict[str, dict[str, int]] = {}
    state = BlackboardState()
    can_resume = False

    if ckpt_file is not None and ckpt_file.is_file():
        try:
            raw_ckpt = json.loads(ckpt_file.read_text(encoding="utf-8"))
            if (
                isinstance(raw_ckpt, dict)
                and raw_ckpt.get("version") == _CHECKPOINT_VERSION
                and isinstance(raw_ckpt.get("files"), dict)
                and isinstance(raw_ckpt.get("state"), dict)
            ):
                ckpt_files = raw_ckpt["files"]
                st_obj = raw_ckpt["state"]
                # Verify every checkpointed file still exists with same (dev, ino) and non-shrinking size.
                # If a log file vanished, rotated, or was truncated, fall back to a full clean replay.
                active_keys = {str(p.resolve()) for p in event_paths}
                if set(ckpt_files.keys()).issubset(active_keys):
                    ok = True
                    for p in event_paths:
                        pk = str(p.resolve())
                        meta = ckpt_files.get(pk)
                        if meta is None:
                            continue
                        st = p.stat()
                        if (
                            meta.get("dev") != st.st_dev
                            or meta.get("ino") != st.st_ino
                            or st.st_size < int(meta.get("offset", 0))
                        ):
                            ok = False
                            break
                    if ok:
                        state = BlackboardState(
                            leases=dict(st_obj.get("leases") or {}),
                            negative_bands=dict(st_obj.get("negative_bands") or {}),
                            clues=dict(st_obj.get("clues") or {}),
                            version_epoch=int(st_obj.get("version_epoch") or 0),
                        )
                        can_resume = True
        except (OSError, ValueError, TypeError):
            can_resume = False

    if not can_resume:
        state = BlackboardState()
        ckpt_files = {}

    new_offsets: dict[str, dict[str, int]] = {}
    total_bytes = 0
    advanced = not can_resume

    for events_path in event_paths:
        pk = str(events_path.resolve())
        try:
            st = events_path.stat()
        except OSError:
            continue
        total_bytes += st.st_size
        start_off = int(ckpt_files[pk]["offset"]) if (can_resume and pk in ckpt_files) else 0
        if start_off == st.st_size:
            new_offsets[pk] = {"dev": st.st_dev, "ino": st.st_ino, "offset": start_off}
            continue
        try:
            with events_path.open("rb") as fh:
                fh.seek(start_off)
                tail = fh.read()
        except OSError:
            continue
        consumed = _apply_tail_lines(state, tail)
        # Handle a rare final line lacking a trailing newline without advancing checkpoint past it
        if consumed < len(tail):
            rem = tail[consumed:].decode("utf-8", errors="replace").strip()
            if rem:
                try:
                    state.apply_event(json.loads(rem))
                except ValueError:
                    pass
        end_off = start_off + consumed
        if end_off != start_off:
            advanced = True
        new_offsets[pk] = {"dev": st.st_dev, "ino": st.st_ino, "offset": end_off}

    if not readonly and ckpt_file is not None and advanced and total_bytes >= _CHECKPOINT_MIN_BYTES:
        tmp = ckpt_file.parent / f".{ckpt_file.name}.{uuid4().hex}.tmp"
        try:
            ckpt_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": _CHECKPOINT_VERSION,
                "files": new_offsets,
                "state": {
                    "leases": state.leases,
                    "negative_bands": state.negative_bands,
                    "clues": state.clues,
                    "version_epoch": state.version_epoch,
                },
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, ckpt_file)
        except OSError:
            pass
        finally:
            tmp.unlink(missing_ok=True)

    return state


def append_event(event: dict[str, Any], root: Path = ROOT) -> BlackboardState:
    """Atomically append one CRDT event under cooperative flock and return updated state."""
    events_path, lock_path = blackboard_paths(root)
    with _blackboard_lock(lock_path):
        events_path.parent.mkdir(parents=True, exist_ok=True)
        with events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
        return load_state(root)


def _interval_overlap_match(
    archival_id: str,
    band: str,
    other_archival_id: str,
    other_band: str,
) -> list[tuple[int, int]]:
    """Return overlapping year intervals when two bands target the same canonical volume."""
    if not archival_id or not other_archival_id or not band or not other_band:
        return []
    from genealogy_harness.engine import interval_ledger as il

    v1 = il.canonical_volume_id(archival_id)
    v2 = il.canonical_volume_id(other_archival_id)
    if v1 != v2 or v1.endswith(":unscoped"):
        return []
    iv1 = il.parse_year_intervals(band)
    iv2 = il.parse_year_intervals(other_band)
    if not iv1 or not iv2:
        return []
    return il.intervals_overlap(iv1, iv2)


def _negative_overlap(
    archival_id: str,
    band: str,
    negative: dict[str, Any],
    surname_skel: str = "",
) -> list[tuple[int, int]]:
    """Return the overlap with an exhausted band, or `[]` when record classes or surnames differ.

    One volume often holds baptisms, marriages and burials of the same years, so an
    exhausted marriage band says nothing about the baptisms. Likewise, exhausting one
    surname in a volume does not block searching a different surname in the same volume.
    """
    from genealogy_harness.engine import interval_ledger as il

    neg_ev = str(negative.get("evidence_level") or "").strip().lower()
    if neg_ev in {"sheet_triage", "unread", "unreadable"}:
        return []
    req_sur = _fold_token(surname_skel)
    neg_sur = _fold_token(str(negative.get("surname_skel") or ""))
    if req_sur and neg_sur and req_sur != neg_sur:
        return []
    neg_band = str(negative.get("band") or "")
    overlap = _interval_overlap_match(archival_id, band, str(negative.get("archival_id") or ""), neg_band)
    if not overlap:
        return []
    # Split-year church/civil books (e.g. Libro 11: 1890-1891 vs Libro 10: 1889-1890)
    # frequently share a boundary year without overlapping in interior years.
    req_ivs = il.parse_year_intervals(band)
    neg_ivs = il.parse_year_intervals(neg_band)
    if req_ivs and neg_ivs:
        non_boundary_overlap: list[tuple[int, int]] = []
        for ov_lo, ov_hi in overlap:
            if ov_lo < ov_hi:
                non_boundary_overlap.append((ov_lo, ov_hi))
                continue
            # Single-year overlap point: ignore only if every matching req & neg span is multi-year and touches solely at this endpoint.
            is_endpoint_only = True
            for r_lo, r_hi in req_ivs:
                if r_lo <= ov_lo <= r_hi and not (r_lo < r_hi and ov_lo in (r_lo, r_hi)):
                    is_endpoint_only = False
                    break
            if is_endpoint_only:
                for n_lo, n_hi in neg_ivs:
                    if n_lo <= ov_lo <= n_hi and not (n_lo < n_hi and ov_lo in (n_lo, n_hi)):
                        is_endpoint_only = False
                        break
            if not is_endpoint_only:
                non_boundary_overlap.append((ov_lo, ov_hi))
        overlap = non_boundary_overlap
        if not overlap:
            return []
    vital = {"baptism_birth", "marriage", "death_burial"}
    wanted = il.canonical_record_classes(band)
    searched = il.canonical_record_classes(neg_band)
    if wanted and searched and wanted <= vital and searched <= vital and not wanted & searched:
        return []
    return overlap


def check_collision(
    *,
    archival_id: str = "",
    band: str = "",
    surname_skel: str = "",
    person_id: str = "",
    service: str = "",
    run_id: str = "",
    root: Path = ROOT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Check whether a work unit or person is already leased or exhausted by another worker."""
    now = now or datetime.now(timezone.utc)
    state = load_state(root)
    active = state.active_leases(now=now)
    uid = canonical_work_unit_id(archival_id, band, surname_skel) if archival_id else ""

    if uid and uid in state.negative_bands:
        nb_exact = state.negative_bands[uid]
        if str(nb_exact.get("evidence_level") or "").strip().lower() not in {"sheet_triage", "unread", "unreadable"}:
            return {
                "collision": True,
                "reason": "negative_band_exhausted",
                "unit_id": uid,
                "holder": nb_exact,
            }
    if uid and uid in active:
        holder = active[uid]
        if not (run_id and holder.get("run_id") == run_id):
            return {
                "collision": True,
                "reason": "active_unit_lease",
                "unit_id": uid,
                "holder": holder,
            }
    if archival_id and band:
        for nb in state.negative_bands.values():
            ov = _negative_overlap(archival_id, band, nb, surname_skel=surname_skel)
            if ov:
                return {
                    "collision": True,
                    "reason": "negative_band_interval_overlap",
                    "unit_id": nb.get("unit_id", uid),
                    "overlap": [list(x) for x in ov],
                    "holder": nb,
                }
        for holder in active.values():
            if run_id and holder.get("run_id") == run_id:
                continue
            ov = _interval_overlap_match(archival_id, band, str(holder.get("archival_id") or ""), str(holder.get("band") or ""))
            if ov:
                return {
                    "collision": True,
                    "reason": "active_interval_lease_overlap",
                    "unit_id": holder.get("unit_id", ""),
                    "overlap": [list(x) for x in ov],
                    "holder": holder,
                }
    if person_id:
        for holder in active.values():
            if holder.get("person_id") == person_id:
                if run_id and holder.get("run_id") == run_id:
                    continue
                return {
                    "collision": True,
                    "reason": "active_person_lease",
                    "unit_id": holder.get("unit_id", ""),
                    "holder": holder,
                }
    return {"collision": False, "reason": "clear", "unit_id": uid, "holder": None}


def lease_unit(
    *,
    archival_id: str,
    band: str = "",
    surname_skel: str = "",
    person_id: str = "",
    service: str,
    run_id: str,
    ttl_minutes: int = DEFAULT_LEASE_TTL_MINUTES,
    root: Path = ROOT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Acquire an advisory CRDT lease on `(archival_id, band, surname_skel)` unless collided."""
    now = now or datetime.now(timezone.utc)
    uid = canonical_work_unit_id(archival_id, band, surname_skel)
    events_path, lock_path = blackboard_paths(root)
    with _blackboard_lock(lock_path):
        state = load_state(root)
        active = state.active_leases(now=now)
        if uid in state.negative_bands:
            nb_exact = state.negative_bands[uid]
            if str(nb_exact.get("evidence_level") or "").strip().lower() not in {"sheet_triage", "unread", "unreadable"}:
                return {
                    "granted": False,
                    "reason": "negative_band_exhausted",
                    "unit_id": uid,
                    "holder": nb_exact,
                }
        if uid in active and (active[uid].get("run_id"), active[uid].get("service")) != (run_id, service):
            return {
                "granted": False,
                "reason": "active_unit_lease",
                "unit_id": uid,
                "holder": active[uid],
            }
        if uid in active:
            return {"granted": True, "reason": "already_owned", "unit_id": uid, "lease": active[uid]}
        for held in active.values():
            if person_id and held.get("person_id") == person_id and (held.get("run_id"), held.get("service")) != (run_id, service):
                return {"granted": False, "reason": "active_person_lease", "unit_id": uid, "holder": held}
            if archival_id and band and (held.get("run_id"), held.get("service")) != (run_id, service):
                ov = _interval_overlap_match(archival_id, band, str(held.get("archival_id") or ""), str(held.get("band") or ""))
                if ov:
                    return {
                        "granted": False,
                        "reason": "active_interval_lease_overlap",
                        "unit_id": held.get("unit_id", uid),
                        "overlap": [list(x) for x in ov],
                        "holder": held,
                    }
        if archival_id and band:
            for nb in state.negative_bands.values():
                ov = _negative_overlap(archival_id, band, nb, surname_skel=surname_skel)
                if ov:
                    return {
                        "granted": False,
                        "reason": "negative_band_interval_overlap",
                        "unit_id": nb.get("unit_id", uid),
                        "overlap": [list(x) for x in ov],
                        "holder": nb,
                    }
        next_clk = state.version_epoch + 1
        effective_ttl = min(MAX_LEASE_TTL_MINUTES, max(5, int(ttl_minutes)))
        expires = (now + timedelta(minutes=effective_ttl)).isoformat(timespec="seconds")
        ev = {
            "kind": "lease",
            "unit_id": uid,
            "service": service,
            "run_id": run_id,
            "person_id": person_id,
            "archival_id": archival_id,
            "band": band,
            "released": False,
            "generation": uuid4().hex,
            "expires_utc": expires,
            "ts_utc": now.isoformat(timespec="seconds"),
            "clock": [next_clk, run_id],
        }
        events_path.parent.mkdir(parents=True, exist_ok=True)
        with events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False, sort_keys=True) + "\n")
    return {"granted": True, "reason": "granted", "unit_id": uid, "lease": ev}


def release_unit(
    *,
    generation: str | None = None,
    unit_id: str,
    service: str,
    run_id: str,
    band: str = "",
    surname_skel: str = "",
    force: bool = False,
    root: Path = ROOT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Release an active CRDT work-unit lease."""
    now = now or datetime.now(timezone.utc)
    events_path, lock_path = blackboard_paths(root)
    with _blackboard_lock(lock_path):
        state = load_state(root)
        active = state.active_leases(now=now)
        resolved_uid = unit_id
        cur = active.get(resolved_uid) or {}
        if not cur or cur.get("released"):
            cand_uid = canonical_work_unit_id(unit_id, band=band, surname_skel=surname_skel)
            if cand_uid in active and not active[cand_uid].get("released"):
                resolved_uid = cand_uid
                cur = active[cand_uid]
            else:
                norm_target = unit_id.strip().lower()
                matches = [
                    (uid, rec)
                    for uid, rec in active.items()
                    if not rec.get("released")
                    and str(rec.get("archival_id") or "").strip().lower() == norm_target
                    and (not band or str(rec.get("band") or "").strip() == band.strip())
                    and (not service or rec.get("service") == service)
                    and (not run_id or rec.get("run_id") == run_id)
                ]
                if len(matches) == 1:
                    resolved_uid, cur = matches[0]
                elif len(matches) > 1:
                    return {
                        "released": False,
                        "reason": "ambiguous",
                        "unit_id": unit_id,
                        "matching_bands": [str(r.get("band") or "") for _, r in matches],
                    }
        if not cur or cur.get("released"):
            return {"released": False, "reason": "not_active", "unit_id": unit_id}
        cur_gen = cur.get("generation")
        if cur_gen and not (force and generation is None):
            if not generation or generation != cur_gen:
                return {"released": False, "reason": "generation_mismatch", "unit_id": resolved_uid}
        elif not cur_gen and (not service or not run_id):
            return {"released": False, "reason": "missing_service_or_run_id", "unit_id": resolved_uid}
        if force and (not service or not run_id):
            return {"released": False, "reason": "missing_service_or_run_id", "unit_id": resolved_uid}
        if service and service != cur.get("service"):
            return {"released": False, "reason": "not_current_holder", "unit_id": resolved_uid}
        if run_id and run_id != cur.get("run_id"):
            return {"released": False, "reason": "not_current_holder", "unit_id": resolved_uid}
        eff_service = service or cur.get("service", "")
        eff_run_id = run_id or cur.get("run_id", "")
        next_clk = state.version_epoch + 1
        ev = {
            "kind": "lease",
            "unit_id": resolved_uid,
            "service": eff_service,
            "run_id": eff_run_id,
            "person_id": cur.get("person_id", ""),
            "archival_id": cur.get("archival_id", ""),
            "band": cur.get("band", ""),
            "released": True,
            "expires_utc": now.isoformat(timespec="seconds"),
            "ts_utc": now.isoformat(timespec="seconds"),
            "clock": [next_clk, eff_run_id or "release"],
        }
        events_path.parent.mkdir(parents=True, exist_ok=True)
        with events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False, sort_keys=True) + "\n")
    return {"released": True, "unit_id": resolved_uid, "lease": ev}


def release_by_run(
    run_id: str,
    *,
    service: str = "",
    root: Path = ROOT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Release all active CRDT leases held by `run_id` (optionally filtered by `service`)."""
    target_run = (run_id or "").strip()
    if not target_run:
        return {"released_count": 0, "released_units": []}
    now = now or datetime.now(timezone.utc)
    events_path, lock_path = blackboard_paths(root)
    released_units: list[str] = []
    with _blackboard_lock(lock_path):
        state = load_state(root)
        active = state.active_leases(now=now)
        matches = [
            (uid, rec)
            for uid, rec in active.items()
            if not rec.get("released")
            and str(rec.get("run_id") or "").strip() == target_run
            and (not service or str(rec.get("service") or "").strip() == service.strip())
        ]
        if not matches:
            return {"released_count": 0, "released_units": []}
        events_path.parent.mkdir(parents=True, exist_ok=True)
        next_clk = state.version_epoch
        with events_path.open("a", encoding="utf-8") as fh:
            for uid, cur in matches:
                next_clk += 1
                eff_service = service or cur.get("service", "")
                ev = {
                    "kind": "lease",
                    "unit_id": uid,
                    "service": eff_service,
                    "run_id": target_run,
                    "person_id": cur.get("person_id", ""),
                    "archival_id": cur.get("archival_id", ""),
                    "band": cur.get("band", ""),
                    "released": True,
                    "expires_utc": now.isoformat(timespec="seconds"),
                    "ts_utc": now.isoformat(timespec="seconds"),
                    "clock": [next_clk, target_run],
                }
                fh.write(json.dumps(ev, ensure_ascii=False, sort_keys=True) + "\n")
                released_units.append(uid)
    return {"released_count": len(released_units), "released_units": released_units}


def record_negative_band(
    *,
    archival_id: str,
    band: str = "",
    surname_skel: str = "",
    service: str,
    run_id: str,
    scope: str = "",
    evidence_hash: str = "",
    evidence_level: str = "",
    root: Path = ROOT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Broadcast an exhausted negative band so sibling services immediately skip re-sweeping it."""
    now = now or datetime.now(timezone.utc)
    uid = canonical_work_unit_id(archival_id, band, surname_skel)
    ev_hash = evidence_hash or hashlib.sha256(f"{uid}|{scope}".encode("utf-8")).hexdigest()[:12]
    ev = {
        "kind": "negative_band",
        "unit_id": uid,
        "archival_id": archival_id,
        "band": band,
        "surname_skel": surname_skel,
        "service": service,
        "run_id": run_id,
        "scope": scope,
        "evidence_hash": ev_hash,
        "evidence_level": evidence_level,
        "ts_utc": now.isoformat(timespec="seconds"),
    }
    append_event(ev, root=root)
    return ev


def record_clue(
    *,
    person_id: str,
    summary: str,
    service: str,
    run_id: str,
    artifact_sha256: str = "",
    clue_id: str = "",
    root: Path = ROOT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Broadcast a cross-service discovery clue (e.g., portrait lead, deed link, surname alias)."""
    now = now or datetime.now(timezone.utc)
    cid = clue_id or "clue-" + hashlib.sha256(f"{person_id}|{summary}|{artifact_sha256}".encode("utf-8")).hexdigest()[:12]
    ev = {
        "kind": "clue",
        "clue_id": cid,
        "person_id": person_id,
        "service": service,
        "run_id": run_id,
        "summary": summary,
        "artifact_sha256": artifact_sha256,
        "ts_utc": now.isoformat(timespec="seconds"),
    }
    append_event(ev, root=root)
    return ev


# ---------------------------------------------------------------------------
# OCC Connected-Component Delta Partitioning & Phantom Staging Detection
# ---------------------------------------------------------------------------

def build_head_fingerprints(
    existing_sources: list[dict[str, Any]] | None = None,
    existing_coverage: list[dict[str, Any]] | None = None,
) -> tuple[set[str], set[str], set[str]]:
    """Build deterministic content-hash sets from HEAD sources.json and search-coverage.json."""
    src_hashes: set[str] = set()
    src_tu_hashes: set[str] = set()
    for src in existing_sources or []:
        if not isinstance(src, dict):
            continue
        h = source_content_hash(src)
        if h:
            src_hashes.add(h)
        tu = source_title_url_hash(src)
        if tu:
            src_tu_hashes.add(tu)
    cov_hashes: set[str] = set()
    for cov in existing_coverage or []:
        if not isinstance(cov, dict):
            continue
        ch = coverage_content_hash(cov)
        if ch:
            cov_hashes.add(ch)
    return src_hashes, src_tu_hashes, cov_hashes


def is_delta_already_merged_in_head(
    delta: dict[str, Any],
    *,
    existing_pids: set[str],
    existing_sids: set[str],
    head_src_hashes: set[str],
    head_src_tu_hashes: set[str],
    head_cov_hashes: set[str],
) -> bool:
    """Return True if a delta adds >=1 people/sources/coverage, has no other pending mutations, and EVERY added item is already in HEAD."""
    if not isinstance(delta, dict):
        return False
    try:
        integrity.validate_shape(delta)
    except ValueError:
        return False
    if any(delta.get(k) for k in integrity.OPERATIONS if k not in ("add_sources", "add_coverage")):
        return False
    # An explicit ID alone never proves equivalence. Only generated-ID rows
    # with complete matching payloads can be recognized without a receipt.
    checks = set()
    for key, fn, known in (("add_sources", source_content_hash, head_src_hashes),
                           ("add_coverage", coverage_content_hash, head_cov_hashes)):
        for row in delta.get(key, []):
            fingerprint = fn(row)
            if (str(row.get("id", "")).lower() not in AUTO_ID_PLACEHOLDERS
                    or fingerprint not in known or fingerprint in checks):
                return False
            checks.add(fingerprint)
    return bool(checks)


_DELTA_MUTATION_KEYS = integrity.OPERATIONS

_NAME_IGNORE_TOKENS = frozenset({
    "sr", "jr", "elder", "younger", "ii", "iii", "iv",
    "mr", "mrs", "ms", "dr", "rev", "capt", "col", "maj", "lt", "sgt", "ens", "gen",
    "herr", "frau", "jungfer", "meister", "pastor", "cantor", "don", "dona", "doña",
    "der", "die", "das", "des", "den", "dem", "von", "van", "de", "del", "la", "y",
})
_GENERIC_NAME_TOKENS = frozenset({
    "", "unknown", "unnamed", "child", "infant", "sohn", "tochter", "kind", "frau",
    "widow", "witwe", "wife", "husband", "nn", "none", "tbd",
})
_PLACE_STOPWORDS = frozenset({
    "county", "province", "state", "states", "united", "germany", "england", "france",
    "italy", "spain", "poland", "canada", "puerto", "rico", "lower", "upper", "north",
    "south", "east", "west", "new", "old", "parish", "church", "register", "town",
    "city", "village", "district", "kreis", "amt", "land", "saxony", "prussia",
    "about", "before", "after", "between", "born", "died", "buried", "married",
    "baptized", "living", "widow", "wife", "husband", "father", "mother", "daughter",
    "son", "original", "record", "will", "deed", "census", "probate",
})


_FOLD_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_FOLD_DUP_RE = re.compile(r"(.)\1+")
_PAREN_RE = re.compile(r"\([^)]*\)")
_QUOTE_RE = re.compile(r'["“”\'‘’]')
_NAME_SPLIT_RE = re.compile(r"[\s,;/]+")
_PLACE_SPLIT_RE = re.compile(r"[^A-Za-zÀ-ÖØ-öø-ÿß]+")


@lru_cache(maxsize=65536)
def _fold_token(raw: str) -> str:
    if not raw:
        return ""
    if raw.isascii():
        s = raw.lower()
    else:
        # Combining marks produced by NFKD are all >= U+0300, so _FOLD_NON_ALNUM_RE strips them in C.
        s = unicodedata.normalize("NFKD", raw.replace("ß", "s").replace("ẞ", "s").lower())
    s = _FOLD_NON_ALNUM_RE.sub("", s)
    # Collapse double consonants so Strauß/Strauss and Müller/Muller match cleanly.
    return _FOLD_DUP_RE.sub(r"\1", s)


def _person_name_keys(person: dict[str, Any]) -> set[tuple[str, str]]:
    """Return normalized (first, last) token pairs for a person's primary name and aliases."""
    keys: set[tuple[str, str]] = set()
    raw_names: list[str] = []
    if person.get("name"):
        raw_names.append(str(person["name"]))
    for alias in person.get("aliases") or []:
        if alias:
            raw_names.append(str(alias))
    for nm in raw_names:
        cleaned = _PAREN_RE.sub(" ", nm)
        cleaned = _QUOTE_RE.sub(" ", cleaned)
        toks = []
        for piece in _NAME_SPLIT_RE.split(cleaned):
            ft = _fold_token(piece)
            if ft and len(ft) >= 2 and ft not in _NAME_IGNORE_TOKENS:
                toks.append(ft)
        if len(toks) >= 2:
            first, last = toks[0], toks[-1]
            if first not in _GENERIC_NAME_TOKENS and last not in _GENERIC_NAME_TOKENS and first != last:
                keys.add((first, last))
    return keys


def _person_place_tokens(person: dict[str, Any]) -> set[str]:
    """Return specific locality tokens extracted from a person's events and summary/notes."""
    parts: list[str] = []
    for k in ("birthPlace", "deathPlace", "locality", "place"):
        if person.get(k):
            parts.append(str(person[k]))
    for ev in person.get("events") or []:
        if isinstance(ev, dict) and ev.get("place"):
            parts.append(str(ev["place"]))
    for k in ("summary", "notes"):
        if person.get(k):
            parts.append(str(person[k])[:280])
    tokens: set[str] = set()
    for part in parts:
        for piece in _PLACE_SPLIT_RE.split(part):
            ft = _fold_token(piece)
            if len(ft) >= 4 and ft not in _PLACE_STOPWORDS:
                tokens.add(ft)
    return tokens


def is_noop_delta(delta: dict[str, Any]) -> bool:
    """Return True if a proposed-delta.json payload contains zero actionable mutations."""
    if not isinstance(delta, dict):
        return True
    for key in _DELTA_MUTATION_KEYS:
        val = delta.get(key)
        if isinstance(val, (list, dict)) and len(val) > 0:
            return False
    return True


def occ_partition_deltas(
    deltas: list[tuple[str, dict[str, Any]]],
    *,
    existing_pids: set[str],
    existing_sids: set[str],
    existing_sources: list[dict[str, Any]] | None = None,
    existing_coverage: list[dict[str, Any]] | None = None,
    existing_people: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Partition staged `proposed-delta.json` payloads via OCC Union-Find + deterministic content hashes.

    Replaces `"id": "auto"` placeholder ambiguity with deterministic content hashes so disjoint
    deltas never falsely conflict, separates already-merged staging phantoms and empty no-op deltas
    from genuinely pending work, flags new `add_people` that near-duplicate existing HEAD people by
    name + locality (FRIC-444), and groups true resource collisions into serial conflict clusters.
    """
    head_src_hashes, head_src_tu_hashes, head_cov_hashes = build_head_fingerprints(
        existing_sources, existing_coverage
    )
    head_people_by_name: dict[tuple[str, str], list[tuple[str, str, set[str]]]] = defaultdict(list)
    for hp in existing_people or []:
        if not isinstance(hp, dict) or not hp.get("id"):
            continue
        hpid = str(hp["id"])
        hname = str(hp.get("name") or "")
        hplaces = _person_place_tokens(hp)
        for nk in _person_name_keys(hp):
            head_people_by_name[nk].append((hpid, hname, hplaces))

    active_deltas: list[tuple[str, dict[str, Any]]] = []
    already_merged_phantoms: list[str] = []
    noop_skipped: list[str] = []
    stale_against_main: list[str] = []
    near_dup_against_head: dict[str, list[dict[str, Any]]] = {}

    for cid, d in deltas:
        if not isinstance(d, dict):
            continue
        if is_noop_delta(d):
            noop_skipped.append(cid)
            continue
        if is_delta_already_merged_in_head(
            d,
            existing_pids=existing_pids,
            existing_sids=existing_sids,
            head_src_hashes=head_src_hashes,
            head_src_tu_hashes=head_src_tu_hashes,
            head_cov_hashes=head_cov_hashes,
        ):
            already_merged_phantoms.append(cid)
            continue
        active_deltas.append((cid, d))

    parent = list(range(len(active_deltas)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    write_owners: dict[str, list[int]] = defaultdict(list)
    read_owners: dict[str, list[int]] = defaultdict(list)
    _APPEND_ONLY_READ_OPS = frozenset({"add_coverage", "add_disambiguations", "add_leads"})

    for idx, (cid, d) in enumerate(active_deltas):
        touched_res: set[str] = set()
        read_res: set[str] = set()
        new_pids = {str(x.get("id")) for x in (d.get("add_people") or []) if isinstance(x, dict) and x.get("id")}
        upd_pids = {str(x.get("id")) for x in (d.get("update_people") or []) if isinstance(x, dict) and x.get("id")}
        rel_pids: set[str] = set()
        for r in list(d.get("add_relationships") or []) + list(d.get("update_relationships") or []) + list(d.get("remove_relationships") or []):
            if isinstance(r, dict):
                for k in ("child", "parent", "person1", "person2"):
                    if r.get(k):
                        rel_pids.add(str(r[k]))
        for m in d.get("merge_people") or []:
            if isinstance(m, dict):
                for k in ("keep", "keep_id", "drop", "drop_id", "merge", "from", "into", "source", "target"):
                    if m.get(k):
                        rel_pids.add(str(m[k]))
        for c_entry in d.get("add_ceilings") or []:
            if isinstance(c_entry, dict) and c_entry.get("person_id"):
                touched_res.add(f"ceil:{c_entry['person_id']}")

        src_ids: set[str] = set()
        src_keys: set[str] = set()
        for x in d.get("add_sources") or []:
            if not isinstance(x, dict):
                continue
            sid_val = str(x.get("id") or "").strip()
            if sid_val and sid_val.lower() not in AUTO_ID_PLACEHOLDERS and not sid_val.startswith("SRC-"):
                src_ids.add(sid_val)
            else:
                sh = source_content_hash(x)
                if sh:
                    src_keys.add(sh)
        for x in d.get("update_sources") or []:
            if isinstance(x, dict) and x.get("id"):
                src_keys.add(str(x["id"]))

        cov_keys: set[str] = set()
        for x in d.get("add_coverage") or []:
            if not isinstance(x, dict):
                continue
            cid_val = str(x.get("id") or "").strip()
            if cid_val and cid_val.lower() not in AUTO_ID_PLACEHOLDERS and not cid_val.startswith("COV-auto"):
                cov_keys.add(cid_val)
            else:
                ch = coverage_content_hash(x)
                if ch:
                    cov_keys.add(ch)

        if (new_pids & existing_pids) or (src_ids & existing_sids):
            stale_against_main.append(cid)

        if head_people_by_name:
            merged_ids: set[str] = set()
            for m in d.get("merge_people") or []:
                if isinstance(m, dict):
                    for k in ("keep", "keep_id", "drop", "drop_id", "merge", "from", "into"):
                        if m.get(k):
                            merged_ids.add(str(m[k]))
            nd_hits: list[dict[str, Any]] = []
            for p_obj in d.get("add_people") or []:
                if not isinstance(p_obj, dict):
                    continue
                npid = str(p_obj.get("id") or "")
                if not npid or npid in existing_pids or npid in merged_ids:
                    continue
                p_places = _person_place_tokens(p_obj)
                if not p_places:
                    continue
                matched_hids: set[str] = set()
                for nk in _person_name_keys(p_obj):
                    for hpid, hname, hplaces in head_people_by_name.get(nk, ()):
                        if hpid in matched_hids or hpid in merged_ids:
                            continue
                        shared = sorted(p_places & hplaces)
                        if shared:
                            matched_hids.add(hpid)
                            nd_hits.append({
                                "new_id": npid,
                                "new_name": str(p_obj.get("name") or ""),
                                "head_id": hpid,
                                "head_name": hname,
                                "shared_places": shared[:5],
                            })
            if nd_hits:
                near_dup_against_head[cid] = nd_hits

        for p in new_pids | upd_pids | rel_pids:
            touched_res.add(f"pid:{p}")
        for s in src_ids | src_keys:
            touched_res.add(f"sid:{s}")
        for c in cov_keys:
            touched_res.add(f"cov:{c}")
        # Include dependencies, not only IDs a patch creates.
        # References inside append-only ops (add_coverage, add_disambiguations, add_leads)
        # are READ dependencies: they conflict with writers (e.g. merge_people/update_people)
        # but two append-only coverage sweeps mentioning the same person_id do not conflict.
        def references(obj, target_set: set[str]) -> None:
            if isinstance(obj, list):
                for child in obj:
                    references(child, target_set)
            elif isinstance(obj, dict):
                for field, val in obj.items():
                    prefix = {
                        "person_id": "pid", "people": "pid", "person_ids": "pid",
                        "distinct_from_person_ids": "pid", "source_ids": "sid", "sources": "sid",
                        "add_sources": "sid", "source": "sid", "supporting_sources": "sid",
                        "contradicting_sources": "sid", "depends_on": "hyp",
                    }.get(field)
                    if prefix:
                        for ref in val if isinstance(val, list) else [val]:
                            if isinstance(ref, str):
                                target_set.add(f"{prefix}:{ref}")
                    references(val, target_set)

        for op_key, op_val in d.items():
            if op_key in _APPEND_ONLY_READ_OPS:
                references(op_val, read_res)
            else:
                references(op_val, touched_res)
        for op, prefix in (("add_hypotheses", "hyp"), ("update_hypotheses", "hyp"),
                           ("update_coverage", "cov"), ("add_disambiguations", "dis"),
                           ("add_leads", "lead"), ("close_leads", "lead")):
            for row in d.get(op, []):
                rid = str(row.get("id") or "")
                if rid.lower() in AUTO_ID_PLACEHOLDERS:
                    rid = integrity.digest({k: v for k, v in row.items() if k != "id"})
                touched_res.add(f"{prefix}:{rid}")
        for row in d.get("add_sources", []):
            if row.get("path"):
                touched_res.add("path:" + row["path"])
        for rkey in touched_res:
            write_owners[rkey].append(idx)
        for rkey in read_res - touched_res:
            read_owners[rkey].append(idx)

    contended_resources = 0
    for rkey, w_idxs in write_owners.items():
        combined: list[int] = list(w_idxs)
        for r_idx in read_owners.get(rkey, ()):
            if r_idx not in combined:
                combined.append(r_idx)
        if len(combined) > 1:
            contended_resources += 1
            for other in combined[1:]:
                union(combined[0], other)

    # Cross-pending near-duplicate new-ancestor detection (catches two concurrent workers
    # inventing different IDs for the same newly discovered parent before blind review/merge)
    pending_people_by_name: dict[tuple[str, str], list[tuple[int, str, str, str, set[str], set[str]]]] = defaultdict(list)
    near_dup_between_pending: list[dict[str, Any]] = []
    seen_pending_pairs: set[tuple[str, str, str, str]] = set()
    for idx, (cid, d) in enumerate(active_deltas):
        children_by_parent: dict[str, set[str]] = defaultdict(set)
        for rel in d.get("add_relationships") or []:
            if isinstance(rel, dict) and rel.get("parent") and rel.get("child"):
                children_by_parent[str(rel["parent"])].add(str(rel["child"]))
        for p_obj in d.get("add_people") or []:
            if not isinstance(p_obj, dict) or not p_obj.get("id"):
                continue
            npid = str(p_obj["id"])
            nname = str(p_obj.get("name") or "")
            p_places = _person_place_tokens(p_obj)
            p_children = children_by_parent.get(npid, set())
            for nk in _person_name_keys(p_obj):
                for o_idx, o_cid, o_pid, o_name, o_places, o_children in pending_people_by_name.get(nk, ()):
                    if o_idx == idx:
                        continue
                    shared_places = sorted(p_places & o_places)
                    shared_children = sorted(p_children & o_children)
                    if not (shared_places or shared_children):
                        continue
                    pair_key = tuple(sorted([(cid, npid), (o_cid, o_pid)]))
                    flat_key = (pair_key[0][0], pair_key[0][1], pair_key[1][0], pair_key[1][1])
                    if flat_key in seen_pending_pairs:
                        continue
                    seen_pending_pairs.add(flat_key)
                    union(idx, o_idx)
                    near_dup_between_pending.append({
                        "delta_a": o_cid,
                        "person_a": o_pid,
                        "name_a": o_name,
                        "delta_b": cid,
                        "person_b": npid,
                        "name_b": nname,
                        "shared_places": shared_places[:5],
                        "shared_children": shared_children[:5],
                    })
                pending_people_by_name[nk].append((idx, cid, npid, nname, p_places, p_children))

    components: dict[int, list[str]] = defaultdict(list)
    for idx in range(len(active_deltas)):
        components[find(idx)].append(active_deltas[idx][0])

    blocked_singletons = set(stale_against_main) | set(near_dup_against_head)
    conflict_free_singletons = sorted(grp[0] for grp in components.values() if len(grp) == 1 and grp[0] not in blocked_singletons)
    conflict_clusters = sorted((sorted(grp) for grp in components.values() if len(grp) > 1), key=lambda g: (-len(g), g[0]))

    return {
        "deltas_scanned": len(deltas),
        "active_pending_deltas": len(active_deltas),
        "already_merged_phantoms": sorted(already_merged_phantoms),
        "already_merged_phantom_count": len(already_merged_phantoms),
        "noop_skipped": sorted(noop_skipped),
        "noop_skipped_count": len(noop_skipped),
        "disjoint_occ_partitions": len(components),
        "conflict_free_singletons": conflict_free_singletons,
        "conflict_free_singleton_count": len(conflict_free_singletons),
        "conflict_clusters": conflict_clusters,
        "overlapping_cluster_count": len(conflict_clusters),
        "contended_resource_keys": contended_resources,
        "cas_stale_id_collisions_with_head": sorted(stale_against_main),
        "near_dup_collisions_with_head": near_dup_against_head,
        "near_dup_collision_count": len(near_dup_against_head),
        "near_dup_between_pending": near_dup_between_pending,
        "near_dup_between_pending_count": len(near_dup_between_pending),
    }


def _read_git_head_json(root: Path, relpath: str) -> Any | None:
    """Read a canonical JSON file from git HEAD when available, else fall back to disk."""
    try:
        proc = subprocess.run(
            ["git", "show", f"HEAD:{relpath}"],
            cwd=root,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout)
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    disk_path = root / relpath
    if disk_path.is_file():
        return json.loads(disk_path.read_text(encoding="utf-8"))
    return None


def _read_git_head_json_batch(root: Path, relpaths: tuple[str, ...]) -> dict[str, Any]:
    """Read multiple canonical JSON files from a single pinned git HEAD commit via one cat-file --batch call."""
    out: dict[str, Any] = {}
    head_sha = ""
    try:
        rev = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
        )
        if rev.returncode == 0:
            head_sha = rev.stdout.strip()
    except OSError:
        head_sha = ""

    if head_sha:
        specs = [f"{head_sha}:{rel}" for rel in relpaths]
        try:
            proc = subprocess.run(
                ["git", "cat-file", "--batch"],
                cwd=root,
                input=("".join(f"{s}\n" for s in specs)).encode("utf-8"),
                capture_output=True,
            )
            if proc.returncode == 0 and proc.stdout:
                buf = io.BytesIO(proc.stdout)
                for rel in relpaths:
                    header = buf.readline()
                    if not header:
                        break
                    parts = header.rstrip(b"\r\n").split()
                    if len(parts) >= 3 and parts[1] == b"blob":
                        size = int(parts[2])
                        payload = buf.read(size)
                        buf.read(1)  # trailing LF
                        try:
                            out[rel] = json.loads(payload.decode("utf-8"))
                        except (UnicodeDecodeError, ValueError):
                            pass
        except OSError:
            pass

    for rel in relpaths:
        if rel not in out:
            disk_path = root / rel
            if disk_path.is_file():
                try:
                    out[rel] = json.loads(disk_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
    return out


def _load_head_state_with_people(
    root: Path = ROOT,
) -> tuple[set[str], set[str], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    pids: set[str] = set()
    sids: set[str] = set()
    sources: list[dict[str, Any]] = []
    coverage: list[dict[str, Any]] = []
    people: list[dict[str, Any]] = []
    loaded = _read_git_head_json_batch(
        root, ("family/tree.json", "family/sources.json", "project/search-coverage.json")
    )
    tdata = loaded.get("family/tree.json")
    if isinstance(tdata, dict):
        people = [p for p in tdata.get("people", []) if isinstance(p, dict) and p.get("id")]
        pids = {str(p["id"]) for p in people}
    sdata = loaded.get("family/sources.json")
    if sdata is not None:
        sources = sdata.get("sources", []) if isinstance(sdata, dict) else sdata
        sids = {str(s["id"]) for s in sources if isinstance(s, dict) and s.get("id")}
    cdata = loaded.get("project/search-coverage.json")
    if isinstance(cdata, dict):
        coverage = cdata.get("entries", [])
    return pids, sids, sources, coverage, people


def _load_head_state(root: Path = ROOT) -> tuple[set[str], set[str], list[dict[str, Any]], list[dict[str, Any]]]:
    pids, sids, sources, coverage, _ = _load_head_state_with_people(root)
    return pids, sids, sources, coverage


def _load_head_people(root: Path = ROOT) -> list[dict[str, Any]]:
    tdata = _read_git_head_json(root, "family/tree.json")
    if isinstance(tdata, dict):
        return [p for p in tdata.get("people", []) if isinstance(p, dict) and p.get("id")]
    return []


def build_live_occ_plan(root: Path = ROOT) -> dict[str, Any]:
    """Scan unintegrated contribution deltas on disk and partition them via OCC."""
    from check_contribution import TREE_DELTA_NAMES, find_unintegrated_runs

    pids, sids, sources, coverage, head_people = _load_head_state_with_people(root)
    parsed_deltas: dict[str, dict[str, Any]] = {}
    runs = find_unintegrated_runs(root, include_merged_phantoms=True, parsed_deltas_out=parsed_deltas)
    deltas: list[tuple[str, dict[str, Any]]] = []
    contrib_root = root / "research/contributions"
    held = {}
    for item in runs:
        cid = item["run_id"]
        cdir = contrib_root / cid
        if item.get("hold"):
            held[cid] = item["hold"]
            continue
        if cid in parsed_deltas:
            deltas.append((cid, parsed_deltas[cid]))
            continue
        for fn in TREE_DELTA_NAMES:
            df = cdir / fn
            if df.is_file():
                try:
                    data = json.loads(df.read_text(encoding="utf-8"))
                    integrity.validate_shape(data)
                    deltas.append((cid, data))
                except (OSError, ValueError) as exc:
                    held[cid] = str(exc)
                break
    plan = occ_partition_deltas(
        deltas,
        existing_pids=pids,
        existing_sids=sids,
        existing_sources=sources,
        existing_coverage=coverage,
        existing_people=head_people,
    )
    plan["held_for_review"] = held
    plan["held_count"] = len(held)
    _blind_markers = (
        "second-reading",
        "second reading",
        "proposal sha256",
        "independent review",
        "distinct reviewer",
    )
    blind_items: list[tuple[float, str]] = []
    for cid, reason in held.items():
        if any(m in str(reason).lower() for m in _blind_markers):
            cdir = contrib_root / cid
            mtime = cdir.stat().st_mtime if cdir.exists() else 0.0
            blind_items.append((mtime, cid))
    blind_items.sort(reverse=True)
    plan["needs_blind_review"] = [cid for _, cid in blind_items]
    plan["needs_blind_review_count"] = len(blind_items)
    _img_exts = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")
    visual_audit: list[str] = []
    for cid, data in deltas:
        if not isinstance(data, dict):
            continue
        if not (data.get("add_people") or data.get("add_relationships")):
            continue
        has_local_img = any(
            isinstance(s, dict)
            and str(s.get("path") or "").strip()
            and not str(s.get("path") or "").strip().startswith(("http://", "https://"))
            and str(s.get("path") or "").strip().lower().endswith(_img_exts)
            for s in (data.get("add_sources") or [])
        )
        if not has_local_img:
            continue
        sr_path = contrib_root / cid / "second-reading.md"
        if sr_path.is_file() and len(sr_path.read_text(encoding="utf-8", errors="replace").strip()) >= 40:
            continue
        visual_audit.append(cid)
    plan["visual_audit_recommended"] = sorted(visual_audit)
    plan["visual_audit_recommended_count"] = len(visual_audit)
    return plan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="command", required=True)

    ls = sub.add_parser("lease", help="Acquire a cross-service CRDT work-unit lease")
    ls.add_argument("--archival-id", "--unit-id", dest="archival_id", required=True)
    ls.add_argument("--band", default="")
    ls.add_argument("--surname-skel", default="")
    ls.add_argument("--person-id", default="")
    ls.add_argument("--service", "--provider", dest="service", required=True, help="e.g., agy, codex, claude")
    ls.add_argument("--run-id", default="manual-run")
    ls.add_argument("--note", default="", help="Optional advisory note (ignored by lease key)")
    ls.add_argument("--ttl-minutes", type=int, default=DEFAULT_LEASE_TTL_MINUTES)
    ls.add_argument("--json", action="store_true")

    rl = sub.add_parser("release", help="Release an active CRDT work-unit lease")
    rl.add_argument("--unit-id", "--archival-id", dest="unit_id", required=True)
    rl.add_argument("--band", default="")
    rl.add_argument("--surname-skel", default="")
    rl.add_argument("--generation")
    rl.add_argument("--force", action="store_true", help="Release matching (service, run_id) lease without generation token")
    rl.add_argument("--service", "--provider", dest="service", default="")
    rl.add_argument("--run-id", default="")
    rl.add_argument("--json", action="store_true")

    nb = sub.add_parser("negative", help="Record an exhausted negative band across services")
    nb.add_argument("--archival-id", required=True)
    nb.add_argument("--band", default="")
    nb.add_argument("--surname-skel", default="")
    nb.add_argument("--service", required=True)
    nb.add_argument("--run-id", required=True)
    nb.add_argument("--scope", default="")
    nb.add_argument(
        "--evidence-level",
        choices=["full_read", "sheet_triage", "unreadable", "unread"],
        default="",
        help="Evidence depth for this negative band (use full_read for page-by-page exhaustion)",
    )
    nb.add_argument("--json", action="store_true")

    cl = sub.add_parser("clue", help="Broadcast a discovery clue across services")
    cl.add_argument("--person-id", required=True)
    cl.add_argument("--summary", required=True)
    cl.add_argument("--service", required=True)
    cl.add_argument("--run-id", required=True)
    cl.add_argument("--artifact-sha256", default="")
    cl.add_argument("--json", action="store_true")

    ck = sub.add_parser("check", help="Check whether a work unit or person has an active lease or negative band")
    ck.add_argument("--archival-id", default="")
    ck.add_argument("--band", default="")
    ck.add_argument("--surname-skel", default="")
    ck.add_argument("--person-id", default="")
    ck.add_argument("--service", default="")
    ck.add_argument("--run-id", default="")
    ck.add_argument("--json", action="store_true")

    st = sub.add_parser("status", aliases=["list", "leases"], help="Show live CRDT blackboard summary")
    st.add_argument("--json", action="store_true")

    op = sub.add_parser("occ-plan", help="Partition unintegrated proposed-delta.json bundles via OCC")
    op.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    root = args.root

    if args.command == "lease":
        res = lease_unit(
            archival_id=args.archival_id,
            band=args.band,
            surname_skel=args.surname_skel,
            person_id=args.person_id,
            service=args.service,
            run_id=args.run_id,
            ttl_minutes=args.ttl_minutes,
            root=root,
        )
        print(json.dumps(res, indent=2) if args.json else f"Lease [{res['reason']}] unit={res['unit_id']} generation={res.get('lease', {}).get('generation', '')}")
        return 0 if res["granted"] else 2

    if args.command == "release":
        res = release_unit(
            unit_id=args.unit_id,
            service=args.service,
            run_id=args.run_id,
            band=args.band,
            surname_skel=args.surname_skel,
            force=args.force,
            root=root,
            generation=args.generation,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            reason_bit = f" reason={res['reason']}" if not res["released"] and res.get("reason") else ""
            print(f"Released={res['released']} unit={res['unit_id']}{reason_bit}")
        return 0 if res["released"] else 2

    if args.command == "negative":
        res = record_negative_band(
            archival_id=args.archival_id,
            band=args.band,
            surname_skel=args.surname_skel,
            service=args.service,
            run_id=args.run_id,
            scope=args.scope,
            evidence_level=args.evidence_level,
            root=root,
        )
        print(json.dumps(res, indent=2) if args.json else f"Recorded negative band unit={res['unit_id']}")
        return 0

    if args.command == "clue":
        res = record_clue(
            person_id=args.person_id,
            summary=args.summary,
            service=args.service,
            run_id=args.run_id,
            artifact_sha256=args.artifact_sha256,
            root=root,
        )
        print(json.dumps(res, indent=2) if args.json else f"Recorded clue {res['clue_id']} for {res['person_id']}")
        return 0

    if args.command == "check":
        res = check_collision(
            archival_id=args.archival_id,
            band=args.band,
            surname_skel=args.surname_skel,
            person_id=args.person_id,
            service=args.service,
            run_id=args.run_id,
            root=root,
        )
        print(json.dumps(res, indent=2) if args.json else f"Collision={res['collision']} ({res['reason']})")
        return 2 if res["collision"] else 0

    if args.command == "occ-plan":
        res = build_live_occ_plan(root)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"OCC Delta Plan: scanned={res['deltas_scanned']}, active_pending={res['active_pending_deltas']}, "
                f"already_merged_phantoms={res['already_merged_phantom_count']}, "
                f"conflict_free_singletons={res['conflict_free_singleton_count']}, "
                f"conflict_clusters={res['overlapping_cluster_count']}"
            )
            if res["conflict_free_singletons"]:
                print("  Fast-merge singletons: " + ", ".join(res["conflict_free_singletons"][:10]))
        return 0

    state = load_state(root)
    active = state.active_leases()
    summary = {
        "common_dir": str(git_common_dir(root)),
        "version_epoch": state.version_epoch,
        "active_leases": len(active),
        "total_leases_recorded": len(state.leases),
        "negative_bands": len(state.negative_bands),
        "clues": len(state.clues),
        "active_leased_persons": sorted(state.active_leased_persons()),
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"Blackboard ({summary['common_dir']}): active_leases={summary['active_leases']}, "
            f"negative_bands={summary['negative_bands']}, clues={summary['clues']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
