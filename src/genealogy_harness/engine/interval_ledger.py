"""Register Interval Algebra & Coverage Ledger (Harness v2 — Module A).

Replaces fuzzy text-string deduplication with exact mathematical interval
operations `(start, end)` across years and image/frame ranges.

Single source of truth for:
- Parsing `project/search-coverage.json`, `project/film-maps.json`, and
  `nexus-blackboard.jsonl` negative bands into canonical `(repo, volume_id,
  record_class)` interval sets.
- Exact interval union & subtraction (`subtract_intervals`) so overlapping
  sweeps never re-read already-covered `full_read` bands.
- Coverage hygiene auditing: distinguishing explicit person-linked `full_read`
  entries from unlinked keyword-guessed hits and `partial_band` fragments.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from genealogy_harness.config import resolve_archive_root as resolve_root

Interval = tuple[int, int]

# Canonical archival ID extractors (Archion book IDs, FamilySearch DGS/Film IDs,
# Ancestry collections, Matricula signatures, Internet Archive items, Arcinsys).
_ARCHION_RE = re.compile(r"\b(?:archion[-_\s:#]*|viewer/|book[-_\s#]*)(\d{5,7})\b", re.IGNORECASE)
_DGS_RE = re.compile(r"\b(?:dgs|gs|film|fhl)[-_\s:#]*0*(\d{6,10})\b", re.IGNORECASE)
_ANC_COLL_RE = re.compile(r"\b(?:anc(?:estry)?[-_\s:#]*|coll(?:ection)?\.?\s*#?)(\d{4,6})\b", re.IGNORECASE)
_MATRICULA_RE = re.compile(r"\b(kb\d{2,4}[-_]\d{1,3}(?:[-_][a-z0-9]+)?)\b", re.IGNORECASE)
_ARCINSYS_RE = re.compile(r"\b(arcinsys[-_\s:#]*\d{5,9})\b", re.IGNORECASE)
_IA_RE = re.compile(r"archive\.org/(?:details|download)/([a-z0-9._-]+)", re.IGNORECASE)

_YEAR_RANGE_4_RE = re.compile(
    r"\b(1[4-9]\d{2}|20[0-2]\d)\s*(?:[-–—/]|to|through|thru)\s*(?:(?:\d{1,2}\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z.]*\s+)?(1[4-9]\d{2}|20[0-2]\d)\b",
    re.IGNORECASE,
)
_YEAR_RANGE_2_RE = re.compile(
    r"\b(1[4-9]\d{2}|20[0-2]\d)\s*[-–—/]\s*(\d{2})(?![0-9]|\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|[a-z]{3,}))\b",
    re.IGNORECASE,
)
_SINGLE_YEAR_RE = re.compile(r"\b(1[4-9]\d{2}|20[0-2]\d)\b")
_FRAME_RANGE_RE = re.compile(
    r"\b(?:img|imgs|image|images|bild|bilder|frame|frames|f\.|fol\.?|p\.|pp\.?|pg=?)\s*#?\s*(\d{1,5})\s*(?:[-–—]|to|thru)\s*(\d{1,5})\b",
    re.IGNORECASE,
)

FULL_READ_STATUSES = {"exhausted_negative", "exhausted_with_hits", "positive", "complete"}
NEGATIVE_CLOSURE_STATUSES = {"exhausted_negative", "gap_confirmed", "access_blocked"}


def merge_intervals(intervals: list[Interval]) -> list[Interval]:
    """Return sorted, merged closed integer intervals `[(lo, hi), ...]` (adjacent `[a,b]` and `[b+1,c]` coalesce)."""
    cleaned: list[Interval] = []
    for lo, hi in intervals:
        a, b = int(lo), int(hi)
        if a > b:
            a, b = b, a
        cleaned.append((a, b))
    if not cleaned:
        return []
    cleaned.sort()
    merged: list[Interval] = [cleaned[0]]
    for a, b in cleaned[1:]:
        prev_a, prev_b = merged[-1]
        if a <= prev_b + 1:
            merged[-1] = (prev_a, max(prev_b, b))
        else:
            merged.append((a, b))
    return merged


def subtract_intervals(targets: list[Interval], covered: list[Interval]) -> list[Interval]:
    """Return exact uncovered closed integer intervals: `merge(targets) \\ merge(covered)`."""
    t_merged = merge_intervals(targets)
    c_merged = merge_intervals(covered)
    if not t_merged or not c_merged:
        return t_merged
    out: list[Interval] = []
    for ta, tb in t_merged:
        cur = ta
        for ca, cb in c_merged:
            if cb < cur:
                continue
            if ca > tb:
                break
            if ca > cur:
                out.append((cur, min(tb, ca - 1)))
            cur = max(cur, cb + 1)
            if cur > tb:
                break
        if cur <= tb:
            out.append((cur, tb))
    return out


def intervals_overlap(a: list[Interval], b: list[Interval]) -> list[Interval]:
    """Return exact intersection intervals between two interval lists."""
    ma = merge_intervals(a)
    mb = merge_intervals(b)
    i = j = 0
    hits: list[Interval] = []
    while i < len(ma) and j < len(mb):
        lo = max(ma[i][0], mb[j][0])
        hi = min(ma[i][1], mb[j][1])
        if lo <= hi:
            hits.append((lo, hi))
        if ma[i][1] < mb[j][1]:
            i += 1
        else:
            j += 1
    return hits


def parse_year_intervals(text: str) -> list[Interval]:
    """Extract normalized closed `(start_year, end_year)` intervals from free text or `years` fields."""
    if not text:
        return []
    # Normalize ISO timestamps/dates (YYYY-MM-DDTHH:MM:SS, YYYY-MM-DD, and bare YYYY-MM with 01-12 month)
    # to YYYY before range parsing so dates like '1823-11-24', '1823-11-24T00:00:00', or '1823-11'
    # are never misparsed by _YEAR_RANGE_2_RE as 1823-1911.
    s = re.sub(r"\b(\d{4})-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?\b", r"\1", str(text))
    # Only normalize YYYY-MM when the 2-digit month is strictly smaller than the last two digits of YYYY
    # (which can never be a valid same-century forward range) OR has leading zero '01'-'09'.
    s = re.sub(r"\b(\d{4})-(?:0[1-9]|1[0-2])\b(?!\s*[-–—/]\s*\d)", lambda m: m.group(1) if (m.group(0).split("-")[1].startswith("0") or int(m.group(0).split("-")[1]) < int(m.group(1)[2:])) else m.group(0), s)
    found: list[Interval] = []
    used_spans: list[tuple[int, int]] = []
    for m in _YEAR_RANGE_4_RE.finditer(s):
        y1, y2 = int(m.group(1)), int(m.group(2))
        if 1400 <= y1 <= 2030 and 1400 <= y2 <= 2030 and abs(y2 - y1) <= 400:
            found.append((min(y1, y2), max(y1, y2)))
            used_spans.append(m.span())
    for m in _YEAR_RANGE_2_RE.finditer(s):
        if any(not (m.end() <= a or m.start() >= b) for a, b in used_spans):
            continue
        y1 = int(m.group(1))
        century = (y1 // 100) * 100
        y2 = century + int(m.group(2))
        if y2 < y1:
            y2 += 100
        if 1400 <= y1 <= 2030 and 1400 <= y2 <= 2030 and (y2 - y1) <= 100:
            found.append((min(y1, y2), max(y1, y2)))
            used_spans.append(m.span())
    if not found:
        for m in _SINGLE_YEAR_RE.finditer(s):
            y = int(m.group(1))
            if 1400 <= y <= 2030:
                found.append((y, y))
    return merge_intervals(found)


def parse_frame_intervals(text: str) -> list[Interval]:
    """Extract normalized closed `(frame_start, frame_end)` intervals from scope/band text."""
    if not text:
        return []
    found: list[Interval] = []
    for m in _FRAME_RANGE_RE.finditer(str(text)):
        a, b = int(m.group(1)), int(m.group(2))
        if 1 <= a <= 50000 and 1 <= b <= 50000 and abs(b - a) <= 10000:
            found.append((min(a, b), max(a, b)))
    return merge_intervals(found)


def canonical_repo(raw_repo: str, text_hint: str = "") -> str:
    """Normalize heterogeneous repository strings into canonical portal/archive keys."""
    blob = f"{raw_repo or ''} {text_hint or ''}".lower()
    if "archion" in blob:
        return "archion.de"
    if "familysearch" in blob or re.search(r"\bdgs\s*\d{6,}", blob):
        return "familysearch.org"
    if "ancestry" in blob:
        return "ancestry.com"
    if "matricula" in blob:
        return "data.matricula-online.eu"
    if "newspapers.com" in blob:
        return "newspapers.com"
    if "eastview" in blob or "gpa.eastview" in blob:
        return "gpa.eastview.com"
    if "antenati" in blob:
        return "antenati.cultura.gov.it"
    if "archive.org" in blob or "internet archive" in blob:
        return "archive.org"
    if "arcinsys" in blob:
        return "arcinsys.niedersachsen.de"
    if "landesarchiv" in blob and "sachsen-anhalt" in blob:
        return "recherche.landesarchiv.sachsen-anhalt.de"
    if "hathitrust" in blob:
        return "hathitrust.org"
    if "novascotia" in blob or "nova scotia archives" in blob:
        return "archives.novascotia.ca"
    if "stadsarchief" in blob or "amsterdam" in blob:
        return "archief.amsterdam"
    slug = re.sub(r"[^a-z0-9]+", "_", (raw_repo or "unknown").strip().lower()).strip("_")
    return slug[:48] or "unknown"


def canonical_volume_id(raw_id: str = "", *, repo: str = "", series: str = "", scope: str = "", url: str = "") -> str:
    """Extract a stable volume/film identifier across heterogeneous citations."""
    blob = " ".join(str(x or "") for x in (raw_id, series, scope, url))
    c_repo = canonical_repo(repo, blob)
    if c_repo == "archion.de":
        m = _ARCHION_RE.search(blob)
        if m:
            return f"ARCHION-{m.group(1)}"
    m = _DGS_RE.search(blob)
    if m:
        return f"DGS-{m.group(1).zfill(9)}"
    m = _MATRICULA_RE.search(blob)
    if m:
        return f"MAT-{m.group(1).upper()}"
    m = _ARCINSYS_RE.search(blob)
    if m:
        return re.sub(r"[\s:#]+", "-", m.group(1).upper())
    m = _IA_RE.search(blob)
    if m:
        return f"IA-{m.group(1)}"
    if c_repo == "ancestry.com":
        m = _ANC_COLL_RE.search(blob)
        if m:
            return f"ANC-{m.group(1)}"
    # Descriptive fallback keys use a colon to distinguish them from stable IDs.
    base = (raw_id or series or "").strip().lower()
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")
    return f"{c_repo}:{base[:56]}" if base else f"{c_repo}:unscoped"


_CLASS_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("baptism_birth", re.compile(r"\b(?:tauf\w*|bapt\w*|birth\w*|nati|nacim\w*|christen\w*|geburt\w*)\b", re.IGNORECASE)),
    ("marriage", re.compile(r"\b(?:trau\w*|heirat\w*|marr\w*|matrimon\w*|kopul\w*|copul\w*|bann\w*|ehe(?:buch|register|vertrag|verträge|vertraege|schliess\w*|schließ\w*)?)\b", re.IGNORECASE)),
    ("death_burial", re.compile(r"\b(?:bestatt\w*|begräb\w*|begrab\w*|beerdig\w*|sterb\w*|burial\w*|death\w*|mort(?:e|i|is|es|s|os|o|a|uu?s|uary|ality|uorum)?\b|defunt\w*|tote\w*|tod(?:es)?\w*)\b", re.IGNORECASE)),
    ("probate", re.compile(r"\b(?:probate\w*|wills?|estate\w*|orphan\w*|nachlass\w*|testament\w*)\b", re.IGNORECASE)),
    ("land_deed", re.compile(r"\b(?:deeds?|land\s+(?:record|grant|book|roll|deed)|patent\w*|cadastr\w*|grundbuch\w*|erbenzins\w*)\b", re.IGNORECASE)),
    ("census_tax_confirm", re.compile(r"\b(?:census\w*|padr[oó]n\w*|steuer\w*|tax(?:es|\s+roll|\s+list)?|muster\w*|konfirm\w*|confirm\w*)\b", re.IGNORECASE)),
    ("index", re.compile(r"\b(?:index\w*|alphabetisch\w*\s+verzeichnis\w*|verzeichnis\w*)\b", re.IGNORECASE)),
]
_EXPLICIT_MIXED_RE = re.compile(
    r"\b(?:kirchenbuch|kirchenbücher|familienregister|familienbuch|ortssippenbuch|ofb|vital\s+records?|bmd|parish\s+registers?|mis[cz]ell\w*)\b",
    re.IGNORECASE,
)


def canonical_record_classes(series: str = "", scope: str = "") -> set[str]:
    """Return ALL matched genealogical event classes using word boundaries; fallback is 'unclassified'."""
    blob = f"{series or ''} {scope or ''}"
    matched: set[str] = set()
    for cls_name, pat in _CLASS_PATTERNS:
        if pat.search(blob):
            matched.add(cls_name)
    vital_hits = matched & {"baptism_birth", "marriage", "death_burial"}
    if len(vital_hits) >= 2:
        matched.add("mixed")
    elif not matched and _EXPLICIT_MIXED_RE.search(blob):
        matched.add("mixed")
    if not matched:
        matched.add("unclassified")
    return matched


def canonical_record_class(series: str = "", scope: str = "") -> str:
    """Classify record series into a primary coarse genealogical event class."""
    classes = canonical_record_classes(series, scope)
    if "mixed" in classes:
        return "mixed"
    for pref in ("baptism_birth", "marriage", "death_burial", "probate", "land_deed", "census_tax_confirm", "index"):
        if pref in classes:
            return pref
    return "unclassified"


@dataclass
class VolumeRecord:
    volume_id: str
    repo: str
    record_class: str
    localities: set[str] = field(default_factory=set)
    full_read_years: list[Interval] = field(default_factory=list)
    gap_confirmed_years: list[Interval] = field(default_factory=list)
    partial_years: list[Interval] = field(default_factory=list)
    full_read_frames: list[Interval] = field(default_factory=list)
    partial_frames: list[Interval] = field(default_factory=list)
    explicit_people: set[str] = field(default_factory=set)
    coverage_ids: list[str] = field(default_factory=list)
    full_read_count: int = 0
    partial_count: int = 0
    gap_confirmed: bool = False
    access_blocked: bool = False

    def finalize(self) -> None:
        self.full_read_years = merge_intervals(self.full_read_years)
        self.gap_confirmed_years = merge_intervals(self.gap_confirmed_years)
        self.partial_years = merge_intervals(self.partial_years)
        self.full_read_frames = merge_intervals(self.full_read_frames)
        self.partial_frames = merge_intervals(self.partial_frames)

    def remaining_years(self, target_start: int, target_end: int, *, include_gaps: bool = True) -> list[Interval]:
        covered = list(self.full_read_years)
        if include_gaps:
            covered.extend(self.gap_confirmed_years)
        return subtract_intervals([(target_start, target_end)], covered)

    def remaining_frames(self, frame_start: int, frame_end: int) -> list[Interval]:
        return subtract_intervals([(frame_start, frame_end)], self.full_read_frames)

    def to_dict(self) -> dict[str, Any]:
        return {
            "volume_id": self.volume_id,
            "repo": self.repo,
            "record_class": self.record_class,
            "localities": sorted(self.localities),
            "full_read_years": [list(iv) for iv in self.full_read_years],
            "gap_confirmed_years": [list(iv) for iv in self.gap_confirmed_years],
            "partial_years": [list(iv) for iv in self.partial_years],
            "full_read_frames": [list(iv) for iv in self.full_read_frames],
            "partial_frames": [list(iv) for iv in self.partial_frames],
            "explicit_people_count": len(self.explicit_people),
            "coverage_rows": len(self.coverage_ids),
            "full_read_count": self.full_read_count,
            "partial_count": self.partial_count,
            "gap_confirmed": self.gap_confirmed,
            "access_blocked": self.access_blocked,
        }


@dataclass
class PersonCoverageSummary:
    person_id: str
    explicit_total: int = 0
    explicit_full_read_negatives: int = 0
    explicit_gap_or_wall: int = 0
    explicit_gap_confirmed: int = 0
    explicit_partial: int = 0
    coverage_ids: list[str] = field(default_factory=list)
    full_read_neg_ids: list[str] = field(default_factory=list)
    volumes_full_read: set[str] = field(default_factory=set)
    repos_full_read: set[str] = field(default_factory=set)
    full_read_record_classes: set[str] = field(default_factory=set)
    volumes_partial: set[str] = field(default_factory=set)


@dataclass
class IntervalLedger:
    volumes: dict[tuple[str, str], VolumeRecord] = field(default_factory=dict)  # (volume_id, record_class)
    by_volume: dict[str, list[VolumeRecord]] = field(default_factory=lambda: defaultdict(list))
    by_person: dict[str, PersonCoverageSummary] = field(default_factory=dict)
    film_catalog: dict[str, dict[str, Any]] = field(default_factory=dict)
    stats: dict[str, int] = field(default_factory=dict)

    def remaining_years(
        self,
        volume_id: str,
        target_start: int,
        target_end: int,
        record_class: str | None = None,
        *,
        include_gaps: bool = True,
    ) -> list[Interval]:
        covered: list[Interval] = []
        for vr in self.by_volume.get(volume_id, []):
            if record_class and vr.record_class not in {record_class, "mixed"}:
                continue
            covered.extend(vr.full_read_years)
            if include_gaps:
                covered.extend(vr.gap_confirmed_years)
        return subtract_intervals([(target_start, target_end)], covered)

    def remaining_frames(
        self,
        volume_id: str,
        frame_start: int,
        frame_end: int,
        record_class: str | None = None,
    ) -> list[Interval]:
        covered: list[Interval] = []
        for vr in self.by_volume.get(volume_id, []):
            if record_class and vr.record_class not in {record_class, "mixed"}:
                continue
            covered.extend(vr.full_read_frames)
        return subtract_intervals([(frame_start, frame_end)], covered)


def build_interval_ledger(root: Path | None = None, *, include_blackboard: bool = True) -> IntervalLedger:
    """Compile the complete Register Interval Ledger from repo coverage, film maps, and blackboard."""
    root_path = Path(root) if root else resolve_root()
    ledger = IntervalLedger()

    # 1. Load film-maps.json catalog metadata
    fm_path = root_path / "project/film-maps.json"
    if fm_path.is_file():
        try:
            fm_data = json.loads(fm_path.read_text(encoding="utf-8"))
            for film in fm_data.get("films") or []:
                if not isinstance(film, dict):
                    continue
                vid = canonical_volume_id(
                    str(film.get("id") or film.get("film_id") or film.get("dgs") or ""),
                    repo=str(film.get("repository") or film.get("portal") or ""),
                    series=str(film.get("title") or film.get("series") or ""),
                    url=str(film.get("url") or ""),
                )
                ledger.film_catalog[vid] = film
        except (OSError, ValueError):
            pass

    # 2. Load search-coverage.json
    cov_path = root_path / "project/search-coverage.json"
    entries: list[dict[str, Any]] = []
    if cov_path.is_file():
        try:
            raw = json.loads(cov_path.read_text(encoding="utf-8"))
            entries = raw.get("entries") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        except (OSError, ValueError):
            entries = []

    total_rows = 0
    rows_with_person = 0
    rows_full_read = 0
    rows_partial = 0
    rows_unscoped_volume = 0

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        total_rows += 1
        cid = str(entry.get("id") or f"row-{total_rows}")
        repo_raw = str(entry.get("repository") or entry.get("portal") or "")
        series = str(entry.get("series") or "")
        scope = str(entry.get("scope") or "")
        years_str = str(entry.get("years") or "")
        loc = str(entry.get("locality") or "").strip()
        url = str(entry.get("url") or "")
        status = str(entry.get("status") or "").strip().lower()
        ev_lvl = str(entry.get("evidence_level") or "").strip().lower()

        repo = canonical_repo(repo_raw, f"{series} {scope} {url}")
        vid = canonical_volume_id(
            str(entry.get("volume_id") or entry.get("archival_id") or ""),
            repo=repo_raw,
            series=series,
            scope=scope,
            url=url,
        )
        has_stable_volume = ":" not in vid
        if vid.endswith(":unscoped"):
            rows_unscoped_volume += 1
        rclasses = canonical_record_classes(series, scope)
        rclass = canonical_record_class(series, scope)
        # Years field is authoritative — never merge it with the catalog span in `series`,
        # which otherwise credits a 2-year read with a 63-year volume title span.
        yr_ivs = parse_year_intervals(years_str)
        if not yr_ivs:
            yr_ivs = parse_year_intervals(series)
        if not yr_ivs:
            yr_ivs = parse_year_intervals(scope)
        fr_ivs = parse_frame_intervals(f"{series} {scope}")

        # Record volume intervals under each matched vital/specific class (or primary class)
        vol_classes = sorted(rclasses - {"mixed"}) if (rclasses - {"mixed"}) else [rclass]
        if "mixed" in rclasses and not (rclasses & {"baptism_birth", "marriage", "death_burial"}):
            vol_classes = ["mixed"]

        is_full_read = ev_lvl == "full_read" and status in FULL_READ_STATUSES
        is_gap_confirmed = status == "gap_confirmed" and (not ev_lvl or ev_lvl == "full_read")
        if is_full_read:
            rows_full_read += 1
        elif status == "partial_band":
            rows_partial += 1

        target_vrs: list[VolumeRecord] = []
        for vc in vol_classes:
            key = (vid, vc)
            vr = ledger.volumes.get(key)
            if vr is None:
                vr = VolumeRecord(volume_id=vid, repo=repo, record_class=vc)
                ledger.volumes[key] = vr
            if loc:
                vr.localities.add(loc)
            vr.coverage_ids.append(cid)
            if is_full_read:
                vr.full_read_count += 1
                vr.full_read_years.extend(yr_ivs)
                vr.full_read_frames.extend(fr_ivs)
            elif is_gap_confirmed:
                vr.gap_confirmed = True
                vr.gap_confirmed_years.extend(yr_ivs)
            else:
                vr.partial_count += 1
                vr.partial_years.extend(yr_ivs)
                vr.partial_frames.extend(fr_ivs)
            if status == "gap_confirmed":
                vr.gap_confirmed = True
            if status == "access_blocked":
                vr.access_blocked = True
            target_vrs.append(vr)

        # Explicit person linkage
        pids = [str(p).strip() for p in (entry.get("people") or entry.get("person_ids") or []) if p]
        if entry.get("person_id"):
            pids.append(str(entry["person_id"]).strip())
        pids = list(dict.fromkeys(p for p in pids if p))
        if pids:
            rows_with_person += 1
            for pid in pids:
                for vr in target_vrs:
                    vr.explicit_people.add(pid)
                ps = ledger.by_person.get(pid)
                if ps is None:
                    ps = PersonCoverageSummary(person_id=pid)
                    ledger.by_person[pid] = ps
                ps.explicit_total += 1
                ps.coverage_ids.append(cid)
                if status == "partial_band":
                    ps.explicit_partial += 1
                    if has_stable_volume:
                        ps.volumes_partial.add(vid)
                if ev_lvl == "full_read" and status in NEGATIVE_CLOSURE_STATUSES:
                    ps.explicit_full_read_negatives += 1
                    ps.full_read_neg_ids.append(cid)
                    ps.repos_full_read.add(repo)
                    if has_stable_volume:
                        ps.volumes_full_read.add(vid)
                        if status != "access_blocked":
                            ps.full_read_record_classes.update(rclasses)
                    if status in {"gap_confirmed", "access_blocked"}:
                        ps.explicit_gap_or_wall += 1
                    if status == "gap_confirmed":
                        ps.explicit_gap_confirmed += 1

    # 3. Also fold in blackboard negative bands (read-only)
    if include_blackboard:
        try:
            from genealogy_harness.engine import blackboard as bb

            bb_state = bb.load_state(root_path, readonly=True)
            for nb in bb_state.negative_bands.values():
                arch_id = str(nb.get("archival_id") or "")
                band = str(nb.get("band") or "")
                scope = str(nb.get("scope") or "")
                if not arch_id:
                    continue
                repo = canonical_repo(arch_id, scope)
                vid = canonical_volume_id(arch_id, repo=repo, scope=scope)
                rclasses = canonical_record_classes(arch_id, f"{band} {scope}")
                vol_classes = sorted(rclasses - {"mixed"}) if (rclasses - {"mixed"}) else [canonical_record_class(arch_id, f"{band} {scope}")]
                nb_yrs = parse_year_intervals(band) or parse_year_intervals(scope)
                nb_frs = parse_frame_intervals(band) or parse_frame_intervals(scope)
                nb_ev_lvl = str(nb.get("evidence_level") or "").strip().lower()
                for vc in vol_classes:
                    key = (vid, vc)
                    vr = ledger.volumes.get(key)
                    if vr is None:
                        vr = VolumeRecord(volume_id=vid, repo=repo, record_class=vc)
                        ledger.volumes[key] = vr
                    # Only validated full_read negative broadcasts count as durable full_read coverage;
                    # informal index/unqualified coordination broadcasts remain partial hints.
                    if nb_ev_lvl == "full_read":
                        vr.full_read_years.extend(nb_yrs)
                        vr.full_read_frames.extend(nb_frs)
                    else:
                        vr.partial_years.extend(nb_yrs)
                        vr.partial_frames.extend(nb_frs)
        except Exception:
            pass

    for vr in ledger.volumes.values():
        vr.finalize()
        ledger.by_volume[vr.volume_id].append(vr)

    ledger.stats = {
        "total_coverage_rows": total_rows,
        "rows_with_explicit_person": rows_with_person,
        "rows_missing_person": total_rows - rows_with_person,
        "rows_full_read": rows_full_read,
        "rows_partial_band": rows_partial,
        "rows_unscoped_volume": rows_unscoped_volume,
        "distinct_volume_series": len(ledger.volumes),
        "distinct_volumes": len(ledger.by_volume),
        "distinct_explicit_people": len(ledger.by_person),
        "film_catalog_entries": len(ledger.film_catalog),
    }
    return ledger


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Register Interval Algebra & Coverage Ledger (Harness v2)")
    ap.add_argument("--root", default="", help="Override archive root path")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_stat = sub.add_parser("status", help="Show interval ledger summary and coverage hygiene metrics")
    p_stat.add_argument("--json", action="store_true")

    p_chk = sub.add_parser("check", help="Compute exact remaining unread intervals for a volume")
    p_chk.add_argument("--volume", required=True, help="Volume/film identifier (e.g., ARCHION-900001 or 900001)")
    p_chk.add_argument("--years", default="", help="Target year interval, e.g. 1700-1750")
    p_chk.add_argument("--frames", default="", help="Target frame interval, e.g. 1-200")
    p_chk.add_argument("--record-class", default="", help="Optional record class filter")
    p_chk.add_argument("--json", action="store_true")

    p_top = sub.add_parser("top-volumes", help="List most-repeated/busiest volumes in the ledger")
    p_top.add_argument("--repo", default="", help="Filter by canonical repo (e.g., archion.de)")
    p_top.add_argument("--limit", type=int, default=25)
    p_top.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    root = Path(args.root) if args.root else resolve_root()
    ledger = build_interval_ledger(root)

    if args.cmd == "status":
        if args.json:
            print(json.dumps(ledger.stats, indent=2))
        else:
            st = ledger.stats
            tot = max(1, st["total_coverage_rows"])
            print(f"Register Interval Ledger ({root}):")
            print(f"  Coverage rows      : {st['total_coverage_rows']:,} ({st['rows_full_read']:,} full_read, {st['rows_partial_band']:,} partial_band)")
            print(f"  Explicit person IDs: {st['rows_with_explicit_person']:,} ({100.0*st['rows_with_explicit_person']/tot:.1f}%) | missing: {st['rows_missing_person']:,}")
            print(f"  Canonical volumes  : {st['distinct_volumes']:,} ({st['distinct_volume_series']:,} volume×class buckets; {st['film_catalog_entries']} film-maps)")
            print(f"  Tracked people     : {st['distinct_explicit_people']:,}")
        return 0

    if args.cmd == "check":
        vid = canonical_volume_id(args.volume)
        if vid not in ledger.by_volume and args.volume in ledger.by_volume:
            vid = args.volume
        rclass = args.record_class or None
        vrs = ledger.by_volume.get(vid, [])
        out: dict[str, Any] = {
            "volume_id": vid,
            "found": bool(vrs),
            "series": [v.to_dict() for v in vrs],
        }
        if args.years:
            y_ivs = parse_year_intervals(args.years)
            if y_ivs:
                rem = []
                for a, b in y_ivs:
                    rem.extend(ledger.remaining_years(vid, a, b, record_class=rclass))
                out["target_years"] = [list(x) for x in y_ivs]
                out["remaining_years"] = [list(x) for x in merge_intervals(rem)]
        if args.frames:
            f_ivs = parse_frame_intervals(f"imgs {args.frames}")
            if f_ivs:
                rem_f = []
                for a, b in f_ivs:
                    rem_f.extend(ledger.remaining_frames(vid, a, b, record_class=rclass))
                out["target_frames"] = [list(x) for x in f_ivs]
                out["remaining_frames"] = [list(x) for x in merge_intervals(rem_f)]
        if args.json:
            print(json.dumps(out, indent=2))
        else:
            print(f"Volume: {vid} (found={out['found']}, buckets={len(vrs)})")
            for v in vrs:
                print(f"  [{v.record_class}] full_read_years={v.full_read_years} partial_years={v.partial_years} rows={len(v.coverage_ids)}")
            if "remaining_years" in out:
                print(f"  Remaining unread years : {out['remaining_years']}")
            if "remaining_frames" in out:
                print(f"  Remaining unread frames: {out['remaining_frames']}")
        return 0

    if args.cmd == "top-volumes":
        rows = list(ledger.volumes.values())
        if args.repo:
            rows = [r for r in rows if r.repo == args.repo]
        rows.sort(key=lambda r: (-len(r.coverage_ids), -len(r.explicit_people), r.volume_id))
        top = rows[: args.limit]
        if args.json:
            print(json.dumps([r.to_dict() for r in top], indent=2))
        else:
            print(f"Top {len(top)} volumes (repo={args.repo or 'all'}):")
            for r in top:
                print(
                    f"  {len(r.coverage_ids):4d} rows | {len(r.explicit_people):3d} ppl | {r.repo:26s} | "
                    f"{r.volume_id:28s} | {r.record_class:13s} | full_yrs={r.full_read_years[:3]}"
                )
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
