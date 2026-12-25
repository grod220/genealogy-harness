"""Structured friction & improvement-opportunity logger (project/friction.jsonl).

Captures runtime agent failures, tool mismatches, OCR/index traps, wasted turns, and
opportunistic harness/methodology ideas so the autonomous self-improvement loop clusters
root causes and converts recurring friction into tested upgrades.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from typing import Iterator
from uuid import uuid4

from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
from genealogy_harness.filelock import exclusive_lock as _exclusive_lock
ROOT = _resolve_archive_root()
DEFAULT_LOG = ROOT / "project/friction.jsonl"

VALID_CATEGORIES = frozenset({
    "harness",      # tools/, tree_patch, claims, manifests, worktrees, tests
    "context",      # brief_compiler, prompts, region-priors, film-maps, skills
    "portal",       # browser quirks, downloads, auth/Turnstile, rate limits
    "genealogy",    # OCR/paleography, proof standards, FAN club, DNA, portraits
    "methodology",  # auto-research loop, online literature, scheduling, evals
    "ui",           # site/build, site/check, Archive Reader, stories, explorer
})
VALID_SEVERITIES = frozenset({"low", "medium", "high"})
VALID_STATUSES = frozenset({"open", "in_progress", "resolved", "wontfix"})
VALID_KINDS = frozenset({"friction", "spark"})
VALID_LENSES = frozenset({"architecture", "methodology", "product"})


def load_entries(path: Path = DEFAULT_LOG) -> list[dict]:
    if not path.is_file():
        return []
    out: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"{path} is not a friction log. --path names the log file, not the file the friction is about."
                ) from exc
            rec.setdefault("kind", "spark" if str(rec.get("id", "")).startswith("SPARK-") else "friction")
            out.append(rec)
    return out


@contextmanager
def _friction_lock(path: Path) -> Iterator[None]:
    """Cooperative file lock guarding read-modify-write updates to project/friction.jsonl."""
    lock_path = path.parent / f".{path.name}.lock"
    with _exclusive_lock(lock_path):
        yield


def save_entries(entries: list[dict], path: Path = DEFAULT_LOG) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
    try:
        text = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def next_friction_id(entries: list[dict], prefix: str = "FRIC") -> str:
    nums = []
    tag = f"{prefix}-"
    for e in entries:
        fid = str(e.get("id", ""))
        if fid.startswith(tag) and fid[len(tag):].isdigit():
            nums.append(int(fid[len(tag):]))
    return f"{tag}{(max(nums) + 1) if nums else 1:03d}"


def log_friction(
    category: str,
    failure_mode: str,
    description: str,
    severity: str = "medium",
    proposed_fix: str = "",
    run_id: str = "",
    status: str = "open",
    path: Path = DEFAULT_LOG,
) -> dict:
    if category not in VALID_CATEGORIES:
        raise ValueError(f"Invalid category '{category}' (allowed: {', '.join(sorted(VALID_CATEGORIES))})")
    if severity not in VALID_SEVERITIES:
        raise ValueError(f"Invalid severity '{severity}' (allowed: {', '.join(sorted(VALID_SEVERITIES))})")
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}' (allowed: {', '.join(sorted(VALID_STATUSES))})")
    with _friction_lock(path):
        entries = load_entries(path)
        rec = {
            "id": next_friction_id(entries, prefix="FRIC"),
            "kind": "friction",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "category": category,
            "severity": severity,
            "failure_mode": failure_mode.strip(),
            "description": description.strip(),
            "proposed_fix": proposed_fix.strip(),
            "run_id": run_id.strip(),
            "status": status,
        }
        entries.append(rec)
        save_entries(entries, path)
        return rec


def log_spark(
    lens: str,
    title: str,
    idea: str,
    pilot_sketch: str = "",
    run_id: str = "",
    path: Path = DEFAULT_LOG,
) -> dict:
    """Log an unconstrained blue-sky architectural, methodological, or product spark."""
    if lens not in VALID_LENSES:
        raise ValueError(f"Invalid lens '{lens}' (allowed: {', '.join(sorted(VALID_LENSES))})")
    with _friction_lock(path):
        entries = load_entries(path)
        rec = {
            "id": next_friction_id(entries, prefix="SPARK"),
            "kind": "spark",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "lens": lens,
            "category": "methodology" if lens == "methodology" else ("harness" if lens == "architecture" else "ui"),
            "title": title.strip(),
            "description": idea.strip(),
            "pilot_sketch": pilot_sketch.strip(),
            "run_id": run_id.strip(),
            "status": "open",
        }
        entries.append(rec)
        save_entries(entries, path)
        return rec


def resolve_friction(fid: str, resolution: str, commit: str = "", status: str = "resolved", path: Path = DEFAULT_LOG) -> dict:
    if status not in {"resolved", "wontfix", "in_progress"}:
        raise ValueError(f"Invalid resolution status: {status}")
    with _friction_lock(path):
        entries = load_entries(path)
        for e in entries:
            if e.get("id") == fid:
                e["status"] = status
                e["resolution"] = resolution.strip()
                if commit:
                    e["resolved_commit"] = commit.strip()
                e["resolved_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                save_entries(entries, path)
                return e
        raise ValueError(f"Unknown friction/spark ID: {fid}")


def _parse_ts(ts_raw: str | None) -> datetime | None:
    if not ts_raw:
        return None
    try:
        dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def cluster_open(path: Path = DEFAULT_LOG, since_utc: str | None = None) -> dict:
    entries = load_entries(path)
    open_friction = [e for e in entries if e.get("status") == "open" and e.get("kind", "friction") == "friction"]
    open_sparks = [e for e in entries if e.get("status") == "open" and e.get("kind") == "spark"]
    cutoff = _parse_ts(since_utc)
    if cutoff is not None:
        new_open_friction = [
            e for e in open_friction
            if (ts := _parse_ts(e.get("timestamp_utc"))) is not None and ts > cutoff
        ]
    else:
        new_open_friction = list(open_friction)

    by_cat: dict[str, list[dict]] = defaultdict(list)
    mode_counts: Counter[str] = Counter()
    for e in open_friction:
        by_cat[e["category"]].append(e)
        mode_counts[f"{e['category']}:{e['failure_mode']}"] += 1

    new_by_cat: dict[str, list[dict]] = defaultdict(list)
    new_mode_counts: Counter[str] = Counter()
    for e in new_open_friction:
        new_by_cat[e["category"]].append(e)
        new_mode_counts[f"{e['category']}:{e['failure_mode']}"] += 1

    recurring = [
        {"signature": sig, "count": cnt}
        for sig, cnt in mode_counts.most_common()
        if cnt >= 2
    ]
    new_recurring = [
        {"signature": sig, "count": cnt}
        for sig, cnt in new_mode_counts.most_common()
        if cnt >= 2
    ]
    high_sev = [e for e in open_friction if e.get("severity") == "high"]
    return {
        "total_logged": len(entries),
        "open_count": len(open_friction),
        "new_open_count": len(new_open_friction),
        "open_sparks_count": len(open_sparks),
        "open_sparks": open_sparks,
        "resolved_count": sum(1 for e in entries if e.get("status") == "resolved"),
        "high_severity_open": len(high_sev),
        "recurring_modes": recurring,
        "new_recurring_modes": new_recurring,
        "by_category": {k: v for k, v in sorted(by_cat.items(), key=lambda kv: -len(kv[1]))},
        "new_by_category": {k: v for k, v in sorted(new_by_cat.items(), key=lambda kv: -len(kv[1]))},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    lg = sub.add_parser("log", help="Append a tactical friction item")
    lg.add_argument("--category", required=True, choices=sorted(VALID_CATEGORIES))
    lg.add_argument("--mode", required=True, dest="failure_mode", help="Short snake_case failure/opportunity tag")
    lg.add_argument("--description", required=True)
    lg.add_argument("--severity", default="medium", choices=sorted(VALID_SEVERITIES))
    lg.add_argument("--fix", default="", dest="proposed_fix")
    lg.add_argument("--run-id", default="")
    lg.add_argument("--path", type=Path, default=DEFAULT_LOG)

    sp = sub.add_parser("spark", help="Append a blue-sky Horizon spark (architecture, methodology, or product)")
    sp.add_argument("--lens", required=True, choices=sorted(VALID_LENSES))
    sp.add_argument("--title", required=True)
    sp.add_argument("--idea", required=True)
    sp.add_argument("--pilot", default="", dest="pilot_sketch")
    sp.add_argument("--run-id", default="")
    sp.add_argument("--path", type=Path, default=DEFAULT_LOG)

    rs = sub.add_parser("resolve", help="Mark a friction or spark item resolved/wontfix")
    rs.add_argument("id")
    rs.add_argument("--resolution", required=True)
    rs.add_argument("--commit", default="")
    rs.add_argument("--status", default="resolved", choices=["resolved", "wontfix", "in_progress"])
    rs.add_argument("--path", type=Path, default=DEFAULT_LOG)

    cl = sub.add_parser("cluster", help="Summarize & cluster open friction items and Horizon sparks")
    cl.add_argument("--path", type=Path, default=DEFAULT_LOG)
    cl.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "log":
        rec = log_friction(
            args.category, args.failure_mode, args.description,
            severity=args.severity, proposed_fix=args.proposed_fix,
            run_id=args.run_id, path=args.path,
        )
        print(json.dumps(rec, indent=2, ensure_ascii=False))
        return 0
    if args.command == "spark":
        rec = log_spark(
            args.lens, args.title, args.idea,
            pilot_sketch=args.pilot_sketch, run_id=args.run_id, path=args.path,
        )
        print(json.dumps(rec, indent=2, ensure_ascii=False))
        return 0
    if args.command == "resolve":
        rec = resolve_friction(args.id, args.resolution, commit=args.commit, status=args.status, path=args.path)
        print(json.dumps(rec, indent=2, ensure_ascii=False))
        return 0

    summary = cluster_open(args.path)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0
    print(
        f"Friction & Sparks Log: {summary['open_count']} open friction ({summary['high_severity_open']} high), "
        f"{summary['open_sparks_count']} open sparks, {summary['resolved_count']} resolved, "
        f"{len(summary['recurring_modes'])} recurring mode(s)"
    )
    for cat, items in summary["by_category"].items():
        print(f"  [friction:{cat}] ({len(items)} open):")
        for it in items[:5]:
            print(f"    - {it['id']} ({it['severity']}, {it['failure_mode']}): {it['description'][:120]}")
    if summary["open_sparks"]:
        print(f"  [horizon sparks] ({summary['open_sparks_count']} open):")
        for spk in summary["open_sparks"][:6]:
            print(f"    - {spk['id']} ({spk.get('lens')}): {spk.get('title')} — {spk['description'][:110]}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as err:
        sys.exit(str(err))
