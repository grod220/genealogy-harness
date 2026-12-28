"""Commit research contributions so agent work is never left unsaved.

Any agent can run this at any time. It commits only contribution paths:
each run's report folder, the tracked evidence metadata beside its
acquisitions and the private evidence manifest. It builds the commit in a
private index, so files that other agents have staged are left untouched.
The branch moves only if no other commit landed in the meantime. Otherwise
it retries on top of the new commit.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from genealogy_harness.config import contributions_media_dir

REPORTS = "research/contributions"
MANIFEST = "project/private-evidence-manifest.json"
# Accept camelCase person-bearing Codex job IDs as well as lowercase claim IDs.
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]+")
ATTEMPTS = 5


def evidence_dir(root: Path | None = None) -> str:
    return contributions_media_dir(root)


def git(root, *args, env=None):
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
    )
    if result.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def toplevel(start=None):
    return Path(git(start or Path.cwd(), "rev-parse", "--show-toplevel").strip())


def run_of(path: str, evidence_prefix: str | None = None):
    """Return the run ID that owns a changed path, or None for the manifest."""
    prefixes = [REPORTS]
    if evidence_prefix:
        prefixes.append(evidence_prefix)
    else:
        prefixes.extend(["documents/contributions", "documents/family-history/contributions"])
    for prefix in prefixes:
        if path.startswith(prefix + "/"):
            run = path[len(prefix) + 1 :].split("/", 1)[0]
            return run if RUN_ID.fullmatch(run) else None
    return None


def changed_paths(root, run_ids=None, include_manifest=None):
    """List changed and untracked contribution files, honouring .gitignore."""
    ev_dir = evidence_dir(root)
    output = git(
        root,
        "status",
        "--porcelain=v1",
        "-z",
        "--no-renames",
        "--untracked-files=all",
        "--",
        REPORTS,
        ev_dir,
        MANIFEST,
    )
    paths = []
    manifest_dirty = False
    has_scoped_evidence = False
    for entry in filter(None, output.split("\0")):
        path = entry[3:]
        if path == MANIFEST:
            manifest_dirty = True
            continue
        run = run_of(path, evidence_prefix=ev_dir)
        if run and (not run_ids or run in run_ids):
            paths.append(path)
            if path.startswith(ev_dir + "/"):
                has_scoped_evidence = True
    if manifest_dirty:
        if include_manifest is True:
            paths.append(MANIFEST)
        elif include_manifest is None and (not run_ids or has_scoped_evidence):
            paths.append(MANIFEST)
    return sorted(set(paths))


def signing(root):
    """Sign like `git commit` would. Plumbing does not read commit.gpgsign itself."""
    result = subprocess.run(
        ["git", "config", "--bool", "commit.gpgsign"],
        cwd=root,
        text=True,
        capture_output=True,
    )
    return ["-S"] if result.stdout.strip() == "true" else []


def commit_once(root, paths, message):
    head = git(root, "rev-parse", "HEAD").strip()
    with tempfile.TemporaryDirectory() as temporary:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(temporary) / "index"))
        git(root, "read-tree", head, env=env)
        git(root, "add", "-A", "--", *paths, env=env)
        tree = git(root, "write-tree", env=env).strip()
        if tree == git(root, "rev-parse", f"{head}^{{tree}}").strip():
            return None
        git(root, "hook", "run", "--ignore-missing", "pre-commit", env=env)
        message_file = Path(temporary) / "message"
        message_file.write_text(message + "\n", encoding="utf-8")
        git(root, "hook", "run", "--ignore-missing", "commit-msg", "--", str(message_file), env=env)
        commit = git(root, "commit-tree", *signing(root), tree, "-p", head, "-F", str(message_file)).strip()
    try:
        git(root, "update-ref", "-m", "checkpoint", "HEAD", commit, head)
    except RuntimeError:
        return False
    git(root, "reset", "-q", commit, "--", *paths)
    return commit


def checkpoint(root=None, run_ids=None, message=None, include_manifest=None):
    """Commit pending contribution changes. Return the commit ID or None."""
    root = toplevel(root)
    ev_dir = evidence_dir(root)
    for _ in range(ATTEMPTS):
        paths = changed_paths(root, run_ids, include_manifest=include_manifest)
        if not paths:
            return None
        runs = sorted({r for path in paths if (r := run_of(path, evidence_prefix=ev_dir)) is not None})
        subject = message or "Checkpoint contributions: " + (", ".join(runs) or "evidence manifest")
        result = commit_once(root, paths, subject)
        if result is not False:
            return result
    raise RuntimeError("Branch kept moving during checkpoint; run it again")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run-id",
        action="append",
        dest="run_ids",
        help="Limit to this run (repeatable). Default: every run with changes",
    )
    parser.add_argument("--message", help="Commit subject. Default names the runs")
    parser.add_argument("--repo", type=Path, help="Checkout to save. Default: the current one")
    parser.add_argument(
        "--no-manifest",
        action="store_true",
        help="Exclude project/private-evidence-manifest.json even if dirty",
    )
    args = parser.parse_args(argv)
    include_manifest = False if args.no_manifest else None
    commit = checkpoint(args.repo, args.run_ids, args.message, include_manifest=include_manifest)
    print(f"Checkpoint committed {commit[:12]}" if commit else "Nothing to checkpoint")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError) as error:
        sys.exit(f"Checkpoint failed: {error}")
