"""Owner-local event and field ledger for saved scans and register transcriptions."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import unicodedata
from typing import Iterable, Iterator, Literal, Mapping, Sequence, TypedDict
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DEFAULT_DB = Path(".cache/event_ledger.db")
SCAN_ROOTS = ("documents", "research/contributions")
SCAN_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".jp2", ".j2k", ".pdf",
    ".bmp", ".gif", ".djvu", ".heic", ".avif",
})
EventType = Literal["birth", "baptism", "marriage", "death", "burial", "probate", "census", "other"]
ExtractionMethod = Literal["structured_parse", "report_extract", "ocr_vision", "manual"]
SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS volumes (
    volume_id TEXT NOT NULL PRIMARY KEY, repo TEXT, title TEXT, locality TEXT,
    year_start INTEGER, year_end INTEGER, source_url TEXT, ingested_utc TEXT,
    status TEXT, entry_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT NOT NULL PRIMARY KEY, volume_id TEXT NOT NULL REFERENCES volumes,
    page_ref TEXT, event_type TEXT NOT NULL CHECK (event_type IN
        ('birth','baptism','marriage','death','burial','probate','census','other')),
    surname TEXT NOT NULL, surname_norm TEXT NOT NULL, given_name TEXT,
    year INTEGER, date_raw TEXT, locality TEXT, father TEXT, mother TEXT, spouse TEXT,
    witnesses_json TEXT, raw_text TEXT,
    extraction_method TEXT NOT NULL CHECK (extraction_method IN
        ('structured_parse','report_extract','ocr_vision','manual')),
    confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1)
);
CREATE INDEX IF NOT EXISTS events_volume_year ON events(volume_id, year);
CREATE INDEX IF NOT EXISTS events_surname_year ON events(surname_norm, year);
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
    surname, surname_norm, given_name, locality, father, mother, spouse, raw_text,
    content='events', content_rowid='rowid', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS events_insert AFTER INSERT ON events BEGIN
    INSERT INTO events_fts(rowid, surname, surname_norm, given_name, locality, father, mother, spouse, raw_text)
    VALUES (new.rowid, new.surname, new.surname_norm, new.given_name, new.locality,
            new.father, new.mother, new.spouse, new.raw_text);
END;
CREATE TRIGGER IF NOT EXISTS events_delete AFTER DELETE ON events BEGIN
    INSERT INTO events_fts(events_fts, rowid, surname, surname_norm, given_name, locality, father, mother, spouse, raw_text)
    VALUES ('delete', old.rowid, old.surname, old.surname_norm, old.given_name, old.locality,
            old.father, old.mother, old.spouse, old.raw_text);
END;
CREATE TRIGGER IF NOT EXISTS events_update AFTER UPDATE ON events BEGIN
    INSERT INTO events_fts(events_fts, rowid, surname, surname_norm, given_name, locality, father, mother, spouse, raw_text)
    VALUES ('delete', old.rowid, old.surname, old.surname_norm, old.given_name, old.locality,
            old.father, old.mother, old.spouse, old.raw_text);
    INSERT INTO events_fts(rowid, surname, surname_norm, given_name, locality, father, mother, spouse, raw_text)
    VALUES (new.rowid, new.surname, new.surname_norm, new.given_name, new.locality,
            new.father, new.mother, new.spouse, new.raw_text);
END;
CREATE TABLE IF NOT EXISTS scan_index (
    scan_id TEXT NOT NULL PRIMARY KEY, rel_path TEXT NOT NULL UNIQUE, sha256 TEXT NOT NULL,
    ext TEXT, size_bytes INTEGER, locality TEXT, volume_hint TEXT, run_id TEXT,
    ocr_status TEXT NOT NULL DEFAULT 'unindexed' CHECK (ocr_status IN ('unindexed','vision_ocr','transcribed')),
    indexed_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scan_file_state (
    scan_id TEXT NOT NULL PRIMARY KEY REFERENCES scan_index ON DELETE CASCADE,
    mtime_ns INTEGER NOT NULL, ctime_ns INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS field_readings (
    reading_id TEXT NOT NULL PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events ON DELETE CASCADE,
    scan_path TEXT NOT NULL, field_name TEXT NOT NULL, literal_value TEXT NOT NULL,
    normalized_value TEXT, reader_provider TEXT NOT NULL,
    verified_flag INTEGER NOT NULL CHECK (verified_flag IN (0, 1)), recorded_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS readings_event_field ON field_readings(event_id, field_name, verified_flag);
PRAGMA user_version=1;
COMMIT;
"""

YEAR_RE = re.compile(r"(?<!\d)([12]\d{3})(?!\d)")
EVENT_LABELS: dict[str, EventType] = {
    "b": "birth", "born": "birth", "birth": "birth",
    "bap": "baptism", "bapt": "baptism", "baptized": "baptism", "baptism": "baptism",
    "m": "marriage", "mar": "marriage", "married": "marriage", "marriage": "marriage",
    "d": "death", "died": "death", "death": "death",
    "bur": "burial", "buried": "burial", "burial": "burial",
    "probate": "probate", "census": "census", "other": "other",
}
LABEL = "|".join(sorted(EVENT_LABELS, key=len, reverse=True))
SECTION_RE = re.compile(r"^(?:" + LABEL + r")s?(?:\s*\[?(?:p(?:age)?\.?\s*)?\d+\]?)?$", re.I)
PAGE_RE = re.compile(r"\b(?:pp?\.|pages?|vol(?:ume)?\.|leaf|entry|act(?: no\.)?)\s*([\w]+(?:[–-]\d+)?)", re.I)
PAGE_LINE_RE = re.compile(r"^\[?(?:p(?:age)?\.?\s*)?(\d{1,5})\]?$", re.I)
VR_SECTION_RE = re.compile(r"(?:[\w.'’ -]+ )?(BIRTHS|MARRIAGES|DEATHS)", re.I)
VR_HEADER_WORDS_RE = re.compile(r"\b(?:BIRTHS|MARRIAGES|DEATHS|RECORDS|MASSACHUSETTS|TO THE YEAR|VITAL)\b")
COUNTY_RE = re.compile(r"\s+\b(?:Co\.?|County)$", re.I)
NAME = r"[^\W\d_][^\d,|:;]*"
PARENT_RE = re.compile(r"^(?:\d+(?:st|nd|rd|th)\s+)?(?:s\.|d\.|dau\.|son|daughter|child|ch\.|of)\s+(?:of\s+|to\s+)?(.+)$", re.I)
SPOUSE_RE = re.compile(r"^(?:and|m\.|married|w\.|husb\.|wife|husband)\s+(?:of\s+)?(.+)$", re.I)
BARBOUR_REF_RE = re.compile(r"(?:,\s*|\s{2,})\[?(\d+\s*:\s*\d+)\]?\.?$")
VR_LIST_PREFIX_RE = re.compile(r"^(?:\[?\d{1,3}\s*[-:]\s*\d{1,4}\]?|\d{1,2}\s+\d{1,4})\s+")
VR_LIST_DITTO_RE = re.compile(r"^(?:[\"“”']{1,2}|u)\s+(.+)$")
CT_NARRATIVE_RE = re.compile(
    r"^(?:\[\d+\]\s*)?(?:(?P<year1>[12]\d{3})\s+)?(?P<child>[A-Z][A-Za-z.'’-]+(?:\s+[A-Z][A-Za-z.'’-]+){1,2})\s+"
    r"(?:(?:was\s+)?(?:born|baptized)\s+)?(?P<rel>son|daughter|dau\.?|child)\s+(?:of|to)\s+"
    r"(?P<parents>.+?)(?:\s+his\s+wife|\s+their\s+wife)?\s+"
    r"(?:was\s+)?(?P<ev>born|baptized|bapt\.?|died|buried)\b(?P<date_rest>.*)$",
    re.I,
)
MONTH = r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
DATE_START = rf"(?:\d{{1,2}}\s+(?:{MONTH})\b|(?:{MONTH})\b|\d{{1,2}}[-/.]\d{{1,2}}[-/.]|\[?\d{{4}}\b)"
BARBOUR_RE = re.compile(rf"\b(?:(?:b|d|m|bap|bapt|bur)\.|born|died|married|baptized|buried)\s*(?={DATE_START})", re.I)
DATE_TAIL_RE = re.compile(rf"(?:,\s*|^)(?={DATE_START})(.+)$", re.I)
VR_LIST_MARR_RE = re.compile(
    rf"^(?P<given>{NAME}),\s*(?:of\s+(?P<father>[^,;]+?),\s*)?(?:and|&)\s+(?P<spouse>[^;]+?)(?:;\s*|\s+)m\.\s*(?:by\s+[^,]+,\s*)?(?P<date>(?:{MONTH})\.?.*?\d{{4}})",
    re.I,
)
SOURCE_ID_RE = re.compile(r"\b(?:S\d{3,}|SRC-[\w-]+)\b")


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _key(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def _ascii(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def normalize_surname(text: str) -> str:
    """Fold case, accents, punctuation and spaces without choosing a canonical spelling."""
    return "".join(c for c in _ascii(text) if c.isalnum())


def _event_type(label: str) -> EventType | None:
    label = label.lower().strip().rstrip(".")
    return EVENT_LABELS.get(label) or EVENT_LABELS.get(label.removesuffix("s"))


MIN_VALID_YEAR = 1500
MAX_VALID_YEAR = 2026


def _year(text: str) -> int | None:
    """Return the first 4-digit year ONLY when it falls in [1500, 2026]; reject implausible values cleanly."""
    match = YEAR_RE.search(text)
    if not match:
        return None
    val = int(match[1])
    if not (MIN_VALID_YEAR <= val <= MAX_VALID_YEAR):
        return None
    return val


def _json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open or initialize the ledger. The caller owns the connection."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
            conn.executescript(SCHEMA)
    except BaseException:
        conn.close()
        raise
    return conn


@dataclass(frozen=True)
class Event:
    event_id: str
    volume_id: str
    page_ref: str
    event_type: EventType
    surname: str
    surname_norm: str
    given_name: str
    year: int | None
    date_raw: str
    locality: str
    father: str = ""
    mother: str = ""
    spouse: str = ""
    witnesses_json: str = "[]"
    raw_text: str = ""
    extraction_method: ExtractionMethod = "structured_parse"
    confidence: float = 0.8


@dataclass(frozen=True)
class FieldReading:
    reading_id: str
    event_id: str
    scan_path: str
    field_name: str
    literal_value: str
    normalized_value: str | None
    reader_provider: str
    verified_flag: bool
    recorded_utc: str


@dataclass(frozen=True)
class FrontierLeaf:
    person_id: str
    name: str
    localities: tuple[str, ...]
    est_birth_year: int | None
    score: float = 0.0
    ceiling_state: str = "online_open"
    surname: str = ""
    generation: int | None = None


class Match(TypedDict):
    person_id: str
    name: str
    event: dict
    score: float
    surname_match: str
    label: Literal["lead_only"]


def record_field_reading(
    conn: sqlite3.Connection, *, event_id: str, scan_path: str, field_name: str,
    literal_value: str, normalized_value: str | None = None, reader_provider: str,
    verified_flag: bool = False,
) -> FieldReading:
    """Record a reading idempotently. Commit with the caller's transaction."""
    reading_id = _key(event_id, scan_path, field_name, literal_value, normalized_value,
                      reader_provider, verified_flag)
    conn.execute(
        "INSERT OR IGNORE INTO field_readings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (reading_id, event_id, scan_path, field_name, literal_value, normalized_value,
         reader_provider, int(verified_flag), _utc()),
    )
    row = conn.execute("SELECT * FROM field_readings WHERE reading_id = ?", (reading_id,)).fetchone()
    return _field_reading(row)


def _field_reading(row: sqlite3.Row) -> FieldReading:
    values = dict(row)
    values["verified_flag"] = bool(values["verified_flag"])
    return FieldReading(**values)


def get_field_readings(
    conn: sqlite3.Connection, event_id: str, field_name: str, *, verified_only: bool = False,
) -> list[FieldReading]:
    rows = conn.execute(
        "SELECT * FROM field_readings WHERE event_id=? AND field_name=? AND verified_flag>=? "
        "ORDER BY recorded_utc, reading_id", (event_id, field_name, int(verified_only)),
    )
    return [_field_reading(row) for row in rows]


def settled_field_reading(conn: sqlite3.Connection, event_id: str, field_name: str) -> FieldReading | None:
    """Return a verified literal to reuse, or None when missing or conflicting."""
    readings = get_field_readings(conn, event_id, field_name, verified_only=True)
    if len({r.literal_value for r in readings}) == 1:
        return readings[-1]
    return None


def _make_event(raw: str, data: Mapping[str, str], volume_id: str, town: str,
                page: str, method: ExtractionMethod) -> Event | None:
    surname = data.get("surname", "").strip()
    given = data.get("given_name", "").strip()
    if not surname and data.get("name"):
        name = data["name"].strip()
        if "," in name:
            surname, given = (part.strip() for part in name.split(",", 1))
        elif " " in name:
            given, surname = name.rsplit(" ", 1)
    event_type = _event_type(data.get("type", ""))
    date = data.get("date", "").strip()
    year = _year(date)
    if not (surname and given and event_type and year and MIN_VALID_YEAR <= year <= MAX_VALID_YEAR):
        return None
    locality = data.get("locality") or town
    locator = data.get("page") or page
    witnesses = [s.strip() for s in re.split(r"[;]", data.get("witnesses", "")) if s.strip()]
    return Event("", volume_id, locator, event_type, surname, normalize_surname(surname), given,
                 year, date, locality, data.get("father", ""), data.get("mother", ""),
                 data.get("spouse", ""), json.dumps(witnesses, ensure_ascii=False), raw,
                 method, 0.8 if method == "structured_parse" else 0.6)


COLUMN_NAMES = {
    "event_type": "type", "event": "type", "register": "type", "record_type": "type",
    "given": "given_name", "first_name": "given_name", "forename": "given_name",
    "last_name": "surname", "person": "name", "full_name": "name",
    "place": "locality", "town": "locality", "parish": "locality", "location": "locality",
    "page_ref": "page", "locator": "page", "date_raw": "date", "year": "date",
    "source_id": "citation", "source": "citation", "reference": "citation",
    "scan_path": "scan", "image": "scan", "file": "scan",
}


def _columns(line: str) -> list[str]:
    stripped = line.strip()
    if "|" in stripped:
        values = re.split(r"(?<!\\)\|", stripped.strip("|"))
    else:
        values = line.strip("\r\n ").split("\t") if "\t" in line else re.split(r" {2,}", stripped)
    return [v.replace(r"\|", "|").strip() for v in values]


def _header(columns: list[str]) -> list[str]:
    keys = [re.sub(r"\W+", "_", _ascii(col)).strip("_") for col in columns]
    return [COLUMN_NAMES.get(key, "citation" if "citation" in key else key) for key in keys]


def _clean(text: str) -> str:
    return text.strip().replace("**", "").replace("`", "").strip()


def _split_parents(raw_parents: str) -> tuple[str, str]:
    cleaned = re.sub(r"\s+(?:his|her|their)\s+wife\b.*$", "", raw_parents.strip(), flags=re.I)
    cleaned = re.sub(rf"\s+(?:{MONTH})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\b.*$", "", cleaned, flags=re.I).strip(" ,.;:")
    split = re.split(r"\s+(?:and|&)\s+", cleaned, maxsplit=1, flags=re.I)
    if len(split) == 2:
        return split[0].strip(" ,.;:"), split[1].strip(" ,.;:")
    return cleaned, ""


def _narrative_ct_line(line: str, section: str) -> dict[str, str]:
    """Parse narrative New England town-record birth/baptism lines (e.g. '1774 Sample Daughter of Parent & Spouse was Born')."""
    m = CT_NARRATIVE_RE.match(line.strip())
    if not m:
        return {}
    child_tokens = m.group("child").strip().split()
    if len(child_tokens) < 2:
        return {}
    surname = child_tokens[-1]
    given = " ".join(child_tokens[:-1])
    if not (re.fullmatch(NAME, surname) and re.fullmatch(NAME, given)):
        return {}
    ev_word = (m.group("ev") or section or "birth").strip().rstrip(".")
    date_bits = [b.strip(" ,.;") for b in (m.group("date_rest") or "", m.group("year1") or "") if b and b.strip(" ,.;")]
    date_str = " ".join(date_bits)
    if not _year(date_str):
        return {}
    father, mother = _split_parents(m.group("parents") or "")
    return {
        "surname": surname,
        "given_name": given,
        "type": ev_word,
        "date": date_str,
        "father": father,
        "mother": mother,
    }


def _vr_line(line: str, heading: str, section: str) -> dict[str, str]:
    line = re.sub(r"^(?:[-*]\s+|>\s+)", "", _clean(line))
    vol_page = ""
    if pref := VR_LIST_PREFIX_RE.match(line):
        vol_page = pref.group(0).strip()
        line = line[pref.end():].strip()
    if heading and (ditto := VR_LIST_DITTO_RE.match(line)):
        ditto_body = ditto.group(1).strip()
        if m_list := VR_LIST_MARR_RE.match(ditto_body):
            date_str = m_list.group("date").strip()
            if _year(date_str):
                father, mother = _split_parents(m_list.group("father") or "") if m_list.group("father") else ("", "")
                return {
                    "surname": heading,
                    "given_name": m_list.group("given").strip(),
                    "type": "marriage",
                    "date": date_str,
                    "father": father,
                    "mother": mother,
                    "spouse": m_list.group("spouse").strip(),
                    **({"page": vol_page} if vol_page else {}),
                }
        line = f"{heading}, {ditto_body}"
    elif heading and (m_list := VR_LIST_MARR_RE.match(line)):
        date_str = m_list.group("date").strip()
        if _year(date_str):
            father, mother = _split_parents(m_list.group("father") or "") if m_list.group("father") else ("", "")
            return {
                "surname": heading,
                "given_name": m_list.group("given").strip(),
                "type": "marriage",
                "date": date_str,
                "father": father,
                "mother": mother,
                "spouse": m_list.group("spouse").strip(),
                **({"page": vol_page} if vol_page else {}),
            }
    if nar := _narrative_ct_line(line, section):
        if vol_page:
            nar["page"] = vol_page
        return nar
    labeled = re.match(rf"^({LABEL})\.?\s*:\s*(.+)", line, re.I)
    if labeled:
        section, line = labeled[1], labeled[2]
    # Support space-separated UPPERCASE surname before given name: 'SURNAME Given, of Father and Mother, b. ...'
    m_upper = re.match(r"^([A-ZÀ-Þ][A-ZÀ-Þ’'-]{1,24})\s+([A-Z][A-Za-z.'’-]+(?: [A-Z][A-Za-z.'’-]+)?),(.+)$", line)
    if m_upper and not VR_HEADER_WORDS_RE.search(m_upper.group(1)):
        line = f"{m_upper.group(1)}, {m_upper.group(2)},{m_upper.group(3)}"
    first, comma, rest = line.partition(",")
    if not comma:
        return {}
    # A running surname block may restart with the surname in title case.
    repeats_heading = (heading and normalize_surname(first) == normalize_surname(heading)
                       and not PARENT_RE.fullmatch(rest.strip())
                       and not re.match(DATE_START, rest.lstrip(), re.I))
    if heading and not ("," in rest and (first.isupper() or repeats_heading)):
        surname, given, tail = heading, first, rest
    else:
        given, separator, tail = rest.partition(",")
        if not separator:
            return {}
        surname = first
    if not (re.fullmatch(NAME, surname.strip()) and re.fullmatch(NAME, given.strip())):
        return {}
    data = {"surname": surname.strip(), "given_name": given.strip(), "type": section}
    if vol_page:
        data["page"] = vol_page
    tail = tail.strip()
    if locator := BARBOUR_REF_RE.search(tail):
        data["page"] = locator[1]
        tail = tail[:locator.start()]
    if barbour := BARBOUR_RE.search(tail):
        data["type"] = barbour[0].strip().rstrip(".")
        details, date = tail[:barbour.start()].strip(", "), tail[barbour.end():]
    elif when := DATE_TAIL_RE.search(tail):
        details, date = tail[:when.start()].strip(", "), when[1]
    else:
        return data
    data["date"] = date.strip()
    if parents := PARENT_RE.fullmatch(details):
        father, mother = _split_parents(parents[1])
        if father:
            data["father"] = father
        if mother:
            data["mother"] = mother
        if not data["type"]:
            data["type"] = "birth"
    elif spouse := SPOUSE_RE.fullmatch(details):
        data["spouse"] = spouse[1]
        if not data["type"] and details.lower().startswith(("and ", "m.", "married ")):
            data["type"] = "marriage"
    return data


_SEE_ALSO_PAREN_RE = re.compile(
    r"^([A-ZÀ-Þ][A-ZÀ-Þ’' -]{0,30}?)\s*\(\s*(?:see|sec|\^ee|s[eé]e)\b[^)]*\)\s*[.,:;]?\s*(.*)$",
    re.I,
)
_SEE_ALSO_COMMA_RE = re.compile(
    r"^([A-ZÀ-Þ][A-ZÀ-Þ’' -]{0,30}?)\s*,\s*(?:see|sec)\s+(?:also\s+)?[A-Za-zÀ-Þ’' ,.-]+[.]?$",
    re.I,
)


def _extract_see_also_heading(line: str) -> tuple[str, str]:
    """Extract an uppercase surname heading when followed by a '(see also ...)' or ', see ...' annotation.

    Returns ``(heading, remainder)``. Does NOT strip data parentheticals like ``MAPLE (John, m.r.)``.
    """
    m = _SEE_ALSO_PAREN_RE.match(line)
    if m:
        cand = m.group(1).strip().rstrip(".,:")
        if cand and cand.isupper() and len(cand.split()) <= 2 and not VR_HEADER_WORDS_RE.search(cand):
            rem = m.group(2).lstrip(",.;: ").strip()
            return cand, rem
    m2 = _SEE_ALSO_COMMA_RE.match(line)
    if m2:
        cand = m2.group(1).strip().rstrip(".,:")
        if cand and cand.isupper() and len(cand.split()) <= 2 and not VR_HEADER_WORDS_RE.search(cand):
            return cand, ""
    return "", line


def _identified(events: Iterable[Event]) -> Iterator[Event]:
    occurrences: Counter[tuple[str, str, str, str]] = Counter()
    for event in events:
        identity = (event.volume_id, event.page_ref, event.surname, event.raw_text)
        occurrences[identity] += 1
        yield replace(event, event_id=_key(*identity, occurrences[identity]))


def parse_vr_entries(text: str, *, town: str, volume_id: str) -> list[Event]:
    """Parse printed surname blocks, Barbour lines and named parish table columns."""
    def rows() -> Iterator[Event]:
        section = heading = page = ""
        columns: list[str] = []
        raw_lines = text.splitlines()
        idx = 0
        while idx < len(raw_lines):
            raw = raw_lines[idx]
            idx += 1
            line = raw.strip()
            if not line:
                continue
            # Join 2-line wrapped narrative birth/baptism entries (e.g.
            # '[175] 1774 Sample Daughter of Parent & Spouse' + 'July 10th his wife was Born')
            if (
                idx < len(raw_lines)
                and re.search(r"\b(?:son|daughter|dau\.?|child)\s+(?:of|to)\b", line, re.I)
                and not re.search(r"\b(?:was\s+)?(?:born|baptized|bapt\.?|died|buried)\b", line, re.I)
            ):
                nxt = raw_lines[idx].strip()
                if nxt and re.search(r"\b(?:his\s+wife|was\s+born|born|baptized|bapt\.?)\b", nxt, re.I):
                    line = f"{line} {nxt}"
                    raw = f"{raw} {nxt}"
                    idx += 1
            if location := PAGE_LINE_RE.fullmatch(line.strip("# .")):
                page = location[1]
                continue
            label = " ".join(line.strip("#* .,:").split())
            running = re.fullmatch(r"(?:(\d{1,5}) )?(.+?)(?: (\d{1,5}))?", label)
            if running and (event_section := VR_SECTION_RE.fullmatch(running[2].rstrip("."))):
                section = event_section[1]
                page = running[1] or running[3] or page
                continue
            if SECTION_RE.fullmatch(label):
                section = label.split()[0]
                if _event_type(section) not in {"birth", "marriage", "death"}:
                    heading = ""
                if location := re.search(r"\d+$", label.strip("]")):
                    page = location[0]
                continue
            # Join up to 2 continuation lines for an unclosed '(see ...' surname cross-reference.
            if (
                re.match(r"^[A-ZÀ-Þ][A-ZÀ-Þ’' -]{0,30}?\s*\(\s*(?:see|sec|\^ee)\b", line, re.I)
                and ")" not in line
            ):
                for _ in range(2):
                    if idx >= len(raw_lines):
                        break
                    nxt = raw_lines[idx].strip()
                    if not nxt:
                        break
                    line = f"{line} {nxt}"
                    raw = f"{raw} {nxt}"
                    idx += 1
                    if ")" in nxt:
                        break
            see_head, see_rem = _extract_see_also_heading(line)
            if see_head:
                heading = see_head
                if not see_rem:
                    continue
                line = f"{see_head}, {see_rem}"
            if label.upper() in {"VITAL RECORDS", "INTENTIONS", "APPENDIX", "BIRTHS", "MARRIAGES", "DEATHS"} or (
                label.isupper() and " " in label and VR_HEADER_WORDS_RE.search(label)
            ) or (
                len(label.split()) >= 3 and label.isupper()
            ):
                continue
            if re.fullmatch(r"[A-ZÀ-Þ][A-ZÀ-Þ’' -]+[.,:]?", line):
                cand_head = line.rstrip(".,:").strip()
                if len(cand_head.split()) <= 2 and not VR_HEADER_WORDS_RE.search(cand_head.upper()):
                    heading = cand_head
                continue
            data = {}
            if "|" in line or "\t" in raw or ("  " in line and "," not in line):
                cells = _columns(raw)
                header = _header(cells)
                if "date" in header and ("surname" in header or "name" in header):
                    columns = header
                    continue
                if len(cells) == len(columns):
                    data = dict(zip(columns, map(_clean, cells)))
            else:
                data = _vr_line(line, heading, section)
                if data and (heading or line.partition(",")[0].isupper()):
                    heading = data["surname"]
            data["type"] = data.get("type") or section
            if event := _make_event(raw, data, volume_id, town, page, "structured_parse"):
                yield event
    return list(_identified(rows()))


def _save_volume(conn: sqlite3.Connection, volume_id: str, *, repo: str, title: str,
                 locality: str, source_url: str = "") -> None:
    conn.execute(
        "INSERT OR IGNORE INTO volumes(volume_id, repo, title, locality, source_url, ingested_utc, status) "
        "VALUES (?, ?, ?, ?, ?, ?, 'ingested')",
        (volume_id, repo, title, locality, source_url, _utc()),
    )


_EVENT_COLUMNS = ", ".join(field.name for field in fields(Event))
_EVENT_INSERT = f"INSERT OR IGNORE INTO events ({_EVENT_COLUMNS}) VALUES ({', '.join('?' for _ in fields(Event))})"


def _insert_event(conn: sqlite3.Connection, event: Event) -> int:
    return conn.execute(_EVENT_INSERT, tuple(asdict(event).values())).rowcount


def _refresh_volume(conn: sqlite3.Connection, volume_id: str) -> None:
    conn.execute(
        "UPDATE volumes SET (entry_count, year_start, year_end) = "
        "(SELECT count(*), min(year), max(year) FROM events WHERE volume_id=?) WHERE volume_id=?",
        (volume_id, volume_id),
    )


def _allow_ia(url: str) -> bool:
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.hostname == "archive.org" and parts.netloc == "archive.org"
            and bool(re.fullmatch(r"/download/[\w.-]+/[\w.-]+_djvu\.txt", parts.path))
            and all(part not in {".", ".."} for part in parts.path.split("/"))
            and not (parts.query or parts.fragment))


class _ArchiveRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # IA sends file downloads to its own storage servers.
        parts = urlsplit(newurl)
        path = urlsplit(req.full_url).path
        if not (_allow_ia(newurl) or (
            parts.scheme == "https" and re.fullmatch(r"(?:ia\d+(?:\.us)?)\.archive\.org", parts.netloc)
            and re.fullmatch(r"/\d+/items/" + re.escape(path.split("/download/", 1)[-1].split("/items/")[-1]), parts.path)
            and not (parts.query or parts.fragment)
        )):
            raise ValueError("Internet Archive redirected outside the requested OCR file")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def parse_vr_text(conn: sqlite3.Connection, file_or_url: str | Path, *, town: str,
                  volume_id: str, replace_existing: bool = False) -> int:
    """Ingest a local transcription or an explicitly selected public-domain IA OCR URL."""
    source = str(file_or_url)
    remote = "://" in source
    if remote:
        if not _allow_ia(source):
            raise ValueError("use a local file or an https://archive.org/download/.../*_djvu.txt URL")
        request = Request(source, headers={"User-Agent": "genealogy-harness town-indexer (one public-domain OCR file)"})
        with build_opener(_ArchiveRedirect()).open(request, timeout=30) as response:
            content = response.read(32 * 1024 * 1024 + 1)
        if len(content) > 32 * 1024 * 1024:
            raise ValueError("OCR file exceeds the 32 MiB download limit")
        text = content.decode("utf-8-sig", errors="replace")
    else:
        text = Path(source).read_text(encoding="utf-8-sig", errors="replace")
    entries = parse_vr_entries(text, town=town, volume_id=volume_id)
    with conn:
        _save_volume(conn, volume_id, repo="archive.org" if remote else "local",
                     title=Path(urlsplit(source).path if remote else source).name,
                     locality=town, source_url=source if remote else "")
        if replace_existing:
            conn.execute(
                "DELETE FROM events WHERE volume_id=? AND extraction_method='structured_parse'",
                (volume_id,),
            )
        inserted = sum(_insert_event(conn, event) for event in entries)
        _refresh_volume(conn, volume_id)
    return inserted


def _scan_files(root: Path) -> Iterator[tuple[str, os.stat_result]]:
    pending = [root / part for part in reversed(SCAN_ROOTS)]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in sorted(entries, key=lambda item: item.name):
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
                    elif (Path(entry.name).suffix.lower() in SCAN_EXTENSIONS
                          and entry.is_file(follow_symlinks=False)):
                        yield Path(entry.path).relative_to(root).as_posix(), entry.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue


def _scan_source_paths(source: dict) -> Iterator[str]:
    for key in ("path", "local_file", "local_path", "local_files", "files", "file",
                "localFile", "evidence_file", "second_image"):
        value = source.get(key)
        for path in value if isinstance(value, list) else [value]:
            if isinstance(path, dict):
                path = path.get("path")
            if isinstance(path, str) and path.startswith(("documents/", "research/contributions/")):
                if Path(path).suffix.lower() in SCAN_EXTENSIONS and ".." not in Path(path).parts:
                    yield path


def _sources(root: Path) -> dict[str, dict]:
    return {row["id"]: row for row in _json(root / "family/sources.json").get("sources", [])
            if isinstance(row, dict) and row.get("id")}


def _register_scans(conn: sqlite3.Connection, root: Path, sources: Mapping[str, dict],
                    limit: int | None) -> int:
    if limit == 0:
        return 0
    known = {row["rel_path"]: row for row in conn.execute(
        "SELECT rel_path, sha256, size_bytes, mtime_ns, ctime_ns "
        "FROM scan_index LEFT JOIN scan_file_state USING (scan_id)"
    )}
    metadata: dict[str, dict] = {}
    for source in sources.values():
        for path in _scan_source_paths(source):
            metadata.setdefault(path, source)
    changed = 0
    for path, state in _scan_files(root):
        file_path = root / path
        try:
            state = file_path.stat()
        except FileNotFoundError:
            continue
        previous = known.get(path)
        signature = (state.st_size, state.st_mtime_ns, state.st_ctime_ns)
        if previous and tuple(previous)[2:] == signature:
            continue
        try:
            with file_path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            final = file_path.stat()
            if (final.st_size, final.st_mtime_ns, final.st_ctime_ns) != signature:
                continue
        except FileNotFoundError:
            continue
        source = metadata.get(path, {})
        parts = Path(path).parts
        run = parts[parts.index("contributions") + 1] if "contributions" in parts[:-2] else ""
        scan_id = _key(path)
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO scan_index VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unindexed', ?)",
                (scan_id, path, digest, Path(path).suffix.lower(), state.st_size,
                 _source_place(source), source.get("reference") or source.get("title") or "", run, _utc()),
            )
            conn.execute(
                "UPDATE scan_index SET sha256=?, size_bytes=?, ocr_status='unindexed', indexed_utc=? "
                "WHERE rel_path=? AND sha256<>?", (digest, state.st_size, _utc(), path, digest),
            )
            conn.execute(
                "INSERT OR REPLACE INTO scan_file_state SELECT scan_id, ?, ? FROM scan_index WHERE rel_path=?",
                (*signature[1:], path),
            )
        changed += 1
        if changed == limit:
            break
    return changed


def _source_place(source: dict) -> str:
    return str(source.get("locality") or source.get("place") or source.get("location") or "")


def _locator(citation: str) -> str:
    pages = PAGE_RE.findall(citation)
    return ", ".join(pages) if pages else ""


def _record_fields(conn: sqlite3.Connection, event: Event, binding: str, provider: str,
                   citation: str) -> None:
    for name in ("surname", "given_name", "date_raw", "locality", "father", "mother", "spouse",
                 "page_ref", "witnesses_json"):
        literal = getattr(event, name)
        if not literal or literal == "[]":
            continue
        normalized = event.surname_norm if name == "surname" else None
        record_field_reading(conn, event_id=event.event_id, scan_path=binding, field_name=name,
                             literal_value=literal, normalized_value=normalized, reader_provider=provider)
    if citation:
        record_field_reading(conn, event_id=event.event_id, scan_path=binding, field_name="citation",
                             literal_value=citation, reader_provider=provider)


def _source_events(source: dict) -> Iterator[tuple[str, dict[str, str]]]:
    for record in source.get("events", []):
        if isinstance(record, dict):
            yield json.dumps(record, ensure_ascii=False, sort_keys=True), {
                COLUMN_NAMES.get(k, k): str(v) for k, v in record.items() if isinstance(v, (str, int))
            }
    title = source.get("title", "")
    # Catalog titles explicitly naming one person, place and dated act.
    match = re.fullmatch(
        rf"({NAME}),\s*([^,]+?)\s+({LABEL})\s+({DATE_START}.*?)(?:,\s*(.*))?", title, re.I,
    )
    if match:
        name, place, kind, date, detail = match.groups()
        yield title, {"name": name, "locality": place, "type": kind, "date": date,
                      "page": _locator(detail or "")}


def _report_events(text: str) -> Iterator[tuple[str, dict[str, str]]]:
    columns: list[str] = []
    town = table_town = ""
    for raw in text.splitlines():
        if heading := re.match(r"^\s*(?:[-*]\s*)?(?:town|locality|parish):\s*(.+)", _clean(raw), re.I):
            town = heading[1]
        if not raw.lstrip().startswith("|"):
            if raw.strip():
                columns = []
            line = re.sub(r"^\s*[-*]\s+", "", _clean(raw))
            if re.match(rf"^(?:{LABEL})\.?\s*:", line, re.I):
                data = _vr_line(line, "", "")
                citation = "; ".join(SOURCE_ID_RE.findall(line))
                if data:
                    yield raw, {**data, "locality": town, "page": _locator(line), "citation": citation}
            continue
        cells = _columns(raw)
        header = _header(cells)
        if "date" in header and any(key in header for key in ("surname", "name", "type")):
            columns = header
            table_town = ""
            if "citation" in header:
                citation_heading = cells[header.index("citation")]
                if vr_title := re.fullmatch(r"([\w .'-]+?) (?:VR|Vital Records).*Citation", citation_heading, re.I):
                    table_town = vr_title[1]
            continue
        if not columns or len(columns) != len(cells) or all(re.fullmatch(r":?-+:?", c) for c in cells):
            continue
        data = dict(zip(columns, map(_clean, cells)))
        citation = data.get("citation", "")
        kind = data.get("type", "")
        if not _event_type(kind):
            # Dated event tables often put the printed record class in the citation column.
            record = re.match(r"^(births?|baptisms?|marriages?|deaths?|burials?|probate|census)\b", citation, re.I)
            if not record:
                continue
            data["type"] = record[1]
            subject, _, clause = kind.partition(",")
            marriage = re.fullmatch(r"(.+?)\s+(m\.)\s+(.+)", subject, re.I)
            if marriage and data["type"].lower().startswith("marriage"):
                subject, data["spouse"] = marriage[1], marriage[3]
            elif data["type"].lower().startswith("marriage"):
                # An intention or an ambiguous dated statement is a different record class.
                continue
            if re.fullmatch(r"[^\W\d_][\w .’'()-]*", subject) and " " in subject:
                data["name"] = subject
                if parents := PARENT_RE.fullmatch(clause.strip()):
                    pair = re.split(r"\s+(?:and|&)\s+", parents[1], maxsplit=1, flags=re.I)
                    if len(pair) == 2:
                        data["father"], data["mother"] = pair
        if "page" not in data:
            data["page"] = _locator(citation)
        data["locality"] = data.get("locality") or table_town or town
        yield raw, data


class IngestResult(TypedDict):
    scans_added_or_updated: int
    events_added: int
    field_readings_added: int


def ingest_local_scans(conn: sqlite3.Connection, root: str | Path, *, limit: int | None = None) -> IngestResult:
    """Inventory up to limit new or changed scans, and import local structured events."""
    if limit is not None and limit < 0:
        raise ValueError("limit must be nonnegative")
    root = Path(root)
    sources = _sources(root)
    scans = _register_scans(conn, root, sources, limit)
    event_count = 0
    reading_count = 0

    def ingest(volume: str, title: str, origin: str, raw_rows: Iterable[tuple[str, dict[str, str]]],
               source: dict | None = None) -> None:
        nonlocal event_count, reading_count
        occurrences: Counter[tuple[str, str]] = Counter()
        for raw, data in raw_rows:
            citation = data.get("citation", "") or raw
            catalog = source or next((sources[sid] for sid in SOURCE_ID_RE.findall(citation) if sid in sources), {})
            event = _make_event(raw, data, volume, _source_place(catalog),
                                _locator(str(catalog.get("reference", ""))), "report_extract")
            if not event:
                continue
            key = (event.page_ref, event.raw_text)
            occurrences[key] += 1
            event = replace(event, event_id=_key(volume, *key, occurrences[key]))
            _save_volume(conn, volume, repo=str(catalog.get("repository") or "local archive"),
                         title=title, locality=event.locality, source_url=str(catalog.get("url") or ""))
            event_count += _insert_event(conn, event)
            explicit_scan = data.get("scan", "")
            # Only use a catalog image when the citation points to exactly one scan.
            paths = set(_scan_source_paths(catalog))
            named_scan = next(iter(_scan_source_paths({"path": explicit_scan})), "")
            binding = named_scan or (next(iter(paths)) if len(paths) == 1 else origin)
            citation_parts = [origin, data.get("citation", ""), str(catalog.get("id") or ""),
                              str(catalog.get("reference") or catalog.get("citation") or ""),
                              str(catalog.get("url") or "")]
            changes = conn.total_changes
            _record_fields(conn, event, binding, "source_catalog" if source else "report_extract",
                           " | ".join(dict.fromkeys(filter(None, citation_parts))))
            reading_count += conn.total_changes - changes
        if occurrences:
            _refresh_volume(conn, volume)

    with conn:
        for report in sorted(root.glob("research/contributions/*/report.md")):
            rel_path = report.relative_to(root).as_posix()
            try:
                content = report.read_text(encoding="utf-8-sig", errors="replace")
            except FileNotFoundError:
                continue
            ingest("report:" + report.parent.name, rel_path, rel_path, _report_events(content))
        for sid, source in sources.items():
            ingest("source:" + sid, source.get("title", sid), "family/sources.json#" + sid,
                   _source_events(source), source)
    return {"scans_added_or_updated": scans, "events_added": event_count,
            "field_readings_added": reading_count}


def _event_places(person: dict) -> tuple[str, ...]:
    places = [event["place"] for event in person.get("events", []) if event.get("place")]
    if person.get("birthPlace"):
        places.append(person["birthPlace"])
    return tuple(dict.fromkeys(places))


def _tree_frontier(root: Path) -> list[FrontierLeaf]:
    tree = _json(root / "family/tree.json")
    config = _json(root / "archive.config.json")
    people = {person["id"]: person for person in tree.get("people", [])}
    parents: dict[str, set[str]] = defaultdict(set)
    settled: dict[str, set[str]] = defaultdict(set)
    for edge in tree.get("relationships", []):
        if edge.get("type") == "parent" and edge.get("status") not in {"disputed", "rejected", "disproven"}:
            parents[edge["child"]].add(edge["parent"])
            if edge.get("status") in {"verified", "documented", "proven", "confirmed", "strongly_supported"}:
                settled[edge["child"]].add(edge["parent"])
    roots = [row["id"] for row in config.get("perspectives", [])]
    roots += [row["root_id"] for row in config.get("secondary_roots", []) if row.get("priority_line")]
    if not roots and isinstance(tree.get("root"), str):
        roots.append(tree["root"])
    frontier = [(pid, 0) for pid in dict.fromkeys(roots or people)]
    seen = set()
    leaves: list[FrontierLeaf] = []
    ceilings = {row["person_id"]: row["state"] for row in
                _json(root / "project/frontier-ceilings.json").get("ceilings", [])}
    for pid, depth in frontier:
        person = people.get(pid)
        if not person or pid in seen:
            continue
        seen.add(pid)
        frontier.extend((parent, depth + 1) for parent in sorted(parents[pid]))
        if (depth == 0 and roots) or len(settled[pid]) >= 2 or person.get("living"):
            continue
        dates = [event for event in person.get("events", []) if event.get("type") in {"birth", "baptism"}]
        year = next((y for event in dates if (y := _year(str(event.get("date", ""))))), None)
        places = _event_places(person)
        state = ceilings.get(pid) or person.get("ceiling_state") or ("needs_proof" if parents[pid] else "online_open")
        leaves.append(FrontierLeaf(pid, person.get("name", ""), places, year, 1 / (1 + depth),
                                   state, person.get("surname", ""), depth if roots else None))
    return leaves


_OPEN_STATES = {"", "open", "online_open", "needs_proof"}
_REGIONS = {
    "ma": "Massachusetts", "ct": "Connecticut", "ri": "R.I.", "nh": "New Hampshire",
    "vt": "Vermont", "me": "Maine", "ny": "New York", "ns": "Nova Scotia",
    "nj": "New Jersey", "pa": "Pennsylvania", "oh": "Ohio", "wi": "Wisconsin",
    "in": "Indiana", "il": "Illinois", "mi": "Michigan", "fl": "Florida",
    "ca": "California", "tx": "Texas", "va": "Virginia", "md": "Maryland", "de": "Delaware",
    "nc": "North Carolina", "sc": "South Carolina", "wv": "West Virginia", "ky": "Kentucky",
    "tn": "Tennessee", "ga": "Georgia", "al": "Alabama", "mo": "Missouri", "ia": "Iowa",
    "nb": "New Brunswick", "on": "Ontario", "qc": "Quebec", "uk": "United Kingdom",
}
_REGION_CODES = {normalize_surname(key): key for key in _REGIONS}
_REGION_CODES.update({normalize_surname(value): key for key, value in _REGIONS.items()})
_PUBLIC_DOMAIN_REGIONS = {"ma", "ct", "ri", "nh", "vt", "me", "ny", "ns"}
_REGION_CODES.update({"mass": "ma", "conn": "ct", "nscotia": "ns"})


@lru_cache(maxsize=8192)
def _place(value: str) -> tuple[str, str, str]:
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if not parts:
        return "", "", ""
    town = parts[0]
    if len(parts) == 1 and (region := _REGION_CODES.get(normalize_surname(town))):
        return "", region, ""
    region = next((_REGION_CODES[key] for part in parts[1:] if (key := normalize_surname(part)) in _REGION_CODES), "")
    if not region and len(parts) == 1:
        for index, _ in enumerate(town.split()[1:], start=1):
            words = town.split()
            key = normalize_surname(" ".join(words[index:]))
            if key in _REGION_CODES:
                town, region = " ".join(words[:index]), _REGION_CODES[key]
                break
    if not region and len(parts) > 1:
        region = normalize_surname(parts[-1])
        if region in {"usa", "unitedstates", "us", "canada"}:
            region = ""
    if normalize_surname(town) in _REGION_CODES or re.search(r"\b(?:Co\.?|County)\s*$", town, re.I):
        town = ""
    return normalize_surname(town), region, town


def load_frontier(root: str | Path) -> list[FrontierLeaf]:
    """Read the archive's frontier JSON or derive leaves from a tree-only archive."""
    root = Path(root).resolve()
    script = root / "tools/frontier.py"
    if not script.is_file():
        return [leaf for leaf in _tree_frontier(root) if leaf.ceiling_state in _OPEN_STATES]
    command = [sys.executable, "-B", str(script), "--mode", "voi", "--all-roots",
               "--include-adriatic", "--online-only", "--json", "--limit", str(sys.maxsize)]
    result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=True, timeout=60)
    people = {person["id"]: person for person in _json(root / "family/tree.json").get("people", [])}
    leaves = []
    for row in json.loads(result.stdout):
        state = row.get("ceiling_state", "")
        if state not in _OPEN_STATES:
            continue
        person = people.get(row["person_id"], {})
        # Frontier emits locality tokens for ranking. Use intact tree places for geographic joins.
        places = _event_places(person) or tuple(row["localities"])
        leaves.append(FrontierLeaf(row["person_id"], row["name"], places, row["est_birth_year"],
                                   row["score"], state, person.get("surname", ""), row.get("generation")))
    return leaves


@lru_cache(maxsize=8192)
def _soundex(name: str) -> str:
    if not name or not (name.isascii() and name.isalpha()):
        return ""
    groups = str.maketrans("bfpvcgjkqsxzdtlmnr", "111122222222334556")
    code = [name[0]]
    previous = name[0].translate(groups)
    for char in name[1:]:
        if char in "hw":
            continue
        group = char.translate(groups)
        if group.isdigit() and group != previous:
            code.append(group)
        previous = group
    return "".join(code)[:4].ljust(4, "0")


def _surname_map(root: Path) -> dict[str, str]:
    config = _json(root / "archive.config.json").get("surnames", {})
    aliases = {}
    for canonical, variants in config.get("dialectal_variants", {}).items():
        aliases.update((normalize_surname(v), normalize_surname(canonical)) for v in variants)
    for key in ("phonetic_map", "canonical_map"):
        aliases.update((normalize_surname(a), normalize_surname(b)) for a, b in config.get(key, {}).items())
    return aliases


def _canonical(name: str, aliases: Mapping[str, str]) -> str:
    seen = set()
    while name in aliases and name not in seen:
        seen.add(name)
        following = aliases[name]
        if following == name:
            return name
        name = following
    return min(seen) if name in seen else name


@lru_cache(maxsize=8192)
def _county(value: str) -> str:
    return next((normalize_surname(part[:suffix.start()]) for part in map(str.strip, value.split(","))
                 if (suffix := COUNTY_RE.search(part))), "")


def _event_year_fit(kind: str, birth_start: int, birth_end: int, year: int) -> float | None:
    low, high, ideal = {
        "birth": (-10, 10, 0), "baptism": (-10, 20, 0), "marriage": (12, 70, 25),
        "death": (-5, 110, 65), "burial": (-5, 110, 65), "probate": (15, 110, 65),
        "census": (-5, 110, 35), "other": (-5, 110, 35),
    }[kind]
    if birth_start != birth_end and kind == "birth" and not birth_start <= year <= birth_end:
        return None
    base_year = max(birth_start, min(birth_end, year - ideal))
    age = year - base_year
    if low <= age <= high:
        return 12 * (1 - abs(age - ideal) / max(ideal - low, high - ideal))
    return None


def _given_name(value: str) -> str:
    return normalize_surname(value.split(maxsplit=1)[0]) if value.strip() else ""


def _frontier_parent_names(root: Path) -> dict[str, dict[str, set[str]]]:
    tree = _json(root / "family/tree.json")
    people = {person["id"]: person for person in tree.get("people", [])}
    roles = {"m": "father", "male": "father", "f": "mother", "female": "mother"}
    names: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for edge in tree.get("relationships", []):
        if (edge.get("type") != "parent"
                or edge.get("status") in {"disputed", "rejected", "disproven", "candidate", "provisional_identity"}
                or edge.get("parent_kind") in {"adoptive", "legal", "step"}):
            continue
        parent = people.get(edge["parent"], {})
        role = roles.get((parent.get("sex") or parent.get("gender") or "").lower())
        name = _given_name(parent.get("given") or parent.get("name") or "")
        if role and name:
            names[edge["child"]][role].add(name)
    return names


def _inflight_person_ids(root: Path) -> set[str]:
    """Return person IDs currently leased on the blackboard or staged in unintegrated contributions."""
    excluded: set[str] = set()
    try:
        from genealogy_harness.engine import blackboard as bb

        state = bb.load_state(root, readonly=True)
        excluded.update(state.active_leased_persons())
    except Exception:
        pass
    contrib_root = root / "research/contributions"
    if contrib_root.is_dir():
        try:
            for entry in os.scandir(contrib_root):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                cdir = Path(entry.path)
                if (cdir / ".integrated.json").is_file():
                    continue
                dp = cdir / "proposed-delta.json"
                if not dp.is_file():
                    continue
                try:
                    delta = json.loads(dp.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(delta, dict):
                    continue
                for rel in delta.get("add_relationships") or []:
                    if isinstance(rel, dict) and rel.get("child"):
                        excluded.add(str(rel["child"]))
                for upd in delta.get("update_people") or []:
                    if isinstance(upd, dict) and upd.get("id"):
                        excluded.add(str(upd["id"]))
        except OSError:
            pass
    return excluded


def match_frontier(conn: sqlite3.Connection, root: str | Path, *, limit: int = 50,
                   leaves: Iterable[FrontierLeaf] | None = None,
                   max_per_leaf: int | None = None,
                   exclude_people: Iterable[str] | None = None,
                   exclude_inflight: bool = False,
                   parent_discovery_only: bool = False) -> list[Match]:
    """Rank plausible surname, town and year matches for open leaves as lead_only."""
    if limit < 0:
        raise ValueError("limit must be nonnegative")
    if limit == 0:
        return []
    root = Path(root)
    aliases = _surname_map(root)
    canonical_spellings: dict[str, set[str]] = defaultdict(set)
    phonetic_spellings: dict[str, set[str]] = defaultdict(set)
    for (spelling,) in conn.execute("SELECT DISTINCT surname_norm FROM events"):
        if spelling:
            canonical_spellings[_canonical(spelling, aliases)].add(spelling)
            if code := _soundex(spelling):
                phonetic_spellings[code].add(spelling)
    if not canonical_spellings:
        return []
    excluded_set: set[str] = {str(p) for p in (exclude_people or ()) if p}
    if exclude_inflight:
        excluded_set.update(_inflight_person_ids(root))
    targets = [
        lf for lf in (list(leaves) if leaves is not None else load_frontier(root))
        if lf.person_id not in excluded_set
    ]
    parent_names = _frontier_parent_names(root)
    ranked: list[tuple[float, Match]] = []
    for leaf in targets:
        if leaf.ceiling_state not in _OPEN_STATES or not leaf.name:
            continue
        if leaf.est_birth_year is not None:
            birth_start = birth_end = leaf.est_birth_year
        elif leaf.generation is not None:
            estimate = 1985 - leaf.generation * 29
            birth_start, birth_end = estimate - 45, estimate + 25
        else:
            continue
        places = [(*_place(place)[:2], _county(place)) for place in leaf.localities]
        if not places:
            continue
        last = leaf.name.strip().split()
        if not last:
            continue
        if last[-1].strip(".").lower() in {"jr", "sr", "ii", "iii", "iv"} and len(last) > 1:
            last.pop()
        surname = normalize_surname(leaf.surname or last[-1])
        canonical = canonical_spellings[_canonical(surname, aliases)]
        phonetic = phonetic_spellings.get(_soundex(surname), set())
        spellings = canonical | phonetic
        if not spellings:
            continue
        query = "surname_norm : (" + " OR ".join(f'"{name}"' for name in sorted(spellings)) + ")"
        lo_yr = max(MIN_VALID_YEAR, birth_start - 10)
        hi_yr = min(MAX_VALID_YEAR, birth_end + (15 if parent_discovery_only else 110))
        if lo_yr > hi_yr:
            continue
        rows = conn.execute(
            "SELECT e.* FROM events_fts JOIN events e ON e.rowid=events_fts.rowid "
            "WHERE events_fts MATCH ? AND e.year BETWEEN ? AND ?",
            (query, lo_yr, hi_yr),
        )
        for row in rows:
            if row["year"] is None or not (MIN_VALID_YEAR <= int(row["year"]) <= MAX_VALID_YEAR):
                continue
            if parent_discovery_only:
                if row["event_type"] not in {"birth", "baptism"}:
                    continue
                if not (row["father"] or row["mother"]):
                    continue
                row_given = _given_name(row["given_name"] or "")
                leaf_given = _given_name(last[0])
                if not row_given or not leaf_given or (row_given != leaf_given and not row_given.startswith(leaf_given[:3])):
                    continue
            town, region, _ = _place(row["locality"] or "")
            locality = max((12 if region and region == local_region else 7
                            for local_town, local_region, _ in places if town and town == local_town
                            and (not region or not local_region or region == local_region)), default=0)
            distance = _event_year_fit(row["event_type"], birth_start, birth_end, row["year"])
            if distance is None:
                continue
            spelling = row["surname_norm"]
            basis = "exact" if spelling == surname else "canonical" if spelling in canonical else "phonetic"
            surname_score = {"exact": 40, "canonical": 32, "phonetic": 20}[basis]
            given_score = 5 if _given_name(row["given_name"] or "") == _given_name(last[0]) else 0
            if not locality:
                if not given_score or basis == "phonetic":
                    continue
                county = _county(row["locality"] or "")
                if not any(
                    not local_town and (
                        (local_county and local_county == county
                         and (not region or not local_region or region == local_region))
                        or (not local_county and region and region == local_region)
                    )
                    for local_town, local_region, local_county in places
                ):
                    continue
                comparisons = [
                    _given_name(row[role]) in names
                    for role, names in parent_names.get(leaf.person_id, {}).items() if row[role]
                ]
                if not comparisons or not all(comparisons):
                    continue
                locality = 4
            if leaf.est_birth_year is None:
                distance *= 0.5
            parent_bonus = 6.0 if (row["father"] or row["mother"]) else 0.0
            score = surname_score + locality + distance + given_score + parent_bonus + 4 * row["confidence"]
            ranked.append((leaf.score, {"person_id": leaf.person_id, "name": leaf.name,
                                        "event": dict(row), "score": round(score, 3),
                                        "surname_match": basis, "label": "lead_only"}))
    ranked.sort(key=lambda hit: (-hit[1]["score"], -hit[0], hit[1]["person_id"], hit[1]["event"]["event_id"]))
    out: list[Match] = []
    per_leaf: dict[str, int] = defaultdict(int)
    seen_cite: set[tuple[str, str, str, str]] = set()
    cap = max(0, int(max_per_leaf)) if max_per_leaf is not None else (3 if len(targets) > 1 else 0)
    for _, hit in ranked:
        pid = hit["person_id"]
        if cap and per_leaf[pid] >= cap:
            continue
        ev = hit["event"]
        cite_key = (pid, str(ev.get("volume_id") or ""), str(ev.get("page_ref") or ""), str(ev.get("event_type") or ""))
        if cite_key in seen_cite:
            continue
        seen_cite.add(cite_key)
        per_leaf[pid] += 1
        out.append(hit)
        if len(out) >= limit:
            break
    return out


def _corpus_paths(root: Path) -> set[str]:
    path = root / ".cache/corpus.db"
    if not path.is_file():
        return set()
    found = set()
    # Inspect the checkpointed snapshot without opening or creating corpus WAL sidecars.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as corpus:
        tables = {row[0] for row in corpus.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in sorted(tables & {"docs", "visual_docs", "file_mtimes"}):
            for prefix in ("documents", "research/contributions"):
                found.update(row[0] for row in corpus.execute(
                    f"SELECT DISTINCT rel_path FROM {table} WHERE rel_path>=? AND rel_path<?",
                    (prefix + "/", prefix + "0"),
                ))
    return found


class TownCluster(TypedDict):
    town: str
    region: str
    leaf_count: int


class Backlog(TypedDict):
    saved_scans: int
    ledger_registered: int
    corpus_present: bool
    corpus_indexed: int
    indexed_in_both: int
    unindexed_in_either: int
    towns: list[TownCluster]


def audit_backlog(conn: sqlite3.Connection, root: str | Path, *,
                  leaves: Iterable[FrontierLeaf] | None = None) -> Backlog:
    """Compare local scans by archive-relative path and rank pre-1851 geographic anchors."""
    root = Path(root)
    saved = {path for path, _ in _scan_files(root)}
    ledger = saved.intersection(row[0] for row in conn.execute("SELECT rel_path FROM scan_index"))
    corpus = saved & _corpus_paths(root)
    grouped: dict[tuple[str, str], set[str]] = defaultdict(set)
    names: dict[tuple[str, str], str] = {}
    for leaf in leaves if leaves is not None else load_frontier(root):
        if (leaf.ceiling_state not in _OPEN_STATES or leaf.est_birth_year is None or leaf.est_birth_year > 1850):
            continue
        for locality in leaf.localities:
            town, region, display = _place(locality)
            if town and region in _PUBLIC_DOMAIN_REGIONS:
                grouped[town, region].add(leaf.person_id)
                names.setdefault((town, region), display)
    ranked = sorted(grouped, key=lambda key: (-len(grouped[key]), key))[:25]
    return {"saved_scans": len(saved), "ledger_registered": len(ledger),
            "corpus_present": (root / ".cache/corpus.db").is_file(), "corpus_indexed": len(corpus),
            "indexed_in_both": len(ledger & corpus), "unindexed_in_either": len(saved - (ledger | corpus)),
            "towns": [{"town": names[key], "region": _REGIONS[key[1]], "leaf_count": len(grouped[key])}
                      for key in ranked]}


class LedgerStats(TypedDict):
    volumes: int
    events: int
    scan_index: int
    indexed: int
    unindexed: int
    vision_ocr: int
    transcribed: int
    field_readings: int


def stats(conn: sqlite3.Connection) -> LedgerStats:
    """Report ledger counts. Indexed scans have OCR or transcription status."""
    row = conn.execute("""
        SELECT (SELECT count(*) FROM volumes), (SELECT count(*) FROM events),
               count(*), count(*) FILTER (WHERE ocr_status <> 'unindexed'),
               count(*) FILTER (WHERE ocr_status = 'unindexed'),
               count(*) FILTER (WHERE ocr_status = 'vision_ocr'),
               count(*) FILTER (WHERE ocr_status = 'transcribed'),
               (SELECT count(*) FROM field_readings)
        FROM scan_index
    """).fetchone()
    volumes, events, scans, indexed, unindexed, vision, transcribed, readings = row
    return {"volumes": volumes, "events": events, "scan_index": scans, "indexed": indexed,
            "unindexed": unindexed, "vision_ocr": vision, "transcribed": transcribed,
            "field_readings": readings}


def _limit(value: str) -> int:
    result = int(value)
    if result < 0:
        raise argparse.ArgumentTypeError("limit must be nonnegative")
    return result


def main(argv: Sequence[str] | None = None, *, root: str | Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(root) if root is not None else Path.cwd())
    parser.add_argument("--db", type=Path, help="Override .cache/event_ledger.db")
    commands = parser.add_subparsers(dest="command", required=True)
    audit = commands.add_parser("audit-backlog")
    audit.add_argument("--json", action="store_true")
    ingest = commands.add_parser("ingest-local-scans")
    ingest.add_argument("--limit", type=_limit, help="Maximum new or changed scan files")
    vr = commands.add_parser("parse-vr-text")
    vr.add_argument("file_or_url", help="Local transcription or public-domain Internet Archive _djvu.txt URL")
    vr.add_argument("--town", required=True)
    vr.add_argument("--volume-id", required=True)
    vr.add_argument("--replace", action="store_true", help="Transactionally replace prior structured_parse events for this volume_id")
    match = commands.add_parser("match-frontier")
    match.add_argument("--limit", type=_limit, default=50)
    match.add_argument("--exclude-inflight", action="store_true", help="Skip people leased on the blackboard or staged in unintegrated contributions")
    match.add_argument("--parent-discovery-only", action="store_true", help="Restrict matches to birth/baptism rows naming at least one parent where the child given name matches the leaf")
    match.add_argument("--all-roots", action="store_true", help="Compatibility flag (frontier already includes all roots)")
    match.add_argument("--include-step-inlaws", action="store_true", help="Compatibility flag (frontier already includes step/in-law priority lines)")
    match.add_argument("--json", action="store_true")
    counts = commands.add_parser("stats")
    counts.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        with closing(connect(args.db or args.root / DEFAULT_DB)) as conn:
            if args.command == "parse-vr-text":
                count = parse_vr_text(
                    conn,
                    args.file_or_url,
                    town=args.town,
                    volume_id=args.volume_id,
                    replace_existing=args.replace,
                )
                print(f"Added {count} events to {args.volume_id}")
            elif args.command == "ingest-local-scans":
                for key, value in ingest_local_scans(conn, args.root, limit=args.limit).items():
                    print(f"{key}: {value}")
            elif args.command == "audit-backlog":
                report = audit_backlog(conn, args.root)
                if args.json:
                    print(json.dumps(report, indent=2, ensure_ascii=False))
                else:
                    for key, value in report.items():
                        if key != "towns":
                            print(f"{key}: {value}")
                    print("\nOpen frontier clusters in regions with historical public-domain records (birth through 1850)")
                    print(f"{'Leaves':>6}  Town")
                    for cluster in report["towns"]:
                        print(f"{cluster['leaf_count']:>6}  {cluster['town']}, {cluster['region']}")
            elif args.command == "match-frontier":
                matches = match_frontier(
                    conn,
                    args.root,
                    limit=args.limit,
                    exclude_inflight=args.exclude_inflight,
                    parent_discovery_only=args.parent_discovery_only,
                )
                if args.json:
                    print(json.dumps(matches, indent=2, ensure_ascii=False))
                else:
                    for hit in matches:
                        event = hit["event"]
                        print(f"lead_only  {hit['score']:5.1f}  {hit['person_id']}  "
                              f"{event['given_name']} {event['surname']}  {event['event_type']} "
                              f"{event['year']}  {event['locality']}  {event['volume_id']} {event['page_ref']}")
                    if not matches:
                        print("No candidate matches.")
            else:
                report = stats(conn)
                if args.json:
                    print(json.dumps(report, indent=2))
                else:
                    for key, value in report.items():
                        print(f"{key}: {value}")
    except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as error:
        print(f"town_indexer: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
