"""Shared proposal contract for staging, planning, verification and application."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re

OPERATIONS = (
    "add_sources", "update_sources", "add_people", "update_people", "add_relationships",
    "update_relationships", "remove_relationships", "merge_people", "add_coverage", "update_coverage",
    "add_disambiguations", "add_hypotheses", "update_hypotheses", "add_ceilings", "add_leads", "close_leads",
)
METADATA = {"run_id", "author", "description", "schema_version", "notes", "requires_review"}
UPDATE_KEYS = {
    "update_people": {"id", "name", "summary", "living", "sex", "branch", "remove_fields",
                      "add_sources", "replace_sources", "events", "add_aliases", "remove_aliases", "add_events"},
    "update_relationships": {"type", "parent", "child", "person1", "person2", "note", "append_note", "status",
                             "basis", "identity_basis", "parent_kind", "sibling_kind", "add_sources", "replace_sources"},
    "update_sources": {"id", "path", "title", "review", "source_grade", "independence_group", "sha256", "notes", "url", "date"},
    # Prose and provenance only. A coverage CLAIM - status, years, series, repository,
    # locality, names_checked, evidence_level - is never editable after integration,
    # because loosening one after the fact is how an unread band becomes an
    # "exhausted" one without anybody re-reading a page. tree_patch enforces the same
    # set; this is the shape gate that rejects the key before it reaches the applier.
    "update_coverage": {"id", "notes", "scope", "title", "summary", "person_ids", "source_ids"},
    "update_hypotheses": {"id", "status", "summary", "notes", "statement", "resolution",
                          "supporting_sources", "contradicting_sources",
                          "add_supporting_sources", "add_contradicting_sources", "updated_date"},
}
DELTA_NAMES = ("proposed-delta.json", "delta.json", "patch.json")


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def validate_shape(delta):
    if not isinstance(delta, dict):
        raise ValueError("Expected a proposal object")
    unknown = set(delta).difference(OPERATIONS, METADATA)
    if unknown:
        raise ValueError(f"Unsupported patch keys: {sorted(unknown)}. Use update_people[].add_events for events.")
    for key in OPERATIONS:
        rows = delta.get(key, [])
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise ValueError(f"{key} must be a list of objects")
        if key.startswith("update_") and any(set(row) <= {"id", "type", "person1", "person2", "parent", "child"} for row in rows):
            raise ValueError(f"{key} requires a change")
        if key in UPDATE_KEYS:
            for r in rows:
                if key in ("update_people", "update_relationships") and "replace_sources" in r:
                    refs = r["replace_sources"]
                    if (not isinstance(refs, dict) or not refs
                            or not all(isinstance(s, str) and s.strip() for s in (*refs, *refs.values()))
                            or set(refs).intersection(refs.values())
                            or set(refs).intersection(r.get("add_sources", []))):
                        raise ValueError("replace_sources requires distinct old and new citation IDs")
                if key == "update_people" and "remove_aliases" in r:
                    names = r["remove_aliases"]
                    if (not isinstance(names, list) or not names
                            or not all(isinstance(n, str) and n.strip() for n in names)
                            or len(set(names)) != len(names)):
                        raise ValueError("remove_aliases requires distinct non-empty strings")
                    if any(n in r.get("add_aliases", []) for n in names):
                        raise ValueError("Cannot add and remove the same alias")
                if key == "update_relationships":
                    if "note" in r and "append_note" in r:
                        raise ValueError("update_relationships cannot specify both 'note' and 'append_note'")
                    if "append_note" in r and (not isinstance(r["append_note"], str) or not r["append_note"].strip()):
                        raise ValueError("update_relationships.append_note must be a non-empty string")
                extra = set(r) - UPDATE_KEYS[key]
                if extra:
                    raise ValueError(f"Unsupported {key} fields: {sorted(extra)}")


def counts(delta):
    return {key: len(delta[key]) for key in OPERATIONS if delta.get(key)}


def mutations(delta):
    return Counter((key, digest(row)) for key in OPERATIONS for row in delta.get(key, []))


DISPUTED_READING = re.compile(r"\bdisputed (?:reading|transcription)\b", re.I)
_NEGATOR = re.compile(
    r"\b(?:no|not|none|nothing|never|neither|nor|without|zero|free\s+of|absent"
    r"|lacks?|lacking)\b[^.;:\n]*$",
    re.I,
)
_CLAUSE_BREAK = re.compile(r",\s+(?:but|yet|though|although|while|whereas|however)\b", re.I)


def has_disputed_reading(text: str) -> bool:
    """True when `text` asserts a disputed reading, rather than denying one."""
    if not text:
        return False
    for match in DISPUTED_READING.finditer(text):
        lead = text[:match.start()]
        starts = [lead.rfind(c) + 1 for c in ".;:\n"]
        breaks = [m.end() for m in _CLAUSE_BREAK.finditer(lead)]
        clause = lead[max(starts + breaks + [0]):]
        if not _NEGATOR.search(clause):
            return True
    return False


def consequential(delta, report=""):
    if any(row.get("replace_sources") for key in ("update_people", "update_relationships")
           for row in delta.get(key, [])):
        return True
    if any(row.get("remove_aliases") for row in delta.get("update_people", [])):
        return True
    # Closing a search suppresses future work, even without a parent edit.
    if delta.get("add_ceilings") or delta.get("merge_people") or delta.get("requires_review"):
        return True
    if re.search(r"(?im)^Second reading required\b", report) or has_disputed_reading(report):
        return True
    # Upgrading an existing source to primary_original changes downstream evidence warrant.
    if any(str(row.get("source_grade") or "").strip().lower() == "primary_original"
           for row in delta.get("update_sources", [])):
        return True
    for key in ("add_relationships", "update_relationships", "remove_relationships"):
        for row in delta.get(key, []):
            if row.get("type", "parent") != "parent":
                continue
            if key == "remove_relationships" or (
                key == "update_relationships"
                and any(f in row for f in ("parent_kind", "basis", "identity_basis"))
            ):
                return True
            if key == "add_relationships" or "status" in row:
                if row.get("status") not in ("candidate", "disputed", "provisional_identity"):
                    return True
    return False


_PROVIDER_PATTERNS = (
    ("opencode", r"(?:opencode|deepseek|qwen)"),
    ("codex", r"(?:codex|openai|gpt-[0-9]+|cx)"),
    ("claude", r"(?:claude|anthropic|opus|sonnet|haiku|fable|cl)"),
    ("gemini", r"(?:gemini|gem|agy|antigravity|neon|carbon|helium|hydrogen)"),
)


def _match_earliest_provider(text):
    low = f" {str(text or '').lower()} "
    best = None  # (start_index, priority_index, provider)
    for prio, (provider, pattern) in enumerate(_PROVIDER_PATTERNS):
        m = re.search(rf"(?:^|[^a-z])({pattern})(?:[^a-z]|$)", low)
        if m:
            cand = (m.start(1), prio, provider)
            if best is None or cand < best:
                best = cand
    return best[2] if best else None


def detect_provider(label):
    """Name the model provider a run or reviewer label belongs to, or None when it is not stated.

    Strips parenthetical commentary (e.g. `(proposal author: codex)`) before falling back to the
    full string, and picks the earliest token match so compound labels like `opencode-codex-w1`
    resolve to the primary runner (`opencode`) rather than a fixed provider precedence list.
    """
    raw = str(label or "").strip()
    if not raw:
        return None
    primary = re.sub(r"\([^()]*\)", " ", raw).strip()
    if primary:
        found = _match_earliest_provider(primary)
        if found:
            return found
    return _match_earliest_provider(raw)


def author_provider_hint(delta, directory=None):
    """Combine author, run_id, and directory name for display/diagnostics."""
    parts = []
    if isinstance(delta, dict):
        for key in ("author", "run_id"):
            val = str(delta.get(key) or "").strip()
            if val:
                parts.append(val)
    if directory is not None:
        name = Path(directory).name
        if name:
            parts.append(name)
    return " ".join(parts)


def detect_author_provider(delta, directory=None):
    """Resolve the authoring provider in strict precedence: explicit author -> run_id -> directory name.

    Giving `delta['author']` precedence over `run_id` and `directory.name` ensures a Claude-authored
    proposal inside a coordinator-named `codex-wave-1` run still resolves to `claude`.
    """
    candidates = []
    if isinstance(delta, dict):
        for key in ("author", "run_id"):
            val = str(delta.get(key) or "").strip()
            if val:
                candidates.append(val)
    if directory is not None:
        name = Path(directory).name
        if name:
            candidates.append(name)
    for cand in candidates:
        prov = detect_provider(cand)
        if prov:
            return prov
    return None


# NOTE: the "todo" screen is deliberately NOT case-insensitive on the bare word.
# Many Spanish-language civil acts contain "Todo lo cual presenciaron
# como testigos" and "de todo ello, como Secretario, certifico", so a case-insensitive
# \btodo\b made it impossible for a faithful Spanish literal reading to pass this gate,
# and reported the failure as an unfinished review. A real marker is uppercase TODO,
# a line-initial to-do followed by a colon or end of line, or the hyphenated form.
REVIEW_PENDING = re.compile(
    r"(?m)("
    r"(?i:\b(?:not yet reviewed|awaiting review)\b|\[pending\]|<pending>"
    r"|^[ \t]*(?:status|disposition|review|integration disposition)[ \t]*:[ \t]*pending\b)"
    r"|\bTODO\b"
    r"|(?i:^[ \t]*(?:[-*>#]+[ \t]*)*to[ \t-]?do\b[ \t]*(?::|$))"
    r"|(?i:\bto-do\b)"
    r")"
)
_DISPOSITION = re.compile(r"(?i)\bIntegration\s+disposition\W*?:\W*([a-z_-]+)")
_REVIEWER = re.compile(r"(?im)^\W*(?:Reviewer|Verifier)\b\W*?:[ \t*`]*(\S.*?)[ \t*`]*$")


def dispositions(text):
    """Every integration disposition a reading states, in order and lower case.

    A reading done in batches states one per batch, and each speaks only for its own batch.
    """
    return [found.lower() for found in _DISPOSITION.findall(text or "")]


def recorded_reading(delta, directory):
    """Name the reading on file without treating it as approval of this revision."""
    review = directory / "second-reading.md" if directory else None
    if review is None or not review.is_file():
        return None
    text = review.read_text(encoding="utf-8", errors="replace")
    reviewers = list(dict.fromkeys(_REVIEWER.findall(text)))
    if not reviewers or any(name.startswith("<") for name in reviewers):
        return None
    return {"reviewer": "; ".join(reviewers), "dispositions": dispositions(text),
            "matches_proposal": digest(delta) in text}


def require_review(delta, directory):
    """Require a digest-bound independent decision. The author cannot sign as reviewer."""
    if directory is None:
        raise ValueError("Independent second-reading.md required beside the proposal")
    review = directory / "second-reading.md"
    if not review.is_file():
        raise ValueError("Missing independent second-reading.md")
    text = review.read_text(encoding="utf-8")
    if REVIEW_PENDING.search(text):
        raise ValueError("Second reading still pending")
    known_headers = r"(?:\*\*)?(?:Reviewer|Verifier|Date|Proposal SHA256|Evidence locator|Literal reading|Evaluation|Integration disposition)(?:\*\*)?"
    def field(key, *, allow_multiline=False, pattern=None, reject_pending=True):
        key_pat = pattern or key
        hdr_re = rf"(?im)^(?:\*\*)?{key_pat}(?:\*\*)?:(?:\*\*)?[ \t]*"
        inline_matches = re.findall(rf"{hdr_re}(.+?)\s*$", text)
        if allow_multiline:
            # Match either inline value or a Markdown block starting on the next line
            # (stopping before the next recognized header). Still requires exactly one header.
            header_matches = list(re.finditer(rf"{hdr_re}(.*)$", text))
            if len(header_matches) != 1:
                raise ValueError(f"Second reading requires one {key} field")
            val = header_matches[0].group(1).strip()
            if not val:
                rest = text[header_matches[0].end():]
                block_lines = []
                for line in rest.splitlines():
                    if re.match(rf"(?i)^{known_headers}:[ \t]*", line):
                        break
                    if line.strip():
                        block_lines.append(line.strip())
                val = "\n".join(block_lines).strip()
            if not val:
                raise ValueError(f"Second reading requires one {key} field")
        else:
            if len(inline_matches) != 1 or not inline_matches[0].strip():
                raise ValueError(f"Second reading requires one {key} field")
            val = inline_matches[0].strip()
        if reject_pending and re.search(r"(?i)\bpending\b", val):
            raise ValueError("Second reading still pending")
        return val
    reviewer = field("Reviewer", pattern=r"(?:Reviewer|Verifier)")
    author = str(delta.get("author") or delta.get("run_id") or directory.name).strip()
    if reviewer.startswith("<") or reviewer.casefold() in {
        author.casefold(), directory.name.casefold(), str(delta.get("run_id", "")).casefold(),
        "unknown", "self", "n/a", "none", "-", "reviewer"
    }:
        raise ValueError("Second reading requires a distinct reviewer")
    author_provider = detect_author_provider(delta, directory)
    reviewer_provider = detect_provider(reviewer)
    if delta.get("add_ceilings") and (not author_provider or not reviewer_provider):
        raise ValueError("Ceiling review requires identifiable author and reviewer providers")
    if author_provider and reviewer_provider and author_provider == reviewer_provider:
        raise ValueError(
            f"Second reading must come from a different model provider (author and reviewer are both "
            f"{author_provider}). One company's model checking its own reading repeats its own blind "
            f"spots, so a consequential change needs a genuinely independent reader."
        )
    expected_sha = digest(delta)
    found_sha = field("Proposal SHA256")
    if found_sha != expected_sha:
        raise ValueError(
            f"Second reading is for another proposal revision "
            f"(expected Proposal SHA256: {expected_sha}, found: {found_sha})"
        )
    disp = field("Integration disposition")
    if disp.lower() != "verified":
        raise ValueError(
            f"Independent review has not verified this revision (got {disp!r}; required: 'verified')"
        )
    ev_loc = field("Evidence locator", allow_multiline=True, reject_pending=True)
    if ev_loc.startswith("<") or ev_loc.lower() in {"none", "n/a", "unknown", "unread", "-"}:
        raise ValueError("Missing Evidence locator")
    # Allow verbatim historical prose containing "pending" (e.g. "suit pending in Orphans Court")
    # in Literal reading, while blocking any placeholder starting with "pending" (e.g. "pending scan").
    lit_read = field("Literal reading", allow_multiline=True, reject_pending=False)
    if (
        lit_read.startswith("<")
        or lit_read.lower() in {"none", "n/a", "unknown", "unread", "-", "pending"}
        or re.match(r"(?i)^pending\b", lit_read.strip())
    ):
        raise ValueError("Second reading still pending" if re.match(r"(?i)^pending\b", lit_read.strip()) else "Missing Literal reading")
    return reviewer


def verify_bundle(delta, proposal_path, mark_dirs):
    """Return a per-directory receipt only for operations actually in the submitted batch."""
    receipts = {}
    remaining = mutations(delta)
    primary = Path(proposal_path).resolve() if proposal_path else None
    if primary and digest(json.loads(primary.read_text(encoding="utf-8"))) != digest(delta):
        raise ValueError("Proposal changed since loading")
    directory = primary.parent if primary else None
    def check(current, folder):
        report = folder / "report.md" if folder else None
        body = report.read_text(encoding="utf-8") if report and report.is_file() else ""
        if consequential(current, body):
            return require_review(current, folder)
        return None
    reviewer = check(delta, directory)
    for folder in dict.fromkeys(Path(d).resolve() for d in mark_dirs or []):
        files = [folder / name for name in DELTA_NAMES if (folder / name).is_file()]
        if directory == folder:
            if files and files != [primary]:
                raise ValueError(f"Ambiguous proposal for receipt in {folder}")
            path, data, signer = primary, delta, reviewer
        else:
            if len(files) != 1:
                raise ValueError(f"Expected exactly one constituent proposal in {folder}")
            path = files[0]
            data = json.loads(path.read_text(encoding="utf-8"))
            validate_shape(data)
            included = mutations(data)
            if included - remaining:
                raise ValueError(f"Unapplied constituent operations in {folder}")
            remaining.subtract(included)
            signer = check(data, folder)
        if path is None:
            raise ValueError(f"Missing proposal file path for receipt in {folder}")
        receipts[folder] = {"proposal_sha256": digest(data), "patch_file": path.name,
                            "operation_counts": counts(data), "reviewer": signer}
        # A proposal reviewed down to a lower grade no longer needs a signature, so its
        # reviewer would otherwise vanish from the receipt.
        if signer is None and (reading := recorded_reading(data, folder)):
            receipts[folder]["second_reading"] = reading
    return receipts


def check_refs(row, people, sources):
    for key, known in (("people", people), ("person_ids", people), ("distinct_from_person_ids", people),
                       ("source_ids", sources), ("supporting_sources", sources), ("contradicting_sources", sources)):
        if key not in row or known is None:
            continue
        if not isinstance(row[key], list) or not all(isinstance(x, str) for x in row[key]):
            raise ValueError(f"{key} must be a list of IDs")
        missing = set(row[key]).difference(known)
        if missing:
            raise ValueError(f"{row.get('id', '?')} unresolved {key}: {sorted(missing)}")


def check_local_refs(row, path):
    family = Path(path).resolve().parent.parent / "family"
    def ids(filename, key):
        f = family / filename
        if f.is_file():
            return {x["id"] for x in json.loads(f.read_text(encoding="utf-8"))[key]}
        return None
    check_refs(row, ids("tree.json", "people"), ids("sources.json", "sources"))
