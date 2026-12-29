"""Live worker/thread registry, OS process fusion, and person-to-family-line resolution.

Strictly archive-agnostic (config-driven via `archive.config.json` and run summaries) and
strictly read-only during status polling (`collect_live_fleet` never writes to disk).
"""

from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any
from uuid import uuid4

from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
from genealogy_harness.engine import ops_status_viz, session_guard
from genealogy_harness.filelock import exclusive_lock as _exclusive_lock

WORKERS_REL = Path(".cache") / "ops-workers.json"
MAX_RECENT_FINISHED = 24
DEFAULT_WORKER_TTL_MINUTES = 90.0

_ETIME_RE = re.compile(r"^(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)$")
_MODEL_FLAG_RE = re.compile(r"(?:--model|-m)\s+([^\s]+)")
_PERSON_FLAG_RE = re.compile(r"--persons?\s+([A-Za-z0-9_,-]+)")
_VERIFY_DIR_RE = re.compile(r"--verify-dir\s+([^\s]+)")
_RUN_ID_FLAG_RE = re.compile(r"--run-id\s+([^\s]+)")
_SLUG_PROV_PATTERNS = (
    ("claude", re.compile(r"(?:^|[-_])(claude|cl-\d+|opus|sonnet|haiku)(?:[-_]|$)", re.I)),
    ("codex", re.compile(r"(?:^|[-_])(codex|cx-\d+|sol|terra)(?:[-_]|$)", re.I)),
    ("gemini", re.compile(r"(?:^|[-_])(gemini|gem)(?:[-_]|$)", re.I)),
    ("antigravity", re.compile(r"(?:^|[-_])(archion|fs|familysearch|ancestry|newspapers|eastview|mat|matricula|agy|browser)(?:[-_]|$)", re.I)),
)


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


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _parse_etime_minutes(raw: str) -> float | None:
    m = _ETIME_RE.match((raw or "").strip())
    if not m:
        return None
    days = int(m.group(1) or 0)
    hrs = int(m.group(2) or 0)
    mins = int(m.group(3) or 0)
    secs = int(m.group(4) or 0)
    return round(days * 1440.0 + hrs * 60.0 + mins + secs / 60.0, 1)


def workers_path(archive_root: Path | None = None) -> Path:
    root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
    return root / WORKERS_REL


def read_workers_readonly(archive_root: Path | None = None) -> dict[str, Any]:
    """Read `.cache/ops-workers.json` strictly read-only."""
    data = _read_json_safe(workers_path(archive_root))
    if not data:
        return {"schema_version": 1, "workers": {}, "recent_finished": []}
    return {
        "schema_version": int(data.get("schema_version") or 1),
        "workers": dict(data.get("workers") or {}) if isinstance(data.get("workers"), dict) else {},
        "recent_finished": list(data.get("recent_finished") or []) if isinstance(data.get("recent_finished"), list) else [],
    }


def _save_workers_locked(wfile: Path, state: dict[str, Any]) -> None:
    tmp = wfile.parent / f".{wfile.name}.{uuid4().hex}.tmp"
    try:
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, wfile)
    finally:
        tmp.unlink(missing_ok=True)


def _prune_workers_state(state: dict[str, Any], now_dt: datetime) -> None:
    workers = state.get("workers") or {}
    recent = list(state.get("recent_finished") or [])
    stale_ids: list[str] = []
    for wid, rec in workers.items():
        if not isinstance(rec, dict):
            stale_ids.append(wid)
            continue
        exp = _parse_iso(rec.get("expires_utc"))
        pid = rec.get("pid")
        pid_dead = isinstance(pid, int) and pid > 0 and not session_guard._pid_is_alive(pid)
        if rec.get("status") != "running" or (exp is not None and exp <= now_dt) or pid_dead:
            stale_ids.append(wid)
            finished = dict(rec)
            if finished.get("status") == "running":
                finished["status"] = "exited" if pid_dead else "expired"
            finished.setdefault("finished_utc", now_dt.isoformat(timespec="seconds"))
            recent.insert(0, finished)
    for wid in stale_ids:
        workers.pop(wid, None)
    # Deduplicate and cap recent_finished
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for item in recent:
        if not isinstance(item, dict):
            continue
        key = f"{item.get('worker_id')}|{item.get('finished_utc')}"
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
        if len(deduped) >= MAX_RECENT_FINISHED:
            break
    state["workers"] = workers
    state["recent_finished"] = deduped


def register_worker(
    worker_id: str,
    *,
    archive_root: Path | None = None,
    provider: str = "unknown",
    model: str = "",
    role: str = "",
    plane: int | None = None,
    task: str = "",
    person_id: str = "",
    person_name: str = "",
    line_id: str = "",
    line_label: str = "",
    kinship: str = "",
    portal: str = "",
    run_id: str = "",
    pid: int | None = None,
    ttl_minutes: float = DEFAULT_WORKER_TTL_MINUTES,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically register a live research worker thread in `.cache/ops-workers.json`."""
    wid = str(worker_id or "").strip()
    if not wid:
        raise ValueError("worker_id must be non-empty")
    root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
    wfile = workers_path(root)
    wfile.parent.mkdir(parents=True, exist_ok=True)
    lock_file = wfile.parent / ".ops-workers.lock"
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat(timespec="seconds")
    exp_iso = (now_dt + timedelta(minutes=max(1.0, float(ttl_minutes)))).isoformat(timespec="seconds")
    norm_prov = ops_status_viz.normalize_service(provider)
    eff_plane = plane
    if eff_plane is None:
        if portal or role == "browser":
            eff_plane = 1
        elif role in {"verifier", "integrator"}:
            eff_plane = 4
        else:
            eff_plane = 2

    rec: dict[str, Any] = {
        "worker_id": wid,
        "provider": norm_prov,
        "model": str(model or "").strip(),
        "role": str(role or "").strip(),
        "plane": int(eff_plane),
        "status": "running",
        "task": str(task or "").strip(),
        "person_id": str(person_id or "").strip(),
        "person_name": str(person_name or "").strip(),
        "line_id": str(line_id or "").strip(),
        "line_label": str(line_label or "").strip(),
        "kinship": str(kinship or "").strip(),
        "portal": str(portal or "").strip(),
        "run_id": str(run_id or "").strip(),
        "pid": int(pid) if isinstance(pid, int) and pid > 0 else None,
        "started_utc": now_iso,
        "updated_utc": now_iso,
        "expires_utc": exp_iso,
    }
    with _exclusive_lock(lock_file):
        state = read_workers_readonly(root)
        _prune_workers_state(state, now_dt)
        state["workers"][wid] = rec
        _save_workers_locked(wfile, state)
    return rec


def update_worker(
    worker_id: str,
    *,
    archive_root: Path | None = None,
    task: str | None = None,
    status: str | None = None,
    person_id: str | None = None,
    portal: str | None = None,
    ttl_minutes: float | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Update an existing live worker entry (no-op if unknown)."""
    wid = str(worker_id or "").strip()
    if not wid:
        return None
    root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
    wfile = workers_path(root)
    if not wfile.parent.exists():
        wfile.parent.mkdir(parents=True, exist_ok=True)
    lock_file = wfile.parent / ".ops-workers.lock"
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat(timespec="seconds")
    with _exclusive_lock(lock_file):
        state = read_workers_readonly(root)
        rec = state["workers"].get(wid)
        if not isinstance(rec, dict):
            return None
        if task is not None:
            rec["task"] = str(task).strip()
        if status is not None:
            rec["status"] = str(status).strip()
        if person_id is not None:
            rec["person_id"] = str(person_id).strip()
        if portal is not None:
            rec["portal"] = str(portal).strip()
        rec["updated_utc"] = now_iso
        if ttl_minutes is not None:
            rec["expires_utc"] = (now_dt + timedelta(minutes=max(1.0, float(ttl_minutes)))).isoformat(timespec="seconds")
        _save_workers_locked(wfile, state)
        return dict(rec)


def finish_worker(
    worker_id: str,
    *,
    archive_root: Path | None = None,
    status: str = "done",
    summary: str = "",
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Move a worker from active to `recent_finished` atomically."""
    wid = str(worker_id or "").strip()
    if not wid:
        return None
    root = Path(archive_root).resolve() if archive_root is not None else _resolve_archive_root()
    wfile = workers_path(root)
    wfile.parent.mkdir(parents=True, exist_ok=True)
    lock_file = wfile.parent / ".ops-workers.lock"
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.isoformat(timespec="seconds")
    with _exclusive_lock(lock_file):
        state = read_workers_readonly(root)
        rec = state["workers"].pop(wid, None)
        if not isinstance(rec, dict):
            _prune_workers_state(state, now_dt)
            _save_workers_locked(wfile, state)
            return None
        rec["status"] = str(status or "done").strip()
        rec["finished_utc"] = now_iso
        rec["updated_utc"] = now_iso
        if summary:
            rec["summary"] = str(summary).strip()[:220]
        state["recent_finished"].insert(0, rec)
        _prune_workers_state(state, now_dt)
        _save_workers_locked(wfile, state)
        return dict(rec)


def try_register_worker(worker_id: str, **kwargs: Any) -> dict[str, Any] | None:
    try:
        return register_worker(worker_id, **kwargs)
    except Exception:
        return None


def try_update_worker(worker_id: str, **kwargs: Any) -> dict[str, Any] | None:
    try:
        return update_worker(worker_id, **kwargs)
    except Exception:
        return None


def try_finish_worker(worker_id: str, **kwargs: Any) -> dict[str, Any] | None:
    try:
        return finish_worker(worker_id, **kwargs)
    except Exception:
        return None


class PersonLineResolver:
    """Fast mtime-cached lookup from `person_id` -> human name, family line, perspective, and kinship."""

    def __init__(self, archive_root: Path) -> None:
        self.archive_root = archive_root
        self._sig: tuple[Any, ...] | None = None
        self._by_id: dict[str, dict[str, str]] = {}
        self._by_lower: dict[str, dict[str, str]] = {}

    def _current_sig(self) -> tuple[Any, ...]:
        tree_p = self.archive_root / "family/tree.json"
        cfg_p = self.archive_root / "archive.config.json"
        sum_sig = ops_status_viz._dir_sig(self.archive_root / ".cache/run-summaries", ".json")
        return (_file_sig(tree_p), _file_sig(cfg_p), sum_sig)

    def _rebuild(self, arch_cfg: dict[str, Any]) -> None:
        tree_data = _read_json_safe(self.archive_root / "family/tree.json") or {}
        people_raw = tree_data.get("people") if isinstance(tree_data.get("people"), list) else []
        rels_raw = tree_data.get("relationships") if isinstance(tree_data.get("relationships"), list) else []

        names: dict[str, str] = {}
        for p in people_raw:
            if isinstance(p, dict) and p.get("id"):
                names[str(p["id"])] = str(p.get("name") or p["id"])

        parents_of: dict[str, list[str]] = {}
        for r in rels_raw:
            if not isinstance(r, dict):
                continue
            if r.get("type") not in {"parent", "adoptive_parent", "legal_parent", "step_parent", None}:
                continue
            ch = str(r.get("child") or "").strip()
            pa = str(r.get("parent") or "").strip()
            if ch and pa:
                parents_of.setdefault(ch, []).append(pa)

        # Gather perspective labels from config
        persp_labels: dict[str, str] = {}
        for p in arch_cfg.get("perspectives") or []:
            if isinstance(p, dict) and p.get("id"):
                persp_labels[str(p["id"])] = str(p.get("label") or p["id"])

        # Seed roots from latest run summary's bio_ggps + inlaw_lines, plus archive.config.json
        # Priority order: biological GGP lines first, then adoptive/legal anchors, then priority secondary lines
        seeds: list[tuple[str, dict[str, str]]] = []
        sum_dir = self.archive_root / ".cache/run-summaries"
        latest_cur: dict[str, Any] = {}
        if sum_dir.is_dir():
            cand = sorted(sum_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            if cand:
                sdata = _read_json_safe(cand[0]) or {}
                latest_cur = sdata.get("current") or {}

        for g in latest_cur.get("bio_ggps") or []:
            if isinstance(g, dict) and g.get("id"):
                sid = str(g.get("side") or "")
                seeds.append(
                    (
                        str(g["id"]),
                        {
                            "line_id": str(g["id"]),
                            "line_label": str(g.get("short_name") or g.get("name") or g["id"]),
                            "side": sid,
                            "side_label": persp_labels.get(sid, sid.capitalize() if sid else "Primary"),
                            "kinship": "biological",
                        },
                    )
                )

        for aid, info in (arch_cfg.get("anchor_labels") or {}).items():
            if isinstance(info, dict) and info.get("lineage") == "adoptive_legal":
                seeds.append(
                    (
                        str(aid),
                        {
                            "line_id": str(aid),
                            "line_label": names.get(str(aid), str(aid)),
                            "side": "",
                            "side_label": "Adoptive / Legal",
                            "kinship": "adoptive_legal",
                        },
                    )
                )

        for sr in arch_cfg.get("secondary_roots") or []:
            if isinstance(sr, dict) and sr.get("root_id"):
                seeds.append(
                    (
                        str(sr["root_id"]),
                        {
                            "line_id": str(sr.get("id") or sr["root_id"]),
                            "line_label": str(sr.get("name") or sr["root_id"]),
                            "side": "",
                            "side_label": str(sr.get("family_group_label") or sr.get("name") or "Priority line"),
                            "kinship": str(sr.get("lineage_type") or "step_family"),
                        },
                    )
                )

        line_of: dict[str, dict[str, str]] = {}
        for root_pid, meta in seeds:
            q: deque[str] = deque([root_pid])
            visited: set[str] = set()
            while q:
                cur = q.popleft()
                if cur in visited:
                    continue
                visited.add(cur)
                if cur not in line_of:
                    line_of[cur] = meta
                for pa in parents_of.get(cur, ()):
                    if pa not in visited:
                        q.append(pa)

        by_id: dict[str, dict[str, str]] = {}
        by_lower: dict[str, dict[str, str]] = {}
        all_pids = set(names.keys()) | set(line_of.keys())
        for pid in all_pids:
            meta = line_of.get(pid) or {}
            rec = {
                "person_id": pid,
                "person_name": names.get(pid, ""),
                "line_id": meta.get("line_id", ""),
                "line_label": meta.get("line_label", ""),
                "side": meta.get("side", ""),
                "side_label": meta.get("side_label", ""),
                "kinship": meta.get("kinship", ""),
            }
            by_id[pid] = rec
            by_lower[pid.lower()] = rec

        self._by_id = by_id
        self._by_lower = by_lower

    def ensure_fresh(self, arch_cfg: dict[str, Any]) -> None:
        sig = self._current_sig()
        if sig == self._sig and self._by_id:
            return
        self._rebuild(arch_cfg)
        self._sig = sig

    def resolve(self, person_id: str | None) -> dict[str, str]:
        pid = str(person_id or "").strip()
        if not pid:
            return {}
        hit = self._by_id.get(pid) or self._by_lower.get(pid.lower())
        return dict(hit) if hit else {}

    def extract_from_slug(self, slug: str | None) -> dict[str, str]:
        """Try to resolve a person_id embedded at the tail of a contribution/run slug."""
        s = str(slug or "").strip()
        if not s:
            return {}
        direct = self.resolve(s)
        if direct:
            return direct
        parts = [p for p in re.split(r"[-_/]", s) if p]
        for tail in reversed(parts[-3:]):
            if len(tail) >= 4:
                hit = self.resolve(tail)
                if hit:
                    return hit
        return {}


def scan_live_processes(archive_root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read-only `ps` scan returning `(worker_processes, support_daemons)`."""
    workers: list[dict[str, Any]] = []
    daemons: list[dict[str, Any]] = []
    # Keep isolated tempdir unit-test archives hermetic from live host processes
    root_str = str(archive_root.resolve())
    if root_str.startswith(("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/")):
        return workers, daemons
    try:
        out = subprocess.check_output(
            ["ps", "-eo", "pid=,ppid=,etime=,command="],
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).decode("utf-8", errors="replace")
    except Exception:
        return workers, daemons

    my_pid = os.getpid()
    root_name = archive_root.name.lower()
    raw_rows: list[tuple[int, int, float | None, str]] = []
    for raw in out.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
        except ValueError:
            continue
        if pid == my_pid:
            continue
        raw_rows.append((pid, ppid, _parse_etime_minutes(parts[2]), parts[3]))

    # Index parent orchestrator commands by PID so child `claude -p` / `codex exec` inherit exact task/target
    orch_by_pid: dict[int, dict[str, Any]] = {}
    for pid, _ppid, _etime, cmd in raw_rows:
        cmd_low = cmd.lower()
        if "claude_wave.py" in cmd_low or "codex_wave.py" in cmd_low:
            m_per = _PERSON_FLAG_RE.search(cmd)
            m_ver = _VERIFY_DIR_RE.search(cmd)
            is_v = bool(m_ver or "--visual-audit" in cmd_low or "--role verifier" in cmd_low)
            v_hint = Path(m_ver.group(1).split(",")[0]).name if m_ver else ""
            p_hint = m_per.group(1).split(",")[0] if m_per else ""
            orch_by_pid[pid] = {
                "is_verify": is_v,
                "verify_hint": v_hint,
                "person_hint": p_hint,
            }

    for pid, ppid, etime_min, cmd in raw_rows:
        cmd_low = cmd.lower()
        # Inspect ONLY the leading executable + initial flag prefix (never prompt text!)
        cmd_head = cmd.split("\n", 1)[0]
        cmd_tokens = cmd_head.split(None, 16)
        exe_tok = (cmd_tokens[0] if cmd_tokens else "").lower()
        exe_base = Path(exe_tok).name if exe_tok else ""
        prefix_str = " ".join(cmd_tokens[:12])
        prefix_low = prefix_str.lower()

        # Skip GUI Electron helper apps and wrapper shells by executable path ONLY
        if (
            "/applications/claude.app/" in exe_tok
            or "/applications/chatgpt.app/" in exe_tok
            or "helper.app/" in exe_tok
            or exe_base in {"sh", "bash", "zsh"} and len(cmd_tokens) >= 2 and re.match(r"^-[a-z]*c$", cmd_tokens[1].lower())
        ):
            continue

        # 1. Background support daemons (checked on leading command tokens, not prompt text)
        if exe_base.startswith("python") and "browser_shot_harvester.py" in prefix_low:
            m_run = _RUN_ID_FLAG_RE.search(prefix_str)
            daemons.append(
                {
                    "pid": pid,
                    "name": "Screenshot harvester",
                    "role": "daemon",
                    "elapsed_minutes": etime_min,
                    "detail": f"run {m_run.group(1)}" if m_run else "watching browser captures",
                }
            )
            continue
        if exe_base == "caffeinate":
            daemons.append(
                {
                    "pid": pid,
                    "name": "Sleep guard (caffeinate)",
                    "role": "daemon",
                    "elapsed_minutes": etime_min,
                    "detail": "preventing idle sleep on AC",
                }
            )
            continue

        # 2. Live research CLI workers (`claude -p`, `codex [global-flags] exec`, wave orchestrators)
        is_claude_cli = exe_base == "claude" and any(t in {"-p", "--print"} for t in cmd_tokens[1:12])
        is_codex_cli = (
            exe_base == "codex"
            or (exe_base in {"node", "nodejs"} and any(Path(t).name.lower() == "codex" or t.lower().endswith("/codex") for t in cmd_tokens[1:4]))
        ) and ("exec" in cmd_tokens[1:12])
        is_claude_wave = exe_base.startswith("python") and "claude_wave.py" in prefix_low
        is_codex_wave = exe_base.startswith("python") and "codex_wave.py" in prefix_low
        if not (is_claude_cli or is_codex_cli or is_claude_wave or is_codex_wave):
            continue

        parent_meta = orch_by_pid.get(ppid) or {}
        m_mod = _MODEL_FLAG_RE.search(prefix_str)
        model = m_mod.group(1) if m_mod else ""
        m_per = _PERSON_FLAG_RE.search(prefix_str)
        person_hint = (m_per.group(1).split(",")[0] if m_per else "") or str(parent_meta.get("person_hint") or "")
        m_ver = _VERIFY_DIR_RE.search(prefix_str)
        m_run = _RUN_ID_FLAG_RE.search(prefix_str)
        run_hint = m_run.group(1) if m_run else ""
        is_verify = bool(m_ver or "--visual-audit" in prefix_low or "--role verifier" in prefix_low or parent_meta.get("is_verify"))
        verify_hint = (Path(m_ver.group(1).split(",")[0]).name if m_ver else "") or str(parent_meta.get("verify_hint") or "")

        if is_claude_cli or is_claude_wave:
            prov = "claude"
            role = "verifier" if is_verify else ("orchestrator" if is_claude_wave else "workhorse")
            plane = 4 if is_verify else 2
            task = f"Blind verifying {verify_hint}" if verify_hint else (
                f"Researching {person_hint}" if person_hint else (
                    "Claude wave orchestrator" if is_claude_wave else "Claude CLI research worker"
                )
            )
        else:
            prov = "codex"
            role = "verifier" if is_verify else ("orchestrator" if is_codex_wave else "workhorse")
            plane = 4 if is_verify else 2
            task = f"Blind verifying {verify_hint}" if verify_hint else (
                f"Researching {person_hint}" if person_hint else (
                    "Codex wave orchestrator" if is_codex_wave else "Codex CLI research worker"
                )
            )

        workers.append(
            {
                "worker_id": f"proc-{prov}-{pid}",
                "provider": prov,
                "model": model,
                "role": role,
                "plane": plane,
                "status": "running",
                "task": task,
                "person_id": person_hint,
                "verify_dir": verify_hint,
                "run_id": run_hint,
                "portal": "",
                "pid": pid,
                "ppid": ppid,
                "elapsed_minutes": etime_min,
                "signal": "Live OS process",
                "is_orchestrator": is_claude_wave or is_codex_wave,
                "matches_root": root_name in cmd_low or not person_hint,
            }
        )

    # Collapse parent+child CLI worker pairs of the same provider (e.g. node codex wrapper + native codex child)
    worker_prov_by_pid = {w["pid"]: w["provider"] for w in workers if not w.get("is_orchestrator")}
    deduped_workers = [
        w for w in workers
        if w.get("is_orchestrator") or worker_prov_by_pid.get(w.get("ppid")) != w.get("provider")
    ]
    return deduped_workers, daemons


def _infer_provider_from_slug(slug: str) -> str:
    for prov, pat in _SLUG_PROV_PATTERNS:
        if pat.search(slug):
            return prov
    return "agent"


def collect_recent_contrib_activity(
    archive_root: Path,
    resolver: PersonLineResolver,
    *,
    active_run_id: str,
    now_ts: float,
    window_minutes: float = 35.0,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Inspect recently modified contribution folders to surface just-completed thread targets & lines."""
    croot = archive_root / "research/contributions"
    if not croot.is_dir():
        return []
    cutoff = now_ts - window_minutes * 60.0
    hits: list[tuple[float, Path]] = []
    try:
        for entry in os.scandir(croot):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                continue
            if mtime >= cutoff:
                hits.append((mtime, Path(entry.path)))
    except OSError:
        return []
    hits.sort(key=lambda x: x[0], reverse=True)
    out: list[dict[str, Any]] = []
    for mtime, cdir in hits[:limit]:
        slug = cdir.name
        prov = _infer_provider_from_slug(slug)
        resolved = resolver.extract_from_slug(slug)
        integrated = (cdir / ".integrated.json").is_file()
        second_path = cdir / "second-reading.md"
        has_second = second_path.is_file()
        delta_path = cdir / "proposed-delta.json"
        has_delta = delta_path.is_file() or (cdir / "delta.json").is_file()
        has_report = (cdir / "report.md").is_file()
        if integrated:
            stage = "integrated"
        elif has_second:
            stage = "verified"
            try:
                sec_txt = second_path.read_text(encoding="utf-8", errors="replace")
                m_disp = re.search(r"(?im)^(?:Integration\s+disposition|Disposition):[ \t]*(\S.*?)\s*$", sec_txt)
                disp = m_disp.group(1).strip().lower() if m_disp else ""
                if disp.startswith("revise") or disp.startswith("reject"):
                    stage = "revise"
                elif disp.startswith("qualif"):
                    stage = "qualified"
                elif delta_path.is_file():
                    from genealogy_harness.engine import integrity as _intg
                    delta_obj = json.loads(delta_path.read_text(encoding="utf-8"))
                    cur_sha = _intg.digest(delta_obj)
                    m_sha = re.search(r"(?im)^Proposal\s+SHA256:[ \t]*([0-9a-f]{64})\s*$", sec_txt)
                    if m_sha and m_sha.group(1).lower() != cur_sha.lower():
                        stage = "stale_review"
                    elif disp and not disp.startswith("verified"):
                        stage = "revise"
            except (OSError, ValueError):
                stage = "staged"
        elif has_delta:
            stage = "staged"
        elif has_report:
            stage = "writing"
        else:
            stage = "started"
        out.append(
            {
                "slug": slug,
                "provider": prov,
                "stage": stage,
                "age_minutes": round(max(0.0, (now_ts - mtime) / 60.0), 1),
                "person_id": resolved.get("person_id", ""),
                "person_name": resolved.get("person_name", ""),
                "line_id": resolved.get("line_id", ""),
                "line_label": resolved.get("line_label", ""),
                "side_label": resolved.get("side_label", ""),
                "kinship": resolved.get("kinship", ""),
                "belongs_to_active_run": bool(active_run_id and slug.lower().startswith(active_run_id.lower())),
            }
        )
    return out


def collect_live_fleet(
    archive_root: Path,
    *,
    now_dt: datetime,
    arch_cfg: dict[str, Any],
    portals_out: list[dict[str, Any]],
    active_leases_out: list[dict[str, Any]],
    active_run_id: str,
    resolver: PersonLineResolver,
    live_procs: tuple[list[dict[str, Any]], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Fuse all 4 live signals into a single truthful, deduplicated running-threads payload."""
    now_ts = now_dt.timestamp()
    resolver.ensure_fresh(arch_cfg)

    def _enrich(rec: dict[str, Any]) -> dict[str, Any]:
        out = dict(rec)
        pid_key = out.get("person_id") or ""
        info = resolver.resolve(pid_key) if pid_key else {}
        if not info and out.get("verify_dir"):
            info = resolver.extract_from_slug(out.get("verify_dir"))
        if not info and out.get("worker_id"):
            info = resolver.extract_from_slug(out.get("worker_id"))
        if not info and out.get("task"):
            for tok in re.findall(r"[A-Za-z][A-Za-z0-9]{5,}", str(out["task"])):
                cand = resolver.resolve(tok)
                if cand:
                    info = cand
                    break
        if info:
            if not out.get("person_id"):
                out["person_id"] = info.get("person_id", "")
            if not out.get("person_name"):
                out["person_name"] = info.get("person_name", "")
            if not out.get("line_id"):
                out["line_id"] = info.get("line_id", "")
            if not out.get("line_label"):
                out["line_label"] = info.get("line_label", "")
            if not out.get("side_label"):
                out["side_label"] = info.get("side_label", "")
            if not out.get("kinship"):
                out["kinship"] = info.get("kinship", "")
        return out

    threads: list[dict[str, Any]] = []
    seen_pids: set[int] = set()
    seen_portals: set[str] = set()
    seen_lease_keys: set[tuple[str, str, str]] = set()

    # 1. Registered live workers (`.cache/ops-workers.json`, strictly read-only)
    reg_state = read_workers_readonly(archive_root)
    for wid, raw in (reg_state.get("workers") or {}).items():
        if not isinstance(raw, dict) or raw.get("status") != "running":
            continue
        exp = _parse_iso(raw.get("expires_utc"))
        if exp is not None and exp <= now_dt:
            continue
        pid = raw.get("pid")
        if isinstance(pid, int) and pid > 0:
            if not session_guard._pid_is_alive(pid):
                continue
            seen_pids.add(pid)
        st = _parse_iso(raw.get("started_utc"))
        elap = round(max(0.0, (now_dt - st).total_seconds()) / 60.0, 1) if st else None
        if raw.get("portal"):
            seen_portals.add(str(raw["portal"]).lower())
        threads.append(
            _enrich(
                {
                    "worker_id": wid,
                    "provider": ops_status_viz.normalize_service(raw.get("provider")),
                    "model": str(raw.get("model") or ""),
                    "role": str(raw.get("role") or "worker"),
                    "plane": int(raw.get("plane") or 2),
                    "task": str(raw.get("task") or "Running task"),
                    "person_id": str(raw.get("person_id") or ""),
                    "person_name": str(raw.get("person_name") or ""),
                    "line_id": str(raw.get("line_id") or ""),
                    "line_label": str(raw.get("line_label") or ""),
                    "kinship": str(raw.get("kinship") or ""),
                    "portal": str(raw.get("portal") or ""),
                    "run_id": str(raw.get("run_id") or ""),
                    "pid": pid,
                    "started_utc": raw.get("started_utc"),
                    "elapsed_minutes": elap,
                    "signal": "Registered worker" + (" · PID live" if pid else ""),
                }
            )
        )

    # 2. Active browser portal sessions not already represented by a registered worker
    for p in portals_out:
        sess = p.get("active_session")
        if not isinstance(sess, dict):
            continue
        orig = str(p.get("origin") or "").lower()
        lbl = str(p.get("label") or orig)
        if orig in seen_portals or lbl.lower() in seen_portals:
            continue
        seen_portals.add(orig)
        owner_tag = str(sess.get("owner") or "")
        planned = sess.get("planned_queries")
        exp_in = sess.get("expires_in_minutes")
        task_txt = f"{lbl} browser sweep"
        if planned:
            task_txt += f" ({planned} planned queries)"
        if owner_tag:
            task_txt += f" · {owner_tag}"
        threads.append(
            _enrich(
                {
                    "worker_id": f"portal-{orig}",
                    "provider": ops_status_viz.normalize_service(sess.get("service") or p.get("browser_owner")),
                    "model": "browser",
                    "role": "browser",
                    "plane": 1,
                    "task": task_txt,
                    "person_id": "",
                    "portal": lbl,
                    "run_id": owner_tag,
                    "pid": None,
                    "started_utc": sess.get("started_utc"),
                    "elapsed_minutes": sess.get("age_minutes"),
                    "expires_in_minutes": exp_in,
                    "planned_queries": planned,
                    "signal": "Portal lock",
                }
            )
        )

    # 3. Active blackboard leases not already covered (reconcile 1:1 with live portal locks
    # on matching canonical portal + run/owner, and skip orphaned stale prior-run browser leases)
    def _portal_tag_for_origin(orig_str: str) -> str:
        low = orig_str.lower().removeprefix("www.")
        if "archion" in low:
            return "ARCHION"
        if "matricula" in low:
            return "MAT"
        if "familysearch" in low:
            return "FS"
        if "ancestry" in low:
            return "ANC"
        if "reggiobova" in low:
            return "RB"
        if "eastview" in low:
            return "EV"
        if "newspapers" in low:
            return "NEWS"
        return ""

    def _absorb_tag_for_arch(arch_str: str) -> str:
        """Portal tag used only to pair a lease with its live lock (accepts `ancestry:unit` style ids)."""
        site_prefix = re.split(r"[:/]", arch_str, maxsplit=1)[0]
        return _portal_tag_for_arch(arch_str) or (_portal_tag_for_origin(site_prefix) if site_prefix != arch_str else "")

    def _portal_tag_for_arch(arch_str: str) -> str:
        low = arch_str.lower()
        pref = arch_str.split("-", 1)[0].upper() if arch_str else ""
        if pref in {"ARCHION", "MAT", "FS", "ANC", "RB", "EV"}:
            return pref
        if "reggiobova" in low:
            return "RB"
        if "eastview" in low:
            return "EV"
        return ""

    # Track live portal lock threads eligible for 1:1 absorption of a matching browser lease.
    unmatched_portal_locks: list[tuple[str, str, dict[str, Any]]] = []
    active_portal_prefixes: set[str] = set()
    for thr in threads:
        if thr.get("signal") == "Portal lock":
            ptag = _portal_tag_for_origin(str(thr.get("worker_id", "")).removeprefix("portal-") or str(thr.get("portal", "")))
            if ptag:
                active_portal_prefixes.add(ptag)
                unmatched_portal_locks.append((ptag, str(thr.get("run_id") or ""), thr))

    for l_row in active_leases_out:
        uid = str(l_row.get("unit_id") or "")
        l_key = (
            uid
            if uid
            else f"{l_row.get('service') or ''}|{l_row.get('person_id') or ''}|{l_row.get('archival_id') or ''}|{l_row.get('band') or ''}|{l_row.get('run_id') or ''}"
        )
        if l_key in seen_lease_keys:
            continue
        seen_lease_keys.add(l_key)
        svc = ops_status_viz.normalize_service(l_row.get("service"))
        arch = str(l_row.get("archival_id") or "")
        band = str(l_row.get("band") or "")
        lease_run = str(l_row.get("run_id") or "")
        age_m = l_row.get("age_minutes")
        # If an antigravity browser lease belongs to an earlier completed run (or has no live portal
        # lock after >30m), treat it as stale/orphaned so live fleet counts stay truthful.
        if svc == "antigravity":
            arch_tag = _portal_tag_for_arch(arch)
            if (
                active_run_id
                and lease_run
                and lease_run.startswith("v2-run")
                and not lease_run.startswith(active_run_id)
            ):
                continue
            if arch_tag in {"ARCHION", "MAT", "FS", "ANC", "RB", "EV"} and arch_tag not in active_portal_prefixes:
                if isinstance(age_m, (int, float)) and age_m > 30.0:
                    continue
            # Absorb at most one matching browser lease into its live portal lock when both
            # canonical portal AND run/owner identity match (never collapsing two distinct runs).
            absorbed = False
            absorb_tag = _absorb_tag_for_arch(arch)
            if absorb_tag:
                for idx_lock, (ptag, lock_owner, lock_thr) in enumerate(unmatched_portal_locks):
                    if ptag == absorb_tag and (
                        not lease_run
                        or not lock_owner
                        or lease_run in lock_owner
                        or lock_owner in lease_run
                    ):
                        task_parts = [x for x in (arch, band) if x]
                        if task_parts:
                            lock_thr["task"] = f"{lock_thr['task']} · {' · '.join(task_parts)}"
                        lock_thr["signal"] = "Portal lock · Blackboard lease"
                        # Carry the lease's subject over so the single merged row still names person and line.
                        lock_thr["unit"] = arch
                        lock_thr["person_id"] = str(l_row.get("person_id") or "")
                        lock_thr.update(_enrich(lock_thr))
                        unmatched_portal_locks.pop(idx_lock)
                        absorbed = True
                        break
            if absorbed:
                continue
        task_parts = [x for x in (arch, band) if x]
        threads.append(
            _enrich(
                {
                    "worker_id": f"lease-{svc}-{l_row.get('person_id') or arch or uid or 'u'}",
                    "provider": svc,
                    "model": "",
                    "role": "browser" if svc == "antigravity" else "worker",
                    "plane": 1 if svc == "antigravity" else 2,
                    "task": " · ".join(task_parts) if task_parts else "Assigned archival unit",
                    "person_id": str(l_row.get("person_id") or ""),
                    "portal": "",
                    "unit": arch,
                    "run_id": lease_run,
                    "pid": None,
                    "started_utc": l_row.get("leased_utc"),
                    "elapsed_minutes": age_m,
                    "expires_in_minutes": l_row.get("expires_in_minutes"),
                    "signal": "Blackboard lease",
                }
            )
        )

    # 4. Unregistered live OS CLI processes (reconcile against matching-provider leases lacking a PID)
    proc_workers, daemons = live_procs if live_procs is not None else scan_live_processes(archive_root)
    # If concrete child claude/codex CLI procs exist, omit wrapper wave orchestrators from the worker count
    has_child_cli = any(not w.get("is_orchestrator") for w in proc_workers)
    for pw in proc_workers:
        pid = pw.get("pid")
        if isinstance(pid, int) and pid in seen_pids:
            continue
        if pw.get("is_orchestrator") and has_child_cli:
            daemons.append(
                {
                    "pid": pid,
                    "name": pw["task"],
                    "role": "orchestrator",
                    "elapsed_minutes": pw.get("elapsed_minutes"),
                    "detail": f"dispatching {pw['provider']} workers",
                }
            )
            continue
        # Reconcile generic CLI worker processes with an unlinked blackboard lease for the same
        # provider so one active worker is never double-counted as both a lease and a raw process.
        pw_prov = ops_status_viz.normalize_service(pw.get("provider"))
        pw_run = str(pw.get("run_id") or "")
        pw_task = str(pw.get("task") or "")
        if pw_task in {"Claude CLI research worker", "Codex CLI research worker"} or pw_run:
            matched_lease = None
            if pw_run:
                matched_lease = next(
                    (
                        t for t in threads
                        if t.get("signal") == "Blackboard lease"
                        and t.get("pid") is None
                        and t.get("provider") == pw_prov
                        and str(t.get("run_id") or "") == pw_run
                    ),
                    None,
                )
            if matched_lease is None and pw_task in {"Claude CLI research worker", "Codex CLI research worker"}:
                matched_lease = next(
                    (
                        t for t in threads
                        if t.get("signal") == "Blackboard lease"
                        and t.get("pid") is None
                        and t.get("provider") == pw_prov
                    ),
                    None,
                )
            if matched_lease is not None:
                matched_lease["pid"] = pid
                if isinstance(pid, int):
                    seen_pids.add(pid)
                matched_lease["signal"] = "Blackboard lease · PID live"
                if pw.get("model") and not matched_lease.get("model"):
                    matched_lease["model"] = pw["model"]
                continue
        threads.append(_enrich(pw))

    # Sort threads: Plane 1 first, then Plane 2, then Plane 4, newest/active first
    threads.sort(key=lambda t: (int(t.get("plane") or 9), t.get("elapsed_minutes") if t.get("elapsed_minutes") is not None else 9999))

    # Recently finished (last 35 min) from both registry and recent contribution folders
    recent_finished: list[dict[str, Any]] = []
    cutoff_recent = now_dt - timedelta(minutes=35)
    for item in reg_state.get("recent_finished") or []:
        if not isinstance(item, dict):
            continue
        f_dt = _parse_iso(item.get("finished_utc"))
        if f_dt is not None and f_dt < cutoff_recent:
            continue
        age_m = round(max(0.0, (now_dt - f_dt).total_seconds()) / 60.0, 1) if f_dt else None
        recent_finished.append(
            _enrich(
                {
                    "id": str(item.get("worker_id") or ""),
                    "provider": ops_status_viz.normalize_service(item.get("provider")),
                    "model": str(item.get("model") or ""),
                    "role": str(item.get("role") or ""),
                    "stage": str(item.get("status") or "done"),
                    "task": str(item.get("summary") or item.get("task") or ""),
                    "person_id": str(item.get("person_id") or ""),
                    "age_minutes": age_m,
                }
            )
        )

    contrib_recent = collect_recent_contrib_activity(
        archive_root,
        resolver,
        active_run_id=active_run_id,
        now_ts=now_ts,
        window_minutes=35.0,
        limit=10,
    )
    seen_recent_slugs = {r.get("id") for r in recent_finished}
    for cr in contrib_recent:
        if cr["slug"] in seen_recent_slugs:
            continue
        recent_finished.append(
            {
                "id": cr["slug"],
                "provider": cr["provider"],
                "model": "",
                "role": "contrib",
                "stage": cr["stage"],
                "task": cr["slug"],
                "person_id": cr["person_id"],
                "person_name": cr["person_name"],
                "line_id": cr["line_id"],
                "line_label": cr["line_label"],
                "side_label": cr["side_label"],
                "kinship": cr["kinship"],
                "age_minutes": cr["age_minutes"],
            }
        )
    recent_finished.sort(key=lambda x: x.get("age_minutes") if x.get("age_minutes") is not None else 9999)

    by_provider = Counter(str(t.get("provider") or "unknown") for t in threads)
    by_plane = Counter(str(t.get("plane") or "2") for t in threads)
    active_lines: list[dict[str, str]] = []
    seen_lines: set[str] = set()
    for t in threads:
        lid = str(t.get("line_id") or "")
        if lid and lid not in seen_lines:
            seen_lines.add(lid)
            active_lines.append(
                {
                    "line_id": lid,
                    "line_label": str(t.get("line_label") or lid),
                    "kinship": str(t.get("kinship") or ""),
                }
            )

    # Deduplicate daemons by (name, detail)
    dedup_daemons: list[dict[str, Any]] = []
    seen_daemons: set[tuple[str, str]] = set()
    for d in daemons:
        dk = (str(d.get("name") or ""), str(d.get("detail") or ""))
        if dk not in seen_daemons:
            seen_daemons.add(dk)
            dedup_daemons.append(d)

    return {
        "running_count": len(threads),
        "by_provider": dict(by_provider),
        "by_plane": dict(by_plane),
        "active_lines": active_lines,
        "threads": threads,
        "recent_35m": recent_finished[:10],
        "daemons": dedup_daemons,
    }
