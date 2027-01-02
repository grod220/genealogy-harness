"""Deterministic genealogical DAG consistency, chronology, pedigree-collapse, and duplicate auditor.

Runs biological/historical plausibility checks and Fellegi-Sunter-style phonetic/neighborhood
near-duplicate detection against family/tree.json without LLM tokens.
"""

from __future__ import annotations

import argparse
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from datetime import date as _date
from difflib import SequenceMatcher
from functools import lru_cache
import json
from pathlib import Path
import re
import sys
import unicodedata

try:
    from epistemic import (
        LEGACY_STATUS_SET,
        PARISH_TRANSCRIPTION_MIN_YEAR,
        VALID_BASIS_SET,
        VALID_STATUS_SET,
        analyze_independence_groups,
        classify_secondary_basis,
        is_heraldic_visitation_source,
        is_placeholder_independence_group,
        is_secondary_compilation_source,
        normalize_independence_group,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from epistemic import (
        LEGACY_STATUS_SET,
        PARISH_TRANSCRIPTION_MIN_YEAR,
        VALID_BASIS_SET,
        VALID_STATUS_SET,
        analyze_independence_groups,
        classify_secondary_basis,
        is_heraldic_visitation_source,
        is_placeholder_independence_group,
        is_secondary_compilation_source,
        normalize_independence_group,
    )

from genealogy_harness import config as _gh_cfg  # noqa: E402

ROOT = _gh_cfg.resolve_archive_root()
DEFAULT_TREE = ROOT / "family/tree.json"
DEFAULT_SOURCES = ROOT / "family/sources.json"
_ARCHIVE_CFG = _gh_cfg.load_archive_config(ROOT)
NORTH_STAR_ROOTS = tuple(_ARCHIVE_CFG.get("primary_root_ids") or ())
_ROOT_LABELS = {str(p["id"]): str(p.get("label") or p["id"]) for p in (_ARCHIVE_CFG.get("perspectives") or []) if isinstance(p, dict) and p.get("id")}
_UNRESOLVED_PARENT_STATUSES = {"candidate", "disputed", "provisional_identity"}

VALID_SOURCE_GRADES: frozenset[str] = frozenset({
    "primary_original",
    "primary_derivative",
    "secondary_compiled",
    "member_tree",
})

PRIMARY_ORIGINAL_TYPES: frozenset[str] = frozenset({
    "civil register",
    "parish register",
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
})

PRIMARY_DERIVATIVE_TYPES: frozenset[str] = frozenset({
    "published parish transcription",
    "published transcription / index",
    "cemetery memorial / index",
    "dna analysis",
})


_PRIMARY_DERIVATIVE_KW_RE = re.compile(
    r"\b(?:transcription|transcript|index|indexed|abstract|find a grave|gravestone|bvr|extract|regest|summary)\b",
    re.I,
)
_PRIMARY_ORIGINAL_KW_RE = re.compile(
    r"\b(?:original|scan|manuscript|antenati|matricula|kirchenbuch|mischbuch|stato\s+civile|will|wills|deed|deeds|manifest|census|parish\s+registers?|civil\s+registers?|death\s+certificate|birth\s+certificate|marriage\s+certificate)\b",
    re.I,
)


def classify_source_grade(source: dict) -> str:
    """Return BCG-aligned source grade: primary_original | primary_derivative | secondary_compiled | member_tree."""
    explicit = source.get("source_grade")
    if explicit in VALID_SOURCE_GRADES:
        return explicit
    stype = str(source.get("type", "")).strip().lower()
    stype_norm = re.sub(r"[_-]+", " ", stype)
    blob = f"{stype_norm} {source.get('type_detail', '')} {source.get('title', '')}".lower()
    if any(tok in blob for tok in ("member tree", "ancestry tree", "familysearch tree", "public tree", "user tree")):
        return "member_tree"
    if stype_norm in PRIMARY_ORIGINAL_TYPES:
        return "primary_original"
    if stype_norm in PRIMARY_DERIVATIVE_TYPES:
        return "primary_derivative"
    if stype_norm in {"secondary compilation / index", "family recollection"}:
        return "secondary_compiled"
    # Check derivative markers before original keywords and use word boundaries so
    # "Parish index" -> primary_derivative and "William" does not match "will".
    if _PRIMARY_DERIVATIVE_KW_RE.search(blob):
        return "primary_derivative"
    if _PRIMARY_ORIGINAL_KW_RE.search(blob):
        return "primary_original"
    return "secondary_compiled"


def audit_source_grades(
    tree_path: Path = DEFAULT_TREE,
    sources_path: Path = DEFAULT_SOURCES,
) -> dict:
    """Evaluate BCG-style source-grade backing for verified/confirmed & pre-1750 edges."""
    tree = json.loads(Path(tree_path).read_text(encoding="utf-8"))
    sdata = json.loads(Path(sources_path).read_text(encoding="utf-8"))
    sources_by_id = {s["id"]: s for s in sdata.get("sources", [])}
    people_by_id = {p["id"]: p for p in tree.get("people", [])}

    grade_counts: dict[str, int] = {g: 0 for g in sorted(VALID_SOURCE_GRADES)}
    src_grades: dict[str, str] = {}
    for sid, src in sources_by_id.items():
        g = classify_source_grade(src)
        src_grades[sid] = g
        grade_counts[g] = grade_counts.get(g, 0) + 1

    confirmed_weak: list[dict] = []
    pre1750_secondary_only: list[dict] = []

    for r in tree.get("relationships", []):
        status = r.get("status", "")
        basis = r.get("basis", "")
        sids = list(dict.fromkeys(str(s) for s in (r.get("sources") or []) if s))
        if not sids and r.get("source"):
            sids = [str(r["source"])]
        grades = [src_grades.get(sid, "secondary_compiled") for sid in sids]
        n_orig = grades.count("primary_original")
        n_deriv = grades.count("primary_derivative")
        pair = (
            f"{r.get('parent')} -> {r.get('child')}"
            if r.get("type") == "parent"
            else f"{r.get('person1')} <-> {r.get('person2')}"
        )
        if status in {"confirmed", "verified"} and basis != "dna" and not (n_orig >= 1 or n_deriv >= 2):
            confirmed_weak.append({
                "edge": pair, "type": r.get("type"), "status": status, "sources": sids, "grades": grades,
            })
        if status in {"probable", "likely", "strongly_supported", "documented", "verified", "confirmed"} and basis not in {"family_memory", "dna"} and n_orig == 0 and n_deriv == 0:
            pids = [r.get("parent"), r.get("child")] if r.get("type") == "parent" else [r.get("person1"), r.get("person2")]
            years = []
            for pid in pids:
                p = people_by_id.get(pid or "")
                if p:
                    by = best_event_year(p, ("birth", "baptism", "marriage", "death"))
                    if by:
                        years.append(by.year)
            if years and min(years) < 1750:
                pre1750_secondary_only.append({
                    "edge": pair, "earliest_year": min(years), "sources": sids, "grades": grades,
                })

    return {
        "total_sources": len(sources_by_id),
        "grade_counts": grade_counts,
        "confirmed_lacking_primary_count": len(confirmed_weak),
        "confirmed_lacking_primary": confirmed_weak,
        "pre1750_secondary_only_count": len(pre1750_secondary_only),
        "pre1750_secondary_only": sorted(pre1750_secondary_only, key=lambda x: x["earliest_year"]),
    }


def audit_load_bearing_links(
    tree_path: Path = DEFAULT_TREE,
    sources_path: Path = DEFAULT_SOURCES,
    *,
    include_unresolved: bool = False,
    archive_root: Path | None = None,
) -> dict:
    """Rank weak biological parent links by proximity to root and upstream ancestor blast radius.

    Measures how many ancestors stand behind each weak or uncorroborated parent link
    (`upstream_ancestors`, including `parent`), plus how many primary-root ancestors would be
    severed altogether (`exclusive_dependents`, accounting for pedigree-collapse alternate paths).
    """
    tree = json.loads(Path(tree_path).read_text(encoding="utf-8"))
    sources_by_id: dict[str, dict] = {}
    if Path(sources_path).is_file():
        sdata = json.loads(Path(sources_path).read_text(encoding="utf-8"))
        sources_by_id = {s["id"]: s for s in sdata.get("sources", [])}
    src_grades = {sid: classify_source_grade(src) for sid, src in sources_by_id.items()}

    people_by_id = {p["id"]: p for p in tree.get("people", []) if isinstance(p, dict) and p.get("id")}
    rels = [r for r in tree.get("relationships", []) if isinstance(r, dict)]
    cfg_roots = NORTH_STAR_ROOTS
    if archive_root is not None:
        try:
            from genealogy_harness.config import load_archive_config as _lac

            cfg_roots = tuple(_lac(archive_root, tree=tree).get("primary_root_ids") or ())
        except Exception:
            cfg_roots = NORTH_STAR_ROOTS
    roots = [rid for rid in cfg_roots if rid in people_by_id]
    if not roots and tree.get("root") in people_by_id:
        roots = [str(tree["root"])]

    parent_rels = parent_relationships_by_child(people_by_id, rels)
    bio_parents = biological_parent_map(parent_rels, include_unresolved=include_unresolved)

    # Shortest upward generation distance from any primary root
    min_dist: dict[str, int] = {}
    for rid in roots:
        for pid, d in walk_generations(rid, bio_parents).items():
            if pid not in min_dist or d < min_dist[pid]:
                min_dist[pid] = d

    baseline_reachable = set(min_dist.keys()) - set(roots)

    # Subtree memoization: distinct biological ancestors at or above `pid`
    behind_cache: dict[str, set[str]] = {}

    def behind(start: str) -> set[str]:
        if start in behind_cache:
            return behind_cache[start]
        seen: set[str] = set()
        stack = [start]
        while stack:
            cur = stack.pop()
            if cur not in seen:
                seen.add(cur)
                stack.extend(bio_parents.get(cur, ()))
        behind_cache[start] = seen
        return seen

    def reachable_without_edge(cut_child: str, cut_parent: str) -> set[str]:
        seen: set[str] = set()
        q: deque[str] = deque(roots)
        while q:
            cur = q.popleft()
            for par in bio_parents.get(cur, ()):
                if cur == cut_child and par == cut_parent:
                    continue
                if par not in seen:
                    seen.add(par)
                    q.append(par)
        return seen - set(roots)

    rel_index: dict[tuple[str, str], dict] = {}
    for child, crels in parent_rels.items():
        for r in crels:
            if is_adoptive_or_legal_non_bio(r, crels):
                continue
            par = r["parent"]
            if (child, par) not in rel_index:
                rel_index[(child, par)] = r

    total_reachable_links = 0
    weak_links: list[dict] = []
    for child, pars in bio_parents.items():
        if child not in min_dist:
            continue
        gen_step = min_dist[child] + 1
        for par in pars:
            total_reachable_links += 1
            rel = rel_index.get((child, par), {})
            status = str(rel.get("status") or "").strip().lower()
            basis = str(rel.get("basis") or "").strip().lower()
            sids = [str(s) for s in (rel.get("sources") or []) if s]
            if not sids and rel.get("source"):
                sids = [str(rel["source"])]
            grades = [src_grades.get(sid, "secondary_compiled") for sid in sids]
            n_orig = grades.count("primary_original")
            n_deriv = grades.count("primary_derivative")
            all_family_rec = bool(sids) and all(
                str(sources_by_id.get(sid, {}).get("type") or "").strip().lower() == "family recollection"
                for sid in sids
            )
            upstream_count = len(behind(par))

            weaknesses: list[str] = []
            if not sids:
                weaknesses.append("no_sources")
            if all_family_rec or (basis == "family_memory" and n_orig == 0 and n_deriv == 0):
                weaknesses.append("family_memory_only")
            elif basis != "dna" and n_orig == 0 and n_deriv == 0 and sids:
                weaknesses.append("no_primary_source")
            elif basis != "dna" and n_orig == 0 and n_deriv == 1 and upstream_count >= 2:
                weaknesses.append("single_derivative_only")
            if status in {"likely", "probable", "candidate", "disputed", "provisional_identity"}:
                weaknesses.append(f"unverified_status:{status}")
            id_basis = str(rel.get("identity_basis") or "").strip().lower()
            if id_basis in {"inferred_same_person", "unlinked_name"}:
                weaknesses.append(f"identity_basis:{id_basis}")

            if not weaknesses:
                continue

            without = reachable_without_edge(child, par)
            exclusive_dep = len(baseline_reachable - without)
            weak_links.append({
                "min_gen": gen_step,
                "foundation_risk": gen_step <= 4,
                "child": child,
                "child_name": people_by_id.get(child, {}).get("name", child),
                "parent": par,
                "parent_name": people_by_id.get(par, {}).get("name", par),
                "status": status or "unknown",
                "basis": basis or None,
                "identity_basis": id_basis or None,
                "sources": sids,
                "grades": grades,
                "upstream_ancestors": upstream_count,
                "exclusive_dependents": exclusive_dep,
                "weaknesses": weaknesses,
            })

    weak_links.sort(
        key=lambda w: (
            w["min_gen"],
            -w["exclusive_dependents"],
            -w["upstream_ancestors"],
            w["child"],
            w["parent"],
        )
    )
    return {
        "roots": roots,
        "total_reachable_bio_links": total_reachable_links,
        "total_reachable_ancestors": len(baseline_reachable),
        "load_bearing_weak_count": len(weak_links),
        "links": weak_links,
    }

MIN_PARENT_AGE = 13
MAX_MOTHER_AGE = 55
MAX_FATHER_AGE = 85
MAX_LIFESPAN = 115
MIN_MARRIAGE_AGE = 12
POSTHUMOUS_MARGIN_YEARS = 1

_SURNAMES_CFG = _ARCHIVE_CFG.get("surnames") or {}

# Archive-configured orthographic/dialectal surname equivalence buckets (from archive.config.json)
SURNAME_CANONICAL_MAP: dict[str, str] = dict(_SURNAMES_CFG.get("canonical_map") or {})

_DEFAULT_PLACE_STOP_WORDS: frozenset[str] = frozenset({
    "province", "county", "state", "district", "parish", "region", "country", "usa",
})
PLACE_STOP_WORDS: frozenset[str] = _DEFAULT_PLACE_STOP_WORDS | frozenset(
    _SURNAMES_CFG.get("place_stop_words") or ()
)

FEMALE_GIVEN_HINTS = {
    "maria", "anna", "annamaria", "angela", "antonia", "antonina", "caterina", "catterina",
    "concetta", "domenica", "elisabetta", "filippa", "fortunata", "francesca", "giovanna",
    "giuseppa", "grazia", "isabella", "laura", "livia", "lucrezia", "maddalena", "margherita",
    "marianna", "nunzia", "nunziata", "paola", "rosa", "rosaria", "santa", "saveria",
    "serafina", "silvia", "teresa", "veneranda", "vittoria", "elena", "helena", "nora",
    "ella", "carrie", "barbara", "diana", "dolores", "catherine", "elizabeth", "margaret",
    "sarah", "mary", "jane", "clara", "dorothea", "sophia",
} | set(_SURNAMES_CFG.get("female_given_hints") or ())
MALE_GIVEN_HINTS = {
    "antonio", "antonino", "angelo", "bartolo", "bernardo", "bruno", "carlo", "demetrio",
    "domenico", "edoardo", "filippo", "francesco", "francescantonio", "gaetano", "gennaro",
    "giovanni", "giuseppe", "gregorio", "luigi", "mario", "matteo", "michele", "nicola",
    "nunziato", "paolo", "pasquale", "pietro", "placido", "rocco", "salvatore", "saverio",
    "sebastiano", "simone", "tommaso", "vincenzo", "frank", "joseph", "john", "juan",
    "david", "michael", "george", "elijah", "jesse", "charles", "benedict", "william",
    "thomas", "henry", "james", "robert", "edward", "friedrich", "heinrich", "johann",
} | set(_SURNAMES_CFG.get("male_given_hints") or ())


@dataclass(frozen=True)
class ParsedYear:
    year: int
    approx: bool
    qualifier: str  # exact, circa, before, after, range


@dataclass(frozen=True)
class AuditIssue:
    severity: str  # ERROR or WARNING
    code: str
    person_ids: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class DuplicateCandidate:
    score: float
    person1: str
    name1: str
    person2: str
    name2: str
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class CollapseNode:
    person_id: str
    name: str
    path_count: int
    min_gen: int
    max_gen: int


_NON_ALNUM_SPACE_RE = re.compile(r"[^a-z0-9\s]+")
_COLLAPSE_DUP_RE = re.compile(r"(.)\1+")
_CLEAN_PAREN_RE = re.compile(r"\([^)]*\)")
_CLEAN_QUOTE_RE = re.compile(r'["“”\'‘’][^"“”\'‘’]*["“”\'‘’]')
# Unicode combining marks all reside below U+1F000; scanning only up to 0x1F000
# cuts module import overhead from ~56ms to ~6ms while yielding an identical table.
_COMBINING_DELETE_TABLE: dict[int, None] = {
    cp: None for cp in range(0x0300, 0x1F000) if unicodedata.combining(chr(cp))
}
_TOKEN_CACHE_MAX_LEN = 96


def _strip_accents_uncached(text: str) -> str:
    if text.isascii():
        return text
    return unicodedata.normalize("NFKD", text).translate(_COMBINING_DELETE_TABLE)


@lru_cache(maxsize=65536)
def _strip_accents_cached(text: str) -> str:
    return _strip_accents_uncached(text)


def strip_accents(text: str) -> str:
    if not text:
        return ""
    if len(text) <= _TOKEN_CACHE_MAX_LEN:
        return _strip_accents_cached(text)
    return _strip_accents_uncached(text)


def _normalize_token_uncached(text: str) -> str:
    s = text.lower() if text.isascii() else _strip_accents_uncached(text).lower()
    return " ".join(_NON_ALNUM_SPACE_RE.sub(" ", s).split())


@lru_cache(maxsize=65536)
def _normalize_token_cached(text: str) -> str:
    return _normalize_token_uncached(text)


def normalize_token(text: str) -> str:
    if not text:
        return ""
    if len(text) <= _TOKEN_CACHE_MAX_LEN:
        return _normalize_token_cached(text)
    return _normalize_token_uncached(text)


def phonetic_surname(surname: str) -> str:
    tok = normalize_token(surname).replace(" ", "")
    if not tok:
        return ""
    if tok in SURNAME_CANONICAL_MAP:
        return SURNAME_CANONICAL_MAP[tok]
    # Italian/Spanish gentle phonetic reduction: double letters -> single, j/y->i, h dropped, ch->c
    s = tok.replace("ch", "c").replace("gh", "g").replace("h", "")
    s = s.replace("j", "i").replace("y", "i").replace("z", "s")
    s = _COLLAPSE_DUP_RE.sub(r"\1", s)
    return SURNAME_CANONICAL_MAP.get(s, s)


_NAME_TITLES_PREFIXES = frozenset({
    "fu", "di", "de", "del", "della", "da", "la", "le", "d", "van", "von",
    "rev", "don", "donna", "dona", "mastro", "mstr", "not", "mrs", "mr",
    "sir", "lady", "lord", "baron", "baroness", "dr", "prof", "capt", "col",
    "maj", "gen", "lt", "sgt", "fregattenkapitan", "frau", "herr", "jungfer",
})
_NAME_SUFFIXES = frozenset({
    "jr", "sr", "ii", "iii", "iv", "v", "kt", "esq", "md", "phd", "elder", "younger", "sen", "jun",
})
_COMMON_COMPOUND_GIVEN = frozenset({
    "anna", "maria", "marie", "johann", "johannes", "joannes", "jose", "josef", "joseph",
    "francesco", "francesca", "giuseppe", "giovanni", "carl", "karl", "hans", "hanss",
    "heinrich", "friedrich", "wilhelm", "georg", "peter", "christian", "christoph",
    "dorothea", "catharina", "katharina", "elisabeth", "margaretha", "margarethe",
})


def _clean_name_parts(full_name: str) -> list[str]:
    clean = re.sub(r"\([^)]*\)", "", full_name or "")
    clean = re.sub(r'["“”\'‘’][^"“”\'‘’]*["“”\'‘’]', " ", clean).strip()
    parts = [p for p in normalize_token(clean).split() if p not in _NAME_TITLES_PREFIXES]
    while parts and parts[-1] in _NAME_SUFFIXES:
        parts.pop()
    return parts


def split_name(full_name: str) -> tuple[str, str]:
    parts = _clean_name_parts(full_name)
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[-1]


def infer_sex(person: dict) -> str | None:
    if person.get("sex") in {"M", "F"}:
        return person["sex"]
    given, _ = split_name(person.get("name", ""))
    if given in FEMALE_GIVEN_HINTS:
        return "F"
    if given in MALE_GIVEN_HINTS:
        return "M"
    if given.endswith("a") and given not in {"nicola", "andrea", "luca", "battista", "elijah", "josiah"}:
        return "F"
    if given.endswith("o"):
        return "M"
    return None


_EXACT_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_EXACT_DMY_DATE_RE = re.compile(
    r"^(\d{1,2})\s+([A-Za-z]{3,9})\.?\s+(\d{4})(?:\s*(?:\(?(?:O\.?S\.?|Julian|JUL)\)?))?$",
    re.I,
)
_MONTH_MAP: dict[str, int] = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_JULIAN_HINT_RE = re.compile(r"\b(?:julian|o\.?s\.?|old\s+style|@?\#d?julian@?)\b", re.I)
_STATED_AGE_RE = re.compile(
    r"\b(?:aged?|age\s+at\s+death|aet\.?|æt\.?)\s*[:=]?\s*(\d{1,3})"
    r"(?!\s*(?:days?|weeks?|months?|mos?\.?\b|hours?|hrs?\.?\b|giorn[io]|mes[ei]|settiman[ae]|tag(?:e|en)?|monat(?:e|en)?|wochen?|jours?|mois|d[ií]as?|meses?))"
    r"(?:\s*(?:y(?:ea)?rs?|y\b|jahre?|anni|ans|años|lat))?\b",
    re.I,
)
_NON_OWN_PROBATE_RE = re.compile(
    r"\b(?:adm(?:in(?:istrat(?:or|rix))?|\.?r)|execut(?:or|rix)|co-obligor|surety|witness|heir|beneficiary|"
    r"guardian|named\s+in|father'?s|mother(?:-in-law)?'?s|husband'?s|wife'?s|brother'?s|sister'?s|son'?s|daughter'?s|"
    r"will\s+(?:written|dated|signed|made)|wrote\s+(?:his|her)\s+will)\b",
    re.I,
)
_MOJIBAKE_RE = re.compile(r"\ufffd|Ã[\x80-\xbf]|Â[\x80-\xbf]|Ð[\x80-\xbf]|Ñ[\x80-\xbf]|â€[™œ”–—]")
_MIXED_SCRIPT_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ɏ][А-Яа-яЁёѣієїѳґ]|[А-Яа-яЁёѣієїѳґ][A-Za-zÀ-ÖØ-öø-ɏ]")
_TYPO_YEAR_RE = re.compile(r"\b(?:1[5-9]|20)\d[Oo]\b|\b(?:1[5-9]|20)\d{3}\b|\b(?:1[5-9]|20)\s+\d{2}\b")
_SPREADSHEET_ERR_RE = re.compile(r"(?:^|[\s,(])(?:#NAME\?|#REF!|#VALUE!|#DIV/0!|#N/A|#NUM!)(?:$|[\s,)])")
_LATE_BURIAL_MAX_DAYS = 60
_MAX_LIVING_EVENT_SPAN = 105
_MIN_SIBLING_GESTATION_DAYS = 210
_MAX_TWIN_DAYS = 2
_JULIAN_TOLERANCE_DAYS = 14


def parse_exact_date(date_str: str | None) -> tuple[_date, bool] | None:
    """Parse an exact calendar date `(datetime.date, is_julian)` when day/month/year are explicit."""
    if not date_str:
        return None
    raw = str(date_str).strip()
    is_julian = bool(_JULIAN_HINT_RE.search(raw))
    cleaned = _JULIAN_HINT_RE.sub("", raw).strip(" ()[]")
    m_iso = _EXACT_ISO_DATE_RE.match(cleaned)
    if m_iso:
        try:
            return _date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))), is_julian
        except ValueError:
            return None
    m_dmy = _EXACT_DMY_DATE_RE.match(cleaned)
    if m_dmy:
        mon = _MONTH_MAP.get(m_dmy.group(2).lower()[:3])
        if mon:
            try:
                return _date(int(m_dmy.group(3)), mon, int(m_dmy.group(1))), is_julian
            except ValueError:
                return None
    return None


def _exact_event_date(person: dict, types: tuple[str, ...]) -> tuple[_date, bool] | None:
    for ev_type in types:
        for ev in person.get("events", []):
            if ev.get("type") == ev_type:
                parsed = parse_exact_date(ev.get("date"))
                if parsed:
                    return parsed
    return None


def audit_independence_groups(
    tree: dict,
    sources_by_id: dict[str, dict],
) -> list[AuditIssue]:
    """Check sources.json and verified links/events for copy-chain inflation and SHA-256 group conflicts."""
    issues: list[AuditIssue] = []
    if not sources_by_id:
        return issues

    sha_groups: dict[str, tuple[str, str]] = {}
    for sid, src in sorted(sources_by_id.items()):
        raw_ig = src.get("independence_group")
        if is_placeholder_independence_group(raw_ig):
            issues.append(
                AuditIssue(
                    severity="WARNING",
                    code="INDEPENDENCE_PLACEHOLDER",
                    person_ids=(),
                    message=f"Source {sid} uses placeholder independence_group {raw_ig!r}; remove or assign a real originating-record group",
                )
            )
        norm_ig = normalize_independence_group(raw_ig)
        sha = str(src.get("sha256") or "").strip().lower()
        if norm_ig and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha):
            prev = sha_groups.get(sha)
            if prev is not None and prev[0] != norm_ig:
                issues.append(
                    AuditIssue(
                        severity="WARNING",
                        code="INDEPENDENCE_SHA256_CONFLICT",
                        person_ids=(),
                        message=(
                            f"Sources {prev[1]} (group={prev[0]!r}) and {sid} (group={norm_ig!r}) share identical "
                            f"sha256 {sha[:12]}... — verify entry numbers before treating them as independent chains"
                        ),
                    )
                )
            else:
                sha_groups[sha] = (norm_ig, sid)

    for r in tree.get("relationships", []):
        if str(r.get("status") or "").strip().lower() != "verified":
            continue
        sids = [str(s) for s in (r.get("sources") or []) if s]
        if not sids and r.get("source"):
            sids = [str(r["source"])]
        if len(sids) < 2:
            continue
        res = analyze_independence_groups(sids, sources_by_id)
        if res["collapsed_copies"]:
            only_chain = next(iter(res["chains"]))
            pids = tuple(
                str(x)
                for x in ((r.get("parent"), r.get("child")) if r.get("type") == "parent" else (r.get("person1"), r.get("person2")))
                if x
            )
            issues.append(
                AuditIssue(
                    severity="WARNING",
                    code="COPY_CHAIN_INFLATION",
                    person_ids=pids,
                    message=(
                        f"Verified relationship {' -> '.join(pids)} cites {res['source_count']} sources ({sids}) "
                        f"that collapse to 1 independence_group ({only_chain})"
                    ),
                )
            )
    return issues


def parse_year(date_str: str | None) -> ParsedYear | None:
    if not date_str:
        return None
    raw = str(date_str).strip().lower()
    years = [int(y) for y in re.findall(r"\b(1[4-9]\d{2}|20[0-2]\d)\b", raw)]
    if not years:
        return None
    if raw.startswith(("before", "bef", "<", "pre", "by ")):
        return ParsedYear(years[0], True, "before")
    if raw.startswith(("after", "aft", ">", "post")):
        return ParsedYear(years[-1], True, "after")
    if ".." in raw or "-" in re.sub(r"^\d{4}-\d{2}(-\d{2})?$", "", raw) and len(years) >= 2:
        if len(years) >= 2 and not re.match(r"^\d{4}-\d{2}(-\d{2})?$", raw):
            return ParsedYear(round(sum(years[:2]) / 2), True, "range")
    if any(tok in raw for tok in ("circa", "abt", "about", "est", "~", "c.", "ca.")):
        return ParsedYear(years[0], True, "circa")
    if re.match(r"^\d{4}(-\d{2}(-\d{2})?)?$", raw):
        return ParsedYear(years[0], False, "exact")
    return ParsedYear(years[0], True, "circa")


def best_event_year(person: dict, types: tuple[str, ...]) -> ParsedYear | None:
    by_type: dict[str, list[ParsedYear]] = {t: [] for t in types}
    for ev in person.get("events", []):
        et = ev.get("type")
        if et in by_type:
            py = parse_year(ev.get("date"))
            if py:
                by_type[et].append(py)
    # Special case: explicit birth vs later adult baptism (>5 yrs after birth).
    # Infant baptisms refine an approximate birth estimate, but adult baptisms never override birth.
    if "birth" in by_type and "baptism" in by_type and by_type["birth"]:
        exact_births = [c for c in by_type["birth"] if not c.approx]
        if exact_births:
            return exact_births[0]
        approx_birth = by_type["birth"][0]
        exact_bapts = [c for c in by_type["baptism"] if not c.approx and c.year <= approx_birth.year + 5]
        if exact_bapts:
            return exact_bapts[0]
        return approx_birth
    candidates: list[ParsedYear] = []
    for ev_type in types:
        candidates.extend(by_type[ev_type])
    if not candidates:
        return None
    exact = [c for c in candidates if not c.approx]
    return exact[0] if exact else candidates[0]


def earliest_person_year(person: dict) -> int | None:
    """Return earliest plausible event year (including medieval 3-4 digit years 400..2029)."""
    years: list[int] = []
    for ev in person.get("events", []):
        raw = str(ev.get("date") or "")
        if not raw:
            continue
        for tok in re.findall(r"\b(\d{3,4})\b", raw):
            yr = int(tok)
            if 400 <= yr <= 2029:
                years.append(yr)
    return min(years) if years else None


def _audit_epistemic_integrity_data(
    tree: dict,
    sources_by_id: dict[str, dict],
) -> dict:
    """Detect anachronistic (<1538) or secondary-only edges tagged basis='parish_transcription'."""
    people_by_id = {p["id"]: p for p in tree.get("people", [])}
    findings: list[dict] = []
    checked = 0
    anachronistic_count = 0
    secondary_only_count = 0

    for r in tree.get("relationships", []):
        if r.get("basis") != "parish_transcription":
            continue
        checked += 1
        rt = r.get("type")
        if rt == "parent":
            pids = [pid for pid in (r.get("parent"), r.get("child")) if pid]
            edge = f"{r.get('parent')} -> {r.get('child')}"
        else:
            pids = [pid for pid in (r.get("person1"), r.get("person2")) if pid]
            edge = f"{r.get('person1')} <-> {r.get('person2')}"

        years = [
            ey
            for pid in pids
            if pid in people_by_id
            for ey in (earliest_person_year(people_by_id[pid]),)
            if ey is not None
        ]
        earliest_yr = min(years) if years else None
        is_pre_1538 = earliest_yr is not None and earliest_yr < PARISH_TRANSCRIPTION_MIN_YEAR

        sids = list(dict.fromkeys(str(s) for s in (r.get("sources") or []) if s))
        if not sids and r.get("source"):
            sids = [str(r["source"])]

        sec_basis = classify_secondary_basis(sids, sources_by_id)
        all_known_sec_grade = (
            bool(sids)
            and all(sid in sources_by_id for sid in sids)
            and all(
                classify_source_grade(sources_by_id[sid]) == "secondary_compiled"
                and str(sources_by_id[sid].get("type", "")).strip().lower() != "published parish transcription"
                for sid in sids
            )
        )
        is_secondary_only = bool(sec_basis) or all_known_sec_grade

        if not (is_pre_1538 or is_secondary_only):
            continue

        flags: list[str] = []
        if is_pre_1538:
            flags.append("pre_1538")
            anachronistic_count += 1
        if is_secondary_only:
            flags.append("secondary_only")
            secondary_only_count += 1

        code = (
            "ANACHRONISTIC_PARISH_TRANSCRIPTION"
            if is_pre_1538
            else "SECONDARY_AS_PARISH_TRANSCRIPTION"
        )
        recommended_basis = (
            "heraldic_visitation"
            if sec_basis == "heraldic_visitation"
            else "secondary_compilation"
        )
        if is_pre_1538 and is_secondary_only:
            msg = (
                f"{edge} tagged basis='parish_transcription' has earliest year {earliest_yr} "
                f"(<{PARISH_TRANSCRIPTION_MIN_YEAR}) and solely secondary/Visitation sources {sids} "
                f"(recommend basis='{recommended_basis}')"
            )
        elif is_pre_1538:
            msg = (
                f"{edge} tagged basis='parish_transcription' has earliest year {earliest_yr} "
                f"(<{PARISH_TRANSCRIPTION_MIN_YEAR}, before parish registers existed); sources={sids} "
                f"(recommend basis='{recommended_basis}')"
            )
        else:
            msg = (
                f"{edge} tagged basis='parish_transcription' cites solely secondary compilation / "
                f"Visitation sources {sids} (recommend basis='{recommended_basis}')"
            )

        findings.append({
            "code": code,
            "severity": "ADVISORY",
            "edge": edge,
            "type": rt,
            "person_ids": pids,
            "earliest_year": earliest_yr,
            "status": r.get("status"),
            "basis": "parish_transcription",
            "sources": sids,
            "flags": flags,
            "recommended_basis": recommended_basis,
            "message": msg,
        })

    return {
        "checked_parish_transcription_rels": checked,
        "issue_count": len(findings),
        "anachronistic_parish_count": anachronistic_count,
        "secondary_as_parish_count": secondary_only_count,
        "issues": findings,
    }


def audit_epistemic_integrity(
    tree_path: Path = DEFAULT_TREE,
    sources_path: Path | None = DEFAULT_SOURCES,
) -> dict:
    """Run epistemic basis integrity audit on family/tree.json and family/sources.json."""
    tree = json.loads(Path(tree_path).read_text(encoding="utf-8"))
    sources_by_id: dict[str, dict] = {}
    if sources_path is not None and Path(sources_path).is_file():
        sdata = json.loads(Path(sources_path).read_text(encoding="utf-8"))
        sources_by_id = {s["id"]: s for s in sdata.get("sources", [])}
    return _audit_epistemic_integrity_data(tree, sources_by_id)


def person_places(person: dict) -> set[str]:
    places: set[str] = set()
    for ev in person.get("events", []):
        pl = normalize_token(ev.get("place", ""))
        if pl:
            for token in pl.split():
                if len(token) >= 4 and token not in PLACE_STOP_WORDS:
                    places.add(token)
    return places


def find_cycles(parent_to_children: dict[str, list[str]], all_ids: set[str]) -> list[list[str]]:
    """Standard 3-color DFS cycle detection on parent->child directed edges."""
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []
    cycles: list[list[str]] = []

    def dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in parent_to_children.get(node, []):
            st = state.get(nxt, 0)
            if st == 1:
                idx = stack.index(nxt)
                cycles.append(stack[idx:] + [nxt])
            elif st == 0:
                dfs(nxt)
        stack.pop()
        state[node] = 2

    for pid in sorted(all_ids):
        if state.get(pid, 0) == 0:
            dfs(pid)
    return cycles


_ADOPTIVE_PREFIX_RE = re.compile(r"^\s*adoptive\s+(?:father|mother|parent)\b", re.I)
_LEGAL_FATHER_PREFIX_RE = re.compile(r"^\s*legal\s*(?:/\s*documented)?\s+father\b", re.I)
_PATH_OR_URL_RE = re.compile(r"(?:https?://\S+|(?:[A-Za-z0-9_.-]+/){2,}[A-Za-z0-9_.-]+)")


def is_adoptive_or_legal_non_bio(rel: dict, child_rels: list[dict]) -> bool:
    """Distinguish adoptive / legal-non-biological parent edges from biological ones."""
    kind = rel.get("parent_kind")
    if kind in {"adoptive", "legal", "biological"}:
        return kind != "biological"
    relation_txt = str(rel.get("relation", "") or "").lower()
    if "adopt" in relation_txt:
        return True
    # Strip file paths/URLs (e.g. folder slugs containing '-adoptive-') and restrict
    # legacy note fallback to explicit role-on-this-edge declarations at note start
    # so branch-anchor descriptions ('adoptive line', 'adoptive mom Gladys') never
    # sever biological parent edges further up a presentation branch.
    raw_note = _PATH_OR_URL_RE.sub(" ", str(rel.get("note", "") or ""))
    role_txt = str(rel.get("role", "") or "").strip()
    if _ADOPTIVE_PREFIX_RE.search(raw_note) or _ADOPTIVE_PREFIX_RE.search(role_txt):
        return True
    if _LEGAL_FATHER_PREFIX_RE.search(raw_note) or _LEGAL_FATHER_PREFIX_RE.search(role_txt):
        return any(
            r is not rel
            and (
                r.get("parent_kind") == "biological"
                or "biological father" in str(r.get("note", "")).lower()
            )
            for r in child_rels
        )
    return False


def parent_relationships_by_child(people_by_id: dict[str, dict], rels: list[dict]) -> dict[str, list[dict]]:
    by_child = defaultdict(list)
    for rel in rels:
        if rel.get("type") == "parent" and rel.get("child") in people_by_id and rel.get("parent") in people_by_id:
            by_child[rel["child"]].append(rel)
    return by_child


def biological_parent_map(
    parent_rels: dict[str, list[dict]], *, include_unresolved: bool = False
) -> dict[str, list[str]]:
    """Index biological parents, leaving overfull parent sets open pending adjudication."""
    parents = {}
    for child, rels in parent_rels.items():
        eligible = list(dict.fromkeys(
            rel["parent"] for rel in rels
            if not is_adoptive_or_legal_non_bio(rel, rels)
            and (include_unresolved or str(rel.get("status") or "").strip().lower() not in _UNRESOLVED_PARENT_STATUSES)
        ))
        # There is no reliable way to choose between competing established pairs from row order.
        if include_unresolved or len(eligible) <= 2:
            parents[child] = eligible
    return parents


def walk_generations(root_id: str, child_to_parents: dict[str, list[str]]) -> dict[str, int]:
    """Return each reachable person's shortest upward distance from the root."""
    generations = {root_id: 0}
    pending = deque([root_id])
    while pending:
        child = pending.popleft()
        for parent in child_to_parents.get(child, ()):
            if parent not in generations:
                generations[parent] = generations[child] + 1
                pending.append(parent)
    return generations


def analyze_pedigree_collapses(
    root_id: str, child_to_parents: dict[str, list[str]], people_by_id: dict[str, dict]
) -> tuple[dict[str, tuple[int, int]], list[CollapseNode]]:
    """Compute generation depth bounds and upward path multiplicities from root_id."""
    if root_id not in people_by_id:
        return {}, []
    # Topological upward counting (guarded against cycles via visited path set)
    min_gen: dict[str, int] = {root_id: 0}
    max_gen: dict[str, int] = {root_id: 0}
    path_counts: dict[str, int] = defaultdict(int)

    # BFS for min_gen and reachability
    q: deque[tuple[str, int]] = deque([(root_id, 0)])
    while q:
        node, gen = q.popleft()
        for par in child_to_parents.get(node, []):
            if par not in min_gen:
                min_gen[par] = gen + 1
                max_gen[par] = gen + 1
                q.append((par, gen + 1))
            else:
                if gen + 1 > max_gen[par] and gen + 1 <= 25:
                    max_gen[par] = gen + 1

    # DAG path count via memoized DP on reachable acyclic subgraph
    reachable = set(min_gen.keys())
    in_child_count: dict[str, int] = defaultdict(int)
    for ch in reachable:
        for par in child_to_parents.get(ch, []):
            if par in reachable:
                in_child_count[par] += 1

    # Count distinct root->ancestor paths via memoized DFS on acyclic reachable subgraph
    # Handles asymmetric-generation pedigree collapses cleanly (e.g., Gen 13 via one path & Gen 15 via another).
    memo_paths: dict[str, int] = {root_id: 1}
    visiting: set[str] = set()

    def count_paths(target: str) -> int:
        if target in memo_paths:
            return memo_paths[target]
        if target in visiting:
            return 0
        visiting.add(target)
        total = 0
        for ch in reachable:
            if target in child_to_parents.get(ch, []):
                total = min(9999, total + count_paths(ch))
        visiting.remove(target)
        memo_paths[target] = total
        return total

    for pid in reachable:
        path_counts[pid] = count_paths(pid)

    collapses = [
        CollapseNode(
            person_id=pid,
            name=people_by_id[pid].get("name", pid),
            path_count=cnt,
            min_gen=min_gen[pid],
            max_gen=max_gen[pid],
        )
        for pid, cnt in sorted(path_counts.items(), key=lambda kv: (-kv[1], min_gen[kv[0]], kv[0]))
        if cnt > 1
    ]
    gen_bounds = {pid: (min_gen[pid], max_gen[pid]) for pid in reachable}
    return gen_bounds, collapses


def _load_disambiguated_pairs(tree_path: Path) -> set[tuple[str, str]]:
    """Return canonical pairs of person IDs explicitly disambiguated in project/disambiguations.json."""
    proj_root = tree_path.resolve().parents[1] if tree_path.resolve().parent.name == "family" else tree_path.resolve().parent
    dis_path = proj_root / "project/disambiguations.json"
    if not dis_path.is_file():
        return set()
    try:
        entries = json.loads(dis_path.read_text(encoding="utf-8")).get("entries", [])
    except (OSError, ValueError):
        return set()
    pairs: set[tuple[str, str]] = set()
    for row in entries:
        if not isinstance(row, dict):
            continue
        ids: set[str] = set()
        for key in ("target_person_id", "person_id", "candidate_person_id", "other_person_id"):
            val = row.get(key)
            if isinstance(val, str) and val.strip():
                ids.add(val.strip())
        for key in ("people", "person_ids"):
            vals = row.get(key)
            if isinstance(vals, list):
                for v in vals:
                    if isinstance(v, str) and v.strip():
                        ids.add(v.strip())
        # Also honor canonical pairwise disambiguations recorded in distinct_from_person_ids
        # (e.g. "Person A vs. Person B" or competing candidate parents), while avoiding false
        # suppression when an external namesake is merely ruled out against two unrelated tree nodes.
        distinct_vals = row.get("distinct_from_person_ids")
        if isinstance(distinct_vals, list):
            clean_distinct = [str(v).strip() for v in distinct_vals if isinstance(v, str) and v.strip()]
            namesake_l = str(row.get("namesake_name") or "").lower()
            proven_l = str(row.get("proven_identity") or "").lower()
            is_pairwise = (
                bool(row.get("pairwise"))
                or " vs. " in namesake_l
                or " vs " in namesake_l
                or "competing candidate" in proven_l
            )
            if len(clean_distinct) >= 2 and is_pairwise:
                ids.update(clean_distinct)
        if len(ids) >= 2:
            sids = sorted(ids)
            for i in range(len(sids)):
                for j in range(i + 1, len(sids)):
                    pairs.add((sids[i], sids[j]))
    return pairs


def find_near_duplicates(
    people_by_id: dict[str, dict],
    child_to_parents: dict[str, list[str]],
    parent_to_children: dict[str, list[str]],
    spouses_of: dict[str, set[str]],
    min_score: float = 0.72,
    disambiguated_pairs: set[tuple[str, str]] | None = None,
) -> list[DuplicateCandidate]:
    """Fellegi-Sunter-inspired blocking + multi-field + graph-neighborhood duplicate finder."""
    dis_pairs = disambiguated_pairs or set()
    blocks: dict[str, list[str]] = defaultdict(list)
    parsed: dict[str, tuple[str, str, ParsedYear | None, set[str], list[str], str | None]] = {}
    for pid, person in people_by_id.items():
        parts = _clean_name_parts(person.get("name", ""))
        given = parts[0] if parts else ""
        surname = parts[-1] if len(parts) >= 2 else ""
        middle = parts[1:-1] if len(parts) >= 3 else []
        ps = phonetic_surname(surname)
        by = best_event_year(person, ("birth", "baptism"))
        pl = person_places(person)
        sx = infer_sex(person)
        parsed[pid] = (given, ps, by, pl, middle, sx)
        if ps:
            blocks[ps].append(pid)

    results: list[DuplicateCandidate] = []
    seen_pairs: set[tuple[str, str]] = set()

    for _, pids in blocks.items():
        if len(pids) < 2:
            continue
        for i in range(len(pids)):
            p1 = pids[i]
            g1, s1, b1, pl1, m1, sx1 = parsed[p1]
            if not g1:
                continue
            for j in range(i + 1, len(pids)):
                p2 = pids[j]
                pair = (p1, p2) if p1 < p2 else (p2, p1)
                if pair in seen_pairs or pair in dis_pairs:
                    continue
                seen_pairs.add(pair)
                # Skip direct parent-child or spouse pairs (common same-name father/son!)
                if p2 in child_to_parents.get(p1, []) or p1 in child_to_parents.get(p2, []):
                    continue
                if p2 in spouses_of.get(p1, set()):
                    continue

                g2, s2, b2, pl2, m2, sx2 = parsed[p2]
                if not g2:
                    continue
                # Skip clear opposite-sex pairs (e.g. Francesco vs Francesca, Hipólito vs Hipólita, Luigi vs Luigia)
                if sx1 and sx2 and sx1 != sx2:
                    continue
                g_sim = SequenceMatcher(None, g1, g2).ratio()
                if g_sim < 0.78:
                    continue

                score = 0.35 * g_sim + 0.20  # phonetic surname already blocked
                reasons = [f"given_sim={g_sim:.2f}", f"phonetic_surname={s1}"]

                # Skip pairs that both already have non-empty, completely disjoint parent sets
                pars1 = set(child_to_parents.get(p1, []))
                pars2 = set(child_to_parents.get(p2, []))
                shared_par = pars1 & pars2
                if pars1 and pars2 and not shared_par:
                    continue

                # Skip siblings with distinct Rufname / compound second given name
                # (e.g. Anna Christina vs Anna Maria, Johann Friedrich vs Johann Wilhelm)
                if shared_par and g1 in _COMMON_COMPOUND_GIVEN and m1 and m2:
                    if SequenceMatcher(None, m1[0], m2[0]).ratio() < 0.65:
                        continue
                # Skip Italian/Spanish necronymic siblings (same parents, distinct birth years >= 2y apart or prior infant death)
                def _fallback_year(pid_s: str, by_obj: ParsedYear | None) -> int | None:
                    if by_obj is not None:
                        return by_obj.year
                    m_yr = re.search(r"(?:1[5-9]\d{2}|20[0-2]\d)", f"{people_by_id[pid_s].get('name', '')} {pid_s}")
                    return int(m_yr.group(0)) if m_yr else None

                fy1 = _fallback_year(p1, b1)
                fy2 = _fallback_year(p2, b2)
                if shared_par and fy1 is not None and fy2 is not None and abs(fy1 - fy2) >= 2:
                    continue
                if shared_par and b1 and b2:
                    d1 = best_event_year(people_by_id[p1], ("death", "burial"))
                    d2 = best_event_year(people_by_id[p2], ("death", "burial"))
                    if (d1 and d1.year <= b2.year) or (d2 and d2.year <= b1.year):
                        continue

                # Birth year proximity
                if b1 and b2:
                    delta = abs(b1.year - b2.year)
                    if delta > 15:
                        continue
                    if delta <= 2:
                        score += 0.22
                        reasons.append(f"birth_delta={delta}y")
                    elif delta <= 6:
                        score += 0.14
                        reasons.append(f"birth_delta={delta}y")
                    elif delta <= 12:
                        score += 0.06
                        reasons.append(f"birth_delta={delta}y")

                # Shared locality
                shared_pl = pl1 & pl2
                if shared_pl:
                    score += 0.10
                    reasons.append(f"places={','.join(sorted(shared_pl)[:2])}")

                # Shared graph neighborhood (parents, spouses, children)
                shared_sp = spouses_of.get(p1, set()) & spouses_of.get(p2, set())
                shared_ch = set(parent_to_children.get(p1, [])) & set(parent_to_children.get(p2, []))
                if shared_par:
                    score += 0.20
                    reasons.append(f"shared_parents={len(shared_par)}")
                if shared_sp:
                    score += 0.25
                    reasons.append(f"shared_spouses={len(shared_sp)}")
                if shared_ch:
                    score += 0.25
                    reasons.append(f"shared_children={len(shared_ch)}")

                # Spouse surname overlap even if separate spouse nodes
                sp1_surnames = {parsed[sp][1] for sp in spouses_of.get(p1, set()) if sp in parsed and parsed[sp][1]}
                sp2_surnames = {parsed[sp][1] for sp in spouses_of.get(p2, set()) if sp in parsed and parsed[sp][1]}
                if sp1_surnames & sp2_surnames and not shared_sp:
                    score += 0.15
                    reasons.append(f"spouse_surname={','.join(sorted(sp1_surnames & sp2_surnames)[:2])}")

                score = min(1.0, round(score, 3))
                if score >= min_score:
                    results.append(
                        DuplicateCandidate(
                            score=score,
                            person1=p1,
                            name1=people_by_id[p1].get("name", p1),
                            person2=p2,
                            name2=people_by_id[p2].get("name", p2),
                            reasons=tuple(reasons),
                        )
                    )

    return sorted(results, key=lambda d: (-d.score, d.person1, d.person2))


def audit_tree(
    tree_path: Path = DEFAULT_TREE,
    dup_threshold: float = 0.72,
    sources_path: Path | None = None,
    archive_root: Path | None = None,
) -> dict:
    tree_path = Path(tree_path)
    data = json.loads(tree_path.read_text(encoding="utf-8"))
    people = data.get("people", [])
    rels = data.get("relationships", [])
    people_by_id = {p["id"]: p for p in people}

    parent_rels = parent_relationships_by_child(people_by_id, rels)
    child_to_parents = {child: [r["parent"] for r in rs] for child, rs in parent_rels.items()}
    parent_to_children: dict[str, list[str]] = defaultdict(list)
    spouses_of: dict[str, set[str]] = defaultdict(set)

    for child, parents in child_to_parents.items():
        for parent in parents:
            parent_to_children[parent].append(child)
    for r in rels:
        if r.get("type") == "spouse":
            p1, p2 = r.get("person1"), r.get("person2")
            if p1 in people_by_id and p2 in people_by_id:
                spouses_of[p1].add(p2)
                spouses_of[p2].add(p1)

    issues: list[AuditIssue] = []

    # 1. Cycle detection
    for cyc in find_cycles(parent_to_children, set(people_by_id.keys())):
        issues.append(
            AuditIssue(
                severity="ERROR",
                code="DAG_CYCLE",
                person_ids=tuple(cyc),
                message=f"Ancestry cycle detected: {' -> '.join(cyc)}",
            )
        )

    # 2. Individual lifespan, event chronology, biological & corruption checks
    births: dict[str, ParsedYear | None] = {}
    deaths: dict[str, ParsedYear | None] = {}
    exact_births: dict[str, tuple[_date, bool] | None] = {}
    for pid, p in people_by_id.items():
        b = best_event_year(p, ("birth", "baptism"))
        d = best_event_year(p, ("death", "burial"))
        births[pid] = b
        deaths[pid] = d
        exact_births[pid] = _exact_event_date(p, ("birth",))

        # Data corruption: mojibake, mixed Latin/Cyrillic script in name, spreadsheet errors
        pname = str(p.get("name") or "")
        if _MOJIBAKE_RE.search(pname):
            issues.append(
                AuditIssue(
                    severity="WARNING",
                    code="MOJIBAKE_TEXT",
                    person_ids=(pid,),
                    message=f"{pname} ({pid}): name appears to contain mojibake / damaged encoding",
                )
            )
        if _MIXED_SCRIPT_WORD_RE.search(pname):
            issues.append(
                AuditIssue(
                    severity="WARNING",
                    code="MIXED_SCRIPT_NAME",
                    person_ids=(pid,),
                    message=f"{pname} ({pid}): name mixes Latin and Cyrillic letters inside one word",
                )
            )
        if _SPREADSHEET_ERR_RE.search(pname):
            issues.append(
                AuditIssue(
                    severity="WARNING",
                    code="SPREADSHEET_ERROR_VALUE",
                    person_ids=(pid,),
                    message=f"{pname} ({pid}): name contains a spreadsheet error token",
                )
            )

        if b and d and b.qualifier != "after" and d.qualifier != "before":
            if d.year < b.year and not (b.approx and d.approx and (b.year - d.year) <= 2):
                issues.append(
                    AuditIssue(
                        severity="ERROR" if (not b.approx and not d.approx) else "WARNING",
                        code="DEATH_BEFORE_BIRTH",
                        person_ids=(pid,),
                        message=f"{p.get('name')} ({pid}): death {d.year} precedes birth {b.year}",
                    )
                )
            elif d.year - b.year > MAX_LIFESPAN and not (b.qualifier == "before" or d.qualifier == "after"):
                issues.append(
                    AuditIssue(
                        severity="WARNING",
                        code="IMPLAUSIBLE_LIFESPAN",
                        person_ids=(pid,),
                        message=f"{p.get('name')} ({pid}): lifespan {d.year - b.year}y ({b.year}..{d.year})",
                    )
                )

        exact_death = _exact_event_date(p, ("death",))
        exact_burial = _exact_event_date(p, ("burial",))
        if exact_death and exact_burial:
            delta_days = (exact_burial[0] - exact_death[0]).days
            tol = _JULIAN_TOLERANCE_DAYS if (exact_death[1] or exact_burial[1]) else 0
            if delta_days > _LATE_BURIAL_MAX_DAYS + tol:
                issues.append(
                    AuditIssue(
                        severity="WARNING",
                        code="LATE_BURIAL",
                        person_ids=(pid,),
                        message=f"{p.get('name')} ({pid}): burial {exact_burial[0]} is {delta_days} days after death {exact_death[0]}",
                    )
                )

        for ev in p.get("events", []):
            ev_type = str(ev.get("type") or "").strip().lower()
            raw_date = str(ev.get("date") or "")
            raw_place = str(ev.get("place") or "")
            raw_note = str(ev.get("note") or "")

            if raw_date and _TYPO_YEAR_RE.search(raw_date):
                issues.append(
                    AuditIssue(
                        severity="WARNING",
                        code="TYPO_YEAR",
                        person_ids=(pid,),
                        message=f"{p.get('name')} ({pid}): event {ev_type} has suspicious year syntax {raw_date!r}",
                    )
                )
            for fld_name, fld_val in (("date", raw_date), ("place", raw_place)):
                if fld_val and _SPREADSHEET_ERR_RE.search(fld_val):
                    issues.append(
                        AuditIssue(
                            severity="WARNING",
                            code="SPREADSHEET_ERROR_VALUE",
                            person_ids=(pid,),
                            message=f"{p.get('name')} ({pid}): event {ev_type} {fld_name} contains spreadsheet error {fld_val!r}",
                        )
                    )
                if fld_val and _MOJIBAKE_RE.search(fld_val):
                    issues.append(
                        AuditIssue(
                            severity="WARNING",
                            code="MOJIBAKE_TEXT",
                            person_ids=(pid,),
                            message=f"{p.get('name')} ({pid}): event {ev_type} {fld_name} appears to contain mojibake",
                        )
                    )

            ev_y = parse_year(raw_date)
            if ev_type == "marriage":
                if ev_y and b and ev_y.qualifier == "exact" and b.qualifier == "exact":
                    age = ev_y.year - b.year
                    if age < MIN_MARRIAGE_AGE:
                        issues.append(
                            AuditIssue(
                                severity="WARNING",
                                code="YOUNG_MARRIAGE",
                                person_ids=(pid,),
                                message=f"{p.get('name')} ({pid}): marriage {ev_y.year} at age {age}",
                            )
                        )
                if ev_y and d and ev_y.qualifier == "exact" and d.qualifier == "exact" and ev_y.year > d.year:
                    issues.append(
                        AuditIssue(
                            severity="ERROR",
                            code="MARRIAGE_AFTER_DEATH",
                            person_ids=(pid,),
                            message=f"{p.get('name')} ({pid}): marriage {ev_y.year} after death {d.year}",
                        )
                    )
            elif ev_type == "probate":
                if (
                    ev_y
                    and d
                    and ev_y.qualifier == "exact"
                    and d.qualifier == "exact"
                    and ev_y.year < d.year
                    and not _NON_OWN_PROBATE_RE.search(raw_note)
                ):
                    issues.append(
                        AuditIssue(
                            severity="WARNING",
                            code="PROBATE_BEFORE_DEATH",
                            person_ids=(pid,),
                            message=f"{p.get('name')} ({pid}): probate {ev_y.year} precedes death {d.year}",
                        )
                    )
            elif ev_type in {"death", "burial"} and b and ev_y and not b.approx and not ev_y.approx:
                stated_age_raw = ev.get("age")
                age_val: int | None = None
                if isinstance(stated_age_raw, int):
                    age_val = stated_age_raw
                elif isinstance(stated_age_raw, str) and stated_age_raw.strip().isdigit():
                    age_val = int(stated_age_raw.strip())
                else:
                    am = _STATED_AGE_RE.search(raw_note)
                    if am:
                        age_val = int(am.group(1))
                if age_val is not None and 0 <= age_val <= 120:
                    calc_age = ev_y.year - b.year
                    if abs(calc_age - age_val) > 3:
                        issues.append(
                            AuditIssue(
                                severity="WARNING",
                                code="AGE_AT_DEATH_MISMATCH",
                                person_ids=(pid,),
                                message=(
                                    f"{p.get('name')} ({pid}): stated age {age_val} at {ev_type} ({ev_y.year}) "
                                    f"disagrees with birth {b.year} (implied age {calc_age})"
                                ),
                            )
                        )
            if (
                ev_type not in {"probate", "burial", "cremation", "memorial", "posthumous"}
                and ev_y
                and b
                and d is None
                and ev_y.qualifier == "exact"
                and b.qualifier == "exact"
                and (ev_y.year - b.year) > _MAX_LIVING_EVENT_SPAN
            ):
                issues.append(
                    AuditIssue(
                        severity="WARNING",
                        code="EVENT_OVER_MAX_LIFESPAN",
                        person_ids=(pid,),
                        message=(
                            f"{p.get('name')} ({pid}): event {ev_type} ({ev_y.year}) is "
                            f"{ev_y.year - b.year}y after birth ({b.year}) with no recorded death"
                        ),
                    )
                )

    # 3. Parent-child chronological bounds
    schema_v = int(data.get("schema_version", 1) or 1)
    allowed_statuses = VALID_STATUS_SET if schema_v >= 2 else (VALID_STATUS_SET | LEGACY_STATUS_SET)
    for r in rels:
        st = r.get("status")
        if st not in allowed_statuses:
            pair_ids = (r.get("parent"), r.get("child")) if r.get("type") == "parent" else (r.get("person1"), r.get("person2"))
            issues.append(
                AuditIssue(
                    severity="ERROR",
                    code="INVALID_EPISTEMIC_STATUS",
                    person_ids=tuple(x for x in pair_ids if x),
                    message=f"Relationship {pair_ids} has invalid status {st!r} for schema_version={schema_v}",
                )
            )
        if r.get("basis") is not None and r.get("basis") not in VALID_BASIS_SET:
            pair_ids = (r.get("parent"), r.get("child")) if r.get("type") == "parent" else (r.get("person1"), r.get("person2"))
            issues.append(
                AuditIssue(
                    severity="ERROR",
                    code="INVALID_EPISTEMIC_BASIS",
                    person_ids=tuple(x for x in pair_ids if x),
                    message=f"Relationship {pair_ids} has invalid basis {r.get('basis')!r}",
                )
            )
    if schema_v >= 2:
        for p in people:
            pid = p["id"]
            for ev in p.get("events", []):
                st = ev.get("status")
                if st not in VALID_STATUS_SET:
                    issues.append(
                        AuditIssue(
                            severity="ERROR",
                            code="INVALID_EVENT_STATUS",
                            person_ids=(pid,),
                            message=f"Event {ev.get('type')} ({ev.get('date')}) on {pid} has invalid/missing status {st!r}",
                        )
                    )
                if ev.get("basis") is not None and ev.get("basis") not in VALID_BASIS_SET:
                    issues.append(
                        AuditIssue(
                            severity="ERROR",
                            code="INVALID_EVENT_BASIS",
                            person_ids=(pid,),
                            message=f"Event {ev.get('type')} on {pid} has invalid basis {ev.get('basis')!r}",
                        )
                    )

    for ch, parents in child_to_parents.items():
        if len(set(parents)) > 2:
            # Check whether all >2 non-adoptive/non-legal parents are non-candidate/non-disputed
            non_cand = [
                r["parent"] for r in parent_rels[ch]
                if str(r.get("status") or "").strip().lower() not in _UNRESOLVED_PARENT_STATUSES
                and not is_adoptive_or_legal_non_bio(r, parent_rels[ch])
            ]
            if len(set(non_cand)) > 2:
                issues.append(
                    AuditIssue(
                        severity="WARNING",
                        code="MORE_THAN_TWO_PARENTS",
                        person_ids=(ch, *sorted(set(non_cand))),
                        message=f"{people_by_id[ch].get('name')} ({ch}) has {len(set(non_cand))} non-candidate biological parents",
                    )
                )
        cb = births.get(ch)
        if not cb:
            continue
        adoptive_parents = {
            r["parent"] for r in parent_rels[ch]
            if r.get("parent_kind") in ("adoptive", "legal")
        }
        for par in parents:
            if par in adoptive_parents:
                continue
            pb = births.get(par)
            pd = deaths.get(par)
            p_sex = infer_sex(people_by_id[par])
            if pb and cb.qualifier != "before" and pb.qualifier != "after":
                age = cb.year - pb.year
                margin = 5 if (cb.approx or pb.approx) else 0
                if age < MIN_PARENT_AGE - margin:
                    sev = "ERROR" if (not cb.approx and not pb.approx and age < 10) else "WARNING"
                    issues.append(
                        AuditIssue(
                            severity=sev,
                            code="PARENT_TOO_YOUNG",
                            person_ids=(par, ch),
                            message=f"Parent {people_by_id[par].get('name')} ({par}, b.{pb.year}) age {age} at child {people_by_id[ch].get('name')} ({ch}, b.{cb.year})",
                        )
                    )
                max_age = MAX_MOTHER_AGE if p_sex == "F" else MAX_FATHER_AGE
                if age > max_age + margin:
                    issues.append(
                        AuditIssue(
                            severity="WARNING",
                            code="PARENT_TOO_OLD",
                            person_ids=(par, ch),
                            message=f"Parent {people_by_id[par].get('name')} ({par}, b.{pb.year}, sex={p_sex or '?'}) age {age} at child {people_by_id[ch].get('name')} ({ch}, b.{cb.year})",
                        )
                    )
            if pd and cb.qualifier == "exact" and pd.qualifier == "exact":
                limit = pd.year + (0 if p_sex == "F" else POSTHUMOUS_MARGIN_YEARS)
                if cb.year > limit:
                    issues.append(
                        AuditIssue(
                            severity="ERROR",
                            code="CHILD_BORN_AFTER_PARENT_DEATH",
                            person_ids=(par, ch),
                            message=f"Child {people_by_id[ch].get('name')} ({ch}, b.{cb.year}) born after parent {people_by_id[par].get('name')} ({par}, d.{pd.year})",
                        )
                    )

    # 3a. Sibling gestation spacing (same biological mother: 3..209 days apart) & close-kin spouse checks
    bio_parents_for_checks = biological_parent_map(parent_rels)
    mother_children: dict[str, list[tuple[str, _date, bool]]] = defaultdict(list)
    for ch, bpars in bio_parents_for_checks.items():
        eb = exact_births.get(ch)
        if not eb:
            continue
        for par in bpars:
            if infer_sex(people_by_id[par]) == "F":
                mother_children[par].append((ch, eb[0], eb[1]))
    for mother_id, kids in mother_children.items():
        kids_sorted = sorted(kids, key=lambda x: x[1])
        for (c1, d1, j1), (c2, d2, j2) in zip(kids_sorted, kids_sorted[1:]):
            gap = (d2 - d1).days
            tol = _JULIAN_TOLERANCE_DAYS if (j1 or j2) else 0
            if (_MAX_TWIN_DAYS + tol) < gap < (_MIN_SIBLING_GESTATION_DAYS - tol):
                issues.append(
                    AuditIssue(
                        severity="WARNING",
                        code="SIBLING_SPACING_IMPLAUSIBLE",
                        person_ids=(mother_id, c1, c2),
                        message=(
                            f"Children {people_by_id[c1].get('name')} ({c1}, {d1}) and "
                            f"{people_by_id[c2].get('name')} ({c2}, {d2}) of {people_by_id[mother_id].get('name')} "
                            f"({mother_id}) are born {gap} days apart (expected twins <=2d or >=210d)"
                        ),
                    )
                )

    seen_spouse_pairs: set[tuple[str, str]] = set()
    for p1, sp_set in spouses_of.items():
        for p2 in sp_set:
            pair = (p1, p2) if p1 < p2 else (p2, p1)
            if pair in seen_spouse_pairs:
                continue
            seen_spouse_pairs.add(pair)
            p1_pars = set(bio_parents_for_checks.get(p1, ()))
            p2_pars = set(bio_parents_for_checks.get(p2, ()))
            if p1 in p2_pars or p2 in p1_pars:
                issues.append(
                    AuditIssue(
                        severity="WARNING",
                        code="CLOSE_KIN_SPOUSE",
                        person_ids=pair,
                        message=f"Spouses {people_by_id[p1].get('name')} ({p1}) and {people_by_id[p2].get('name')} ({p2}) have a biological parent-child link",
                    )
                )
            elif p1_pars and p2_pars and (p1_pars & p2_pars):
                issues.append(
                    AuditIssue(
                        severity="WARNING",
                        code="CLOSE_KIN_SPOUSE",
                        person_ids=pair,
                        message=f"Spouses {people_by_id[p1].get('name')} ({p1}) and {people_by_id[p2].get('name')} ({p2}) share biological parent(s) {sorted(p1_pars & p2_pars)}",
                    )
                )

    # 3b. Site occupations source-link parity with site/check.py (catches dropped sources on dry-run)
    proj_root = (
        Path(archive_root).resolve()
        if archive_root is not None
        else (tree_path.resolve().parents[1] if tree_path.resolve().parent.name == "family" else tree_path.resolve().parent)
    )
    lives_path = proj_root / "site/lives.json"
    if lives_path.is_file():
        try:
            lives_data = json.loads(lives_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lives_data = None
        if isinstance(lives_data, dict) and isinstance(lives_data.get("occupations"), dict):
            rel_sources_by_pid: dict[str, set[str]] = defaultdict(set)
            for r in rels:
                r_sids = [str(s) for s in (r.get("sources") or []) if s]
                if not r_sids and r.get("source"):
                    r_sids = [str(r["source"])]
                for key in ("parent", "child", "person1", "person2"):
                    rpid = r.get(key)
                    if rpid:
                        rel_sources_by_pid[str(rpid)].update(r_sids)
            for opid, rows in lives_data["occupations"].items():
                if opid not in people_by_id:
                    issues.append(
                        AuditIssue(
                            severity="ERROR",
                            code="OCCUPATION_UNKNOWN_PERSON",
                            person_ids=(str(opid),),
                            message=f"site/lives.json occupation references unknown person {opid}",
                        )
                    )
                    continue
                person = people_by_id[opid]
                linked_sources = (
                    {str(s) for s in (person.get("sources") or []) if s}
                    | {str(e.get("source")) for e in (person.get("events") or []) if isinstance(e, dict) and e.get("source")}
                    | rel_sources_by_pid.get(opid, set())
                )
                for row in rows if isinstance(rows, list) else []:
                    if not isinstance(row, dict):
                        continue
                    osrc = str(row.get("source") or "").strip()
                    if osrc and osrc not in linked_sources:
                        issues.append(
                            AuditIssue(
                                severity="ERROR",
                                code="OCCUPATION_UNLINKED_SOURCE",
                                person_ids=(str(opid),),
                                message=f"Occupation source {osrc} in site/lives.json is not linked to {opid}",
                            )
                        )

    roots = [rid for rid in NORTH_STAR_ROOTS if rid in people_by_id]
    if not roots and data.get("root") in people_by_id:
        roots = [data["root"]]
    bio_parents = biological_parent_map(parent_rels)
    possible_bio_parents = biological_parent_map(parent_rels, include_unresolved=True)
    ancestors_by_root: dict[str, set[str]] = {}
    unresolved_by_root: dict[str, set[str]] = {}
    collapses: list[dict] = []
    max_depth = 0
    for rid in roots:
        gen_bounds, root_collapses = analyze_pedigree_collapses(rid, bio_parents, people_by_id)
        ancestors_by_root[rid] = set(gen_bounds) - {rid}
        unresolved_by_root[rid] = set(walk_generations(rid, possible_bio_parents)) - gen_bounds.keys()
        collapses.extend({"root_id": rid, **asdict(collapse)} for collapse in root_collapses)
        max_depth = max(max_depth, max(bounds[1] for bounds in gen_bounds.values()))
    ancestors = set().union(*ancestors_by_root.values()) - set(roots)
    unresolved = set().union(*unresolved_by_root.values()) - ancestors - set(roots)
    dis_pairs = _load_disambiguated_pairs(tree_path)
    duplicates = find_near_duplicates(
        people_by_id,
        child_to_parents,
        parent_to_children,
        spouses_of,
        min_score=dup_threshold,
        disambiguated_pairs=dis_pairs,
    )

    sources_by_id: dict[str, dict] = {}
    resolved_sources = Path(sources_path) if sources_path is not None else (tree_path.parent / "sources.json")
    if resolved_sources.is_file():
        sdata = json.loads(resolved_sources.read_text(encoding="utf-8"))
        sources_by_id = {s["id"]: s for s in sdata.get("sources", [])}
    epistemic_integrity = _audit_epistemic_integrity_data(data, sources_by_id)
    issues.extend(audit_independence_groups(data, sources_by_id))

    errors = [i for i in issues if i.severity == "ERROR"]
    warnings = [i for i in issues if i.severity == "WARNING"]

    return {
        "people_count": len(people),
        "relationship_count": len(rels),
        "direct_ancestors_count": len(ancestors),
        "direct_ancestors_by_root": {rid: len(pids) for rid, pids in ancestors_by_root.items()},
        "unresolved_biological_ancestors_count": len(unresolved),
        "unresolved_biological_ancestors_by_root": {rid: len(pids) for rid, pids in unresolved_by_root.items()},
        "max_generation": max_depth,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "epistemic_integrity_count": epistemic_integrity["issue_count"],
        "epistemic_integrity": {
            "checked_parish_transcription_rels": epistemic_integrity["checked_parish_transcription_rels"],
            "anachronistic_parish_count": epistemic_integrity["anachronistic_parish_count"],
            "secondary_as_parish_count": epistemic_integrity["secondary_as_parish_count"],
        },
        "collapse_count": len(collapses),
        "duplicate_candidate_count": len(duplicates),
        "errors": [asdict(i) for i in errors],
        "warnings": [asdict(i) for i in warnings],
        "epistemic_integrity_issues": epistemic_integrity["issues"],
        "collapses": collapses,
        "duplicates": [asdict(d) for d in duplicates],
    }


def format_direct_ancestor_count(total: int, by_root: dict[str, int]) -> str:
    breakdown = ", ".join(f"{_ROOT_LABELS.get(root, root)} {count}" for root, count in by_root.items())
    return f"{total} biological ancestors including likely links" + (f" ({breakdown})" if breakdown else "")


# ---------------------------------------------------------------------------
# FRIC-536: Zero-network child-count audit (subject sources vs. tree edges)
# ---------------------------------------------------------------------------

_CHILD_COUNT_WORDS: dict[str, int] = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
    "nueve": 9, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15,
    "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "sette": 7, "otto": 8,
    "nove": 9, "dieci": 10, "undici": 11, "dodici": 12,
    "zwei": 2, "drei": 3, "vier": 4, "fuenf": 5, "funf": 5, "sechs": 6, "sieben": 7,
    "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwoelf": 12, "zwolf": 12,
}
_CHILD_NUM_ALT = "|".join(sorted(_CHILD_COUNT_WORDS, key=len, reverse=True))
_CHILD_DIRECT_RE = re.compile(
    rf"\b(?P<num>\d{{1,2}}|{_CHILD_NUM_ALT})\s+"
    r"(?:(?:living|surviving|named|legitimate|natural|minor|adult|known|other|legitimos|legitimas|vivos|viventi|eheliche|lebende)\s+){0,2}"
    r"(?:children|hijos|hijas|figli|figlie|kinder|offspring)\b",
    re.I,
)
_CHILD_PAIR_RE = re.compile(
    rf"\b(?P<n1>\d{{1,2}}|{_CHILD_NUM_ALT})\s+(?:sons?|hijos\s+varones|figli\s+maschi|sohne|soehne)\s+"
    rf"(?:and|y|e|und)\s+(?P<n2>\d{{1,2}}|{_CHILD_NUM_ALT})\s+(?:daughters?|hijas|figlie|tochter|toechter)\b",
    re.I,
)
_BIRTH_ORDER_PREFIX_RE = re.compile(
    r"\b(?:one|1st|first|2nd|second|3rd|third|4th|fourth|5th|fifth|6th|sixth|7th|seventh|8th|eighth|"
    r"eldest|oldest|youngest|middle|among|uno|una|primero|segundo|tercero|mayor|menor)\s+(?:of|de|di|von)\s+(?:the\s+|los\s+|las\s+)?$",
    re.I,
)
_NAME_STOP_TOKENS = frozenset({
    "mrs", "miss", "sir", "rev", "dr", "capt", "col", "gen", "sgt", "pvt",
    "von", "van", "der", "den", "del", "della", "degli", "dei", "las", "los",
    "the", "and", "widow", "wife", "husband", "son", "daughter", "unknown", "unnamed",
})


def _fold_ascii(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", str(text or "")) if not unicodedata.combining(ch)).lower()


def _person_title_tokens(person: dict) -> set[str]:
    names = [str(person.get("name") or "")]
    for al in person.get("aliases") or []:
        if isinstance(al, str):
            names.append(al)
    tokens: set[str] = set()
    for nm in names:
        for tok in re.findall(r"[a-z]{3,}", _fold_ascii(nm)):
            if tok not in _NAME_STOP_TOKENS:
                tokens.add(tok)
    return tokens


def _parse_child_int(raw: str) -> int | None:
    s = _fold_ascii(raw).strip()
    if s.isdigit():
        val = int(s)
    else:
        val = _CHILD_COUNT_WORDS.get(s)
    if val is None or val < 2 or val > 25:
        return None
    return val


def extract_claimed_child_counts(text: str) -> list[tuple[int, str]]:
    """Extract `(child_count, snippet)` claims from source title/review prose, ignoring birth-order phrases."""
    folded = _fold_ascii(text)
    if not folded:
        return []
    hits: list[tuple[int, str]] = []
    for m in _CHILD_PAIR_RE.finditer(folded):
        n1 = _parse_child_int(m.group("n1"))
        n2 = _parse_child_int(m.group("n2"))
        # Allow 1 son and 2 daughters etc. when total >= 2
        if n1 is None and m.group("n1").strip() in ("1", "one", "un", "uno", "ein", "eine"):
            n1 = 1
        if n2 is None and m.group("n2").strip() in ("1", "one", "una", "ein", "eine"):
            n2 = 1
        if n1 is not None and n2 is not None and 2 <= (n1 + n2) <= 25:
            lo = max(0, m.start() - 25)
            hi = min(len(text), m.end() + 25)
            hits.append((n1 + n2, text[lo:hi].strip()))
    for m in _CHILD_DIRECT_RE.finditer(folded):
        prefix = folded[max(0, m.start() - 40):m.start()]
        if _BIRTH_ORDER_PREFIX_RE.search(prefix):
            continue
        val = _parse_child_int(m.group("num"))
        if val is not None:
            lo = max(0, m.start() - 25)
            hi = min(len(text), m.end() + 25)
            hits.append((val, text[lo:hi].strip()))
    return hits


def audit_child_counts(
    tree_path: Path,
    sources_path: Path | None = None,
    *,
    min_title_tokens: int = 2,
) -> dict:
    """Compare children named in each person's subject sources against parent edges in tree.json (FRIC-536).

    Requires >= `min_title_tokens` of the person's name tokens in the source title so shared family
    sources do not falsely assign one ancestor's child count to collateral relatives.
    """
    data = json.loads(Path(tree_path).read_text(encoding="utf-8"))
    resolved_sources = Path(sources_path) if sources_path is not None else (Path(tree_path).parent / "sources.json")
    sources_by_id: dict[str, dict] = {}
    if resolved_sources.is_file():
        sdata = json.loads(resolved_sources.read_text(encoding="utf-8"))
        sources_by_id = {str(s["id"]): s for s in sdata.get("sources", []) if isinstance(s, dict) and s.get("id")}

    people = data.get("people", [])
    people_by_id = {p["id"]: p for p in people}
    rels = data.get("relationships", [])
    parent_rels = [r for r in rels if r.get("type") == "parent"]

    children_by_parent: dict[str, set[str]] = defaultdict(set)
    parent_rels_by_child: dict[str, list[dict]] = defaultdict(list)
    for r in parent_rels:
        par, ch = r.get("parent"), r.get("child")
        if par and ch:
            children_by_parent[str(par)].add(str(ch))
            parent_rels_by_child[str(ch)].append(r)

    roots = [rid for rid in NORTH_STAR_ROOTS if rid in people_by_id]
    if not roots and data.get("root") in people_by_id:
        roots = [data["root"]]
    bio_parents = biological_parent_map(parent_rels_by_child, include_unresolved=True)
    min_gen_by_pid: dict[str, int] = {}
    for rid in roots:
        for pid, gen in walk_generations(rid, bio_parents).items():
            if pid != rid:
                if pid not in min_gen_by_pid or gen < min_gen_by_pid[pid]:
                    min_gen_by_pid[pid] = gen

    gaps: list[dict] = []
    checked = 0
    for p in people:
        pid = str(p["id"])
        toks = _person_title_tokens(p)
        if len(toks) < min_title_tokens:
            continue
        checked += 1
        linked_sids: set[str] = {str(s) for s in (p.get("sources") or []) if s}
        for ev in p.get("events") or []:
            if isinstance(ev, dict) and ev.get("source"):
                linked_sids.add(str(ev["source"]))
        if not linked_sids:
            continue

        tree_children = len(children_by_parent.get(pid, ()))
        best_count = 0
        matched_sources: list[dict] = []
        for sid in sorted(linked_sids):
            src = sources_by_id.get(sid)
            if not src:
                continue
            title = str(src.get("title") or "")
            title_words = set(re.findall(r"[a-z]{3,}", _fold_ascii(title)))
            if len(toks & title_words) < min_title_tokens:
                continue
            text_blob = " ".join(
                str(src.get(k) or "") for k in ("title", "review", "notes")
            )
            claims = extract_claimed_child_counts(text_blob)
            if not claims:
                continue
            src_max, snippet = max(claims, key=lambda pair: pair[0])
            if src_max > tree_children:
                matched_sources.append({
                    "source_id": sid,
                    "title": title[:160],
                    "claimed_count": src_max,
                    "snippet": snippet[:120],
                })
                if src_max > best_count:
                    best_count = src_max

        if best_count > tree_children and matched_sources:
            is_direct = pid in min_gen_by_pid
            gaps.append({
                "person_id": pid,
                "name": p.get("name", pid),
                "is_direct_ancestor": is_direct,
                "min_gen": min_gen_by_pid.get(pid),
                "tree_children": tree_children,
                "source_children": best_count,
                "missing_children": best_count - tree_children,
                "evidence_sources": matched_sources,
            })

    gaps.sort(
        key=lambda row: (
            0 if row["is_direct_ancestor"] else 1,
            -row["missing_children"],
            row["min_gen"] if row["min_gen"] is not None else 999,
            row["person_id"],
        )
    )
    direct_gaps = sum(1 for g in gaps if g["is_direct_ancestor"])
    return {
        "checked_people": checked,
        "min_title_tokens": min_title_tokens,
        "gap_count": len(gaps),
        "direct_ancestor_gap_count": direct_gaps,
        "gaps": gaps,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", default=str(DEFAULT_TREE))
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any ERROR issues exist")
    parser.add_argument("--strict-epistemic", action="store_true", help="Exit non-zero if any epistemic_integrity issues exist")
    parser.add_argument("--duplicates", action="store_true", help="Show near-duplicate / missed collapse candidates")
    parser.add_argument("--collapses", action="store_true", help="Show detected pedigree collapse nodes")
    parser.add_argument("--source-audit", action="store_true", help="Run BCG-style source_grade audit on confirmed and pre-1750 probable edges")
    parser.add_argument("--load-bearing", "--blast-radius", dest="load_bearing", action="store_true", help="Rank weak parent links by upstream ancestor blast radius and Gen 1-4 foundation risk")
    parser.add_argument("--child-audit", action="store_true", help="Compare children named in subject sources against parent edges in tree.json (FRIC-536)")
    parser.add_argument("--epistemic-audit", action="store_true", help="Show anachronistic (<1538) or secondary-only parish_transcription findings")
    parser.add_argument("--sources", default=str(DEFAULT_SOURCES))
    parser.add_argument("--dup-threshold", type=float, default=0.72)
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--compact", action="store_true", help="Token-efficient compact output")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    report = audit_tree(Path(args.tree), dup_threshold=args.dup_threshold, sources_path=Path(args.sources))
    if args.source_audit:
        report["source_audit"] = audit_source_grades(Path(args.tree), Path(args.sources))
    if args.load_bearing:
        report["load_bearing"] = audit_load_bearing_links(Path(args.tree), Path(args.sources))
    if args.child_audit:
        report["child_audit"] = audit_child_counts(Path(args.tree), Path(args.sources))
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(
            f"Tree Audit: {report['people_count']} people, {report['relationship_count']} rels, "
            f"{format_direct_ancestor_count(report['direct_ancestors_count'], report['direct_ancestors_by_root'])}, "
            f"{report['unresolved_biological_ancestors_count']} additional on unresolved biological paths, "
            f"max Gen {report['max_generation']}, "
            f"{report['error_count']} errors, {report['warning_count']} warnings, "
            f"{report['epistemic_integrity_count']} epistemic-integrity findings, "
            f"{report['collapse_count']} pedigree-collapse nodes, {report['duplicate_candidate_count']} near-dup candidates"
        )
        if args.source_audit:
            sa = report["source_audit"]
            gc = sa["grade_counts"]
            ei = report["epistemic_integrity"]
            print(
                f"Source-Grade Audit ({sa['total_sources']} sources): "
                f"primary_original={gc.get('primary_original',0)}, primary_derivative={gc.get('primary_derivative',0)}, "
                f"secondary_compiled={gc.get('secondary_compiled',0)}, member_tree={gc.get('member_tree',0)} | "
                f"confirmed_lacking_primary={sa['confirmed_lacking_primary_count']}, "
                f"pre1750_secondary_only={sa['pre1750_secondary_only_count']} | "
                f"epistemic_integrity={report['epistemic_integrity_count']} "
                f"(pre1538_parish={ei['anachronistic_parish_count']}, secondary_as_parish={ei['secondary_as_parish_count']})"
            )
            for item in sa["confirmed_lacking_primary"][:args.limit]:
                print(f"  [WEAK CONFIRMED] {item['edge']} sources={item['sources']} grades={item['grades']}")
            for item in sa["pre1750_secondary_only"][:args.limit]:
                print(f"  [PRE-1750 SECONDARY] {item['edge']} (yr={item['earliest_year']}) sources={item['sources']}")
        if args.load_bearing:
            lb = report["load_bearing"]
            print(
                f"Load-Bearing Link Audit ({lb['load_bearing_weak_count']} weak of {lb['total_reachable_bio_links']} reachable biological parent links "
                f"across {lb['total_reachable_ancestors']} ancestors):"
            )
            for item in lb["links"][:args.limit]:
                print(
                    f"  [Gen {item['min_gen']} | behind={item['upstream_ancestors']}, exclusive={item['exclusive_dependents']}] "
                    f"{item['child_name']} ({item['child']}) -> {item['parent_name']} ({item['parent']}) "
                    f"status={item['status']} weaknesses={','.join(item['weaknesses'])} sources={item['sources']}"
                )
        if args.child_audit:
            ca = report["child_audit"]
            print(
                f"Child-Count Audit ({ca['gap_count']} gap(s), {ca['direct_ancestor_gap_count']} direct ancestor(s), "
                f"checked {ca['checked_people']} people, >= {ca['min_title_tokens']} title tokens):"
            )
            for item in ca["gaps"][:args.limit]:
                gen_tag = f"Direct Gen {item['min_gen']}" if item["is_direct_ancestor"] else "Collateral"
                top_src = item["evidence_sources"][0]
                print(
                    f"  [{gen_tag} | tree={item['tree_children']} vs source={item['source_children']} (missing {item['missing_children']})] "
                    f"{item['name']} ({item['person_id']}) — {top_src['source_id']}: {top_src['snippet']}"
                )
        if args.epistemic_audit and report["epistemic_integrity_issues"]:
            print(f"\nEPISTEMIC INTEGRITY FINDINGS (showing up to {args.limit} of {report['epistemic_integrity_count']}):")
            for item in report["epistemic_integrity_issues"][: args.limit]:
                print(f"  [EPISTEMIC:{item['code']}] {item['message']}")
        if report["errors"]:
            print("\nERRORS:")
            for e in report["errors"][: args.limit]:
                print(f"  [ERROR:{e['code']}] {e['message']}")
        if report["warnings"] and not args.compact:
            print(f"\nWARNINGS (showing up to {args.limit}):")
            for w in report["warnings"][: args.limit]:
                print(f"  [WARN:{w['code']}] {w['message']}")
        if args.collapses and report["collapses"]:
            print(f"\nPEDIGREE COLLAPSE NODES (showing up to {args.limit}):")
            for c in report["collapses"][: args.limit]:
                print(f"  - {c['root_id']} → {c['person_id']} ({c['name']}): {c['path_count']} paths, Gen {c['min_gen']}..{c['max_gen']}")
        if args.duplicates and report["duplicates"]:
            print(f"\nNEAR-DUPLICATE / COLLAPSE CANDIDATES (showing up to {args.limit}):")
            for d in report["duplicates"][: args.limit]:
                print(
                    f"  - [{d['score']:.2f}] {d['person1']} ({d['name1']}) <-> {d['person2']} ({d['name2']}) "
                    f"[{', '.join(d['reasons'])}]"
                )
    if args.strict and report["error_count"] > 0:
        return 1
    if args.strict_epistemic and report["epistemic_integrity_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
