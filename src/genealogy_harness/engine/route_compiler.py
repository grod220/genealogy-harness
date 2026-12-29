"""Deterministic Leaf Route Compiler & Record-First Docket Generator (Harness v2 — Module B).

Replaces person-by-person wave dispatch with Record-First Docket Cards and
explicit per-leaf Closing Checklists across ALL priority lines (biological,
adoptive/legal, and step/in-law) with ZERO generation depth caps.

Core capabilities:
1. `archion-docket` : Consolidates all Archion-routed open/proof leaves by
   `(volume_id / parish, unread_year_intervals)`, flags non-Archion alternatives
   (RFC-022), and ranks by questions answered per load for the Jan 3 deadline.
2. `ready-to-close` : Identifies open leaves already backed by explicit
   person-linked `full_read` negative coverage (`>=3` full_read negatives or
   `>=2` with a confirmed register gap/wall) for zero-load blind closure review.
3. `dockets`        : Builds Record-First Docket Cards across ALL portals
   (`archion.de`, `familysearch.org`, `ancestry.com`, `data.matricula-online.eu`,
   `public_domain_town_books`), attaching every waiting leaf to its shared book/town.
4. `checklist`      : Compiles a leaf's machine-readable Closing Checklist.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from genealogy_harness.config import resolve_archive_root as resolve_root
from genealogy_harness.engine import interval_ledger as il

_VOLUME_HINT_RE = re.compile(
    r"\b(ARCHION-\d{5,7}|DGS[\s-]*0*\d{6,10}|ANC-\d{4,6}(?:-\d+)?|ARCINSYS-\d{5,9}|KB\d{2,4}[-_]\d{1,3}(?:[-_][A-Za-z0-9]+)?)\b",
    re.IGNORECASE,
)

# Public-domain town-book jurisdictions (generic states/provinces; town-level routing comes from film-maps/event ledger)
_PUBLIC_DOMAIN_TOWNS = {
    "massachusetts", "connecticut", "new hampshire", "vermont", "maine",
    "new york", "nova scotia", "scotia", "boston", "plymouth", "salem",
    "concord", "cambridge", "hartford", "albany", "new england",
}

_GERMAN_ARCHION_LOCS = {
    "germany", "deutschland", "preussen", "prussia", "oldenburg", "pomerania",
    "pommern", "harz", "magdeburg", "halberstadt", "thuringia", "thueringen",
    "sachsen-anhalt", "saxony", "sachsen", "anhalt", "kassel", "hessen",
    "schleswig", "holstein", "baden", "mecklenburg", "brandenburg", "hannover",
    "niedersachsen", "westfalen", "westphalia", "danzig", "stettin",
}

_MATRICULA_LOCS = {"paderborn", "muenster", "osnabrueck", "wuerzburg", "augsburg", "passau", "regensburg", "wien", "graz"}

_TIER_WEIGHT = {
    "direct_bio": 1.0,
    "adoptive_legal": 0.92,
    "step_inlaw": 0.85,
}


def _load_volume_spans(root: Path) -> dict[str, tuple[int, int]]:
    """Load verified volume date spans dynamically from project/film-maps.json (archive-local)."""
    spans: dict[str, tuple[int, int]] = {}
    fm_path = root / "project/film-maps.json"
    if not fm_path.is_file():
        return spans
    try:
        raw = json.loads(fm_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return spans
    entries = raw.get("films", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    for ent in entries:
        if not isinstance(ent, dict):
            continue
        raw_id = str(ent.get("id") or ent.get("volume_id") or ent.get("dgs") or "").strip()
        if not raw_id:
            continue
        yrs = il.parse_year_intervals(str(ent.get("years") or ent.get("series") or ent.get("title") or ""))
        if not yrs:
            continue
        span = (min(a for a, _ in yrs), max(b for _, b in yrs))
        spans[raw_id.upper()] = span
        canon_id = il.canonical_volume_id(
            raw_id,
            repo=str(ent.get("repository") or ent.get("portal") or ""),
            series=str(ent.get("title") or ent.get("series") or ""),
            url=str(ent.get("url") or ""),
        )
        if canon_id and not canon_id.endswith(":unscoped"):
            spans[canon_id.upper()] = span
    return spans


def _volume_overlaps_window(vol_id: str, win_lo: int, win_hi: int, spans: dict[str, tuple[int, int]] | None = None) -> bool:
    span = (spans or {}).get(vol_id.upper())
    if not span:
        return True
    return not (span[1] < win_lo or span[0] > win_hi)


def _load_online_frontier(root: Path) -> list[dict[str, Any]]:
    """Run tools/frontier.py --all-roots --include-step-inlaws --online-only --json."""
    frontier_py = root / "tools/frontier.py"
    if not frontier_py.is_file():
        return []
    res = subprocess.run(
        [sys.executable, str(frontier_py), "--all-roots", "--include-step-inlaws", "--online-only", "--json", "--limit", "5000"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return []
    try:
        data = json.loads(res.stdout)
        return data if isinstance(data, list) else []
    except ValueError:
        return []


def _extract_volume_refs(pivot_hint: str, person_summary: il.PersonCoverageSummary | None) -> list[str]:
    vols: list[str] = []
    for m in _VOLUME_HINT_RE.finditer(pivot_hint or ""):
        raw = m.group(1).upper()
        if raw.startswith("DGS"):
            digits = re.sub(r"\D", "", raw)
            vols.append(f"DGS-{digits.zfill(9)}")
        else:
            vols.append(re.sub(r"\s+", "-", raw))
    if person_summary:
        for v in sorted(person_summary.volumes_full_read):
            if not v.endswith(":unscoped") and v not in vols:
                vols.append(v)
    return list(dict.fromkeys(vols))


def _classify_portal_route(item: dict[str, Any], vols: list[str]) -> tuple[str, list[str]]:
    """Return `(primary_portal, alt_portals)` for a frontier leaf."""
    hint = str(item.get("pivot_hint") or "").lower()
    locs = {str(l).lower() for l in (item.get("localities") or [])}
    alts: list[str] = []

    if any(v.startswith("ARCHION-") for v in vols) or "archion" in hint:
        if any(v.startswith("ANC-") for v in vols) or ("ancestry" in hint and ("church" in hint or "kb" in hint or "baptism" in hint or "marriage" in hint)):
            alts.append("ancestry.com")
        if any(v.startswith("DGS-") for v in vols) or ("familysearch" in hint and ("film" in hint or "dgs" in hint)):
            alts.append("familysearch.org")
        if any(v.startswith("MAT-") for v in vols) or "matricula" in hint:
            alts.append("data.matricula-online.eu")
        # Note: state-archive finding aids (arcinsys/landesarchiv) are NOT digitized churchbook
        # substitutes and must never demote Archion-exclusive churchbooks to Defer.
        return "archion.de", alts

    if any(v.startswith("MAT-") for v in vols) or "matricula" in hint or (locs & _MATRICULA_LOCS):
        return "data.matricula-online.eu", ["archion.de"] if (locs & _GERMAN_ARCHION_LOCS) else []

    if locs & _GERMAN_ARCHION_LOCS:
        if any(v.startswith("ANC-") for v in vols) or "ancestry" in hint:
            return "ancestry.com", ["archion.de", "familysearch.org"]
        if any(v.startswith("DGS-") for v in vols):
            return "archion.de", ["familysearch.org"]
        return "archion.de", []

    if "amsterdam" in locs or "stadsarchief" in hint:
        return "archief.amsterdam", ["familysearch.org"]

    if locs & _PUBLIC_DOMAIN_TOWNS:
        return "public_domain_town_books", ["ancestry.com", "familysearch.org"]

    if "familysearch" in hint and "ancestry" in hint:
        return "ancestry.com", ["familysearch.org"]
    if "ancestry" in hint:
        return "ancestry.com", ["familysearch.org"]
    if "familysearch" in hint:
        return "familysearch.org", ["ancestry.com"]
    return "familysearch.org", ["ancestry.com"]


def _target_year_window(est_birth: int | None, generation: int) -> tuple[int, int]:
    """Compute plausible parent-marriage / target-baptism search window `[lo, hi]`."""
    if est_birth and 1450 <= est_birth <= 1980:
        return (max(1500, est_birth - 30), min(2025, est_birth + 5))
    # Coarse generation fallback anchored to ~1985 root
    approx = max(1520, 1985 - generation * 29)
    return (max(1500, approx - 35), min(2025, approx + 20))


def compile_routes(root: Path | None = None, *, include_blackboard: bool = True) -> dict[str, Any]:
    """Compile checklists, ready-to-close leaves, and Record-First Docket Cards."""
    root_path = Path(root) if root else resolve_root()
    ledger = il.build_interval_ledger(root_path, include_blackboard=include_blackboard)
    volume_spans = _load_volume_spans(root_path)
    frontier_items = _load_online_frontier(root_path)

    checklists: list[dict[str, Any]] = []
    ready_to_close: list[dict[str, Any]] = []
    docket_groups: dict[tuple[str, str], dict[str, Any]] = {}

    for item in frontier_items:
        pid = str(item.get("person_id") or "")
        if not pid:
            continue
        gen = int(item.get("generation") or 0)
        est_birth = item.get("est_birth_year")
        tier = str(item.get("lineage_tier") or "direct_bio")
        cstate = str(item.get("ceiling_state") or "online_open")
        guessed_cov = int(item.get("coverage_hits") or 0)
        locs = [str(l) for l in (item.get("localities") or [])]
        hint = str(item.get("pivot_hint") or "")
        ps = ledger.by_person.get(pid)

        exp_total = ps.explicit_total if ps else 0
        exp_fr_neg = ps.explicit_full_read_negatives if ps else 0
        exp_gap_wall = ps.explicit_gap_or_wall if ps else 0
        exp_gap_confirmed = ps.explicit_gap_confirmed if ps else 0
        exp_partial = ps.explicit_partial if ps else 0
        fr_classes = set(ps.full_read_record_classes) if ps else set()

        win_lo, win_hi = _target_year_window(est_birth, gen)
        vols = [v for v in _extract_volume_refs(hint, ps) if _volume_overlaps_window(v, win_lo, win_hi, volume_spans)]
        primary_portal, alt_portals = _classify_portal_route(item, vols)

        # Filter out alternative portals whose only referenced volumes for this leaf are access_blocked
        usable_alt_portals: list[str] = []
        for ap in alt_portals:
            ap_vols = [
                v for v in vols
                if (ap == "familysearch.org" and v.startswith("DGS-"))
                or (ap == "ancestry.com" and v.startswith("ANC-"))
                or (ap == "data.matricula-online.eu" and v.startswith("MAT-"))
                or (ap == "archion.de" and v.startswith("ARCHION-"))
            ]
            if ap_vols and all(
                any(vr.access_blocked for vr in ledger.by_volume.get(v, []))
                for v in ap_vols
            ):
                continue
            usable_alt_portals.append(ap)
        alt_portals = usable_alt_portals

        # Evaluate unread intervals across ALL linked volumes (no arbitrary [:4] cap)
        route_items: list[dict[str, Any]] = []
        # Prefer volume IDs belonging to the primary portal when keying docket cards
        matching_vols = [
            v for v in vols
            if (primary_portal == "archion.de" and v.startswith("ARCHION-"))
            or (primary_portal == "familysearch.org" and v.startswith("DGS-"))
            or (primary_portal == "ancestry.com" and v.startswith("ANC-"))
            or (primary_portal == "data.matricula-online.eu" and v.startswith("MAT-"))
        ]
        primary_vol = matching_vols[0] if matching_vols else ""
        if vols:
            for vid in vols:
                rem_yrs = ledger.remaining_years(vid, win_lo, win_hi, include_gaps=True)
                vrs = ledger.by_volume.get(vid, [])
                cov_yrs = il.merge_intervals([iv for v in vrs for iv in v.full_read_years])
                gap_yrs = il.merge_intervals([iv for v in vrs for iv in v.gap_confirmed_years])
                gap_conf = any(v.gap_confirmed for v in vrs)
                acc_blk = any(v.access_blocked for v in vrs)
                route_items.append({
                    "volume_id": vid,
                    "repo": vrs[0].repo if vrs else primary_portal,
                    "target_years": [win_lo, win_hi],
                    "covered_full_read_years": [list(x) for x in cov_yrs],
                    "gap_confirmed_years": [list(x) for x in gap_yrs],
                    "remaining_years": [list(x) for x in rem_yrs],
                    "gap_confirmed": gap_conf,
                    "access_blocked": acc_blk,
                    # Only unblocked full interval coverage (full_read_years U gap_confirmed_years)
                    # covering the leaf's target window satisfies a route. An out-of-window gap never closes it.
                    "satisfied": (not rem_yrs) and not acc_blk,
                })
        else:
            top_loc = locs[0].lower() if locs else "unknown"
            route_items.append({
                "volume_id": f"{primary_portal}:{top_loc}",
                "repo": primary_portal,
                "target_years": [win_lo, win_hi],
                "covered_full_read_years": [],
                "gap_confirmed_years": [],
                "remaining_years": [[win_lo, win_hi]],
                "gap_confirmed": False,
                "access_blocked": False,
                "satisfied": False,
            })

        all_routes_satisfied = bool(route_items) and all(r["satisfied"] for r in route_items)
        has_both_vital_classes = (
            ("baptism_birth" in fr_classes and "marriage" in fr_classes)
            or ("mixed" in fr_classes)
        )
        missing_classes = [c for c in ("baptism_birth", "marriage") if c not in fr_classes and "mixed" not in fr_classes]
        # Ready-to-close criteria: EVERY linked route must have 0 remaining years in [win_lo, win_hi]
        # (subtracting full_read_years U gap_confirmed_years, never access_blocked)
        # AND explicit person-linked full_read/gap coverage must cover BOTH baptism_birth AND marriage
        # (or an explicit mixed vital book). Unclassified or baptism-only rows never close a leaf.
        is_ready_close = (
            cstate == "online_open"
            and all_routes_satisfied
            and exp_fr_neg >= 1
            and has_both_vital_classes
        )

        checklist_entry = {
            "person_id": pid,
            "name": str(item.get("name") or pid),
            "generation": gen,
            "est_birth_year": est_birth,
            "lineage_tier": tier,
            "ceiling_state": cstate,
            "localities": locs,
            "primary_portal": primary_portal,
            "alt_portals": alt_portals,
            "explicit_coverage_rows": exp_total,
            "explicit_full_read_negatives": exp_fr_neg,
            "explicit_gap_or_wall": exp_gap_wall,
            "explicit_gap_confirmed": exp_gap_confirmed,
            "explicit_partial_rows": exp_partial,
            "full_read_record_classes": sorted(fr_classes),
            "missing_record_classes": missing_classes,
            "guessed_keyword_hits": guessed_cov,
            "full_read_neg_ids": list(ps.full_read_neg_ids[:12]) if ps else [],
            "target_window": [win_lo, win_hi],
            "routes": route_items,
            "ready_to_close": is_ready_close,
            "frontier_score": float(item.get("score") or 0.0),
        }
        checklists.append(checklist_entry)

        if is_ready_close:
            ready_to_close.append({
                "person_id": pid,
                "name": checklist_entry["name"],
                "generation": gen,
                "lineage_tier": tier,
                "primary_portal": primary_portal,
                "explicit_full_read_negatives": exp_fr_neg,
                "explicit_gap_or_wall": exp_gap_wall,
                "full_read_neg_ids": checklist_entry["full_read_neg_ids"],
                "localities": locs[:3],
                "recommended_verifier": "codex" if primary_portal != "archion.de" else "claude:opus",
                "dispatch_cmd": f"python3 tools/claude_wave.py --persons {pid} --ceiling-closure --role workhorse --max-parallel 1",
            })

        # Group into Record-First Docket Card
        docket_key = primary_vol if primary_vol else f"{primary_portal}:{(locs[0].lower() if locs else 'unknown')}"
        gkey = (primary_portal, docket_key)
        grp = docket_groups.get(gkey)
        if grp is None:
            grp = {
                "docket_id": f"DOCKET-{primary_portal.split('.')[0].upper()}-{re.sub(r'[^A-Za-z0-9]+', '-', docket_key).strip('-')[:36]}",
                "portal": primary_portal,
                "volume_or_town": docket_key,
                "alt_portals": set(),
                "alt_leaf_count": 0,
                "localities": Counter(),
                "leaves": [],
                "target_intervals": [],
                "covered_intervals": [],
                "tier_counts": Counter(),
                "bio_weight_sum": 0.0,
                "min_gen": 99,
            }
            docket_groups[gkey] = grp

        grp["alt_portals"].update(alt_portals)
        if primary_portal == "archion.de" and (set(alt_portals) - {"archion.de"}):
            grp["alt_leaf_count"] += 1
        for l in locs[:3]:
            grp["localities"][l.lower()] += 1
        grp["leaves"].append({
            "person_id": pid,
            "name": checklist_entry["name"],
            "generation": gen,
            "lineage_tier": tier,
            "ceiling_state": cstate,
            "target_window": [win_lo, win_hi],
            "explicit_fr_neg": exp_fr_neg,
            "ready_to_close": is_ready_close,
        })
        grp["target_intervals"].append((win_lo, win_hi))
        for ri in route_items:
            if ri["volume_id"] == docket_key:
                for iv in ri["covered_full_read_years"]:
                    grp["covered_intervals"].append((int(iv[0]), int(iv[1])))
        grp["tier_counts"][tier] += 1
        grp["bio_weight_sum"] += _TIER_WEIGHT.get(tier, 0.8) * (1.15 if gen <= 7 else 1.0)
        grp["min_gen"] = min(grp["min_gen"], gen)

    # Finalize docket cards & rank by questions_answered_per_load
    dockets: list[dict[str, Any]] = []
    for grp in docket_groups.values():
        merged_targets = il.merge_intervals(grp["target_intervals"])
        merged_covered = il.merge_intervals(grp["covered_intervals"])
        unread = il.subtract_intervals(merged_targets, merged_covered)
        unread_years_span = sum((b - a + 1) for a, b in unread) or 25
        # Conservative load estimate: ~1.5 loads per unread year for churchbooks, capped [12, 180]
        est_loads = max(12, min(180, int(round(unread_years_span * 1.4))))
        leaf_count = len(grp["leaves"])
        # Defer an Archion docket ONLY when a strict majority (>50%) of its leaves have a usable
        # non-Archion alternative — one leaf with an alt must never demote an entire Archion parish!
        has_non_archion_alt = (
            bool(grp["alt_portals"] - {"archion.de"}) and (grp["alt_leaf_count"] * 2 > leaf_count)
            if grp["portal"] == "archion.de"
            else False
        )
        exclusivity_mult = 0.65 if (grp["portal"] == "archion.de" and has_non_archion_alt) else 1.0
        q_per_100_loads = round((grp["bio_weight_sum"] / max(1, est_loads)) * 100.0 * exclusivity_mult, 2)

        dockets.append({
            "docket_id": grp["docket_id"],
            "portal": grp["portal"],
            "volume_or_town": grp["volume_or_town"],
            "leaf_count": leaf_count,
            "bio_leaves": grp["tier_counts"].get("direct_bio", 0),
            "adoptive_leaves": grp["tier_counts"].get("adoptive_legal", 0),
            "step_inlaw_leaves": grp["tier_counts"].get("step_inlaw", 0),
            "min_gen": grp["min_gen"],
            "top_localities": [k for k, _ in grp["localities"].most_common(4)],
            "alt_portals": sorted(grp["alt_portals"]),
            "has_non_archion_alt": has_non_archion_alt,
            "target_years": [list(x) for x in merged_targets],
            "covered_full_read_years": [list(x) for x in merged_covered],
            "unread_years": [list(x) for x in unread],
            "estimated_loads": est_loads,
            "questions_per_100_loads": q_per_100_loads,
            "leaves": sorted(grp["leaves"], key=lambda x: (x["generation"], x["person_id"])),
        })

    dockets.sort(key=lambda d: (-d["questions_per_100_loads"], -d["bio_leaves"], -d["leaf_count"], d["min_gen"], d["docket_id"]))
    ready_to_close.sort(key=lambda r: (0 if r["lineage_tier"] == "direct_bio" else (1 if r["lineage_tier"] == "adoptive_legal" else 2), -r["explicit_full_read_negatives"], r["generation"], r["person_id"]))

    return {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ledger_stats": ledger.stats,
        "summary": {
            "total_online_leaves": len(checklists),
            "ready_to_close_count": len(ready_to_close),
            "total_dockets": len(dockets),
            "dockets_by_portal": dict(Counter(d["portal"] for d in dockets)),
            "leaves_by_portal": dict(Counter(c["primary_portal"] for c in checklists)),
            "multi_leaf_dockets": sum(1 for d in dockets if d["leaf_count"] >= 2),
            "leaves_in_multi_leaf_dockets": sum(d["leaf_count"] for d in dockets if d["leaf_count"] >= 2),
        },
        "ready_to_close": ready_to_close,
        "dockets": dockets,
        "checklists": {c["person_id"]: c for c in checklists},
    }


def render_archion_docket_md(compiled: dict[str, Any], *, limit: int = 40) -> str:
    """Render a clean Markdown Pre-Jan-3 Archion Ranked Docket."""
    arch_dockets = [d for d in compiled["dockets"] if d["portal"] == "archion.de"]
    excl = [d for d in arch_dockets if not d["has_non_archion_alt"]]
    alt = [d for d in arch_dockets if d["has_non_archion_alt"]]
    tot_leaves = sum(d["leaf_count"] for d in arch_dockets)
    tot_bio = sum(d["bio_leaves"] for d in arch_dockets)
    tot_est_loads = sum(d["estimated_loads"] for d in excl[:limit])

    lines = [
        "# Archion Ranked Docket (Record-First — Pre-January 3, 2027)",
        "",
        f"_Generated {compiled['generated_utc']} by `tools/route_compiler.py archion-docket` (Harness v2)._",
        "",
        f"- **Total Archion-routed open/proof leaves:** `{tot_leaves}` (`{tot_bio}` direct biological, `{sum(d['step_inlaw_leaves'] for d in arch_dockets)}` step/in-law)",
        f"- **Consolidated into:** `{len(arch_dockets)}` volume/parish docket cards (`{len(excl)}` Archion-exclusive, `{len(alt)}` with non-Archion alternatives)",
        f"- **Estimated loads for top {min(limit, len(excl))} Archion-exclusive dockets:** `~{tot_est_loads:,}` loads",
        "- **Rule:** Read/extract page entries blind (names, dates, villages, sponsors) BEFORE matching against the watch-list (`FRIC-588`), and run a seeded recall canary on negative bands (`tools/claim_verifier.py canary-seed`).",
        "",
        "## Priority 1: Archion-Exclusive Volumes & Parishes (Ranked by Questions / 100 Loads)",
        "",
        "| Rank | Volume / Parish | Leaves (Bio/Step) | Min G | Unread Years | Est Loads | Q/100L | Waiting Targets (sample) |",
        "|---:|---|---:|---:|---|---:|---:|---|",
    ]
    for i, d in enumerate(excl[:limit], 1):
        uy = ", ".join(f"{a}–{b}" for a, b in d["unread_years"][:3]) or "check gap"
        sample_p = ", ".join(f"`{x['person_id']}` (G{x['generation']})" for x in d["leaves"][:4])
        if len(d["leaves"]) > 4:
            sample_p += f" +{len(d['leaves']) - 4} more"
        lines.append(
            f"| {i} | `{d['volume_or_town']}` | {d['leaf_count']} ({d['bio_leaves']}b/{d['step_inlaw_leaves']}s) | G{d['min_gen']} | {uy} | {d['estimated_loads']} | {d['questions_per_100_loads']:.1f} | {sample_p} |"
        )
    if alt:
        lines.extend([
            "",
            "## Priority 2: German Leaves with Non-Archion Alternatives (Defer from Scarce Archion Loads)",
            "",
            "| Rank | Volume / Parish | Leaves | Alternatives | Unread Years | Waiting Targets |",
            "|---:|---|---:|---|---|---|",
        ])
        for i, d in enumerate(alt[:20], 1):
            uy = ", ".join(f"{a}–{b}" for a, b in d["unread_years"][:2]) or "check"
            sample_p = ", ".join(f"`{x['person_id']}`" for x in d["leaves"][:3])
            lines.append(
                f"| {i} | `{d['volume_or_town']}` | {d['leaf_count']} | {', '.join(d['alt_portals'])} | {uy} | {sample_p} |"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Deterministic Leaf Route Compiler & Record-First Docket Generator")
    ap.add_argument("--root", default="", help="Override archive root path")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_arch = sub.add_parser("archion-docket", help="Compile ranked Pre-Jan-3 Archion Docket")
    p_arch.add_argument("--limit", type=int, default=40)
    p_arch.add_argument("--write-md", default="", help="Optional path to write Markdown docket")
    p_arch.add_argument("--write-json", default="", help="Optional path to write JSON docket")
    p_arch.add_argument("--json", action="store_true")

    p_rtc = sub.add_parser("ready-to-close", help="List open leaves ready for zero-load blind closure review")
    p_rtc.add_argument("--limit", type=int, default=50)
    p_rtc.add_argument("--json", action="store_true")

    p_dock = sub.add_parser("dockets", help="List Record-First Docket Cards across portals")
    p_dock.add_argument("--portal", default="all")
    p_dock.add_argument("--limit", type=int, default=30)
    p_dock.add_argument("--json", action="store_true")

    p_chk = sub.add_parser("checklist", help="Show compiled Closing Checklist for one person")
    p_chk.add_argument("--person", required=True)
    p_chk.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    root = Path(args.root) if args.root else resolve_root()
    compiled = compile_routes(root)

    if args.cmd == "archion-docket":
        arch_dockets = [d for d in compiled["dockets"] if d["portal"] == "archion.de"]
        md = render_archion_docket_md(compiled, limit=args.limit)
        if args.write_md:
            out_md = Path(args.write_md)
            if not out_md.is_absolute():
                out_md = root / out_md
            out_md.parent.mkdir(parents=True, exist_ok=True)
            out_md.write_text(md, encoding="utf-8")
        if args.write_json:
            out_j = Path(args.write_json)
            if not out_j.is_absolute():
                out_j = root / out_j
            out_j.parent.mkdir(parents=True, exist_ok=True)
            out_j.write_text(json.dumps({"generated_utc": compiled["generated_utc"], "dockets": arch_dockets}, indent=2), encoding="utf-8")
        if args.json:
            print(json.dumps({"generated_utc": compiled["generated_utc"], "count": len(arch_dockets), "dockets": arch_dockets[: args.limit]}, indent=2))
        else:
            print(md)
        return 0

    if args.cmd == "ready-to-close":
        rtc = compiled["ready_to_close"][: args.limit]
        if args.json:
            print(json.dumps({"generated_utc": compiled["generated_utc"], "total": len(compiled["ready_to_close"]), "items": rtc}, indent=2))
        else:
            print(f"Ready-to-Close Queue (explicit person-linked full_read evidence): {len(compiled['ready_to_close'])} leaves")
            for i, r in enumerate(rtc, 1):
                print(
                    f"  {i:2d}. [{r['lineage_tier']:14s}] G{r['generation']:2d} `{r['person_id']}` ({r['name']}) "
                    f"| fr_neg={r['explicit_full_read_negatives']} gap/wall={r['explicit_gap_or_wall']} | portal={r['primary_portal']} | verifier={r['recommended_verifier']}"
                )
        return 0

    if args.cmd == "dockets":
        rows = compiled["dockets"]
        if args.portal and args.portal != "all":
            rows = [d for d in rows if d["portal"] == args.portal]
        top = rows[: args.limit]
        if args.json:
            print(json.dumps({"summary": compiled["summary"], "dockets": top}, indent=2))
        else:
            sm = compiled["summary"]
            print(f"Record-First Dockets: {sm['total_dockets']} cards covering {sm['total_online_leaves']} open/proof leaves "
                  f"({sm['multi_leaf_dockets']} shared multi-leaf dockets covering {sm['leaves_in_multi_leaf_dockets']} leaves)")
            print(f"  By portal: {sm['leaves_by_portal']}")
            print(f"  Ready-to-close (0 new portal loads): {sm['ready_to_close_count']}")
            print()
            for i, d in enumerate(top, 1):
                uy = ", ".join(f"{a}-{b}" for a, b in d["unread_years"][:2]) or "covered"
                print(
                    f"  {i:2d}. [{d['portal']:24s}] {d['volume_or_town']:32s} | {d['leaf_count']:3d}L "
                    f"(bio={d['bio_leaves']}, adp={d['adoptive_leaves']}, stp={d['step_inlaw_leaves']}) | minG={d['min_gen']:2d} | Q/100L={d['questions_per_100_loads']:5.1f} | unread={uy}"
                )
        return 0

    if args.cmd == "checklist":
        c = compiled["checklists"].get(args.person)
        if not c:
            print(f"Person '{args.person}' not found in online open/needs_proof frontier.", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(c, indent=2))
        else:
            print(f"Closing Checklist: {c['person_id']} ({c['name']}, G{c['generation']}, {c['lineage_tier']}, {c['ceiling_state']})")
            print(f"  Explicit person coverage: total={c['explicit_coverage_rows']} full_read_neg={c['explicit_full_read_negatives']} gap/wall={c['explicit_gap_or_wall']} (vs {c['guessed_keyword_hits']} keyword hits)")
            print(f"  Ready to close: {c['ready_to_close']} | Primary portal: {c['primary_portal']} (alts: {c['alt_portals']})")
            for r in c["routes"]:
                print(f"  - Route {r['volume_id']} [{r['repo']}]: target={r['target_years']} covered={r['covered_full_read_years']} remaining={r['remaining_years']} satisfied={r['satisfied']}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
