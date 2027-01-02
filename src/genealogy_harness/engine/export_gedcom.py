#!/usr/bin/env python3
"""Dependency-free GEDCOM 7.0 & 5.5.1 exporter and validator for family/tree.json.

Supports full owner-archive backups as well as privacy-redacted biological-only
exports (--bio-only --no-living) ready for AncestryDNA / MyHeritage ThruLines.

Usage:
  python3 tools/export_gedcom.py --bio-only --no-living --out output/gedcom/family-bio-public.ged
  python3 tools/export_gedcom.py --out output/gedcom/family-full-private.ged
  python3 tools/export_gedcom.py --validate output/gedcom/family-bio-public.ged
"""

from __future__ import annotations

import argparse
from collections import defaultdict, deque
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

from genealogy_harness.config import (
    load_archive_config as _load_archive_config,
    resolve_archive_root as _resolve_archive_root,
)
ROOT = _resolve_archive_root()
DEFAULT_TREE = ROOT / "family/tree.json"
DEFAULT_SOURCES = ROOT / "family/sources.json"

_CACHED_LIVING_CUTOFF_YEARS: int | None = None


def _default_living_cutoff_years() -> int:
    global _CACHED_LIVING_CUTOFF_YEARS
    if _CACHED_LIVING_CUTOFF_YEARS is None:
        try:
            _CACHED_LIVING_CUTOFF_YEARS = int(
                (_load_archive_config(ROOT).get("privacy") or {}).get("living_cutoff_years", 110)
            )
        except Exception:
            _CACHED_LIVING_CUTOFF_YEARS = 110
    return _CACHED_LIVING_CUTOFF_YEARS

ADOPTIVE_KINDS: frozenset[str] = frozenset({"adoptive", "legal"})
NON_BIO_KINDS: frozenset[str] = frozenset({"adoptive", "legal", "foster"})
YEAR_RE = re.compile(r"\b([5-9]\d{2}|1\d{3}|20[0-2]\d)\b")
_ANY_YEAR_RE = re.compile(r"\b(1[0-9]{3}|2[0-9]{3})\b")
ISO_FULL_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
ISO_YM_RE = re.compile(r"^(\d{4})-(\d{2})$")
ISO_Y_RE = re.compile(r"^(\d{3,4})$")
MONTH_ABBR = ("", "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")

VALID_PEDI_VALUES: frozenset[str] = frozenset({"birth", "adopted", "foster", "sealing", "other"})
GEDCOM_LINE_RE = re.compile(r"^(\d+)\s+(?:(@[A-Za-z0-9_]+@)\s+)?([A-Za-z0-9_]+)(?:\s(.*))?$")
XREF_PTR_RE = re.compile(r"^@([A-Za-z0-9_]+)@$")

EVENT_TAG_MAP: dict[str, str] = {
    "birth": "BIRT",
    "baptism": "BAPM",
    "death": "DEAT",
    "burial": "BURI",
    "cemetery": "BURI",
    "residence": "RESI",
    "childhood residence": "RESI",
    "immigration": "IMMI",
    "emigration": "EMIG",
    "naturalization": "NATU",
    "census": "CENS",
    "occupation": "OCCU",
    "occupation listing": "OCCU",
    "education": "EDUC",
    "schooling": "EDUC",
    "probate": "PROB",
    "will": "WILL",
    "divorce": "DIV",
}


_OPEN_DEATH_DATE_RE = re.compile(
    r"\b(?:after|aft\.?|post|since|living|alive|unknown|reserved|pre[- ]?need|cenotaph|empty|blank|none|n/a)\b|^\s*>|\?",
    re.I,
)
_NON_DEATH_PLOT_RE = re.compile(
    r"\b(?:reserved|pre[- ]?need|cenotaph|empty\s+(?:plot|grave)|blank\s+(?:stone|marker)|(?:still|is|reported)\s+(?:living|alive)|alive\s+per\s+family|living\s+plot)\b",
    re.I,
)


def _event_proves_death(ev: dict, current_year: int) -> bool:
    """Return True only when an event establishes a confirmed past death/burial (never a reserved plot or future/open 'after YYYY')."""
    etype = str(ev.get("type") or "").strip().lower()
    if etype not in {"death", "burial", "cemetery"}:
        return False
    date_str = str(ev.get("date") or "").strip()
    if _OPEN_DEATH_DATE_RE.search(date_str):
        return False
    note_blob = " ".join(
        str(ev.get(k) or "")
        for k in ("date", "note", "notes", "detail", "description", "place")
    )
    if _NON_DEATH_PLOT_RE.search(note_blob):
        return False
    yrs = [int(y) for y in _ANY_YEAR_RE.findall(date_str)]
    if yrs and max(yrs) > current_year:
        return False
    if etype == "cemetery":
        # A bare cemetery plot or undated grave marker does not prove death unless a past year is recorded.
        return bool(yrs and max(yrs) <= current_year)
    return True


def is_living_person(
    person: dict,
    current_year: int | None = None,
    *,
    cutoff_years: int | None = None,
    assume_undated_living: bool = False,
) -> bool:
    """Conservatively determine whether a person may be living for --no-living redaction."""
    if current_year is None:
        current_year = datetime.now(timezone.utc).year
    if cutoff_years is None:
        cutoff_years = _default_living_cutoff_years()

    if person.get("living") is False:
        return False
    # Explicit living/immediate-family privacy markers take precedence over undated cemetery plots.
    if (
        person.get("living") is True
        or person.get("birth_date_visibility") == "year"
        or person.get("family_group") == "immediate"
    ):
        return True

    evs = person.get("events", [])
    raw_death = person.get("death")
    if raw_death:
        if isinstance(raw_death, dict):
            if _event_proves_death({"type": "death", **raw_death}, current_year):
                return False
        elif _event_proves_death({"type": "death", "date": str(raw_death)}, current_year):
            return False
    if any(isinstance(e, dict) and _event_proves_death(e, current_year) for e in evs):
        return False

    birth_years: list[int] = []
    other_years: list[int] = []
    if person.get("birth"):
        birth_years.extend(int(y) for y in YEAR_RE.findall(str(person["birth"])))
    for ev in evs:
        etype = str(ev.get("type") or "").lower()
        yrs = [int(y) for y in YEAR_RE.findall(str(ev.get("date") or ""))]
        if etype in {"birth", "baptism"}:
            birth_years.extend(yrs)
        elif etype not in {"note", "dna"}:
            other_years.extend(yrs)

    if birth_years:
        return min(birth_years) >= (current_year - cutoff_years)
    if other_years:
        return max(other_years) >= (current_year - max(75, cutoff_years - 30))
    return assume_undated_living


_NAME_SUFFIXES = frozenset({"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "v", "phd", "md", "esq"})


def _collect_living_name_variants(
    people_iter: list[dict] | tuple[dict, ...],
    living_pred,
    *,
    include_ids: bool = True,
) -> list[str]:
    """Collect canonical names, aliases, First-Last/reversed variants, and canonical IDs for all living people."""
    names: set[str] = set()
    for p in people_iter:
        if not living_pred(p):
            continue
        pid = str(p.get("id") or "").strip()
        if include_ids and len(pid) >= 5:
            names.add(pid)
        raw_vals: list[str] = []
        if p.get("name"):
            raw_vals.append(str(p["name"]))
        for al in (p.get("aliases") or []):
            if isinstance(al, dict):
                if al.get("name"):
                    raw_vals.append(str(al["name"]))
            elif al:
                raw_vals.append(str(al))
        for raw in raw_vals:
            clean = re.sub(r"\s+", " ", raw).strip()
            if len(clean) >= 4:
                names.add(clean)
            no_paren = re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", " ", clean)).strip()
            if len(no_paren) >= 4:
                names.add(no_paren)
            toks = [t.strip(",") for t in no_paren.split() if t.strip(",")]
            while len(toks) > 2 and toks[-1].lower() in _NAME_SUFFIXES:
                toks.pop()
            if len(toks) >= 2:
                first, last = toks[0], toks[-1]
                if len(first) >= 2 and len(last) >= 2:
                    fl = f"{first} {last}"
                    if len(fl) >= 4:
                        names.add(fl)
                    names.add(f"{last}, {first}")
    return sorted(names, key=len, reverse=True)


_REDACT_RE_CACHE: dict[tuple[str, ...], re.Pattern[str] | None] = {}


def _compiled_living_re(living_names: list[str]) -> re.Pattern[str] | None:
    terms = tuple(n for n in living_names if len(n) >= 4)
    if not terms:
        return None
    cached = _REDACT_RE_CACHE.get(terms)
    if cached is not None:
        return cached
    pat = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(n) for n in terms) + r")(?!\w)",
        flags=re.IGNORECASE,
    )
    if len(_REDACT_RE_CACHE) >= 16:
        _REDACT_RE_CACHE.clear()
    _REDACT_RE_CACHE[terms] = pat
    return pat


def _redact_living_text(text: str, living_names: list[str]) -> str:
    """Scrub redacted living individuals' names/IDs using a single compiled regex (O(len(text)))."""
    if not text or not living_names:
        return text
    pat = _compiled_living_re(living_names)
    return pat.sub("Living", text) if pat is not None else text


def _format_single_date(raw: str) -> str:
    s = raw.strip()
    m = ISO_FULL_RE.match(s)
    if m:
        yr, mo, dy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= dy <= 31:
            return f"{dy} {MONTH_ABBR[mo]} {yr}"
        if 1 <= mo <= 12:
            return f"{MONTH_ABBR[mo]} {yr}"
        return str(yr)
    m = ISO_YM_RE.match(s)
    if m:
        yr, mo = int(m.group(1)), int(m.group(2))
        return f"{MONTH_ABBR[mo]} {yr}" if 1 <= mo <= 12 else str(yr)
    m = ISO_Y_RE.match(s)
    if m:
        return str(int(m.group(1)))
    return ""


def format_gedcom_date(raw: str | None) -> str:
    """Convert ISO / range / approximate dates into GEDCOM DATE syntax."""
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not text:
        return ""

    # Exact / simple ISO
    single = _format_single_date(text)
    if single:
        return single

    # Between X and Y / X..Y / X–Y
    m_bet = re.match(r"^(?:between|bet\.?)\s+(.+?)\s+(?:and|&)\s+(.+)$", text, re.I)
    if not m_bet:
        m_bet = re.match(r"^(\d{3,4}(?:-\d{2}(?:-\d{2})?)?)\s*(?:\.\.|–|—|to)\s*(\d{3,4}(?:-\d{2}(?:-\d{2})?)?)$", text, re.I)
    if not m_bet:
        m_bet = re.match(r"^(\d{4})\s*-\s*(\d{4})$", text)
    if m_bet:
        d1 = _format_single_date(m_bet.group(1))
        d2 = _format_single_date(m_bet.group(2))
        if d1 and d2:
            return f"BET {d1} AND {d2}"

    # Qualifiers: about / before / after
    m_qual = re.match(r"^(about|abt\.?|circa|ca\.?|c\.?|~)\s*(.+)$", text, re.I)
    if m_qual:
        d = _format_single_date(m_qual.group(2))
        if d:
            return f"ABT {d}"
    m_bef = re.match(r"^(before|bef\.?|<)\s*(.+)$", text, re.I)
    if m_bef:
        d = _format_single_date(m_bef.group(2))
        if d:
            return f"BEF {d}"
    m_aft = re.match(r"^(after|aft\.?|>)\s*(.+)$", text, re.I)
    if m_aft:
        d = _format_single_date(m_aft.group(2))
        if d:
            return f"AFT {d}"

    # Fallback: GEDCOM date phrase in parentheses (strip nested parens)
    clean_phrase = text.replace("(", "").replace(")", "").strip()
    return f"({clean_phrase})" if clean_phrase else ""


def _parse_gedcom_name(person: dict) -> tuple[str, str, str]:
    """Return (full_gedcom_name, given, surname)."""
    explicit_given = str(person.get("given") or person.get("givenName") or "").strip()
    explicit_sur = str(person.get("surname") or "").strip()
    if explicit_given and explicit_sur:
        return f"{explicit_given} /{explicit_sur}/", explicit_given, explicit_sur

    raw = str(person.get("name") or "").strip()
    if not raw or raw in {"—", "?"}:
        return "Unknown", "", ""

    # Remove parenthetical married/candidate annotations and em-dash notes
    cleaned = re.sub(r"\([^)]*\)|\[[^\]]*\]|—.*", "", raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;-—")
    if not cleaned:
        # Handle e.g. "— Francisco" or "Anna — (Vance)"
        m_paren = re.search(r"\(([^)]+)\)", raw)
        if m_paren:
            inner = re.sub(r"^(?:née|later|now)\s+", "", m_paren.group(1), flags=re.I).strip()
            return f"/{inner}/", "", inner
        return raw, raw, ""

    toks = cleaned.split()
    if len(toks) == 1:
        # Check if "(Surname)" exists in raw e.g. "Anna — (Vance)"
        m_paren = re.search(r"\(([^)]+)\)", raw)
        if m_paren and "candidate" not in m_paren.group(1).lower():
            sur = re.sub(r"^(?:née|later|now)\s+", "", m_paren.group(1), flags=re.I).strip()
            if sur and len(sur.split()) <= 2:
                return f"{toks[0]} /{sur}/", toks[0], sur
        return toks[0], toks[0], ""

    # Preserve Spanish/European surname particles cleanly
    if len(toks) >= 3 and toks[-2].lower() == "y":
        sur = " ".join(toks[-3:])
        giv = " ".join(toks[:-3])
    elif len(toks) >= 3 and toks[-2].lower() in {"de", "di", "da", "del", "della", "la", "van", "von"}:
        sur = " ".join(toks[-2:])
        giv = " ".join(toks[:-2])
    else:
        sur = toks[-1]
        giv = " ".join(toks[:-1])
    if not giv:
        return f"/{sur}/", "", sur
    return f"{giv} /{sur}/", giv, sur


def _person_sex(person: dict) -> str:
    raw = str(person.get("sex") or person.get("gender") or "").strip().upper()
    if raw in {"M", "MALE"}:
        return "M"
    if raw in {"F", "FEMALE"}:
        return "F"
    return ""


def _emit_tag(lines: list[str], level: int, tag: str, value: str | None = None, fmt: str = "7.0") -> None:
    if value is None or value == "":
        lines.append(f"{level} {tag}")
        return
    norm = str(value).replace("\r\n", "\n").replace("\r", "\n")
    parts = norm.split("\n")
    for idx, chunk in enumerate(parts):
        if chunk.startswith("@") and not (chunk.startswith("@") and chunk.endswith("@") and len(chunk) >= 3 and " " not in chunk):
            chunk = "@" + chunk
        cur_tag = tag if idx == 0 else "CONT"
        cur_lvl = level if idx == 0 else level + 1
        if fmt == "5.5.1" and len(chunk) > 220:
            lines.append(f"{cur_lvl} {cur_tag} {chunk[:220]}")
            rest = chunk[220:]
            while rest:
                lines.append(f"{level + 1} CONC {rest[:220]}")
                rest = rest[220:]
        else:
            lines.append(f"{cur_lvl} {cur_tag} {chunk}" if chunk != "" else f"{cur_lvl} {cur_tag}")


def _select_scope(
    people: dict[str, dict],
    rels: list[dict],
    *,
    root_choice: str,
    bio_only: bool,
    include_adoptive: bool,
) -> tuple[set[str], list[dict]]:
    """Select included person IDs and parent/spouse relationships according to scope flags."""
    if not bio_only and root_choice in ("both", "all", ""):
        return set(people.keys()), list(rels)

    from genealogy_harness.config import load_archive_config as _load_cfg
    _prim = list(_load_cfg(ROOT).get("primary_root_ids") or [])
    roots = _prim if root_choice in ("both", "all", "") else [root_choice]
    roots = [r for r in roots if r in people]
    if not roots:
        return set(), []

    allow_adoptive = include_adoptive or not bio_only
    c2p: dict[str, list[str]] = defaultdict(list)
    p2c: dict[str, list[str]] = defaultdict(list)
    filtered_rels: list[dict] = []

    for r in rels:
        rtype = r.get("type")
        if rtype == "parent":
            ch, par = r.get("child"), r.get("parent")
            if ch not in people or par not in people:
                continue
            if not allow_adoptive and r.get("parent_kind") in NON_BIO_KINDS:
                continue
            c2p[ch].append(par)
            p2c[par].append(ch)
            filtered_rels.append(r)
        elif rtype in {"spouse", "partner"}:
            filtered_rels.append(r)

    included: set[str] = set(roots)
    # Walk upward (ancestors)
    q: deque[str] = deque(roots)
    while q:
        cur = q.popleft()
        for par in c2p.get(cur, ()):
            if par not in included:
                included.add(par)
                q.append(par)

    # Walk downward (descendants) from roots (and from ancestors ONLY if not bio_only)
    dq: deque[str] = deque(included if not bio_only else roots)
    seen_down: set[str] = set(dq)
    while dq:
        cur = dq.popleft()
        for ch in p2c.get(cur, ()):
            included.add(ch)
            if ch not in seen_down:
                seen_down.add(ch)
                dq.append(ch)

    if not bio_only:
        # Also include spouses/partners of scoped people when not in strict bio-only mode
        extra_spouses: set[str] = set()
        for r in filtered_rels:
            if r.get("type") in {"spouse", "partner"}:
                p1, p2 = r.get("person1"), r.get("person2")
                if p1 in included and p2 in people:
                    extra_spouses.add(p2)
                if p2 in included and p1 in people:
                    extra_spouses.add(p1)
        included.update(extra_spouses)

    final_rels = []
    for r in filtered_rels:
        if r.get("type") == "parent":
            if r.get("parent") in included and r.get("child") in included:
                final_rels.append(r)
        elif r.get("type") in {"spouse", "partner"}:
            if r.get("person1") in included and r.get("person2") in included:
                final_rels.append(r)

    return included, final_rels


def _build_families(
    included_pids: set[str],
    people: dict[str, dict],
    scoped_rels: list[dict],
) -> tuple[list[dict], dict[str, list[tuple[str, str]]], dict[str, list[str]]]:
    """Build deterministic FAM units with <=1 HUSB and <=1 WIFE, plus FAMC (with PEDI) and FAMS maps."""
    spouse_pairs: set[tuple[str, str]] = set()
    spouse_sources: dict[tuple[str, str], list[str]] = defaultdict(list)
    spouse_notes: dict[tuple[str, str], list[str]] = defaultdict(list)

    for r in scoped_rels:
        if r.get("type") in {"spouse", "partner"}:
            p1, p2 = r.get("person1"), r.get("person2")
            if p1 in included_pids and p2 in included_pids and p1 != p2:
                pair = tuple(sorted((p1, p2)))
                spouse_pairs.add(pair)
                for sid in (r.get("sources") or []):
                    if sid and sid not in spouse_sources[pair]:
                        spouse_sources[pair].append(str(sid))
                if r.get("source") and str(r["source"]) not in spouse_sources[pair]:
                    spouse_sources[pair].append(str(r["source"]))
                if r.get("note"):
                    spouse_notes[pair].append(str(r["note"]))

    def _assign_roles(p_a: str | None, p_b: str | None) -> tuple[str | None, str | None]:
        if p_a and p_b:
            sa = _person_sex(people[p_a])
            sb = _person_sex(people[p_b])
            if sa == "M" and sb != "M":
                return p_a, p_b
            if sb == "M" and sa != "M":
                return p_b, p_a
            if sa == "F" and sb != "F":
                return p_b, p_a
            if sb == "F" and sa != "F":
                return p_a, p_b
            return (p_a, p_b) if p_a < p_b else (p_b, p_a)
        only = p_a or p_b
        if not only:
            return None, None
        s = _person_sex(people[only])
        return (None, only) if s == "F" else (only, None)

    fam_records: dict[tuple[str | None, str | None, str], dict] = {}

    def _get_or_create_fam(husb: str | None, wife: str | None, bucket: str) -> dict:
        key = (husb, wife, bucket)
        if key not in fam_records:
            fam_records[key] = {
                "key": key,
                "husb": husb,
                "wife": wife,
                "bucket": bucket,
                "children": [],
                "sources": [],
                "marr_events": [],
                "notes": [],
            }
        return fam_records[key]

    # Group child parent edges by bucket ("birth" vs "adopted" vs "foster")
    child_parent_edges: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for r in scoped_rels:
        if r.get("type") == "parent":
            ch, par = r.get("child"), r.get("parent")
            if ch in included_pids and par in included_pids:
                pkind = str(r.get("parent_kind") or "biological").strip().lower()
                if pkind == "foster":
                    pedi = "foster"
                elif pkind in ADOPTIVE_KINDS:
                    pedi = "adopted"
                else:
                    pedi = "birth"
                child_parent_edges[ch][pedi].append(r)

    for ch in sorted(child_parent_edges):
        for pedi in ("birth", "adopted", "foster"):
            edges = child_parent_edges[ch].get(pedi, [])
            if not edges:
                continue
            # Split into couple groups (so disputed/extra parents never cram >2 parents into one FAM)
            # First prioritize non-disputed/non-candidate edges
            primary_edges = [e for e in edges if e.get("status") not in {"disputed", "candidate"}]
            extra_edges = [e for e in edges if e.get("status") in {"disputed", "candidate"}]
            groups: list[list[dict]] = []
            if primary_edges:
                groups.append(primary_edges[:2])
                if len(primary_edges) > 2:
                    extra_edges = primary_edges[2:] + extra_edges
            # Pair extra_edges by known spouse links or M/F compatibility
            used_idx: set[int] = set()
            for i, ei in enumerate(extra_edges):
                if i in used_idx:
                    continue
                paired = [ei]
                used_idx.add(i)
                pi = ei["parent"]
                si = _person_sex(people[pi])
                # Look for spouse match first
                for j in range(i + 1, len(extra_edges)):
                    if j in used_idx:
                        continue
                    pj = extra_edges[j]["parent"]
                    if tuple(sorted((pi, pj))) in spouse_pairs:
                        paired.append(extra_edges[j])
                        used_idx.add(j)
                        break
                if len(paired) == 1:
                    for j in range(i + 1, len(extra_edges)):
                        if j in used_idx:
                            continue
                        pj = extra_edges[j]["parent"]
                        sj = _person_sex(people[pj])
                        if (si == "M" and sj == "F") or (si == "F" and sj == "M") or (not si or not sj):
                            paired.append(extra_edges[j])
                            used_idx.add(j)
                            break
                groups.append(paired)

            for grp in groups:
                pars = [e["parent"] for e in grp]
                husb, wife = _assign_roles(pars[0], pars[1] if len(pars) > 1 else None)
                # Legal father + biological mother edge pair still forms an adoptive/legal FAM unit
                bucket = pedi
                fam = _get_or_create_fam(husb, wife, bucket)
                grp_statuses = [str(e.get("status") or "").strip().lower() for e in grp if e.get("status")]
                uncertain_tag = next((s for s in grp_statuses if s in {"candidate", "disputed", "provisional_identity"}), "")
                if (ch, pedi, uncertain_tag) not in fam["children"]:
                    fam["children"].append((ch, pedi, uncertain_tag))
                for e in grp:
                    for sid in (e.get("sources") or []):
                        if sid and sid not in fam["sources"]:
                            fam["sources"].append(str(sid))
                    if e.get("source") and str(e["source"]) not in fam["sources"]:
                        fam["sources"].append(str(e["source"]))

    # Ensure every spouse/partner pair has a FAM (attach to existing birth FAM if present)
    for p1, p2 in sorted(spouse_pairs):
        husb, wife = _assign_roles(p1, p2)
        fam = _get_or_create_fam(husb, wife, "birth")
        for sid in spouse_sources[(p1, p2)]:
            if sid not in fam["sources"]:
                fam["sources"].append(sid)
        for nt in spouse_notes[(p1, p2)]:
            if nt not in fam["notes"]:
                fam["notes"].append(nt)

    # Attach marriage events from spouses onto matching FAM records
    fams_list = sorted(fam_records.values(), key=lambda f: (f["husb"] or "", f["wife"] or "", f["bucket"]))
    pair_to_fam: dict[tuple[str, str], dict] = {}
    for fam in fams_list:
        if fam["husb"] and fam["wife"] and fam["bucket"] == "birth":
            pair_to_fam[tuple(sorted((fam["husb"], fam["wife"])))] = fam

    for pid in sorted(included_pids):
        p = people[pid]
        for ev in p.get("events", []):
            if str(ev.get("type") or "").lower() != "marriage":
                continue
            # Find unique or matching spouse FAM
            matching = [f for pair, f in pair_to_fam.items() if pid in pair]
            if len(matching) == 1:
                target_fam = matching[0]
            else:
                pl_low = str(ev.get("place") or "").lower()
                target_fam = None
                for pair, f in pair_to_fam.items():
                    if pid in pair:
                        other = pair[1] if pair[0] == pid else pair[0]
                        oname = str(people[other].get("name") or "").lower().split()[0]
                        if oname and len(oname) >= 3 and oname in pl_low:
                            target_fam = f
                            break
            if target_fam is not None:
                dt = format_gedcom_date(ev.get("date"))
                pl = re.sub(r"\s+", " ", str(ev.get("place") or "")).strip()
                sids = [str(s) for s in (ev.get("sources") or []) if s]
                if ev.get("source"):
                    sids.append(str(ev["source"]))
                sig = (dt, pl)
                if not any((m["date"], m["place"]) == sig for m in target_fam["marr_events"]):
                    target_fam["marr_events"].append({"date": dt, "place": pl, "sources": list(dict.fromkeys(sids))})

    # Assign stable xrefs @F1@, @F2@, ...
    famc_by_pid: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    fams_by_pid: dict[str, list[str]] = defaultdict(list)
    for idx, fam in enumerate(fams_list, 1):
        xref = f"@F{idx}@"
        fam["xref"] = xref
        if fam["husb"]:
            fams_by_pid[fam["husb"]].append(xref)
        if fam["wife"]:
            fams_by_pid[fam["wife"]].append(xref)
        for ch, pedi, unc in fam["children"]:
            famc_by_pid[ch].append((xref, pedi, unc))

    return fams_list, famc_by_pid, fams_by_pid


def export_gedcom(
    *,
    tree_path: Path = DEFAULT_TREE,
    sources_path: Path = DEFAULT_SOURCES,
    fmt: str = "7.0",
    bio_only: bool = False,
    include_adoptive: bool = False,
    no_living: bool = False,
    root_choice: str = "both",
) -> tuple[str, dict]:
    """Generate GEDCOM 7.0 or 5.5.1 text and export stats from tree.json + sources.json."""
    if fmt not in {"7.0", "5.5.1"}:
        raise ValueError(f"Unsupported GEDCOM format: {fmt}")

    tree = json.loads(Path(tree_path).read_text(encoding="utf-8"))
    people = {p["id"]: p for p in tree.get("people", [])}
    rels = tree.get("relationships", [])

    sources_by_id: dict[str, dict] = {}
    if Path(sources_path).is_file():
        sdata = json.loads(Path(sources_path).read_text(encoding="utf-8"))
        sources_by_id = {s["id"]: s for s in sdata.get("sources", []) if s.get("id")}

    included_pids, scoped_rels = _select_scope(
        people,
        rels,
        root_choice=root_choice,
        bio_only=bio_only,
        include_adoptive=include_adoptive,
    )
    fams_list, famc_by_pid, fams_by_pid = _build_families(included_pids, people, scoped_rels)

    sorted_pids = sorted(included_pids)
    indi_xref: dict[str, str] = {pid: f"@I{idx}@" for idx, pid in enumerate(sorted_pids, 1)}
    # Determine living status conservatively using archive cutoff; undated people without
    # proof of death are treated as potentially living when --no-living is enabled.
    # Never infer an ancestor is dead merely because a descendant died (parents can outlive children).
    living_map: dict[str, bool] = {}
    for pid in sorted_pids:
        if not no_living:
            living_map[pid] = False
        else:
            living_map[pid] = is_living_person(people[pid], assume_undated_living=True)

    # Collect living name variants across the ENTIRE archive (not just included_pids) so deceased
    # notes/sources never leak names of living relatives outside --bio-only scope.
    redacted_living_names: list[str] = (
        _collect_living_name_variants(
            list(people.values()),
            lambda p: living_map.get(str(p.get("id") or ""), is_living_person(p, assume_undated_living=True)),
        )
        if no_living
        else []
    )

    # Collect actually referenced sources (omitting sources solely on redacted living individuals)
    used_sids: set[str] = set()
    for pid in sorted_pids:
        if living_map[pid]:
            continue
        p = people[pid]
        for s in (p.get("sources") or []):
            if s in sources_by_id:
                used_sids.add(str(s))
        for ev in p.get("events", []):
            if ev.get("source") and str(ev["source"]) in sources_by_id:
                used_sids.add(str(ev["source"]))
            for s in (ev.get("sources") or []):
                if s in sources_by_id:
                    used_sids.add(str(s))
    for fam in fams_list:
        h_liv = fam["husb"] and living_map.get(fam["husb"], False)
        w_liv = fam["wife"] and living_map.get(fam["wife"], False)
        if h_liv or w_liv:
            continue
        for s in fam["sources"]:
            if s in sources_by_id:
                used_sids.add(s)
        for mev in fam["marr_events"]:
            for s in mev["sources"]:
                if s in sources_by_id:
                    used_sids.add(s)

    sorted_sids = sorted(used_sids)
    sour_xref: dict[str, str] = {sid: f"@S{idx}@" for idx, sid in enumerate(sorted_sids, 1)}

    today_ged = datetime.now(timezone.utc).strftime("%d %b %Y").upper().lstrip("0")
    lines: list[str] = ["0 HEAD"]
    if fmt == "7.0":
        lines.extend([
            "1 GEDC",
            "2 VERS 7.0",
            "1 SOUR GENEALOGY_HARNESS",
            "2 NAME Genealogy Harness",
            "2 VERS 0.2.1",
            f"1 DATE {today_ged}",
        ])
    else:
        lines.extend([
            "1 SOUR GENEALOGY_HARNESS",
            "2 NAME Genealogy Harness",
            "2 VERS 0.2.1",
            "1 GEDC",
            "2 VERS 5.5.1",
            "2 FORM LINEAGE-LINKED",
            "1 CHAR UTF-8",
            f"1 DATE {today_ged}",
        ])

    # Emit INDI records
    redacted_count = 0
    for pid in sorted_pids:
        p = people[pid]
        xref = indi_xref[pid]
        is_liv = living_map[pid]
        lines.append(f"0 {xref} INDI")
        if is_liv:
            redacted_count += 1
            lines.append("1 NAME Living")
            sex = _person_sex(p)
            if sex:
                lines.append(f"1 SEX {sex}")
        else:
            full_name, giv, sur = _parse_gedcom_name(p)
            _emit_tag(lines, 1, "NAME", full_name, fmt)
            if giv:
                _emit_tag(lines, 2, "GIVN", giv, fmt)
            if sur:
                _emit_tag(lines, 2, "SURN", sur, fmt)
            sex = _person_sex(p)
            if sex:
                lines.append(f"1 SEX {sex}")
            lines.append(f"1 REFN {pid}")

            for ev in p.get("events", []):
                etype = str(ev.get("type") or "").lower().strip()
                if etype in {"marriage", "note", "dna"}:
                    continue
                gtag = EVENT_TAG_MAP.get(etype)
                if not gtag:
                    gtag = "EVEN"
                dt = format_gedcom_date(ev.get("date"))
                pl = re.sub(r"\s+", " ", str(ev.get("place") or "")).strip()
                desc = re.sub(r"\s+", " ", str(ev.get("description") or ev.get("value") or "")).strip()
                if no_living and redacted_living_names:
                    pl = _redact_living_text(pl, redacted_living_names)
                    desc = _redact_living_text(desc, redacted_living_names)
                if gtag == "OCCU":
                    _emit_tag(lines, 1, "OCCU", desc or None, fmt)
                else:
                    lines.append(f"1 {gtag}")
                    if gtag == "EVEN" and etype:
                        _emit_tag(lines, 2, "TYPE", etype, fmt)
                if dt:
                    _emit_tag(lines, 2, "DATE", dt, fmt)
                if pl:
                    _emit_tag(lines, 2, "PLAC", pl, fmt)
                ev_sids = []
                if ev.get("source") and str(ev["source"]) in sour_xref:
                    ev_sids.append(str(ev["source"]))
                for s in (ev.get("sources") or []):
                    if str(s) in sour_xref and str(s) not in ev_sids:
                        ev_sids.append(str(s))
                for sid in ev_sids:
                    lines.append(f"2 SOUR {sour_xref[sid]}")

            # Person-level sources
            p_sids = [str(s) for s in (p.get("sources") or []) if str(s) in sour_xref]
            for sid in dict.fromkeys(p_sids):
                lines.append(f"1 SOUR {sour_xref[sid]}")

            if p.get("summary"):
                sum_txt = _redact_living_text(str(p["summary"]), redacted_living_names) if no_living else str(p["summary"])
                _emit_tag(lines, 1, "NOTE", sum_txt, fmt)

        for fxref, pedi, uncertain_tag in famc_by_pid.get(pid, []):
            lines.append(f"1 FAMC {fxref}")
            pedi_val = pedi.upper() if fmt == "7.0" else pedi.lower()
            lines.append(f"2 PEDI {pedi_val}")
            if uncertain_tag:
                lines.append(f"2 NOTE [Epistemic status: {uncertain_tag}]")
        for fxref in fams_by_pid.get(pid, []):
            lines.append(f"1 FAMS {fxref}")

    # Emit FAM records
    for fam in fams_list:
        lines.append(f"0 {fam['xref']} FAM")
        if fam["husb"]:
            lines.append(f"1 HUSB {indi_xref[fam['husb']]}")
        if fam["wife"]:
            lines.append(f"1 WIFE {indi_xref[fam['wife']]}")
        for ch, _pedi, _unc in fam["children"]:
            lines.append(f"1 CHIL {indi_xref[ch]}")

        h_liv = fam["husb"] and living_map.get(fam["husb"], False)
        w_liv = fam["wife"] and living_map.get(fam["wife"], False)
        if not (h_liv or w_liv):
            for mev in fam["marr_events"]:
                if not (mev["date"] or mev["place"] or mev["sources"]):
                    continue
                lines.append("1 MARR")
                if mev["date"]:
                    _emit_tag(lines, 2, "DATE", mev["date"], fmt)
                if mev["place"]:
                    m_pl = _redact_living_text(str(mev["place"]), redacted_living_names) if no_living else str(mev["place"])
                    _emit_tag(lines, 2, "PLAC", m_pl, fmt)
                for sid in mev["sources"]:
                    if sid in sour_xref:
                        lines.append(f"2 SOUR {sour_xref[sid]}")
            for sid in fam["sources"]:
                if sid in sour_xref:
                    lines.append(f"1 SOUR {sour_xref[sid]}")
            for nt in fam["notes"]:
                nt_out = _redact_living_text(str(nt), redacted_living_names) if no_living else str(nt)
                _emit_tag(lines, 1, "NOTE", nt_out, fmt)

    # Emit SOUR records (redact living individuals' names from shared source metadata when --no-living is set)
    for sid in sorted_sids:
        src = sources_by_id[sid]
        lines.append(f"0 {sour_xref[sid]} SOUR")
        _emit_tag(lines, 1, "ABBR", sid, fmt)
        if src.get("title"):
            val = _redact_living_text(str(src["title"]), redacted_living_names) if no_living else str(src["title"])
            _emit_tag(lines, 1, "TITL", val, fmt)
        if src.get("repository"):
            auth_val = _redact_living_text(str(src["repository"]), redacted_living_names) if no_living else str(src["repository"])
            _emit_tag(lines, 1, "AUTH", auth_val, fmt)
        if src.get("publisher"):
            publ_val = _redact_living_text(str(src["publisher"]), redacted_living_names) if no_living else str(src["publisher"])
            _emit_tag(lines, 1, "PUBL", publ_val, fmt)
        cit_parts = [str(src[k]).strip() for k in ("citation", "url") if src.get(k)]
        if cit_parts:
            cit_text = " | ".join(cit_parts)
            if no_living:
                cit_text = _redact_living_text(cit_text, redacted_living_names)
            _emit_tag(lines, 1, "TEXT", cit_text, fmt)
        if src.get("review"):
            rev = str(src["review"])
            if no_living:
                rev = _redact_living_text(rev, redacted_living_names)
                if "Living" in rev and str(src.get("type") or "").lower() in {"family recollection", "oral history"}:
                    rev = "[Redacted private family note]"
            _emit_tag(lines, 1, "NOTE", rev, fmt)

    lines.append("0 TRLR")
    ged_text = "\n".join(lines) + "\n"
    stats = {
        "format": fmt,
        "bio_only": bio_only,
        "include_adoptive": include_adoptive,
        "no_living": no_living,
        "root": root_choice,
        "individuals": len(sorted_pids),
        "living_redacted": redacted_count,
        "families": len(fams_list),
        "sources": len(sorted_sids),
        "lines": len(lines),
    }
    return ged_text, stats


_LIVING_YEAR_RANGE_RE = re.compile(r"\((19[2-9]\d|20[0-2]\d)\s*[-–]\s*\)")
_GED_LOCAL_PATH_RE = re.compile(r"(?:/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\)", re.I)
_GED_URL_CREDS_RE = re.compile(
    r"https?://[^/\s:@]{2,64}:[^/\s@]{4,128}@|https?://[^\s<>]*[?&](?:access_token|api_key|auth_token|session_?id|token|sig)=[A-Za-z0-9._~%-]{10,}",
    re.I,
)


def _parse_gedcom_records(ged_text: str) -> dict[str, dict]:
    """Parse GEDCOM into structured INDI/FAM/SOUR records with CONC/CONT joined."""
    records: dict[str, dict] = {}
    cur: dict | None = None
    cur_event: dict | None = None
    cur_text_target: tuple[dict, str] | None = None

    for raw in ged_text.splitlines():
        if not raw.strip():
            continue
        m = GEDCOM_LINE_RE.match(raw)
        if not m:
            continue
        lvl = int(m.group(1))
        xref = m.group(2) or ""
        tag = m.group(3)
        payload = m.group(4) or ""

        if lvl == 0:
            cur_event = None
            cur_text_target = None
            if xref and tag in {"INDI", "FAM", "SOUR"}:
                cur = {
                    "xref": xref,
                    "type": tag,
                    "names": [],
                    "sex": "",
                    "events": [],
                    "notes": [],
                    "sources": [],
                    "call_numbers": [],
                    "media": [],
                    "title": "",
                    "links": defaultdict(list),
                }
                records[xref] = cur
            else:
                cur = None
            continue

        if cur is None:
            continue

        if tag in {"CONC", "CONT"} and cur_text_target is not None:
            holder, key = cur_text_target
            sep = "\n" if tag == "CONT" else ""
            if isinstance(holder[key], list) and holder[key]:
                holder[key][-1] = holder[key][-1] + sep + payload
            elif isinstance(holder[key], str):
                holder[key] = holder[key] + sep + payload
            continue

        cur_text_target = None
        if lvl == 1:
            cur_event = None
            if tag == "NAME":
                cur["names"].append(payload.strip())
            elif tag == "SEX":
                cur["sex"] = payload.strip()
            elif tag == "TITL":
                cur["title"] = payload.strip()
                cur_text_target = (cur, "title")
            elif tag == "NOTE":
                cur["notes"].append(payload)
                cur_text_target = (cur, "notes")
            elif tag == "SOUR":
                cur["sources"].append(payload.strip())
            elif tag in {"HUSB", "WIFE", "CHIL", "FAMC", "FAMS"}:
                cur["links"][tag].append(payload.strip())
            elif tag in {"OBJE", "FILE"}:
                cur["media"].append(payload.strip())
            elif tag in {"BIRT", "CHR", "BAPM", "DEAT", "BURI", "CREM", "MARR", "DIV", "RESI", "OCCU", "EMIG", "IMMI", "NATU", "PROB", "WILL", "CENS", "EVEN"}:
                cur_event = {"tag": tag, "value": payload.strip(), "date": "", "place": "", "sources": []}
                cur["events"].append(cur_event)
        elif lvl >= 2:
            if tag == "CALN" and payload.strip():
                cur["call_numbers"].append(payload.strip())
            elif tag == "FILE" and payload.strip():
                cur["media"].append(payload.strip())
            elif tag == "NOTE":
                cur["notes"].append(payload)
                cur_text_target = (cur, "notes")
            elif cur_event is not None:
                if tag == "DATE":
                    cur_event["date"] = payload.strip()
                elif tag == "PLAC":
                    cur_event["place"] = payload.strip()
                elif tag == "SOUR":
                    cur_event["sources"].append(payload.strip())
                    cur["sources"].append(payload.strip())
            elif tag == "SOUR":
                cur["sources"].append(payload.strip())
    return records


def _clean_ged_name(raw_name: str) -> str:
    return re.sub(r"\s+", " ", raw_name.replace("/", " ").strip())


def diff_gedcom(old_text: str, new_text: str) -> dict:
    """Semantically diff two GEDCOM files to catch dropped facts, citations, call numbers, renumbering, or privacy leaks."""
    old_recs = _parse_gedcom_records(old_text)
    new_recs = _parse_gedcom_records(new_text)

    findings: dict[str, list] = {
        "added_individuals": [],
        "removed_individuals": [],
        "changed_names": [],
        "changed_sex": [],
        "lost_events": [],
        "replaced_dates": [],
        "replaced_places": [],
        "lost_citations": [],
        "lost_call_numbers": [],
        "lost_or_truncated_notes": [],
        "redacted_name_leaks": [],
        "warnings": [],
    }

    old_indis = {k: v for k, v in old_recs.items() if v["type"] == "INDI"}
    new_indis = {k: v for k, v in new_recs.items() if v["type"] == "INDI"}
    findings["added_individuals"] = sorted(set(new_indis) - set(old_indis))
    findings["removed_individuals"] = sorted(set(old_indis) - set(new_indis))

    # Detect whole-tree XREF renumbering (same names, different XREFs)
    if old_indis and new_indis and not (set(old_indis) & set(new_indis)):
        old_name_set = {_clean_ged_name(v["names"][0]).lower() for v in old_indis.values() if v["names"]}
        new_name_set = {_clean_ged_name(v["names"][0]).lower() for v in new_indis.values() if v["names"]}
        if old_name_set & new_name_set:
            findings["warnings"].append("All individual XREFs changed despite overlapping names (possible full renumbering)")

    # Collect joined searchable text of new GEDCOM for redacted-name leak detection
    new_joined_texts: list[tuple[str, str]] = []
    for xref, rec in new_recs.items():
        for n in rec["notes"]:
            new_joined_texts.append((f"{xref}:NOTE", n))
        for m in rec["media"]:
            new_joined_texts.append((f"{xref}:FILE", m))
        if rec["title"]:
            new_joined_texts.append((f"{xref}:TITL", rec["title"]))

    for xref in sorted(set(old_indis) & set(new_indis)):
        o, n = old_indis[xref], new_indis[xref]
        o_name = _clean_ged_name(o["names"][0]) if o["names"] else ""
        n_name = _clean_ged_name(n["names"][0]) if n["names"] else ""
        if o_name != n_name:
            findings["changed_names"].append({"xref": xref, "old": o_name, "new": n_name})
            # If newly redacted to Living/Private, verify old name doesn't still leak anywhere in new file
            if n_name.lower() in {"living", "private", "redacted", ""} and len(o_name) >= 5 and o_name.lower() not in {"living", "private"}:
                tokens = [o_name]
                # Also check maiden/parenthetical surname if present
                for extra in re.findall(r"\(([^)]+)\)", o_name):
                    if len(extra.strip()) >= 4:
                        tokens.append(extra.strip())
                for loc, blob in new_joined_texts:
                    low_blob = blob.lower()
                    for tok in tokens:
                        if tok.lower() in low_blob:
                            findings["redacted_name_leaks"].append({
                                "xref": xref,
                                "leaked_in": loc,
                                "token": tok,
                            })
                            break

        if o["sex"] and n["sex"] and o["sex"] != n["sex"]:
            findings["changed_sex"].append({"xref": xref, "old": o["sex"], "new": n["sex"]})

        # Skip intentional living-redaction stripping when reporting accidental losses
        is_redacted_now = n_name.lower() in {"living", "private", "redacted"} and o_name.lower() != n_name.lower()
        if is_redacted_now:
            continue

        o_ev_by_tag: dict[str, list[dict]] = defaultdict(list)
        n_ev_by_tag: dict[str, list[dict]] = defaultdict(list)
        for ev in o["events"]:
            o_ev_by_tag[ev["tag"]].append(ev)
        for ev in n["events"]:
            n_ev_by_tag[ev["tag"]].append(ev)

        for tag, o_evs in o_ev_by_tag.items():
            n_evs = n_ev_by_tag.get(tag, [])
            if len(n_evs) < len(o_evs):
                findings["lost_events"].append({"xref": xref, "tag": tag, "old_count": len(o_evs), "new_count": len(n_evs)})
            for oev, nev in zip(o_evs, n_evs):
                if oev["date"] and nev["date"] and oev["date"].upper() != nev["date"].upper():
                    findings["replaced_dates"].append({"xref": xref, "tag": tag, "old": oev["date"], "new": nev["date"]})
                if oev["place"] and nev["place"] and oev["place"] != nev["place"]:
                    findings["replaced_places"].append({"xref": xref, "tag": tag, "old": oev["place"], "new": nev["place"]})

        lost_s = sorted(set(o["sources"]) - set(n["sources"]))
        if lost_s:
            findings["lost_citations"].append({"xref": xref, "lost": lost_s})

        o_note_len = sum(len(x) for x in o["notes"])
        n_note_len = sum(len(x) for x in n["notes"])
        if o_note_len >= 20 and n_note_len < o_note_len * 0.7:
            findings["lost_or_truncated_notes"].append({"xref": xref, "old_chars": o_note_len, "new_chars": n_note_len})

    # Source call-number loss check
    for xref in sorted(set(old_recs) & set(new_recs)):
        if old_recs[xref]["type"] != "SOUR":
            continue
        lost_caln = sorted(set(old_recs[xref]["call_numbers"]) - set(new_recs[xref]["call_numbers"]))
        if lost_caln:
            findings["lost_call_numbers"].append({"xref": xref, "lost": lost_caln})

    loss_total = (
        len(findings["removed_individuals"])
        + len(findings["lost_events"])
        + len(findings["lost_citations"])
        + len(findings["lost_call_numbers"])
        + len(findings["lost_or_truncated_notes"])
        + len(findings["redacted_name_leaks"])
    )
    findings["summary"] = {
        "added_individuals": len(findings["added_individuals"]),
        "removed_individuals": len(findings["removed_individuals"]),
        "loss_count": loss_total,
        "redacted_name_leak_count": len(findings["redacted_name_leaks"]),
    }
    return findings


def validate_gedcom(ged_text: str) -> tuple[bool, list[str], dict]:
    """Validate GEDCOM syntax, level hierarchy, HEAD/TRLR balance, and xref pointer integrity."""
    errors: list[str] = []
    raw_lines = [ln for ln in ged_text.splitlines() if ln.strip() != ""]
    if not raw_lines:
        return False, ["Empty GEDCOM file"], {}

    if raw_lines[0].strip() != "0 HEAD":
        errors.append(f"First line must be '0 HEAD', got {raw_lines[0]!r}")
    if raw_lines[-1].strip() != "0 TRLR":
        errors.append(f"Last line must be '0 TRLR', got {raw_lines[-1]!r}")

    defined_xrefs: dict[str, str] = {}
    pointer_refs: list[tuple[int, str, str]] = []
    fam_links: dict[str, dict[str, set[str]]] = defaultdict(lambda: {"husb": set(), "wife": set(), "chil": set()})
    indi_links: dict[str, dict[str, set[str]]] = defaultdict(lambda: {"famc": set(), "fams": set()})
    gedc_vers = ""
    head_count = 0
    trlr_count = 0
    has_conc = False

    prev_level = -1
    cur_rec_type = ""
    cur_rec_xref = ""
    in_head = False
    in_gedc = False

    for lineno, line in enumerate(raw_lines, 1):
        m = GEDCOM_LINE_RE.match(line)
        if not m:
            errors.append(f"Line {lineno}: invalid GEDCOM syntax: {line[:80]!r}")
            continue
        lvl = int(m.group(1))
        xref = m.group(2) or ""
        tag = m.group(3)
        payload = m.group(4) or ""

        if prev_level == -1 and lvl != 0:
            errors.append(f"Line {lineno}: initial level must be 0, got {lvl}")
        elif prev_level != -1 and lvl > prev_level + 1:
            errors.append(f"Line {lineno}: level jump {prev_level} -> {lvl} ({tag})")
        prev_level = lvl

        if lvl == 0:
            in_head = tag == "HEAD"
            in_gedc = False
            cur_rec_type = tag
            cur_rec_xref = xref
            if tag == "HEAD":
                head_count += 1
            elif tag == "TRLR":
                trlr_count += 1
            if xref:
                if xref in defined_xrefs:
                    errors.append(f"Line {lineno}: duplicate xref {xref}")
                defined_xrefs[xref] = tag
        else:
            if in_head and lvl == 1:
                in_gedc = tag == "GEDC"
            elif in_head and in_gedc and lvl == 2 and tag == "VERS":
                gedc_vers = payload.strip()

        if tag == "CONC":
            has_conc = True
        if tag == "PEDI" and payload.strip().lower() not in VALID_PEDI_VALUES:
            errors.append(f"Line {lineno}: invalid PEDI value {payload!r}")

        if tag in {"HUSB", "WIFE", "CHIL", "FAMC", "FAMS", "SOUR"} and lvl > 0:
            pm = XREF_PTR_RE.match(payload.strip())
            if pm:
                target = f"@{pm.group(1)}@"
                pointer_refs.append((lineno, tag, target))
                if cur_rec_type == "FAM" and cur_rec_xref:
                    if tag == "HUSB":
                        fam_links[cur_rec_xref]["husb"].add(target)
                    elif tag == "WIFE":
                        fam_links[cur_rec_xref]["wife"].add(target)
                    elif tag == "CHIL":
                        fam_links[cur_rec_xref]["chil"].add(target)
                elif cur_rec_type == "INDI" and cur_rec_xref:
                    if tag == "FAMC":
                        indi_links[cur_rec_xref]["famc"].add(target)
                    elif tag == "FAMS":
                        indi_links[cur_rec_xref]["fams"].add(target)

    if head_count != 1:
        errors.append(f"Expected exactly 1 HEAD record, found {head_count}")
    if trlr_count != 1:
        errors.append(f"Expected exactly 1 TRLR record, found {trlr_count}")
    if gedc_vers == "7.0" and has_conc:
        errors.append("GEDCOM 7.0 forbids CONC tags")

    expected_target = {
        "HUSB": "INDI",
        "WIFE": "INDI",
        "CHIL": "INDI",
        "FAMC": "FAM",
        "FAMS": "FAM",
        "SOUR": "SOUR",
    }
    for lineno, tag, target in pointer_refs:
        if target not in defined_xrefs:
            errors.append(f"Line {lineno}: dangling pointer {tag} {target}")
        elif defined_xrefs[target] != expected_target[tag]:
            errors.append(
                f"Line {lineno}: pointer {tag} {target} points to {defined_xrefs[target]}, expected {expected_target[tag]}"
            )

    for fxref, fl in fam_links.items():
        if len(fl["husb"]) > 1:
            errors.append(f"FAM {fxref}: multiple HUSB links {sorted(fl['husb'])}")
        if len(fl["wife"]) > 1:
            errors.append(f"FAM {fxref}: multiple WIFE links {sorted(fl['wife'])}")
        for ix in fl["husb"] | fl["wife"]:
            if fxref not in indi_links[ix]["fams"]:
                errors.append(f"FAM {fxref}: spouse {ix} missing FAMS back-link")
        for cx in fl["chil"]:
            if fxref not in indi_links[cx]["famc"]:
                errors.append(f"FAM {fxref}: child {cx} missing FAMC back-link")

    for ix, il in indi_links.items():
        for fx in il["famc"]:
            if ix not in fam_links[fx]["chil"]:
                errors.append(f"INDI {ix}: FAMC {fx} missing CHIL back-link")
        for fx in il["fams"]:
            if ix not in (fam_links[fx]["husb"] | fam_links[fx]["wife"]):
                errors.append(f"INDI {ix}: FAMS {fx} missing HUSB/WIFE back-link")

    # Privacy & share-safety warnings (non-blocking, returned in counts["warnings"])
    warnings: list[str] = []
    parsed_recs = _parse_gedcom_records(ged_text)
    for lineno, line in enumerate(raw_lines, 1):
        if _GED_LOCAL_PATH_RE.search(line):
            warnings.append(f"Line {lineno}: local home-folder path exposed in GEDCOM")
        if _GED_URL_CREDS_RE.search(line):
            warnings.append(f"Line {lineno}: URL credentials or auth token parameter exposed in GEDCOM")
        if _LIVING_YEAR_RANGE_RE.search(line):
            warnings.append(f"Line {lineno}: recent living-year pattern '(YYYY- )' found in GEDCOM")
    for xref, rec in parsed_recs.items():
        if rec["type"] != "INDI":
            continue
        primary_name = _clean_ged_name(rec["names"][0]).lower() if rec["names"] else ""
        if primary_name in {"living", "private", "redacted"}:
            if rec["events"] or rec["notes"] or rec["media"]:
                warnings.append(
                    f"INDI {xref}: redacted record ('{primary_name}') still carries "
                    f"{len(rec['events'])} event(s), {len(rec['notes'])} note(s), {len(rec['media'])} media link(s)"
                )

    counts = {
        "gedc_version": gedc_vers or "unknown",
        "lines": len(raw_lines),
        "INDI": sum(1 for v in defined_xrefs.values() if v == "INDI"),
        "FAM": sum(1 for v in defined_xrefs.values() if v == "FAM"),
        "SOUR": sum(1 for v in defined_xrefs.values() if v == "SOUR"),
        "pointers_checked": len(pointer_refs),
        "warnings": warnings,
    }
    return len(errors) == 0, errors, counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", type=Path, default=DEFAULT_TREE)
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument("--format", choices=["7.0", "5.5.1"], default="7.0")
    parser.add_argument("--bio-only", action="store_true", help="Only direct biological ancestors & descendants of selected root(s)")
    parser.add_argument("--include-adoptive", action="store_true", help="Include adoptive/legal parent edges even with --bio-only")
    parser.add_argument("--no-living", action="store_true", help="Redact living individuals (NAME Living, strip dates/places/notes)")
    parser.add_argument("--root", default="all", help="Focal person ID or 'all' for all configured primary roots")
    parser.add_argument("--out", type=Path, default=None, help="Output .ged file path")
    parser.add_argument("--validate", nargs="?", const="__SELF__", default=None, help="Validate generated output or an existing .ged file")
    parser.add_argument("--baseline", type=Path, default=None, help="Compare validated/exported GEDCOM against an earlier baseline .ged file")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output for --validate / --baseline")
    args = parser.parse_args(argv)

    if args.validate and args.validate != "__SELF__" and args.out is None:
        vpath = Path(args.validate)
        if not vpath.is_file():
            sys.stderr.write(f"GEDCOM file not found: {vpath}\n")
            return 1
        ged_in = vpath.read_text(encoding="utf-8")
        ok, errs, counts = validate_gedcom(ged_in)
        diff_report = None
        if args.baseline:
            if not args.baseline.is_file():
                sys.stderr.write(f"Baseline GEDCOM file not found: {args.baseline}\n")
                return 1
            diff_report = diff_gedcom(args.baseline.read_text(encoding="utf-8"), ged_in)
        if args.json:
            payload = {"ok": ok, "errors": errs, "counts": counts}
            if diff_report is not None:
                payload["baseline_diff"] = diff_report
            print(json.dumps(payload, indent=2, ensure_ascii=False))
            return 0 if ok else 1
        if not ok:
            for e in errs[:20]:
                sys.stderr.write(f"ERROR: {e}\n")
            return 1
        print(
            f"VALID GEDCOM ({counts['gedc_version']}): {vpath} | "
            f"INDI={counts['INDI']}, FAM={counts['FAM']}, SOUR={counts['SOUR']}, "
            f"ptrs={counts['pointers_checked']}, warnings={len(counts.get('warnings', []))}"
        )
        for w in counts.get("warnings", [])[:10]:
            print(f"  WARN: {w}")
        if diff_report is not None:
            sm = diff_report["summary"]
            print(
                f"BASELINE DIFF vs {args.baseline}: +{sm['added_individuals']}/-{sm['removed_individuals']} INDI, "
                f"losses={sm['loss_count']}, redacted_leaks={sm['redacted_name_leak_count']}"
            )
            for leak in diff_report["redacted_name_leaks"][:10]:
                print(f"  LEAK: {leak['xref']} old name {leak['token']!r} still present in {leak['leaked_in']}")
        return 0

    ged_text, stats = export_gedcom(
        tree_path=args.tree,
        sources_path=args.sources,
        fmt=args.format,
        bio_only=args.bio_only,
        include_adoptive=args.include_adoptive,
        no_living=args.no_living,
        root_choice=args.root,
    )
    ok, errs, counts = validate_gedcom(ged_text)
    if not ok:
        for e in errs[:20]:
            sys.stderr.write(f"VALIDATION ERROR: {e}\n")
        return 1

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(ged_text, encoding="utf-8")
        print(
            f"Exported GEDCOM {stats['format']} -> {args.out} "
            f"(INDI={stats['individuals']}, living_redacted={stats['living_redacted']}, "
            f"FAM={stats['families']}, SOUR={stats['sources']}, validated={counts['pointers_checked']} ptrs)"
        )
        if args.baseline and args.baseline.is_file():
            diff_report = diff_gedcom(args.baseline.read_text(encoding="utf-8"), ged_text)
            sm = diff_report["summary"]
            print(
                f"BASELINE DIFF vs {args.baseline}: +{sm['added_individuals']}/-{sm['removed_individuals']} INDI, "
                f"losses={sm['loss_count']}, redacted_leaks={sm['redacted_name_leak_count']}"
            )
    else:
        sys.stdout.write(ged_text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
