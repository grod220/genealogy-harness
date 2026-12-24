"""Ruled-out namesake / persona disambiguation registry (project/disambiguations.json).

Prevents agents from repeatedly re-investigating lookalike historical individuals who have
already been proven distinct from canonical ancestors.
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
DEFAULT_PATH = ROOT / "project/disambiguations.json"
REQUIRED_FIELDS = {
    "id",
    "namesake_name",
    "locality",
    "years",
    "distinct_from_person_ids",
    "proven_identity",
    "reason_excluded",
    "run_id",
    "checked_date",
}


def load_data(path: Path = DEFAULT_PATH) -> dict:
    path = Path(path)
    if not path.is_file():
        return {"schema_version": 1, "entries": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError(f"{path}: expected object with 'entries' list")
    return data


def save_data(data: dict, path: Path = DEFAULT_PATH) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data["entries"] = sorted(data["entries"], key=lambda e: e["id"])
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
    for idx, e in enumerate(data["entries"]):
        if not isinstance(e, dict):
            raise ValueError(f"disambiguations[{idx}] must be an object")
        missing = sorted(REQUIRED_FIELDS - e.keys())
        if missing:
            raise ValueError(f"Disambiguation {e.get('id', idx)} missing fields: {', '.join(missing)}")
        did = str(e["id"])
        if not re.match(r"^DIS-\d{3,}$", did):
            raise ValueError(f"Disambiguation ID '{did}' must match DIS-NNN")
        if did in seen:
            raise ValueError(f"Duplicate disambiguation ID: {did}")
        seen.add(did)
        if not isinstance(e["distinct_from_person_ids"], list):
            raise ValueError(f"{did}: distinct_from_person_ids must be a list")
        for person_id in e["distinct_from_person_ids"]:
            if not isinstance(person_id, str) or person_id not in person_ids:
                raise ValueError(f"{did}: unknown person ID {person_id!r}")
    return len(data["entries"])


def next_id(entries: list[dict]) -> str:
    nums = [int(m.group(1)) for e in entries if (m := re.match(r"^DIS-(\d+)$", str(e.get("id", ""))))]
    return f"DIS-{(max(nums) + 1) if nums else 1:03d}"


def query_entries(
    path: Path = DEFAULT_PATH,
    name: str | None = None,
    locality: str | None = None,
    person_id: str | None = None,
) -> list[dict]:
    data = load_data(path)
    hits: list[dict] = []
    for e in data["entries"]:
        if locality and locality.lower() not in str(e.get("locality", "")).lower():
            continue
        if person_id and person_id not in e.get("distinct_from_person_ids", []):
            continue
        if name:
            blob = json.dumps(e, ensure_ascii=False).lower()
            if not all(tok in blob for tok in name.lower().split()):
                continue
        hits.append(e)
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", default=str(DEFAULT_PATH))
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_c = sub.add_parser("check", help="Check whether a namesake was already ruled out")
    p_c.add_argument("name", nargs="?", default=None)
    p_c.add_argument("--name", dest="name_flag", default=None, help="Alias for positional namesake query")
    p_c.add_argument("--locality", default=None)
    p_c.add_argument("--person", default=None)
    p_c.add_argument("--json", action="store_true")

    p_a = sub.add_parser("add", help="Record a ruled-out namesake persona")
    p_a.add_argument("--id", default=None)
    p_a.add_argument("--name", required=True)
    p_a.add_argument("--locality", required=True)
    p_a.add_argument("--years", required=True)
    p_a.add_argument("--distinct-from", required=True, help="Comma-separated canonical person IDs")
    p_a.add_argument("--identity", required=True, help="Proven parents/spouse/age/act of the namesake")
    p_a.add_argument("--reason", required=True, help="Why ruled out")
    p_a.add_argument("--sources", default="")
    p_a.add_argument("--run-id", required=True)

    sub.add_parser("validate", help="Validate project/disambiguations.json")
    args = parser.parse_args(argv)
    path = Path(args.file)

    if args.cmd == "validate":
        n = validate(path)
        print(f"Validated {n} disambiguation entries in {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
        return 0
    if args.cmd == "check":
        query_name = args.name_flag if args.name_flag is not None else args.name
        hits = query_entries(path, name=query_name, locality=args.locality, person_id=args.person)
        if args.json:
            print(json.dumps(hits, indent=2, ensure_ascii=False))
            return 0
        if not hits:
            print("No ruled-out namesake entries matched.")
            return 0
        for e in hits:
            print(
                f"- **{e['id']}** `{e['namesake_name']}` ({e['locality']}, {e['years']}) != {','.join(e['distinct_from_person_ids'])}\n"
                f"  - Actual identity: {e['proven_identity']} | Excluded: {e['reason_excluded']}"
            )
        return 0
    if args.cmd == "add":
        with _exclusive_lock(path.parent / ".registry-transaction.lock"):
            data = load_data(path)
            did = args.id or next_id(data["entries"])
            entry = {
                "id": did,
                "namesake_name": args.name.strip(),
                "locality": args.locality.strip(),
                "years": args.years.strip(),
                "distinct_from_person_ids": [p.strip() for p in args.distinct_from.split(",") if p.strip()],
                "proven_identity": args.identity.strip(),
                "reason_excluded": args.reason.strip(),
                "source_ids": [s.strip() for s in args.sources.split(",") if s.strip()],
                "run_id": args.run_id.strip(),
                "checked_date": date.today().isoformat(),
            }
            data["entries"] = [e for e in data["entries"] if e["id"] != did] + [entry]
            check_local_refs(entry, path)
            validate_data(data)
            save_data(data, path)
            print(f"Saved {did}: {entry['namesake_name']} ({entry['locality']})")
            return 0
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as err:
        sys.exit(str(err))
