"""Canonical Epistemic Schema v2 vocabulary, rubrics, and Expand-Contract compatibility shim.

Separates two orthogonal dimensions on relationships and events in family/tree.json:
  1. `status` (confidence tier): verified | documented | strongly_supported | likely | candidate | disputed
  2. `basis`  (evidence origin): original_record | parish_transcription | secondary_compilation |
                                 heraldic_visitation | indirect_records | family_memory |
                                 obituary | dna | estimated | provisional_reading

During the Expand-Contract rollout around live concurrent bots, legacy v1 status strings
(confirmed, record_reported, document_reported, probable, family_reported, obituary_reported,
estimated, provisional_reading, provisional_identity) are transparently normalized into v2
`(status, basis)` pairs with an explicit deprecation log.
"""

from __future__ import annotations

import re
from typing import Any
import unicodedata

SCHEMA_VERSION = 2

VALID_STATUSES: tuple[str, ...] = (
    "verified",
    "documented",
    "strongly_supported",
    "likely",
    "candidate",
    "disputed",
)
VALID_STATUS_SET: frozenset[str] = frozenset(VALID_STATUSES)

VALID_BASES: tuple[str, ...] = (
    "original_record",
    "parish_transcription",
    "secondary_compilation",
    "heraldic_visitation",
    "indirect_records",
    "family_memory",
    "obituary",
    "dna",
    "estimated",
    "provisional_reading",
)
VALID_BASIS_SET: frozenset[str] = frozenset(VALID_BASES)

# English parish registers were instituted by Thomas Cromwell's injunctions of September 1538.
PARISH_TRANSCRIPTION_MIN_YEAR = 1538

LEGACY_STATUS_SET: frozenset[str] = frozenset({
    "confirmed",
    "record_reported",
    "document_reported",
    "probable",
    "family_reported",
    "obituary_reported",
    "memorial_reported",
    "estimated",
    "provisional_reading",
    "provisional_identity",
})

STATUS_RANK: dict[str, int] = {
    "verified": 5,
    "documented": 4,
    "strongly_supported": 3,
    "likely": 2,
    "candidate": 1,
    "disputed": 0,
}

# Primary-original vital/archival record types (direct contemporaneous or official registers)
ORIGINAL_VITAL_TYPES: frozenset[str] = frozenset({
    "civil register",
    "parish register",
    "civil register processetto",
    "original archival / government record",
    "original probate record",
    "civil register or marriage exhibit",
    "original civil register",
    "original notarial / land record",
    "civil exhibit",
    "original military record",
    "original immigration manifest",
    "original gravestone / cemetery record",
})

PARISH_TRANSCRIPTION_TYPES: frozenset[str] = frozenset({
    "published parish transcription",
})

SECONDARY_COMPILATION_TYPES: frozenset[str] = frozenset({
    "secondary compilation / index",
})

# Heraldic Visitation pedigree editions (excluding mixed primary-record bundles)
HERALDIC_VISITATION_RE = re.compile(
    r"\b(visitation of\b|pedigrees made at the visitation|heraldic visitation)\b",
    re.I,
)
MIXED_PRIMARY_BUNDLE_RE = re.compile(
    r"\b(primary records bundle|wills index|probate acts|church surveys)\b",
    re.I,
)

def _build_secondary_compilation_re() -> re.Pattern[str]:
    base_parts = [
        r"victoria history of the county",
        r"complete peerage",
        r"rolls series",
        r"brut y tywysogion",
        r"annales cambriae",
        r"pedigrees from jesus college",
        r"y cymmrodor",
        r"harleian ms\.?\s*3859",
        r"annals of ulster",
        r"annals of tigernach",
        r"chronicum scotorum",
        r"anglo-saxon chronicle",
        r"giraldi cambrensis",
        r"english historical review",
        r"burke'?s (?:peerage|landed gentry)",
        r"county history",
    ]
    try:
        from genealogy_harness.config import load_archive_config, resolve_archive_root
        extra = (load_archive_config(resolve_archive_root()).get("epistemic") or {}).get("secondary_compilation_patterns") or []
        base_parts.extend(str(p) for p in extra if str(p).strip())
    except Exception:
        pass
    return re.compile("(" + "|".join(base_parts) + ")", re.I)


# Secondary county histories, peerages, chronicles, & compiled pedigrees (extensible via archive.config.json)
SECONDARY_COMPILATION_RE = _build_secondary_compilation_re()

CONFLICT_RE = re.compile(
    r"\b(conflict(?:ing|s)?|disput(?:ed|e)|contradict(?:s|ed|ing|ory)?|competing)\b",
    re.I,
)
CAVEAT_RE = re.compile(
    r"\b(candidate|unverified|uncertain|not proved|unproven|remains probable|doubt|"
    r"discrepanc(?:y|ies)|no birth|cannot yet|open question|remains open|tentative|"
    r"pending pre-\d{4}|pending .*baptism|pending .*birth|not yet verified|not held)\b",
    re.I,
)

RUBRIC_COMPACT_LINES: tuple[str, ...] = (
    "- **Epistemic Schema v2 (`status` + optional `basis` + `independence_group`):**",
    "  - `verified`: >=2 independent primary chains (`independence_group`, >=1 original) or 1 original + DNA/corroboration; copies/mirrors/indexes of one record share one `independence_group`; `documented`: >=1 original or verbatim parish transcription (>=1538), no conflict.",
    "  - `strongly_supported`: ~90-98% convergence (>=2 interlocking records); `likely`: ~65-85% with gap/discrepancy or single compilation/Visitation/census (no blanket `probable`); `candidate`: unproven; `disputed`: contradicting primaries (`HYP-NNN`).",
    "  - `basis`: `original_record` (default), `parish_transcription`, `secondary_compilation`, `heraldic_visitation`, `indirect_records`, `family_memory`, `obituary`, `dna`, `estimated`, `provisional_reading`.",
)

INDEPENDENCE_PLACEHOLDERS: frozenset[str] = frozenset({
    "",
    "?",
    "-",
    "--",
    "n/a",
    "na",
    "none",
    "null",
    "unknown",
    "tbd",
    "pending",
    "unspecified",
    "unclear",
})

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$", re.I)


def normalize_independence_group(value: Any) -> str | None:
    """Normalize an `independence_group` token (Unicode NFC, case-folded, whitespace-collapsed).

    Returns None when blank or a known placeholder (`?`, `unknown`, `n/a`, etc.).
    """
    if value is None:
        return None
    raw = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value)).strip())
    if not raw or raw.casefold() in INDEPENDENCE_PLACEHOLDERS:
        return None
    return raw.casefold()


def is_placeholder_independence_group(value: Any) -> bool:
    """Return True when a source explicitly supplied a non-empty placeholder like `?` or `unknown`."""
    if value is None:
        return False
    raw = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value)).strip())
    return bool(raw) and raw.casefold() in INDEPENDENCE_PLACEHOLDERS


def _normalized_sha256(src: dict) -> str | None:
    raw = str(src.get("sha256") or "").strip().lower()
    return raw if _SHA256_HEX_RE.fullmatch(raw) else None


def analyze_independence_groups(
    source_ids: list[str],
    sources_by_id: dict[str, dict],
) -> dict[str, Any]:
    """Count independent documentary chains across `source_ids` (copy-chain deduplication).

    Sources sharing the same normalized `independence_group` OR identical 64-hex `sha256`
    collapse into a single documentary chain so mirrors, indexes, transcripts, and reprints
    cannot inflate corroboration counts.
    """
    seen_sids: list[str] = []
    for sid in source_ids:
        s = str(sid or "").strip()
        if s and s not in seen_sids:
            seen_sids.append(s)

    chains: dict[str, list[str]] = {}
    sha_to_group: dict[str, tuple[str, str]] = {}
    sha_conflicts: list[dict[str, Any]] = []
    placeholders: list[str] = []

    for sid in seen_sids:
        src = sources_by_id.get(sid) or {}
        raw_ig = src.get("independence_group")
        if is_placeholder_independence_group(raw_ig):
            placeholders.append(sid)
        norm_ig = normalize_independence_group(raw_ig)
        sha = _normalized_sha256(src)

        if sha and norm_ig:
            prev = sha_to_group.get(sha)
            if prev is not None and prev[0] != norm_ig:
                sha_conflicts.append({
                    "sha256": sha,
                    "source_a": prev[1],
                    "group_a": prev[0],
                    "source_b": sid,
                    "group_b": norm_ig,
                })
            else:
                sha_to_group[sha] = (norm_ig, sid)

        if norm_ig:
            chain_key = f"ig:{norm_ig}"
        elif sha:
            chain_key = f"sha256:{sha}"
        else:
            chain_key = f"src:{sid}"
        chains.setdefault(chain_key, []).append(sid)

    distinct = len(chains)
    collapsed = len(seen_sids) >= 2 and distinct == 1
    return {
        "source_count": len(seen_sids),
        "distinct_chains": distinct,
        "chains": chains,
        "collapsed_copies": collapsed,
        "placeholder_sources": placeholders,
        "sha256_conflicts": sha_conflicts,
    }


def _source_types(source_ids: list[str], sources_by_id: dict[str, dict]) -> list[str]:
    out: list[str] = []
    for sid in source_ids:
        src = sources_by_id.get(sid)
        if src:
            out.append(str(src.get("type", "")).strip().lower())
    return out


def _is_primary_original_source(src: dict) -> bool:
    """Return True if a source is a primary original record by source_grade or type."""
    if str(src.get("source_grade") or "").strip().lower() == "primary_original":
        return True
    raw_type = str(src.get("type") or "").strip().lower()
    if raw_type in ORIGINAL_VITAL_TYPES:
        return True
    return re.sub(r"[-_]+", " ", raw_type) in ORIGINAL_VITAL_TYPES


def is_heraldic_visitation_source(source: dict) -> bool:
    """Return True if a source record is a Heraldic Visitation pedigree volume/return."""
    stype = str(source.get("type", "")).strip().lower()
    if stype in ORIGINAL_VITAL_TYPES or stype in PARISH_TRANSCRIPTION_TYPES:
        return False
    title = str(source.get("title", "") or "")
    if MIXED_PRIMARY_BUNDLE_RE.search(title):
        return False
    return bool(HERALDIC_VISITATION_RE.search(title))


def is_secondary_compilation_source(source: dict) -> bool:
    """Return True if a source is a secondary compilation, county history, chronicle, or Visitation."""
    stype = str(source.get("type", "")).strip().lower()
    if stype in ORIGINAL_VITAL_TYPES or stype in PARISH_TRANSCRIPTION_TYPES:
        return False
    if stype in SECONDARY_COMPILATION_TYPES:
        return True
    if is_heraldic_visitation_source(source):
        return True
    title = str(source.get("title", "") or "")
    if MIXED_PRIMARY_BUNDLE_RE.search(title):
        return False
    return bool(SECONDARY_COMPILATION_RE.search(title))


def classify_secondary_basis(
    source_ids: list[str],
    sources_by_id: dict[str, dict],
) -> str | None:
    """Return 'heraldic_visitation' or 'secondary_compilation' when ALL cited sources qualify.

    Returns None if source_ids is empty, any cited source is missing from sources_by_id,
    or any cited source is a primary original/derivative non-compilation record.
    """
    if not source_ids:
        return None
    srcs: list[dict] = []
    for sid in source_ids:
        src = sources_by_id.get(sid)
        if not src:
            return None
        srcs.append(src)
    if all(is_heraldic_visitation_source(s) for s in srcs):
        return "heraldic_visitation"
    if all(is_secondary_compilation_source(s) for s in srcs):
        return "secondary_compilation"
    return None


def infer_basis(
    source_ids: list[str],
    sources_by_id: dict[str, dict],
    note: str = "",
    *,
    status: str = "",
    raw_status: str = "",
) -> str | None:
    """Infer non-default provenance `basis` from sources, note, and status.

    Returns None when the default `original_record` applies (keeping tree.json lean).
    """
    if raw_status == "family_reported":
        stypes = _source_types(source_ids, sources_by_id)
        if not any(t in ORIGINAL_VITAL_TYPES for t in stypes):
            return "family_memory"
    if raw_status == "obituary_reported":
        return "obituary"
    if raw_status == "estimated":
        return "estimated"
    if raw_status == "provisional_reading":
        return "provisional_reading"

    stypes = _source_types(source_ids, sources_by_id)
    nl = (note or "").lower()

    if any(t == "dna analysis" for t in stypes) or (
        "genetic genealogy" in nl and not any(t in ORIGINAL_VITAL_TYPES for t in stypes)
    ):
        return "dna"
    if stypes and all(t in PARISH_TRANSCRIPTION_TYPES for t in stypes):
        return "parish_transcription"
    sec_basis = classify_secondary_basis(source_ids, sources_by_id)
    if sec_basis:
        return sec_basis
    if stypes and all(t == "family recollection" for t in stypes):
        return "family_memory"
    if stypes and all(t in {"original newspaper", "original photograph"} for t in stypes) and "obituar" in nl:
        return "obituary"
    if re.search(r"\b(provisional reading|reading uncertain|unclear handwriting)\b", nl):
        return "provisional_reading"
    if status == "strongly_supported" and not any(t in ORIGINAL_VITAL_TYPES for t in stypes):
        return "indirect_records"
    if status == "likely" and not any(t in ORIGINAL_VITAL_TYPES | PARISH_TRANSCRIPTION_TYPES for t in stypes):
        return "indirect_records"
    return None


def map_legacy_status(
    raw_status: str | None,
    source_ids: list[str],
    sources_by_id: dict[str, dict],
    note: str = "",
    *,
    kind: str = "relationship",
    event_date: str = "",
) -> tuple[str, str | None]:
    """Deterministically translate a legacy v1 status (or missing event status) to v2 `(status, basis)`."""
    st = (raw_status or "").strip()
    stypes = _source_types(source_ids, sources_by_id)
    n_orig = sum(1 for t in stypes if t in ORIGINAL_VITAL_TYPES)
    n_bvr = sum(1 for t in stypes if t in PARISH_TRANSCRIPTION_TYPES)
    n_total = len(source_ids)
    nl = (note or "").lower()
    nl_clean = re.sub(r"promoted from candidate(?:\s+to\s+\w+)?", "", nl)
    has_conflict = bool(CONFLICT_RE.search(nl_clean))
    has_caveat = bool(CAVEAT_RE.search(nl_clean))

    if st in VALID_STATUS_SET:
        return st, infer_basis(source_ids, sources_by_id, note, status=st)

    if not st:
        # Missing event status backfill
        if re.search(r"^(?:about|c\.|circa|before|after|est)\b", (event_date or "").strip(), re.I):
            return "documented", "estimated"
        if n_orig >= 1:
            return "documented", None
        if n_bvr >= 1:
            return "documented", "parish_transcription"
        if any(t == "census" for t in stypes):
            return "documented", None
        if any(t == "family recollection" for t in stypes):
            return "strongly_supported", "family_memory"
        return "documented", infer_basis(source_ids, sources_by_id, note, status="documented")

    if st == "provisional_identity":
        return "candidate", "indirect_records"

    if st == "provisional_reading":
        return "likely", "provisional_reading"

    if st == "estimated":
        return "documented" if (n_orig >= 1 or n_bvr >= 1) else "likely", "estimated"

    if st == "family_reported":
        if n_orig >= 1:
            return "documented", "family_memory"
        return "strongly_supported", "family_memory"

    if st == "obituary_reported":
        return "documented", "obituary"

    if st == "memorial_reported":
        return "documented", "indirect_records"

    if st == "confirmed":
        if kind == "relationship":
            if n_orig >= 2 or (n_orig >= 1 and n_total >= 2):
                return "verified", None
            if n_orig >= 1:
                return "documented", None
            if n_bvr >= 1:
                return "documented", "parish_transcription"
            return "strongly_supported", "indirect_records"
        # Event confirmed: single direct original record is documented; multi-source or corroborated is verified
        if n_orig >= 1:
            return "verified", None
        if n_bvr >= 1:
            return "documented", "parish_transcription"
        return "documented", infer_basis(source_ids, sources_by_id, note, status="documented")

    if st in {"record_reported", "document_reported"}:
        if kind == "relationship":
            if n_orig >= 2:
                return "verified", None
            if n_orig >= 1:
                return "documented", None
            if n_bvr >= 1:
                return "documented", "parish_transcription"
            if n_total >= 2:
                return "strongly_supported", "indirect_records"
            return "documented", infer_basis(source_ids, sources_by_id, note, status="documented")
        # Event
        if n_bvr >= 1 and n_orig == 0:
            return "documented", "parish_transcription"
        return "documented", infer_basis(source_ids, sources_by_id, note, status="documented")

    if st == "probable":
        if has_conflict and kind == "relationship":
            return "disputed", None
        if n_bvr >= 1 and n_orig == 0:
            if has_caveat:
                return "likely", "parish_transcription"
            return "documented", "parish_transcription"
        if kind == "relationship":
            if n_orig >= 2 and not has_caveat:
                return "verified", None
            if n_orig >= 1 and not has_caveat:
                return "strongly_supported", None
            if n_total >= 2 and not has_caveat:
                return "strongly_supported", "indirect_records"
            return "likely", infer_basis(source_ids, sources_by_id, note, status="likely")
        # Event probable
        if n_orig >= 1 and not has_caveat:
            return "documented", None
        return "likely", infer_basis(source_ids, sources_by_id, note, status="likely")

    raise ValueError(f"Unknown epistemic status: {raw_status!r}")


def normalize_epistemic(
    item: dict[str, Any],
    source_ids: list[str],
    sources_by_id: dict[str, dict],
    *,
    kind: str = "relationship",
    strict: bool = False,
) -> tuple[str, str | None, dict[str, str] | None, list[str]]:
    """Validate and normalize `(status, basis)` on a relationship or event dict.

    Returns `(status, basis, legacy_mapping_info, warnings)`.
    If `strict=True`, legacy v1 statuses raise ValueError (Stage 4 Contract mode).
    """
    raw_status = item.get("status")
    raw_basis = item.get("basis")
    note = str(item.get("note", "") or "")
    event_date = str(item.get("date", "") or "")
    warnings: list[str] = []
    legacy_info: dict[str, str] | None = None

    if raw_basis is not None and raw_basis not in VALID_BASIS_SET:
        raise ValueError(
            f"Invalid epistemic basis {raw_basis!r} (allowed: {', '.join(VALID_BASES)})"
        )

    if raw_status in VALID_STATUS_SET:
        status = str(raw_status)
        basis = raw_basis if raw_basis and raw_basis != "original_record" else None
    elif raw_status in LEGACY_STATUS_SET or (raw_status is None and kind == "event"):
        if strict and raw_status is not None:
            raise ValueError(
                f"Legacy epistemic status {raw_status!r} rejected in strict v2 mode "
                f"(allowed: {', '.join(VALID_STATUSES)})"
            )
        status, inferred_basis = map_legacy_status(
            raw_status,
            source_ids,
            sources_by_id,
            note,
            kind=kind,
            event_date=event_date,
        )
        basis = raw_basis if (raw_basis and raw_basis != "original_record") else inferred_basis
        legacy_info = {
            "from": str(raw_status or "<missing>"),
            "to": status,
            "basis": basis or "original_record",
        }
    else:
        raise ValueError(
            f"Invalid epistemic status {raw_status!r} (allowed: {', '.join(VALID_STATUSES)})"
        )

    # Structural calibration warnings (soft guardrails against LLM over/under-confidence)
    n_orig = sum(
        1
        for sid in source_ids
        if (src := sources_by_id.get(sid)) is not None and _is_primary_original_source(src)
    )
    if kind == "relationship" and status == "verified" and n_orig == 0 and basis != "dna":
        warnings.append(
            f"Relationship marked 'verified' lacks a primary original source (sources={source_ids})"
        )
    if status == "verified" and len(source_ids) >= 2:
        ig_info = analyze_independence_groups(source_ids, sources_by_id)
        if ig_info["collapsed_copies"]:
            only_chain = next(iter(ig_info["chains"]))
            warnings.append(
                f"{kind.capitalize()} marked 'verified' cites {ig_info['source_count']} sources "
                f"that collapse to 1 independent documentary chain ({only_chain}; sources={source_ids})"
            )
    if kind == "relationship" and status == "likely" and n_orig >= 3 and not CAVEAT_RE.search(note):
        warnings.append(
            f"Relationship marked 'likely' has {n_orig} original sources and no noted caveat — check if 'strongly_supported' or 'documented'"
        )

    return status, basis, legacy_info, warnings
