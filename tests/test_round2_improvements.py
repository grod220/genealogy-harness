"""Unit tests for Harness v2 Improvement Round 2 fixes (synthetic fixtures, zero PII)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

import pytest

from genealogy_harness.engine import integrity, ops_status_fleet, route_compiler, town_indexer, tree_patch


def test_update_relationships_append_note_and_mutual_exclusion() -> None:
    # Mutual exclusion rejected at shape validation
    bad = {
        "update_relationships": [
            {
                "type": "parent",
                "parent": "p1",
                "child": "c1",
                "note": "replace",
                "append_note": "extra",
            }
        ]
    }
    with pytest.raises(ValueError, match="cannot specify both"):
        integrity.validate_shape(bad)

    empty_bad = {
        "update_relationships": [
            {"type": "parent", "parent": "p1", "child": "c1", "append_note": "   "}
        ]
    }
    with pytest.raises(ValueError, match="non-empty string"):
        integrity.validate_shape(empty_bad)

    good = {
        "update_relationships": [
            {"type": "parent", "parent": "p1", "child": "c1", "append_note": "Verified on folio 12."}
        ]
    }
    integrity.validate_shape(good)
    assert "append_note" in tree_patch.schema_reference()["update_relationships"]["optional"]


def test_require_review_prints_expected_sha_and_disposition(tmp_path: Path) -> None:
    delta = {"author": "gemini", "add_people": [{"id": "synthChild", "name": "Test Child"}]}
    expected_sha = integrity.digest(delta)
    sr = tmp_path / "second-reading.md"
    sr.write_text(
        "Reviewer: Claude Opus\n"
        "Date: 2026-01-01\n"
        "Proposal SHA256: deadbeef\n"
        "Evidence locator: scan_01.png\n"
        "Literal reading: Test Child born 1800.\n"
        "Integration disposition: verified\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as exc_info:
        integrity.require_review(delta, tmp_path)
    assert expected_sha in str(exc_info.value)
    assert "deadbeef" in str(exc_info.value)

    sr.write_text(
        f"Reviewer: Claude Opus\n"
        f"Date: 2026-01-01\n"
        f"Proposal SHA256: {expected_sha}\n"
        f"Evidence locator: scan_01.png\n"
        f"Literal reading: Test Child born 1800.\n"
        f"Integration disposition: qualified\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as exc_info2:
        integrity.require_review(delta, tmp_path)
    assert "qualified" in str(exc_info2.value)
    assert "verified" in str(exc_info2.value)


def test_route_compiler_does_not_demote_archion_for_finding_aids() -> None:
    item = {
        "pivot_hint": "Check Archion register and Landesarchiv / Arcinsys finding aid",
        "localities": ["Oldenburg"],
    }
    primary, alts = route_compiler._classify_portal_route(item, ["ARCHION-999999"])
    assert primary == "archion.de"
    assert alts == []

    item_with_dgs = {
        "pivot_hint": "Check Archion register or FamilySearch DGS film",
        "localities": ["Oldenburg"],
    }
    primary2, alts2 = route_compiler._classify_portal_route(item_with_dgs, ["ARCHION-999999", "DGS-001234567"])
    assert primary2 == "archion.de"
    assert "familysearch.org" in alts2


def test_town_indexer_match_frontier_caps_per_leaf_and_prefers_parents(tmp_path: Path) -> None:
    db_path = tmp_path / "events.db"
    conn = town_indexer.connect(db_path)
    try:
        lines = ["BIRTHS"]
        for idx in range(7):
            lines.append(f"[Page {10 + idx}]")
            lines.append(f"MILLSTONE, John, Jan. {idx + 1}, {1720 + idx}.")
        lines.append("[Page 20]")
        lines.append("MILLSTONE, John, s. of Thomas and Mary, Jan. 8, 1724.")
        lines.append("[Page 99]")
        lines.append("BAKERSFIELD, Hannah, d. of Samuel and Sarah, Feb. 2, 1725.")
        vr = tmp_path / "sampleton_vr.txt"
        vr.write_text("\n".join(lines) + "\n", encoding="utf-8")
        inserted = town_indexer.parse_vr_text(conn, vr, town="Sampleton, MA", volume_id="VOL-SYNTH-1")
        assert inserted >= 9
        leaves = [
            town_indexer.FrontierLeaf(
                person_id="pMillstone",
                name="John Millstone",
                surname="Millstone",
                generation=8,
                est_birth_year=1724,
                localities=("Sampleton, MA",),
                ceiling_state="online_open",
                score=100.0,
            ),
            town_indexer.FrontierLeaf(
                person_id="pBakersfield",
                name="Hannah Bakersfield",
                surname="Bakersfield",
                generation=8,
                est_birth_year=1725,
                localities=("Sampleton, MA",),
                ceiling_state="online_open",
                score=90.0,
            ),
        ]
        hits = town_indexer.match_frontier(conn, tmp_path, limit=10, leaves=leaves, max_per_leaf=3)
        millstone_hits = [h for h in hits if h["person_id"] == "pMillstone"]
        assert len(millstone_hits) == 3
        # Parent-naming event (p. 20) gets promoted by parent bonus
        assert any(h["event"]["father"] == "Thomas" for h in millstone_hits)
        assert any(h["person_id"] == "pBakersfield" for h in hits)
    finally:
        conn.close()


def test_ops_status_fleet_reconciles_cli_procs_and_prunes_stale_browser_leases(tmp_path: Path) -> None:
    (tmp_path / "family").mkdir(parents=True, exist_ok=True)
    (tmp_path / "family/tree.json").write_text(json.dumps({"people": [], "relationships": []}), encoding="utf-8")
    resolver = ops_status_fleet.PersonLineResolver(tmp_path)
    now_dt = datetime.now(timezone.utc)
    leases = [
        {
            "service": "claude",
            "person_id": "",
            "archival_id": "cl-task-alpha",
            "band": "",
            "run_id": "v2-run3",
            "leased_utc": now_dt.isoformat(timespec="seconds"),
            "age_minutes": 2.0,
            "expires_in_minutes": 13.0,
        },
        {
            "service": "antigravity",
            "person_id": "",
            "archival_id": "ARCHION-111111",
            "band": "1700-1720",
            "run_id": "v2-run1-old",
            "leased_utc": (now_dt - timedelta(minutes=50)).isoformat(timespec="seconds"),
            "age_minutes": 50.0,
            "expires_in_minutes": 5.0,
        },
    ]
    live_procs = (
        [
            {
                "worker_id": "proc-claude-4242",
                "provider": "claude",
                "model": "sonnet",
                "role": "worker",
                "plane": 2,
                "task": "Claude CLI research worker",
                "pid": 4242,
                "elapsed_minutes": 2.1,
                "signal": "Live OS process",
                "is_orchestrator": False,
            }
        ],
        [],
    )
    fleet = ops_status_fleet.collect_live_fleet(
        tmp_path,
        now_dt=now_dt,
        arch_cfg={},
        portals_out=[],
        active_leases_out=leases,
        active_run_id="v2-run3",
        resolver=resolver,
        live_procs=live_procs,
    )
    # 1 reconciled Claude thread (not 2!), and 0 stale prior-run Antigravity leases
    assert fleet["running_count"] == 1
    assert fleet["by_provider"] == {"claude": 1}
    assert fleet["threads"][0]["pid"] == 4242
    assert "PID live" in fleet["threads"][0]["signal"]
