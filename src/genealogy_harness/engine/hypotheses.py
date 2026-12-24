"""Structured Genealogical Proof Standard (GPS) hypothesis & conflict graph CLI.

Maintains project/hypotheses.json so competing theories, conflicting sources, discriminating
tests, and dependency edges are machine-queryable instead of buried in narrative prose.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
from genealogy_harness.engine.integrity import check_local_refs
from genealogy_harness.filelock import exclusive_lock as _exclusive_lock
ROOT = _resolve_archive_root()
DEFAULT_PATH = ROOT / "project/hypotheses.json"
VALID_STATUSES = {"untested", "active", "supported", "refuted", "parked_offline"}
REQUIRED_FIELDS = {
    "id",
    "branch",
    "person_ids",
    "claim",
    "status",
    "discriminating_test",
    "updated_date",
}


def load_data(path: Path = DEFAULT_PATH) -> dict:
    path = Path(path)
    if not path.is_file():
        return {"schema_version": 1, "hypotheses": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("hypotheses"), list):
        raise ValueError(f"{path}: expected object with 'hypotheses' list")
    return data


def save_data(data: dict, path: Path = DEFAULT_PATH) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data["hypotheses"] = sorted(data["hypotheses"], key=lambda h: h["id"])
    lock_path = path.parent / f".{path.name}.lock"
    with _exclusive_lock(lock_path):
        tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
        try:
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def validate(path: Path = DEFAULT_PATH, *, person_ids: set[str] | None = None) -> int:
    return validate_data(load_data(path), person_ids=person_ids)


def validate_data(data: dict, *, person_ids: set[str] | None = None) -> int:
    if person_ids is None:
        tree = json.loads((ROOT / "family/tree.json").read_text(encoding="utf-8"))
        person_ids = {person["id"] for person in tree["people"]}
    seen: set[str] = set()
    ids = {h.get("id") for h in data["hypotheses"] if isinstance(h, dict)}
    for idx, h in enumerate(data["hypotheses"]):
        if not isinstance(h, dict):
            raise ValueError(f"hypotheses[{idx}] must be an object")
        missing = sorted(REQUIRED_FIELDS - h.keys())
        if missing:
            raise ValueError(f"Hypothesis {h.get('id', idx)} missing fields: {', '.join(missing)}")
        hid = str(h["id"])
        if not re.match(r"^HYP-\d{3,}$", hid):
            raise ValueError(f"Hypothesis ID '{hid}' must match HYP-NNN")
        if hid in seen:
            raise ValueError(f"Duplicate hypothesis ID: {hid}")
        seen.add(hid)
        if h["status"] not in VALID_STATUSES:
            raise ValueError(f"{hid}: invalid status '{h['status']}'")
        if not isinstance(h["person_ids"], list):
            raise ValueError(f"{hid}: person_ids must be a list")
        for person_id in h["person_ids"]:
            if not isinstance(person_id, str) or person_id not in person_ids:
                raise ValueError(f"{hid}: unknown person ID {person_id!r}")
        for dep in h.get("depends_on", []):
            if dep not in ids:
                raise ValueError(f"{hid}: depends_on unknown hypothesis '{dep}'")
    return len(data["hypotheses"])


def next_id(items: list[dict]) -> str:
    nums = [int(m.group(1)) for h in items if (m := re.match(r"^HYP-(\d+)$", str(h.get("id", ""))))]
    return f"HYP-{(max(nums) + 1) if nums else 1:03d}"


def query_hypotheses(
    path: Path = DEFAULT_PATH,
    person_id: str | None = None,
    branch: str | None = None,
    status: str | None = None,
    text: str | None = None,
) -> list[dict]:
    data = load_data(path)
    hits: list[dict] = []
    for h in data["hypotheses"]:
        if status and h.get("status") != status:
            continue
        if branch and branch.lower() not in str(h.get("branch", "")).lower():
            continue
        if person_id and person_id not in h.get("person_ids", []):
            continue
        if text:
            blob = json.dumps(h, ensure_ascii=False).lower()
            if not all(tok in blob for tok in text.lower().split()):
                continue
        hits.append(h)
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", default=str(DEFAULT_PATH))
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_c = sub.add_parser("check", help="Query hypotheses by person, branch, status, or keyword")
    p_c.add_argument("query", nargs="?", default=None)
    p_c.add_argument("--person", default=None)
    p_c.add_argument("--branch", default=None)
    p_c.add_argument("--status", choices=sorted(VALID_STATUSES), default=None)
    p_c.add_argument("--json", action="store_true")

    p_a = sub.add_parser("add", help="Add or update a hypothesis")
    p_a.add_argument("--id", default=None)
    p_a.add_argument("--branch", required=True)
    p_a.add_argument("--people", required=True, help="Comma-separated canonical person IDs")
    p_a.add_argument("--claim", required=True)
    p_a.add_argument("--status", required=True, choices=sorted(VALID_STATUSES))
    p_a.add_argument("--test", required=True, help="Discriminating test / record that proves or refutes")
    p_a.add_argument("--supporting", default="", help="Comma-separated supporting S### IDs")
    p_a.add_argument("--contradicting", default="", help="Comma-separated contradicting S### IDs")
    p_a.add_argument("--depends-on", default="", help="Comma-separated HYP-NNN IDs")
    p_a.add_argument("--notes", default="")

    p_u = sub.add_parser("update", help="Update an existing hypothesis by ID without re-specifying all fields")
    p_u.add_argument("id", help="Hypothesis ID (e.g. HYP-272)")
    p_u.add_argument("--status", choices=sorted(VALID_STATUSES), default=None)
    p_u.add_argument("--claim", default=None)
    p_u.add_argument("--test", default=None)
    p_u.add_argument("--notes", default=None)
    p_u.add_argument("--add-supporting", default="", help="Comma-separated S### IDs to append")
    p_u.add_argument("--add-contradicting", default="", help="Comma-separated S### IDs to append")

    sub.add_parser("validate", help="Validate project/hypotheses.json")
    args = parser.parse_args(argv)
    path = Path(args.file)

    if args.cmd == "validate":
        n = validate(path)
        print(f"Validated {n} hypotheses in {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
        return 0
    if args.cmd == "check":
        hits = query_hypotheses(path, person_id=args.person, branch=args.branch, status=args.status, text=args.query)
        if args.json:
            print(json.dumps(hits, indent=2, ensure_ascii=False))
            return 0
        if not hits:
            print("No matching hypotheses.")
            return 0
        for h in hits:
            sup = ",".join(h.get("supporting_sources", [])) or "-"
            con = ",".join(h.get("contradicting_sources", [])) or "-"
            print(
                f"- **{h['id']}** `{h['status'].upper()}` [{h['branch']}] ({','.join(h['person_ids'])}): {h['claim']}\n"
                f"  - For: {sup} | Against: {con} | Test: {h['discriminating_test']}"
            )
        return 0
    if args.cmd == "add":
        with _exclusive_lock(path.parent / ".registry-transaction.lock"):
            data = load_data(path)
            hid = args.id or next_id(data["hypotheses"])
            entry = {
                "id": hid,
                "branch": args.branch.strip(),
                "person_ids": [p.strip() for p in args.people.split(",") if p.strip()],
                "claim": args.claim.strip(),
                "status": args.status,
                "supporting_sources": [s.strip() for s in args.supporting.split(",") if s.strip()],
                "contradicting_sources": [s.strip() for s in args.contradicting.split(",") if s.strip()],
                "discriminating_test": args.test.strip(),
                "depends_on": [d.strip() for d in args.depends_on.split(",") if d.strip()],
                "updated_date": date.today().isoformat(),
                "notes": args.notes.strip(),
            }
            data["hypotheses"] = [h for h in data["hypotheses"] if h["id"] != hid] + [entry]
            check_local_refs(entry, path)
            validate_data(data)
            save_data(data, path)
            print(f"Saved {hid} [{entry['status']}]: {entry['claim'][:90]}")
            return 0
    if args.cmd == "update":
        with _exclusive_lock(path.parent / ".registry-transaction.lock"):
            data = load_data(path)
            target = next((h for h in data["hypotheses"] if h["id"] == args.id), None)
            if target is None:
                raise KeyError(f"Unknown hypothesis ID: {args.id}")
            if args.status is not None:
                target["status"] = args.status
            if args.claim is not None:
                target["claim"] = args.claim.strip()
            if args.test is not None:
                target["discriminating_test"] = args.test.strip()
            if args.notes is not None:
                target["notes"] = args.notes.strip()
            for s in (x.strip() for x in args.add_supporting.split(",") if x.strip()):
                if s not in target.setdefault("supporting_sources", []):
                    target["supporting_sources"].append(s)
            for s in (x.strip() for x in args.add_contradicting.split(",") if x.strip()):
                if s not in target.setdefault("contradicting_sources", []):
                    target["contradicting_sources"].append(s)
            target["updated_date"] = date.today().isoformat()
            check_local_refs(target, path)
            validate_data(data)
            save_data(data, path)
            print(f"Updated {target['id']} [{target['status']}]: {target['claim'][:90]}")
            return 0
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as err:
        sys.exit(str(err))
