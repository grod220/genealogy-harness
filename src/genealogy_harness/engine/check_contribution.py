"""Pre-integration epistemic and handoff checker for a research contribution folder."""

from __future__ import annotations

import argparse
from genealogy_harness.engine import integrity
from genealogy_harness.engine.search_log import negative_evidence_contradiction
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys


from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
ROOT = _resolve_archive_root()

CONSEQUENTIAL_PATTERNS = [
    re.compile(r"\b(?:parentage|new parent|parents?\s+(?:confirmed|established|accepted|added)|parent_of|child_of)\b", re.I),
    re.compile(r"\b(?:merge\s+person|person\s+merge|same\s+person|merged\s+identit)", re.I),
    re.compile(r"\b(?:accepted|documented|confirmed)\b.{0,40}\b(?:relationship|lineage|father|mother|parents?)\b", re.I),
]

TREE_DELTA_NAMES = ("proposed-delta.json", "delta.json", "patch.json")
UNPROMOTED_PARENT_STATUSES = ("candidate", "disputed", "provisional_identity")
try:
    from .integrity import (
        DISPUTED_READING,
        _CLAUSE_BREAK,
        _NEGATOR,
        has_disputed_reading,
    )
except ImportError:
    from integrity import (
        DISPUTED_READING,
        _CLAUSE_BREAK,
        _NEGATOR,
        has_disputed_reading,
    )

EXPLICIT_REVIEW = re.compile(r"^Second reading required(?:\s*:.*)?$", re.I | re.M)

SECOND_READING_PATTERNS = [
    re.compile(r"\bsecond\s+(?:source\s+)?read(?:ing|er)\b", re.I),
    re.compile(r"\bblind\s+(?:second\s+)?read(?:ing|er)\b", re.I),
    re.compile(r"\bindependent\s+(?:source\s+)?(?:review|reading|reader|verification)\b", re.I),
    re.compile(r"\btwo-reader\b", re.I),
]

PENDING_SECOND_READING_PATTERNS = [
    re.compile(r"second\s+(?:source\s+)?reading\s+(?:pending|needed|required|todo|not\s+yet)", re.I),
    re.compile(r"pending\s+(?:blind\s+)?second\s+read", re.I),
]

LITERAL_TOKEN_PATTERNS = [
    re.compile(r"--token\s+[0-9a-f]{24,64}\b", re.I),
    re.compile(r"claim[_\s-]+token(?:\*\*|\s)*:\s*`?[0-9a-f]{24,64}`?", re.I),
]

# Fields tree_patch auto-fills for add_coverage rows (id='auto' -> next COV-N, checked_date -> today).
COVERAGE_AUTOFILLED_FIELDS = frozenset({"id", "checked_date"})
HARDCODED_COV_ID_RE = re.compile(r"^COV-\d+$", re.I)
VALID_EVIDENCE_LEVELS = frozenset({"full_read", "sheet_triage", "unread", "unreadable"})
_OCR_ONLY_SCOPE_RE = re.compile(
    r"\b(?:ocr[- ]only|djvu\.txt\s+only|text[- ]layer\s+only|snippet\s+triage\s+only|index[- ]only|"
    r"no\s+page\s+images?\s+(?:read|opened|viewed|inspected)|no\s+pages?\s+(?:read|opened|viewed))\b",
    re.I,
)
_VISUAL_PAGE_READ_RE = re.compile(
    r"\b(?:visual(?:ly)?\s+(?:read|verified|inspected|checked)|(?:read|verified|inspected)\s+(?:the\s+)?page\s+images?)\b",
    re.I,
)
MARKDOWN_LINK_RE = re.compile(r"\[([^\]\n]*)\]\((<[^>\n]+>[^)\n]*|[^)\n]+)\)")


def coverage_row_problems(row, index, delta_name):
    """Mirror search_log.validate_registry for one add_coverage row (minus tree_patch auto-filled fields).

    Keeps `check_contribution` in parity with the schema `tree_patch.py` enforces at integration, so a
    delta cannot pass this pre-check and then fail on `missing fields: repository` under the claim.
    """
    from genealogy_harness.engine.search_log import REQUIRED_FIELDS as COV_REQUIRED, VALID_STATUSES as COV_STATUSES

    label = f"{delta_name}: add_coverage[{index}]"
    if not isinstance(row, dict):
        return [f"{label} is not an object"]
    problems = []
    cid = str(row.get("id") or "").strip()
    if cid and HARDCODED_COV_ID_RE.match(cid):
        problems.append(
            f"{label} uses hardcoded id '{cid}'; set \"id\": \"auto\" so concurrent OCC merges never collide"
        )
    missing = sorted((COV_REQUIRED - COVERAGE_AUTOFILLED_FIELDS) - row.keys())
    if missing:
        problems.append(f"{label} missing required field(s): {', '.join(missing)} (run `tree_patch.py --schema`)")
    status = row.get("status")
    if "status" in row and status not in COV_STATUSES:
        problems.append(f"{label} invalid status '{status}' (allowed: {', '.join(sorted(COV_STATUSES))})")
    ev_lvl = str(row.get("evidence_level") or "").strip().lower()
    if ev_lvl and ev_lvl not in VALID_EVIDENCE_LEVELS:
        problems.append(
            f"{label} invalid evidence_level '{row.get('evidence_level')}' "
            f"(allowed: {', '.join(sorted(VALID_EVIDENCE_LEVELS))})"
        )
    if ev_lvl == "full_read":
        scope_blob = f"{row.get('series') or ''} {row.get('scope') or ''} {row.get('notes') or ''}"
        if _OCR_ONLY_SCOPE_RE.search(scope_blob) and not _VISUAL_PAGE_READ_RE.search(scope_blob):
            problems.append(
                f"{label} claims evidence_level='full_read' while scope/series describes OCR/snippet/index-only "
                "screening without page inspection; downgrade to 'sheet_triage' or 'unread'"
            )
    if "names_checked" in row and (not isinstance(row["names_checked"], list) or not row["names_checked"]):
        problems.append(f"{label} names_checked must be a non-empty list")
    for field in ("repository", "locality", "series", "years", "scope", "run_id"):
        if field in row and not str(row[field]).strip():
            problems.append(f"{label} field '{field}' must be non-empty")
    from genealogy_harness.engine import search_log as _search_log

    _ctrl_check = getattr(_search_log, "missing_positive_control_error", None)
    if _ctrl_check is not None:
        ctrl_err = _ctrl_check(row)
        if ctrl_err:
            problems.append(f"{label} {ctrl_err}")
    return problems


def _markdown_destinations(text):
    for label, value in MARKDOWN_LINK_RE.findall(text):
        stripped = value.strip()
        if (
            re.fullmatch(r"[.\u2026?\s]+", label.strip())
            and "/" not in stripped
            and "." not in stripped
            and ":" not in stripped
            and len(stripped) <= 6
        ):
            continue
        match = re.fullmatch(
            r'''(<[^>\n]+>|[^\s]+)(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'))?[ \t]*''',
            stripped,
        )
        yield (match.group(1).strip("<>") if match else stripped)


def broken_local_links(run_dir, root=None):
    """Return broken relative Markdown links in a contribution folder (same rule as check_project.py).

    Absolute filesystem paths and URLs are out of scope, exactly as in the project-wide link check that
    otherwise only catches these at full-refresh closeout.
    """
    from urllib.parse import unquote, urlsplit

    scan_root = Path(root) if root is not None else ROOT
    problems = []
    for md in sorted(Path(run_dir).rglob("*.md")):
        try:
            text = md.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for value in _markdown_destinations(text):
            link = urlsplit(value)
            if link.scheme or link.netloc or not link.path or link.path.startswith("/"):
                continue
            target = md.parent / unquote(link.path)
            if target.exists():
                continue
            hint = ""
            stripped = unquote(link.path)
            while stripped.startswith("../"):
                stripped = stripped[3:]
            stripped = stripped.lstrip("./")
            if stripped and (scan_root / stripped).exists():
                suggestion = os.path.relpath(scan_root / stripped, md.parent).replace(os.sep, "/")
                if suggestion != link.path:
                    hint = f" (did you mean '{suggestion}'?)"
            else:
                parent = target.parent
                if parent.parent.is_dir() and not parent.exists():
                    near = sorted(p.name for p in parent.parent.iterdir() if p.is_dir() and p.name.startswith(parent.name))
                    if near:
                        hint = f" (folder '{parent.name}' not found; similar: {', '.join(near[:3])})"
            try:
                rel_md = md.relative_to(scan_root)
            except ValueError:
                rel_md = md
            problems.append(f"Broken local link in {rel_md}: {link.path}{hint}")
    return problems


_IA_ITEM_PAGE_RE = re.compile(
    r"archive\.org/(?:details|download|stream)/([a-z0-9._-]+)/.*?(?:page/(n?\d+)|_(\d{4})(?:_w\d+)?\.(?:jpg|jp2|png))",
    re.IGNORECASE,
)
_FS_ARK_IMG_RE = re.compile(r"familysearch\.org/ark:/61903/([0-9:a-zA-Z_-]+)", re.IGNORECASE)
_NS_REC_ID_RE = re.compile(r"archives\.novascotia\.ca/vital-statistics/([a-z]+)/?\?id=(\d+)", re.IGNORECASE)
_OCR_MIXED_SPOT_RE = re.compile(
    r"\b(?:ocr\s+(?:search|screen|scan|text)|djvu\.txt)\b",
    re.IGNORECASE,
)
UNCERTAIN_TOKEN_RE = re.compile(
    r"\[(?:\?[^\]\r\n]+|[^\]\r\n]+\|[^\]\r\n]+|illegible(?::[^\]\r\n]+)?)\]",
    re.IGNORECASE,
)
_QUOTE_TEXT_KEYS = ("quote", "literal_quote", "literal_reading", "transcription", "excerpt", "text")


def find_uncertain_tokens(text: str | None) -> list[str]:
    """Return unresolved inline paleography uncertainty markers (`[?word]`, `[A|B]`, `[illegible]`)."""
    return UNCERTAIN_TOKEN_RE.findall(str(text or ""))


def _record_uncertain_tokens(obj: dict) -> list[str]:
    found: list[str] = []
    for key in _QUOTE_TEXT_KEYS:
        val = obj.get(key)
        if isinstance(val, str):
            found.extend(find_uncertain_tokens(val))
    return list(dict.fromkeys(found))
_SECONDARY_ONLY_GRADES = frozenset({"secondary_compiled", "member_tree"})


def _source_page_locator_key(src: dict) -> str:
    """Return a page-specific locator key (never matching bare book URLs) or empty string."""
    blob = " ".join(str(src.get(k) or "") for k in ("url", "path", "citation", "notes"))
    m = _NS_REC_ID_RE.search(blob)
    if m:
        return f"ns:{m.group(1).lower()}:{m.group(2)}"
    m = _IA_ITEM_PAGE_RE.search(blob)
    if m:
        page = (m.group(2) or m.group(3) or "").lower().lstrip("0") or "0"
        return f"ia:{m.group(1).lower()}:{page}"
    m = _FS_ARK_IMG_RE.search(blob)
    if m:
        return f"fs:{m.group(1)}"
    return ""


def preverify_lint(patch: dict, root: Path | None = None, *, delta_name: str = "proposed-delta.json") -> tuple[list[str], list[str]]:
    """Deterministic pre-verifier lint catching duplicate sources, over-graded compilations, and OCR full-read overclaims.

    Returns `(blocking_issues, warnings)`.
    """
    import hashlib as _hashlib

    scan_root = Path(root) if root is not None else ROOT
    issues: list[str] = []
    warnings: list[str] = []
    if not isinstance(patch, dict):
        return issues, warnings

    # Load existing sources & manifest SHA-256 index
    sources_by_id: dict[str, dict] = {}
    existing_by_locator: dict[str, str] = {}
    existing_by_path: dict[str, str] = {}
    sources_path = scan_root / "family/sources.json"
    if sources_path.is_file():
        try:
            sdata = json.loads(sources_path.read_text(encoding="utf-8"))
            for s in sdata.get("sources") or []:
                if not isinstance(s, dict) or not s.get("id"):
                    continue
                sid = str(s["id"])
                sources_by_id[sid] = s
                loc_key = _source_page_locator_key(s)
                if loc_key and loc_key not in existing_by_locator:
                    existing_by_locator[loc_key] = sid
                spath = str(s.get("path") or "").strip()
                if spath and not spath.startswith(("http://", "https://")):
                    existing_by_path[spath] = sid
        except (OSError, ValueError):
            pass

    existing_sha_to_sid: dict[str, str] = {}
    manifest_path = scan_root / "project/private-evidence-manifest.json"
    if manifest_path.is_file() and existing_by_path:
        try:
            mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
            files_raw = mdata.get("files") if isinstance(mdata, dict) else None
            if isinstance(files_raw, dict):
                for rel_path, meta in files_raw.items():
                    if not isinstance(meta, dict):
                        continue
                    sha = str(meta.get("sha256") or "").strip().lower()
                    sid = existing_by_path.get(rel_path)
                    if sha and sid and sha not in existing_sha_to_sid:
                        existing_sha_to_sid[sha] = sid
            elif isinstance(files_raw, list):
                for meta in files_raw:
                    if not isinstance(meta, dict):
                        continue
                    rel_path = str(meta.get("path") or meta.get("rel_path") or meta.get("file") or "").strip()
                    sha = str(meta.get("sha256") or "").strip().lower()
                    sid = existing_by_path.get(rel_path)
                    if sha and sid and sha not in existing_sha_to_sid:
                        existing_sha_to_sid[sha] = sid
        except (OSError, ValueError):
            pass

    # Index newly added sources by ID/alias for relationship grade validation
    patch_sources: dict[str, dict] = {}
    for idx, src in enumerate(patch.get("add_sources") or []):
        if not isinstance(src, dict):
            continue
        for key_f in ("id", "alias"):
            sv = str(src.get(key_f) or "").strip()
            if sv:
                patch_sources[sv] = src

        # 1. Duplicate image SHA-256 (blocking)
        raw_path = str(src.get("path") or "").strip()
        if raw_path and not raw_path.startswith(("http://", "https://")):
            p_cand = Path(raw_path) if Path(raw_path).is_absolute() else (scan_root / raw_path)
            if p_cand.is_file():
                try:
                    file_sha = _hashlib.sha256(p_cand.read_bytes()).hexdigest().lower()
                except OSError:
                    file_sha = ""
                if file_sha and file_sha in existing_sha_to_sid:
                    dup_sid = existing_sha_to_sid[file_sha]
                    issues.append(
                        f"{delta_name}: add_sources[{idx}] image SHA-256 duplicates already-registered "
                        f"source {dup_sid} ({raw_path}); reuse {dup_sid} instead of adding a duplicate source"
                    )

        # 2. Duplicate page-level locator (warning)
        loc_key = _source_page_locator_key(src)
        if loc_key and loc_key in existing_by_locator:
            dup_sid = existing_by_locator[loc_key]
            warnings.append(
                f"{delta_name}: add_sources[{idx}] page locator ({loc_key}) matches existing source {dup_sid}; "
                f"verify whether this is a distinct entry on the same page or a duplicate source"
            )

    # 3. Over-graded relationship claims supported solely by secondary_compiled / member_tree sources (blocking)
    existing_rels_by_key: dict[tuple, dict] = {}
    tree_path_pre = scan_root / "family/tree.json"
    if tree_path_pre.is_file():
        try:
            _pre_tree = json.loads(tree_path_pre.read_text(encoding="utf-8"))
            for _er in (_pre_tree.get("relationships") or []):
                if not isinstance(_er, dict):
                    continue
                if _er.get("type") == "parent":
                    existing_rels_by_key[("parent", _er.get("parent"), _er.get("child"))] = _er
                else:
                    existing_rels_by_key[(_er.get("type"), *sorted((str(_er.get("person1") or ""), str(_er.get("person2") or ""))))] = _er
        except (OSError, ValueError):
            pass

    for op_name in ("add_relationships", "update_relationships"):
        for idx, rel in enumerate(patch.get(op_name) or []):
            if not isinstance(rel, dict):
                continue
            status = str(rel.get("status") or "").strip().lower()
            if status not in {"documented", "verified"}:
                continue
            raw_sids: list[str] = [
                str(s).strip()
                for s in (list(rel.get("sources") or []) + list(rel.get("add_sources") or []))
                if s
            ]
            if rel.get("source"):
                raw_sids.append(str(rel["source"]).strip())
            if op_name == "update_relationships":
                rt = rel.get("type", "parent")
                rkey = ("parent", rel.get("parent"), rel.get("child")) if rt == "parent" else (rt, *sorted((str(rel.get("person1") or ""), str(rel.get("person2") or ""))))
                ex_rel = existing_rels_by_key.get(rkey)
                if ex_rel:
                    for s in (ex_rel.get("sources") or []):
                        if s:
                            raw_sids.append(str(s).strip())
                    if ex_rel.get("source"):
                        raw_sids.append(str(ex_rel["source"]).strip())
            sids = list(dict.fromkeys(s for s in raw_sids if s))
            if sids:
                grades: list[str] = []
                for sid in sids:
                    sobj = patch_sources.get(sid) or sources_by_id.get(sid)
                    if isinstance(sobj, dict):
                        g = str(sobj.get("source_grade") or "").strip().lower()
                        if g:
                            grades.append(g)
                if grades and len(grades) == len(sids) and all(g in _SECONDARY_ONLY_GRADES for g in grades):
                    issues.append(
                        f"{delta_name}: {op_name}[{idx}] grades relationship '{status}' using only "
                        f"secondary_compiled/member_tree source(s) ({', '.join(sids)}); downgrade to 'candidate'/'likely' "
                        f"or cite a primary_original / primary_derivative source"
                    )
                uncertain_hits = _record_uncertain_tokens(rel) + find_uncertain_tokens(rel.get("notes"))
                for sid in sids:
                    sobj = patch_sources.get(sid) or sources_by_id.get(sid)
                    if isinstance(sobj, dict):
                        uncertain_hits.extend(_record_uncertain_tokens(sobj))
                if uncertain_hits:
                    uniq = ", ".join(dict.fromkeys(uncertain_hits))
                    issues.append(
                        f"{delta_name}: {op_name}[{idx}] grades relationship '{status}' while supporting "
                        f"transcription/quote still contains unresolved uncertainty marker(s) ({uniq}); "
                        "resolve the reading first or downgrade to 'likely'/'candidate'"
                    )
            # FRIC-575: Distinguish "entry names parent X" from "X is existing tree person Y" (runs even when no new sources are added).
            if str(rel.get("type") or "parent").strip().lower() == "parent":
                id_basis = str(rel.get("identity_basis") or "").strip().lower()
                if id_basis and id_basis not in {"direct_match", "inferred_same_person", "unlinked_name"}:
                    issues.append(
                        f"{delta_name}: {op_name}[{idx}] has invalid identity_basis='{id_basis}'; "
                        "must be one of direct_match, inferred_same_person, unlinked_name"
                    )
                elif id_basis in {"inferred_same_person", "unlinked_name"}:
                    issues.append(
                        f"{delta_name}: {op_name}[{idx}] grades parent edge '{status}' with "
                        f"identity_basis='{id_basis}'; naming a parent in one entry does not by itself "
                        "document identity with an existing person — downgrade to 'likely'/'strongly_supported' "
                        "or cite independent identifying proof and set identity_basis='direct_match'"
                    )
                elif not id_basis and rel.get("parent"):
                    # Check whether an already-existing parent's multi-token name is corroborated in the cited text/note
                    tree_path = scan_root / "family/tree.json"
                    if tree_path.is_file():
                        try:
                            if "_existing_people_cache" not in locals():
                                _t_obj = json.loads(tree_path.read_text(encoding="utf-8"))
                                _existing_people_cache = {
                                    str(p["id"]): str(p.get("name") or "")
                                    for p in (_t_obj.get("people") or [])
                                    if isinstance(p, dict) and p.get("id")
                                }
                        except (OSError, ValueError):
                            _existing_people_cache = {}
                        par_id = str(rel.get("parent") or "")
                        par_name = _existing_people_cache.get(par_id, "")
                        if par_name:
                            par_toks = [
                                t for t in re.findall(r"[^\W\d_]{3,}", par_name.lower())
                                if t not in {"mrs", "sir", "von", "van", "der", "den", "del", "the", "and"}
                            ]
                            if len(par_toks) >= 2:
                                ev_blob = " ".join(
                                    [
                                        str(rel.get("note") or ""),
                                        str(rel.get("append_note") or ""),
                                        *(
                                            " ".join(
                                                str((patch_sources.get(sid) or sources_by_id.get(sid) or {}).get(k) or "")
                                                for k in ("title", "review", "literal_quote", "notes")
                                            )
                                            for sid in sids
                                        ),
                                    ]
                                ).lower()
                                matched = [t for t in set(par_toks) if t in ev_blob]
                                if len(matched) < 2:
                                    warnings.append(
                                        f"{delta_name}: {op_name}[{idx}] links '{status}' parent edge to existing "
                                        f"person '{par_id}' ({par_name}) while note/cited source(s) match <2 name tokens "
                                        f"({matched or 'none'}); verify whether the entry literally identifies this person "
                                        "or merely names a namesake/partial name (FRIC-575: set identity_basis or explain linkage in note)"
                                    )

    # 3b. Block verified/documented person records whose own/cited quotes contain unresolved uncertainty markers
    for op_name in ("add_people", "update_people"):
        for idx, person in enumerate(patch.get(op_name) or []):
            if not isinstance(person, dict):
                continue
            status = str(person.get("status") or person.get("confidence") or "").strip().lower()
            if status not in {"documented", "verified"}:
                continue
            uncertain_hits = _record_uncertain_tokens(person)
            for sid in (list(person.get("sources") or []) + list(person.get("add_sources") or [])):
                sobj = patch_sources.get(str(sid).strip()) or sources_by_id.get(str(sid).strip())
                if isinstance(sobj, dict):
                    uncertain_hits.extend(_record_uncertain_tokens(sobj))
            if uncertain_hits:
                uniq = ", ".join(dict.fromkeys(uncertain_hits))
                issues.append(
                    f"{delta_name}: {op_name}[{idx}] grades person '{status}' while supporting "
                    f"transcription/quote still contains unresolved uncertainty marker(s) ({uniq}); "
                    "resolve the reading first or downgrade to 'likely'/'candidate'"
                )

    # 4. Full-read coverage row describing OCR/index search + spot check (warning)
    for idx, cov in enumerate(patch.get("add_coverage") or []):
        if not isinstance(cov, dict):
            continue
        ev_lvl = str(cov.get("evidence_level") or "").strip().lower()
        if ev_lvl == "full_read":
            blob = f"{cov.get('series') or ''} {cov.get('scope') or ''} {cov.get('notes') or ''}"
            if _OCR_MIXED_SPOT_RE.search(blob) and not _OCR_ONLY_SCOPE_RE.search(blob):
                warnings.append(
                    f"{delta_name}: add_coverage[{idx}] claims evidence_level='full_read' while referencing "
                    "OCR/djvu.txt search; ensure scope is strictly limited to visually read pages or use 'partial_band'"
                )

    return issues, warnings


def dry_run_delta_with_advisories(delta_path, root=None):
    """Run tree_patch dry-run and return `(error_text_or_none, proof_advisory_list)`."""
    from genealogy_harness.engine import tree_patch

    try:
        patch = json.loads(Path(delta_path).read_text(encoding="utf-8"))
        res = tree_patch.apply_patch(patch, root=Path(root) if root is not None else ROOT, dry_run=True)
        advisories = list(res.get("proof_advisory") or []) if isinstance(res, dict) else []
        return None, advisories
    except (OSError, ValueError, KeyError, TypeError) as error:
        return str(error), []


def dry_run_delta(delta_path, root=None):
    """Run the exact tree_patch validation used at integration (dry run, no claim). Return error text or None."""
    err, _ = dry_run_delta_with_advisories(delta_path, root=root)
    return err


def _active_claim_tokens(root):
    """Collect active claim token strings from git common dir without ever printing them."""
    tokens = set()
    try:
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"], cwd=root, text=True, stderr=subprocess.DEVNULL
        ).strip()
        common_dir = Path(common)
        if not common_dir.is_absolute():
            common_dir = (Path(root) / common_dir).resolve()
    except (OSError, subprocess.CalledProcessError):
        common_dir = Path(root) / ".git"
    claims_dir = common_dir / "agent-claims"
    if not claims_dir.is_dir():
        return tokens
    for claim_file in claims_dir.glob("*/claim.json"):
        try:
            rec = json.loads(claim_file.read_text(encoding="utf-8"))
            tok = str(rec.get("token") or "").strip()
            if len(tok) >= 16:
                tokens.add(tok)
        except (OSError, ValueError):
            continue
    return tokens


DISALLOWED_CONTRIBUTION_MEDIA_EXTS = frozenset({
    ".jpg", ".jpeg", ".png", ".jp2", ".pdf", ".tif", ".tiff", ".webp", ".djvu", ".gif", ".bmp",
})


def detect_disallowed_media_files(run_dir):
    """Return issue messages for binary scan/PDF files inside tracked research/contributions/ (FRIC-425)."""
    issues = []
    run_path = Path(run_dir)
    for p in sorted(run_path.rglob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() in DISALLOWED_CONTRIBUTION_MEDIA_EXTS:
            rel = p.relative_to(run_path).as_posix()
            issues.append(
                f"Tracked contribution folder contains private media binary '{rel}' (FRIC-425); "
                f"move raw scans/PDFs to documents/family-history/contributions/{run_path.name}/ "
                "(gitignored) and register via private_evidence.py"
            )
    return issues


def detect_leaked_claim_tokens(run_dir, root=None):
    """Return issue messages for tracked artifacts containing literal claim tokens (FRIC-364).

    Never includes the suspect token value in the returned issue string.
    """
    issues = []
    scan_root = Path(root) if root is not None else ROOT
    active_tokens = _active_claim_tokens(scan_root)
    for p in sorted(Path(run_dir).iterdir()):
        if not p.is_file() or p.suffix.lower() not in {".md", ".json", ".txt"}:
            continue
        try:
            content = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        matched_active = any(tok in content for tok in active_tokens)
        matched_pattern = any(pat.search(content) for pat in LITERAL_TOKEN_PATTERNS)
        if matched_active or matched_pattern:
            issues.append(
                f"Tracked artifact {p.name} contains a literal task-claim token credential (FRIC-364); "
                "redact it and keep runtime tokens in $AUTORESEARCH_TOKEN or untracked .cache/claim-token"
            )
    return issues


def extract_section(text, heading_regex):
    """Extract Markdown section body under a ## heading matching heading_regex."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^##\s+" + heading_regex, line, re.I):
            start = i + 1
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start, len(lines)):
        if re.match(r"^##\s+", lines[j]):
            end = j
            break
    return "\n".join(lines[start:end]).strip()


def extract_local_leads(leads_section):
    """Extract local lead IDs from the New leads section (table rows or bullets)."""
    if not leads_section:
        return []
    if re.search(r"\bnone\s+identified\b", leads_section, re.I):
        return []
    found = []
    for line in leads_section.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and not re.match(r"^\|\s*-+", stripped):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if not cells:
                continue
            first = re.sub(r"[`*]", "", cells[0]).strip()
            if first and first.lower() not in {"local lead id", "lead id", "id", "none", "none identified"}:
                if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{1,24}", first):
                    found.append(first)
        else:
            m = re.match(r"^[-*]\s+\*{0,2}`?([A-Za-z0-9][A-Za-z0-9_-]{1,24})`?\*{0,2}\s*[:—-]", stripped)
            if m:
                token = m.group(1)
                if token.lower() not in {"none", "note", "status", "state", "origin"}:
                    found.append(token)
    seen = []
    for item in found:
        if item not in seen:
            seen.append(item)
    return seen


def delta_requires_second_reading(delta_path):
    """Check structured changes that require an independent reading before integration."""
    patch = json.loads(delta_path.read_text(encoding="utf-8"))
    integrity.validate_shape(patch)
    return integrity.consequential(patch)


def receipt_status(run_dir, path):
    marker = run_dir / ".integrated.json"
    if not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("proposal_sha256"):
            return "legacy receipt without hash"
        if path and data.get("patch_file") == path.name:
            delta = json.loads(path.read_text(encoding="utf-8"))
            integrity.validate_shape(delta)
            if integrity.digest(delta) == data["proposal_sha256"] and integrity.counts(delta) == data.get("operation_counts"):
                return "matched"
    except (ValueError, OSError):
        pass
    return "invalid or changed proposal receipt"


def inspect_contribution(run_dir, *, validate_patch=False):
    """Analyze a contribution directory and return a structured readiness report.

    `validate_patch=True` additionally dry-runs every delta through `tree_patch.apply_patch` (the CLI
    default), guaranteeing a passing check cannot fail later under the integration claim.
    """
    run_dir = Path(run_dir)
    issues = []
    warnings = []

    if not run_dir.is_dir():
        return {"run_dir": str(run_dir), "ok": False, "issues": ["Contribution directory does not exist"], "warnings": []}

    report_path = run_dir / "report.md"
    if not report_path.is_file():
        return {"run_dir": str(run_dir), "ok": False, "issues": ["Missing report.md"], "warnings": []}

    text = report_path.read_text()
    if len(text.strip()) < 40:
        issues.append("report.md appears empty or stubbed")
    issues.extend(detect_disallowed_media_files(run_dir))
    issues.extend(detect_leaked_claim_tokens(run_dir))
    issues.extend(broken_local_links(run_dir))

    second_reading_file = run_dir / "second-reading.md"
    companion_second_text = second_reading_file.read_text() if second_reading_file.is_file() else ""
    combined_review_text = text + "\n" + companion_second_text

    leads_section = extract_section(text, r"(?:new\s+leads|leads)")
    proposed_section = extract_section(text, r"(?:proposed\s+knowledge\s+changes|changes\s+and\s+limits)")
    handoff_section = extract_section(text, r"handoff")
    outcome_section = extract_section(text, r"(?:outcome|summary|testimony\s+and\s+source)")

    if outcome_section is None:
        warnings.append("Missing ## Outcome (or short-intake ## Testimony and source) section")
    if handoff_section is None:
        warnings.append("Missing ## Handoff section")
    if leads_section is None:
        warnings.append("Missing ## New leads section (record 'None identified' if no leads arose)")

    local_leads = extract_local_leads(leads_section)
    dry_proof_advisories: list[str] = []

    check_text = (proposed_section or "") + "\n" + (outcome_section or "")
    delta_files = [run_dir / name for name in TREE_DELTA_NAMES if (run_dir / name).exists()]
    proposes_consequential = bool(EXPLICIT_REVIEW.search(text) or has_disputed_reading(proposed_section or ""))
    if len(delta_files) > 1:
        issues.append("Ambiguous contribution with multiple proposal files")
    for delta_path in delta_files:
        try:
            delta_obj = json.loads(delta_path.read_text(encoding="utf-8"))
            if isinstance(delta_obj, dict) and sum(integrity.counts(delta_obj).values()) == 0:
                warnings.append(f"{delta_path.name} has zero substantive operations (empty delta)")
            if delta_requires_second_reading(delta_path) or integrity.consequential(delta_obj, text):
                proposes_consequential = True
        except (OSError, ValueError) as error:
            issues.append(f"Cannot assess {delta_path.name}: {error}")
            continue
        try:
            cov_rows = json.loads(delta_path.read_text(encoding="utf-8")).get("add_coverage") or []
        except (OSError, ValueError, AttributeError):
            cov_rows = []
        for idx, cov_row in enumerate(cov_rows if isinstance(cov_rows, list) else []):
            issues.extend(coverage_row_problems(cov_row, idx, delta_path.name))
        # Already-integrated deltas would collide with their own canonical rows; only dry-run & lint pending ones.
        if validate_patch and receipt_status(run_dir, delta_path) != "matched":
            lint_issues, lint_warnings = preverify_lint(delta_obj, root=ROOT, delta_name=delta_path.name)
            issues.extend(lint_issues)
            warnings.extend(lint_warnings)
            dry_err, dry_advisories = dry_run_delta_with_advisories(delta_path)
            if dry_err:
                issues.append(f"{delta_path.name}: tree_patch dry run failed: {dry_err}")
            for adv in dry_advisories:
                if isinstance(adv, str) and adv.strip():
                    dry_proof_advisories.append(adv.strip())
                elif isinstance(adv, dict):
                    dry_proof_advisories.append(str(adv.get("message") or adv))
    if not delta_files:
        proposes_consequential |= any(p.search(check_text) for p in CONSEQUENTIAL_PATTERNS)
    has_companion_second_reading = second_reading_file.is_file() and len(companion_second_text.strip()) >= 40
    mentions_second_reading = has_companion_second_reading or any(
        p.search(combined_review_text) for p in SECOND_READING_PATTERNS
    )
    second_reading_pending = (not has_companion_second_reading) and any(
        p.search(text) for p in PENDING_SECOND_READING_PATTERNS
    )

    needs_second_reading = bool(
        proposes_consequential and (not mentions_second_reading or second_reading_pending)
    )
    review_error = None
    if proposes_consequential and delta_files:
        try:
            for df in delta_files:
                integrity.require_review(json.loads(df.read_text(encoding="utf-8")), run_dir)
            needs_second_reading = False
            mentions_second_reading = True
            second_reading_pending = False
        except (ValueError, OSError, AttributeError) as exc:
            review_error = str(exc)
            needs_second_reading = True
            second_reading_pending = True
    if needs_second_reading:
        warnings.append(
            "Consequential parentage, identity or search closure changes require an independent second reading"
        )

    evidence_files = sorted(
        str(p.relative_to(run_dir)) for p in run_dir.iterdir() if p.is_file() and p.name != "report.md"
    )
    cited_paths = sorted(set(re.findall(r"(?:documents|research|notes|archive|dna)/[^\s\)\]`\"'>]+", text)))

    # RFC-006 non-blocking proof-audit advisory: surface quote readiness, detached blank reviews, and dry-run advisories
    proof_advisory = list(dry_proof_advisories)
    if has_companion_second_reading:
        # Cross-model independence check: warn when author provider (from run_dir/run_id) matches Reviewer: provider
        if proposes_consequential:
            # One shared detector & author-hint helper with integrity.require_review, so this
            # pre-flight warning and the blocking gate at apply time never disagree.
            _detect_provider = integrity.detect_provider

            delta_obj = {}
            if delta_files:
                try:
                    loaded = json.loads(delta_files[0].read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        delta_obj = loaded
                except (OSError, ValueError):
                    pass
            # Accept the Verifier spelling too, exactly as integrity.require_review does.
            rev_match = re.search(
                r"(?im)^\s*(?:\*\*)?(?:reviewer|verifier)(?:\*\*)?\s*:\s*(.+)$", companion_second_text
            )
            author_prov = integrity.detect_author_provider(delta_obj, run_dir)
            reviewer_prov = _detect_provider(rev_match.group(1)) if rev_match else None
            if author_prov and reviewer_prov and author_prov == reviewer_prov and rev_match is not None:
                warnings.append(
                    f"Same-provider self-review detected in second-reading.md "
                    f"(author={author_prov}, Reviewer={rev_match.group(1).strip()!r}); "
                    f"consequential changes require an independent cross-model blind reviewer"
                )
        if not re.search(r'(?:literal\s+reading|verbatim|transcript|["“«][^"”»]{8,240}["”»])', companion_second_text, re.I):
            proof_advisory.append("second-reading.md has no detected verbatim quote or 'Literal Reading' section")
        sources_file = ROOT / "family/sources.json"
        if sources_file.is_file():
            try:
                for src in json.loads(sources_file.read_text(encoding="utf-8")).get("sources", []):
                    if f"contributions/{run_dir.name}/" in (src.get("path") or "") and not (src.get("review") or "").strip():
                        proof_advisory.append(
                            f"Source {src['id']} links to {run_dir.name} but has an empty sources.json review (detached second-reading)"
                        )
            except (OSError, ValueError):
                pass

    # Auto-ceiling advisory: nudge agents to record explicit frontier-ceilings.json entries
    # when a delta adds negative coverage for a person who now has >=2 negative repos or >=3 negative entries.
    ceiling_advisory = []
    if delta_files:
        neg_statuses = {"exhausted_negative", "gap_confirmed", "access_blocked"}
        added_neg_pids = set()
        added_ceil_pids = set()
        for delta_path in delta_files:
            try:
                patch = json.loads(delta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            from genealogy_harness.engine import epistemic as _epistemic
            from genealogy_harness.engine import tree_patch as _tp
            staged_sources_by_key: dict[str, dict] = {}
            if (ROOT / "family/sources.json").is_file():
                try:
                    for _s in json.loads((ROOT / "family/sources.json").read_text(encoding="utf-8")).get("sources", []):
                        if isinstance(_s, dict) and _s.get("id"):
                            staged_sources_by_key[str(_s["id"])] = _s
                except (OSError, ValueError):
                    pass
            for src_idx, src_row in enumerate(patch.get("add_sources", []) or []):
                if isinstance(src_row, dict):
                    if src_row.get("id") and str(src_row["id"]) != "auto":
                        staged_sources_by_key[str(src_row["id"])] = src_row
                    if src_row.get("alias"):
                        staged_sources_by_key[str(src_row["alias"])] = src_row
                    if _epistemic.is_placeholder_independence_group(src_row.get("independence_group")):
                        issues.append(
                            f"{delta_path.name}: add_sources[{src_idx}] uses placeholder independence_group "
                            f"{src_row.get('independence_group')!r}; omit it or assign a concrete originating-record group token"
                        )
                    if "grade" in src_row and "source_grade" not in src_row:
                        issues.append(
                            f"{delta_path.name}: add_sources uses unsupported key 'grade'; "
                            "use 'source_grade' (member_tree, primary_derivative, primary_original, secondary_compiled)"
                        )
                    src_type = str(src_row.get("type") or "").strip()
                    if src_type and src_type not in _tp.CANONICAL_SOURCE_TYPES:
                        sugg = _tp.suggest_canonical_source_types(src_type)
                        hint = f" — did you mean: {', '.join(repr(s) for s in sugg)}?" if sugg else ""
                        issues.append(
                            f"{delta_path.name}: add_sources[{src_idx}] non-canonical type '{src_type}'{hint} "
                            f"(allowed: {', '.join(sorted(_tp.CANONICAL_SOURCE_TYPES))})"
                        )
                    raw_path = str(src_row.get("path") or "").strip()
                    if raw_path and not raw_path.startswith(("http://", "https://")):
                        p_cand = Path(raw_path) if Path(raw_path).is_absolute() else (ROOT / raw_path)
                        if not p_cand.exists():
                            issues.append(
                                f"{delta_path.name}: add_sources path does not exist on disk: '{raw_path}' "
                                "(verify exact filename registered by private_evidence.py)"
                            )
            for upd_idx, upd_src in enumerate(patch.get("update_sources", []) or []):
                if isinstance(upd_src, dict):
                    if _epistemic.is_placeholder_independence_group(upd_src.get("independence_group")):
                        issues.append(
                            f"{delta_path.name}: update_sources[{upd_idx}] uses placeholder independence_group "
                            f"{upd_src.get('independence_group')!r}"
                        )
                    if upd_src.get("id") and str(upd_src["id"]) in staged_sources_by_key:
                        merged_src = dict(staged_sources_by_key[str(upd_src["id"])])
                        merged_src.update(upd_src)
                        staged_sources_by_key[str(upd_src["id"])] = merged_src
            for rel_key in ("add_relationships", "update_relationships"):
                for rel_idx, rel_row in enumerate(patch.get(rel_key, []) or []):
                    if not isinstance(rel_row, dict):
                        continue
                    if str(rel_row.get("status") or "").strip().lower() != "verified":
                        continue
                    rel_sids = [str(s) for s in (rel_row.get("sources") or rel_row.get("add_sources") or []) if s]
                    if len(rel_sids) >= 2:
                        ig_res = _epistemic.analyze_independence_groups(rel_sids, staged_sources_by_key)
                        if ig_res["collapsed_copies"]:
                            only_chain = next(iter(ig_res["chains"]))
                            warnings.append(
                                f"{delta_path.name}: {rel_key}[{rel_idx}] marked 'verified' cites {ig_res['source_count']} "
                                f"sources that collapse to 1 independence_group ({only_chain}); copies/mirrors count once"
                            )
            for c_row in patch.get("add_ceilings", []) or []:
                if isinstance(c_row, dict) and c_row.get("person_id"):
                    added_ceil_pids.add(str(c_row["person_id"]))
                    cev_lvl = str(c_row.get("evidence_level") or "").strip().lower()
                    if cev_lvl and cev_lvl != "full_read":
                        issues.append(
                            f"{delta_path.name}: add_ceilings for '{c_row['person_id']}' uses evidence_level='{cev_lvl}' "
                            "(only 'full_read' may log verified ceilings)"
                        )
                    elif not cev_lvl:
                        issues.append(
                            f"{delta_path.name}: add_ceilings for '{c_row['person_id']}' omits evidence_level "
                            "(declare evidence_level='full_read' once every reachable frame was read in full)"
                        )
            for cov_row in patch.get("add_coverage", []) or []:
                if isinstance(cov_row, dict):
                    st_low = str(cov_row.get("status") or "").lower()
                    ev_lvl = str(cov_row.get("evidence_level") or "").strip().lower()
                    if st_low in {"exhausted_negative", "gap_confirmed"} and ev_lvl and ev_lvl != "full_read":
                        issues.append(
                            f"{delta_path.name}: add_coverage status='{st_low}' cannot use evidence_level='{ev_lvl}' "
                            "(sheet_triage/unread frames cannot establish negative exhaustion)"
                        )
                    elif st_low in {"exhausted_negative", "gap_confirmed"} and not ev_lvl:
                        issues.append(
                            f"{delta_path.name}: add_coverage status='{st_low}' omits evidence_level "
                            "(declare evidence_level='full_read')"
                        )
                    contra = negative_evidence_contradiction(cov_row)
                    if contra:
                        issues.append(f"{delta_path.name}: add_coverage {contra}")
                    if st_low in neg_statuses:
                        for pid in (cov_row.get("people") or cov_row.get("person_ids") or []):
                            if pid:
                                added_neg_pids.add(str(pid))
        if added_neg_pids - added_ceil_pids:
            ceil_path = ROOT / "project/frontier-ceilings.json"
            cov_path = ROOT / "project/search-coverage.json"
            existing_ceils = set()
            if ceil_path.is_file():
                try:
                    existing_ceils = {
                        str(r.get("person_id"))
                        for r in json.loads(ceil_path.read_text(encoding="utf-8")).get("ceilings", [])
                        if isinstance(r, dict) and r.get("person_id")
                    }
                except (OSError, ValueError):
                    existing_ceils = set()
            existing_cov = []
            if cov_path.is_file():
                try:
                    existing_cov = json.loads(cov_path.read_text(encoding="utf-8")).get("entries", [])
                except (OSError, ValueError):
                    existing_cov = []
            doc_parent_counts: dict[str, set[str]] = {}
            tree_path = ROOT / "family/tree.json"
            if tree_path.is_file():
                try:
                    _doc_st = {"verified", "documented", "strongly_supported"}
                    for _rel in json.loads(tree_path.read_text(encoding="utf-8")).get("relationships", []):
                        if (
                            isinstance(_rel, dict)
                            and _rel.get("type", "parent") == "parent"
                            and str(_rel.get("status") or "").lower() in _doc_st
                            and _rel.get("child")
                            and _rel.get("parent")
                        ):
                            doc_parent_counts.setdefault(str(_rel["child"]), set()).add(str(_rel["parent"]))
                except (OSError, ValueError):
                    doc_parent_counts = {}
            for pid in sorted(added_neg_pids - added_ceil_pids - existing_ceils):
                if len(doc_parent_counts.get(pid, set())) >= 2:
                    continue
                prior_neg = [
                    c for c in existing_cov
                    if str(c.get("status") or "").lower() in neg_statuses
                    and pid in (c.get("people") or c.get("person_ids") or [])
                ]
                if len(prior_neg) >= 2:
                    ceiling_advisory.append(
                        f"Ceiling nudge: `{pid}` already has {len(prior_neg)} prior negative coverage entries plus "
                        f"new negative coverage in this delta and no explicit `frontier-ceilings.json` entry; "
                        f"log a verified ceiling via `add_ceilings` if reachable online series are exhausted."
                    )

    broker_ledger_info = None
    broker_advisory = []
    visual_audit_advisory = []
    _img_exts = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")
    has_exhausted_or_ceiling = False
    for delta_path in delta_files:
        try:
            _patch = json.loads(delta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if _patch.get("add_ceilings"):
            has_exhausted_or_ceiling = True
        for _cov in _patch.get("add_coverage") or []:
            if isinstance(_cov, dict) and str(_cov.get("status") or "").lower() in {
                "exhausted_negative",
                "gap_confirmed",
                "access_blocked",
            }:
                has_exhausted_or_ceiling = True
        _adds_entities = bool(_patch.get("add_people") or _patch.get("add_relationships"))
        _local_imgs = [
            str(s.get("path") or "").strip()
            for s in (_patch.get("add_sources") or [])
            if isinstance(s, dict)
            and str(s.get("path") or "").strip()
            and not str(s.get("path") or "").strip().startswith(("http://", "https://"))
            and str(s.get("path") or "").strip().lower().endswith(_img_exts)
        ]
        if _adds_entities and _local_imgs and not has_companion_second_reading:
            visual_audit_advisory.append(
                f"Scan-backed +people/+rels staged from {len(_local_imgs)} local image(s) without companion "
                f"second-reading.md; run a neutral-filename cross-model visual blind check before integrating."
            )

    # Stale-disclaimer advisory (FRIC-547, FRIC-548).
    #
    # An archive that corrects a record by APPENDING the correction, instead of
    # editing the sentence that is now wrong, ends up leading every grown record
    # with its most obsolete claim. Two canonical summaries were found this way in
    # one night, both by blind readers and neither by any check: one opened
    # "INDEX ONLY. No act image was opened for anyone in this contribution" and four
    # sentences later quoted the act a reader had opened; another ended "Every
    # statement here is a secondary reading of a parish act that nobody in this
    # project has seen" while an original naming its subject had been read hours
    # earlier in the same run.
    #
    # Every sentence in both was written in good faith. The defect is position, not
    # truth: a reader who trusts the first line is misled by a record that contains
    # its own refutation. So this is advisory and never blocks - judging which of two
    # sentences is current needs a reader, not a regex. It only says "these two
    # claims are in one summary; one of them is probably stale."
    _DISCLAIMER_RE = re.compile(
        r"(?i)("
        r"index[ \t]+only"
        r"|no[ \t]+(?:act[ \t]+)?image[s]?[ \t]+(?:was|were|has[ \t]+been|have[ \t]+been)[ \t]+(?:opened|read)"
        r"|nobody[ \t]+(?:in[ \t]+this[ \t]+project[ \t]+)?has[ \t]+(?:ever[ \t]+)?seen"
        r"|not[ \t]+a[ \t]+read[ \t]+original"
        r"|no[ \t]+original[ \t]+(?:was[ \t]+)?read"
        r")"
    )
    _READ_CLAIM_RE = re.compile(
        r"(?i)("
        r"(?:a[ \t]+)?blind[ \t]+reader[ \t]+(?:opened|read)"
        r"|read[ \t]+(?:in[ \t]+full|at[ \t]+magnification|in[ \t]+the[ \t]+(?:FamilySearch[ \t]+)?viewer)"
        r"|the[ \t]+act[ \t]+(?:says|reads|writes|gives|states)"
        r"|attested[ \t]+by[ \t]+a[ \t]+held[ \t]+original"
        r"|an[ \t]+original[ \t]+names[ \t]+(?:him|her|them)"
        r")"
    )
    # Which prose fields to scan. A claim written once is usually written four times
    # (FRIC-551): a reviewer names the field its objection landed in, the author fixes
    # exactly that field, and the same sentence goes on standing in the event detail,
    # the source review, the coverage scope and the report. Checking only person
    # summaries catches the easiest instance and misses where it actually hides.
    _PROSE_FIELDS = (
        ("add_people", ("summary",)),
        ("update_people", ("summary",)),
        ("add_sources", ("review", "notes", "title")),
        ("update_sources", ("review", "notes", "title")),
        ("add_coverage", ("scope", "notes")),
        ("add_disambiguations", ("summary", "proven_identity", "reason_excluded")),
        ("add_leads", ("question", "next_action")),
    )
    stale_disclaimer_advisory = []
    for delta_path in delta_files:
        try:
            _patch = json.loads(delta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for _op, _fields in _PROSE_FIELDS:
            for _row in _patch.get(_op) or []:
                if not isinstance(_row, dict):
                    continue
                _rid = _row.get("id") or _row.get("alias") or _row.get("title") or "?"
                _texts = [(_f, str(_row.get(_f) or "")) for _f in _fields]
                # update_people[].add_events[].detail and .note carry the claim as often
                # as the summary does, and are the fields a reviewer is least likely to name.
                for _ev in _row.get("add_events") or []:
                    if isinstance(_ev, dict):
                        for _ef in ("detail", "note"):
                            _texts.append((f"add_events[].{_ef}", str(_ev.get(_ef) or "")))
                for _fname, _text in _texts:
                    if not _text:
                        continue
                    _disc = _DISCLAIMER_RE.search(_text)
                    _read = _READ_CLAIM_RE.search(_text)
                    if not (_disc and _read):
                        continue
                    # Only flag when the disclaimer comes FIRST. Text that states the
                    # disclaimer after the reading is usually scoping a different source,
                    # which is exactly what correctly-rewritten prose looks like.
                    if _disc.start() >= _read.start():
                        continue
                    stale_disclaimer_advisory.append(
                        f"{_op}[{_rid}].{_fname}: opens with an evidence disclaimer "
                        f"({_disc.group(1).strip()!r}) and later claims a reading "
                        f"({_read.group(1).strip()!r}). If the reading supersedes the disclaimer, EDIT the "
                        f"disclaimer rather than appending after it - prose that grows by accretion leads "
                        f"with its most obsolete sentence."
                    )

    broker_ledger_path = ROOT / ".cache" / "image-broker" / run_dir.name / "ledger.json"
    if broker_ledger_path.is_file():
        try:
            bl_data = json.loads(broker_ledger_path.read_text(encoding="utf-8"))
            bl_budget = bl_data.get("budget") or {}
            bl_denials = int(bl_budget.get("budget_denials") or 0)
            bl_used = {
                "full_images_used": int(bl_budget.get("full_images_used") or 0),
                "sheets_used": int(bl_budget.get("sheets_used") or 0),
                "crops_used": int(bl_budget.get("crops_used") or 0),
                "delivered_bytes_used": int(bl_budget.get("delivered_bytes_used") or 0),
            }
            broker_ledger_info = {
                "ledger_path": str(broker_ledger_path),
                "registered_frames": len(bl_data.get("frames") or {}),
                "used": bl_used,
                "budget_denials": bl_denials,
            }
            if bl_denials > 0:
                msg = (
                    f"Image broker recorded {bl_denials} budget denial(s) for `{run_dir.name}` "
                    f"(used={bl_used}); verify no unread frames were claimed as exhausted."
                )
                if has_exhausted_or_ceiling:
                    warnings.append(msg)
                else:
                    broker_advisory.append(msg)
        except (OSError, ValueError):
            pass

    return {
        "run_id": run_dir.name,
        "run_dir": str(run_dir),
        "ok": not issues and not review_error,
        "review_error": review_error,
        "issues": issues,
        "warnings": warnings,
        "proof_advisory": proof_advisory,
        "ceiling_advisory": ceiling_advisory,
        "broker_advisory": broker_advisory,
        "visual_audit_advisory": visual_audit_advisory,
        "stale_disclaimer_advisory": stale_disclaimer_advisory,
        "broker_ledger": broker_ledger_info,
        "local_leads": local_leads,
        "proposes_consequential_change": proposes_consequential,
        "has_second_reading": mentions_second_reading and not second_reading_pending,
        "needs_second_reading": needs_second_reading,
        "companion_files": evidence_files,
        "cited_paths": cited_paths,
    }


_CORPUS_TOKEN_RE = re.compile(r"[A-Za-z0-9._-]+")
_SIMPLE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _build_corpus_matcher(root, *, keep_raw_corpus: bool = True):
    """Lazily read canonical files once and provide O(1)-fast exact substring membership."""
    state: dict = {"loaded": False, "corpus": "", "tokens": set(), "token_blob": "", "long_blob": ""}

    def _ensure_loaded():
        if state["loaded"]:
            return
        canon_files = (
            list((root / "project/branches").glob("*.md"))
            + [
                root / "project/research-leads.md",
                root / "project/research-leads-archive.md",
                root / "family/sources.json",
                root / "project/tasks.json",
                root / "project/tasks-archive.json",
                root / "project/search-coverage.json",
                root / "project/frontier-ceilings.json",
                root / "project/disambiguations.json",
                root / "project/hypotheses.json",
                root / "project/ACTIVE-TARGETS.md",
                root / "project/ACTIVE-TARGETS-ARCHIVE.md",
                root / "project/access-and-requests-backlog.md",
                root / "site/catalog.json",
                root / "site/person-context.json",
                root / "site/portraits.json",
            ]
        )
        tokens: set[str] = set()
        raw_parts: list[str] = []
        for p in canon_files:
            if not p.is_file():
                continue
            text = p.read_text(errors="ignore")
            tokens.update(_CORPUS_TOKEN_RE.findall(text))
            if keep_raw_corpus:
                raw_parts.append(text)
        state["corpus"] = "\n".join(raw_parts) if keep_raw_corpus else ""
        state["tokens"] = tokens
        state["token_blob"] = "\n".join(tokens)
        state["long_blob"] = "\n".join(t for t in tokens if len(t) >= 12)
        state["loaded"] = True

    def contains(run_id):
        _ensure_loaded()
        if run_id in state["tokens"]:
            return True
        if run_id and _SIMPLE_RUN_ID_RE.fullmatch(run_id):
            blob = state["long_blob"] if len(run_id) >= 12 else state["token_blob"]
            return run_id in blob
        if not keep_raw_corpus:
            # Rare fallback if caller didn't expect non-token run IDs
            raw_matcher = _build_corpus_matcher(root, keep_raw_corpus=True)
            return raw_matcher(run_id)
        return run_id in state["corpus"]

    return contains


_RECEIPT_CACHE_VERSION = 1


def _open_receipt_cache(root: Path):
    cache_path = Path(root) / ".cache/occ-receipt-cache.sqlite"
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(cache_path), timeout=0.5)
        ver = conn.execute("PRAGMA user_version").fetchone()[0]
        if ver != _RECEIPT_CACHE_VERSION:
            conn.execute("DROP TABLE IF EXISTS matched_receipts")
            conn.execute(f"PRAGMA user_version = {_RECEIPT_CACHE_VERSION}")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS matched_receipts ("
            "run_id TEXT PRIMARY KEY, "
            "m_dev INTEGER, m_ino INTEGER, m_size INTEGER, m_mtime_ns INTEGER, m_ctime_ns INTEGER, "
            "patch_name TEXT, "
            "p_dev INTEGER, p_ino INTEGER, p_size INTEGER, p_mtime_ns INTEGER, p_ctime_ns INTEGER)"
        )
        return conn
    except (OSError, sqlite3.Error):
        return None


def _stat_key_5(path_str: str) -> tuple[int, int, int, int, int] | None:
    try:
        st = os.stat(path_str)
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    except OSError:
        return None


def find_unintegrated_runs(root=ROOT, *, include_merged_phantoms=False, parsed_deltas_out=None):
    """Separate actionable proposals from legacy, malformed and changed receipts.

    Report-only runs can be tracked by citations. A cited proposal without a
    matching receipt stays on hold, even if its run ID appears in canonical text.
    """
    contrib_root = root / "research/contributions"
    if not contrib_root.is_dir():
        return []
    with os.scandir(contrib_root) as it:
        entries = sorted((e for e in it if e.is_dir()), key=lambda e: e.name)
    needs_raw_corpus = any(not _SIMPLE_RUN_ID_RE.fullmatch(e.name) for e in entries)
    in_corpus = _build_corpus_matcher(root, keep_raw_corpus=needs_raw_corpus)

    # Lazily prepare HEAD content-hash fingerprints for phantom delta-staging detection.
    head_ctx = None
    head_ctx_loaded = False

    def _get_head_ctx():
        nonlocal head_ctx, head_ctx_loaded
        if head_ctx_loaded:
            return head_ctx
        head_ctx_loaded = True
        try:
            tools_dir = str(Path(__file__).resolve().parent)
            if tools_dir not in sys.path:
                sys.path.insert(0, tools_dir)
            import blackboard as _bb

            pids, sids, sources, coverage = _bb._load_head_state(root)
            sh, stu, ch = _bb.build_head_fingerprints(sources, coverage)
            head_ctx = (_bb, pids, sids, sh, stu, ch)
        except Exception:
            head_ctx = None
        return head_ctx

    from genealogy_harness.config import contributions_media_dir as _contributions_media_dir
    media_root = root / _contributions_media_dir(root)

    # Cache ONLY cryptographically verified "matched" receipts keyed on full target stat tuples
    # of both .integrated.json and the proposal file. Any change to either file re-verifies SHA-256 live.
    rc_conn = _open_receipt_cache(root)
    cached_matched: dict[str, tuple[tuple[int, int, int, int, int], str, tuple[int, int, int, int, int]]] = {}
    if rc_conn is not None:
        try:
            cached_matched = {
                row[0]: ((row[1], row[2], row[3], row[4], row[5]), row[6], (row[7], row[8], row[9], row[10], row[11]))
                for row in rc_conn.execute(
                    "SELECT run_id, m_dev, m_ino, m_size, m_mtime_ns, m_ctime_ns, "
                    "patch_name, p_dev, p_ino, p_size, p_mtime_ns, p_ctime_ns FROM matched_receipts"
                )
            }
        except sqlite3.Error:
            cached_matched = {}
    new_matched_rows: list[tuple] = []

    unintegrated = []
    try:
        for entry in entries:
            run_id = entry.name
            dir_str = entry.path
            if os.path.isfile(os.path.join(dir_str, ".superseded.json")):
                continue
            delta_paths = [
                os.path.join(dir_str, name)
                for name in TREE_DELTA_NAMES
                if os.path.isfile(os.path.join(dir_str, name))
            ]
            marker_str = os.path.join(dir_str, ".integrated.json")
            if not delta_paths:
                if os.path.exists(marker_str) or in_corpus(run_id):
                    continue
            if len(delta_paths) == 1:
                m_stat = _stat_key_5(marker_str)
                if m_stat is not None:
                    p_stat = _stat_key_5(delta_paths[0])
                    p_name = os.path.basename(delta_paths[0])
                    hit = cached_matched.get(run_id)
                    if hit is not None and p_stat is not None and hit == (m_stat, p_name, p_stat):
                        continue
            run_dir = Path(dir_str)
            files = [Path(p) for p in delta_paths]
            hold = receipt_status(run_dir, files[0] if files else None)
            if len(files) > 1:
                hold = "multiple proposal files"
            elif hold == "matched":
                if len(delta_paths) == 1:
                    m_stat = _stat_key_5(marker_str)
                    p_stat = _stat_key_5(delta_paths[0])
                    if m_stat is not None and p_stat is not None:
                        new_matched_rows.append((run_id, *m_stat, os.path.basename(delta_paths[0]), *p_stat))
                continue
            elif files and not hold and in_corpus(run_id):
                hold = "referenced without a matching receipt"
            parsed_content = None
            if files and hold != "multiple proposal files":
                try:
                    parsed_content = json.loads(files[0].read_text(encoding="utf-8"))
                    integrity.validate_shape(parsed_content)
                    report_path = run_dir / "report.md"
                    report_text = (
                        report_path.read_text(encoding="utf-8", errors="replace")
                        if report_path.is_file()
                        else ""
                    )
                    if not hold and integrity.consequential(parsed_content, report_text):
                        integrity.require_review(parsed_content, run_dir)
                except (ValueError, OSError) as exc:
                    hold = str(exc)
                    parsed_content = None
            if parsed_deltas_out is not None and parsed_content is not None and not hold:
                parsed_deltas_out[run_id] = parsed_content
            if hold and include_merged_phantoms:
                unintegrated.append({"run_id": run_id, "hold": hold})
                continue
            prov = media_root / run_id / "provenance.json"
            evidence_count = 0
            if prov.is_file():
                try:
                    pdata = json.loads(prov.read_text())
                    evidence_count = len(pdata["files"] if isinstance(pdata, dict) else pdata)
                except (ValueError, KeyError):
                    pass
            has_report = os.path.isfile(os.path.join(dir_str, "report.md"))
            already_merged_phantom = False
            if not hold and not include_merged_phantoms and not has_report and evidence_count == 0 and files:
                ctx = _get_head_ctx()
                if ctx is not None:
                    _bb, pids, sids, sh, stu, ch = ctx
                    try:
                        ddata = parsed_content if parsed_content is not None else json.loads(files[0].read_text(encoding="utf-8"))
                        if _bb.is_delta_already_merged_in_head(
                            ddata,
                            existing_pids=pids,
                            existing_sids=sids,
                            head_src_hashes=sh,
                            head_src_tu_hashes=stu,
                            head_cov_hashes=ch,
                        ):
                            already_merged_phantom = True
                    except (OSError, ValueError):
                        pass
            if already_merged_phantom and not include_merged_phantoms:
                continue
            unintegrated.append({
                "run_id": run_id,
                "has_report": has_report,
                "hold": hold,
                "has_second_reading": os.path.isfile(os.path.join(dir_str, "second-reading.md")),
                "evidence_count": evidence_count,
            })
    finally:
        if rc_conn is not None:
            try:
                if new_matched_rows:
                    rc_conn.executemany(
                        "INSERT OR REPLACE INTO matched_receipts "
                        "(run_id, m_dev, m_ino, m_size, m_mtime_ns, m_ctime_ns, "
                        "patch_name, p_dev, p_ino, p_size, p_mtime_ns, p_ctime_ns) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        new_matched_rows,
                    )
                    rc_conn.commit()
            except sqlite3.Error:
                pass
            finally:
                rc_conn.close()
    return unintegrated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("targets", nargs="*", help="One or more run IDs (under research/contributions/) or paths to contribution directories / delta files")
    parser.add_argument("--unintegrated", action="store_true",
                        help="List contribution directories not yet referenced in branches, leads, tasks or sources")
    parser.add_argument("--occ-plan", action="store_true",
                        help="Partition unintegrated proposed-delta.json bundles into OCC conflict-free singletons, clusters, and merged phantoms")
    parser.add_argument("--strict", action="store_true",
                        help="Exit non-zero if needs_second_reading or any warning is present")
    parser.add_argument("--no-dry-run", action="store_true",
                        help="Skip the tree_patch dry run (structural coverage/link checks still run)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args()

    if args.occ_plan:
        tools_dir = str(Path(__file__).resolve().parent)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import blackboard as _bb

        plan = _bb.build_live_occ_plan(ROOT)
        if args.as_json:
            print(json.dumps(plan, indent=2))
        else:
            print(
                f"OCC Plan: scanned={plan['deltas_scanned']}, active={plan['active_pending_deltas']}, "
                f"phantoms={plan['already_merged_phantom_count']}, "
                f"singletons={plan['conflict_free_singleton_count']}, "
                f"clusters={plan['overlapping_cluster_count']}, held={plan['held_count']}"
            )
            if plan["conflict_free_singletons"]:
                print("  Fast-merge singletons: " + ", ".join(plan["conflict_free_singletons"][:12]))
            if plan.get("near_dup_collisions_with_head"):
                print("  Near-dup collisions with HEAD: " + ", ".join(sorted(plan["near_dup_collisions_with_head"])[:12]))
            if plan.get("needs_blind_review"):
                print("  Needs blind review: " + ", ".join(plan["needs_blind_review"][:12]))
            if plan.get("visual_audit_recommended"):
                print("  Needs visual blind audit: " + ", ".join(plan["visual_audit_recommended"][:12]))
        return

    if args.unintegrated:
        runs = find_unintegrated_runs(ROOT)
        if args.as_json:
            print(json.dumps({"unintegrated_count": sum(not r["hold"] for r in runs), "held_count": sum(bool(r["hold"]) for r in runs), "runs": runs}, indent=2))
        else:
            print(f"Unintegrated contribution runs: {sum(not r['hold'] for r in runs)}, held: {sum(bool(r['hold']) for r in runs)} (see --json)")
            for item in runs:
                if item["hold"]:
                    continue
                flags = []
                if item["has_report"]:
                    flags.append("report.md")
                if item["has_second_reading"]:
                    flags.append("second-reading.md")
                if item["evidence_count"]:
                    flags.append(f"{item['evidence_count']} originals")
                print(f"  - {item['run_id']} ({', '.join(flags) or 'empty'})")
        return

    if not args.targets:
        parser.error("Provide a target run ID/path or --unintegrated")

    reports = []
    for raw_target in args.targets:
        candidate = Path(raw_target)
        if candidate.is_file():
            candidate = candidate.parent
        elif not candidate.is_dir():
            candidate = ROOT / "research/contributions" / raw_target
        reports.append(inspect_contribution(candidate, validate_patch=not args.no_dry_run))

    if args.as_json:
        if len(reports) == 1:
            print(json.dumps(reports[0], indent=2))
        else:
            print(json.dumps({"ok": all(r["ok"] for r in reports), "reports": reports}, indent=2))
    else:
        for raw_target, report in zip(args.targets, reports):
            status = "OK" if report["ok"] else "FAILED"
            print(f"[{status}] {report.get('run_id', raw_target)}")
            if report.get("review_error"):
                print("Review required:", report["review_error"])
            if report["issues"]:
                print("Issues:")
                for item in report["issues"]:
                    print(f"  - {item}")
            if report["warnings"]:
                print("Warnings:")
                for item in report["warnings"]:
                    print(f"  - {item}")
            if report.get("visual_audit_advisory"):
                print("Visual blind-audit advisory:")
                for item in report["visual_audit_advisory"]:
                    print(f"  - {item}")
            if report.get("stale_disclaimer_advisory"):
                print("Stale-disclaimer advisory (a record may contain its own refutation):")
                for item in report["stale_disclaimer_advisory"]:
                    print(f"  - {item}")
            print(f"Local leads to account for ({len(report.get('local_leads', []))}): "
                  + (", ".join(report.get("local_leads", [])) or "none"))
            print(f"Needs blind second reading: {report.get('needs_second_reading')}")

    if any(not r["ok"] for r in reports):
        sys.exit(1)
    if args.strict and any(r["warnings"] or r["needs_second_reading"] for r in reports):
        sys.exit(2)


if __name__ == "__main__":
    main()
