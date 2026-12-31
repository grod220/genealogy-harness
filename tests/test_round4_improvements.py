"""Stdlib unittest suite for Improvement Round #4 fixes (pure synthetic fixtures, zero PII)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from genealogy_harness.engine import blackboard as bb
from genealogy_harness.engine import check_contribution as cc
from genealogy_harness.engine import interval_ledger as il
from genealogy_harness.engine import ops_status_fleet as fleet
from genealogy_harness.engine import route_compiler as rc
from genealogy_harness.engine import town_indexer as ti


class TestRound4IntervalAndRouteCompiler(unittest.TestCase):
    """Verify truthful years, gap windows, word-boundary classes, and strict vital closure."""

    def test_day_month_range_is_not_two_digit_year(self) -> None:
        self.assertEqual(il.parse_year_intervals("Jun 1707 - 22 Dec 1720"), [(1707, 1720)])
        self.assertEqual(il.parse_year_intervals("1675-76"), [(1675, 1676)])

    def test_word_boundary_record_classes_and_unclassified(self) -> None:
        # "Ehemalige Kirche" must NOT trigger marriage; "Deutschland" must NOT trigger land_deed
        self.assertEqual(il.canonical_record_classes("Ehemalige Kirche Deutschland Braurecht"), {"unclassified"})
        self.assertEqual(il.canonical_record_class("Ehemalige Kirche Deutschland Braurecht"), "unclassified")
        # Combined register covers BOTH baptism_birth and marriage (plus mixed)
        comb = il.canonical_record_classes("Taufen und Trauungen 1680-1730")
        self.assertIn("baptism_birth", comb)
        self.assertIn("marriage", comb)
        self.assertIn("mixed", comb)

    def test_composite_series_without_stable_id_cannot_support_closure(self) -> None:
        entries = [
            {
                "id": "COV-COMPOSITE", "repository": "Archion",
                "series": "Baptisms and marriages 1640-1675", "years": "1640-1675",
                "status": "exhausted_negative", "evidence_level": "full_read",
                "people": ["compositeOnly", "stableBaptisms"],
            },
            {
                "id": "COV-STABLE-BAP", "repository": "Archion", "volume_id": "ARCHION-9876501",
                "series": "Baptisms 1640-1675", "years": "1640-1675",
                "status": "exhausted_negative", "evidence_level": "full_read",
                "people": ["stableBaptisms"],
            },
        ]
        frontier = [
            {"person_id": pid, "est_birth_year": 1670}
            for pid in ("compositeOnly", "stableBaptisms")
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "project").mkdir()
            (root / "project/search-coverage.json").write_text(json.dumps({"entries": entries}), encoding="utf-8")
            with patch.object(rc, "_load_online_frontier", return_value=frontier):
                compiled = rc.compile_routes(root, include_blackboard=False)

        composite = compiled["checklists"]["compositeOnly"]
        self.assertEqual(composite["explicit_full_read_negatives"], 1)
        self.assertFalse(composite["routes"][0]["satisfied"])
        stable = compiled["checklists"]["stableBaptisms"]
        self.assertEqual([route["volume_id"] for route in stable["routes"]], ["ARCHION-9876501"])
        self.assertTrue(stable["routes"][0]["satisfied"])
        self.assertEqual(stable["missing_record_classes"], ["marriage"])
        self.assertEqual(compiled["ready_to_close"], [])

    def test_explicit_partial_volume_stays_on_its_leaf_checklist(self) -> None:
        entries = [
            {
                "id": "COV-BASE", "repository": "FamilySearch", "volume_id": "DGS-900800111",
                "series": "Baptisms and marriages 1640-1675", "years": "1640-1675",
                "status": "exhausted_negative", "evidence_level": "full_read",
                "people": ["needsContinuation", "closedLeaf"],
            },
            {
                "id": "COV-CONTINUATION", "repository": "FamilySearch",
                "series": "Marriages", "scope": "DGS 900800112 frames 11-20", "years": "1650-1654",
                "status": "partial_band", "person_id": "needsContinuation",
            },
        ]
        frontier = [
            {"person_id": pid, "est_birth_year": 1670, "pivot_hint": "DGS-900800111"}
            for pid in ("needsContinuation", "closedLeaf")
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "project").mkdir()
            (root / "project/search-coverage.json").write_text(json.dumps({"entries": entries}), encoding="utf-8")
            with patch.object(rc, "_load_online_frontier", return_value=frontier):
                compiled = rc.compile_routes(root, include_blackboard=False)

        routes = compiled["checklists"]["needsContinuation"]["routes"]
        self.assertEqual([route["volume_id"] for route in routes], ["DGS-900800111", "DGS-900800112"])
        self.assertEqual(routes[1]["remaining_years"], [[1640, 1675]])
        self.assertFalse(routes[1]["satisfied"])
        self.assertEqual([leaf["person_id"] for leaf in compiled["ready_to_close"]], ["closedLeaf"])

    def test_years_field_beats_series_span_and_gap_window_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "project").mkdir(parents=True)
            (root / "project/search-coverage.json").write_text(
                json.dumps({
                    "entries": [
                        # 1. Narrow 2-year read inside a wide catalog title span -> MUST NOT credit 1640-1702
                        {
                            "id": "COV-NARROW", "repository": "Archion", "series": "Taufen 1640-1702",
                            "scope": "ARCHION-910001 Taufen 1675-1676 only", "years": "1675-1676",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["narrowLeaf"],
                        },
                        # 2. Out-of-window gap_confirmed (1631-1632) -> MUST NOT satisfy 1660-1685 target
                        {
                            "id": "COV-GAP-OLD", "repository": "Archion", "series": "Taufen und Trauungen 1631-1700",
                            "scope": "ARCHION-910002 gap 1631-1632", "years": "1631-1632",
                            "status": "gap_confirmed", "evidence_level": "full_read", "people": ["gapOldLeaf"],
                        },
                        # 3. In-window gap + full_read covering entire window -> MUST satisfy & be ready
                        {
                            "id": "COV-COMB-1", "repository": "Archion", "series": "Taufen und Trauungen 1635-1720",
                            "scope": "ARCHION-910003 1635-1680", "years": "1635-1680",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["closedLeaf"],
                        },
                        {
                            "id": "COV-COMB-2", "repository": "Archion", "series": "Taufen und Trauungen 1650-1720",
                            "scope": "ARCHION-910003 gap 1681-1720", "years": "1681-1720",
                            "status": "gap_confirmed", "evidence_level": "full_read", "people": ["closedLeaf"],
                        },
                        # 4. Baptism-only full read -> MUST NOT be ready_to_close without marriage coverage
                        {
                            "id": "COV-BAP-ONLY", "repository": "Archion", "series": "Taufen 1650-1730",
                            "scope": "ARCHION-910004 Taufen 1650-1730", "years": "1650-1730",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["bapOnlyLeaf"],
                        },
                        # 5. Unclassified brewing-rights list -> MUST NOT close vitals
                        {
                            "id": "COV-BREW", "repository": "Archion", "series": "Braurechtliste 1650-1730",
                            "scope": "ARCHION-910005 Braurechtliste 1650-1730", "years": "1650-1730",
                            "status": "exhausted_negative", "evidence_level": "full_read", "people": ["brewLeaf"],
                        },
                    ]
                }),
                encoding="utf-8",
            )
            frontier = [
                {"person_id": "narrowLeaf", "name": "A Narrow", "generation": 9, "est_birth_year": 1672,
                 "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                 "localities": ["Sampledorf, Germany"], "pivot_hint": "ARCHION-910001"},
                {"person_id": "gapOldLeaf", "name": "B GapOld", "generation": 9, "est_birth_year": 1672,
                 "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                 "localities": ["Sampledorf, Germany"], "pivot_hint": "ARCHION-910002"},
                {"person_id": "closedLeaf", "name": "C Closed", "generation": 9, "est_birth_year": 1672,
                 "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                 "localities": ["Sampledorf, Germany"], "pivot_hint": "ARCHION-910003"},
                {"person_id": "bapOnlyLeaf", "name": "D BapOnly", "generation": 9, "est_birth_year": 1672,
                 "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                 "localities": ["Sampledorf, Germany"], "pivot_hint": "ARCHION-910004"},
                {"person_id": "brewLeaf", "name": "E Brew", "generation": 9, "est_birth_year": 1672,
                 "lineage_tier": "direct_bio", "ceiling_state": "online_open",
                 "localities": ["Sampledorf, Germany"], "pivot_hint": "ARCHION-910005"},
            ]
            with patch.object(rc, "_load_online_frontier", return_value=frontier):
                compiled = rc.compile_routes(root, include_blackboard=False)
            by_pid = compiled["checklists"]
            self.assertFalse(by_pid["narrowLeaf"]["routes"][0]["satisfied"])
            self.assertEqual(by_pid["narrowLeaf"]["routes"][0]["covered_full_read_years"], [[1675, 1676]])
            self.assertFalse(by_pid["gapOldLeaf"]["routes"][0]["satisfied"])
            self.assertFalse(by_pid["gapOldLeaf"]["ready_to_close"])
            self.assertTrue(by_pid["closedLeaf"]["routes"][0]["satisfied"])
            self.assertTrue(by_pid["closedLeaf"]["ready_to_close"])
            self.assertFalse(by_pid["bapOnlyLeaf"]["ready_to_close"])
            self.assertFalse(by_pid["brewLeaf"]["ready_to_close"])


class TestRound4PreverifyLint(unittest.TestCase):
    """Verify deterministic pre-verifier duplicate-SHA, page-locator, and compilation-grade checks."""

    def test_duplicate_sha_blocks_and_same_book_different_page_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "family").mkdir(parents=True)
            (root / "project").mkdir(parents=True)
            img_dir = root / "documents/family-history/contributions/run-test"
            img_dir.mkdir(parents=True)
            payload = b"synthetic-scan-bytes-round4"
            dup_file = img_dir / "copy_page.jpg"
            dup_file.write_bytes(payload)
            sha = hashlib.sha256(payload).hexdigest()

            (root / "family/sources.json").write_text(
                json.dumps({
                    "sources": [
                        {
                            "id": "S9001",
                            "title": "Sample Town Records p. 10",
                            "path": "documents/family-history/held/orig_page.jpg",
                            "url": "https://archive.org/details/samplebook00test/page/n20",
                            "source_grade": "secondary_compiled",
                        }
                    ]
                }),
                encoding="utf-8",
            )
            (root / "project/private-evidence-manifest.json").write_text(
                json.dumps({
                    "files": {
                        "documents/family-history/held/orig_page.jpg": {"sha256": sha}
                    }
                }),
                encoding="utf-8",
            )

            # 1. Duplicate SHA + secondary-compiled-only documented edge -> both block
            bad_patch = {
                "add_sources": [
                    {
                        "id": "SRC-NEW-1",
                        "path": "documents/family-history/contributions/run-test/copy_page.jpg",
                        "url": "https://archive.org/details/samplebook00test/page/n20",
                        "source_grade": "secondary_compiled",
                    }
                ],
                "add_relationships": [
                    {
                        "parent": "p1",
                        "child": "c1",
                        "status": "documented",
                        "sources": ["SRC-NEW-1"],
                    }
                ],
            }
            issues, warnings = cc.preverify_lint(bad_patch, root=root)
            self.assertTrue(any("SHA-256 duplicates" in x and "S9001" in x for x in issues))
            self.assertTrue(any("secondary_compiled" in x for x in issues))
            self.assertTrue(any("page locator" in x and "S9001" in x for x in warnings))

            # 2. Same book, DIFFERENT page + candidate grade -> clean pass
            ok_patch = {
                "add_sources": [
                    {
                        "id": "SRC-NEW-2",
                        "url": "https://archive.org/details/samplebook00test/page/n45",
                        "source_grade": "secondary_compiled",
                    }
                ],
                "add_relationships": [
                    {
                        "parent": "p1",
                        "child": "c1",
                        "status": "candidate",
                        "sources": ["SRC-NEW-2"],
                    }
                ],
            }
            issues2, warnings2 = cc.preverify_lint(ok_patch, root=root)
            self.assertEqual(issues2, [])
            self.assertEqual(warnings2, [])


class TestRound4BlackboardAndFleet(unittest.TestCase):
    """Verify pending near-dup detection, same-service lease isolation, and honest ps classification."""

    def test_pending_near_dup_detected_and_clustered(self) -> None:
        d1 = {
            "add_people": [{"id": "parentAlpha", "name": "Hermann Mercer", "events": [{"type": "birth", "place": "Sampledorf"}]}],
            "add_relationships": [{"parent": "parentAlpha", "child": "childLeaf1", "status": "candidate"}],
        }
        d2 = {
            "add_people": [{"id": "parentBeta", "name": "Hermann Mercer", "events": [{"type": "death", "place": "Sampledorf"}]}],
            "add_relationships": [{"parent": "parentBeta", "child": "childLeaf1", "status": "candidate"}],
        }
        plan = bb.occ_partition_deltas([("run-a", d1), ("run-b", d2)], existing_pids=set(), existing_sids=set())
        self.assertEqual(plan["near_dup_between_pending_count"], 1)
        self.assertEqual(plan["conflict_free_singleton_count"], 0)
        self.assertEqual(plan["conflict_clusters"], [["run-a", "run-b"]])

    def test_same_service_other_run_collides_and_cli_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".git").mkdir()
            rc_lease = bb.main([
                "--root", str(root), "lease",
                "--unit-id", "arch-unit-1", "--person-id", "leafSample1",
                "--provider", "claude", "--run-id", "run-one",
            ])
            self.assertEqual(rc_lease, 0)
            # Same service, DIFFERENT run_id MUST collide
            col = bb.check_collision(person_id="leafSample1", service="claude", run_id="run-two", root=root)
            self.assertTrue(col["collision"])
            # Same service, SAME run_id is allowed
            same = bb.check_collision(person_id="leafSample1", service="claude", run_id="run-one", root=root)
            self.assertFalse(same["collision"])

    def test_scan_live_processes_handles_codex_global_flags_and_prompt_keywords(self) -> None:
        fake_ps = "\n".join([
            "1001 1 02:10 /Applications/Claude.app/Contents/MacOS/Claude --renderer",
            "1002 1 01:05 /usr/local/bin/claude -p --model opus prompt mentioning claude_wave.py and /Applications/Claude.app/",
            "1003 1 01:00 /usr/local/bin/node /opt/bin/codex --ask-for-approval never exec -m gpt-6.2-sol -",
            "1004 1003 00:59 /opt/bin/codex --ask-for-approval never exec -m gpt-6.2-sol -",
            "1005 1 05:00 python3 tools/browser_shot_harvester.py watch --run-id r4",
        ])
        with patch("genealogy_harness.engine.ops_status_fleet.subprocess.check_output", return_value=fake_ps.encode()):
            workers, daemons = fleet.scan_live_processes(Path("/opt/synthetic/archive"))
        provs = sorted(w["provider"] for w in workers)
        # Expect exactly 1 claude (not dropped by prompt text!) and 1 codex (node+child collapsed to 1!)
        self.assertEqual(provs, ["claude", "codex"])
        self.assertEqual(len(daemons), 1)
        self.assertEqual(daemons[0]["name"], "Screenshot harvester")


class TestRound4TownIndexer(unittest.TestCase):
    """Verify strict 1500-2026 year bounds and --parent-discovery-only child filtering."""

    def test_year_bounds_reject_implausible_without_skipping_to_page(self) -> None:
        self.assertIsNone(ti._year("1499"))
        self.assertEqual(ti._year("1500"), 1500)
        self.assertEqual(ti._year("2026"), 2026)
        self.assertIsNone(ti._year("2027"))
        # First year 1184 is invalid; must NOT fall through to page number 1750
        self.assertIsNone(ti._year("1184 p. 1750"))

    def test_parent_discovery_only_excludes_deaths_and_wrong_given_names(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "family").mkdir(parents=True)
            (root / "project").mkdir(parents=True)
            conn = ti.connect(root / "ledger.db")
            try:
                conn.execute("INSERT INTO volumes (volume_id, locality, source_url) VALUES ('V1','Sampleton','test')")
                rows = [
                    ("e1", "V1", "p.1", "birth", "Bramwell", "bramwell", "Thomas", 1712, "1712", "Sampleton, MA",
                     "John Bramwell", "Mary", "", "[]", "raw", "structured_parse", 0.8),
                    ("e2", "V1", "p.2", "death", "Bramwell", "bramwell", "Thomas", 1715, "1715", "Sampleton, MA",
                     "John Bramwell", "Mary", "", "[]", "raw", "structured_parse", 0.8),
                    ("e3", "V1", "p.3", "birth", "Bramwell", "bramwell", "Samuel", 1713, "1713", "Sampleton, MA",
                     "Thomas Bramwell", "Sarah", "", "[]", "raw", "structured_parse", 0.8),
                    ("e4", "V1", "p.4", "birth", "Bramwell", "bramwell", "Thomas", 1316, "1316", "Sampleton, MA",
                     "John Bramwell", "Mary", "", "[]", "raw", "structured_parse", 0.8),
                ]
                conn.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, ?,?)", rows)
                conn.commit()
                leaf = ti.FrontierLeaf(
                    person_id="leafBramwell", name="Thomas Bramwell",
                    localities=("Sampleton, MA",), est_birth_year=1712,
                )
                hits = ti.match_frontier(conn, root, leaves=[leaf], parent_discovery_only=True)
                self.assertEqual([h["event"]["event_id"] for h in hits], ["e1"])
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
