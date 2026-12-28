"""Coordinate research task ownership, claim hygiene and worktrees across linked Git checkouts."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from uuid import uuid4


from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
from genealogy_harness.filelock import exclusive_lock as _exclusive_lock
ROOT = _resolve_archive_root()
DEFAULT_STALE_MINUTES = 120
INTEGRATION_STALE_MINUTES = 30

CLOSED_CEILING_STATES = frozenset({"offline_wall", "historical_floor", "online_exhausted"})
ESTABLISHED_PARENT_STATUSES = frozenset({"verified", "documented", "strongly_supported"})
_STALE_RESOLVED_EXEMPT_WORKSTREAMS = frozenset({
    "dna", "portrait", "portraits", "historical_context", "publishing", "website",
})
_STALE_RESOLVED_EXEMPT_RE = re.compile(
    r"\b("
    r"dna|23andme|ancestrydna|gedmatch|ftdna|familytreedna|myheritage|living\s+dna|"
    r"centimorgan|chromosome|haplogroup|triangulat\w*|dna\s+match\w*|"
    r"portrait\w*|photographs?|photo[- ]bearing|yearbook\s+photo|face\s+crop|headshot|likeness|"
    r"ceramic\s+memorial|gravestone\s+photo|member\s+photo\w*|family\s+album|"
    r"exhibit\w*|biograph\w*|narrative|upgrade\w*\s+to\s+verified|second\s+reading"
    r")\b",
    re.I,
)
_CEILING_EXEMPT_WORKSTREAMS = frozenset({
    "dna", "portrait", "portraits", "historical_context", "publishing", "website",
})
_CEILING_EXEMPT_RE = re.compile(
    r"\b("
    r"dna|23andme|ancestrydna|gedmatch|ftdna|familytreedna|myheritage|living\s+dna|"
    r"centimorgan|chromosome|haplogroup|triangulat\w*|dna\s+match\w*|"
    r"portrait\w*|photographs?|photo[- ]bearing|yearbook\s+photo|face\s+crop|headshot|likeness|"
    r"ceramic\s+memorial|gravestone\s+photo|member\s+photo\w*|family\s+album|"
    r"reopen(?:ing)?\s+condition\s+(?:met|satisfied)|"
    r"human[- ]?unlock|custodian\s+repl(?:y|ied)|certificate\s+arrived|copy\s+arrived|"
    r"paid\s+archion|archion\s+pass|fhc\s+visit|onsite\s+(?:retrieval|visit)|user[- ]provided"
    r")\b",
    re.I,
)
_CEILING_DRIFT_SWEEP_RE = re.compile(
    r"\b("
    r"finding[- ]?aids?|archival\s+inventor(?:y|ies)|inventory\s+sweep|box\s+list|"
    r"catalog(?:ue)?\s+(?:sweep|search|listing|check|inventory)|shelfmark\w*|"
    r"newspapers?|press\s+(?:sweep|search|clipping)|gazette|gazzetta|bollettino|daily\s+press|"
    r"military[- ]?history|unit\s+history|war\s+diar(?:y|ies)|regiment\w*|battery|battalion|corps|"
    r"telegram\w*|bulletin\w*|questura|rubrica|repertorio|open[- ]?web\s+sweep|cli_open"
    r")\b",
    re.I,
)


def load_ceilings(root):
    """Load verified frontier ceilings keyed by person_id from project/frontier-ceilings.json."""
    path = Path(root) / "project/frontier-ceilings.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for entry in data.get("ceilings", []):
        if isinstance(entry, dict) and entry.get("person_id"):
            out[str(entry["person_id"])] = entry
    return out


def check_ceiling_guardrail(task, ceilings_by_pid, *, allow_closed_ceiling=False):
    """Block low-ROI sweeps against verified offline_wall/historical_floor/online_exhausted ceilings.

    Explicitly allows DNA, portrait, historical_context/publishing, human-unlock, and
    reopening-satisfied tasks while blocking finding-aid / newspaper / military-history
    or all-closed-person online sweeps until the ceiling's reopen_when condition is met.
    """
    if allow_closed_ceiling or not ceilings_by_pid:
        return None
    if task.get("reopening_satisfied") is True or str(task.get("ceiling_override") or "").strip():
        return None
    people = [str(pid) for pid in (task.get("people") or task.get("person_ids") or []) if pid]
    if not people:
        return None
    closed = [
        (pid, ceilings_by_pid[pid])
        for pid in people
        if pid in ceilings_by_pid and ceilings_by_pid[pid].get("state") in CLOSED_CEILING_STATES
    ]
    if not closed:
        return None

    workstream = str(task.get("workstream") or "").strip().lower()
    if workstream in _CEILING_EXEMPT_WORKSTREAMS:
        return None

    plan = task.get("work_plan") if isinstance(task.get("work_plan"), dict) else {}
    task_text = " ".join(
        str(part or "")
        for part in (
            task.get("title"),
            task.get("question"),
            task.get("next_action"),
            plan.get("target_record"),
            plan.get("scope"),
            plan.get("expected_value"),
        )
    )
    if _CEILING_EXEMPT_RE.search(task_text):
        return None

    drift_match = _CEILING_DRIFT_SWEEP_RE.search(task_text)
    all_closed = len(closed) == len(people)
    if not drift_match and not all_closed:
        return None

    closed_desc = ", ".join(f"{pid} ({entry.get('state')})" for pid, entry in closed)
    first_reopen = str(closed[0][1].get("reopen_when") or "").strip()
    reopen_hint = f" reopen_when: {first_reopen}" if first_reopen else ""
    kind_desc = (
        f"open-web/finding-aid/press/military sweep ('{drift_match.group(0)}')"
        if drift_match
        else "online sweep where all target people are closed"
    )
    return (
        f"Offline-ceiling guardrail: {kind_desc} targets verified closed-ceiling person(s) "
        f"[{closed_desc}] without a DNA/portrait/human-unlock exemption or satisfied reopening condition."
        f"{reopen_hint} Pass --allow-closed-ceiling or set reopening_satisfied=true/ceiling_override to override."
    )


def load_established_parent_counts(root):
    """Return `{child_id: distinct_established_parent_count}` from `family/tree.json`."""
    path = Path(root) / "family/tree.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    parents_by_child = {}
    for rel in data.get("relationships", []) or []:
        if not isinstance(rel, dict) or rel.get("type") != "parent":
            continue
        status = str(rel.get("status") or "").strip().lower()
        if status not in ESTABLISHED_PARENT_STATUSES:
            continue
        child = str(rel.get("child") or "").strip()
        parent = str(rel.get("parent") or "").strip()
        if child and parent:
            parents_by_child.setdefault(child, set()).add(parent)
    return {child: len(pars) for child, pars in parents_by_child.items()}


def check_stale_resolved_task(task, established_parent_counts, *, allow_resolved=False):
    """Reject stale ready parent-search tasks whose target people all have >=2 established parents.

    Exempts DNA, portrait, publishing/exhibit, biography, and explicit proof-upgrade tasks,
    as well as tasks with `allow_resolved_targets: true` or empty `people`.
    """
    if allow_resolved or not established_parent_counts:
        return None
    if task.get("allow_resolved_targets") is True:
        return None
    people = [str(pid) for pid in (task.get("people") or task.get("person_ids") or []) if pid]
    if not people:
        return None
    workstream = str(task.get("workstream") or "").strip().lower()
    if workstream in _STALE_RESOLVED_EXEMPT_WORKSTREAMS:
        return None
    plan = task.get("work_plan") if isinstance(task.get("work_plan"), dict) else {}
    task_text = " ".join(
        str(part or "")
        for part in (
            task.get("title"),
            task.get("question"),
            task.get("next_action"),
            plan.get("target_record"),
            plan.get("scope"),
            plan.get("expected_value"),
        )
    )
    if _STALE_RESOLVED_EXEMPT_RE.search(task_text):
        return None
    if all(established_parent_counts.get(pid, 0) >= 2 for pid in people):
        joined = ", ".join(people)
        return (
            f"Stale-resolved task guardrail: all target person(s) [{joined}] already have >=2 established "
            f"parents ({'/'.join(sorted(ESTABLISHED_PARENT_STATUSES))}) in family/tree.json. "
            "Mark this task done, update `people` to open frontier leaves, or set allow_resolved_targets=true "
            "(or pass --allow-resolved) if intentionally revisiting already-parented people."
        )
    return None


def queue_root(start=None):
    """Read task state from the primary checkout, including in linked worktrees."""
    base = Path(start) if start else ROOT
    listing = subprocess.check_output(
        ["git", "worktree", "list", "--porcelain", "-z"], cwd=base, text=True
    )
    first = next(part for part in listing.split("\0") if part.startswith("worktree "))
    primary = Path(first.removeprefix("worktree "))
    if not (primary / "project/tasks.json").is_file():
        raise ValueError(f"Primary task queue unavailable: {primary}")
    return primary


def load_active_tasks(root):
    return json.loads((Path(root) / "project/tasks.json").read_text())["tasks"]


def load_archived_tasks(root):
    archive = Path(root) / "project/tasks-archive.json"
    if not archive.is_file():
        return []
    return json.loads(archive.read_text())["tasks"]


def load_all_tasks(root):
    """Return (active_tasks, archived_tasks, combined_tasks) with duplicate-ID check."""
    active = load_active_tasks(root)
    archived = load_archived_tasks(root)
    combined = active + archived
    seen = set()
    duplicates = []
    for task in combined:
        tid = task["id"]
        if tid in seen:
            duplicates.append(tid)
        seen.add(tid)
    if duplicates:
        raise ValueError("Duplicate task IDs across active and archive: " + ", ".join(sorted(set(duplicates))))
    return active, archived, combined


def validate_dependencies(tasks):
    """Reject unknown prerequisites and cycles before dispatch or validation."""
    by_id = {task["id"]: task for task in tasks}
    active, finished = [], set()

    def visit(task_id):
        if task_id in active:
            cycle = active[active.index(task_id):] + [task_id]
            raise ValueError("Task dependency cycle: " + " -> ".join(cycle))
        if task_id in finished:
            return
        active.append(task_id)
        for dependency in by_id[task_id].get("depends_on", []):
            if dependency not in by_id:
                raise ValueError(f"Unknown dependency {dependency} for {task_id}")
            visit(dependency)
        active.pop()
        finished.add(task_id)

    for task_id in by_id:
        visit(task_id)


def validate_work_plan(task):
    if task["status"] in {"done", "closed"}:
        return None
    plan = task.get("work_plan", {})
    required = ("target_record", "expected_value", "scope", "effort_limit", "stop_when", "reopen_when")
    if not isinstance(plan, dict):
        return "Missing bounded work plan: expected an object"
    missing = [key for key in required if not isinstance(plan.get(key), str) or not plan[key].strip()]
    if missing:
        return "Missing bounded work plan: " + ", ".join(missing)
    return None


def eligibility_reason(
    task,
    by_id,
    *,
    ceilings_by_pid=None,
    allow_closed_ceiling=False,
    established_parent_counts=None,
    allow_resolved=False,
):
    if task["status"] != "ready":
        return f"Task is {task['status']}; only ready tasks can be claimed"
    pending = [dependency for dependency in task.get("depends_on", [])
               if by_id.get(dependency, {}).get("status") != "done"]
    if pending:
        return "Unfinished prerequisites: " + ", ".join(pending)
    plan_err = validate_work_plan(task)
    if plan_err:
        return plan_err
    ceiling_err = check_ceiling_guardrail(task, ceilings_by_pid, allow_closed_ceiling=allow_closed_ceiling)
    if ceiling_err:
        return ceiling_err
    return check_stale_resolved_task(task, established_parent_counts, allow_resolved=allow_resolved)


def claim_store(start=None):
    base = Path(start) if start else ROOT
    value = subprocess.check_output(
        ["git", "rev-parse", "--git-common-dir"], cwd=base, text=True
    ).strip()
    common = Path(value)
    if not common.is_absolute():
        common = base / common
    return common.resolve() / "agent-claims"


def read_claim(directory):
    try:
        return json.loads((directory / "claim.json").read_text())
    except FileNotFoundError:
        return {"task": directory.name, "state": "claim metadata pending"}


def write_claim(directory, record):
    temporary = directory / "claim.tmp"
    temporary.write_text(json.dumps(record, indent=2) + "\n")
    temporary.replace(directory / "claim.json")


@contextmanager
def claim_mutex(directory):
    """Serialize mutations and integrations against the same persistent lock inode."""
    with _exclusive_lock(directory.parent / f".{directory.name}.lock"):
        yield


def public_claim(record, health=None):
    info = {key: value for key, value in record.items() if key != "token"}
    if health is not None:
        info["health"] = health
    return info


def _windows_pid_is_alive(pid):
    import ctypes
    from ctypes import wintypes

    if pid > 0xFFFFFFFF:
        return False  # A Windows PID must fit in a DWORD.
    synchronize = 0x00100000
    wait_timeout = 0x00000102
    access_denied = 5

    win_dll = getattr(ctypes, "WinDLL")
    get_last_error = getattr(ctypes, "get_last_error")
    kernel = win_dll("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL

    handle = kernel.OpenProcess(synchronize, False, pid)
    if not handle:
        # Avoid reclaiming a possibly live worker's claim if access is denied.
        return get_last_error() == access_denied
    try:
        # A process handle becomes signaled on exit. Zero timeout never blocks.
        return kernel.WaitForSingleObject(handle, 0) == wait_timeout
    finally:
        kernel.CloseHandle(handle)


def pid_is_alive(pid):
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        if os.name == "nt":
            # On Windows, os.kill(pid, 0) terminates the process.
            return _windows_pid_is_alive(pid)
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (TypeError, ValueError, OverflowError, OSError):
        return False


SHELL_COMMAND_NAMES = frozenset({"sh", "bash", "zsh", "dash", "fish", "ksh", "tcsh", "csh"})


def process_command_name(pid):
    """Best-effort executable basename for a local PID (None when unknown)."""
    try:
        out = subprocess.run(
            ["ps", "-o", "comm=", "-p", str(int(pid))],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not out:
        return None
    return Path(out.splitlines()[0].strip()).name.lstrip("-") or None


def ephemeral_pid_problem(pid, *, allow_shell_pid=False, self_pid=None, parent_pid=None, command_name=None):
    """Explain why --pid would make the claim instantly stale, or return None.

    `--pid $$` inside a one-shot agent shell records the shell that is running this very
    command; it exits as soon as the command line finishes, so `claim_health` marks the
    claim stale and `tree_patch.py` then refuses to write. Reject that (and dead or
    self PIDs) up front instead of discovering it at integration time.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return f"--pid must be an integer (got {pid!r})."
    self_pid = os.getpid() if self_pid is None else self_pid
    parent_pid = os.getppid() if parent_pid is None else parent_pid
    if pid == self_pid:
        return (f"--pid {pid} is this short-lived claim command itself; the claim would be stale immediately. "
                "Omit --pid or pass the PID of the long-running worker.")
    if not pid_is_alive(pid):
        return f"--pid {pid} is not running on {socket.gethostname()}; the claim would be stale immediately."
    if pid == parent_pid and not allow_shell_pid:
        name = command_name if command_name is not None else process_command_name(pid)
        if name and name in SHELL_COMMAND_NAMES:
            return (
                f"--pid {pid} is the parent `{name}` shell of this command (typically `--pid $$` in a one-shot "
                "agent shell). That shell exits when the command line finishes, so the claim would turn stale "
                "and tree_patch.py would refuse to write. Omit --pid (TTL heartbeat still applies), pass a "
                "long-running worker PID, or add --allow-shell-pid for a genuinely persistent interactive shell."
            )
    return None


def claim_health(record, now=None, stale_minutes=None):
    """Evaluate whether a claim looks stale by heartbeat TTL or dead local PID."""
    now = now or datetime.now(timezone.utc)
    reasons = []
    stamp_text = record.get("heartbeat_utc") or record.get("created_utc")
    age_minutes = None
    ttl = stale_minutes if stale_minutes is not None else record.get("ttl_minutes", DEFAULT_STALE_MINUTES)
    if stamp_text:
        try:
            stamp = datetime.fromisoformat(stamp_text)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            age_minutes = round((now - stamp).total_seconds() / 60.0, 2)
            if ttl is not None and age_minutes > float(ttl):
                reasons.append(f"heartbeat age {age_minutes:.1f}m exceeds {ttl}m TTL")
        except ValueError:
            reasons.append("unparseable heartbeat timestamp")
    elif record.get("state") == "claim metadata pending":
        reasons.append("incomplete claim metadata")

    pid_alive = None
    if record.get("pid") is not None:
        host = record.get("hostname")
        if not host or host == socket.gethostname():
            pid_alive = pid_is_alive(record["pid"])
            if not pid_alive:
                reasons.append(f"recorded PID {record['pid']} is not running on {socket.gethostname()}")

    return {
        "stale": bool(reasons),
        "reasons": reasons,
        "age_minutes": age_minutes,
        "ttl_minutes": ttl,
        "pid_alive": pid_alive,
    }


def parse_worktrees(primary):
    """Parse `git worktree list --porcelain -z` into structured dicts."""
    raw = subprocess.check_output(
        ["git", "worktree", "list", "--porcelain", "-z"], cwd=primary, text=True
    )
    entries = []
    current = {}
    for token in raw.split("\0"):
        if token == "":
            if current:
                entries.append(current)
                current = {}
            continue
        if " " in token:
            key, val = token.split(" ", 1)
            current[key] = val
        else:
            current[token] = True
    if current:
        entries.append(current)
    return entries


def is_attached_symlink(worktree_path, rel_path, primary):
    """Return True only if rel_path inside worktree is a symlink pointing inside primary."""
    candidate = Path(worktree_path) / rel_path
    if not candidate.is_symlink():
        return False
    try:
        resolved = candidate.resolve(strict=False)
        resolved.relative_to(primary.resolve())
        return resolved.is_file() and not resolved.is_relative_to(primary / ".worktrees")
    except (OSError, RuntimeError, ValueError):
        return False


def dirty_entries(worktree_path):
    """Return list of dirty/untracked relative paths inside a worktree."""
    out = subprocess.check_output(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        cwd=worktree_path, text=True
    )
    entries = []
    tokens = out.split("\0")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if not entry:
            continue
        status = entry[:2]
        path = entry[3:]
        entries.append((status, path))
        if status[0] in ("R", "C") or status[1] in ("R", "C"):
            i += 1
    return entries


def git_paths(worktree, *args):
    out = subprocess.check_output(["git", *args, "-z"], cwd=worktree)
    return [os.fsdecode(path) for path in out.split(b"\0") if path]


def ignored_paths(worktree, *paths):
    cmd = ["ls-files", "--others", "--ignored", "--exclude-standard"]
    if not paths:
        return git_paths(worktree, *cmd)
    out = subprocess.check_output(["git", *cmd, "-z", "--", *paths], cwd=worktree)
    return [os.fsdecode(path) for path in out.split(b"\0") if path]


def base_includes_changes(primary, base, head, branch):
    if subprocess.run(
        ["git", "merge-base", "--is-ancestor", head, base], cwd=primary, capture_output=True
    ).returncode == 0:
        return "merged"
    if not branch or not branch.startswith("research/"):
        return None
    # Patches commonly copy contribution files without merging the worker commit.
    paths = git_paths(primary, "diff", "--name-only", "--no-renames", f"{base}...{head}")
    if not paths or subprocess.run(
        ["git", "--literal-pathspecs", "diff", "--quiet", base, head, "--", *paths],
        cwd=primary, capture_output=True,
    ).returncode == 0:
        return "committed changes present on base"
    return None


def scratch_bytecode(worktree, path):
    relative = Path(path)
    return (
        relative.suffix == ".pyc" and "__pycache__" in relative.parts
        and (worktree / relative).is_file() and not (worktree / relative).is_symlink()
    )


# Rebuildable caches. Download folders under .cache/ are deliberately absent:
# they can hold originals that were never acquired into documents/.
REBUILDABLE_CACHE_PREFIXES = (
    ".cache/visual_ledger/", ".cache/bin/", ".cache/corpus.db", ".cache/site-build.lock",
    ".cache/site_hash_cache.json",
)


def rebuildable_ignored(worktree, path, integration=False):
    """Ignored files a later build recreates: tool caches, and an integration's site build."""
    candidate = worktree / path
    if candidate.is_symlink() or not candidate.is_file():
        return False
    if path.startswith(REBUILDABLE_CACHE_PREFIXES):
        return True
    return integration and path.startswith("site/assets/")


def _same_bytes(left, right):
    try:
        if left.is_symlink() or right.is_symlink() or not left.is_file() or not right.is_file():
            return False
        if left.stat().st_size != right.stat().st_size:
            return False
        with left.open("rb") as a, right.open("rb") as b:
            return hashlib.file_digest(a, "sha256").digest() == hashlib.file_digest(b, "sha256").digest()
    except OSError:
        return False


def _matches_base_blob(primary, base, worktree, path):
    try:
        blob = subprocess.run(
            ["git", "show", f"{base}:{path}"], cwd=primary, capture_output=True, check=True
        ).stdout
        candidate = worktree / path
        return candidate.is_file() and not candidate.is_symlink() and candidate.read_bytes() == blob
    except (OSError, subprocess.CalledProcessError):
        return False


_RUN_BRANCH = re.compile(r"^research/(?P<slug>.+)-\d{8}t\d{6}z-[0-9a-f]{6,}$")


def branch_task_state(branch, task_states):
    """Map a claim branch (research/<task>-<stamp>-<hex>) to its task status.

    Returns "integration" for released integration checkouts, the task's status
    for task runs, and None when the branch is not claim-managed.
    """
    match = _RUN_BRANCH.match(branch or "")
    if not match:
        return None
    slug = match.group("slug")
    if slug == "integration":
        return "integration"
    return task_states.get(slug.upper())


REGENERATED_OUTPUTS = frozenset({
    "family/index.html", "family/explorer-template.html", "site/data.js",
    "site/assets-manifest.json", "project/NEXT.md", "project/WAITING.md",
})
SUPERSEDED_ART_PREFIX = "research/illustrations/evocations/people/"


def redundant_dirty_entries(worktree, primary, base, dirty, integration=False):
    """Return the dirty entries whose content already exists in the primary checkout.

    An entry is redundant when it is byte-identical to the same path in the primary
    checkout or to the base branch blob, or when it deletes a tracked file that the
    base still holds. Ignore rules alone never make an entry redundant, because
    ignored paths include private originals under documents/.
    Two derived classes also count: AI evocation drafts whose path the primary
    checkout already holds (a newer render), and, for released integration
    checkouts only, outputs that refresh.py regenerates from canonical data.
    """
    redundant = []
    for status, path in dirty:
        if "D" in status and not (worktree / path).exists():
            redundant.append((status, path))
        elif integration and path in REGENERATED_OUTPUTS:
            redundant.append((status, path))
        elif path.startswith(SUPERSEDED_ART_PREFIX) and (primary / path).is_file():
            redundant.append((status, path))
        elif _same_bytes(worktree / path, primary / path) or _matches_base_blob(primary, base, worktree, path):
            redundant.append((status, path))
    return redundant


def verified_duplicate(path, owner_path, digest, checked_primary):
    if not digest or path.resolve() != path or owner_path.resolve() != owner_path:
        return 0
    try:
        with path.open("rb") as stream, owner_path.open("rb") as owner_stream:
            before = os.fstat(stream.fileno())
            owner = os.fstat(owner_stream.fileno())
            if before.st_size != owner.st_size:
                return 0
            owner_key = (owner_path, owner.st_dev, owner.st_ino, owner.st_size, owner.st_mtime_ns)
            if owner_key not in checked_primary:
                checked_primary[owner_key] = hashlib.file_digest(owner_stream, "sha256").hexdigest()
            if checked_primary[owner_key] != digest:
                return 0
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                return 0
            after = path.stat()
            owner_after = owner_path.stat()
            if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_ino, after.st_size, after.st_mtime_ns
            ) or (owner.st_ino, owner.st_size, owner.st_mtime_ns) != (
                owner_after.st_ino, owner_after.st_size, owner_after.st_mtime_ns
            ):
                return 0
        return before.st_size
    except (FileNotFoundError, IsADirectoryError):
        return 0


def trim_generated_assets(worktree, primary, checked_primary, apply):
    """Remove only manifest-matching ignored build output also present in primary."""
    site = worktree / "site"
    assets = site / "assets"
    if not assets.is_dir() or assets.resolve() != assets:
        return {"asset_count": 0, "asset_bytes": 0}
    try:
        manifest = json.loads((site / "assets-manifest.json").read_text())
    except (OSError, ValueError):
        return {"asset_count": 0, "asset_bytes": 0}

    hashes = {}
    for key in ("assets", "derivatives", "collection", "audio", "portraits", "evocations"):
        for row in manifest.get(key, []):
            for field, digest_field in (("asset", "sha256"), ("thumb", "thumb_sha256"), ("face", "face_sha256")):
                if row.get(field) and row.get(digest_field):
                    hashes[f"site/{row[field]}"] = row[digest_field]

    count = size = 0
    for relative in ignored_paths(worktree, "site/assets/"):
        path = worktree / relative
        duplicate_size = verified_duplicate(path, primary / relative, hashes.get(relative), checked_primary)
        if not duplicate_size:
            continue
        if apply:
            path.unlink(missing_ok=True)
        count += 1
        size += duplicate_size
    return {"asset_count": count, "asset_bytes": size}


def owner_evidence_hashes(primary):
    try:
        manifest = json.loads((primary / "project/private-evidence-manifest.json").read_text())
    except (OSError, ValueError):
        return {}
    return {
        row["path"]: row["sha256"]
        for row in manifest.get("files", [])
        if row.get("path") and row.get("sha256")
    }


def claimed_checkouts(primary, store):
    paths = set()
    branches = set()
    if store.is_dir():
        for directory in store.iterdir():
            if not directory.is_dir():
                continue
            claim = read_claim(directory)
            if claim.get("worktree"):
                paths.add((primary / claim["worktree"]).resolve())
            if claim.get("branch"):
                branches.add(claim["branch"])
    return paths, branches


def worktree_blocker(worktree, branch, entry, primary, worktrees_root, claimed, include_external):
    if worktree in {ROOT.resolve(), Path.cwd().resolve()} or Path.cwd().resolve().is_relative_to(worktree):
        return "current checkout"
    if not worktree.is_relative_to(worktrees_root) and not include_external:
        return "outside .worktrees/ (pass --include-external to consider)"
    paths, branches = claimed
    if worktree in paths or branch in branches:
        return "active claim"
    if "locked" in entry:
        return "locked worktree"
    return None


def prune_worktrees(primary, store, base="main", apply=False,
                    include_attached_symlinks=False, include_external=False,
                    trim_assets=False, released_worktree=None):
    """Remove clean, integrated checkouts and optionally reclaim generated site output."""
    primary = primary.resolve()
    worktrees_root = primary / ".worktrees"
    claimed = claimed_checkouts(primary, store)
    entries = parse_worktrees(primary)
    prunable, kept, removed, trimmed, errors = [], [], [], [], []
    checked_primary = {}
    evidence_hashes = owner_evidence_hashes(primary)
    try:
        task_states = {t["id"]: t.get("status") for t in load_all_tasks(primary)[2]}
    except (OSError, ValueError, KeyError):
        task_states = {}

    for entry in entries[1:]:
        worktree = Path(entry["worktree"]).resolve()
        branch = entry.get("branch", "").removeprefix("refs/heads/") or None
        item = {"worktree": str(worktree), "branch": branch}
        reason = worktree_blocker(
            worktree, branch, entry, primary, worktrees_root, claimed, include_external
        )
        if reason:
            kept.append(dict(item, reason=reason))
            continue

        try:
            if not worktree.is_dir():
                if not branch or "prunable" not in entry:
                    kept.append(dict(item, reason="missing checkout with no safe branch registration"))
                    continue
                prunable.append(dict(item, reason="missing directory", force=False, missing=True))
                if apply:
                    subprocess.run(
                        ["git", "worktree", "remove", str(worktree)],
                        cwd=primary, check=True, capture_output=True, text=True,
                    )
                    removed.append(str(worktree))
                continue

            # A released research or integration checkout can contain unique evidence
            # or notes. Shed its verified build outputs even if the checkout must stay.
            if (
                worktree.is_relative_to(worktrees_root) and branch and branch.startswith("research/")
                and (trim_assets or worktree == released_worktree)
            ):
                assets = trim_generated_assets(worktree, primary, checked_primary, apply)
                if assets["asset_count"]:
                    trimmed.append(dict(item, **assets))

            integrated = base_includes_changes(primary, base, entry["HEAD"], branch)
            branch_retained = False
            if not integrated:
                # Removing a checkout never deletes its branch, so committed work stays
                # reachable. Still, a released task may have left a validated delta in
                # its checkout for a later integrator, so only free the checkout when the
                # run's task is done (or it is a released integration checkout).
                if branch_task_state(branch, task_states) not in {"done", "integration"}:
                    kept.append(dict(item, reason=f"unmerged commits relative to {base}"))
                    continue
                branch_retained = True

            dirty = dirty_entries(worktree)
            if include_attached_symlinks:
                dirty = [
                    (status, path) for status, path in dirty
                    if not (status == "??" and is_attached_symlink(worktree, path, primary))
                ]
            is_integration = branch_task_state(branch, task_states) == "integration"
            redundant = (
                redundant_dirty_entries(worktree, primary, base, dirty, integration=is_integration)
                if dirty and branch and branch.startswith("research/") else []
            )
            unique = [entry_ for entry_ in dirty if entry_ not in redundant]
            if unique:
                kept.append(dict(
                    item,
                    reason=f"dirty working tree ({len(unique)} unique of {len(dirty)} entries)",
                    sample=[path for _, path in unique[:5]],
                ))
                continue

            ignored = ignored_paths(worktree)
            unique_ignored = [
                path for path in ignored
                if not scratch_bytecode(worktree, path)
                and not rebuildable_ignored(worktree, path, integration=is_integration)
                and not (include_attached_symlinks and is_attached_symlink(worktree, path, primary))
                and not verified_duplicate(
                    worktree / path, primary / path, evidence_hashes.get(path), checked_primary
                )
                and not _same_bytes(worktree / path, primary / path)
            ]
            if unique_ignored:
                kept.append(dict(
                    item, reason="contains ignored files that may include unique evidence",
                    sample=unique_ignored[:5], unique_ignored_count=len(unique_ignored),
                ))
                continue

            state = integrated or "unmerged commits kept on branch"
            detail = f"{state}; " + (f"{len(redundant)} dirty entries already in primary" if redundant else "clean")
            item = dict(item, reason=detail, force=bool(redundant), missing=False,
                        branch_retained=branch_retained)
            prunable.append(item)
            if apply:
                # Re-verify immediately before forcing removal: abort if anything new appeared.
                current = dirty_entries(worktree)
                if include_attached_symlinks:
                    for status, path in current:
                        if status == "??" and is_attached_symlink(worktree, path, primary):
                            (worktree / path).unlink(missing_ok=True)
                    current = dirty_entries(worktree)
                if current and set(current) != set(
                    redundant_dirty_entries(worktree, primary, base, current, integration=is_integration)
                ):
                    raise ValueError("checkout gained unique changes during prune; kept")
                cmd = ["git", "worktree", "remove", str(worktree)]
                if current:
                    cmd.insert(3, "--force")
                subprocess.run(cmd, cwd=primary, check=True, capture_output=True, text=True)
                removed.append(str(worktree))
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            detail = getattr(error, "stderr", None)
            errors.append(dict(item, reason=os.fsdecode(detail).strip() if detail else str(error)))

    return {
        "applied": apply,
        "base": base,
        "prunable_count": len(prunable),
        "removed_count": len(removed),
        "kept_count": len(kept),
        "trimmed_asset_bytes": sum(item["asset_bytes"] for item in trimmed),
        "prunable": prunable,
        "removed": removed,
        "kept": kept,
        "trimmed_worktrees": trimmed,
        "errors": errors,
    }

def checkpoint_claim_work(primary, record, quiet=False):
    """Best-effort checkpoint of a run's contribution folder before release/recovery."""
    if not record.get("run_id"):
        return False
    worktree = primary / record.get("worktree", "")
    checkout = worktree if record.get("worktree") and (worktree / ".git").is_file() else primary
    if not checkout.is_dir():
        return False
    cmd = [
        sys.executable, "-m", "genealogy_harness.engine.checkpoint",
        "--repo", str(checkout), "--run-id", record["run_id"],
    ]
    if record.get("task") == "integration":
        # Scoped integrations commit shared files explicitly; never auto-checkpoint
        # unrelated dirty manifest edits from a primary checkout on release/recovery.
        cmd.append("--no-manifest")
    subprocess.run(cmd, check=True, capture_output=quiet, text=quiet)
    return True


def recover_claim(primary, directory, record):
    """Preserve scoped work before relinquishing an abandoned claim."""
    try:
        checkpointed = checkpoint_claim_work(primary, record, quiet=True)
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or "").strip()
        raise ValueError(f"Refusing recovery because checkpoint failed: {detail or error.returncode}") from error
    shutil.rmtree(directory)
    return checkpointed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    ls = commands.add_parser("list", help="List task eligibility and active claims")
    ls.add_argument("--all", action="store_true", help="Include archived tasks from project/tasks-archive.json")
    ls.add_argument("--ready", action="store_true", help="Show only eligible ready tasks ranked by live opportunity")
    ls.add_argument("--capability", choices=["all", "browser_portal", "cli_open"], default="all",
                    help="Filter/score ready tasks by agent capability")
    ls.add_argument("--stale-minutes", type=int, default=None,
                    help="Override stale claim threshold in minutes")
    ls.add_argument("--json", action="store_true",
                    help="Emit JSON output (default output is already JSON)")

    st = commands.add_parser("status", help="Read-only probe of active claim status (all claims or one task/integration)")
    st.add_argument("task", nargs="?", default=None,
                    help="Optional task ID or 'integration' (omit to summarize integration + active claims)")
    st.add_argument("--stale-minutes", type=int, default=None,
                    help="Override stale claim threshold in minutes")
    st.add_argument("--json", action="store_true",
                    help="Emit JSON output (default output is already JSON)")

    claim = commands.add_parser("claim", help="Acquire an exclusive claim for a task or integration")
    claim.add_argument("task")
    claim.add_argument("--owner", required=True)
    claim.add_argument("--pid", type=int, default=None,
                       help="Optional PID of a long-running local worker for dead-process stale detection "
                            "(never `$$` from a one-shot shell)")
    claim.add_argument("--allow-shell-pid", action="store_true",
                       help="Permit --pid to name this command's parent shell (only for a persistent interactive shell)")
    claim.add_argument("--ttl-minutes", type=int,
                       help=f"Heartbeat TTL in minutes (default {DEFAULT_STALE_MINUTES}, "
                            f"integration {INTEGRATION_STALE_MINUTES})")
    claim.add_argument("--create-worktree", action="store_true",
                       help="Immediately materialize the claimed git worktree (prevents unmaterialized path footguns)")
    claim.add_argument("--allow-closed-ceiling", action="store_true",
                       help="Override the offline-ceiling guardrail when a human unlock or reopening condition is explicitly satisfied")
    claim.add_argument("--allow-resolved", action="store_true",
                       help="Override the stale-resolved task guardrail when intentionally revisiting already-parented people")
    claim.add_argument("--recover-stale", action="store_true",
                       help="Automatically recover a stale integration claim (expired TTL or dead PID) before acquiring")
    claim.add_argument("--json", action="store_true",
                       help="Emit JSON output (default output is already JSON)")

    hb = commands.add_parser("heartbeat", help="Refresh heartbeat timestamp on an active claim")
    hb.add_argument("task")
    hb.add_argument("--token", required=True)

    release = commands.add_parser("release", help="Checkpoint owned contribution and release claim")
    release.add_argument("task")
    release.add_argument("--token", required=True)
    release.add_argument("--no-prune", action="store_true",
                         help="Explicitly skip worktree pruning on release (now the default so mid-run OCC releases never stall)")
    release.add_argument("--prune", action="store_true",
                         help="Opt in to pruning clean, merged, unclaimed worktrees after releasing a claim (recommended at run closeout)")

    recover = commands.add_parser("recover", help="Recover a stale/abandoned claim after checkpointing")
    recover.add_argument("task")
    recover.add_argument("--stale-minutes", type=int, default=None,
                         help="Override stale threshold in minutes")
    recover.add_argument("--force", action="store_true",
                         help="Force recovery even if claim is not yet detected as stale")
    recover.add_argument("--reason", default="", help="Reason when using --force")
    recover.add_argument("--json", action="store_true",
                         help="Emit JSON output (default output is already JSON)")

    prune = commands.add_parser("prune", help="Safely prune merged, unclaimed worktrees under .worktrees/")
    prune.add_argument("--apply", action="store_true",
                       help="Actually remove eligible worktrees (default is dry-run)")
    prune.add_argument("--include-attached-symlinks", action="store_true",
                       help="Treat worktrees whose only dirty entries are symlinks into primary as clean")
    prune.add_argument("--include-external", action="store_true",
                       help="Also inspect linked worktrees outside .worktrees/")
    prune.add_argument("--trim-generated-assets", action="store_true",
                       help="Also inspect manifest-verified build output in released integration worktrees")
    prune.add_argument("--base", default="main", help="Base ref for integration check (default: main)")

    args = parser.parse_args()

    primary = queue_root()
    active_tasks, archived_tasks, all_tasks = load_all_tasks(primary)
    ceilings_by_pid = load_ceilings(primary)
    established_parent_counts = load_established_parent_counts(primary)
    by_id = {task["id"]: task for task in all_tasks}
    archived_ids = {task["id"] for task in archived_tasks}
    known = set(by_id) | {"integration"}
    store = claim_store()
    store.mkdir(parents=True, exist_ok=True)

    if args.command == "list":
        now = datetime.now(timezone.utc)
        active_claims = {}
        stale_claims = []
        for directory in store.iterdir():
            if not directory.is_dir():
                continue
            rec = read_claim(directory)
            health = claim_health(rec, now=now, stale_minutes=args.stale_minutes)
            enriched = public_claim(rec, health)
            active_claims[directory.name] = enriched
            if health["stale"]:
                stale_claims.append({"task": directory.name, "owner": rec.get("owner"),
                                     "reasons": health["reasons"]})

        selected = all_tasks if args.all else active_tasks
        opp_by_id = {}
        try:
            import opportunity  # type: ignore[import-not-found]

            ready_subset = [
                t for t in selected
                if eligibility_reason(
                    t,
                    by_id,
                    ceilings_by_pid=ceilings_by_pid,
                    established_parent_counts=established_parent_counts,
                ) is None
            ]
            if ready_subset:
                for row in opportunity.rank_ready_tasks(primary, ready_subset, capability=args.capability):
                    opp_by_id[row["id"]] = row
        except Exception:
            opp_by_id = {}

        result = []
        for task in selected:
            elig = eligibility_reason(
                task,
                by_id,
                ceilings_by_pid=ceilings_by_pid,
                established_parent_counts=established_parent_counts,
            )
            if args.ready and elig is not None:
                continue
            opp = opp_by_id.get(task["id"])
            if args.ready and args.capability != "all" and opp and not opp["executable"] and opp["portal_state"] == "capability_mismatch":
                continue
            row = {
                "task": task["id"],
                "status": task["status"],
                "priority": task["priority"],
                "capability": opp["task_capability"] if opp else task.get("capability", "cli_open"),
                "title": task["title"],
                "archived": task["id"] in archived_ids,
                "eligibility_reason": elig,
                "claim": active_claims.get(task["id"]),
            }
            if opp is not None:
                row["opportunity_score"] = opp["effective_score"]
                row["raw_opportunity"] = opp["raw_opportunity"]
                row["portal_state"] = opp["portal_state"]
                row["portals"] = opp["portals"]
                row["executable"] = opp["executable"]
            result.append(row)

        def _list_sort_key(row):
            is_stale = bool(row["claim"] and row["claim"]["health"]["stale"])
            is_ready = row["eligibility_reason"] is None
            is_exec = bool(row.get("executable", True))
            score = float(row.get("opportunity_score", -1.0))
            return (not is_stale, not is_ready, not is_exec, -score, row["priority"], row["task"])

        result.sort(key=_list_sort_key)
        payload = {
            "stale_claims": stale_claims,
            "tasks": result,
            "integration": active_claims.get("integration"),
            "archived_count": len(archived_tasks),
            "queue_path": str(primary / "project/tasks.json"),
        }
        archive_file = primary / "project/tasks-archive.json"
        if archive_file.is_file():
            payload["archive_path"] = str(archive_file)
        print(json.dumps(payload, indent=2))
        return

    if args.command == "status":
        now = datetime.now(timezone.utc)
        if args.task is not None:
            if args.task not in known:
                parser.error("Unknown task. Add it to project/tasks.json or use integration.")
            directory = store / args.task
            claim_info = None
            if directory.is_dir():
                rec = read_claim(directory)
                health = claim_health(rec, now=now, stale_minutes=args.stale_minutes)
                claim_info = public_claim(rec, health)
            payload = {
                "task": args.task,
                "claimed": claim_info is not None,
                "stale": bool(claim_info["health"]["stale"]) if claim_info else False,
                "claim": claim_info,
                "queue_path": str(primary / "project/tasks.json"),
            }
            if args.task in by_id:
                task_obj = by_id[args.task]
                payload["task_status"] = task_obj["status"]
                payload["archived"] = args.task in archived_ids
                payload["eligibility_reason"] = eligibility_reason(
                    task_obj,
                    by_id,
                    ceilings_by_pid=ceilings_by_pid,
                    established_parent_counts=established_parent_counts,
                )
            print(json.dumps(payload, indent=2))
            return

        active_claims = {}
        stale_claims = []
        for directory in sorted(store.iterdir(), key=lambda p: p.name):
            if not directory.is_dir():
                continue
            rec = read_claim(directory)
            health = claim_health(rec, now=now, stale_minutes=args.stale_minutes)
            enriched = public_claim(rec, health)
            active_claims[directory.name] = enriched
            if health["stale"]:
                stale_claims.append({
                    "task": directory.name,
                    "owner": rec.get("owner"),
                    "reasons": health["reasons"],
                })
        print(json.dumps({
            "integration": active_claims.get("integration"),
            "active_claims": active_claims,
            "active_count": len(active_claims),
            "stale_claims": stale_claims,
            "queue_path": str(primary / "project/tasks.json"),
        }, indent=2))
        return

    if args.command == "prune":
        report = prune_worktrees(
            primary, store, base=args.base, apply=args.apply,
            include_attached_symlinks=args.include_attached_symlinks,
            include_external=args.include_external, trim_assets=args.trim_generated_assets,
        )
        print(json.dumps(report, indent=2))
        if report["errors"]:
            parser.exit(1)
        return

    if args.task not in known:
        parser.error("Unknown task. Add it to project/tasks.json or use integration.")
    directory = store / args.task
    with claim_mutex(directory):
        mutate_claim(
            args,
            parser,
            primary,
            all_tasks,
            by_id,
            directory,
            ceilings_by_pid=ceilings_by_pid,
            established_parent_counts=established_parent_counts,
        )


def mutate_claim(
    args,
    parser,
    primary,
    all_tasks,
    by_id,
    directory,
    *,
    ceilings_by_pid=None,
    established_parent_counts=None,
):
    store = directory.parent
    if args.command == "heartbeat":
        if not directory.is_dir():
            parser.exit(1, f"No active claim for {args.task}\n")
        record = read_claim(directory)
        if record.get("token") != args.token:
            parser.exit(1, "Claim token does not match. Heartbeat rejected.\n")
        record["heartbeat_utc"] = datetime.now(timezone.utc).isoformat()
        write_claim(directory, record)
        print(json.dumps({"task": args.task, "heartbeat_utc": record["heartbeat_utc"]}, indent=2))
        return

    if args.command == "release":
        if not directory.is_dir():
            parser.exit(1, f"No active claim for {args.task}\n")
        record = read_claim(directory)
        if record.get("token") != args.token:
            parser.exit(1, "Claim token does not match. Ownership was retained.\n")
        checkpoint_claim_work(primary, record)
        shutil.rmtree(directory)
        print(f"Released {args.task}")
        if args.prune and not args.no_prune:
            try:
                released_worktree = (
                    (primary / record["worktree"]).resolve()
                    if args.task == "integration" and record.get("worktree") else None
                )
                report = prune_worktrees(
                    primary, store, base="main", apply=True, include_attached_symlinks=True,
                    released_worktree=released_worktree,
                )
                if report["removed_count"]:
                    print(f"Auto-pruned {report['removed_count']} integrated worktree(s)")
                if report["trimmed_asset_bytes"]:
                    print(f"Reclaimed {report['trimmed_asset_bytes']:,} bytes of generated site assets")
                for error in report["errors"]:
                    print(f"Prune skipped {error['worktree']}: {error['reason']}", file=sys.stderr)
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                print(f"Claim released; worktree pruning failed: {error}", file=sys.stderr)
        return

    if args.command == "recover":
        if not directory.is_dir():
            parser.exit(1, f"No active claim for {args.task}\n")
        record = read_claim(directory)
        health = claim_health(record, stale_minutes=args.stale_minutes)
        if not health["stale"] and not args.force:
            parser.exit(1, f"Claim for {args.task} is not stale (age={health['age_minutes']}m). "
                           "Use --force --reason '...' only after confirming the owner stopped.\n")
        if args.force and not health["stale"] and not args.reason.strip():
            parser.exit(1, "Forced recovery of a non-stale claim requires --reason.\n")
        checkpointed = recover_claim(primary, directory, record)
        print(json.dumps({
            "recovered": args.task,
            "previous_owner": record.get("owner"),
            "run_id": record.get("run_id"),
            "health": health,
            "forced": bool(args.force),
            "reason": args.reason,
            "checkpointed": checkpointed,
        }, indent=2))
        return

    if args.task != "integration":
        validate_dependencies(all_tasks)
        reason = eligibility_reason(
            by_id[args.task],
            by_id,
            ceilings_by_pid=ceilings_by_pid,
            allow_closed_ceiling=bool(getattr(args, "allow_closed_ceiling", False)),
            established_parent_counts=established_parent_counts,
            allow_resolved=bool(getattr(args, "allow_resolved", False)),
        )
        if reason:
            parser.exit(1, reason + "\n")

    if args.ttl_minutes is not None and args.ttl_minutes <= 0:
        parser.error("--ttl-minutes must be positive")
    if getattr(args, "pid", None) is not None:
        pid_problem = ephemeral_pid_problem(args.pid, allow_shell_pid=bool(getattr(args, "allow_shell_pid", False)))
        if pid_problem:
            parser.exit(1, pid_problem + "\n")
    recovered_run = None
    if directory.is_dir():
        existing = read_claim(directory)
        health = claim_health(existing)
        pending = existing.get("state") == "claim metadata pending"
        if pending and datetime.now(timezone.utc).timestamp() - directory.stat().st_mtime < 60:
            parser.exit(1, "Another process is still creating this claim. Try again shortly.\n")
        dead_local_pid = (health.get("pid_alive") is False)
        can_auto_recover = (
            (args.task != "integration" and health["stale"])
            or (
                args.task == "integration"
                and health["stale"]
                and (dead_local_pid or bool(getattr(args, "recover_stale", False)))
            )
        )
        if not can_auto_recover:
            hint = ""
            if args.task == "integration" and health["stale"]:
                hint = " (stale integration claim: run `task_claim.py recover integration` or pass `--recover-stale`)"
            parser.exit(1, f"Task already claimed{hint}: {json.dumps(public_claim(existing, health))}\n")
        recover_claim(primary, directory, existing)
        recovered_run = existing.get("run_id")
    directory.mkdir()

    now = datetime.now(timezone.utc)
    suffix = uuid4().hex[:10]
    run_id = f"{args.task}-{now:%Y%m%dT%H%M%SZ}-{suffix}".lower()
    record = {
        "task": args.task,
        "owner": args.owner,
        "run_id": run_id,
        "created_utc": now.isoformat(),
        "heartbeat_utc": now.isoformat(),
        "ttl_minutes": args.ttl_minutes or (
            INTEGRATION_STALE_MINUTES if args.task == "integration" else DEFAULT_STALE_MINUTES
        ),
        "token": uuid4().hex,
        "branch": f"research/{run_id}",
        "worktree": f".worktrees/{run_id}",
    }
    if args.pid is not None:
        record["pid"] = args.pid
        record["hostname"] = socket.gethostname()
    worktree_created = False
    try:
        write_claim(directory, record)
        if args.create_worktree:
            wt_dest = primary / record["worktree"]
            wt_dest.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["git", "worktree", "add", "-q", "-b", record["branch"], str(wt_dest)],
                cwd=primary, check=True, capture_output=True, text=True,
            )
            # Pre-create gitignored scratch/cache directory so isolated runs never fail staging deltas (FRIC-288).
            (wt_dest / ".cache").mkdir(parents=True, exist_ok=True)
            worktree_created = True
    except Exception:
        shutil.rmtree(directory)
        raise
    result = dict(record)
    if recovered_run is not None:
        result["recovered_run_id"] = recovered_run
    result["worktree_command"] = (
        f"git worktree add -b {record['branch']} {record['worktree']}"
    )
    result["worktree_created"] = worktree_created
    if not worktree_created:
        result["worktree_warning"] = (
            "Worktree directory does not exist yet — run worktree_command "
            "(or pass --create-worktree) before copying files into this path."
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, StopIteration, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
