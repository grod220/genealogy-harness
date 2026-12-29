"""Stdlib unittest suite for Improvement Round #3 fixes (pure synthetic fixtures, zero PII)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from genealogy_harness.engine import integrity
from genealogy_harness.engine import ops_status_fleet as fleet
from genealogy_harness.engine import private_evidence as pe
from genealogy_harness.engine import route_compiler as rc
from genealogy_harness.engine import town_indexer as ti


class TestRound3RouteCompiler(unittest.TestCase):
    """Verify Archion span/majority deferral and strict record-class ready-to-close rules."""

    def test_load_volume_spans_normalizes_fs_dgs_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "project").mkdir(parents=True)
            (root / "project/film-maps.json").write_text(
                json.dumps({
                    "films": [
                        {
                            "id": "FS-DGS-009990001",
                            "repository": "FamilySearch",
                            "series": "Resident lists 1815-1895",
                            "years": "1815-1895",
                        }
                    ]
                }),
                encoding="utf-8",
            )
            spans = rc._load_volume_spans(root)
            self.assertIn("DGS-009990001", spans)
            self.assertEqual(spans["DGS-009990001"], (1815, 1895))
            # Out-of-span 1815-1895 film must NOT overlap a 1573-1744 target window
            self.assertFalse(rc._volume_overlaps_window("DGS-009990001", 1573, 1744, spans))
            self.assertTrue(rc._volume_overlaps_window("DGS-009990001", 1830, 1870, spans))

    def test_majority_rule_keeps_archion_docket_priority_1_and_strict_ready_to_close(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "project").mkdir(parents=True)
            # 1. Three tax-list negatives -> MUST NOT be ready_to_close
            # 2. One covered baptism register -> MUST be ready_to_close
            # 3. One access_blocked volume -> MUST NOT be satisfied or ready_to_close
            # 4. Five volumes where #5 is unread -> MUST NOT be hidden by [:4]
            (root / "project/search-coverage.json").write_text(
                json.dumps({
                    "entries": [
                        {
                            "id": "COV-TAX-1", "repository": "Archion", "series": "Tax roll 1700-1740",
                            "scope": "ARCHION-900001 Steuerliste 1700-1740", "years": "1700-1740",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["taxLeaf"],
                        },
                        {
                            "id": "COV-TAX-2", "repository": "Archion", "series": "Tax roll 1700-1740",
                            "scope": "ARCHION-900002 Steuerliste 1700-1740", "years": "1700-1740",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["taxLeaf"],
                        },
                        {
                            "id": "COV-TAX-3", "repository": "Archion", "series": "Tax roll 1700-1740",
                            "scope": "ARCHION-900003 Steuerliste 1700-1740", "years": "1700-1740",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["taxLeaf"],
                        },
                        {
                            "id": "COV-BAP-1", "repository": "Archion", "series": "Taufen und Trauungen 1690-1760",
                            "scope": "ARCHION-900010 Taufen und Trauungen 1690-1760", "years": "1690-1760",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["bapLeaf"],
                        },
                        {
                            "id": "COV-BLK-1", "repository": "FamilySearch", "series": "Taufen 1690-1760",
                            "scope": "DGS 008000001 Taufen 1690-1760", "years": "1690-1760",
                            "status": "access_blocked", "evidence_level": "full_read", "people": ["blockedLeaf"],
                        },
                        {
                            "id": "COV-FIVE-1", "repository": "Archion", "series": "Taufen 1690-1760",
                            "scope": "ARCHION-900101 1690-1760", "years": "1690-1760",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["fiveVolLeaf"],
                        },
                        {
                            "id": "COV-FIVE-2", "repository": "Archion", "series": "Taufen 1690-1760",
                            "scope": "ARCHION-900102 1690-1760", "years": "1690-1760",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["fiveVolLeaf"],
                        },
                        {
                            "id": "COV-FIVE-3", "repository": "Archion", "series": "Taufen 1690-1760",
                            "scope": "ARCHION-900103 1690-1760", "years": "1690-1760",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["fiveVolLeaf"],
                        },
                        {
                            "id": "COV-FIVE-4", "repository": "Archion", "series": "Taufen 1690-1760",
                            "scope": "ARCHION-900104 1690-1760", "years": "1690-1760",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["fiveVolLeaf"],
                        },
                    ]
                }),
                encoding="utf-8",
            )
            frontier = [
                {
                    "person_id": "taxLeaf", "name": "Alpha Tax", "generation": 8,
                    "est_birth_year": 1730, "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                    "localities": ["Sampledorf", "Germany"], "pivot_hint": "ARCHION-900001 ARCHION-900002 ARCHION-900003",
                },
                {
                    "person_id": "bapLeaf", "name": "Beta Bapt", "generation": 8,
                    "est_birth_year": 1730, "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                    "localities": ["Sampledorf", "Germany"], "pivot_hint": "ARCHION-900010",
                },
                {
                    "person_id": "blockedLeaf", "name": "Gamma Blocked", "generation": 8,
                    "est_birth_year": 1730, "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                    "localities": ["Sampledorf", "Germany"], "pivot_hint": "DGS 008000001",
                },
                {
                    "person_id": "fiveVolLeaf", "name": "Delta Five", "generation": 8,
                    "est_birth_year": 1730, "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                    "localities": ["Sampledorf", "Germany"],
                    "pivot_hint": "ARCHION-900101 ARCHION-900102 ARCHION-900103 ARCHION-900104 ARCHION-900105",
                },
            ]
            # Add 5 Archion-exclusive leaves + 1 leaf with Ancestry alt in same parish docket
            for i in range(1, 6):
                frontier.append({
                    "person_id": f"archExcl{i}", "name": f"Excl {i}", "generation": 9,
                    "est_birth_year": 1710, "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                    "localities": ["Musterstadt", "Germany"], "pivot_hint": "ARCHION-777777",
                })
            frontier.append({
                "person_id": "archOneAlt", "name": "One Alt", "generation": 9,
                "est_birth_year": 1710, "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                "localities": ["Musterstadt", "Germany"], "pivot_hint": "ARCHION-777777 ANC-61132",
            })

            with patch.object(rc, "_load_online_frontier", return_value=frontier):
                compiled = rc.compile_routes(root, include_blackboard=False)

            ck = compiled["checklists"]
            self.assertFalse(ck["taxLeaf"]["ready_to_close"])
            self.assertTrue(ck["bapLeaf"]["ready_to_close"])
            self.assertFalse(ck["blockedLeaf"]["ready_to_close"])
            self.assertFalse(ck["blockedLeaf"]["routes"][0]["satisfied"])
            self.assertEqual(len(ck["fiveVolLeaf"]["routes"]), 5)
            self.assertFalse(ck["fiveVolLeaf"]["ready_to_close"])

            d777 = next(d for d in compiled["dockets"] if d["volume_or_town"] == "ARCHION-777777")
            self.assertEqual(d777["leaf_count"], 6)
            # Only 1 of 6 leaves had an alt portal -> MUST stay Priority 1 Archion-exclusive!
            self.assertFalse(d777["has_non_archion_alt"])


class TestRound3TownIndexer(unittest.TestCase):
    """Verify wrapped narrative parsing, printed vital-list ditto/of parsing, and inflight exclusion."""

    def test_ct_wrapped_narrative_and_ri_list_entries(self) -> None:
        sample = """
        [175] 1774 Ruth Mercer Daughter of Thomas Mercer & Ruth
        July 10th his wife was Born
        1775 Anne Exampleton Daughter of John Exampleton & Anne his wife was born Aug 13

        BIRTHS
        ALDER
        1-14 " David, of Samuel and Mary, b. May 10, 1742.
        2-67 " Hannah, of Samuel, and Caleb Bramwell, of John ; m. by Justice Freeborn, Nov. 19, 1761.
        """
        events = ti.parse_vr_entries(sample, town="Sampletown, Connecticut", volume_id="VOL-TEST-CT-RI")
        by_given = {(e.surname, e.given_name): e for e in events}

        self.assertIn(("Mercer", "Ruth"), by_given)
        ruth = by_given[("Mercer", "Ruth")]
        self.assertEqual(ruth.year, 1774)
        self.assertEqual(ruth.father, "Thomas Mercer")
        self.assertEqual(ruth.mother, "Ruth")

        self.assertIn(("Exampleton", "Anne"), by_given)
        self.assertEqual(by_given[("Exampleton", "Anne")].father, "John Exampleton")

        self.assertIn(("ALDER", "David"), by_given)
        david = by_given[("ALDER", "David")]
        self.assertEqual(david.year, 1742)
        self.assertEqual(david.father, "Samuel")
        self.assertEqual(david.mother, "Mary")
        self.assertEqual(david.page_ref, "1-14")

        self.assertIn(("ALDER", "Hannah"), by_given)
        hannah = by_given[("ALDER", "Hannah")]
        self.assertEqual(hannah.event_type, "marriage")
        self.assertEqual(hannah.year, 1761)
        self.assertEqual(hannah.father, "Samuel")

    def test_match_frontier_excludes_staged_or_explicit_people(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "family").mkdir(parents=True)
            (root / "family/tree.json").write_text(json.dumps({"people": [], "relationships": []}), encoding="utf-8")
            # Stage an unintegrated contribution targeting leafA
            cdir = root / "research/contributions/run-test-leafA"
            cdir.mkdir(parents=True)
            (cdir / "proposed-delta.json").write_text(
                json.dumps({"add_relationships": [{"type": "parent", "parent": "p1", "child": "leafA"}]}),
                encoding="utf-8",
            )
            conn = ti.connect(root / "ledger.db")
            try:
                ti.parse_vr_text(
                    conn,
                    _write_temp_vr(root / "vr.txt", "BIRTHS\nMERCER\nJohn, s. Thomas and Mary, May 1, 1720.\n"),
                    town="Sampletown, Massachusetts",
                    volume_id="VOL-1",
                )
                leaves = [
                    ti.FrontierLeaf("leafA", "John Mercer", ("Sampletown, Massachusetts",), 1720, 10.0),
                    ti.FrontierLeaf("leafB", "John Mercer", ("Sampletown, Massachusetts",), 1720, 9.0),
                ]
                hits = ti.match_frontier(conn, root, leaves=leaves, exclude_inflight=True)
                self.assertEqual([h["person_id"] for h in hits], ["leafB"])
            finally:
                conn.close()


def _write_temp_vr(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


class TestRound3FleetAndEvidence(unittest.TestCase):
    """Verify truthful review-state parsing in ops_status_fleet and safe provenance drift tolerance."""

    def test_collect_recent_contrib_activity_distinguishes_review_states(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            croot = root / "research/contributions"
            croot.mkdir(parents=True)

            delta_ok = {"author": "codex", "add_coverage": []}
            sha_ok = integrity.digest(delta_ok)

            cases = {
                "run3-verified": (delta_ok, f"Proposal SHA256: {sha_ok}\nDisposition: verified\n", "verified"),
                "run3-revise": (delta_ok, f"Proposal SHA256: {sha_ok}\nDisposition: revise\n", "revise"),
                "run3-qualified": (delta_ok, f"Proposal SHA256: {sha_ok}\nIntegration disposition: qualified\n", "qualified"),
                "run3-stale": (delta_ok, f"Proposal SHA256: {'0'*64}\nDisposition: verified\n", "stale_review"),
            }
            for slug, (delta, sec, _) in cases.items():
                d = croot / slug
                d.mkdir()
                (d / "proposed-delta.json").write_text(json.dumps(delta), encoding="utf-8")
                (d / "second-reading.md").write_text(sec, encoding="utf-8")

            resolver = fleet.PersonLineResolver(root)
            rows = fleet.collect_recent_contrib_activity(
                root, resolver, active_run_id="run3", now_ts=os.path.getmtime(croot) + 5.0, limit=10
            )
            stages = {r["slug"]: r["stage"] for r in rows}
            for slug, (_, _, expected) in cases.items():
                self.assertEqual(stages[slug], expected)

    def test_verify_skips_provenance_drift_but_catches_altered_original(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cdir = root / "documents/family-history/contributions/run-concurrent"
            cdir.mkdir(parents=True)
            img = cdir / "scan_01.jpg"
            prov = cdir / "provenance.json"
            img.write_bytes(b"original-image-bytes")
            prov.write_text('{"files": []}\n', encoding="utf-8")

            records = [
                {"path": "documents/family-history/contributions/run-concurrent/scan_01.jpg", "bytes": img.stat().st_size, "sha256": pe.digest(img)},
                {"path": "documents/family-history/contributions/run-concurrent/provenance.json", "bytes": prov.stat().st_size, "sha256": pe.digest(prov)},
            ]
            # Concurrent append to provenance.json is tolerated when skip_provenance_drift=True
            prov.write_text('{"files": ["scan_01.jpg"]}\n', encoding="utf-8")
            drifted = pe.verify(records, root, skip_provenance_drift=True)
            self.assertEqual(len(drifted), 1)
            # Altering the original image MUST ALWAYS fail verification!
            img.write_bytes(b"tampered-image-bytes")
            with self.assertRaises(ValueError):
                pe.verify(records, root, skip_provenance_drift=True)


if __name__ == "__main__":
    unittest.main()
