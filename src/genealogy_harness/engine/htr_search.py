"""Fuzzy multilingual HTR/OCR page-transcription search & recall-canary engine.

Pure Python stdlib. Searches line-level transcriptions in PAGE XML (including
Transkribus `abbrev{...}` expansions), ALTO XML, JSON, UTF-8 TXT, and optional
Markdown notes (`--include-notes`), ranking candidate pages for visual review.

Designed for historical European & multilingual genealogical corpora:
  - Latin diacritics (`ł->l`, `ß->ss`, `ø->o`, `æ->ae`, `œ->oe`, `đ->d`, NFKD)
  - German/Danish umlaut digrams (`Böhm` <-> `Boehm`, `Müller` <-> `Mueller`, `Bøgh` <-> `Boegh`)
  - Latin `-us` declensions (`Petrus` <-> `Petri`, `Olaus` <-> `Olai`)
  - Slavic adjectival endings (`-ski`/`-ska`/`-skiego`/`-ский`/`-ская`/`-ского`)
    and Polish fleeting vowels (`Krawiec` -> `Krawca`)
  - Pre-reform & modern Cyrillic (`ѣ->е`, `і/ї->и`, `ѳ->ф`, `ё->е`, `ъ`/`ь` dropped)
  - Mixed Latin/Cyrillic OCR homoglyphs
  - Hyphenated & unhyphenated line wraps (including `[1]` numbered transcription lines)
  - Inline transcription gap matching (`Kow[illegible]ski`, `Kow[?]ski`, `Kow[illegible: 2 letters]ski`,
    `[unclear]`, `[nicht lesbar]`, `[nieczytelne]`, `[неразб.]`, `___`)
  - `--known CSV` recall canary mode: test recall on visually verified entries before
    relying on a zero-hit HTR/OCR sweep.

Triage only: always verify matched pages against the original scan image.
Zero hits never proves absence without full visual inspection.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re
import sys
from typing import Any
import unicodedata
import xml.etree.ElementTree as ET

SUPPORTED_SUFFIXES = frozenset({".xml", ".json", ".txt"})
NOTE_SUFFIXES = frozenset({".md"})

_HYPHENS = ("-", "\u2010", "\u2013", "\u2014", "\u00ac", "=", "\u00ad", "\u2011", "\u2e17")
_LINE_NUM_RE = re.compile(r"^\s*(?:\[\d{1,4}\]\s*|\d{1,4}[.):]\s+)(?=\S)")
_TRAILING_HYPHEN_RE = re.compile(rf"[{re.escape(''.join(_HYPHENS))}]\s*$")
_LEADING_HYPHEN_RE = re.compile(rf"^\s*[{re.escape(''.join(_HYPHENS))}](?=[^\W\d_])")

_GAP_TOKEN_RE = re.compile(
    r"[\[(](?:illegible|gap|\.{2,}|…|\?{1,3}|unclear|nicht\s+lesbar|unles(?:erlich|bar|\.)|"
    r"nieczyt(?:eln[aey]|\.)?|нрзб\.?|неразб(?:орчиво|\.)?|нерозб(?:ірливо|\.)?|"
    r"illis(?:ible|\.)|ileg(?:ible|\.)|illeggibil[ei]|ne[cč]iteln[eé]?|x{2,}|-{2,})"
    r"(?:\s*[:,-]\s*[^\[\]()\n]{1,32})?\??[\])]|_{2,}|\.{3,}|…",
    re.IGNORECASE,
)
_EDITOR_NOTE_RE = re.compile(
    r"[\[(]sic\s*!?[\])]|\[(?:tentative|предположительно)\s*:\s*([^\[\]]*)\]",
    re.IGNORECASE,
)
_ABBREV_CUSTOM_RE = re.compile(r"abbrev\s*\{([^}]*)\}", re.IGNORECASE)
_LOGIN_WALL_RE = re.compile(
    r"please\s+(?:log|sign)\s?in|403\s+forbidden|access\s+denied|bitte\s+melden\s+sie\s+sich|zaloguj\s+si[eę]",
    re.IGNORECASE,
)
_MOJIBAKE_RE = re.compile(r"\ufffd|Ã[\x80-\xbf]|Ð[\x80-\xbf]|â€[™œ”]")

_LATIN_EXTRA = (
    ("ł", "l"), ("ß", "ss"), ("ø", "o"), ("đ", "d"), ("æ", "ae"),
    ("œ", "oe"), ("ı", "i"), ("þ", "th"), ("ð", "d"),
)
_UMLAUT_DIGRAMS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ø": "oe"})
_CYRILLIC_FOLD = (
    ("ѣ", "е"), ("і", "и"), ("ї", "и"), ("є", "е"), ("ѳ", "ф"), ("ё", "е"),
    ("й", "и"), ("ґ", "г"), ("ы", "и"), ("ъ", ""), ("ь", ""),
    ("ѵ", "и"), ("ѷ", "и"), ("ѡ", "о"), ("ѧ", "я"), ("ꙗ", "я"),
    ("ꙋ", "у"), ("ѹ", "у"), ("ѯ", "кс"),
)
_CYRILLIC_TO_LATIN = str.maketrans(
    "АВЕКМНОРСТУХІЈЅаекморстухіјѕ",
    "ABEKMHOPCTYXIJSaekmopctyxijs",
)
_LATIN_TO_CYRILLIC = str.maketrans({
    "a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х", "y": "у",
    "k": "к", "m": "м", "t": "т", "h": "н", "b": "в", "i": "и",
})
_MIXED_SCRIPT_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ɏ][А-Яа-яЁёѣієїѳґ]|[А-Яа-яЁёѣієїѳґ][A-Za-zÀ-ÖØ-öø-ɏ]")
_CYRILLIC_RE = re.compile(r"[а-яА-ЯЁёѣієїѳґ]")
_LATIN_ONLY_RE = re.compile(r"[dfgilnqrvwzß-ɏ]", re.I)

_LATIN_US_RE = re.compile(r"^([a-z]{3,}?)(?:us|i|o|um)$")
_SLAVIC_LATIN_ADJ_RE = re.compile(r"^([a-z]{3,}(?:sk|ck))(?:iego|iej|iemu|ich|imi|im|ie|i|a|e|o)$")
_SLAVIC_CYR_ADJ_RE = re.compile(r"^([а-я]{3,}(?:ск|цк))(?:ии|ая|ого|аго|ои|ою|ую|ие|их|ими|ому|ее|еи|а|и|е|о)$")
_POLISH_FLEETING = (
    (re.compile(r"^(.{2,})rzec$"), r"\1rc"),
    (re.compile(r"^(.{3,})iec$"), r"\1c"),
    (re.compile(r"^(.{2,}z)ec$"), r"\1c"),
    (re.compile(r"^(.{2,})cien$"), r"\1tni"),
    (re.compile(r"^(.{2,})dzien$"), r"\1dni"),
    (re.compile(r"^(.{3,})ien$"), r"\1ni"),
    (re.compile(r"^(.{2,})ciol$"), r"\1tl"),
    (re.compile(r"^(.{2,})iol$"), r"\1l"),
)
_SHORT_CYR_ADJ_RE = re.compile(r"^([а-я]{2,})(?:ии|ои|ая|ое|ие|ия|аго|ого|его|ую|ою|ому|ему|им|их|ими|а|у|и)$")
_SHORT_LAT_ADJ_RE = re.compile(r"^([a-z]{2,})(?:a|e|i|y|ej|ou|ym|ych|ymi|eho|emu|ego)$")
_WORD_RE = re.compile(r"[^\s,;:/|]+")


def _clean_editorial(text: str) -> str:
    """Drop `[sic]` and keep inner letters of `[tentative: a]`."""
    return _EDITOR_NOTE_RE.sub(lambda m: m.group(1) or "", text)


def fold_token(text: str, *, cyrillic_hint: bool = False) -> str:
    """Fold a word token into normalized lowercase script form."""
    s = _clean_editorial(text).strip()
    if not s:
        return ""
    if _MIXED_SCRIPT_RE.search(s):
        if cyrillic_hint and not _LATIN_ONLY_RE.search(s):
            s = s.lower().translate(_LATIN_TO_CYRILLIC)
        else:
            s = s.translate(_CYRILLIC_TO_LATIN)
    low = s.casefold()
    if _CYRILLIC_RE.search(low):
        for old, new in _CYRILLIC_FOLD:
            low = low.replace(old, new)
        return re.sub(r"[^а-яa-z0-9]", "", low)
    for old, new in _LATIN_EXTRA:
        low = low.replace(old, new)
    nfkd = unicodedata.normalize("NFKD", low)
    return re.sub(r"[^a-z0-9]", "", "".join(ch for ch in nfkd if not unicodedata.combining(ch)))


def expand_term_forms(raw_term: str) -> list[str]:
    """Generate normalized morphological/orthographic variants for one query term."""
    term = raw_term.strip()
    if not term:
        return []
    is_cyr = bool(_CYRILLIC_RE.search(term))
    base = fold_token(term, cyrillic_hint=is_cyr)
    if not base:
        return []
    forms: list[str] = [base]

    def add(v: str) -> None:
        if v and len(v) >= 2 and v not in forms:
            forms.append(v)

    if not is_cyr:
        # German/Danish umlaut digram expansion (Böhm <-> Boehm, Müller <-> Mueller)
        digram = fold_token(term.casefold().translate(_UMLAUT_DIGRAMS))
        add(digram)
        for pair_from, pair_to in (("ae", "a"), ("oe", "o"), ("ue", "u")):
            if pair_from in base:
                add(base.replace(pair_from, pair_to))
        # Latin -us/-i/-o/-um case declension (Petrus <-> Petri, Olaus <-> Olai)
        if base.endswith("us") and len(base) >= 5 and not base.endswith(("kraus", "klaus")):
            stem = base[:-2]
            for end in ("i", "o", "um"):
                add(stem + end)
        # Polish fleeting vowels (Krawiec -> Krawca / Krawcowi)
        for pat, repl in _POLISH_FLEETING:
            if pat.match(base):
                fstem = pat.sub(repl, base)
                for end in ("a", "owi", "em", "u", "e", "y", "i", "owa", "owna"):
                    add(fstem + end)
        # Slavic Latin-script adjectival surname endings (-ski/-ska/-skiego...)
        m_adj = _SLAVIC_LATIN_ADJ_RE.match(base)
        if m_adj:
            stem = m_adj.group(1)
            for end in ("i", "a", "e", "iego", "iej", "iemu", "im", "ich", "o"):
                add(stem + end)
        # Short adjectival forms (Malý -> Malá)
        if term.casefold().endswith(("ý", "y")) and len(base) <= 5:
            stem = base[:-1]
            if len(stem) >= 3:
                for end in ("a", "e", "i", "y", "ej", "ou", "ego", "eho"):
                    add(stem + end)
    else:
        # Slavic Cyrillic adjectival surname endings (-ский/-ская/-ского...)
        m_cadj = _SLAVIC_CYR_ADJ_RE.match(base)
        if m_cadj:
            stem = m_cadj.group(1)
            for end in ("ии", "ая", "ого", "аго", "ому", "ои", "ою", "ую", "им", "их", "ие", "а", "и"):
                add(stem + end)
        # Short Cyrillic adjectival names (Белый -> Белая / Белаго; Білий -> Біла)
        if term.casefold().endswith(("ый", "ий", "ой", "ая")) and len(base) >= 4:
            stem = base[:-2]
            if len(stem) >= 3:
                for end in ("ии", "ои", "ая", "аго", "ого", "его", "а", "у", "и"):
                    add(stem + end)
        # Марья <-> Марія, Илья <-> Илія
        if "ья" in term.casefold():
            add(fold_token(term.casefold().replace("ья", "ия"), cyrillic_hint=True))
        if "ия" in base:
            add(base.replace("ия", "я"))
    return forms


def _levenshtein(a: str, b: str, limit: int) -> int:
    """Bounded Levenshtein distance returning > limit early when exceeded."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    if a == b:
        return 0
    if limit == 0:
        return 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * len(b)
        row_min = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr[j] = val
            if val < row_min:
                row_min = val
        if row_min > limit:
            return limit + 1
        prev = curr
    return prev[-1]


def _gap_regex(raw_word: str, *, cyrillic_hint: bool) -> re.Pattern[str] | None:
    """Compile a gap-tolerant regex for words containing `[illegible]`, `[?]`, `___`, etc."""
    if not _GAP_TOKEN_RE.search(raw_word):
        return None
    parts = _GAP_TOKEN_RE.split(raw_word)
    folded_parts = [fold_token(p, cyrillic_hint=cyrillic_hint) for p in parts]
    if sum(len(p) for p in folded_parts) < 2:
        return None
    regex_str = "^" + ".{1,8}".join(re.escape(p) for p in folded_parts) + "$"
    return re.compile(regex_str)


def extract_page_lines(path: Path, *, json_fields: tuple[str, ...] = ()) -> dict[str, Any]:
    """Extract normalized line list and metadata from PAGE XML, ALTO XML, JSON, TXT, or MD."""
    suffix = path.suffix.lower()
    raw_bytes = path.read_bytes()
    text = raw_bytes.decode("utf-8", errors="replace")
    warnings: list[str] = []
    source_image: str | None = None
    lines: list[str] = []

    if _LOGIN_WALL_RE.search(text[:4096]) and "<html" in text[:4096].lower():
        warnings.append("login_or_error_page_saved_as_text")
        return {"path": str(path), "format": "html_error", "lines": [], "source_image": None, "warnings": warnings}
    if _MOJIBAKE_RE.search(text[:8192]):
        warnings.append("possible_mojibake_encoding")

    if suffix == ".xml":
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            warnings.append(f"xml_parse_error:{exc}")
            return {"path": str(path), "format": "xml_invalid", "lines": [], "source_image": None, "warnings": warnings}
        tag_low = root.tag.lower()
        if "alto" in tag_low:
            fmt = "alto_xml"
            for fn in root.iter():
                if fn.tag.lower().endswith("filename") and fn.text:
                    source_image = fn.text.strip()
                    break
            for tl in root.iter():
                if tl.tag.lower().endswith("textline"):
                    toks: list[str] = []
                    for el in tl:
                        el_low = el.tag.lower()
                        if el_low.endswith("string"):
                            c = el.attrib.get("SUBS_CONTENT") or el.attrib.get("CONTENT") or ""
                            if c:
                                toks.append(c)
                    if toks:
                        lines.append(" ".join(toks))
        else:
            fmt = "page_xml"
            for pg in root.iter():
                if pg.tag.lower().endswith("page") and pg.attrib.get("imageFilename"):
                    source_image = pg.attrib["imageFilename"]
                    break
            for tl in root.iter():
                if not tl.tag.lower().endswith("textline"):
                    continue
                line_text = ""
                for child in tl:
                    if child.tag.lower().endswith("textequiv"):
                        for uni in child:
                            if uni.tag.lower().endswith("unicode") and uni.text:
                                line_text = uni.text
                                break
                # Include Transkribus `custom="abbrev {expansion:...}"` forms alongside line text
                custom = tl.attrib.get("custom") or ""
                expansions: list[str] = []
                for ab_m in _ABBREV_CUSTOM_RE.finditer(custom):
                    exp_m = re.search(r"expansion\s*:\s*([^;]+)", ab_m.group(1), re.I)
                    if exp_m:
                        expansions.append(exp_m.group(1).strip())
                if expansions:
                    line_text = f"{line_text} {' '.join(expansions)}".strip()
                if line_text.strip():
                    lines.append(line_text.strip())
    elif suffix == ".json":
        fmt = "json"
        try:
            obj = json.loads(text)
        except ValueError as exc:
            warnings.append(f"json_parse_error:{exc}")
            return {"path": str(path), "format": "json_invalid", "lines": [], "source_image": None, "warnings": warnings}
        wanted = set(json_fields) or {"text", "lines", "transcript", "transcription", "content", "ocr_text"}

        def _collect(node: Any) -> None:
            if isinstance(node, str):
                lines.extend(ln for ln in node.splitlines() if ln.strip())
            elif isinstance(node, list):
                for item in node:
                    _collect(item)
            elif isinstance(node, dict):
                for k, v in node.items():
                    if k in wanted or isinstance(v, (dict, list)):
                        if isinstance(v, str) and k in wanted:
                            lines.extend(ln for ln in v.splitlines() if ln.strip())
                        elif isinstance(v, (dict, list)):
                            _collect(v)

        _collect(obj)
    else:
        fmt = "markdown" if suffix == ".md" else "txt"
        lines = [ln for ln in text.splitlines() if ln.strip()]

    if not lines:
        warnings.append("empty_page_text")
    return {
        "path": str(path),
        "format": fmt,
        "lines": lines,
        "source_image": source_image,
        "warnings": warnings,
    }


def _extract_tokens_with_wraps(lines: list[str]) -> list[dict[str, Any]]:
    """Build line-indexed token stream including hyphenated and unhyphenated line wraps."""
    tokens: list[dict[str, Any]] = []
    cleaned_lines = [_LINE_NUM_RE.sub("", ln).strip() for ln in lines]

    for idx, line in enumerate(cleaned_lines, 1):
        words = _WORD_RE.findall(line)
        for w in words:
            tokens.append({"raw": w, "line": idx, "kind": "word"})
        # Line-wrap join with next line
        if idx < len(cleaned_lines) and words:
            next_line = cleaned_lines[idx]
            next_words = _WORD_RE.findall(next_line)
            if next_words:
                last_w = words[-1]
                first_next = next_words[0]
                is_hyphen = bool(_TRAILING_HYPHEN_RE.search(last_w) or _LEADING_HYPHEN_RE.search(first_next))
                joined = _TRAILING_HYPHEN_RE.sub("", last_w) + _LEADING_HYPHEN_RE.sub("", first_next)
                tokens.append({
                    "raw": joined,
                    "line": idx,
                    "kind": "hyphen_wrap" if is_hyphen else "unhyphen_wrap",
                })
    return tokens


def _match_group_against_tokens(
    variants: list[str],
    tokens: list[dict[str, Any]],
    *,
    max_edits: int | None,
) -> list[dict[str, Any]]:
    """Return matches for one `--term` group (list of `|`-separated alternatives)."""
    expanded: list[tuple[str, bool]] = []
    seen_f: set[str] = set()
    for alt in variants:
        is_cyr = bool(_CYRILLIC_RE.search(alt))
        for form in expand_term_forms(alt):
            if form not in seen_f:
                seen_f.add(form)
                expanded.append((form, is_cyr))
    if not expanded:
        return []

    hits: list[dict[str, Any]] = []
    for tok in tokens:
        raw = tok["raw"]
        kind = tok["kind"]
        best: dict[str, Any] | None = None
        for form, is_cyr in expanded:
            tol = (0 if len(form) <= 4 else len(form) // 4) if max_edits is None else max_edits
            if kind == "unhyphen_wrap":
                # Unhyphenated line wraps require exact match to prevent false positives
                tol = 0
            gap_pat = _gap_regex(raw, cyrillic_hint=is_cyr)
            if gap_pat is not None:
                if gap_pat.match(form):
                    cand = {"line": tok["line"], "raw": raw, "matched": form, "match_type": "gap", "score": 60}
                    if best is None or cand["score"] > best["score"]:
                        best = cand
                continue

            folded = fold_token(raw, cyrillic_hint=is_cyr)
            if not folded:
                continue
            if folded == form:
                score = 100 if kind == "word" else (90 if kind == "hyphen_wrap" else 75)
                mtype = "exact" if kind == "word" else kind
                cand = {"line": tok["line"], "raw": raw, "matched": form, "match_type": mtype, "score": score}
            elif tol > 0 and _levenshtein(folded, form, tol) <= tol:
                dist = _levenshtein(folded, form, tol)
                cand = {
                    "line": tok["line"],
                    "raw": raw,
                    "matched": form,
                    "match_type": f"fuzzy({dist})",
                    "score": max(50, 88 - dist * 12),
                }
            elif len(form) >= 4 and form in folded and kind == "word":
                cand = {"line": tok["line"], "raw": raw, "matched": form, "match_type": "substring", "score": 55}
            else:
                continue
            if best is None or cand["score"] > best["score"]:
                best = cand
        if best is not None:
            hits.append(best)
    return hits


def collect_files(paths: list[Path], *, recursive: bool = True, include_notes: bool = False) -> list[Path]:
    allowed = SUPPORTED_SUFFIXES | (NOTE_SUFFIXES if include_notes else frozenset())
    found: list[Path] = []
    for p in paths:
        if p.is_file():
            found.append(p)
        elif p.is_dir():
            iterator = p.rglob("*") if recursive else p.glob("*")
            for child in sorted(iterator):
                if child.is_file() and child.suffix.lower() in allowed:
                    found.append(child)
    return found


def search_corpus(
    paths: list[Path],
    terms: list[str],
    *,
    min_terms: int | None = None,
    max_edits: int | None = None,
    recursive: bool = True,
    include_notes: bool = False,
    top: int | None = None,
    json_fields: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Search local HTR/OCR page files for one or more `--term` groups (pipe-separated variants)."""
    term_groups = [[alt.strip() for alt in t.split("|") if alt.strip()] for t in terms if t.strip()]
    if not term_groups:
        raise ValueError("At least one non-empty --term is required")
    req_terms = len(term_groups) if min_terms is None else max(1, min(min_terms, len(term_groups)))

    files = collect_files(paths, recursive=recursive, include_notes=include_notes)
    matches: list[dict[str, Any]] = []
    page_warnings: dict[str, list[str]] = {}

    for fpath in files:
        page = extract_page_lines(fpath, json_fields=json_fields)
        if page["warnings"]:
            page_warnings[str(fpath)] = page["warnings"]
        if not page["lines"]:
            continue
        tokens = _extract_tokens_with_wraps(page["lines"])
        group_hits: dict[str, list[dict[str, Any]]] = {}
        for raw_term, variants in zip(terms, term_groups):
            gh = _match_group_against_tokens(variants, tokens, max_edits=max_edits)
            if gh:
                group_hits[raw_term] = gh
        if len(group_hits) < req_terms:
            continue

        # Score: sum of best hit per group + proximity bonus when terms share same/adjacent lines
        best_per_group = [max(gh, key=lambda h: h["score"]) for gh in group_hits.values()]
        total_score = sum(h["score"] for h in best_per_group)
        if len(group_hits) >= 2:
            line_sets = [{h["line"] for h in gh} for gh in group_hits.values()]
            min_dist = min(
                abs(a - b)
                for i in range(len(line_sets))
                for j in range(i + 1, len(line_sets))
                for a in line_sets[i]
                for b in line_sets[j]
            )
            if min_dist == 0:
                total_score += 30
            elif min_dist <= 2:
                total_score += 15

        matches.append({
            "file": str(fpath),
            "format": page["format"],
            "source_image": page["source_image"],
            "terms_matched": len(group_hits),
            "score": total_score,
            "hits": {k: sorted(v, key=lambda h: (-h["score"], h["line"]))[:5] for k, v in group_hits.items()},
        })

    matches.sort(key=lambda m: (-m["terms_matched"], -m["score"], m["file"]))
    total_matches = len(matches)
    shown = matches[:top] if (top is not None and top > 0) else matches
    return {
        "files_scanned": len(files),
        "terms": terms,
        "min_terms": req_terms,
        "total_matches": total_matches,
        "shown_matches": len(shown),
        "matches": shown,
        "page_warnings": page_warnings,
    }


def evaluate_known_canary(
    paths: list[Path],
    known_csv: Path,
    *,
    max_edits: int | None = None,
    recursive: bool = True,
    include_notes: bool = False,
) -> dict[str, Any]:
    """Benchmark HTR/OCR recall against visually verified `(file, term)` ground-truth pairs."""
    files = collect_files(paths, recursive=recursive, include_notes=include_notes)
    by_name: dict[str, list[Path]] = {}
    for f in files:
        by_name.setdefault(f.name.lower(), []).append(f)
        by_name.setdefault(str(f).lower(), []).append(f)

    rows: list[dict[str, Any]] = []
    with known_csv.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            fref = str(row.get("file") or "").strip()
            term = str(row.get("term") or "").strip()
            if not fref or not term:
                continue
            cands = by_name.get(fref.lower()) or by_name.get(Path(fref).name.lower()) or []
            if not cands:
                rows.append({"file": fref, "term": term, "found": False, "reason": "file_not_in_corpus"})
                continue
            res = search_corpus([cands[0]], [term], max_edits=max_edits, recursive=False, include_notes=True)
            found = res["total_matches"] > 0
            rows.append({
                "file": str(cands[0]),
                "term": term,
                "found": found,
                "reason": "matched" if found else "missed_by_htr_search",
            })

    total = len(rows)
    found_n = sum(1 for r in rows if r["found"])
    recall = round(found_n / total, 4) if total else 0.0
    return {
        "known_csv": str(known_csv),
        "total_known": total,
        "found": found_n,
        "missed": total - found_n,
        "recall": recall,
        "cases": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="Files or directories with PAGE XML, ALTO XML, JSON, or TXT text")
    parser.add_argument("--term", action="append", default=[], help="Search term (separate variants with '|'; repeat for AND terms)")
    parser.add_argument("--known", type=Path, default=None, help="CSV with columns file,term to test recall on visually verified entries")
    parser.add_argument("--min-terms", type=int, default=None, help="Minimum distinct --term groups required per page")
    parser.add_argument("--max-edits", type=int, default=None, help="Edit-distance tolerance (default: 0 for <=4 chars, else len//4)")
    parser.add_argument("--include-notes", action="store_true", help="Also scan Markdown (.md) notes")
    parser.add_argument("--no-recursive", action="store_true", help="Do not recurse into subdirectories")
    parser.add_argument("--top", type=int, default=20, help="Show top N ranked pages (default 20)")
    parser.add_argument("--locations", action="store_true", help="Print line numbers and matched tokens")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args(argv)

    if args.known is not None:
        report = evaluate_known_canary(
            args.paths,
            args.known,
            max_edits=args.max_edits,
            recursive=not args.no_recursive,
            include_notes=args.include_notes,
        )
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print(
                f"HTR Recall Canary: {report['found']}/{report['total_known']} found "
                f"(recall={report['recall']:.0%})"
            )
            for c in report["cases"]:
                tag = "PASS" if c["found"] else "MISS"
                print(f"  [{tag}] {c['term']} in {c['file']} ({c['reason']})")
        return 0 if report["missed"] == 0 else 1

    if not args.term:
        parser.error("Provide at least one --term or --known CSV")

    report = search_corpus(
        args.paths,
        args.term,
        min_terms=args.min_terms,
        max_edits=args.max_edits,
        recursive=not args.no_recursive,
        include_notes=args.include_notes,
        top=args.top,
    )
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    print(
        f"HTR Search: scanned {report['files_scanned']} file(s), "
        f"matched {report['total_matches']} (showing {report['shown_matches']})"
    )
    for m in report["matches"]:
        img_note = f" [img={m['source_image']}]" if m.get("source_image") else ""
        print(f"- {m['file']}{img_note} (score={m['score']}, terms={m['terms_matched']}/{len(args.term)})")
        if args.locations:
            for term, hlist in m["hits"].items():
                summary = ", ".join(f"L{h['line']}:{h['raw']}({h['match_type']})" for h in hlist[:3])
                print(f"    {term}: {summary}")
    if report["page_warnings"]:
        print(f"Warnings on {len(report['page_warnings'])} file(s): " + ", ".join(sorted(report["page_warnings"])[:5]))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
