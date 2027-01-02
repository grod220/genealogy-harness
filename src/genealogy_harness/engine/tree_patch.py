"""Atomic structured JSON patch integrator for canonical genealogy files.

Applies a compact verified delta JSON (new sources, people, updates, relationships,
search-coverage entries, disambiguations, hypotheses) cleanly without loading 900 KB
JSON monoliths into LLM context, and runs tree_audit.py BEFORE committing to disk.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from genealogy_harness.filelock import exclusive_lock
from genealogy_harness.engine import integrity
from datetime import date
import difflib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from uuid import uuid4

from disambiguate import load_data as load_dis, next_id as next_dis_id, save_data as save_dis, validate as val_dis
from epistemic import (
    RUBRIC_COMPACT_LINES,
    SCHEMA_VERSION as EPISTEMIC_SCHEMA_VERSION,
    VALID_BASES,
    VALID_STATUSES,
    is_placeholder_independence_group,
    normalize_epistemic,
)
from hypotheses import VALID_STATUSES as HYP_VALID_STATUSES, load_data as load_hyp, next_id as next_hyp_id, save_data as save_hyp, validate as val_hyp
from search_log import (
    REQUIRED_FIELDS as COV_REQUIRED_FIELDS,
    VALID_STATUSES as COV_VALID_STATUSES,
    load_registry as load_cov,
    negative_evidence_contradiction,
    next_id as next_cov_id,
    save_registry as save_cov,
    validate_registry as val_cov,
)
from task_claim import claim_health, claim_mutex, claim_store, read_claim
from tree_audit import VALID_SOURCE_GRADES, audit_source_grades, audit_tree

from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
ROOT = _resolve_archive_root()

CANONICAL_SOURCE_TYPES: frozenset[str] = frozenset({
    "civil register",
    "parish register",
    "published parish transcription",
    "census",
    "civil register processetto",
    "original newspaper",
    "original photograph",
    "original probate record",
    "original immigration manifest",
    "original military record",
    "original notarial / land record",
    "original archival / government record",
    "original gravestone / cemetery record",
    "dna analysis",
    "family recollection",
    "published transcription / index",
    "cemetery memorial / index",
    "secondary compilation / index",
})

SOURCE_TYPE_HINTS: dict[str, tuple[str, ...]] = {
    "civil certificate": ("civil register",),
    "civil vital record": ("civil register",),
    "civil birth": ("civil register",),
    "civil birth record": ("civil register",),
    "civil death": ("civil register",),
    "civil death record": ("civil register",),
    "civil marriage": ("civil register",),
    "civil marriage record": ("civil register",),
    "civil record": ("civil register",),
    "civil": ("civil register",),
    "birth certificate": ("civil register",),
    "death certificate": ("civil register",),
    "marriage certificate": ("civil register",),
    "vital record": ("civil register",),
    "vital certificate": ("civil register",),
    "processetto": ("civil register processetto",),
    "processetti": ("civil register processetto",),
    "allegati": ("civil register processetto",),
    "marriage packet": ("civil register processetto",),
    "parish": ("parish register",),
    "church record": ("parish register",),
    "baptismal register": ("parish register",),
    "baptism record": ("parish register",),
    "marriage register": ("parish register", "civil register"),
    "burial register": ("parish register",),
    "parish transcription": ("published parish transcription",),
    "newspaper": ("original newspaper",),
    "newspaper clipping": ("original newspaper",),
    "newspaper article": ("original newspaper",),
    "obituary": ("original newspaper",),
    "clipping": ("original newspaper",),
    "photo": ("original photograph",),
    "photograph": ("original photograph",),
    "portrait": ("original photograph",),
    "yearbook": ("original photograph", "original archival / government record"),
    "yearbook photo": ("original photograph",),
    "family photo": ("original photograph",),
    "will": ("original probate record",),
    "probate": ("original probate record",),
    "estate": ("original probate record",),
    "testament": ("original probate record",),
    "manifest": ("original immigration manifest",),
    "passenger list": ("original immigration manifest",),
    "ship manifest": ("original immigration manifest",),
    "immigration": ("original immigration manifest",),
    "naturalization": ("original archival / government record", "original immigration manifest"),
    "passport": ("original archival / government record",),
    "passport application": ("original archival / government record",),
    "military": ("original military record",),
    "draft card": ("original military record",),
    "draft registration": ("original military record",),
    "service record": ("original military record",),
    "notarial": ("original notarial / land record",),
    "notary": ("original notarial / land record",),
    "deed": ("original notarial / land record",),
    "land record": ("original notarial / land record",),
    "catasto": ("original notarial / land record", "original archival / government record"),
    "archival": ("original archival / government record",),
    "government record": ("original archival / government record",),
    "consular record": ("original archival / government record",),
    "city directory": ("original archival / government record",),
    "school record": ("original archival / government record",),
    "directory": ("original archival / government record",),
    "gravestone": ("original gravestone / cemetery record",),
    "headstone": ("original gravestone / cemetery record",),
    "tombstone": ("original gravestone / cemetery record",),
    "cemetery": ("original gravestone / cemetery record", "cemetery memorial / index"),
    "find a grave": ("cemetery memorial / index",),
    "findagrave": ("cemetery memorial / index",),
    "memorial": ("cemetery memorial / index",),
    "dna": ("dna analysis",),
    "gedmatch": ("dna analysis",),
    "oral history": ("family recollection",),
    "interview": ("family recollection",),
    "testimony": ("family recollection",),
    "index": ("published transcription / index", "secondary compilation / index"),
    "transcription": ("published transcription / index", "published parish transcription"),
    "member tree": ("secondary compilation / index",),
    "ancestry tree": ("secondary compilation / index",),
}


def suggest_canonical_source_types(raw_type: str, max_suggestions: int = 3) -> list[str]:
    """Return ranked canonical source-type suggestions for an unfamiliar label (FRIC-053)."""
    norm = re.sub(r"[^a-z0-9]+", " ", str(raw_type or "").lower()).strip()
    if not norm:
        return []
    suggestions: list[str] = []

    def add(candidate: str) -> None:
        if candidate in CANONICAL_SOURCE_TYPES and candidate not in suggestions:
            suggestions.append(candidate)

    # 1. Exact synonym/alias match
    for cand in SOURCE_TYPE_HINTS.get(norm, ()):
        add(cand)

    # 2. Substring/token overlap against alias map & canonical types
    norm_tokens = set(norm.split())
    scored: list[tuple[int, str]] = []
    for alias, cands in SOURCE_TYPE_HINTS.items():
        alias_tokens = set(alias.split())
        if alias in norm or norm in alias:
            overlap = len(alias_tokens) + 2
        else:
            overlap = len(norm_tokens & alias_tokens)
        if overlap > 0:
            for cand in cands:
                scored.append((overlap, cand))
    for canon in sorted(CANONICAL_SOURCE_TYPES):
        canon_tokens = set(re.sub(r"[^a-z0-9]+", " ", canon).split()) - {"original", "record"}
        overlap = len(norm_tokens & canon_tokens)
        if overlap > 0:
            scored.append((overlap, canon))
    scored.sort(key=lambda item: (-item[0], item[1]))
    for _, cand in scored:
        add(cand)

    # 3. Fuzzy typo match against canonical type names
    for cand in difflib.get_close_matches(norm, sorted(CANONICAL_SOURCE_TYPES), n=max_suggestions, cutoff=0.55):
        add(cand)

    return suggestions[:max_suggestions]


def atomic_write_text(path: Path, text: str) -> None:
    """Write text to a temp file in the target directory and atomically replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def atomic_write_batch(writes: list[tuple[Path, str]]) -> None:
    """Stage all temp files first, then swap them in; roll back prior swaps if any replace fails."""
    if not writes:
        return
    staged: list[tuple[Path, Path, bytes | None]] = []
    swapped: list[tuple[Path, bytes | None]] = []
    try:
        for path, text in writes:
            path.parent.mkdir(parents=True, exist_ok=True)
            backup = path.read_bytes() if path.is_file() else None
            tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
            tmp.write_text(text, encoding="utf-8")
            staged.append((path, tmp, backup))
        for path, tmp, backup in staged:
            os.replace(tmp, path)
            swapped.append((path, backup))
    except BaseException:
        for path, backup in reversed(swapped):
            try:
                if backup is None:
                    path.unlink(missing_ok=True)
                else:
                    rb_tmp = path.parent / f".{path.name}.{uuid4().hex}.rollback"
                    rb_tmp.write_bytes(backup)
                    os.replace(rb_tmp, path)
            except OSError:
                pass
        raise
    finally:
        for _, tmp, _ in staged:
            tmp.unlink(missing_ok=True)


def find_source_by_path(sources: list[dict], rel_path: str) -> dict | None:
    """Safely look up a canonical source by relative path (handles sources without 'path', FRIC-024)."""
    needle = str(rel_path or "").strip()
    if not needle:
        return None
    for src in sources:
        if src.get("path") == needle:
            return src
    return None


def schema_reference() -> dict:
    """Return machine-readable schema reference for tree_patch.py delta payloads."""
    return {
        "top_level_keys": [
            "add_sources",
            "update_sources",
            "add_people",
            "update_people",
            "add_relationships",
            "update_relationships",
            "remove_relationships",
            "merge_people",
            "add_coverage",
            "update_coverage",
            "add_disambiguations",
            "add_hypotheses",
            "update_hypotheses",
            "add_ceilings",
            "add_leads",
            "close_leads",
        ],
        "add_sources": {
            "required": ["id (or 'auto')", "title", "type", "path OR url"],
            "optional": ["alias", "path", "url", "review", "source_grade", "independence_group", "sha256"],
            "path_rule": "\"path\" must point to a specific archived file (never a directory or trailing '/').",
            "review_rule": "\"review\": \"<string>\" (optional plain string only; never a dict, list, or null).",
            "independence_group_rule": "\"independence_group\": optional token shared by copies, mirrors, indexes, and transcripts of one originating record (never '?', 'unknown', or 'n/a').",
            "alias_rule": "To reference a newly added source (id='auto') elsewhere in the same patch (update_people.add_sources, events[].source, relationships[].sources), declare \"alias\": \"<token>\" on the add_sources item and use \"<token>\" in those references.",
            "valid_source_grades": sorted(VALID_SOURCE_GRADES),
            "canonical_types": sorted(CANONICAL_SOURCE_TYPES),
        },
        "update_sources": {
            "required": ["id"],
            "optional": ["title", "review", "source_grade", "independence_group", "sha256", "notes", "url", "date"],
            "review_rule": "\"review\": \"<string>\" (optional plain string only; never a dict, list, or null).",
            "valid_source_grades": sorted(VALID_SOURCE_GRADES),
        },
        "add_people": {
            "required": ["id", "name"],
            "event_rule": "Each event requires a singular 'source' string and v2 'status' (optional 'basis'); legacy v1 statuses are auto-normalized during transition.",
            "valid_event_statuses": list(VALID_STATUSES),
            "valid_bases": list(VALID_BASES),
        },
        "update_people": {
            "required": ["id"],
            "optional": sorted(integrity.UPDATE_KEYS["update_people"] - {"id"}),
            "source_ref_rule": "Entries in add_sources / add_events[].source must be existing canonical SNNN IDs or aliases declared in add_sources[].alias.",
        },
        "add_relationships": {
            "parent_required": ["type='parent'", "parent", "child", "status", "sources", "note (non-empty)"],
            "spouse_required": ["type='spouse'", "person1", "person2", "status", "sources"],
            "optional": ["basis", "identity_basis", "parent_kind", "sibling_kind"],
            "valid_identity_bases": ["direct_match", "inferred_same_person", "unlinked_name"],
            "valid_statuses": list(VALID_STATUSES),
            "valid_bases": list(VALID_BASES),
        },
        "update_relationships": {
            "parent_required": ["type='parent'", "parent", "child"],
            "spouse_required": ["type='spouse'", "person1", "person2"],
            "optional": sorted(integrity.UPDATE_KEYS["update_relationships"] - {"type", "parent", "child", "person1", "person2"}),
            "note_rule": "Prefer 'append_note' to preserve existing canonical caveats verbatim (idempotent); 'note' replaces the entire note and is mutually exclusive with 'append_note'.",
        },
        "update_coverage": {
            "required": ["id"],
            "optional": ["notes", "scope", "title", "summary", "person_ids", "source_ids"],
            "notes": (
                "Corrects the PROSE of an already-integrated coverage entry. A coverage CLAIM "
                "(status / years / series / repository / locality / names_checked / evidence_level) "
                "can never be changed here: re-run the sweep and add a new entry instead."
            ),
        },
        "add_coverage": {
            "required": sorted(COV_REQUIRED_FIELDS),
            "optional": [
                "evidence_level (full_read | sheet_triage | unreadable | unread)",
                "search_method (visual_full_read | indexed_query | api_query | full_text_ocr)",
                "positive_control (known name/record found in same source via same query; required when status='exhausted_negative' and search_method is indexed_query/api_query/full_text_ocr)",
            ],
            "defaults": {"id": "auto -> COV-NNN", "checked_date": "today (ISO)"},
            "valid_statuses": sorted(COV_VALID_STATUSES),
            "notes": "names_checked must be a non-empty list of strings; exhausted_negative/gap_confirmed require evidence_level='full_read'; indexed/API negative sweeps require positive_control.",
        },
        "add_hypotheses": {
            "defaults": {"id": "auto -> HYP-NNN", "updated_date": "today (ISO)"},
            "valid_statuses": sorted(HYP_VALID_STATUSES),
        },
        "update_hypotheses": {
            "required": ["id"],
            "optional": sorted(integrity.UPDATE_KEYS["update_hypotheses"] - {"id"}),
            "valid_statuses": sorted(HYP_VALID_STATUSES),
        },
        "add_ceilings": {
            "required": ["person_id", "state", "reason", "evidence_level"],
            "optional": ["request_ids", "reopen_when", "verified_date", "run_id", "band", "reviewer"],
            "valid_states": ["historical_floor", "offline_wall", "online_exhausted"],
        },
        "add_leads": {
            "required": ["title", "origin", "question", "next_action"],
            "defaults": {"id": "auto -> LEAD-NNN", "state": "inbox"},
        },
    }


def format_schema_text() -> str:
    ref = schema_reference()
    lines = [
        "tree_patch.py Delta JSON Schema Reference",
        f"- Top-level keys: {', '.join(ref['top_level_keys'])}",
        f"- add_sources required: {', '.join(ref['add_sources']['required'])}",
        f"  - review: {ref['add_sources']['review_rule']}",
        f"  - alias syntax: {ref['add_sources']['alias_rule']}",
        f"  - source_grade: {', '.join(ref['add_sources']['valid_source_grades'])}",
        f"  - --strict-types canonical types ({len(ref['add_sources']['canonical_types'])}): {', '.join(ref['add_sources']['canonical_types'])}",
        f"- update_sources required: {', '.join(ref['update_sources']['required'])}; optional: {', '.join(ref['update_sources']['optional'])} ({ref['update_sources']['review_rule']})",
        f"- add_people / events: {ref['add_people']['event_rule']}",
        f"- update_people optional keys: {', '.join(ref['update_people']['optional'])} ({ref['update_people']['source_ref_rule']})",
        f"- add_relationships (parent): {', '.join(ref['add_relationships']['parent_required'])}",
        f"  - valid statuses (Epistemic v{EPISTEMIC_SCHEMA_VERSION}): {', '.join(ref['add_relationships']['valid_statuses'])}",
        f"  - optional basis: {', '.join(ref['add_relationships']['valid_bases'])}",
        *RUBRIC_COMPACT_LINES,
        f"- add_coverage required: {', '.join(ref['add_coverage']['required'])}",
        f"  - valid statuses: {', '.join(ref['add_coverage']['valid_statuses'])}",
        f"  - note: {ref['add_coverage']['notes']}",
        f"- add_hypotheses valid statuses: {', '.join(ref['add_hypotheses']['valid_statuses'])}",
        f"- add_ceilings required: {', '.join(ref['add_ceilings']['required'])} (valid states: {', '.join(ref['add_ceilings']['valid_states'])})",
        f"- add_leads required: {', '.join(ref['add_leads']['required'])} (optional: id='auto', state='inbox')",
    ]
    return "\n".join(lines)


def next_source_number(sources: list[dict]) -> int:
    nums = [int(m.group(1)) for s in sources if (m := re.match(r"^S(\d+)$", str(s.get("id", ""))))]
    return (max(nums) + 1) if nums else 1


def next_lead_number(leads_text: str) -> int:
    nums = [int(m.group(1)) for m in re.finditer(r"(?m)^### LEAD-(\d+)\b", leads_text)]
    return (max(nums) + 1) if nums else 1


# ---------------------------------------------------------------------------
# FRIC-654: Cross-check newly added sources against open book/page leads
# ---------------------------------------------------------------------------

_BOOK_PAGE_LOCATOR_RE = re.compile(
    r"\b(?:deed\s+|will\s+|probate\s+|land\s+|court\s+|parish\s+|marriage\s+)?"
    r"(?:book|bk\.?|liber|vol(?:ume)?\.?|libro|register|reg\.?)\s+"
    r"(?P<book>[A-Za-z0-9]{1,8})\b"
    r"[^\n.;]{0,36}?"
    r"\b(?:pp?\.?|pages?|fols?\.?|folios?)\s*"
    r"(?P<p1>\d{1,5}[rv]?)"
    r"(?:\s*[-–—]\s*(?P<p2>\d{1,5}[rv]?))?\b",
    re.I,
)
_FILM_IMAGE_LOCATOR_RE = re.compile(
    r"\b(?P<kind>dgs|fhl)\s*(?P<film>\d{6,10})\b[^\n.;]{0,40}?\b(?:img|image|frame)s?\s*(?P<img1>\d{1,5})(?:\s*[-–—]\s*(?P<img2>\d{1,5}))?\b",
    re.I,
)
_LEAD_HEADER_RE = re.compile(r"(?m)^###\s+(LEAD-\d+)\s+[—-]\s+(.+?)\s*$")
_LEAD_STATE_RE = re.compile(r"(?m)^-\s+\*\*State:\*\*\s*`([^`]+)`")


def _expand_page_tokens(p1: str, p2: str | None) -> list[str]:
    a = p1.lower().strip()
    if not p2:
        return [a]
    b = p2.lower().strip()
    out = [a]
    if b != a:
        out.append(b)
    m1 = re.match(r"^(\d+)([rv]?)$", a)
    m2 = re.match(r"^(\d+)([rv]?)$", b)
    if m1 and m2:
        n1, n2 = int(m1.group(1)), int(m2.group(1))
        if n1 <= n2 and (n2 - n1) <= 10:
            for n in range(n1, n2 + 1):
                tok = str(n)
                if tok not in out:
                    out.append(tok)
    return out


def extract_book_page_locators(text: str) -> set[tuple[str, str]]:
    """Extract normalized `(book/film, page/image)` locators from source or lead prose (FRIC-654)."""
    if not text:
        return set()
    locs: set[tuple[str, str]] = set()
    for m in _BOOK_PAGE_LOCATOR_RE.finditer(text):
        bk = m.group("book").lower().strip(".")
        if bk in {"of", "the", "in", "on", "at", "to", "by", "and", "or", "no"}:
            continue
        for pg in _expand_page_tokens(m.group("p1"), m.group("p2")):
            locs.add((f"book:{bk}", f"p:{pg}"))
    for m in _FILM_IMAGE_LOCATOR_RE.finditer(text):
        kind = m.group("kind").lower()
        film = m.group("film").lstrip("0") or "0"
        for img in _expand_page_tokens(m.group("img1"), m.group("img2")):
            locs.add((f"{kind}:{film}", f"img:{img}"))
    return locs


def find_open_leads_matching_sources(
    added_sources: list[dict],
    leads_text: str,
    *,
    closing_lead_ids: set[str] | None = None,
) -> list[dict]:
    """Find open leads in research-leads.md naming the same book/page or film/image as newly added sources."""
    if not added_sources or not leads_text:
        return []
    closing = set(closing_lead_ids or ())
    headers = list(_LEAD_HEADER_RE.finditer(leads_text))
    if not headers:
        return []

    open_leads: list[tuple[str, str, str, set[tuple[str, str]]]] = []
    for idx, hm in enumerate(headers):
        lid = hm.group(1)
        if lid in closing:
            continue
        ltitle = hm.group(2).strip()
        start = hm.start()
        end = headers[idx + 1].start() if idx + 1 < len(headers) else len(leads_text)
        block = leads_text[start:end]
        sm = _LEAD_STATE_RE.search(block)
        lstate = sm.group(1).strip().lower() if sm else "inbox"
        if lstate in {"closed", "merged", "resolved"}:
            continue
        llocs = extract_book_page_locators(block)
        if llocs:
            open_leads.append((lid, ltitle, lstate, llocs))

    if not open_leads:
        return []

    matches: list[dict] = []
    for src in added_sources:
        sid = str(src.get("id") or "")
        stitle = str(src.get("title") or "")
        sblob = " ".join(
            str(src.get(k) or "") for k in ("title", "review", "notes", "citation", "path", "url")
        )
        slocs = extract_book_page_locators(sblob)
        if not slocs:
            continue
        for lid, ltitle, lstate, llocs in open_leads:
            overlap = sorted(slocs & llocs)
            if overlap:
                matches.append({
                    "source_id": sid,
                    "source_title": stitle[:160],
                    "lead_id": lid,
                    "lead_title": ltitle[:160],
                    "lead_state": lstate,
                    "matched_locators": [f"{a} {b}" for a, b in overlap[:5]],
                })
    return matches


_REL_STATUS_STRENGTH: dict[str, int] = {
    "verified": 90,
    "documented": 85,
    "confirmed": 80,
    "strongly_supported": 70,
    "probable": 60,
    "likely": 55,
    "record_reported": 50,
    "document_reported": 50,
    "family_reported": 40,
    "provisional_reading": 30,
    "provisional_identity": 25,
    "candidate": 20,
    "disputed": 10,
}


def _merge_duplicate_relationship(existing: dict, incoming: dict) -> dict:
    """Merge two repointed relationships sharing a canonical key without losing stronger proof or citations."""
    ex_rank = _REL_STATUS_STRENGTH.get(str(existing.get("status") or "").strip().lower(), 0)
    in_rank = _REL_STATUS_STRENGTH.get(str(incoming.get("status") or "").strip().lower(), 0)
    primary, secondary = (incoming, existing) if in_rank > ex_rank else (existing, incoming)
    merged = dict(primary)
    # Union sources preserving order
    sources: list[str] = []
    for src_list in (primary.get("sources") or [], secondary.get("sources") or []):
        for sid in src_list:
            if sid not in sources:
                sources.append(sid)
    if sources or "sources" in merged:
        merged["sources"] = sources
    # Preserve parent_kind / basis / identity_basis if absent on primary
    for field in ("parent_kind", "basis", "identity_basis"):
        if not merged.get(field) and secondary.get(field):
            merged[field] = secondary[field]
    # Preserve distinct proof notes
    p_note = str(primary.get("note") or "").strip()
    s_note = str(secondary.get("note") or "").strip()
    if s_note and s_note not in p_note:
        merged["note"] = f"{p_note}; {s_note}" if p_note else s_note
    return merged


def merge_person_records(tree: dict, keep_id: str, drop_id: str, note: str = "") -> dict[str, int]:
    """Atomically merge duplicate person drop_id into keep_id, repointing all edges."""
    people_by_id = {p["id"]: p for p in tree["people"]}
    if keep_id not in people_by_id:
        raise ValueError(f"merge_people: unknown keep ID '{keep_id}'")
    if drop_id not in people_by_id:
        raise ValueError(f"merge_people: unknown drop ID '{drop_id}'")
    if keep_id == drop_id:
        raise ValueError(f"merge_people: keep and drop cannot be identical ({keep_id})")

    keep = people_by_id[keep_id]
    drop = people_by_id[drop_id]

    # Merge aliases & alternate name
    aliases = keep.setdefault("aliases", [])
    if drop.get("name") and drop["name"] != keep.get("name") and drop["name"] not in aliases:
        aliases.append(drop["name"])
    for al in drop.get("aliases", []):
        if al not in aliases and al != keep.get("name"):
            aliases.append(al)

    # Merge deduplicated sources
    sources = keep.setdefault("sources", [])
    for sid in drop.get("sources", []):
        if sid not in sources:
            sources.append(sid)

    # Merge non-duplicate events (dedup by full content signature so distinct places/notes aren't dropped)
    keep_events = keep.setdefault("events", [])

    def _ev_sig(e: dict) -> tuple:
        return (
            str(e.get("type") or "").strip().lower(),
            str(e.get("date") or "").strip().lower(),
            str(e.get("place") or "").strip().lower(),
            str(e.get("source") or "").strip(),
            tuple(sorted(str(s) for s in (e.get("sources") or []) if s)),
            str(e.get("status") or "").strip().lower(),
            str(e.get("basis") or "").strip().lower(),
            str(e.get("description") or e.get("value") or "").strip().lower(),
            str(e.get("note") or "").strip().lower(),
        )

    existing_ev = {_ev_sig(e) for e in keep_events if isinstance(e, dict)}
    events_added = 0
    for ev in drop.get("events", []):
        if not isinstance(ev, dict):
            continue
        sig = _ev_sig(ev)
        if sig not in existing_ev:
            keep_events.append(ev)
            existing_ev.add(sig)
            events_added += 1

    # Preserve conservative privacy markers & missing scalar attributes from dropped person
    if drop.get("living") is True:
        keep["living"] = True
    elif "living" not in keep and "living" in drop:
        keep["living"] = drop["living"]
    if drop.get("birth_date_visibility") == "year":
        keep["birth_date_visibility"] = "year"
    if drop.get("family_group") == "immediate" and not keep.get("family_group"):
        keep["family_group"] = "immediate"
    for scalar in ("sex", "birth", "death", "branch"):
        if not keep.get(scalar) and drop.get(scalar):
            keep[scalar] = drop[scalar]
    drop_sum = str(drop.get("summary") or "").strip()
    keep_sum = str(keep.get("summary") or "").strip()
    if drop_sum and drop_sum not in keep_sum:
        keep["summary"] = f"{keep_sum}\n{drop_sum}".strip() if keep_sum else drop_sum
    merge_note = str(note or "").strip()
    if merge_note:
        cur_sum = str(keep.get("summary") or "").strip()
        if merge_note not in cur_sum:
            keep["summary"] = f"{cur_sum}\n[Merged {drop_id}: {merge_note}]".strip() if cur_sum else f"[Merged {drop_id}: {merge_note}]"

    # Repoint and merge duplicate relationships without discarding stronger status or sources
    new_rels: list[dict] = []
    rel_index_by_key: dict[tuple, int] = {}
    repointed = 0
    for r in tree.setdefault("relationships", []):
        rc = dict(r)
        if rc.get("type") == "parent":
            if rc.get("parent") == drop_id:
                rc["parent"] = keep_id
                repointed += 1
            if rc.get("child") == drop_id:
                rc["child"] = keep_id
                repointed += 1
            if rc.get("parent") == rc.get("child"):
                continue
            key = ("parent", rc.get("parent"), rc.get("child"))
        else:
            if rc.get("person1") == drop_id:
                rc["person1"] = keep_id
                repointed += 1
            if rc.get("person2") == drop_id:
                rc["person2"] = keep_id
                repointed += 1
            if rc.get("person1") == rc.get("person2"):
                continue
            pair = tuple(sorted((str(rc.get("person1")), str(rc.get("person2")))))
            key = (rc.get("type"), pair[0], pair[1])
        if key not in rel_index_by_key:
            rel_index_by_key[key] = len(new_rels)
            new_rels.append(rc)
        else:
            idx = rel_index_by_key[key]
            new_rels[idx] = _merge_duplicate_relationship(new_rels[idx], rc)

    tree["relationships"] = new_rels
    tree["people"] = [p for p in tree["people"] if p["id"] != drop_id]
    return {"events_added": events_added, "edges_repointed": repointed}


def _validate_source_review(sid: str, obj: dict) -> None:
    """Ensure source 'review' is a plain string."""
    if "review" in obj and not isinstance(obj["review"], str):
        raise ValueError(
            f"Source {sid} field 'review' must be a string, not {type(obj['review']).__name__} "
            f"(use \"review\": \"<string>\"; run 'genealogy patch --schema' for source schema)"
        )


def _validate_source_path(sid: str, obj: dict, root: Path) -> None:
    """Reject directory paths (trailing '/' or existing directory) in source 'path' fields."""
    if "path" not in obj or obj["path"] is None:
        return
    raw_path = obj["path"]
    if not isinstance(raw_path, str):
        raise ValueError(
            f"Source {sid} field 'path' must be a specific archived file path string, "
            f"not {type(raw_path).__name__}"
        )
    path_str = raw_path.strip()
    if not path_str:
        return
    is_trailing_slash = path_str.endswith(("/", "\\"))
    is_existing_dir = (root / path_str).is_dir()
    if is_trailing_slash or is_existing_dir:
        from genealogy_harness.config import contributions_media_dir as _contributions_media_dir
        media_dir = _contributions_media_dir(root)
        reason = "ends with '/'" if is_trailing_slash else "resolves to an existing directory"
        raise ValueError(
            f"Source {sid} field 'path' ({raw_path!r}) {reason}; "
            f"use a specific archived file path instead of a directory "
            f"(e.g. '{media_dir}/<run-id>/<filename>')"
        )


AUTO_ID_PATTERNS: dict[str, re.Pattern[str]] = {
    "add_sources": re.compile(r"^S\d+$"),
    "add_coverage": re.compile(r"^COV-\d+$"),
    "add_disambiguations": re.compile(r"^DIS-\d+$"),
    "add_hypotheses": re.compile(r"^HYP-\d+$"),
}


def normalize_auto_ids(patch: dict) -> dict:
    """Normalize hardcoded sequential IDs to 'auto' before validation/allocation.

    Rewrites matching IDs in add_sources (S\\d+), add_coverage (COV-\\d+),
    add_disambiguations (DIS-\\d+), and add_hypotheses (HYP-\\d+) to 'auto' while
    preserving explicit 'alias' cross-references on add_sources (and binding
    unaliased hardcoded source IDs as temporary aliases so intra-delta references
    resolve to the newly allocated source ID rather than colliding).
    """
    out = dict(patch)
    explicit_aliases = {
        str(s.get("alias")).strip()
        for s in patch.get("add_sources", [])
        if isinstance(s, dict) and s.get("alias")
    }
    for section, pat in AUTO_ID_PATTERNS.items():
        items = patch.get(section)
        if not isinstance(items, list):
            continue
        new_items: list = []
        for raw_item in items:
            if not isinstance(raw_item, dict):
                new_items.append(raw_item)
                continue
            item = dict(raw_item)
            raw_id = item.get("id")
            if isinstance(raw_id, str) and pat.match(raw_id.strip()):
                old_id = raw_id.strip()
                item["id"] = "auto"
                if section == "add_sources" and not item.get("alias") and old_id not in explicit_aliases:
                    item["alias"] = old_id
                    explicit_aliases.add(old_id)
            new_items.append(item)
        out[section] = new_items
    return out


def main_integration_claim(root: Path) -> Path | None:
    if not (root / ".git").exists():
        return None
    head = subprocess.run(
        ["git", "symbolic-ref", "--quiet", "HEAD"], cwd=root, capture_output=True, text=True, check=False
    )
    if head.returncode == 1:  # Detached worktree.
        return None
    head.check_returncode()
    if head.stdout.strip() != "refs/heads/main":
        return None
    return claim_store(root) / "integration"


def _replace_citations(target, change, known_ids):
    """Retarget only the specified associations. Never remove a source record."""
    refs = change.get("replace_sources")
    if not refs:
        return
    current = target.get("sources", [])
    for old, new in refs.items():
        if old not in known_ids or new not in known_ids:
            raise ValueError(f"Unknown citation in {old} -> {new}")
        if not isinstance(current, list) or current.count(old) != 1:
            raise ValueError(f"Expected one existing citation for {old}")
        if any(ev.get("source") == old for ev in target.get("events", [])):
            raise ValueError(f"Event still cites {old}. Explicitly correct its source first.")
    result = [sid for sid in current if sid not in refs]
    for new in refs.values():
        if new not in result:
            result.append(new)
    target["sources"] = result


# A person has exactly one of each of these. A patch adding a second is a replace
# that was written as an append (FRIC-552).
_SINGULAR_EVENT_TYPES = frozenset({"birth", "death", "baptism", "burial", "christening"})


def apply_patch(
    patch: dict,
    root: Path = ROOT,
    dry_run: bool = False,
    allow_errors: bool = False,
    strict_types: bool = False,
    strict_epistemic: bool = False,
    auto_ids: bool = False,
    integration_token: str | None = None,
    mark_dirs: list[Path] | None = None,
    patch_file_name: str | None = None,
    proposal_path: Path | None = None,
    force: bool = False,
) -> dict:
    integrity.validate_shape(patch)
    claim = None if dry_run else main_integration_claim(root)
    with ExitStack() as locks:
        if claim:
            locks.enter_context(claim_mutex(claim))
        if claim:
            record = read_claim(claim)
            if not integration_token or record.get("token") != integration_token:
                raise ValueError("Writing to main requires a live integration claim and its matching --token.")
            if claim_health(record)["stale"]:
                raise ValueError("Integration claim is stale. Refresh its heartbeat before writing to main.")
        if not dry_run:
            locks.enter_context(exclusive_lock(root / "project/.registry-transaction.lock"))
            if not force:
                receipt_dirs: list[Path] = []
                if proposal_path is not None:
                    receipt_dirs.append(Path(proposal_path).resolve().parent)
                for md in (mark_dirs or []):
                    mdp = Path(md).resolve()
                    if mdp not in receipt_dirs:
                        receipt_dirs.append(mdp)
                for rdir in receipt_dirs:
                    receipt_path = rdir / ".integrated.json"
                    if receipt_path.is_file():
                        raise ValueError(
                            f"Contribution already integrated ({receipt_path} exists); pass --force to re-apply."
                        )
        return _apply_patch(
            patch,
            root,
            dry_run,
            allow_errors,
            strict_types,
            strict_epistemic,
            auto_ids,
            proposal_path=proposal_path,
            mark_dirs=mark_dirs,
            patch_file_name=patch_file_name,
        )


def _apply_patch(
    patch,
    root,
    dry_run,
    allow_errors,
    strict_types,
    strict_epistemic,
    auto_ids,
    *,
    proposal_path,
    mark_dirs: list[Path] | None = None,
    patch_file_name: str | None = None,
):
    original = patch
    if auto_ids:
        patch = normalize_auto_ids(patch)
    tree_path = root / "family/tree.json"
    sources_path = root / "family/sources.json"
    cov_path = root / "project/search-coverage.json"
    dis_path = root / "project/disambiguations.json"
    hyp_path = root / "project/hypotheses.json"
    ceil_path = root / "project/frontier-ceilings.json"
    leads_path = root / "project/research-leads.md"

    tree = json.loads(tree_path.read_text(encoding="utf-8"))
    sdata = json.loads(sources_path.read_text(encoding="utf-8"))

    people_by_id = {p["id"]: p for p in tree["people"]}
    sources_by_id = {s["id"]: s for s in sdata["sources"]}
    source_ids = set(sources_by_id)
    next_s_num = next_source_number(sdata["sources"])
    alias_map: dict[str, str] = {}

    summary = {
        "added_sources": [],
        "updated_sources": [],
        "added_people": [],
        "updated_people": [],
        "shadowed_events": [],
        "already_removed": [],
        "merged_people": [],
        "added_relationships": 0,
        "added_coverage": [],
        "added_disambiguations": [],
        "added_hypotheses": [],
        "added_ceilings": [],
        "added_leads": [],
        "closed_leads": [],
        "legacy_status_mappings": [],
        "epistemic_warnings": [],
        "proof_advisory": [],
        "open_leads_matching_added_sources": [],
    }

    # 1. Sources (supports placeholder key "alias" or id="auto" mapped cleanly across patch)
    added_source_records: list[dict] = []
    for raw_src in patch.get("add_sources", []):
        src = dict(raw_src)
        alias = src.pop("alias", None)
        sid = src.get("id", "auto")
        if sid == "auto" or not sid:
            sid = f"S{next_s_num}"
            next_s_num += 1
            src["id"] = sid
        if alias:
            if alias in alias_map or (alias in source_ids and not auto_ids):
                raise ValueError(f"Duplicate source alias: {alias}")
            alias_map[alias] = sid
        if sid in source_ids:
            raise ValueError(f"Source ID already exists: {sid}")
        for req in ("id", "title", "type"):
            if not src.get(req):
                raise ValueError(
                    f"Source {sid} missing required field '{req}' "
                    f"(run 'genealogy patch --schema' for required fields)"
                )
        if not src.get("path") and not src.get("url"):
            raise ValueError(
                f"Source {sid} must include 'path' (local original) or 'url' (online permalink) "
                f"(run 'genealogy patch --schema' for required fields)"
            )
        _validate_source_path(sid, src, root)
        if src.get("source_grade") and src["source_grade"] not in VALID_SOURCE_GRADES:
            raise ValueError(
                f"Source {sid} invalid source_grade '{src['source_grade']}' "
                f"(allowed: {', '.join(sorted(VALID_SOURCE_GRADES))})"
            )
        if is_placeholder_independence_group(src.get("independence_group")):
            raise ValueError(
                f"Source {sid} uses placeholder independence_group {src.get('independence_group')!r}; "
                "omit it or provide a concrete originating-record group token"
            )
        _validate_source_review(sid, src)
        if strict_types and src["type"] not in CANONICAL_SOURCE_TYPES:
            suggestions = suggest_canonical_source_types(str(src["type"]))
            hint = (
                f" — did you mean: {', '.join(repr(s) for s in suggestions)}?"
                if suggestions
                else ""
            )
            raise ValueError(
                f"Source {sid} non-canonical type '{src['type']}'{hint} "
                f"(allowed: {', '.join(sorted(CANONICAL_SOURCE_TYPES))}; "
                f"run 'genealogy patch --schema' for canonical types)"
            )
        sdata["sources"].append(src)
        source_ids.add(sid)
        sources_by_id[sid] = src
        summary["added_sources"].append(sid)
        added_source_records.append(src)

    def resolve_source(sid: str) -> str:
        return alias_map.get(sid, alias_map.get(sid[1:], sid) if isinstance(sid, str) and sid.startswith("@") else sid)

    def unknown_source_error(context: str, raw_ref: str) -> ValueError:
        """Return an actionable ValueError explaining add_sources[].alias syntax."""
        declared = (
            f"declared aliases in this patch: {', '.join(sorted(alias_map))}"
            if alias_map
            else "no aliases declared in add_sources"
        )
        return ValueError(
            f"{context} references unknown source '{raw_ref}' ({declared}). "
            f"Declare \"alias\": \"<token>\" on an add_sources entry and reference \"<token>\" here, "
            f"or use an existing canonical SNNN source ID (run 'genealogy patch --schema')."
        )

    # 1b. Update existing sources (safe metadata/review enrichment only; never rewrites id/path)
    for raw_upd in patch.get("update_sources", []):
        raw_sid = raw_upd.get("id", "")
        sid = resolve_source(raw_sid)
        if sid not in sources_by_id:
            raise unknown_source_error("update_sources", str(raw_sid))
        target_src = sources_by_id[sid]
        if raw_upd.get("source_grade") and raw_upd["source_grade"] not in VALID_SOURCE_GRADES:
            raise ValueError(
                f"Source {sid} invalid source_grade '{raw_upd['source_grade']}' "
                f"(allowed: {', '.join(sorted(VALID_SOURCE_GRADES))})"
            )
        if is_placeholder_independence_group(raw_upd.get("independence_group")):
            raise ValueError(
                f"Source {sid} uses placeholder independence_group {raw_upd.get('independence_group')!r}"
            )
        _validate_source_path(sid, raw_upd, root)
        if "path" in raw_upd:
            raise ValueError("Cannot change source path via update_sources")
        _validate_source_review(sid, raw_upd)
        if "title" in raw_upd and (not isinstance(raw_upd["title"], str) or not raw_upd["title"].strip()):
            raise ValueError(f"Source {sid} title must be a non-empty string")
        for field in ("title", "review", "source_grade", "independence_group", "sha256", "notes", "url", "date"):
            if field in raw_upd:
                target_src[field] = raw_upd[field]
        summary["updated_sources"].append(sid)

    def normalize_event(ev: dict, pid: str, person_sources: list[str] | None = None) -> dict:
        """Normalize event source fields (FRIC-007): auto-convert plural 'sources' -> singular 'source'
        and validate that every event carries a valid known singular 'source' string.
        """
        ev_copy = dict(ev)
        plural_sources = ev_copy.pop("sources", None)
        resolved_extra: list[str] = []

        if plural_sources is not None:
            if isinstance(plural_sources, str):
                plural_list = [plural_sources]
            elif isinstance(plural_sources, list):
                plural_list = plural_sources
            else:
                raise ValueError(
                    f"Person {pid} event ({ev_copy.get('type', '?')}) has invalid plural 'sources': {plural_sources!r}"
                )
            resolved_plural: list[str] = []
            for raw_s in plural_list:
                if not isinstance(raw_s, str) or not raw_s.strip():
                    raise ValueError(
                        f"Person {pid} event ({ev_copy.get('type', '?')}) has non-string/empty item in 'sources': {raw_s!r}"
                    )
                rsid = resolve_source(raw_s.strip())
                if rsid not in source_ids:
                    raise unknown_source_error(f"Person {pid} event", raw_s.strip())
                resolved_plural.append(rsid)
            if not ev_copy.get("source"):
                if not resolved_plural:
                    raise ValueError(
                        f"Person {pid} event ({ev_copy.get('type', '?')}) has empty 'sources' list and no 'source'"
                    )
                ev_copy["source"] = resolved_plural[0]
                resolved_extra = resolved_plural[1:]
            else:
                resolved_extra = resolved_plural

        raw_src = ev_copy.get("source")
        if not isinstance(raw_src, str) or not raw_src.strip():
            raise ValueError(
                f"Person {pid} event ({ev_copy.get('type', '?')}) missing required singular 'source' string"
            )
        rsid = resolve_source(raw_src.strip())
        if rsid not in source_ids:
            raise unknown_source_error(f"Person {pid} event", raw_src.strip())
        ev_copy["source"] = rsid

        if person_sources is not None:
            for extra_sid in [rsid, *resolved_extra]:
                if extra_sid not in person_sources:
                    person_sources.append(extra_sid)

        ev_status, ev_basis, leg_info, ev_warns = normalize_epistemic(
            ev_copy,
            [rsid, *resolved_extra],
            sources_by_id,
            kind="event",
            strict=strict_epistemic,
        )
        ev_copy["status"] = ev_status
        if ev_basis:
            ev_copy["basis"] = ev_basis
        else:
            ev_copy.pop("basis", None)
        if leg_info:
            summary["legacy_status_mappings"].append({"kind": "event", "target": f"{pid}:{ev_copy.get('type', '?')}", **leg_info})
        summary["epistemic_warnings"].extend(ev_warns)
        return ev_copy

    # 2. People additions
    rel_rows_for_branch = patch.get("add_relationships", []) or []
    for raw_p in patch.get("add_people", []):
        p = dict(raw_p)
        pid = p.get("id")
        if not pid or pid in people_by_id:
            raise ValueError(f"Invalid or duplicate person ID in add_people: {pid}")
        if not p.get("branch") and rel_rows_for_branch:
            neighbor_branches: set[str] = set()
            for r_row in rel_rows_for_branch:
                if not isinstance(r_row, dict):
                    continue
                linked_ids = [
                    r_row.get("child"),
                    r_row.get("parent"),
                    r_row.get("person1"),
                    r_row.get("person2"),
                ]
                if pid in linked_ids:
                    for other_id in linked_ids:
                        if other_id and other_id != pid and other_id in people_by_id:
                            nb = str(people_by_id[other_id].get("branch") or "").strip()
                            if nb:
                                neighbor_branches.add(nb)
            if len(neighbor_branches) == 1:
                p["branch"] = next(iter(neighbor_branches))
        p.setdefault("aliases", [])
        p.setdefault("events", [])
        p.setdefault("sources", [])
        p["sources"] = [resolve_source(s) for s in p["sources"]]
        for sid in p["sources"]:
            if sid not in source_ids:
                raise unknown_source_error(f"Person {pid}", str(sid))
        pid_str = str(pid)
        p["events"] = [normalize_event(ev, pid_str, p["sources"]) for ev in p["events"]]
        tree["people"].append(p)
        people_by_id[pid] = p
        summary["added_people"].append(pid)

    # 3. People updates (append events/sources/aliases or update summary)
    for upd in patch.get("update_people", []):
        pid = upd.get("id")
        if pid not in people_by_id:
            raise ValueError(f"Unknown person ID in update_people: {pid}")
        target = people_by_id[pid]
        if "name" in upd:
            target["name"] = upd["name"]
        if "summary" in upd:
            target["summary"] = upd["summary"]
        if "living" in upd:
            target["living"] = upd["living"]
        if "sex" in upd:
            target["sex"] = upd["sex"]
        if "branch" in upd:
            target["branch"] = upd["branch"]
        for rf in upd.get("remove_fields", []):
            if rf in ("id", "name", "events", "sources", "aliases"):
                raise ValueError(f"Cannot remove field {rf} from {pid}")
            if rf not in target:
                summary["already_removed"].append([pid, rf])
            else:
                del target[rf]
        for sid in upd.get("add_sources", []):
            rsid = resolve_source(sid)
            if rsid not in source_ids:
                raise unknown_source_error(f"update_people {pid}.add_sources", str(sid))
            if rsid not in target.setdefault("sources", []):
                target["sources"].append(rsid)
        if "events" in upd:
            target["events"] = [
                normalize_event(ev, pid, target.setdefault("sources", []))
                for ev in upd["events"]
            ]
        for alias in upd.get("remove_aliases", []):
            aliases = target.get("aliases", [])
            if not isinstance(aliases, list) or aliases.count(alias) != 1:
                raise ValueError(f"Expected one exact alias {alias!r} for {pid}")
            aliases.remove(alias)
        for al in upd.get("add_aliases", []):
            if al not in target.setdefault("aliases", []):
                target["aliases"].append(al)
        # add_events APPENDS. When a wave reads the original behind an event the tree
        # already holds from an index, the intent is almost always to REPLACE that
        # entry (via "events") rather than stand a second one beside it: the person
        # ends up with two deaths on the same date at different grades, and whichever
        # renders first wins. add_relationships has dedupe; this did not.
        _existing_events = target.setdefault("events", [])
        for ev in upd.get("add_events", []):
            _norm = normalize_event(ev, pid, target.setdefault("sources", []))
            _type = (_norm.get("type") or "").strip().lower()
            _date = (_norm.get("date") or "").strip()
            for _old in _existing_events:
                if (_old.get("type") or "").strip().lower() != _type:
                    continue
                _singular = _type in _SINGULAR_EVENT_TYPES
                if not (_singular or (_date and (_old.get("date") or "").strip() == _date)):
                    continue
                summary["shadowed_events"].append(
                    {
                        "person_id": pid,
                        "type": _type,
                        "new_date": _date or None,
                        "existing_date": (_old.get("date") or None),
                        "existing_status": _old.get("status"),
                        "new_status": _norm.get("status"),
                        "reason": (
                            "singular life event already present"
                            if _singular
                            else "same type and date already present"
                        ),
                    }
                )
            _existing_events.append(_norm)
        _replace_citations(target, upd, source_ids)
        summary["updated_people"].append(pid)

    # 4. Relationships
    existing_rel_keys = set()
    for r in tree.setdefault("relationships", []):
        if r.get("type") == "parent":
            existing_rel_keys.add(("parent", r.get("parent"), r.get("child")))
        else:
            existing_rel_keys.add((r.get("type"), *sorted((r.get("person1"), r.get("person2")))))

    duplicate_relationships = []
    for idx, raw_r in enumerate(patch.get("add_relationships", [])):
        r = dict(raw_r)
        rt = r.get("type")
        raw_sids = list(r.get("sources") or [])
        legacy_single = r.pop("source", None)
        if legacy_single and legacy_single not in raw_sids:
            raw_sids.append(legacy_single)
        r["sources"] = [resolve_source(s) for s in raw_sids]
        for sid in r["sources"]:
            if sid not in source_ids:
                raise unknown_source_error("add_relationships", str(sid))
        if rt == "parent":
            if r.get("parent") not in people_by_id or r.get("child") not in people_by_id:
                raise ValueError(f"Parent relationship references unknown person: {r}")
            if not str(r.get("note", "")).strip():
                raise ValueError(f"Parent relationship {r['parent']} -> {r['child']} requires non-empty 'note'")
            key = ("parent", r["parent"], r["child"])
            target_label = f"{r['parent']}->{r['child']}"
        else:
            if r.get("person1") not in people_by_id or r.get("person2") not in people_by_id:
                raise ValueError(f"Relationship references unknown person: {r}")
            key = (rt, *sorted((r["person1"], r["person2"])))
            target_label = f"{r['person1']}<->{r['person2']}"
        r_status, r_basis, leg_info, r_warns = normalize_epistemic(
            r, r["sources"], sources_by_id, kind="relationship", strict=strict_epistemic
        )
        r["status"] = r_status
        if r_basis:
            r["basis"] = r_basis
        else:
            r.pop("basis", None)
        if "identity_basis" in r:
            id_basis_val = str(r["identity_basis"] or "").strip().lower()
            if id_basis_val and id_basis_val not in {"direct_match", "inferred_same_person", "unlinked_name"}:
                raise ValueError(
                    f"Invalid identity_basis '{r['identity_basis']}' on add_relationships "
                    "(must be one of: direct_match, inferred_same_person, unlinked_name)"
                )
            if id_basis_val:
                r["identity_basis"] = id_basis_val
            else:
                r.pop("identity_basis", None)
        if rt == "parent":
            eff_id_basis = str(r.get("identity_basis") or "").strip().lower()
            if r_status in {"documented", "verified"} and eff_id_basis in {"inferred_same_person", "unlinked_name"}:
                raise ValueError(
                    f"Parent edge {r['parent']}->{r['child']} cannot be graded '{r_status}' "
                    f"with identity_basis='{eff_id_basis}' (FRIC-575): downgrade status or provide direct identifying proof."
                )
        if leg_info:
            summary["legacy_status_mappings"].append({"kind": "relationship", "target": target_label, **leg_info})
        summary["epistemic_warnings"].extend(r_warns)
        if key in existing_rel_keys and r not in tree["relationships"]:
            raise ValueError(f"Conflicting existing relationship {key}, use update_relationships")
        if key not in existing_rel_keys:
            tree["relationships"].append(r)
            existing_rel_keys.add(key)
            summary["added_relationships"] += 1
        else:
            duplicate_relationships.append(idx)

    # 4a. Update existing relationships (e.g., promoting candidate -> documented/strongly_supported)
    for upd_r in patch.get("update_relationships", []):
        rt = upd_r.get("type", "parent")
        matched = None
        for r in tree["relationships"]:
            if rt == "parent" and r.get("type") == "parent" and r.get("parent") == upd_r.get("parent") and r.get("child") == upd_r.get("child"):
                matched = r
                break
            if rt != "parent" and r.get("type") == rt and {r.get("person1"), r.get("person2")} == {upd_r.get("person1"), upd_r.get("person2")}:
                matched = r
                break
        if matched is None:
            raise ValueError(f"Unknown relationship in update_relationships: {upd_r}")
        for sid in upd_r.get("add_sources", []):
            rsid = resolve_source(sid)
            if rsid not in source_ids:
                raise unknown_source_error("update_relationships.add_sources", str(sid))
            if rsid not in matched.setdefault("sources", []):
                matched["sources"].append(rsid)
        _replace_citations(matched, upd_r, source_ids)
        if "note" in upd_r and "append_note" in upd_r:
            raise ValueError("update_relationships cannot specify both 'note' and 'append_note'")
        if "note" in upd_r:
            matched["note"] = upd_r["note"]
        elif "append_note" in upd_r:
            addition = str(upd_r["append_note"] or "").strip()
            existing_note = str(matched.get("note") or "").strip()
            if addition and addition not in existing_note:
                matched["note"] = f"{existing_note} {addition}" if existing_note else addition
        if "parent_kind" in upd_r:
            matched["parent_kind"] = upd_r["parent_kind"]
        if "sibling_kind" in upd_r:
            matched["sibling_kind"] = upd_r["sibling_kind"]
        if "identity_basis" in upd_r:
            id_basis_val = str(upd_r["identity_basis"] or "").strip().lower()
            if id_basis_val and id_basis_val not in {"direct_match", "inferred_same_person", "unlinked_name"}:
                raise ValueError(
                    f"Invalid identity_basis '{upd_r['identity_basis']}' on update_relationships "
                    "(must be one of: direct_match, inferred_same_person, unlinked_name)"
                )
            if id_basis_val:
                matched["identity_basis"] = id_basis_val
            else:
                matched.pop("identity_basis", None)
        if "status" in upd_r or "basis" in upd_r:
            probe = dict(matched)
            if "status" in upd_r:
                probe["status"] = upd_r["status"]
            if "basis" in upd_r:
                probe["basis"] = upd_r["basis"]
            r_status, r_basis, leg_info, r_warns = normalize_epistemic(
                probe, matched.get("sources", []), sources_by_id, kind="relationship", strict=strict_epistemic
            )
            matched["status"] = r_status
            if r_basis:
                matched["basis"] = r_basis
            else:
                matched.pop("basis", None)
            if leg_info:
                target_label = f"{matched.get('parent')}->{matched.get('child')}" if rt == "parent" else f"{matched.get('person1')}<->{matched.get('person2')}"
                summary["legacy_status_mappings"].append({"kind": "relationship_update", "target": target_label, **leg_info})
            summary["epistemic_warnings"].extend(r_warns)
        if matched.get("type") == "parent":
            eff_status = str(matched.get("status") or "").strip().lower()
            eff_id_basis = str(matched.get("identity_basis") or "").strip().lower()
            if eff_status in {"documented", "verified"} and eff_id_basis in {"inferred_same_person", "unlinked_name"}:
                raise ValueError(
                    f"Parent edge {matched.get('parent')}->{matched.get('child')} cannot be graded '{eff_status}' "
                    f"with identity_basis='{eff_id_basis}' (FRIC-575): downgrade status or provide direct identifying proof."
                )

    # 4a2. Remove superseded relationships (e.g., correcting a family-reported parent edge)
    for rem_r in patch.get("remove_relationships", []):
        rt = rem_r.get("type", "parent")
        before_len = len(tree["relationships"])
        if rt == "parent":
            tree["relationships"] = [
                r for r in tree["relationships"]
                if not (r.get("type") == "parent" and r.get("parent") == rem_r.get("parent") and r.get("child") == rem_r.get("child"))
            ]
        else:
            pair = {rem_r.get("person1"), rem_r.get("person2")}
            tree["relationships"] = [
                r for r in tree["relationships"]
                if not (r.get("type") == rt and {r.get("person1"), r.get("person2")} == pair)
            ]
        if len(tree["relationships"]) == before_len:
            raise ValueError(f"Unknown relationship in remove_relationships: {rem_r}")

    # 4b. Atomic person merges (e.g., duplicate cleanup or pedigree collapse merge)
    merged_id_map: dict[str, str] = {}
    for m in patch.get("merge_people", []):
        keep_id = m["keep"]
        drop_id = m["drop"]
        merge_person_records(tree, keep_id, drop_id, note=m.get("note", ""))
        for prior, current in list(merged_id_map.items()):
            if current == drop_id:
                merged_id_map[prior] = keep_id
        merged_id_map[drop_id] = keep_id
        people_by_id.pop(drop_id, None)
        summary["merged_people"].append(f"{drop_id}->{keep_id}")

    # 4c. Post-merge FRIC-575 invariant check across the final candidate relationships
    for r in tree["relationships"]:
        if r.get("type") == "parent":
            eff_st = str(r.get("status") or "").strip().lower()
            eff_ib = str(r.get("identity_basis") or "").strip().lower()
            if eff_st in {"documented", "verified"} and eff_ib in {"inferred_same_person", "unlinked_name"}:
                raise ValueError(
                    f"Parent edge {r.get('parent')}->{r.get('child')} cannot be graded '{eff_st}' "
                    f"with identity_basis='{eff_ib}' after merge/update (FRIC-575)."
                )

    # 5. Pre-flight DAG & chronological audit on candidate tree + candidate sources BEFORE touching disk!
    today = date.today().isoformat()
    tree["updated"] = today
    sdata["updated"] = today
    with tempfile.TemporaryDirectory() as tmp_audit_dir:
        tmp_dir_p = Path(tmp_audit_dir)
        tmp_tree = tmp_dir_p / "tree.json"
        tmp_sources = tmp_dir_p / "sources.json"
        tmp_tree.write_text(json.dumps(tree, ensure_ascii=False), encoding="utf-8")
        tmp_sources.write_text(json.dumps(sdata, ensure_ascii=False), encoding="utf-8")
        audit = audit_tree(tmp_tree, archive_root=root)

    summary["audit"] = {
        "people": audit["people_count"],
        "relationships": audit["relationship_count"],
        "max_generation": audit["max_generation"],
        "errors": audit["error_count"],
        "warnings": audit["warning_count"],
        "collapses": audit["collapse_count"],
    }
    if audit["error_count"] > 0 and not allow_errors:
        msgs = "; ".join(e["message"] for e in audit["errors"][:5])
        raise ValueError(f"Pre-flight tree_audit failed with {audit['error_count']} error(s): {msgs}")

    # 5a. Pre-1750 secondary-only epistemic gate on touched relationships:
    # Block promoting pre-1750 edges above 'candidate' when ALL cited sources are secondary compilations.
    touched_rels = list(patch.get("add_relationships", [])) + list(patch.get("update_relationships", []))
    grade_changes = {x["id"] for x in patch.get("update_sources", []) if "source_grade" in x}
    changed_events = {x["id"] for x in patch.get("update_people", []) if "events" in x or "add_events" in x}
    if touched_rels or grade_changes or merged_id_map or patch.get("update_people"):
        touched_edge_labels: set[str] = set()
        for raw_r in touched_rels:
            rtype = raw_r.get("type", "parent")
            if rtype == "parent":
                a, b = str(raw_r.get("parent") or ""), str(raw_r.get("child") or "")
                if a and b:
                    touched_edge_labels.add(f"{a} -> {b}")
            else:
                a, b = str(raw_r.get("person1") or ""), str(raw_r.get("person2") or "")
                if a and b:
                    touched_edge_labels.add(f"{a} <-> {b}")
                    touched_edge_labels.add(f"{b} <-> {a}")
        if touched_edge_labels or grade_changes or merged_id_map or patch.get("update_people"):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf_t:
                json.dump(tree, tf_t, ensure_ascii=False)
                tmp_t2 = Path(tf_t.name)
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf_s:
                json.dump(sdata, tf_s, ensure_ascii=False)
                tmp_s2 = Path(tf_s.name)
            try:
                sa = audit_source_grades(tmp_t2, tmp_s2)
            finally:
                tmp_t2.unlink(missing_ok=True)
                tmp_s2.unlink(missing_ok=True)
            bad_pre1750 = [
                item for item in sa.get("pre1750_secondary_only", [])
                if item["edge"] in touched_edge_labels or grade_changes.intersection(item["sources"]) or merged_id_map
                or changed_events.intersection(item["edge"].replace(" <-> ", " -> ").split(" -> "))
            ]
            if bad_pre1750:
                detail = "; ".join(
                    f"{x['edge']} (yr={x.get('earliest_year')}, sources={x.get('sources')})"
                    for x in bad_pre1750[:5]
                )
                raise ValueError(
                    f"Pre-1750 secondary-only calibration gate failed ({len(bad_pre1750)} edge(s)): {detail}. "
                    "Set status='candidate' or attach a primary register/original source before applying."
                )

            weak = [item["edge"] for item in sa["confirmed_lacking_primary"]
                    if item["edge"] in touched_edge_labels or grade_changes.intersection(item["sources"]) or merged_id_map]
            if weak:
                raise ValueError(f"Verified relationship lacks primary backing: {weak[:5]}")

    # 5b. Pre-build and pre-validate ALL auxiliary registries IN MEMORY / TEMP FILES
    # BEFORE writing a single canonical file to disk (full transactional all-or-nothing!).
    staged_cov = None
    if patch.get("add_coverage") or patch.get("update_coverage") or (merged_id_map and cov_path.is_file()):
        valid_ev_levels = {"full_read", "sheet_triage", "unreadable", "unread"}
        staged_cov = load_cov(cov_path)
        if merged_id_map:
            for row in staged_cov["entries"]:
                for field in ("people", "person_ids"):
                    if field in row:
                        row[field] = list(dict.fromkeys(merged_id_map.get(x, x) for x in row[field]))
        inferred_target_pid = None
        if proposal_path is not None:
            m_slug = re.search(r"-cl(?:i)?-\d+-([A-Za-z0-9_-]+)$", proposal_path.parent.name)
            if m_slug:
                cand_slug = m_slug.group(1)
                if cand_slug in people_by_id:
                    inferred_target_pid = cand_slug
                elif len(cand_slug) >= 16:
                    slug_matches = [k for k in people_by_id if k.startswith(cand_slug)]
                    if len(slug_matches) == 1:
                        inferred_target_pid = slug_matches[0]
        for raw_c in patch.get("add_coverage", []):
            c = dict(raw_c)
            if inferred_target_pid and not c.get("people") and not c.get("person_ids"):
                c["people"] = [inferred_target_pid]
            if not c.get("id") or c["id"] == "auto":
                c["id"] = next_cov_id(staged_cov["entries"])
            ev_lvl = str(c.get("evidence_level") or "").strip().lower()
            if not ev_lvl and c.get("status") in ("exhausted_negative", "gap_confirmed"):
                raise ValueError("Negative coverage requires evidence_level='full_read'")
            if ev_lvl:
                c["evidence_level"] = ev_lvl
                if ev_lvl not in valid_ev_levels:
                    raise ValueError(
                        f"add_coverage entry '{c['id']}' has invalid evidence_level '{ev_lvl}' "
                        f"(allowed: {', '.join(sorted(valid_ev_levels))})"
                    )
                if str(c.get("status") or "").strip().lower() in {"exhausted_negative", "gap_confirmed"} and ev_lvl != "full_read":
                    raise ValueError(
                        f"add_coverage entry '{c['id']}' cannot claim status '{c.get('status')}' "
                        f"with evidence_level='{ev_lvl}'; full_read verification is required for negative exhaustion."
                    )
            contra = negative_evidence_contradiction(c)
            if contra:
                raise ValueError(f"add_coverage entry '{c['id']}': {contra}")
            c["source_ids"] = [resolve_source(s) for s in c.get("source_ids", [])]
            for field in ("people", "person_ids"):
                if field in c:
                    c[field] = [merged_id_map.get(x, x) for x in c[field]]
            integrity.check_refs(c, people_by_id, source_ids)
            c.setdefault("checked_date", today)
            staged_cov["entries"].append(c)
            summary["added_coverage"].append(c["id"])

        # 5b-ii. Correct an already-integrated coverage entry's prose (FRIC-549).
        #
        # Until this existed there was NO way to fix a coverage note once integrated:
        # add_coverage only ever appends, so a wrong sentence in search-coverage.json
        # could only be buried under a second entry contradicting it, never corrected.
        # That bit when a wave read two 1917 acts to date a form revision, identified
        # the deceased on one of them as a stranger, and wrote "who are not of this
        # line" about a direct ancestor's parents. The sentence was integrated before
        # anyone noticed, and the archive had no mechanism to take it back.
        #
        # Deliberately narrow: PROSE AND PROVENANCE ONLY. Nothing here can change what
        # a sweep claims to have covered - not status, years, series, repository,
        # locality, names_checked or evidence_level - because loosening a coverage
        # claim after the fact is how an unread band quietly becomes an exhausted one.
        # To change those, run the sweep again and add a new entry.
        _COV_UPDATABLE = {"notes", "scope", "title", "summary", "person_ids", "source_ids"}
        if patch.get("update_coverage"):
            cov_by_id = {str(row.get("id")): row for row in staged_cov["entries"]}
            for raw_u in patch["update_coverage"]:
                if not isinstance(raw_u, dict):
                    raise ValueError("update_coverage entries must be objects")
                cid = str(raw_u.get("id") or "").strip()
                if not cid:
                    raise ValueError("update_coverage requires 'id'")
                if cid not in cov_by_id:
                    raise ValueError(
                        f"update_coverage: unknown coverage id '{cid}' "
                        f"(it must already exist in project/search-coverage.json)"
                    )
                bad = sorted(set(raw_u) - _COV_UPDATABLE - {"id"})
                if bad:
                    raise ValueError(
                        f"update_coverage '{cid}': cannot change {', '.join(bad)}. "
                        f"Only {', '.join(sorted(_COV_UPDATABLE))} may be corrected; a coverage "
                        f"CLAIM (status/years/series/repository/locality/names_checked/"
                        f"evidence_level) is changed by re-running the sweep and adding a new entry."
                    )
                target_cov = cov_by_id[cid]
                for field in sorted(_COV_UPDATABLE):
                    if field not in raw_u:
                        continue
                    val = raw_u[field]
                    if field in ("person_ids", "source_ids"):
                        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                            raise ValueError(f"update_coverage '{cid}': {field} must be a list of strings")
                    elif not isinstance(val, str) or not val.strip():
                        raise ValueError(f"update_coverage '{cid}': {field} must be a non-empty string")
                    target_cov[field] = val
                integrity.check_refs(target_cov, people_by_id, source_ids)
                summary.setdefault("updated_coverage", []).append(cid)

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
            json.dump(staged_cov, tf, indent=2, ensure_ascii=False)
            tmp_cov = Path(tf.name)
        try:
            val_cov(tmp_cov)
        except ValueError as err:
            raise ValueError(
                f"add_coverage validation failed: {err} "
                f"(run 'genealogy patch --schema' for exact schema)"
            ) from err
        finally:
            tmp_cov.unlink(missing_ok=True)

    staged_dis = None
    if patch.get("add_disambiguations") or (merged_id_map and dis_path.is_file()):
        staged_dis = load_dis(dis_path)
        for raw_d in patch.get("add_disambiguations", []):
            d = dict(raw_d)
            if not d.get("id") or d["id"] == "auto":
                d["id"] = next_dis_id(staged_dis["entries"])
            d["source_ids"] = [resolve_source(s) for s in d.get("source_ids", [])]
            integrity.check_refs(d, None, source_ids)
            d.setdefault("checked_date", today)
            staged_dis["entries"].append(d)
            summary["added_disambiguations"].append(d["id"])
        dis_changed = bool(patch.get("add_disambiguations"))
        if merged_id_map:
            for d in staged_dis["entries"]:
                new_pids = []
                for pid in d.get("distinct_from_person_ids", []):
                    npid = merged_id_map.get(pid, pid)
                    if npid != pid:
                        dis_changed = True
                    if npid not in new_pids:
                        new_pids.append(npid)
                d["distinct_from_person_ids"] = new_pids
        if dis_changed:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
                json.dump(staged_dis, tf, indent=2, ensure_ascii=False)
                tmp_dis = Path(tf.name)
            try:
                val_dis(tmp_dis, person_ids={person["id"] for person in tree["people"]})
            finally:
                tmp_dis.unlink(missing_ok=True)
        else:
            staged_dis = None

    staged_hyp = None
    if patch.get("add_hypotheses") or patch.get("update_hypotheses") or (merged_id_map and hyp_path.is_file()):
        staged_hyp = load_hyp(hyp_path)
        for raw_h in patch.get("add_hypotheses", []):
            h = dict(raw_h)
            if not h.get("id") or h["id"] == "auto":
                h["id"] = next_hyp_id(staged_hyp["hypotheses"])
            if "source_ids" in h:
                h["source_ids"] = [resolve_source(s) for s in h["source_ids"]]
            h["supporting_sources"] = [resolve_source(s) for s in h.get("supporting_sources", [])]
            h["contradicting_sources"] = [resolve_source(s) for s in h.get("contradicting_sources", [])]
            integrity.check_refs(h, None, source_ids)
            if any(old["id"] == h["id"] for old in staged_hyp["hypotheses"]):
                raise ValueError(f"Duplicate hypothesis ID: {h['id']} (use update_hypotheses to modify existing hypotheses)")
            h.setdefault("updated_date", today)
            staged_hyp["hypotheses"].append(h)
            summary["added_hypotheses"].append(h["id"])
        for upd_h in patch.get("update_hypotheses", []):
            hid = str(upd_h.get("id") or "").strip()
            matched_h = next((x for x in staged_hyp["hypotheses"] if x.get("id") == hid), None)
            if matched_h is None:
                raise ValueError(f"Unknown hypothesis ID in update_hypotheses: {hid}")
            for field in ("status", "summary", "notes", "statement", "resolution"):
                if field in upd_h:
                    matched_h[field] = upd_h[field]
            for list_field in ("supporting_sources", "contradicting_sources"):
                if list_field in upd_h:
                    matched_h[list_field] = [resolve_source(s) for s in upd_h[list_field]]
                add_key = f"add_{list_field}"
                if add_key in upd_h:
                    cur_list = matched_h.setdefault(list_field, [])
                    for s in upd_h[add_key]:
                        rs = resolve_source(s)
                        if rs not in cur_list:
                            cur_list.append(rs)
            integrity.check_refs(matched_h, None, source_ids)
            matched_h["updated_date"] = str(upd_h.get("updated_date") or today)
            summary.setdefault("updated_hypotheses", []).append(hid)
        hyp_changed = bool(patch.get("add_hypotheses") or patch.get("update_hypotheses"))
        if merged_id_map:
            for h in staged_hyp["hypotheses"]:
                new_pids = []
                for pid in h.get("person_ids", []):
                    npid = merged_id_map.get(pid, pid)
                    if npid != pid:
                        hyp_changed = True
                    if npid not in new_pids:
                        new_pids.append(npid)
                h["person_ids"] = new_pids
        if hyp_changed:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
                json.dump(staged_hyp, tf, indent=2, ensure_ascii=False)
                tmp_hyp = Path(tf.name)
            try:
                val_hyp(tmp_hyp, person_ids={person["id"] for person in tree["people"]})
            finally:
                tmp_hyp.unlink(missing_ok=True)
        else:
            staged_hyp = None

    staged_ceilings = None
    if patch.get("add_ceilings") or (merged_id_map and ceil_path.is_file()):
        valid_ceiling_states = {"historical_floor", "offline_wall", "online_exhausted"}
        if ceil_path.is_file():
            raw_ceil = json.loads(ceil_path.read_text(encoding="utf-8"))
        else:
            raw_ceil = {
                "schema_version": 1,
                "description": "Explicit verified frontier ceilings separating permanent historical floors, parked offline walls, and exhausted online brick walls.",
                "ceilings": [],
            }
        ceil_by_pid = {
            str(c["person_id"]): dict(c)
            for c in raw_ceil.get("ceilings", [])
            if isinstance(c, dict) and c.get("person_id")
        }
        ceil_changed = False
        if merged_id_map:
            for old_pid, new_pid in merged_id_map.items():
                if old_pid in ceil_by_pid:
                    moved = ceil_by_pid.pop(old_pid)
                    moved["person_id"] = new_pid
                    if new_pid in ceil_by_pid and ceil_by_pid[new_pid] != moved:
                        raise ValueError(f"Conflicting ceilings for merged person {new_pid}")
                    ceil_by_pid[new_pid] = moved
                    ceil_changed = True
        for raw_c in patch.get("add_ceilings", []):
            if not isinstance(raw_c, dict):
                raise ValueError("add_ceilings entries must be objects")
            cpid = merged_id_map.get(str(raw_c.get("person_id") or "").strip(), str(raw_c.get("person_id") or "").strip())
            if not cpid or cpid not in people_by_id:
                raise ValueError(f"add_ceilings references unknown person_id '{cpid}'")
            cst = str(raw_c.get("state") or "").strip()
            if cst not in valid_ceiling_states:
                raise ValueError(
                    f"add_ceilings entry for '{cpid}' has invalid state '{cst}' "
                    f"(allowed: {', '.join(sorted(valid_ceiling_states))})"
                )
            creason = str(raw_c.get("reason") or "").strip()
            if not creason:
                raise ValueError(f"add_ceilings entry for '{cpid}' requires a non-empty 'reason'")
            cev_lvl = str(raw_c.get("evidence_level") or "").strip().lower()
            if cev_lvl != "full_read":
                raise ValueError(
                    f"add_ceilings entry for '{cpid}' cannot log a verified ceiling with "
                    f"evidence_level='{cev_lvl}'; full_read verification is required."
                )
            prior = ceil_by_pid.get(cpid, {})
            req_ids = sorted({str(r).strip() for r in (raw_c.get("request_ids", prior.get("request_ids")) or []) if str(r).strip()})
            if cpid in summary["added_ceilings"]:
                raise ValueError(f"Duplicate ceiling for {cpid}")
            if cpid in ceil_by_pid and (ceil_by_pid[cpid].get("state"), ceil_by_pid[cpid].get("reason")) != (cst, creason):
                raise ValueError(f"Conflicting ceiling for {cpid}. Reconcile the existing stop first.")
            ceil_by_pid[cpid] = {
                **ceil_by_pid.get(cpid, {}),
                **raw_c,
                "evidence_level": cev_lvl,
                "person_id": cpid,
                "state": cst,
                "reason": creason,
                "request_ids": req_ids,
                "reopen_when": str(raw_c.get("reopen_when", prior.get("reopen_when")) or "").strip(),
                "verified_date": str(raw_c.get("verified_date") or prior.get("verified_date") or today).strip(),
            }
            summary["added_ceilings"].append(cpid)
            ceil_changed = True
        if ceil_changed:
            staged_ceilings = {
                "schema_version": 1,
                "description": raw_ceil.get(
                    "description",
                    "Explicit verified frontier ceilings separating permanent historical floors, parked offline walls, and exhausted online brick walls.",
                ),
                "ceilings": [ceil_by_pid[k] for k in sorted(ceil_by_pid)],
            }

    staged_leads: str | None = None
    if patch.get("add_leads") or patch.get("close_leads"):
        if not leads_path.is_file():
            raise ValueError("Missing research-leads.md")
        ltext = leads_path.read_text(encoding="utf-8")
        for cl in patch.get("close_leads", []):
            lid = cl["id"]
            reason = cl.get("reason", "Closed via tree_patch.")
            pattern = re.compile(rf"(?m)(^### {re.escape(lid)}\b.*?\n- \*\*State:\*\*\s*`)([^`]+)(`)", re.S)
            if pattern.search(ltext):
                ltext = pattern.sub(rf"\1closed\3 ({today}: {reason})", ltext, count=1)
                summary["closed_leads"].append(lid)
            else:
                raise ValueError(f"Unknown or malformed lead: {lid}")
        next_lnum = next_lead_number(ltext)
        append_blocks: list[str] = []
        for raw_l in patch.get("add_leads", []):
            lid = raw_l.get("id")
            if not lid or lid == "auto":
                lid = f"LEAD-{next_lnum:03d}"
                next_lnum += 1
            if lid in summary["added_leads"] or re.search(rf"(?m)^### {re.escape(lid)}\b", ltext):
                raise ValueError(f"Duplicate lead ID: {lid}")
            missing_lead_fields = [
                f for f in ("title", "origin", "question", "next_action")
                if not isinstance(raw_l.get(f), str) or not raw_l[f].strip()
            ]
            if missing_lead_fields:
                raise ValueError(
                    f"add_leads entry {lid} missing required non-empty field(s): "
                    f"{', '.join(missing_lead_fields)} "
                    f"(required: title, origin, question, next_action; run 'genealogy patch --schema')"
                )
            state = raw_l.get("state", "inbox")
            origin = raw_l["origin"].strip()
            question = raw_l["question"].strip()
            next_act = raw_l["next_action"].strip()
            block = (
                f"\n### {lid} — {raw_l['title'].strip()}\n\n"
                f"- **State:** `{state}`.\n"
                f"- **Origin:** {origin}\n"
                f"- **Question and value:** {question}\n"
                f"- **Next action and decision:** {next_act}\n"
            )
            append_blocks.append(block)
            summary["added_leads"].append(lid)
        if append_blocks:
            ltext = ltext.rstrip() + "\n" + "".join(append_blocks)
        staged_leads = ltext

    # 5a. FRIC-654 non-blocking advisory: surface open leads naming the same book/page or film/image
    if added_source_records and leads_path.is_file():
        active_leads_text = staged_leads if staged_leads is not None else leads_path.read_text(encoding="utf-8")
        closing_ids = {str(cl.get("id") or "") for cl in patch.get("close_leads", []) if isinstance(cl, dict)}
        summary["open_leads_matching_added_sources"] = find_open_leads_matching_sources(
            added_source_records,
            active_leads_text,
            closing_lead_ids=closing_ids,
        )

    # 5b. RFC-006 non-blocking proof-audit advisory over relationships added/updated in this delta
    touched_rel_keys: set[str] = set()
    for raw_r in list(patch.get("add_relationships", [])) + list(patch.get("update_relationships", [])):
        rtype = raw_r.get("type", "unknown")
        if rtype == "parent":
            a, b = raw_r.get("parent", ""), raw_r.get("child", "")
        else:
            a, b = raw_r.get("person1", ""), raw_r.get("person2", "")
        if a and b:
            touched_rel_keys.add(f"{rtype}:{a}:{b}")
    if touched_rel_keys:
        try:
            import proof_audit  # type: ignore[import-not-found]  # local tools module
            summary["proof_advisory"] = proof_audit.advisory_for_delta(
                root, tree, sdata["sources"], touched_rel_keys
            )
        except Exception:
            pass

    summary["operation_counts"] = integrity.counts(original)
    summary["proposal_sha256"] = integrity.digest(original)
    summary["identical_relationship_indices"] = duplicate_relationships
    if dry_run:
        return summary
    receipts = integrity.verify_bundle(original, proposal_path, mark_dirs)

    # 6. Transactional multi-file staging & swap (every payload has already passed full validation;
    # stage all temp files first and roll back already-swapped files if any replace fails).
    pending_writes: list[tuple[Path, str]] = [
        (tree_path, json.dumps(tree, indent=2, ensure_ascii=False) + "\n"),
        (sources_path, json.dumps(sdata, indent=2, ensure_ascii=False) + "\n"),
    ]
    if staged_cov is not None:
        pending_writes.append((cov_path, json.dumps(staged_cov, indent=2, ensure_ascii=False) + "\n"))
    if staged_dis is not None:
        pending_writes.append((dis_path, json.dumps(staged_dis, indent=2, ensure_ascii=False) + "\n"))
    if staged_hyp is not None:
        pending_writes.append((hyp_path, json.dumps(staged_hyp, indent=2, ensure_ascii=False) + "\n"))
    if staged_ceilings is not None:
        pending_writes.append((ceil_path, json.dumps(staged_ceilings, indent=2, ensure_ascii=False) + "\n"))
    if staged_leads is not None:
        pending_writes.append((leads_path, staged_leads))
    for directory, receipt in receipts.items():
        receipt.update(integrated_date=today, batch_sha256=summary["proposal_sha256"],
                       added_sources=summary["added_sources"], added_people=summary["added_people"],
                       added_coverage=summary["added_coverage"])
        if receipt["proposal_sha256"] == summary["proposal_sha256"]:
            receipt["identical_relationship_indices"] = duplicate_relationships
            if summary.get("shadowed_events"):
                receipt["shadowed_events"] = summary["shadowed_events"]
            receipt["already_removed"] = summary["already_removed"]
        pending_writes.append((directory / ".integrated.json", json.dumps(receipt, indent=2) + "\n"))
    atomic_write_batch(pending_writes)

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("patch_file", nargs="?", help="Path to compact JSON delta file")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--dry-run", action="store_true", help="Validate and audit without writing files")
    parser.add_argument("--token", help="Token for the active integration claim (required to write on main)")
    parser.add_argument("--allow-errors", action="store_true")
    parser.add_argument("--strict-types", action="store_true", help="Reject non-canonical source type strings")
    parser.add_argument("--strict-epistemic", action="store_true", help="Reject legacy v1 status strings instead of auto-mapping via the Expand-Contract shim")
    parser.add_argument(
        "--auto-ids",
        action="store_true",
        help="Normalize hardcoded sequential IDs (S\\d+, COV-\\d+, DIS-\\d+, HYP-\\d+) to 'auto' before validation/allocation",
    )
    parser.add_argument(
        "--mark-integrated",
        action="store_true",
        help="On non-dry-run apply, write .integrated.json beside patch_file so staging deltas never register as unintegrated phantoms",
    )
    parser.add_argument(
        "--also-mark",
        nargs="*",
        default=[],
        help="Additional constituent worker delta files or contribution dirs to stamp with .integrated.json on non-dry-run apply",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow re-applying a proposal whose contribution directory already has a .integrated.json receipt",
    )
    parser.add_argument("--schema", action="store_true", help="Print allowed patch keys, required fields, and status enums")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.schema:
        if args.json:
            print(json.dumps(schema_reference(), indent=2, ensure_ascii=False))
        else:
            print(format_schema_text())
        return 0
    if not args.patch_file:
        parser.error("the following arguments are required: patch_file (or pass --schema)")

    patch = json.loads(Path(args.patch_file).read_text(encoding="utf-8"))
    mark_dirs: list[Path] = []
    if (args.mark_integrated or args.also_mark) and not args.dry_run:
        if args.mark_integrated:
            mark_dirs.append(Path(args.patch_file).resolve().parent)
        for extra in args.also_mark or []:
            ep = Path(extra)
            if not ep.exists():
                ep = Path(args.root) / extra
            if not ep.exists():
                ep = Path(args.root) / "research/contributions" / extra
            if ep.is_file():
                mark_dirs.append(ep.resolve().parent)
            elif ep.is_dir():
                mark_dirs.append(ep.resolve())
            else:
                raise ValueError(f"Missing constituent: {extra}")
    summary = apply_patch(
        patch,
        root=Path(args.root),
        dry_run=args.dry_run,
        allow_errors=args.allow_errors,
        strict_types=args.strict_types,
        strict_epistemic=args.strict_epistemic,
        auto_ids=args.auto_ids,
        integration_token=args.token if args.token is not None else (
            os.environ.get("GENEALOGY_INTEGRATION_TOKEN") or os.environ.get("AUTORESEARCH_INTEGRATION_TOKEN")
        ),
        mark_dirs=mark_dirs or None,
        patch_file_name=Path(args.patch_file).name,
        proposal_path=Path(args.patch_file),
        force=args.force,
    )
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        tag = "[DRY-RUN] " if args.dry_run else ""
        a = summary["audit"]
        print(
            f"{tag}Patch OK: +{len(summary['added_sources'])} sources, +{len(summary['added_people'])} people, "
            f"~{len(summary['updated_people'])} updated, merged={len(summary['merged_people'])}, "
            f"+{summary['added_relationships']} rels, +{len(summary['added_coverage'])} cov, "
            f"+{len(summary['added_disambiguations'])} dis, +{len(summary['added_hypotheses'])} hyp, "
            f"+{len(summary['added_leads'])}/-{len(summary['closed_leads'])} leads\n"
            f"Audit: {a['people']} people, {a['relationships']} rels, max Gen {a['max_generation']}, "
            f"{a['errors']} errors, {a['warnings']} warnings, {a['collapses']} collapses"
        )
        if summary["legacy_status_mappings"]:
            print(
                f"[SCHEMA v{EPISTEMIC_SCHEMA_VERSION} SHIM] Auto-mapped {len(summary['legacy_status_mappings'])} legacy v1 status(es) -> v2 "
                f"(run `genealogy patch --schema` for Epistemic Schema v{EPISTEMIC_SCHEMA_VERSION}):"
            )
            for m in summary["legacy_status_mappings"][:10]:
                print(f"  - {m['kind']} {m['target']}: '{m['from']}' -> status='{m['to']}', basis='{m['basis']}'")
        for s in summary.get("shadowed_events") or []:
            print(
                f"[SHADOWED EVENT] {s['person_id']}: add_events adds a {s['type']} "
                f"({s['new_date'] or 'no date'}, {s['new_status'] or 'no status'}) beside an existing one "
                f"({s['existing_date'] or 'no date'}, {s['existing_status'] or 'no status'}) - {s['reason']}. "
                f"add_events APPENDS; if this reading supersedes the existing entry, use \"events\" to REPLACE it."
            )
        for w in summary["epistemic_warnings"][:10]:
            print(f"[EPISTEMIC CALIBRATION] {w}")
        if summary.get("proof_advisory"):
            print(f"[PROOF AUDIT ADVISORY] {len(summary['proof_advisory'])} touched edge(s) flagged:")
            for line in summary["proof_advisory"][:10]:
                print(line)
        if summary.get("open_leads_matching_added_sources"):
            hits = summary["open_leads_matching_added_sources"]
            print(f"[OPEN LEADS MATCHING ADDED SOURCES] {len(hits)} open lead(s) name the same book/page or film/image (consider closing via close_leads):")
            for h in hits[:10]:
                print(f"  - {h['lead_id']} [{h['lead_state']}] ({', '.join(h['matched_locators'])}) <-> {h['source_id']}: {h['lead_title']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
