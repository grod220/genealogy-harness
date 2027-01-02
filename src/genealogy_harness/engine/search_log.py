"""Machine-queryable registry of exhaustively searched collections, registers, and volumes.

Prevents duplicate work across sessions and parallel bots by recording both negative
and positive exhaustive sweeps in project/search-coverage.json.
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
DEFAULT_PATH = ROOT / "project/search-coverage.json"
VALID_STATUSES = {
    "exhausted_negative",
    "exhausted_with_hits",
    "partial_band",
    "gap_confirmed",
    "access_blocked",
}
VALID_SEARCH_METHODS = {
    "visual_full_read",
    "indexed_query",
    "api_query",
    "full_text_ocr",
}
CONTROL_REQUIRED_METHODS = {
    "indexed_query",
    "api_query",
    "full_text_ocr",
}
REQUIRED_FIELDS = {
    "id",
    "repository",
    "locality",
    "series",
    "years",
    "names_checked",
    "status",
    "scope",
    "checked_date",
    "run_id",
}

_SCREENING_ONLY_RE = re.compile(
    r"\b(?:"
    r"full[- ]?text\s+ocr|ocr\s+(?:sweep(?:s)?|screen(?:ed|ing)?|search(?:es|ed)?|pass|only|pages?)|"
    r"apple[- ]?vision[- ]?ocr|tesseract|regex[- ]?swept?\b[^.;\n]{0,40}\bocr|_djvu\.txt|"
    r"contact[- ]?sheet(?:s)?|thumbnail(?:s)?|spot[- ]?check(?:ed|ing)?|skimmed|sheet_triage"
    r")\b",
    re.I,
)
_VISUAL_FULL_READ_RE = re.compile(
    r"\b(?:"
    r"visual(?:ly)?\s+(?:read|inspected|verified|sweep|checked)|"
    r"native[- ]?resolution\s+visual|"
    r"read\s+(?:every|all)\s+(?:page|frame|line|entry|entries|spread|folio)|"
    r"page[- ]?by[- ]?page\s+(?:visual|read|inspection)|"
    r"1:1\s+native[- ]?resolution"
    r")\b",
    re.I,
)


def missing_positive_control_error(entry: dict, *, check_inferred: bool = False) -> str | None:
    """Return an error if an indexed/API/OCR negative search lacks a verified positive control.

    Pass `check_inferred=True` for newly staged proposals to also flag omitted `search_method`
    on explicitly indexed/OCR/API queries without breaking legacy historical coverage registries.
    """
    method = str(entry.get("search_method") or "").strip().lower()
    if method and method not in VALID_SEARCH_METHODS:
        return (
            f"invalid search_method '{entry.get('search_method')}' "
            f"(allowed: {', '.join(sorted(VALID_SEARCH_METHODS))})"
        )
    status = str(entry.get("status") or "").strip().lower()
    if status != "exhausted_negative":
        return None
    if method in CONTROL_REQUIRED_METHODS:
        ctrl = str(entry.get("positive_control") or "").strip()
        if not ctrl:
            return (
                f"status='exhausted_negative' with search_method='{method}' requires a non-empty "
                "'positive_control' (a known name/record verified in the same source with the same query method; "
                "if the control also fails, log status='partial_band' or 'access_blocked')"
            )
    elif check_inferred and not method:
        blob = " ".join(str(entry.get(k) or "") for k in ("series", "scope", "notes"))
        has_negated_visual = bool(re.search(r"\b(?:not|never|no|without)\s+(?:yet\s+)?(?:visually\s+read|page[- ]?by[- ]?page)\b", blob, re.I))
        has_visual = bool(_VISUAL_FULL_READ_RE.search(blob)) and not has_negated_visual
        if re.search(r"\b(?:indexed\s+search|full[- ]?text\s+search|ocr\s+search|api\s+query)\b", blob, re.I) and not has_visual:
            ctrl = str(entry.get("positive_control") or "").strip()
            if not ctrl:
                return (
                    "status='exhausted_negative' on an indexed/OCR/API query requires 'search_method' and a "
                    "non-empty 'positive_control' (Tracery canary rule: verify a known name in the same collection)"
                )
    return None


def refusal_contradiction(entry: dict, *, http_status: int | None = None, body: bytes | str = "") -> str | None:
    """Block logging a bot-challenge, login wall, paywall, rate limit, or server error as negative coverage."""
    status = str(entry.get("status") or "").strip().lower()
    if status not in {"exhausted_negative", "gap_confirmed"}:
        return None
    kind = str(entry.get("refusal_kind") or "").strip().lower()
    if kind:
        return (
            f"status='{status}' contradicts refusal_kind='{kind}': a refusal/block/error is never "
            "a negative search; log status='access_blocked' instead"
        )
    eff_status = http_status if http_status is not None else entry.get("http_status")
    if eff_status is not None or body:
        from genealogy_harness.engine.open_archives import detect_refusal

        ref = detect_refusal(status=int(eff_status) if eff_status is not None else None, body=body)
        if ref["is_refusal"]:
            return (
                f"status='{status}' contradicts detected refusal ({ref['kind']}: {ref['reason']}): "
                "a refusal/block/error is never a negative search; log status='access_blocked' instead"
            )
    return None


def negative_evidence_contradiction(entry: dict) -> str | None:
    """Return an error message if an exhausted_negative/gap_confirmed entry describes OCR/triage screening instead of visual full reading, contradicts a refusal, or lacks a required positive control."""
    ref_err = refusal_contradiction(entry)
    if ref_err:
        return ref_err
    ctrl_err = missing_positive_control_error(entry)
    if ctrl_err:
        return ctrl_err
    status = str(entry.get("status") or "").strip().lower()
    if status not in {"exhausted_negative", "gap_confirmed"}:
        return None
    blob = f"{entry.get('scope', '')} {entry.get('notes', '')}"
    m = _SCREENING_ONLY_RE.search(blob)
    if not m:
        return None
    if _VISUAL_FULL_READ_RE.search(blob):
        return None
    return (
        f"status='{status}' contradicts screening-only scope ('{m.group(0)}'): "
        "OCR/contact-sheet/thumbnail/spot-check screens have non-zero false-negative rates and "
        "must use status='partial_band' (or read every page visually and state so explicitly)"
    )


def load_registry(path=DEFAULT_PATH):
    path = Path(path)
    if not path.is_file():
        return {"schema_version": 1, "entries": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError(f"{path}: expected object with 'entries' list")
    return data


def save_registry(data, path=DEFAULT_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.parent / f".{path.name}.lock"
    with _exclusive_lock(lock_path):
        tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
        try:
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def validate_registry(path=DEFAULT_PATH):
    return validate_data(load_registry(path))


def validate_data(data):
    seen = set()
    for idx, entry in enumerate(data["entries"]):
        if not isinstance(entry, dict):
            raise ValueError(f"search-coverage entry #{idx} is not an object")
        missing = sorted(REQUIRED_FIELDS - entry.keys())
        if missing:
            raise ValueError(
                f"search-coverage entry {entry.get('id', idx)} missing fields: {', '.join(missing)} "
                f"(required: {', '.join(sorted(REQUIRED_FIELDS))}; allowed statuses: {', '.join(sorted(VALID_STATUSES))})"
            )
        eid = entry["id"]
        if not re.match(r"^COV-\d{3,}$", str(eid)):
            raise ValueError(f"search-coverage entry ID '{eid}' must match COV-NNN")
        if eid in seen:
            raise ValueError(f"Duplicate search-coverage entry ID: {eid}")
        seen.add(eid)
        if entry["status"] not in VALID_STATUSES:
            raise ValueError(
                f"{eid}: invalid status '{entry['status']}' (allowed: {', '.join(sorted(VALID_STATUSES))})"
            )
        if not isinstance(entry["names_checked"], list) or not entry["names_checked"]:
            raise ValueError(f"{eid}: names_checked must be a non-empty list")
        for field in ("repository", "locality", "series", "years", "scope", "checked_date", "run_id"):
            if not str(entry[field]).strip():
                raise ValueError(f"{eid}: field '{field}' must be non-empty")
        ctrl_err = missing_positive_control_error(entry)
        if ctrl_err:
            raise ValueError(f"{eid}: {ctrl_err}")
    return len(data["entries"])


def next_id(entries):
    nums = [int(m.group(1)) for e in entries if (m := re.match(r"^COV-(\d+)$", str(e.get("id", ""))))]
    return f"COV-{(max(nums) + 1) if nums else 1:03d}"


def matches(entry, query=None, locality=None, repository=None, series=None, archival_id=None, name=None, status=None):
    if status and entry.get("status") != status:
        return False
    if locality and locality.lower() not in entry.get("locality", "").lower():
        return False
    if repository and repository.lower() not in entry.get("repository", "").lower():
        return False
    if series and series.lower() not in entry.get("series", "").lower():
        return False
    if archival_id:
        aid = archival_id.lower()
        hay = " ".join(
            [str(entry.get("archival_id", "")), str(entry.get("url", "")), str(entry.get("scope", ""))]
        ).lower()
        if aid not in hay:
            return False
    if name:
        needle = name.lower()
        names = [str(n).lower() for n in entry.get("names_checked", [])]
        if not any(needle in n for n in names) and needle not in str(entry.get("notes", "")).lower():
            return False
    if query:
        blob = json.dumps(entry, ensure_ascii=False).lower()
        for token in query.lower().split():
            if token not in blob:
                return False
    return True


def format_entry(entry):
    aid = f" [{entry['archival_id']}]" if entry.get("archival_id") else ""
    sources = f" | sources: {', '.join(entry['source_ids'])}" if entry.get("source_ids") else ""
    lines = [
        f"- **{entry['id']}** `{entry['status'].upper()}` — {entry['locality']} | {entry['repository']} | {entry['series']} ({entry['years']}){aid}",
        f"  - Names: {', '.join(entry['names_checked'])}",
        f"  - Scope: {entry['scope']}",
        f"  - Checked: {entry['checked_date']} (`{entry['run_id']}`){sources}",
    ]
    if entry.get("search_method") or entry.get("positive_control"):
        meta_bits = []
        if entry.get("search_method"):
            meta_bits.append(f"method=`{entry['search_method']}`")
        if entry.get("positive_control"):
            meta_bits.append(f"control: {entry['positive_control']}")
        lines.append(f"  - Verification: {' | '.join(meta_bits)}")
    if entry.get("notes"):
        lines.append(f"  - Notes: {entry['notes']}")
    return "\n".join(lines)


def cmd_check(args):
    data = load_registry(args.file)
    hits = [
        e for e in data["entries"]
        if matches(
            e,
            query=args.query,
            locality=args.locality,
            repository=args.repository,
            series=args.series,
            archival_id=args.archival_id,
            name=args.name,
            status=args.status,
        )
    ]
    if args.json:
        print(json.dumps(hits, indent=2, ensure_ascii=False))
        return
    if not hits:
        print("No prior exhaustive search coverage logged matching those filters.")
        return
    print(f"Found {len(hits)} logged coverage record(s):")
    for entry in hits:
        print(format_entry(entry))


def cmd_add(args):
    with _exclusive_lock(Path(args.file).parent / ".registry-transaction.lock"):
        return _add_locked(args)


def _add_locked(args):
    data = load_registry(args.file)
    eid = args.id or next_id(data["entries"])
    existing = next((e for e in data["entries"] if e.get("id") == eid), None)
    entry = dict(existing) if existing is not None else {}
    entry.update({
        "id": eid,
        "repository": args.repository.strip(),
        "locality": args.locality.strip(),
        "series": args.series.strip(),
        "years": args.years.strip(),
        "names_checked": [n.strip() for n in args.names.split(",") if n.strip()],
        "status": args.status,
        "scope": args.scope.strip(),
        "checked_date": args.checked_date or entry.get("checked_date") or date.today().isoformat(),
        "run_id": args.run_id.strip(),
    })
    archival_id = (args.archival_id or "").strip()
    if archival_id or existing is None:
        entry["archival_id"] = archival_id
    sources = [s.strip() for s in (args.sources or "").split(",") if s.strip()]
    if sources or existing is None:
        entry["source_ids"] = sources
    notes = (args.notes or "").strip()
    if notes or existing is None:
        entry["notes"] = notes
    url = (getattr(args, "url", None) or "").strip()
    if url:
        entry["url"] = url
    people_raw = getattr(args, "people", None)
    if people_raw is not None:
        people = [p.strip() for p in people_raw.split(",") if p.strip()]
        if people:
            entry["people"] = people
    search_method = (getattr(args, "search_method", None) or "").strip()
    if search_method:
        entry["search_method"] = search_method
    positive_control = (getattr(args, "positive_control", None) or "").strip()
    if positive_control:
        entry["positive_control"] = positive_control
    http_status = getattr(args, "http_status", None)
    body_file = getattr(args, "body_file", None)
    body_bytes = Path(body_file).expanduser().read_bytes()[:60_000] if body_file else b""
    if http_status is not None or body_bytes:
        from genealogy_harness.engine.open_archives import detect_refusal

        ref = detect_refusal(status=http_status, body=body_bytes)
        if ref["is_refusal"]:
            if entry["status"] in ("exhausted_negative", "gap_confirmed"):
                raise ValueError(
                    f"{eid}: status='{entry['status']}' contradicts detected refusal "
                    f"({ref['kind']}: {ref['reason']}); log status='access_blocked' instead"
                )
            if entry["status"] == "access_blocked":
                entry["refusal_kind"] = ref["kind"]
    level = getattr(args, "evidence_level", None)
    if entry["status"] in ("exhausted_negative", "gap_confirmed"):
        eff_level = level or entry.get("evidence_level")
        if eff_level != "full_read":
            raise ValueError("Negative coverage requires --evidence-level full_read")
        entry["evidence_level"] = "full_read"
        contra = negative_evidence_contradiction(entry)
        if contra:
            raise ValueError(f"{eid}: {contra}")
    elif level:
        entry["evidence_level"] = level
    check_local_refs(entry, args.file)
    replaced = False
    new_entries = []
    for row in data["entries"]:
        if row.get("id") == eid:
            new_entries.append(entry)
            replaced = True
        else:
            new_entries.append(row)
    if not replaced:
        new_entries.append(entry)
    data["entries"] = new_entries
    validate_data(data)
    save_registry(data, args.file)
    print(f"Recorded {eid}: {entry['locality']} | {entry['series']} ({entry['years']}) [{entry['status']}]")


def cmd_validate(args):
    count = validate_registry(args.file)
    print(f"Validated {count} search-coverage entries in {Path(args.file).relative_to(ROOT) if Path(args.file).is_relative_to(ROOT) else args.file}")


def cmd_stats(args):
    data = load_registry(args.file)
    counts = {}
    for e in data["entries"]:
        counts[e["status"]] = counts.get(e["status"], 0) + 1
    print(f"Total coverage entries: {len(data['entries'])}")
    for st in sorted(counts):
        print(f"  - {st}: {counts[st]}")


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", default=str(DEFAULT_PATH), help="Path to search-coverage.json")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Check whether a locality/series/register/name was already searched")
    p_check.add_argument("query", nargs="?", default=None, help="Free-text keywords (all must match)")
    p_check.add_argument("--locality", default=None)
    p_check.add_argument("--repository", default=None)
    p_check.add_argument("--series", default=None)
    p_check.add_argument("--id", dest="archival_id", default=None, help="Archival unit ID, ARK, or filename")
    p_check.add_argument("--name", "--surname", dest="name", default=None, help="Surname or person checked")
    p_check.add_argument("--status", choices=sorted(VALID_STATUSES), default=None)
    p_check.add_argument("--json", action="store_true")
    p_check.set_defaults(func=cmd_check)

    p_list = sub.add_parser("list", help="List all coverage entries")
    p_list.add_argument("--locality", default=None)
    p_list.add_argument("--status", choices=sorted(VALID_STATUSES), default=None)
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(
        func=lambda a: cmd_check(
            argparse.Namespace(
                file=a.file,
                query=None,
                locality=a.locality,
                repository=None,
                series=None,
                archival_id=None,
                name=None,
                status=a.status,
                json=a.json,
            )
        )
    )

    p_add = sub.add_parser("add", help="Add or update a search-coverage entry (integrator only on main)")
    p_add.add_argument("--id", default=None, help="Explicit COV-NNN ID (auto-assigned if omitted)")
    p_add.add_argument("--repository", required=True)
    p_add.add_argument("--locality", required=True)
    p_add.add_argument("--series", required=True)
    p_add.add_argument("--years", required=True)
    p_add.add_argument("--archival-id", default="")
    p_add.add_argument("--names", required=True, help="Comma-separated surnames/people checked")
    p_add.add_argument("--status", required=True, choices=sorted(VALID_STATUSES))
    p_add.add_argument("--evidence-level", choices=("full_read", "unread", "unreadable", "sheet_triage"))
    p_add.add_argument(
        "--search-method",
        choices=sorted(VALID_SEARCH_METHODS),
        default=None,
        help="Search modality; indexed_query / api_query / full_text_ocr require --positive-control on exhausted_negative",
    )
    p_add.add_argument(
        "--positive-control",
        "--control",
        dest="positive_control",
        default=None,
        help="Known name/record verified in the same source with the same query method (required for indexed/API negative results)",
    )
    p_add.add_argument("--scope", required=True, help="Exact registers, years, pages, or frames inspected")
    p_add.add_argument("--run-id", required=True)
    p_add.add_argument("--sources", default="", help="Comma-separated S### source IDs")
    p_add.add_argument("--url", default=None, help="Optional collection or record URL (preserved on update if omitted)")
    p_add.add_argument("--people", default=None, help="Optional comma-separated canonical person IDs (preserved on update if omitted)")
    p_add.add_argument("--checked-date", default=None)
    p_add.add_argument("--http-status", type=int, default=None, help="Optional HTTP status returned by the archive (refusals cannot log exhausted_negative)")
    p_add.add_argument("--body-file", default=None, help="Optional saved HTML/response file to check for captcha/login/block refusals")
    p_add.add_argument("--notes", default="")
    p_add.set_defaults(func=cmd_add)

    p_val = sub.add_parser("validate", help="Validate project/search-coverage.json")
    p_val.set_defaults(func=cmd_validate)

    p_stats = sub.add_parser("stats", help="Show summary counts by coverage status")
    p_stats.set_defaults(func=cmd_stats)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as err:
        sys.exit(str(err))
