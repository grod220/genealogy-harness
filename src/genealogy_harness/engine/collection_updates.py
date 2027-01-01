"""Check public genealogy collection update feeds against an archive's open frontier, ceilings, and tasks.

Cross-references newly added or updated archive collections (defaulting to The Ancestor Hunt's
public WordPress REST feed of monthly FamilySearch New & Updated Collections, or any local
JSON/HTML/text snapshot or public URL) against:
  - project/tasks.json (open / waiting_access / blocked tasks)
  - project/frontier-ceilings.json (offline walls & verified ceilings that may reopen)
  - project/search-coverage.json (previously searched FamilySearch collection IDs & localities)
  - family/tree.json (deceased open-frontier leaves missing one or both verified parents)

Pure Python stdlib (no third-party dependencies, no private-API scraping, no credentials).
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
import html as _html
import json
from pathlib import Path
import re
import sys
from typing import Any
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

from genealogy_harness.config import LOCAL_STATE_REL, resolve_archive_root

DEFAULT_WP_API_BASE = "https://theancestorhunt.com/wp-json/wp/v2/posts"
DEFAULT_WP_SEARCH = "FamilySearch New and Updated Collections"
DEFAULT_STATE_FILENAME = "collection-updates-state.json"
DEFAULT_USER_AGENT = "genealogy-harness/check-updates (+https://github.com/grod220/genealogy-harness)"

_FS_COLLECTION_URL_RE = re.compile(
    r"https?://(?:www\.)?familysearch\.org/(?:[a-z]{2}/)?search/collection/(\d+)",
    re.I,
)
_FS_COLLECTION_ID_TEXT_RE = re.compile(
    r"(?:familysearch\.org/(?:[a-z]{2}/)?search/collection/|"
    r"(?:fs|familysearch)\s+(?:coll(?:ection)?\.?|id)?\s*#?|"
    r"\bcoll(?:ection)?\.?\s+#?)"
    r"(\d{6,8})\b",
    re.I,
)
_LINK_RE = re.compile(r'<a\b[^>]*\bhref=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_YEAR_RANGE_RE = re.compile(r"\b(1[0-9]{3}|20[0-2][0-9])\s*[-–—]\s*(1[0-9]{3}|20[0-2][0-9])\b")
_SINGLE_YEAR_RE = re.compile(r"\b(1[2-9][0-9]{2}|20[0-2][0-9])\b")

# Standard US state names (used to distinguish "Virginia, Vital Records" from non-US titles
# and to guard against homonymous English/Canadian places like Hampshire MA or Ontario NY).
_US_STATES: frozenset[str] = frozenset({
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut",
    "delaware", "district of columbia", "florida", "georgia", "hawaii", "idaho", "illinois",
    "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine", "maryland", "massachusetts",
    "michigan", "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "new york", "north carolina", "north dakota",
    "ohio", "oklahoma", "oregon", "pennsylvania", "puerto rico", "rhode island",
    "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont", "virginia",
    "washington", "west virginia", "wisconsin", "wyoming",
})

# Record-type phrases that terminate the geographic prefix of a FamilySearch collection title.
_RECORD_TYPE_HINTS: tuple[str, ...] = (
    "catholic church", "lutheran", "evangelical", "reformed church", "church books",
    "church records", "church and", "parish registers", "parish and civil",
    "civil registration", "civil registers", "vital records", "births and", "marriages",
    "deaths and", "baptisms", "burials", "christenings", "census", "censuses",
    "probate", "wills", "voter registration", "poll tax", "draft registration",
    "cemetery", "billiongraves", "public records", "immigration", "foreigner",
    "index of", "metrical books", "school registers", "armed forces", "prisoners of war",
    "petty sessions", "inland revenue", "national identity", "confederate",
    "pension", "religious records", "brenner collection", "county birth",
    "county marriage", "state census", "synagogue", "anom",
)

# Universal historical-geography synonyms (purely standard place/region names, zero PII).
_REGION_SYNONYMS: dict[str, tuple[str, ...]] = {
    "croatia": ("croatia", "hrvatska", "dalmatia", "dalmatien", "istria", "istrien", "fiume", "rijeka", "slavonia"),
    "pomerania": ("pomerania", "pommern", "vorpommern", "hinterpommern", "pomorze"),
    "west prussia": ("west prussia", "westpreussen", "pomorskie", "danzig", "gdansk"),
    "posen": ("posen", "poznan", "wielkopolska"),
    "hesse": ("hesse", "hessen", "hesse-kassel", "hesse-darmstadt", "kurhessen", "grossherzogtum hessen"),
    "bavaria": ("bavaria", "bayern", "franconia", "franken", "mittelfranken", "unterfranken", "oberfranken"),
    "middle franconia": ("middle franconia", "mittelfranken", "nurnberg", "nuremberg", "ansbach", "furth"),
    "saxony": ("provinz sachsen", "province of saxony", "saxony-anhalt", "sachsen-anhalt", "prussian saxony"),
    "baden": ("baden", "freiburg", "kraichgau", "kurpfalz"),
    "wurttemberg": ("wurttemberg", "wuerttemberg", "rottenburg", "stuttgart", "schwaben"),
    "rhineland": ("rhineland", "rheinland", "rheinprovinz", "trier"),
    "rhineland-palatinate": ("rhineland-palatinate", "rheinland-pfalz", "mainz", "palatinate", "pfalz"),
    "mecklenburg-schwerin": ("mecklenburg-schwerin", "mecklenburg", "schwerin", "rostock", "wismar"),
    "schleswig-holstein": ("schleswig-holstein", "schleswig", "holstein"),
    "bas-rhin": ("bas-rhin", "alsace", "elsass", "strasbourg", "strassburg"),
    "spain": ("spain", "espana"),
    "germany": ("germany", "deutschland", "preussen", "prussia", "thuringia", "thuringen", "oldenburg", "hannover", "sachsen"),
    "england": ("england",),
    "wales": ("wales", "cymru"),
    "ireland": ("ireland", "eire"),
    "poland": ("poland", "polska"),
    "austria": ("austria", "osterreich"),
    "carinthia": ("carinthia", "karnten", "kaernten", "gurk"),
    "hungary": ("hungary", "magyarorszag"),
    "slovakia": ("slovakia", "slovensko"),
    "slovenia": ("slovenia", "slovenija", "prekmurje", "medimurje"),
    "belgium": ("belgium", "belgie", "belgique"),
    "norway": ("norway", "norge"),
    "italy": ("italy", "italia"),
    "portugal": ("portugal",),
    "france": ("france",),
    "canada": ("canada", "upper canada", "canada west", "lower canada"),
    "ontario": ("ontario", "upper canada", "canada west"),
}

# Disambiguation rules: when a collection targets (country, region), reject archive strings
# that indicate a homonymous place in a different country/state.
_HOMONYM_EXCLUSIONS: dict[tuple[str, str], tuple[str, ...]] = {
    ("england", "hampshire"): ("massachusetts", "new hampshire", "west virginia"),
    ("england", "somerset"): ("maine", "new jersey", "pennsylvania", "maryland", "massachusetts", "kentucky", "ohio"),
    ("canada", "ontario"): ("new york", "ontario county", "ontario co", "california", "oregon", "indiana"),
    ("united states", "virginia"): ("west virginia", "virginia, minnesota", "virginia, mn", "st louis county", "st. louis county"),
}

# Broad country-only or national collections get lower geographic specificity than regional/county ones.
_BROAD_COUNTRIES: frozenset[str] = frozenset({
    "united states", "germany", "england", "spain", "poland", "norway", "ireland",
    "france", "italy", "hungary", "slovakia", "austria", "brazil", "peru", "colombia",
    "guatemala", "honduras", "dominican republic", "croatia", "armenia", "moldova",
    "luxembourg", "new zealand", "africa",
})


def _fold(text: str) -> str:
    """Lowercase ASCII-folded string with collapsed whitespace."""
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    stripped = stripped.replace("ß", "ss").replace("ø", "o").replace("ł", "l").replace("đ", "d")
    return re.sub(r"\s+", " ", stripped.lower()).strip()


@lru_cache(maxsize=2048)
def _compiled_word_re(needle: str) -> re.Pattern[str]:
    return re.compile(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])")


def _word_match(needle: str, haystack: str) -> bool:
    if not needle or not haystack:
        return False
    if needle not in haystack:
        return False
    return _compiled_word_re(needle).search(haystack) is not None


def _is_record_type_segment(seg_folded: str) -> bool:
    if not seg_folded:
        return True
    if _YEAR_RANGE_RE.search(seg_folded) or re.fullmatch(r"\d{4}", seg_folded):
        return True
    return any(hint in seg_folded for hint in _RECORD_TYPE_HINTS)


@dataclass
class CollectionUpdate:
    """One newly added or updated historical record collection."""

    title: str
    collection_id: str = ""
    url: str = ""
    source_post_title: str = ""
    source_post_date: str = ""
    source_post_url: str = ""
    year_start: int | None = None
    year_end: int | None = None
    country: str = ""
    regions: list[str] = field(default_factory=list)
    is_broad_national: bool = False

    def stable_key(self) -> str:
        return f"fs:{self.collection_id}" if self.collection_id else f"title:{_fold(self.title)}"


def parse_collection_metadata(
    title: str,
    *,
    collection_id: str = "",
    url: str = "",
    source_post_title: str = "",
    source_post_date: str = "",
    source_post_url: str = "",
) -> CollectionUpdate:
    """Parse geographic hierarchy and year coverage out of a collection title."""
    clean_title = re.sub(r"\s+", " ", _html.unescape(title or "")).strip()
    if not collection_id and url:
        m_id = _FS_COLLECTION_URL_RE.search(url)
        if m_id:
            collection_id = m_id.group(1)

    year_start: int | None = None
    year_end: int | None = None
    m_yr = _YEAR_RANGE_RE.search(clean_title)
    if m_yr:
        year_start, year_end = int(m_yr.group(1)), int(m_yr.group(2))
    else:
        single_years = [int(y) for y in _SINGLE_YEAR_RE.findall(clean_title)]
        if single_years:
            year_start = min(single_years)
            year_end = max(single_years)

    raw_parts = [p.strip() for p in clean_title.split(",") if p.strip()]
    geo_parts: list[str] = []
    for idx, part in enumerate(raw_parts):
        pf = _fold(part)
        # Strip trailing year ranges inside a segment if glued without comma
        pf_noyear = _YEAR_RANGE_RE.sub("", pf).strip(" ,;-")
        if idx == 0:
            # Handle titles like "England Marriages, 1538-1973" without comma after country
            matched_prefix = ""
            for c_name in sorted(_BROAD_COUNTRIES | _US_STATES, key=len, reverse=True):
                if pf_noyear == c_name:
                    matched_prefix = c_name
                    break
                if pf_noyear.startswith(c_name + " ") and _is_record_type_segment(pf_noyear[len(c_name):].strip()):
                    matched_prefix = c_name
                    break
            if matched_prefix:
                geo_parts.append(matched_prefix)
                if pf_noyear != matched_prefix:
                    break
                continue
        if _is_record_type_segment(pf):
            break
        # Strip leading qualifiers like "archdiocese of " / "diocese of " / "kreis " / "arcidiocesi di "
        cleaned_geo = re.sub(
            r"^(?:archdiocese of|diocese of|arcidiocesi di|archivo diocesano de|kreis|county of)\s+",
            "",
            pf_noyear,
        ).strip()
        if cleaned_geo:
            geo_parts.append(cleaned_geo)

    country = ""
    regions: list[str] = []
    if geo_parts:
        first = geo_parts[0]
        if first in _US_STATES:
            country = "united states"
            regions = list(geo_parts)
        else:
            country = first
            regions = list(geo_parts[1:])

    is_broad = (not regions) and (country in _BROAD_COUNTRIES or not country)
    return CollectionUpdate(
        title=clean_title,
        collection_id=collection_id,
        url=url or (f"https://www.familysearch.org/en/search/collection/{collection_id}" if collection_id else ""),
        source_post_title=source_post_title,
        source_post_date=source_post_date,
        source_post_url=source_post_url,
        year_start=year_start,
        year_end=year_end,
        country=country,
        regions=regions,
        is_broad_national=is_broad,
    )


def parse_html_collections(
    html_text: str,
    *,
    source_post_title: str = "",
    source_post_date: str = "",
    source_post_url: str = "",
) -> list[CollectionUpdate]:
    """Extract FamilySearch collection entries from an HTML fragment or page."""
    results: list[CollectionUpdate] = []
    seen: set[str] = set()
    for href, inner in _LINK_RE.findall(html_text or ""):
        m_id = _FS_COLLECTION_URL_RE.search(href)
        if not m_id:
            continue
        cid = m_id.group(1)
        label = re.sub(r"\s+", " ", _html.unescape(_TAG_RE.sub(" ", inner))).strip()
        if not label or _fold(label) in {"familysearch", "here", "link"}:
            continue
        item = parse_collection_metadata(
            label,
            collection_id=cid,
            url=href.strip(),
            source_post_title=source_post_title,
            source_post_date=source_post_date,
            source_post_url=source_post_url,
        )
        key = item.stable_key()
        if key not in seen:
            seen.add(key)
            results.append(item)
    return results


def parse_text_collections(
    text: str,
    *,
    source_post_title: str = "",
    source_post_date: str = "",
    source_post_url: str = "",
) -> list[CollectionUpdate]:
    """Extract collection entries from plain text (one title per line, optional URL or ID)."""
    results: list[CollectionUpdate] = []
    seen: set[str] = set()
    for raw_line in (text or "").splitlines():
        line = raw_line.strip().lstrip("-*•").strip()
        if not line or line.startswith("#"):
            continue
        cid = ""
        url = ""
        m_url = _FS_COLLECTION_URL_RE.search(line)
        if m_url:
            cid = m_url.group(1)
            url = m_url.group(0)
            line = line.replace(url, "").strip(" |-—:")
        if not line:
            continue
        item = parse_collection_metadata(
            line,
            collection_id=cid,
            url=url,
            source_post_title=source_post_title,
            source_post_date=source_post_date,
            source_post_url=source_post_url,
        )
        key = item.stable_key()
        if key not in seen:
            seen.add(key)
            results.append(item)
    return results


def parse_json_collections(data: Any) -> list[CollectionUpdate]:
    """Parse collections from WordPress REST API JSON or a generic JSON list/dict."""
    items: list[CollectionUpdate] = []
    seen: set[str] = set()

    def _add(upd: CollectionUpdate) -> None:
        key = upd.stable_key()
        if key not in seen:
            seen.add(key)
            items.append(upd)

    if isinstance(data, dict) and isinstance(data.get("collections"), list):
        data = data["collections"]

    if isinstance(data, list):
        for entry in data:
            if isinstance(entry, str):
                _add(parse_collection_metadata(entry))
            elif isinstance(entry, dict):
                # WordPress REST post object?
                if isinstance(entry.get("content"), dict) and "rendered" in entry["content"]:
                    p_title = _html.unescape(
                        _TAG_RE.sub("", str((entry.get("title") or {}).get("rendered") or ""))
                    ).strip()
                    p_date = str(entry.get("date") or "")[:10]
                    p_url = str(entry.get("link") or "")
                    for c in parse_html_collections(
                        str(entry["content"]["rendered"]),
                        source_post_title=p_title,
                        source_post_date=p_date,
                        source_post_url=p_url,
                    ):
                        _add(c)
                else:
                    title = str(entry.get("title") or entry.get("name") or "").strip()
                    if not title:
                        continue
                    _add(
                        parse_collection_metadata(
                            title,
                            collection_id=str(entry.get("collection_id") or entry.get("id") or "").strip(),
                            url=str(entry.get("url") or "").strip(),
                            source_post_title=str(entry.get("source_post_title") or ""),
                            source_post_date=str(entry.get("source_post_date") or entry.get("updated") or ""),
                            source_post_url=str(entry.get("source_post_url") or ""),
                        )
                    )
    return items


def fetch_collections_from_wp_api(
    *,
    api_base: str = DEFAULT_WP_API_BASE,
    search: str = DEFAULT_WP_SEARCH,
    posts: int = 1,
    timeout: int = 20,
) -> tuple[list[CollectionUpdate], list[dict[str, str]]]:
    """Fetch recent FamilySearch New & Updated Collections posts via public WP REST API."""
    url = (
        f"{api_base}?search={quote_plus(search)}&per_page={max(1, int(posts))}"
        "&_fields=id,date,link,title,content"
    )
    req = Request(url, headers={"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    post_meta: list[dict[str, str]] = []
    if isinstance(payload, list):
        for p in payload:
            if isinstance(p, dict):
                post_meta.append({
                    "title": _html.unescape(_TAG_RE.sub("", str((p.get("title") or {}).get("rendered") or ""))).strip(),
                    "date": str(p.get("date") or "")[:10],
                    "url": str(p.get("link") or ""),
                })
    return parse_json_collections(payload), post_meta


def fetch_collections_from_url(url: str, *, timeout: int = 20) -> list[CollectionUpdate]:
    """Fetch and parse collections from a single public URL (JSON, HTML, or plain text)."""
    req = Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    stripped = raw.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return parse_json_collections(json.loads(raw))
    parsed_html = parse_html_collections(raw, source_post_url=url)
    if parsed_html:
        return parsed_html
    return parse_text_collections(raw, source_post_url=url)


def load_collections_from_file(path: Path) -> list[CollectionUpdate]:
    """Load collection updates from a local JSON, HTML, or plain-text file."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    stripped = raw.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return parse_json_collections(json.loads(raw))
    if "<a " in raw.lower() and "familysearch.org" in raw.lower():
        parsed = parse_html_collections(raw, source_post_url=str(path))
        if parsed:
            return parsed
    return parse_text_collections(raw, source_post_url=str(path))


def _extract_years(text: str) -> list[int]:
    return [int(y) for y in _SINGLE_YEAR_RE.findall(text or "")]


def _years_overlap(
    coll_start: int | None,
    coll_end: int | None,
    target_years: list[int],
    *,
    margin: int = 15,
) -> tuple[bool, str]:
    """Check whether a collection's year span overlaps a target's known active years."""
    if coll_start is None and coll_end is None:
        return True, "no_collection_dates"
    if not target_years:
        return True, "no_target_dates"
    lo = (coll_start if coll_start is not None else 0) - margin
    hi = (coll_end if coll_end is not None else 9999) + margin
    hits = [y for y in target_years if lo <= y <= hi]
    if hits:
        return True, f"years_overlap({min(hits)}..{max(hits)})"
    return False, f"years_outside({min(target_years)}..{max(target_years)} vs {coll_start}-{coll_end})"


def _load_json_quiet(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


@dataclass
class ArchiveTarget:
    """Normalized representation of a task, frontier ceiling, coverage entry, or open ancestor leaf."""

    kind: str  # "task" | "ceiling" | "coverage" | "frontier_leaf"
    id: str
    label: str
    status: str
    place_text: str  # folded geographic/context text (excludes person surnames for frontier_leaf)
    full_text: str  # folded text used for exact collection ID scans
    collection_ids: set[str] = field(default_factory=set)
    years: list[int] = field(default_factory=list)


def load_archive_targets(archive_root: Path) -> list[ArchiveTarget]:
    """Load open tasks, frontier ceilings, FamilySearch coverage entries, and open frontier leaves."""
    targets: list[ArchiveTarget] = []

    # Load people lookup first (used to enrich ceilings & open frontier leaves)
    tree = _load_json_quiet(archive_root / "family/tree.json") or {}
    raw_people = tree.get("people") or []
    people_map: dict[str, dict[str, Any]] = {}
    if isinstance(raw_people, list):
        for p in raw_people:
            if isinstance(p, dict) and p.get("id"):
                people_map[str(p["id"])] = p
    elif isinstance(raw_people, dict):
        for pid, p in raw_people.items():
            if isinstance(p, dict):
                people_map[str(pid)] = p

    # 1. Open / waiting / blocked tasks
    tasks_raw = _load_json_quiet(archive_root / "project/tasks.json")
    task_list = tasks_raw.get("tasks", []) if isinstance(tasks_raw, dict) else (tasks_raw if isinstance(tasks_raw, list) else [])
    for t in task_list:
        if not isinstance(t, dict):
            continue
        status = str(t.get("status") or "").strip().lower()
        if status in {"done", "completed", "archived", "cancelled", "superseded"}:
            continue
        tid = str(t.get("id") or "").strip()
        title = str(t.get("title") or tid)
        parts = [
            title,
            str(t.get("question") or ""),
            str(t.get("next_action") or ""),
            str(t.get("next_source") or ""),
            str(t.get("reopen_when") or ""),
            json.dumps(t.get("inputs") or "", ensure_ascii=False),
        ]
        blob = " ".join(parts)
        folded = _fold(blob)
        cids = set(_FS_COLLECTION_ID_TEXT_RE.findall(blob))
        targets.append(
            ArchiveTarget(
                kind="task",
                id=tid,
                label=title[:110],
                status=status or "open",
                place_text=folded,
                full_text=folded,
                collection_ids=cids,
                years=_extract_years(blob),
            )
        )

    # 2. Frontier ceilings
    ceilings_raw = _load_json_quiet(archive_root / "project/frontier-ceilings.json")
    c_entries: list[tuple[str, dict[str, Any]]] = []
    if isinstance(ceilings_raw, dict):
        inner = ceilings_raw.get("entries", ceilings_raw.get("ceilings", ceilings_raw))
        if isinstance(inner, list):
            c_entries = [(str(x.get("person_id") or x.get("id") or ""), x) for x in inner if isinstance(x, dict)]
        elif isinstance(inner, dict):
            c_entries = [(str(k), v) for k, v in inner.items() if isinstance(v, dict)]
    elif isinstance(ceilings_raw, list):
        c_entries = [(str(x.get("person_id") or x.get("id") or ""), x) for x in ceilings_raw if isinstance(x, dict)]

    ceiling_pids: set[str] = set()
    for pid, entry in c_entries:
        if not pid:
            continue
        ceiling_pids.add(pid)
        p = people_map.get(pid, {})
        place_bits = [
            str(entry.get("reason") or ""),
            str(entry.get("reopen_when") or ""),
            str(entry.get("notes") or ""),
            str(p.get("birthPlace") or ""),
            str(p.get("deathPlace") or ""),
        ]
        person_date_bits: list[str] = [
            str(p.get("birthDate") or p.get("birthYear") or ""),
            str(p.get("deathDate") or p.get("deathYear") or ""),
        ]
        for ev in p.get("events") or []:
            if isinstance(ev, dict):
                place_bits.append(str(ev.get("place") or ""))
                person_date_bits.append(str(ev.get("date") or ""))
        blob = " ".join(place_bits)
        folded = _fold(blob)
        # Prefer actual person event years over prose citation years (e.g. modern journal dates)
        person_years = _extract_years(" ".join(person_date_bits))
        targets.append(
            ArchiveTarget(
                kind="ceiling",
                id=pid,
                label=str(p.get("name") or pid),
                status=str(entry.get("state") or entry.get("status") or "ceiling"),
                place_text=folded,
                full_text=folded,
                collection_ids=set(_FS_COLLECTION_ID_TEXT_RE.findall(blob)),
                years=person_years if person_years else _extract_years(blob),
            )
        )

    # 3. FamilySearch search-coverage entries (negative/partial/blocked sweeps)
    cov_raw = _load_json_quiet(archive_root / "project/search-coverage.json")
    cov_list = cov_raw.get("entries", []) if isinstance(cov_raw, dict) else (cov_raw if isinstance(cov_raw, list) else [])
    for e in cov_list:
        if not isinstance(e, dict):
            continue
        repo = _fold(str(e.get("repository") or ""))
        status = str(e.get("status") or "").strip().lower()
        if status == "exhausted_with_hits":
            continue
        blob = " ".join(
            str(e.get(k) or "")
            for k in ("repository", "locality", "series", "years", "archival_id", "scope", "notes")
        )
        cids = set(_FS_COLLECTION_ID_TEXT_RE.findall(blob))
        if not cids and "familysearch" not in repo:
            continue
        folded = _fold(blob)
        targets.append(
            ArchiveTarget(
                kind="coverage",
                id=str(e.get("id") or "cov"),
                label=f"{e.get('locality', '')} — {e.get('series', '')}".strip(" —")[:110],
                status=status or "logged",
                place_text=folded,
                full_text=folded,
                collection_ids=cids,
                years=_extract_years(str(e.get("years") or "") + " " + str(e.get("scope") or "")),
            )
        )

    # 4. Open deceased frontier leaves from family/tree.json (missing >=1 non-candidate parent)
    parent_counts: dict[str, int] = {}
    needs_proof_pids: set[str] = set()
    for rel in tree.get("relationships") or []:
        if not isinstance(rel, dict):
            continue
        rtype = str(rel.get("type") or "").lower()
        if rtype not in {"parent", "biological_parent", "adoptive_parent", "legal_parent", ""}:
            continue
        child = str(rel.get("child") or "")
        if not child:
            continue
        rstatus = str(rel.get("status") or "").lower()
        if rstatus in {"candidate", "disputed"}:
            needs_proof_pids.add(child)
        else:
            parent_counts[child] = parent_counts.get(child, 0) + 1

    for pid, p in people_map.items():
        if p.get("living") is True:
            continue
        if pid in ceiling_pids:
            continue
        if parent_counts.get(pid, 0) >= 2 and pid not in needs_proof_pids:
            continue
        # Only use place & date fields (NOT person name!) to prevent surname-to-country false hits
        place_parts: list[str] = [
            str(p.get("birthPlace") or ""),
            str(p.get("deathPlace") or ""),
        ]
        date_parts: list[str] = [
            str(p.get("birthDate") or p.get("birthYear") or ""),
            str(p.get("deathDate") or p.get("deathYear") or ""),
        ]
        for ev in p.get("events") or []:
            if isinstance(ev, dict):
                if ev.get("place"):
                    place_parts.append(str(ev["place"]))
                if ev.get("date"):
                    date_parts.append(str(ev["date"]))
        place_blob = _fold(" ".join(x for x in place_parts if x))
        if not place_blob:
            continue
        years = _extract_years(" ".join(date_parts))
        targets.append(
            ArchiveTarget(
                kind="frontier_leaf",
                id=pid,
                label=str(p.get("name") or pid),
                status="needs_proof" if pid in needs_proof_pids else "open_leaf",
                place_text=place_blob,
                full_text=place_blob,
                collection_ids=set(),
                years=years,
            )
        )

    return targets


def _terms_for(token: str) -> tuple[str, ...]:
    t = _fold(token)
    if not t:
        return ()
    return _REGION_SYNONYMS.get(t, (t,))


def _matches_target(coll: CollectionUpdate, target: ArchiveTarget) -> tuple[float, str] | None:
    """Return (score, reason) if collection matches target cleanly, else None."""
    # 1. Exact FamilySearch Collection ID hit (gold-standard match)
    if coll.collection_id and coll.collection_id in target.collection_ids:
        weight = {"task": 100.0, "ceiling": 95.0, "coverage": 80.0, "frontier_leaf": 75.0}.get(target.kind, 70.0)
        return weight, f"exact_collection_id:{coll.collection_id}"

    # 2. Geographic + Date-Range match
    if not coll.country and not coll.regions:
        return None

    ptxt = target.place_text
    if not ptxt:
        return None

    # Enforce homonym exclusions (e.g. Hampshire England vs Hampshire County Massachusetts,
    # even on an emigrant who has both Devon, England and Hampshire County, Massachusetts).
    for reg in coll.regions:
        excl = _HOMONYM_EXCLUSIONS.get((coll.country, reg))
        if excl and any(_word_match(bad, ptxt) for bad in excl):
            if reg == "hampshire":
                cleaned_h = re.sub(
                    r"\bnew hampshire\b|\bhampshire(?:\s+co(?:unty|\.)?)?,?\s*(?:massachusetts|ma|west virginia|wv)\b",
                    " ",
                    ptxt,
                )
                if not _word_match("hampshire", cleaned_h):
                    return None
            elif reg == "somerset":
                cleaned_s = re.sub(
                    r"\bsomerset(?:\s+co(?:unty|\.)?)?,?\s*(?:maine|me|new jersey|nj|pennsylvania|pa|maryland|md|massachusetts|ma|kentucky|ky|ohio|oh)\b",
                    " ",
                    ptxt,
                )
                if not _word_match("somerset", cleaned_s):
                    return None
            elif reg == "ontario":
                cleaned_o = re.sub(
                    r"\bontario(?:\s+co(?:unty|\.)?)?,?\s*(?:new york|ny|california|ca|oregon|or|indiana|in)\b",
                    " ",
                    ptxt,
                )
                if not _word_match("ontario", cleaned_o):
                    return None
            elif not (coll.country and _word_match(coll.country, ptxt)):
                return None
    if coll.country == "united states" and "virginia" in coll.regions:
        # Reject targets whose only "virginia" reference is "west virginia" or "virginia, minnesota"
        cleaned = re.sub(r"\bwest virginia\b|\bvirginia,\s*(?:minnesota|mn)\b", " ", ptxt)
        if not _word_match("virginia", cleaned):
            return None

    # Match region specificity
    matched_regions: list[str] = []
    for reg in coll.regions:
        if any(_word_match(alias, ptxt) for alias in _terms_for(reg)):
            matched_regions.append(reg)

    country_matched = bool(coll.country and any(_word_match(alias, ptxt) for alias in _terms_for(coll.country)))

    # If collection specifies subregions (e.g., "Italy, Foggia-Bovino" or "Scotland, Fife"),
    # require the most specific subregion to match (never match all of Italy on Foggia-Bovino!).
    if coll.regions:
        specific_reg = coll.regions[-1]
        specific_hit = specific_reg in matched_regions
        if not specific_hit:
            # Allow space variant for hyphenated regions ("seine-maritime" -> "seine maritime")
            # and split only on explicit conjunctions ("and" / "/"), never splitting hyphenated words
            # like "seine-maritime" into generic English tokens ("maritime").
            space_variant = specific_reg.replace("-", " ")
            if space_variant != specific_reg and _word_match(space_variant, ptxt):
                specific_hit = True
            else:
                conj_parts = [s.strip() for s in re.split(r"\s+and\s+|/", specific_reg) if len(s.strip()) >= 4]
                if len(conj_parts) > 1 and any(_word_match(tok, ptxt) for tok in conj_parts):
                    specific_hit = True
        if not specific_hit:
            return None
        # Require parent country match unless the specific region is a curated unambiguous historical
        # region in _REGION_SYNONYMS (prevents e.g. a foreign surname matching a province name
        # or US towns matching English counties).
        if coll.country and coll.country != "united states" and not country_matched:
            if (coll.country, specific_reg) in _HOMONYM_EXCLUSIONS:
                return None
            if specific_reg not in _REGION_SYNONYMS:
                # Allow distinctive multi-word regions or major world cities (e.g. "johannesburg")
                # only when another parent region also matched (e.g. "gauteng" or country).
                if len(matched_regions) < 2 and specific_reg != "johannesburg":
                    return None
    else:
        if not country_matched:
            return None

    # Date-range check: reject out-of-window targets so 1630 VA doesn't match 1853-1934 VA records
    ok_yr, yr_note = _years_overlap(coll.year_start, coll.year_end, target.years, margin=15)
    if not ok_yr:
        return None

    # Score by specificity + target priority
    kind_bonus = {"task": 28.0, "ceiling": 24.0, "coverage": 16.0, "frontier_leaf": 12.0}.get(target.kind, 10.0)
    if coll.regions:
        geo_score = 35.0 + min(15.0, 5.0 * len(matched_regions))
        geo_label = "region:" + "/".join(coll.regions)
    else:
        geo_score = 18.0 if not coll.is_broad_national else 10.0
        geo_label = f"country:{coll.country}"

    date_bonus = 6.0 if yr_note.startswith("years_overlap") else 0.0
    return geo_score + kind_bonus + date_bonus, f"{geo_label} ({yr_note})"


def match_collections_to_archive(
    collections: list[CollectionUpdate],
    targets: list[ArchiveTarget],
    *,
    min_score: float = 20.0,
) -> list[dict[str, Any]]:
    """Cross-reference collection updates against archive targets and rank by relevance."""
    matches: list[dict[str, Any]] = []
    for coll in collections:
        hits: list[dict[str, Any]] = []
        for t in targets:
            res = _matches_target(coll, t)
            if res is None:
                continue
            score, reason = res
            hits.append({
                "kind": t.kind,
                "id": t.id,
                "label": t.label,
                "status": t.status,
                "score": round(score, 1),
                "reason": reason,
            })
        if not hits:
            continue
        hits.sort(key=lambda h: (-h["score"], h["kind"], h["id"]))
        top_score = hits[0]["score"]
        # Mild breadth bonus capped so exact IDs & specific regions always outrank broad country dumps
        breadth_bonus = min(15.0, 1.5 * min(len(hits), 10))
        combined = round(top_score + breadth_bonus, 1)
        if combined < min_score:
            continue
        counts_by_kind: dict[str, int] = {}
        for h in hits:
            counts_by_kind[h["kind"]] = counts_by_kind.get(h["kind"], 0) + 1
        matches.append({
            "collection": asdict(coll),
            "score": combined,
            "top_match_score": top_score,
            "exact_id_match": any(h["reason"].startswith("exact_collection_id:") for h in hits),
            "counts": counts_by_kind,
            "total_hits": len(hits),
            "top_hits": hits[:8],
        })

    matches.sort(
        key=lambda m: (
            not m["exact_id_match"],
            -m["score"],
            -m["total_hits"],
            m["collection"]["title"],
        )
    )
    return matches


def _state_path(archive_root: Path) -> Path:
    return archive_root / LOCAL_STATE_REL / DEFAULT_STATE_FILENAME


def load_seen_state(archive_root: Path) -> dict[str, Any]:
    data = _load_json_quiet(_state_path(archive_root))
    return data if isinstance(data, dict) else {"schema_version": 1, "seen": {}}


def save_seen_state(
    archive_root: Path,
    collections: list[CollectionUpdate],
    *,
    posts_checked: list[dict[str, str]] | None = None,
) -> Path:
    path = _state_path(archive_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    state = load_seen_state(archive_root)
    seen = state.setdefault("seen", {})
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for c in collections:
        seen[c.stable_key()] = {
            "title": c.title,
            "collection_id": c.collection_id,
            "last_post_date": c.source_post_date,
            "last_seen_utc": now_iso,
        }
    state["updated_utc"] = now_iso
    if posts_checked:
        state["last_posts"] = posts_checked
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def filter_since_last(
    collections: list[CollectionUpdate],
    seen_state: dict[str, Any],
) -> list[CollectionUpdate]:
    """Keep only collections not seen before OR appearing in a newer update post date."""
    seen = seen_state.get("seen") or {}
    fresh: list[CollectionUpdate] = []
    for c in collections:
        prev = seen.get(c.stable_key())
        if not isinstance(prev, dict):
            fresh.append(c)
            continue
        prev_date = str(prev.get("last_post_date") or "")
        if c.source_post_date and c.source_post_date > prev_date:
            fresh.append(c)
    return fresh


def format_report_text(
    matches: list[dict[str, Any]],
    *,
    total_collections: int,
    total_targets: int,
    posts_meta: list[dict[str, str]],
    limit: int = 20,
    markdown: bool = False,
) -> str:
    lines: list[str] = []
    if markdown:
        lines.append("# Collection Updates vs Archive Targets")
        lines.append("")
    else:
        lines.append(f"Collection Updates Check ({total_collections} collections vs {total_targets} archive targets)")
    if posts_meta:
        for pm in posts_meta:
            prefix = "- " if markdown else "  Feed: "
            lines.append(f"{prefix}{pm.get('title', '')} ({pm.get('date', '')}) {pm.get('url', '')}".strip())
    lines.append("")
    if not matches:
        lines.append("No relevant collection updates matched this archive's open tasks, ceilings, or frontier leaves.")
        return "\n".join(lines)

    shown = matches[:limit] if limit > 0 else matches
    for idx, m in enumerate(shown, 1):
        c = m["collection"]
        cid_tag = f" [FS {c['collection_id']}]" if c.get("collection_id") else ""
        badge = "EXACT ID" if m["exact_id_match"] else f"score={m['score']}"
        counts_str = ", ".join(f"{k}={v}" for k, v in sorted(m["counts"].items()))
        if markdown:
            title_link = f"[{c['title']}]({c['url']})" if c.get("url") else c["title"]
            lines.append(f"### {idx}. {title_link}{cid_tag} (`{badge}`; {counts_str})")
        else:
            lines.append(f"{idx:>2}. {c['title']}{cid_tag}  [{badge}; {counts_str}]")
            if c.get("url"):
                lines.append(f"    URL: {c['url']}")
        for h in m["top_hits"][:4]:
            bullet = "  - " if markdown else "    - "
            lines.append(
                f"{bullet}[{h['kind']}:{h['status']}] `{h['id']}` — {h['label']} ({h['reason']})"
            )
        if m["total_hits"] > 4:
            lines.append(f"    ... +{m['total_hits'] - 4} more match(es)")
        lines.append("")
    if len(matches) > len(shown):
        lines.append(f"Showing top {len(shown)} of {len(matches)} matched collections (pass --limit 0 for all).")
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="genealogy check-updates",
        description="Cross-reference newly added/updated archive collections against open tasks, ceilings, and frontier leaves.",
    )
    parser.add_argument("--archive", default=None, help="Path to private archive root (defaults to auto-detected archive)")
    src_group = parser.add_mutually_exclusive_group()
    src_group.add_argument("--file", default=None, help="Local JSON, HTML, or plain-text file listing updated collections")
    src_group.add_argument("--url", default=None, help="Public URL of a collection-updates article or JSON feed")
    parser.add_argument("--posts", type=int, default=1, help="Number of recent roundup posts to fetch from default feed (default: 1)")
    parser.add_argument("--since-last", action="store_true", help="Only inspect collections new/updated since the last --save-state run")
    parser.add_argument("--save-state", action="store_true", help="Persist seen collections to .ledger/local/collection-updates-state.json")
    parser.add_argument("--min-score", type=float, default=20.0, help="Minimum relevance score to report (default: 20.0)")
    parser.add_argument("--limit", type=int, default=20, help="Maximum matched collections to display (0 for all; default: 20)")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output")
    parser.add_argument("--markdown", action="store_true", help="Emit Markdown output")
    args = parser.parse_args(argv)

    archive_root = resolve_archive_root(args.archive)
    posts_meta: list[dict[str, str]] = []
    try:
        if args.file:
            collections = load_collections_from_file(Path(args.file).expanduser().resolve())
        elif args.url:
            collections = fetch_collections_from_url(args.url)
        else:
            collections, posts_meta = fetch_collections_from_wp_api(posts=args.posts)
    except (OSError, HTTPError, URLError, json.JSONDecodeError, ValueError) as exc:
        sys.stderr.write(f"Error loading collection updates: {exc}\n")
        return 1

    all_fetched = list(collections)
    if args.since_last:
        seen_state = load_seen_state(archive_root)
        collections = filter_since_last(collections, seen_state)

    targets = load_archive_targets(archive_root)
    matches = match_collections_to_archive(collections, targets, min_score=args.min_score)

    state_file: Path | None = None
    if args.save_state:
        state_file = save_seen_state(archive_root, all_fetched, posts_checked=posts_meta)

    if args.json:
        payload = {
            "archive_root": str(archive_root),
            "posts": posts_meta,
            "total_collections_checked": len(collections),
            "total_collections_fetched": len(all_fetched),
            "total_targets": len(targets),
            "matched_collections": len(matches),
            "state_saved_to": str(state_file) if state_file else None,
            "matches": matches if args.limit == 0 else matches[: args.limit],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(
            format_report_text(
                matches,
                total_collections=len(collections),
                total_targets=len(targets),
                posts_meta=posts_meta,
                limit=args.limit,
                markdown=args.markdown,
            ),
            end="",
        )
        if state_file:
            print(f"Saved state to {state_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
