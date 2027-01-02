"""Progressive-disclosure worker brief compiler (~1,200-1,800 tokens per target).

Assembles a compact, self-contained research packet for any target person or locality/surname
so subagents NEVER read large canonical files (tree.json, sources.json, research-leads.md)
into context. Optional archive-local analyzers (corpus_index, fan_graph, lifepath_solver,
banyan_npe, open_archives, portrait_gaps, context_gaps, branch_progress, distill_priors)
are loaded automatically when available and degrade gracefully on standalone installs.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sqlite3
import sys

from genealogy_harness.config import (
    contributions_media_dir as _contributions_media_dir,
    resolve_archive_root as _resolve_archive_root,
)
from genealogy_harness.engine.epistemic import STATUS_RANK

ROOT = _resolve_archive_root()
# Optionally allow archive-local extension modules under <archive>/tools/ when present.
_LOCAL_TOOLS = ROOT / "tools"
if _LOCAL_TOOLS.is_dir() and str(_LOCAL_TOOLS) not in sys.path:
    sys.path.append(str(_LOCAL_TOOLS))

from disambiguate import query_entries as query_disambig
from film_map import extract_frame_year_anchors, interpolate_frame, lookup_films
from hypotheses import query_hypotheses
from portal_status import evaluate_portals
from query_variants import dialectal_variants, extract_collateral_pivots, ocr_variants
from search_log import load_registry, matches as cov_matches
from tree_audit import normalize_token, person_places, split_name

try:
    from corpus_index import DEFAULT_DB, search_index  # type: ignore[import-not-found]
except ImportError:
    DEFAULT_DB = ROOT / ".cache/corpus.db"
    search_index = None  # type: ignore[assignment]

try:
    from banyan_npe import DEFAULT_DNA_DB, DNA_CARD_MAX_TOKENS, detect_dna_target, format_brief_dna_card  # type: ignore[import-not-found]
except ImportError:
    DEFAULT_DNA_DB = ROOT / ".cache/dna.db"
    DNA_CARD_MAX_TOKENS = 240
    detect_dna_target = None  # type: ignore[assignment]
    format_brief_dna_card = None  # type: ignore[assignment]

try:
    from distill_priors import matching_priors  # type: ignore[import-not-found]
except ImportError:
    def matching_priors(_blob: str) -> list[str]:  # type: ignore[misc]
        return []

try:
    from fan_graph import format_brief_fan_leads, has_fan_tables, query_fan, resolve_corpus_db  # type: ignore[import-not-found]
except ImportError:
    format_brief_fan_leads = None  # type: ignore[assignment]
    has_fan_tables = None  # type: ignore[assignment]
    query_fan = None  # type: ignore[assignment]
    resolve_corpus_db = None  # type: ignore[assignment]

try:
    from lifepath_solver import (  # type: ignore[import-not-found]
        COMPACT_CARD_MAX_TOKENS,
        detect_active_identity_hypothesis,
        format_brief_lifepath_card,
    )
except ImportError:
    COMPACT_CARD_MAX_TOKENS = 260
    detect_active_identity_hypothesis = None  # type: ignore[assignment]
    format_brief_lifepath_card = None  # type: ignore[assignment]

from genealogy_harness.engine.open_archives import format_brief_hints as _engine_open_archive_hints


def _load_local_open_archive_hints():
    local_oa = _LOCAL_TOOLS / "open_archives.py"
    if not local_oa.is_file():
        return None
    try:
        import importlib.util

        spec = importlib.util.spec_from_file_location("_archive_local_open_archives", local_oa)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
            return getattr(mod, "format_brief_hints", None)
    except Exception:
        return None
    return None


_local_open_archive_hints = _load_local_open_archive_hints()


def format_open_archive_hints(blob: str, **kwargs) -> list[str]:
    if _local_open_archive_hints is not None:
        local_lines = _local_open_archive_hints(blob, **kwargs)
        if local_lines:
            return local_lines
    return _engine_open_archive_hints(blob, **kwargs)

try:
    from portrait_gaps import DEFAULT_PORTRAITS, format_person_portrait_brief_line  # type: ignore[import-not-found]
except ImportError:
    DEFAULT_PORTRAITS = ROOT / "site/portraits.json"
    def format_person_portrait_brief_line(*_args, **_kwargs) -> str:  # type: ignore[misc]
        return ""

try:
    from context_gaps import format_person_context_brief_line  # type: ignore[import-not-found]
except ImportError:
    def format_person_context_brief_line(*_args, **_kwargs) -> str:  # type: ignore[misc]
        return ""

try:
    from branch_progress import format_person_ceiling_brief_line  # type: ignore[import-not-found]
except ImportError:
    def format_person_ceiling_brief_line(*_args, **_kwargs) -> tuple[str, bool]:  # type: ignore[misc]
        return "", False

FAN_ROLE_RE = re.compile(
    r"(?:godparent[s]?|patrin[iu]s|patrina|witness(?:ed|es)?|sponsor[s]?|midwife|obst\.?|apprais(?:ed|er)|executor[s]?|neighbor[s]?|alongside|beside)\s*[:\-]?\s*([A-Z][^.;,\n]{3,60})",
    re.I,
)

DEFAULT_TREE = ROOT / "family/tree.json"
LEADS_PATH = ROOT / "project/research-leads.md"
AUTO_LIFEPATH_MAX_BRIEF_TOKENS = 3000
MAX_EXTRA_COVERED_IDS = 24


def _format_rel_epistemic(rel: dict) -> str:
    st = str(rel.get("status") or "").strip()
    basis = str(rel.get("basis") or "").strip()
    if basis and basis != "original_record":
        return f"{st}/{basis}" if st else basis
    return st


def _format_event_summary(ev: dict, *, place_limit: int = 38) -> str:
    st = str(ev.get("status") or "").strip()
    basis = str(ev.get("basis") or "").strip()
    ep = ""
    if st in {"candidate", "disputed", "likely", "provisional_reading", "provisional_identity"}:
        ep = f"~{st}"
    elif basis and basis not in {"original_record", "parish_transcription"}:
        ep = f"~{basis}"
    place = str(ev.get("place", "") or "")[:place_limit]
    return f"{ev.get('type')} {ev.get('date','?')}{ep} ({place}) [{ev.get('source','')}]"


def _better_event_evidence(event: dict, events: list[dict]) -> dict:
    date = str(event.get("date") or "")
    status = event.get("status")
    if not date or status == "disputed":
        return event

    same_type = [other for other in events if other.get("type") == event.get("type")]
    same_date = [other for other in same_type if other.get("date") == date]
    if re.fullmatch(r"\d{4}", date) and status in {"candidate", "likely"}:
        refinements = [
            other for other in same_type
            if other.get("status") in {"verified", "documented"}
            and re.fullmatch(rf"{date}-\d{{2}}-\d{{2}}", str(other.get("date") or ""))
        ]
        if len({other["date"] for other in refinements}) == 1:
            same_date.extend(refinements)

    return max([event, *same_date], key=lambda other: STATUS_RANK.get(str(other.get("status") or ""), -1))


def extract_subgraph(tree: dict, person_id: str, depth: int = 2) -> list[str]:
    people = {p["id"]: p for p in tree.get("people", [])}
    if person_id not in people:
        raise ValueError(f"Unknown person ID: {person_id}")
    rels = tree.get("relationships", [])
    adj: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for r in rels:
        rt = r.get("type")
        st = _format_rel_epistemic(r)
        if rt == "parent":
            adj[r["child"]].append(("parent", r["parent"], st))
            adj[r["parent"]].append(("child", r["child"], st))
        elif rt in {"spouse", "partner", "sibling", "aunt"}:
            adj[r["person1"]].append((rt, r["person2"], st))
            adj[r["person2"]].append((rt, r["person1"], st))

    seen = {person_id}
    frontier = [(person_id, 0)]
    ordered = [person_id]
    while frontier:
        cur, d = frontier.pop(0)
        if d >= depth:
            continue
        for _, nxt, _ in adj.get(cur, []):
            if nxt not in seen and nxt in people:
                seen.add(nxt)
                ordered.append(nxt)
                frontier.append((nxt, d + 1))

    lines: list[str] = []
    kept = set(ordered[:7])
    for pid in ordered[:7]:
        p = people[pid]
        is_target = pid == person_id
        events = p.get("events", [])
        evs = "; ".join(
            _format_event_summary(_better_event_evidence(e, events), place_limit=40 if is_target else 30)
            for e in events[: (2 if is_target else 1)]
        )
        rel_cap = 5 if is_target else 2
        rel_bits = [
            f"{rt}:{nxt}({st})"
            for rt, nxt, st in adj.get(pid, [])
            if nxt in kept and (is_target or nxt != person_id)
        ][:rel_cap]
        marker = " [TARGET]" if is_target else ""
        rel_str = f" | {', '.join(rel_bits)}" if rel_bits else ""
        lines.append(f"- `{pid}` **{p.get('name')}**{marker}: {evs or 'no dated events'}{rel_str}")
    return lines


def extract_matching_leads(keywords: list[str], limit: int = 6) -> list[str]:
    if not LEADS_PATH.is_file():
        return []
    text = LEADS_PATH.read_text(encoding="utf-8", errors="replace")
    hits: list[str] = []
    low_keys = [k.lower() for k in keywords if len(k) >= 4]
    parts = re.split(r"(?m)^### (LEAD-\d+)\s*[—–-]\s*", text)
    for i in range(1, len(parts) - 1, 2):
        lid = parts[i]
        sec = parts[i + 1].strip()
        low = sec.lower()
        if "**state:** `closed`" in low or "**state:** `merged`" in low:
            continue
        if any(k in low for k in low_keys):
            title = sec.splitlines()[0].strip() if sec else lid
            m_st = re.search(r"\*\*State:\*\*\s*`([^`]+)`", sec)
            st = m_st.group(1) if m_st else "active"
            hits.append(f"- **{lid}** (`{st}`): {title[:140]}")
            if len(hits) >= limit:
                break
    return hits


_VITAL_SOURCE_TYPES = {
    "civil register",
    "church register",
    "probate",
    "probate record",
    "vital record",
    "passport",
    "naturalization",
    "military record",
}
_VITAL_TITLE_RE = re.compile(
    r"\b(?:D-[A-Z]-\d{4}-\d+|M-[A-Z]-\d{4}-\d+|B-[A-Z]-\d{4}-\d+|L-[A-Z]-\d{4}-\d+|"
    r"cert(?:ificate)?|acta|death|burial|marriage|birth|baptism|will|probate|passport|defunci|matrimoni|bautis)\b",
    re.I,
)


def format_archived_vital_certs_line(
    person_id: str,
    tree: dict,
    *,
    tree_path: Path = DEFAULT_TREE,
    max_items: int = 3,
) -> str:
    """Emit a 1-line summary of already-archived vital/primary certs for target + children (FRIC-436)."""
    sources_path = Path(tree_path).resolve().parent / "sources.json"
    if not person_id or not sources_path.is_file():
        return ""
    try:
        raw_sources = json.loads(sources_path.read_text(encoding="utf-8"))
        src_list = raw_sources.get("sources", []) if isinstance(raw_sources, dict) else raw_sources
        by_id = {str(s["id"]): s for s in src_list if isinstance(s, dict) and s.get("id")}
    except (OSError, ValueError):
        return ""

    people_by_id = {str(p["id"]): p for p in tree.get("people", []) if isinstance(p, dict) and p.get("id")}
    related_pids = [person_id]
    for r in tree.get("relationships", []) or []:
        if r.get("type") == "parent" and r.get("parent") == person_id and r.get("child"):
            cid = str(r["child"])
            if cid not in related_pids:
                related_pids.append(cid)

    seen_sids: set[str] = set()
    scored: list[tuple[int, str, str]] = []
    for idx, pid in enumerate(related_pids):
        p = people_by_id.get(pid)
        if not p:
            continue
        p_sids: list[str] = []
        for s in p.get("sources") or []:
            p_sids.append(str(s))
        for ev in p.get("events") or []:
            if isinstance(ev, dict):
                if ev.get("source"):
                    p_sids.append(str(ev["source"]))
                for s in ev.get("sources") or []:
                    p_sids.append(str(s))
        for sid in p_sids:
            if sid in seen_sids or sid not in by_id:
                continue
            seen_sids.add(sid)
            src = by_id[sid]
            stype = str(src.get("type") or "").lower()
            title = str(src.get("title") or "").strip()
            has_file = bool(src.get("path"))
            is_vital = (stype in _VITAL_SOURCE_TYPES) or bool(_VITAL_TITLE_RE.search(title))
            if not is_vital:
                continue
            prio = (4 if idx == 0 else 1) + (2 if has_file else 0) + (2 if src.get("source_grade") == "primary_original" else 0)
            short_title = re.sub(r"\s+", " ", title)[:36].rstrip(" ,;:-")
            scored.append((prio, sid, short_title))

    if not scored:
        return ""
    scored.sort(key=lambda item: (-item[0], item[1]))
    parts = [f"`{sid}` ({title})" for _, sid, title in scored[:max_items]]
    extra = f" (+{len(scored) - max_items} more)" if len(scored) > max_items else ""
    return f"- **Archived Vital/Primary Certs (DO NOT RE-HUNT):** {'; '.join(parts)}{extra}."


def _extract_primary_localities(person: dict) -> list[str]:
    """Return clean place segments from a person's events ranked by frequency.

    Strips parenthetical commentary so prose words (e.g. 'born', 'list', 'wife')
    never masquerade as localities, and keeps multi-word names intact (e.g.
    'Los Angeles' rather than bare 'angeles' matching 'Santos Ángeles').
    """
    counts: dict[str, int] = defaultdict(int)
    first_seen: dict[str, int] = {}
    display: dict[str, str] = {}
    idx = 0
    generic_skip = {
        "usa", "united states", "united states of america", "us",
        "germany", "italy", "spain", "uk", "united kingdom", "england",
        "france", "canada", "mexico", "unknown", "unspecified",
    }
    for ev in person.get("events") or []:
        raw_place = str(ev.get("place") or "").strip()
        if not raw_place:
            continue
        cleaned = re.sub(r"\([^)]*\)", "", raw_place)
        parts = [
            re.sub(r"\s+", " ", part).strip(" .:-'\"")
            for part in re.split(r"[,;/]", cleaned)
        ]
        for pos, seg in enumerate(parts):
            low = seg.lower()
            if len(low) < 4 or low.isdigit() or low in generic_skip:
                continue
            # Prefer town/parish (first segment) over broad state/region segments
            counts[low] += 2 if pos == 0 else 1
            if low not in first_seen:
                first_seen[low] = idx
                display[low] = seg
                idx += 1
    ranked = sorted(counts, key=lambda k: (-counts[k], first_seen[k]))
    return [display[k] for k in ranked]


def compile_brief(
    person_id: str | None = None,
    locality: str | None = None,
    surname: str | None = None,
    run_id: str = "<RUN-ID>",
    tree_path: Path = DEFAULT_TREE,
    db_path: Path = DEFAULT_DB,
    portraits_path: Path = DEFAULT_PORTRAITS,
    include_fan: bool = True,
    include_lifepath: bool | None = None,
    include_dna: bool | None = None,
) -> str:
    tree = json.loads(Path(tree_path).read_text(encoding="utf-8"))
    people = {p["id"]: p for p in tree.get("people", [])}

    keywords: list[str] = []
    subgraph_lines: list[str] = []
    target_title = ""

    if person_id:
        p = people.get(person_id)
        if not p:
            raise ValueError(f"Unknown person ID: {person_id}")
        target_title = f"`{person_id}` — {p.get('name')}"
        _, sur = split_name(p.get("name", ""))
        if sur:
            surname = surname or sur
        primary_locs = _extract_primary_localities(p)
        places = [
            pl for pl in sorted(person_places(p))
            if not pl.isdigit() and len(pl) >= 4 and pl not in {"act", "entry", "birth", "bapt", "baptized", "marriage", "death", "marginalia", "recorded", "alexander", "maria"}
        ]
        if not locality:
            if primary_locs:
                locality = next((pl for pl in primary_locs if lookup_films(locality=pl)), primary_locs[0])
            elif places:
                locality = next((pl for pl in places if lookup_films(locality=pl)), places[0])
        keywords.extend([person_id, surname or "", *(primary_locs[:2] if primary_locs else places[:2])])
        subgraph_lines = extract_subgraph(tree, person_id, depth=2)
    else:
        target_title = f"{surname or 'Target'} in {locality or 'region'}"
        if surname:
            keywords.append(surname)
        if locality:
            keywords.append(locality)

    # 1. Exhausted coverage (DO NOT RE-SEARCH) — score by exact person/alias/locality match + recency
    cov_entries = load_registry().get("entries", [])
    exact_names: list[str] = []
    if person_id and person_id in people:
        ptarget_cov = people[person_id]
        raw_n = str(ptarget_cov.get("name") or "").strip()
        if raw_n:
            exact_names.append(raw_n.lower())
        for al in ptarget_cov.get("aliases", []) or []:
            als = str(al or "").strip().lower()
            if len(als) >= 4:
                exact_names.append(als)

    def _cov_num(entry: dict) -> int:
        m = re.match(r"^COV-(\d+)$", str(entry.get("id", "")))
        return int(m.group(1)) if m else 0

    scored_cov: list[tuple[int, int, bool, dict]] = []
    for e in cov_entries:
        loc_hit = bool(locality and cov_matches(e, locality=locality))
        sur_hit = bool(surname and cov_matches(e, name=surname))
        exact_hit = False
        if exact_names:
            names_blob = " ".join(str(x).lower() for x in (e.get("names_checked") or []))
            scope_blob = f"{e.get('scope', '')} {e.get('notes', '')}".lower()
            exact_hit = any(en in names_blob or en in scope_blob for en in exact_names)
        pid_hit = bool(person_id and person_id in (e.get("people") or e.get("person_ids") or []))
        if not (loc_hit or sur_hit or exact_hit or pid_hit):
            continue
        score = 0
        if exact_hit:
            score += 6
        if pid_hit:
            score += 4
        if loc_hit and (sur_hit or exact_hit):
            score += 3
        elif loc_hit:
            score += 1
        if str(e.get("status") or "").lower() == "exhausted_with_hits":
            score += 2
        person_matched = bool(pid_hit or exact_hit)
        scored_cov.append((score, _cov_num(e), person_matched, e))

    scored_cov.sort(key=lambda item: (-item[0], -item[1]))
    cov_hits = [item[3] for item in scored_cov[:6]]
    omitted_cov = [item[3] for item in scored_cov[5:] if item[2]]

    # 2. Ruled-out namesakes
    dis_hits = query_disambig(name=surname, locality=locality)
    if person_id:
        for d in query_disambig(person_id=person_id):
            if d not in dis_hits:
                dis_hits.append(d)

    # 3. Active hypotheses
    hyp_hits = query_hypotheses(person_id=person_id) if person_id else []
    if surname:
        for h in query_hypotheses(text=surname):
            if h not in hyp_hits:
                hyp_hits.append(h)

    # 4. Open leads
    lead_hits = extract_matching_leads(keywords, limit=6)

    # 5. Local SQLite FTS5 corpus hits (0 network calls!)
    corpus_hits: list[dict] = []
    if search_index is not None and db_path.is_file() and (surname or locality):
        q_terms = " ".join(t for t in [surname, locality] if t)
        try:
            corpus_hits = search_index(q_terms, db_path=db_path, kind="html_row", limit=8)
            if not corpus_hits and surname:
                corpus_hits = search_index(surname, db_path=db_path, limit=8)
        except Exception:
            corpus_hits = []

    # 6. Film maps, open-archive hints, regional OCR/index priors, query variants, FAN anchors & portal status
    mapped_films = lookup_films(locality=locality) if locality else []
    extra_places = " ".join(keywords[2:5]) if len(keywords) > 2 else ""
    region_blob = f"{locality or ''} {extra_places} {surname or ''} {target_title}"
    priors = matching_priors(region_blob)
    target_ev_bits = ""
    if person_id and person_id in people:
        target_ev_bits = " ".join(
            f"{e.get('date', '')} {e.get('place', '')}".strip()
            for e in (people[person_id].get("events") or [])
            if isinstance(e, dict)
        )
    archive_hint_blob = f"{region_blob} {target_ev_bits}".strip()
    open_archive_hints = format_open_archive_hints(archive_hint_blob, max_archives=2, max_gated=3)
    pivots = extract_collateral_pivots(person_id, tree_path=tree_path) if person_id else {
        "dialectal_variants": dialectal_variants(surname or ""),
        "ocr_variants": ocr_variants(surname or ""),
        "addresses": [],
        "collateral_pivot_queries": [],
    }
    fan_anchors: list[str] = []
    if person_id and person_id in people:
        ptarget = people[person_id]
        fan_blob = " ".join([
            ptarget.get("summary", ""),
            ptarget.get("notes", ""),
            *(f"{e.get('place','')} {e.get('note','')}" for e in ptarget.get("events", [])),
        ])
        for m in FAN_ROLE_RE.finditer(fan_blob):
            snippet = m.group(0).strip()
            if snippet not in fan_anchors:
                fan_anchors.append(snippet[:100])
    portal_pf = evaluate_portals()

    # 6b. Optional compact FAN_LEADS block from materialized SQLite hypergraph (<= 150 tokens)
    fan_lead_lines: list[str] = []
    if include_fan and has_fan_tables is not None and query_fan is not None and format_brief_fan_leads is not None and (person_id or surname):
        resolved_tree = Path(tree_path).resolve()
        inferred_root = resolved_tree.parents[1] if resolved_tree.parent.name == "family" else resolved_tree.parent
        fan_db = Path(db_path)
        if fan_db == DEFAULT_DB and not fan_db.is_file():
            if inferred_root == ROOT.resolve() and resolve_corpus_db is not None:
                fan_db = resolve_corpus_db(ROOT, None)
            else:
                fan_db = inferred_root / ".cache/corpus.db"
        if has_fan_tables(fan_db):
            try:
                fan_res = query_fan(
                    person_id=person_id or "",
                    surname="" if person_id else (surname or ""),
                    hops=2,
                    limit=5,
                    root=inferred_root,
                    db_path=fan_db,
                )
                fan_lead_lines = format_brief_fan_leads(fan_res, max_leads=3, max_tokens=150)
            except (OSError, ValueError, RuntimeError, sqlite3.Error):
                fan_lead_lines = []

    ceiling_line = ""
    ceiling_is_stop = False
    if person_id:
        try:
            ceiling_line, ceiling_is_stop = format_person_ceiling_brief_line(person_id, tree_path=tree_path)
        except Exception:
            ceiling_line, ceiling_is_stop = "", False

    # 6c. Cross-service CRDT blackboard live lease & clue awareness (tools/blackboard.py)
    bb_lines: list[str] = []
    if person_id:
        try:
            import blackboard as _bb

            resolved_tree = Path(tree_path).resolve()
            bb_root = resolved_tree.parents[1] if resolved_tree.parent.name == "family" else resolved_tree.parent
            bb_state = _bb.load_state(bb_root)
            for holder in bb_state.active_leases().values():
                if holder.get("person_id") == person_id and holder.get("run_id") != run_id:
                    bb_lines.append(
                        f"- **ACTIVE PEER LEASE ({holder.get('service', 'peer')}/{holder.get('run_id', '')}):** "
                        f"`{holder.get('archival_id', '')}` band `{holder.get('band', '')}` — do not duplicate; pivot or choose a disjoint unit."
                    )
            # Build a lightweight token set of archival units already closed in search-coverage.json
            # for this person OR target locality so stale peer clues ("KB999-01-X unread",
            # "Archival Unit B unread", "Vol. 9999 remains unread") never cause duplicate browser sweeps.
            closed_cov_blob = ""
            cov_file = bb_root / "project/search-coverage.json"
            if cov_file.is_file():
                try:
                    closed_parts = []
                    loc_low = (locality or "").strip().lower()
                    for crow in json.loads(cov_file.read_text(encoding="utf-8")).get("entries", []):
                        cst = str(crow.get("status") or "").lower()
                        if cst not in {"exhausted_negative", "exhausted_with_hits", "gap_confirmed"}:
                            continue
                        cpids = set(crow.get("people") or crow.get("person_ids") or [])
                        cloc = str(crow.get("locality") or "").lower()
                        if person_id in cpids or (loc_low and len(loc_low) >= 4 and loc_low in cloc):
                            closed_parts.append(
                                f"{crow.get('archival_id', '')} {crow.get('series', '')} "
                                f"{crow.get('scope', '')} {crow.get('notes', '')}"
                            )
                    closed_cov_blob = " ".join(closed_parts).lower()
                except (OSError, ValueError):
                    closed_cov_blob = ""

            _unit_tok_re = re.compile(
                r"\b(?:anc-[\w-]+|dgs\s*\d+|fhl\s*\d+|vol\.?\s*\d+|kb\d+-\d+-[a-z]+|uid\s*\d{5,7}|archion-\d+)\b",
                re.I,
            )
            for clue in bb_state.clues.values():
                if clue.get("person_id") == person_id:
                    summary = str(clue.get("summary") or "")
                    clue_toks = [m.group(0).lower() for m in _unit_tok_re.finditer(summary)]
                    if clue_toks and closed_cov_blob and all(tok in closed_cov_blob for tok in clue_toks):
                        continue
                    bb_lines.append(
                        f"- **Peer Clue ({clue.get('service', 'peer')}/{clue.get('run_id', '')}):** {summary}"
                    )
        except Exception:
            bb_lines = []

    contrib_media = _contributions_media_dir(ROOT)
    out: list[str] = [
        f"# Brief: {target_title} | Run `{run_id}`",
        f"- **Rules:** Write ONLY `research/contributions/{run_id}/` & `{contrib_media}/{run_id}/` (`--no-checkpoint`; never edit canonical files). Never read full `tree.json`/`sources.json`/`research-leads.md`; use `genealogy coverage`, `genealogy antenati --compact`, and `genealogy blackboard` (`lease`/`negative`/`clue`) for multi-agent coordination. Park offline walls silently; reply <600t pointing to `report.md`.",
        "- **Images & proof of absence:** Route multi-page scans through `genealogy image-broker` (register -> sheet/OCR -> bounded deliver). `exhausted_negative`/`gap_confirmed` coverage and `add_ceilings` must declare `evidence_level: full_read` (contact-sheet triage never proves absence). Stage via `genealogy stage SPEC.json --strict`.",
    ]
    if ceiling_line and ceiling_is_stop:
        out.append(ceiling_line)
        out.append(
            "- **What this ceiling covers:** only the search for this person's parents. Siblings, children, later "
            "records that could name the parents, and unread parts of records already held stay open unless logged."
        )
    if bb_lines:
        out.extend(bb_lines[:4])
    out.append("")

    if subgraph_lines:
        portrait_line = format_person_portrait_brief_line(person_id, portraits_path=portraits_path) if person_id else ""
        context_line = format_person_context_brief_line(person_id, tree_path=tree_path) if person_id else ""
        archived_certs_line = format_archived_vital_certs_line(person_id, tree, tree_path=tree_path) if person_id else ""
        sec1 = ["## 1. Local Tree Subgraph (2-gen window)", *subgraph_lines]
        if ceiling_line and not ceiling_is_stop:
            sec1.append(ceiling_line)
        if archived_certs_line:
            sec1.append(archived_certs_line)
        if portrait_line:
            sec1.append(portrait_line)
        if context_line:
            sec1.append(context_line)
        sec1.append("")
        out += sec1

    if cov_hits:
        out.append("## 2. Exhausted Coverage (DO NOT RE-SEARCH)")
        shown_aids = set()
        for c in cov_hits[:5]:
            aid = str(c.get("archival_id") or "").strip()
            if aid:
                shown_aids.add(aid)
            aid_tag = f" [{aid}]" if aid else ""
            out.append(f"- `{c['id']}` [{c['status'].upper()}] {c['locality']} | {c['series']} ({c['years']}){aid_tag}: {c['scope'][:80]}")
        if omitted_cov:
            extra_aids = []
            seen_extra = set()
            for c in omitted_cov:
                # Many entries carry the book or film number only in the series text.
                aids = [str(c.get("archival_id") or "").strip()]
                if not aids[0]:
                    aids = re.findall(r"\b\d{5,9}\b", str(c.get("series") or ""))
                for aid in aids:
                    if aid and aid not in shown_aids and aid not in seen_extra:
                        seen_extra.add(aid)
                        extra_aids.append(f"`{aid if len(aid) <= 24 else aid[:21] + '...'}`")
            if extra_aids:
                shown_extra = extra_aids[:MAX_EXTRA_COVERED_IDS]
                tail = f" (+{len(extra_aids) - len(shown_extra)} more)" if len(extra_aids) > len(shown_extra) else ""
                out.append(
                    f"- **More covered IDs ({len(omitted_cov)} omitted):** {', '.join(shown_extra)}{tail}. "
                    "Before opening any unit, run `genealogy coverage check --id ID`."
                )
        out.append("")
    else:
        out.extend(["## 2. Exhausted Coverage: none logged (run `genealogy coverage check` first).", ""])

    if dis_hits:
        out.append("## 3. Ruled-Out Namesakes (SKIP)")
        for d in dis_hits[:3]:
            out.append(f"- `{d['id']}` {d['namesake_name']} ({d['locality']}, {d['years']}): {d['reason_excluded'][:75]}")
        out.append("")
    else:
        out.extend(["## 3. Ruled-Out Namesakes: none logged.", ""])

    if hyp_hits:
        out.append("## 4. Active Hypotheses & Conflicts")
        for h in hyp_hits[:3]:
            out.append(f"- `{h['id']}` [{h['status']}] {h['claim'][:105]} | Test: {h['discriminating_test'][:75]}")
        out.append("")
    else:
        out.extend(["## 4. Active Hypotheses & Conflicts: none logged.", ""])

    out.append("## 5. Matching Open Leads")
    out.extend(lead_hits[:4] if lead_hits else ["- None matched."])
    out.append("")

    if corpus_hits:
        out.append("## 6. Local Corpus Hits (`.cache/corpus.db`)")
        for h in corpus_hits[:3]:
            out.append(f"- [{h['kind']}] `{h['rel_path']}` ({h['locator']}): {h['body'][:85]}")
        out.append("")
    elif search_index is not None:
        out.extend(["## 6. Local Corpus Hits: none cached.", ""])

    target_years: list[int] = []
    if person_id and person_id in people:
        for ev in people[person_id].get("events", []):
            m_yr = re.search(r"\b((?:15|16|17|18|19|20)\d{2})\b", str(ev.get("date") or ""))
            if m_yr:
                yr = int(m_yr.group(1))
                if yr not in target_years:
                    target_years.append(yr)
        target_years = target_years[:2]

    out += [
        "## 7. Mapped Films, FAN Anchors, Variants & Guardrails",
    ]
    shown_film_ids: set[str] = set()
    if mapped_films:
        for fm in mapped_films[:2]:
            shown_film_ids.add(str(fm.get("id") or "").lower())
            if fm.get("dgs"):
                shown_film_ids.add(str(fm["dgs"]).lower())
            lm = "; ".join(f"{x['range']}={str(x['label'])[:55]}" for x in fm.get("landmarks", [])[:2])
            cal_bit = ""
            if target_years:
                anc = extract_frame_year_anchors(fm.get("landmarks"), texts=[fm.get("notes", "")])
                for yr in target_years:
                    est = interpolate_frame(anc, float(yr), total_images=fm.get("total_images"))
                    if est:
                        cal_bit = f" | Est. start ({yr}): ~frame {est['estimated_frame']} ({est['method']}; verify)"
                        break
            out.append(f"- **Film `{fm['id']}`** [{fm['access']}]: {fm['series']} | {lm}{cal_bit}")
    if target_years and cov_hits:
        cov_texts_by_unit: dict[str, list[str]] = defaultdict(list)
        for c in cov_hits:
            aid = str(c.get("archival_id") or "").strip()
            if not aid or aid.lower() in shown_film_ids:
                continue
            cov_texts_by_unit[aid].append(f"{c.get('scope', '')} {c.get('notes', '')}")
        cal_hints = 0
        for aid, txts in cov_texts_by_unit.items():
            anc = extract_frame_year_anchors(texts=txts)
            if len(anc) < 2:
                continue
            for yr in target_years:
                est = interpolate_frame(anc, float(yr))
                if est:
                    out.append(
                        f"- **Frame calibration hint:** `{aid}` ~frame {est['estimated_frame']} for {yr} "
                        f"({est['method']} from prior coverage; verify visually)"
                    )
                    cal_hints += 1
                    break
            if cal_hints >= 2:
                break
    if pivots.get("dialectal_variants") or pivots.get("ocr_variants"):
        out.append(f"- **Variants:** dialectal={', '.join(pivots.get('dialectal_variants',[])[:5])} | OCR={', '.join(pivots.get('ocr_variants',[])[:4])}")
    if pivots.get("given_name_variants"):
        out.append(f"- **Given-name spellings (try these in local files too, before logging a negative):** {', '.join(pivots['given_name_variants'])}")
    if pivots.get("addresses") or fan_anchors or pivots.get("collateral_pivot_queries"):
        bits = []
        if pivots.get("addresses"):
            bits.append("addr=" + ", ".join(pivots["addresses"][:2]))
        if fan_anchors:
            bits.append("FAN=" + "; ".join(fan_anchors[:3]))
        if pivots.get("collateral_pivot_queries"):
            bits.append("pivots=" + "; ".join(pivots["collateral_pivot_queries"][:3]))
        out.append(f"- **FAN & Pivots:** {' | '.join(bits)}")
    if fan_lead_lines:
        out.extend(fan_lead_lines)
    if open_archive_hints:
        out.extend(open_archive_hints)
    if priors:
        for q in priors[:2]:
            q_short = f"{q[:170]}..." if len(q) > 170 else q
            out.append(f"- **Prior:** {q_short}")
    if portal_pf.get("needs_user"):
        needs_user = portal_pf["needs_user"]
        priority_origins = {
            "familysearch.org", "ancestry.com", "antenati.cultura.gov.it",
            "archion.de", "newspapers.com", "fold3.com",
            "you.23andme.com", "gedmatch.com", "familytreedna.com",
        }
        prioritized = sorted(
            needs_user,
            key=lambda x: (0 if x.get("origin") in priority_origins else 1, x.get("origin", "")),
        )
        shown = prioritized[:6]
        gated = ", ".join(f"{x['origin']}({x['status']})" for x in shown)
        extra = (
            f" (+{len(prioritized) - len(shown)} more in portal-status.json)"
            if len(prioritized) > len(shown)
            else ""
        )
        out.append(f"- **Portal Caution (needs user clear/login):** {gated}{extra}")
    out += [
        "- **Pivots & Second-Reading:** Check processetti, notarial records, collaterals, and local press; record an independent blind `second-reading.md` before promoting `verified`/`documented`/`strongly_supported`.",
        "- **Epistemic Schema v2 (`status` + `basis`):** `verified` (>=2 primaries, >=1 original, or original+DNA) | `documented` (>=1 original/parish>=1538) | `strongly_supported` (90-98%) | `likely` (65-85%, gap/single census; no `probable`) | `candidate` | `disputed` (`HYP-NNN`). `basis`: `original_record`, `parish_transcription`, `secondary_compilation`, `heraldic_visitation`, `indirect_records`, `family_memory`, `obituary`, `dna`, `estimated`, `provisional_reading`.",
        "- **Logs:** `genealogy friction log ...` (bugs) | `genealogy friction spark --lens <architecture|methodology|product> ...` (improvements).",
    ]

    # Optional or smart-triggered RFC-012 Lifepath Discriminator Card (strictly budget-guarded)
    resolved_tree = Path(tree_path).resolve()
    inferred_root = resolved_tree.parents[1] if resolved_tree.parent.name == "family" else resolved_tree.parent
    local_hyps = hyp_hits
    local_hyp_path = inferred_root / "project/hypotheses.json"
    if person_id and inferred_root != ROOT.resolve() and local_hyp_path.is_file():
        try:
            local_hyps = query_hypotheses(path=local_hyp_path, person_id=person_id)
        except (OSError, ValueError):
            local_hyps = hyp_hits

    if person_id and include_lifepath is not False and detect_active_identity_hypothesis is not None and format_brief_lifepath_card is not None:
        auto_hyp_id = detect_active_identity_hypothesis(person_id, local_hyps, dis_hits)
        want_card = (include_lifepath is True) or (include_lifepath is None and auto_hyp_id is not None)
        if want_card:
            base_tokens = len("\n".join(out) + "\n") // 4
            card_budget: int | None = COMPACT_CARD_MAX_TOKENS
            if include_lifepath is None:
                if base_tokens <= AUTO_LIFEPATH_MAX_BRIEF_TOKENS:
                    remaining = AUTO_LIFEPATH_MAX_BRIEF_TOKENS - base_tokens - 14
                    card_budget = min(COMPACT_CARD_MAX_TOKENS, remaining) if remaining >= 90 else None
                else:
                    card_budget = 190
            if card_budget is not None:
                lifepath_db = Path(db_path)
                if lifepath_db == DEFAULT_DB and inferred_root != ROOT.resolve():
                    lifepath_db = inferred_root / ".cache/corpus.db"
                try:
                    lp_lines = format_brief_lifepath_card(
                        person_id,
                        repo_root=inferred_root,
                        db_path=lifepath_db,
                        focus_hyp_id=auto_hyp_id or "",
                        max_tokens=card_budget,
                    )
                except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error):
                    lp_lines = []
                if lp_lines:
                    section = ["## 4b. Lifepath Discriminator Card (RFC-012)", *lp_lines, ""]
                    insert_at = next(
                        (idx for idx, line in enumerate(out) if line == "## 5. Matching Open Leads"),
                        len(out),
                    )
                    candidate_out = out[:insert_at] + section + out[insert_at:]
                    cand_tokens = len("\n".join(candidate_out) + "\n") // 4
                    if (
                        include_lifepath is True
                        or base_tokens > AUTO_LIFEPATH_MAX_BRIEF_TOKENS
                        or cand_tokens <= AUTO_LIFEPATH_MAX_BRIEF_TOKENS
                    ):
                        out = candidate_out

    # Optional or smart-triggered DNA/NPE card (when local DNA analyzer module is installed)
    if person_id and include_dna is not False and detect_dna_target is not None and format_brief_dna_card is not None:
        dna_case = detect_dna_target(person_id, tree=tree, hypotheses=local_hyps)
        if include_dna is True or (include_dna is None and dna_case is not None):
            dna_db = DEFAULT_DNA_DB
            try:
                dna_lines = format_brief_dna_card(
                    person_id,
                    tree=tree,
                    hypotheses=local_hyps,
                    db_path=dna_db,
                    max_tokens=DNA_CARD_MAX_TOKENS,
                )
            except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error):
                dna_lines = []
            if dna_lines:
                dna_sec = ["## 4c. Genetic / NPE Context", *dna_lines, ""]
                insert_at = next(
                    (idx for idx, line in enumerate(out) if line == "## 5. Matching Open Leads"),
                    len(out),
                )
                candidate_out = out[:insert_at] + dna_sec + out[insert_at:]
                cand_tokens = len("\n".join(candidate_out) + "\n") // 4
                if include_dna is True or cand_tokens <= AUTO_LIFEPATH_MAX_BRIEF_TOKENS:
                    out = candidate_out

    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--person", default=None, help="Canonical person ID from family/tree.json")
    parser.add_argument("--locality", default=None)
    parser.add_argument("--surname", default=None)
    parser.add_argument("--run-id", default="<RUN-ID>")
    parser.add_argument("--tree", default=str(DEFAULT_TREE))
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--no-fan", action="store_true", help="Omit compact FAN_LEADS hypergraph block")
    lp_grp = parser.add_mutually_exclusive_group()
    lp_grp.add_argument("--lifepath", action="store_true", help="Include compact RFC-012 Lifepath Discriminator Card")
    lp_grp.add_argument("--no-lifepath", action="store_true", help="Omit RFC-012 Lifepath Discriminator Card")
    dna_grp = parser.add_mutually_exclusive_group()
    dna_grp.add_argument("--dna", action="store_true", help="Include compact DNA and pedigree card")
    dna_grp.add_argument("--no-dna", action="store_true", help="Omit DNA and pedigree card")
    parser.add_argument("--out", default=None, help="Optional output markdown file")
    args = parser.parse_args(argv)

    if not any((args.person, args.locality, args.surname)):
        sys.exit("Specify --person ID and/or --locality / --surname.")

    include_lp = True if args.lifepath else (False if args.no_lifepath else None)
    include_dna = True if args.dna else (False if args.no_dna else None)
    text = compile_brief(
        person_id=args.person,
        locality=args.locality,
        surname=args.surname,
        run_id=args.run_id,
        tree_path=Path(args.tree),
        db_path=Path(args.db),
        include_fan=not args.no_fan,
        include_lifepath=include_lp,
        include_dna=include_dna,
    )
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Wrote brief to {args.out} ({len(text):,} bytes, ~{len(text)//4:,} tokens)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as err:
        sys.exit(str(err))
