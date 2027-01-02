"""Zero-PII and secret leak scanner for genealogy-harness source trees, git history, and build artifacts."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import unicodedata
import zipfile

SKIP_DIRS = frozenset({".git", "__pycache__", ".venv", "build", "dist", ".pytest_cache", ".eggs"})
SKIP_SUFFIXES = frozenset({".pyc", ".pyo", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".ico", ".woff2"})

# Non-secret rules that may be suppressed on a specific line with `# pii-guard: allow`
ALLOWABLE_RULES = frozenset({
    "local_macos_home_path",
    "local_linux_home_path",
    "local_windows_home_path",
    "personal_email",
})

SECRET_RULES = frozenset({
    "github_personal_token",
    "github_fine_grained_token",
    "aws_access_key",
    "aws_sts_key",
    "openai_api_key",
    "anthropic_api_key",
    "google_api_key",
    "google_oauth_token",
    "jwt_token",
    "http_cookie_header",
    "us_ssn",
    "slack_token",
    "bearer_token",
    "private_key_block",
    "url_embedded_credentials",
    "url_auth_query_param",
    "dna_kit_identifier",
})

_SAFE_EMAIL_DOMAINS = (
    "@users.noreply.github.com",
    "@example.com",
    "@example.org",
    "@example.net",
    "@localhost",
)
_NON_EMAIL_TLDS = frozenset({
    "md", "py", "js", "ts", "json", "txt", "yml", "yaml", "toml", "html", "css",
    "ged", "csv", "xml", "sql", "sh", "jpg", "jpeg", "png", "pdf", "svg", "whl",
})

BUILTIN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("local_macos_home_path", re.compile(r"/Users/[A-Za-z0-9._-]+/")),
    ("local_linux_home_path", re.compile(r"/home/[A-Za-z0-9._-]+/")),
    ("local_windows_home_path", re.compile(r"[A-Za-z]:\\{1,2}Users\\{1,2}[A-Za-z0-9._-]+\\{1,2}", re.IGNORECASE)),
    ("personal_email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("github_personal_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_grained_token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("aws_sts_key", re.compile(r"\bASIA[0-9A-Z]{16}\b")),
    ("openai_api_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("anthropic_api_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("google_oauth_token", re.compile(r"\bya29\.[A-Za-z0-9._-]{24,}\b")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("http_cookie_header", re.compile(r"(?i)^\s*(?:Set-Cookie|Cookie)\s*:\s*[^\n]{16,}")),
    ("us_ssn", re.compile(r"(?i)\b(?:ssn|social\s+security)\s*[:=#]?\s*\d{3}-\d{2}-\d{4}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{24,}={0,2}\b")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("url_embedded_credentials", re.compile(r"https?://[^/\s:@]{2,64}:[^/\s@]{4,128}@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    (
        "url_auth_query_param",
        re.compile(
            r"https?://[^\s\"'<>]*[?&](?:access_token|id_token|api_key|apikey|auth_token|session_?id|x-amz-signature|sig|token)=[A-Za-z0-9._~%-]{12,}",
            re.IGNORECASE,
        ),
    ),
    (
        "dna_kit_identifier",
        re.compile(
            r"\b(?:gedmatch(?:\s+kit)?|dna\s+kit(?:\s+(?:id|no\.?|number))?|ftdna\s+kit)\s*[:=#]?\s*[A-Z]{1,3}\d{5,9}\b",
            re.IGNORECASE,
        ),
    ),
)

# Common English/code words excluded when auto-exporting a private denylist from a family tree
_COMMON_WORDS = frozenset({
    "page", "park", "rich", "long", "hall", "hill", "wood", "west", "east", "north", "south",
    "king", "cook", "ward", "bell", "reed", "lane", "ford", "cole", "ross", "gray", "grey",
    "blue", "green", "brown", "black", "white", "young", "short", "small", "sharp", "cross",
    "stone", "grant", "clark", "smith", "jones", "baker", "mason", "price", "chase", "grace",
    "faith", "hope", "mark", "paul", "john", "mary", "anna", "rose", "jean", "jane", "case",
    "code", "data", "date", "file", "form", "from", "hand", "head", "home", "line", "link",
    "list", "lock", "love", "main", "male", "mask", "mass", "mill", "mode", "more", "name",
    "node", "note", "open", "pack", "part", "pass", "path", "plan", "port", "post", "push",
    "read", "real", "rice", "ring", "road", "root", "rule", "safe", "same", "save", "seed",
    "self", "send", "ship", "show", "side", "sign", "site", "size", "sort", "star", "step",
    "stop", "test", "text", "time", "tree", "true", "type", "unit", "user", "vale", "view",
    "void", "wait", "walk", "wall", "warn", "wave", "well", "wild", "will", "wing", "wire",
    "wise", "wolf", "word", "work", "year", "zero", "zone", "able", "adam", "alan", "alex",
    "alto", "base", "bear", "best", "bird", "bond", "born", "bush", "camp", "card", "carr",
    "cash", "clay", "cope", "cost", "dale", "dean", "dunn", "earl", "edge", "fair", "fine",
    "fish", "free", "full", "gage", "gale", "gill", "gold", "good", "gore", "hard", "hart",
    "head", "hood", "horn", "hunt", "hyde", "kent", "kerr", "kidd", "lamb", "land", "laws",
    "lean", "love", "lowe", "lynn", "mann", "mayo", "mead", "moon", "moss", "nash", "neal",
    "newt", "pace", "pain", "palm", "pape", "parr", "pate", "peak", "peck", "peel", "penn",
    "pike", "pitt", "pool", "pope", "post", "pratt", "pure", "race", "rain", "rand", "read",
    "reid", "rich", "rock", "root", "rowe", "rudd", "rush", "sage", "sale", "sand", "self",
    "shaw", "sims", "snow", "sole", "swan", "tate", "todd", "town", "true", "wade", "wall",
    "ware", "watt", "webb", "weed", "well", "wise", "york", "unknown", "living", "mother",
    "father", "child", "spouse", "person", "family", "branch", "source", "record", "census",
    "parish", "county", "state", "italy", "spain", "germany", "france", "ireland", "england",
    "mexico", "canada", "sweden", "poland", "california", "new", "york", "maria", "jose",
    "frank", "david", "james", "henry", "peter", "louis", "clara", "helen", "sarah", "laura",
    "alice", "grace", "emily", "julia", "elena", "marta", "carlo", "paolo", "marco", "mario",
    "simon", "lucas", "jacob", "isaac", "aaron", "barbara", "michael", "william", "richard",
    "charles", "thomas", "robert", "edward", "george", "joseph", "daniel", "samuel", "albert",
    "arthur", "walter", "martin", "victor", "ernest", "alfred", "harold", "howard", "donald",
    "andrew", "stephen", "patrick", "anthony", "vincent", "francis", "raymond", "lawrence",
    "benjamin", "nicholas", "theodore", "frederick", "alexander", "elizabeth", "margaret",
    "catherine", "patricia", "jennifer", "christine", "caroline", "dorothea", "frances",
    "virginia", "florence", "beatrice", "isabella", "teresa", "angela", "antonia", "rosa",
    "caterina", "giuseppe", "giovanni", "antonio", "francesco", "domenico", "salvatore",
    "pasquale", "vincenzo", "michele", "pietro", "luigi", "nicola", "angelo", "rocco",
    "johann", "heinrich", "friedrich", "wilhelm", "georg", "karl", "carl", "hans", "anna",
    # Suffixes, and surnames that are also code words, places or stock fixture names. Full names still match.
    "elder", "junior", "senior", "tochter",
    "button", "cantor", "colon", "foster", "german", "hesse", "jordan", "morales", "muller", "palermo", "patch",
    "quiet", "reading", "rhode", "rivera", "swift", "wales",
})


# Letters that NFKD leaves alone, which would otherwise split a name into fragments
_NON_DECOMPOSING = str.maketrans({"ß": "ss", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D"})


def fold_accents(text: str) -> str:
    """Fold Unicode accents/diacritics to ASCII base characters."""
    nfkd = unicodedata.normalize("NFKD", (text or "").translate(_NON_DECOMPOSING))
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _redact_match(rule: str, match: str) -> str:
    if rule in SECRET_RULES and len(match) > 12:
        return f"{match[:6]}...{match[-4:]}"
    return match


_WORD_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_CAMEL_PART_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|[0-9]|$)|[A-Z]?[a-z]+|[0-9]+")


# Single-token terms, plus multi-word phrases indexed by their first token
DenylistMatchers = tuple[dict[str, str], dict[str, list[tuple[tuple[str, ...], str]]]]


def _build_denylist_matchers(terms: list[str]) -> DenylistMatchers:
    """Build O(1) lookups for single tokens (word + camelCase) and punctuation-insensitive multi-word phrases."""
    single_map: dict[str, str] = {}
    phrases: dict[str, list[tuple[tuple[str, ...], str]]] = {}
    seen: set[tuple[str, ...]] = set()
    for raw in terms:
        term = raw.strip()
        folded = fold_accents(term)
        if len(folded) < 4:
            continue
        toks = tuple(t.lower() for t in _WORD_TOKEN_RE.findall(folded))
        if len(toks) == 1:
            single_map.setdefault(toks[0], term)
        elif toks and toks not in seen:
            seen.add(toks)
            phrases.setdefault(toks[0], []).append((toks, term))
    return single_map, phrases


def load_denylist(path: Path | None) -> DenylistMatchers | None:
    """Load private owner-local denylist terms (one literal term per line, # comments ignored)."""
    if path is None:
        return None
    if not path.is_file():
        raise FileNotFoundError(f"Denylist file not found: {path}")
    terms = [
        raw.strip()
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines()
        if raw.strip() and not raw.strip().startswith("#")
    ]
    return _build_denylist_matchers(terms) if terms else None


def _name_terms(people: list[dict]) -> set[str]:
    """Full names and uncommon surnames for everyone in the tree, living or deceased."""
    parsed: list[list[str]] = []
    for person in people:
        names = [person.get("name")]
        for alias in person.get("aliases") or []:
            names.append(alias.get("name") if isinstance(alias, dict) else alias)
        for raw in names:
            # "Marta Lindholm (Vance)" is filed under both the birth and the married name
            text = fold_accents(str(raw or ""))
            base = _WORD_TOKEN_RE.findall(re.sub(r"\([^)]*\)", " ", text))
            parsed.append(base)
            for extra in re.findall(r"\(([^)]*)\)", text):
                married = _WORD_TOKEN_RE.findall(extra)
                if base and len(married) == 1:
                    parsed.append([base[0], married[0]])
    as_first = Counter(toks[0].lower() for toks in parsed if len(toks) > 1)
    as_last = Counter(toks[-1].lower() for toks in parsed if len(toks) > 1)
    terms: set[str] = set()
    for toks in parsed:
        if len(toks) < 2:
            continue
        last = toks[-1].lower()
        # Skip bare given-name pairs ("Anna Maria"), but keep a surname that is only sometimes written first
        if len(last) < 3 or (len(toks) == 2 and as_first[last] > as_last[last]):
            continue
        terms.add(" ".join(toks))
        if as_first[last] > as_last[last]:
            continue
        terms.add(f"{toks[0]} {toks[-1]}")
        if len(last) >= 5 and toks[-1].isalpha() and toks[-1][0].isupper() and last not in _COMMON_WORDS:
            terms.add(toks[-1])
    return terms


_RECORD_NUMBER_RE = re.compile(r"\b[A-Za-z]{0,3}[0-9]{6,}\b")
_ARK_RE = re.compile(r"\b[A-Z0-9]{4}(?:-[A-Z0-9]{3,5}){1,3}\b")
_DATE_NUMBER_RE = re.compile(r"(?:1[5-9]|20)[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])")


def _record_terms(rows: list[dict]) -> set[str]:
    """Certificate, film, image and ark identifiers cited by private sources or searches."""
    terms: set[str] = set()
    for row in rows:
        text = json.dumps(row, ensure_ascii=False)
        for num in _RECORD_NUMBER_RE.findall(text):
            digits = num.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
            # Dates and round or repeated numbers are not identifying
            if not _DATE_NUMBER_RE.fullmatch(digits) and len(set(digits)) > 2:
                terms.add(num)
        # Ark groups mix letters and digits, unlike ordinary codes such as HTTP-403
        terms.update(a for a in _ARK_RE.findall(text) if re.search(r"[A-Z][0-9]|[0-9][A-Z]", a))
    return terms


def export_denylist_from_archive(archive_root: Path, out_path: Path) -> int:
    """Generate an owner-local denylist of names, person IDs and record numbers from a private archive."""
    terms: set[str] = set()
    cfg_path = archive_root / "archive.config.json"
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        # 1. Explicit archive-configured surnames, dialectal variants, publication/monograph patterns
        surnames_cfg = cfg.get("surnames") or {}
        for k, v in (surnames_cfg.get("canonical_map") or {}).items():
            for tok in (k, v):
                t = fold_accents(str(tok).strip())
                if len(t) >= 4 and t.lower() not in _COMMON_WORDS:
                    terms.add(t)
        for k, vals in (surnames_cfg.get("dialectal_variants") or {}).items():
            for tok in [k, *(vals if isinstance(vals, list) else [])]:
                t = fold_accents(str(tok).strip())
                if len(t) >= 4 and t.lower() not in _COMMON_WORDS:
                    terms.add(t)
        for hint_key in ("female_given_hints", "male_given_hints"):
            for tok in (surnames_cfg.get(hint_key) or []):
                t = fold_accents(str(tok).strip())
                if len(t) >= 5 and t.lower() not in _COMMON_WORDS:
                    terms.add(t)
        # 2. Perspectives, secondary roots, thin bio anchors, world anchors
        for p in cfg.get("perspectives") or []:
            if isinstance(p, dict) and p.get("id") and len(str(p["id"])) >= 4:
                terms.add(str(p["id"]))
        for sr in cfg.get("secondary_roots") or []:
            if isinstance(sr, dict):
                for field in ("root_id", "name"):
                    val = fold_accents(str(sr.get(field) or "").strip())
                    if len(val) >= 5 and val.lower() not in _COMMON_WORDS:
                        terms.add(val)
        for pid in cfg.get("thin_bio_anchors") or []:
            if len(str(pid)) >= 5:
                terms.add(str(pid))
        for w in cfg.get("worlds") or []:
            for aid in (w.get("anchors") or []):
                if len(str(aid)) >= 5 and str(aid).lower() not in _COMMON_WORDS:
                    terms.add(str(aid))

    tree_path = archive_root / "family/tree.json"
    if tree_path.is_file():
        tree = json.loads(tree_path.read_text(encoding="utf-8"))
        for p in tree.get("people", []):
            pid = str(p.get("id") or "").strip()
            # Include all multi-word/camelCase person IDs (almost never false-positive in code)
            if len(pid) >= 8 and re.search(r"[a-z][A-Z]", pid):
                terms.add(pid)
        terms |= _name_terms(tree.get("people", []))

    for rel, key in (("family/sources.json", "sources"), ("project/search-coverage.json", "entries")):
        path = archive_root / rel
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            terms |= _record_terms(data.get(key) or [] if isinstance(data, dict) else data)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    header = "# Auto-generated owner-local PII denylist (KEEP OUTSIDE PUBLIC REPOS)\n"
    out_path.write_text(header + "\n".join(sorted(terms, key=str.lower)) + "\n", encoding="utf-8")
    return len(terms)


def scan_text(
    relpath: str,
    text: str,
    extra_patterns: DenylistMatchers | None = None,
    *,
    skip_denylist: bool = False,
) -> list[dict[str, str | int]]:
    """Scan text for builtin path/email/secret leaks and optional private denylist matches."""
    findings: list[dict[str, str | int]] = []
    single_map, phrases = extra_patterns if extra_patterns else ({}, {})
    for lineno, line in enumerate(text.splitlines(), 1):
        has_allow = bool(re.search(r"pii-guard:\s*allow\b(?!-denylist)", line))
        has_allow_denylist = bool(re.search(r"pii-guard:\s*allow-denylist\b", line))
        for label, pat in BUILTIN_PATTERNS:
            if has_allow and label in ALLOWABLE_RULES:
                continue
            for m in pat.finditer(line):
                matched = m.group(0)
                if label == "personal_email":
                    lower_m = matched.lower()
                    tld = lower_m.rsplit(".", 1)[-1]
                    if tld in _NON_EMAIL_TLDS or any(lower_m.endswith(dom) for dom in _SAFE_EMAIL_DOMAINS):
                        continue
                findings.append(
                    {
                        "file": relpath,
                        "line": lineno,
                        "rule": label,
                        "match": _redact_match(label, matched),
                    }
                )
                break
        if extra_patterns and not skip_denylist and not has_allow_denylist:
            folded_line = fold_accents(line)
            seen_terms: set[str] = set()
            if single_map:
                for tok_m in _WORD_TOKEN_RE.finditer(folded_line):
                    tok = tok_m.group(0)
                    tok_low = tok.lower()
                    if tok_low in single_map and tok_low not in seen_terms:
                        seen_terms.add(tok_low)
                        findings.append(
                            {
                                "file": relpath,
                                "line": lineno,
                                "rule": f"denylist:{single_map[tok_low]}",
                                "match": tok,
                            }
                        )
                    else:
                        # Also check camelCase sub-tokens and suffix pairs (e.g. mariaSecretSurname -> SecretSurname)
                        parts = _CAMEL_PART_RE.findall(tok)
                        if len(parts) > 1:
                            for idx in range(len(parts)):
                                sub = parts[idx]
                                sub_low = sub.lower()
                                if len(sub_low) >= 4 and sub_low in single_map and sub_low not in seen_terms:
                                    seen_terms.add(sub_low)
                                    findings.append(
                                        {
                                            "file": relpath,
                                            "line": lineno,
                                            "rule": f"denylist:{single_map[sub_low]}",
                                            "match": sub,
                                        }
                                    )
                                if idx + 1 < len(parts):
                                    pair = sub + parts[idx + 1]
                                    pair_low = pair.lower()
                                    if pair_low in single_map and pair_low not in seen_terms:
                                        seen_terms.add(pair_low)
                                        findings.append(
                                            {
                                                "file": relpath,
                                                "line": lineno,
                                                "rule": f"denylist:{single_map[pair_low]}",
                                                "match": pair,
                                            }
                                        )
            if phrases:
                words = [m.group(0) for m in _WORD_TOKEN_RE.finditer(folded_line)]
                lowered = tuple(w.lower() for w in words)
                for idx, first in enumerate(lowered):
                    for toks, term in phrases.get(first, ()):
                        if term not in seen_terms and lowered[idx : idx + len(toks)] == toks:
                            seen_terms.add(term)
                            findings.append(
                                {
                                    "file": relpath,
                                    "line": lineno,
                                    "rule": f"denylist:{term}",
                                    "match": " ".join(words[idx : idx + len(toks)]),
                                }
                            )
    return findings


def _is_license_path(relpath: str) -> bool:
    name = Path(relpath).name.upper()
    return name in {"LICENSE", "LICENSE.TXT", "LICENSE.MD"}


def iter_repo_files(root: Path, *, staged_only: bool = False) -> list[Path]:
    """Return candidate text files in a repository."""
    if staged_only:
        out = subprocess.check_output(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
            cwd=root,
            text=True,
        )
        paths = [root / p for p in out.splitlines() if p.strip()]
        return [p for p in paths if p.suffix.lower() not in SKIP_SUFFIXES]
    files: list[Path] = []
    for p in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in p.parts):
            continue
        if p.is_file() and p.suffix.lower() not in SKIP_SUFFIXES:
            files.append(p)
    return files


def scan_staged(
    root: Path,
    *,
    denylist_path: Path | None = None,
    ignore_files: set[str] | None = None,
) -> list[dict[str, str | int]]:
    """Scan actual staged Git index blobs (`git show :path`), not working-tree bytes."""
    extra = load_denylist(denylist_path)
    ignored = ignore_files or set()
    out = subprocess.check_output(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=root,
        text=True,
    )
    findings: list[dict[str, str | int]] = []
    for rel in (line.strip() for line in out.splitlines() if line.strip()):
        if rel in ignored or Path(rel).suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            raw = subprocess.check_output(["git", "show", f":{rel}"], cwd=root)
            text = raw.decode("utf-8")
        except (subprocess.SubprocessError, UnicodeDecodeError):
            continue
        findings.extend(scan_text(rel, text, extra, skip_denylist=_is_license_path(rel)))
    return findings


def _github_actions_test_merge(root: Path) -> str | None:
    """Identify the transient merge used by Actions to test a pull request."""
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        return None
    try:
        if root.resolve() != Path(os.environ["GITHUB_WORKSPACE"]).resolve():
            return None
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        if os.environ.get("GITHUB_REF") != f"refs/pull/{event['number']}/merge":
            return None
        pr = event["pull_request"]
        base, head = pr["base"]["sha"], pr["head"]["sha"]
        commit, parents, committer, email, subject = subprocess.check_output(
            ["git", "show", "-s", "--format=%H%n%P%n%cn%n%ce%n%s", "HEAD"],
            cwd=root,
            encoding="utf-8",
            errors="replace",
        ).splitlines()
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        return None
    if (
        commit == os.environ.get("GITHUB_SHA")
        and parents.split() == [base, head]
        and (committer, email) == ("GitHub", "noreply@github.com")  # pii-guard: allow
        and subject == f"Merge {head} into {base}"
    ):
        return commit
    return None


def scan_history(
    root: Path,
    *,
    denylist_path: Path | None = None,
    rev_range: str | None = None,
) -> list[dict[str, str | int]]:
    """Scan git commits (authors, emails, messages) and blobs across `--all` or a specific `rev_range`."""
    extra = load_denylist(denylist_path)
    findings: list[dict[str, str | int]] = []
    rev_spec = rev_range.strip() if rev_range and rev_range.strip() else "--all"

    # 1. Commit metadata (author/committer name, email, subject, body)
    test_merge = _github_actions_test_merge(root)
    log_out = subprocess.check_output(
        ["git", "log", rev_spec, "--format=%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%s%n%b%x1e"],
        cwd=root,
        text=True,
        errors="replace",
    )
    for rec in log_out.split("\x1e"):
        fields = rec.strip("\r\n").split("\x1f", 5)
        if len(fields) != 6:
            continue
        sha, author, author_email, committer, committer_email, message = fields
        if sha == test_merge:
            # The hosting service injects these addresses into its test commit.
            # Check the names, message, parents, and blobs as usual.
            author_email = committer_email = ""
        body = f"{author} <{author_email}> / {committer} <{committer_email}> | {message}"
        findings.extend(scan_text(f"git-commit:{sha[:12]}", body, extra, skip_denylist=False))

    # 2. Reachable blobs in scope
    rev_out = subprocess.check_output(
        ["git", "rev-list", rev_spec, "--objects"],
        cwd=root,
        text=True,
        errors="replace",
    )
    seen_oids: set[str] = set()
    for line in rev_out.splitlines():
        parts = line.split(" ", 1)
        if len(parts) < 2:
            continue
        oid, relpath = parts[0], parts[1].strip()
        if not relpath or oid in seen_oids or Path(relpath).suffix.lower() in SKIP_SUFFIXES:
            continue
        seen_oids.add(oid)
        try:
            obj_type = subprocess.check_output(["git", "cat-file", "-t", oid], cwd=root, text=True).strip()
            if obj_type != "blob":
                continue
            raw = subprocess.check_output(["git", "cat-file", "-p", oid], cwd=root)
            if b"\x00" in raw[:4096]:
                continue
            text = raw.decode("utf-8")
        except (subprocess.SubprocessError, UnicodeDecodeError):
            continue
        findings.extend(scan_text(f"git-blob:{oid[:12]}:{relpath}", text, extra, skip_denylist=_is_license_path(relpath)))
    return findings


def scan_directory(
    root: Path,
    *,
    denylist_path: Path | None = None,
    staged_only: bool = False,
    ignore_files: set[str] | None = None,
) -> list[dict[str, str | int]]:
    if not root.exists():
        raise FileNotFoundError(f"Scan target does not exist: {root}")
    if staged_only:
        return scan_staged(root, denylist_path=denylist_path, ignore_files=ignore_files)
    extra = load_denylist(denylist_path)
    ignored = ignore_files or set()
    findings: list[dict[str, str | int]] = []
    for path in iter_repo_files(root, staged_only=False):
        rel = path.relative_to(root).as_posix()
        if rel in ignored:
            continue
        try:
            raw = path.read_bytes()
            if b"\x00" in raw[:4096]:
                continue
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        findings.extend(scan_text(rel, text, extra, skip_denylist=_is_license_path(rel)))
    return findings


def scan_wheel(wheel_path: Path, *, denylist_path: Path | None = None) -> list[dict[str, str | int]]:
    """Inspect a built .whl archive to guarantee zero private data enters published packages."""
    if not wheel_path.is_file():
        raise FileNotFoundError(f"Wheel file not found: {wheel_path}")
    extra = load_denylist(denylist_path)
    findings: list[dict[str, str | int]] = []
    with zipfile.ZipFile(wheel_path, "r") as zf:
        for name in zf.namelist():
            if name.endswith("/"):
                continue
            if Path(name).suffix.lower() in SKIP_SUFFIXES:
                continue
            try:
                raw = zf.read(name)
                if b"\x00" in raw[:4096]:
                    continue
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            findings.extend(scan_text(f"{wheel_path.name}:{name}", text, extra, skip_denylist=_is_license_path(name)))
    return findings


def scan_sdist(sdist_path: Path, *, denylist_path: Path | None = None) -> list[dict[str, str | int]]:
    """Inspect a built .tar.gz / .tgz source distribution for PII or secret leaks."""
    if not sdist_path.is_file():
        raise FileNotFoundError(f"Source distribution not found: {sdist_path}")
    extra = load_denylist(denylist_path)
    findings: list[dict[str, str | int]] = []
    with tarfile.open(sdist_path, "r:*") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            if Path(member.name).suffix.lower() in SKIP_SUFFIXES:
                continue
            fobj = tf.extractfile(member)
            if fobj is None:
                continue
            try:
                raw = fobj.read()
                if b"\x00" in raw[:4096]:
                    continue
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            findings.extend(
                scan_text(f"{sdist_path.name}:{member.name}", text, extra, skip_denylist=_is_license_path(member.name))
            )
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?", default=".", help="Directory, .whl, or .tar.gz file to scan")
    parser.add_argument(
        "--denylist",
        type=Path,
        default=None,
        help="Optional owner-local denylist file (kept outside public repo)",
    )
    parser.add_argument("--staged", action="store_true", help="Scan git-staged index blobs only (for pre-commit hooks)")
    parser.add_argument("--history", action="store_true", help="Scan reachable git commits and blobs")
    parser.add_argument(
        "--rev-range",
        default=None,
        help="Optional git revision range for --history (e.g. origin/main..HEAD); defaults to --all",
    )
    parser.add_argument(
        "--export-denylist",
        type=Path,
        default=None,
        help="Generate a rarity-filtered private denylist file from TARGET archive and exit",
    )
    args = parser.parse_args(argv)

    target = Path(args.target).expanduser().resolve()
    if not target.exists():
        sys.stderr.write(f"PII-GUARD ERROR: target does not exist: {target}\n")
        return 2

    if args.export_denylist is not None:
        count = export_denylist_from_archive(target, args.export_denylist.expanduser().resolve())
        print(f"Exported {count} rarity-filtered terms to {args.export_denylist}")
        return 0

    try:
        if args.history:
            findings = scan_history(target, denylist_path=args.denylist, rev_range=args.rev_range)
        elif target.is_file() and target.suffix == ".whl":
            findings = scan_wheel(target, denylist_path=args.denylist)
        elif target.is_file() and (target.name.endswith(".tar.gz") or target.suffix == ".tgz"):
            findings = scan_sdist(target, denylist_path=args.denylist)
        elif target.is_dir():
            findings = scan_directory(target, denylist_path=args.denylist, staged_only=args.staged)
        else:
            raw = target.read_bytes()
            text = raw.decode("utf-8", errors="replace")
            findings = scan_text(target.name, text, load_denylist(args.denylist), skip_denylist=_is_license_path(target.name))
    except (FileNotFoundError, OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"PII-GUARD ERROR: {exc}\n")
        return 2

    if findings:
        sys.stderr.write(f"PII-GUARD FAILED: {len(findings)} potential leak(s) detected:\n")
        for f in findings[:60]:
            sys.stderr.write(f"  - {f['file']}:{f['line']} [{f['rule']}] matched {f['match']!r}\n")
        if len(findings) > 60:
            sys.stderr.write(f"  ... and {len(findings) - 60} more.\n")
        return 1
    print(f"PII-GUARD PASS: 0 findings in {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
