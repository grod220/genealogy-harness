"""Regression tests for tactical harness fixes FRIC-432 through FRIC-436."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from genealogy_harness.engine import blackboard, brief_compiler, check_contribution, portal_status


class TestPortalStartSessionAutoSize(unittest.TestCase):
    def test_start_session_autosizes_to_allowed_queries_when_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            psp = Path(tmp) / "portal-status.json"
            now = datetime(2026, 12, 14, 3, 0, 0, tzinfo=timezone.utc)
            res = portal_status.start_session("ancestry.com", owner="agy-test", path=psp, now=now)
            self.assertTrue(res["allowed"])
            self.assertGreater(res["planned_queries"], 5)
            self.assertEqual(res["planned_queries"], res["active_session"]["planned_queries"])
            self.assertEqual(res["planned_queries"], res["allowed_queries"])

    def test_start_session_cli_accepts_planned_queries_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            psp = Path(tmp) / "portal-status.json"
            rc = portal_status.main(
                [
                    "start-session",
                    "archion.de",
                    "--owner",
                    "agy-cli",
                    "--planned-queries",
                    "12",
                    "--path",
                    str(psp),
                    "--quiet-banner",
                ]
            )
            self.assertEqual(rc, 0)
            data = json.loads(psp.read_text(encoding="utf-8"))
            self.assertEqual(data["portals"]["archion.de"]["active_session"]["planned_queries"], 12)


class TestOccPlanBlindReviewSurfacing(unittest.TestCase):
    def test_report_triggered_second_reading_surfaces_in_occ_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "family").mkdir(parents=True)
            (root / "project").mkdir(parents=True)
            (root / "family/tree.json").write_text(json.dumps({"people": [], "relationships": []}), encoding="utf-8")
            (root / "family/sources.json").write_text(json.dumps({"sources": []}), encoding="utf-8")
            (root / "project/search-coverage.json").write_text(json.dumps({"entries": []}), encoding="utf-8")

            cdir = root / "research/contributions/test-needs-blind"
            cdir.mkdir(parents=True)
            (cdir / "proposed-delta.json").write_text(
                json.dumps(
                    {
                        "add_sources": [
                            {
                                "id": "auto",
                                "title": "Sample parish register scan",
                                "type": "church register",
                                "url": "https://example.org/scan1",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (cdir / "report.md").write_text(
                "# Test report\n\nSecond reading required before promoting disputed reading.\n",
                encoding="utf-8",
            )

            plan = blackboard.build_live_occ_plan(root)
            self.assertNotIn("test-needs-blind", plan["conflict_free_singletons"])
            self.assertIn("test-needs-blind", plan["needs_blind_review"])
            self.assertEqual(plan["needs_blind_review_count"], 1)

            insp = check_contribution.inspect_contribution(cdir, validate_patch=False)
            self.assertTrue(insp["needs_second_reading"])
            self.assertIsNotNone(insp["review_error"])


class TestBriefCompilerArchivedCerts(unittest.TestCase):
    def test_format_archived_vital_certs_line_includes_target_and_children(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "family").mkdir(parents=True)
            tree_path = root / "family/tree.json"
            sources_path = root / "family/sources.json"
            tree = {
                "people": [
                    {"id": "pMother", "name": "Paula Ejemplo", "sources": ["S901"]},
                    {"id": "pChild", "name": "Clara Muestra", "sources": ["S902"]},
                ],
                "relationships": [
                    {"type": "parent", "parent": "pMother", "child": "pChild", "status": "verified"}
                ],
            }
            sources = {
                "sources": [
                    {
                        "id": "S901",
                        "title": "NYC Death Cert D-X-1900-0000001 Paula Ejemplo",
                        "type": "civil register",
                        "path": "documents/family-history/mother.pdf",
                        "source_grade": "primary_original",
                    },
                    {
                        "id": "S902",
                        "title": "NYC Marriage Cert M-X-1900-0000002 Modelo x Muestra",
                        "type": "civil register",
                        "path": "documents/family-history/child.pdf",
                        "source_grade": "primary_original",
                    },
                ]
            }
            tree_path.write_text(json.dumps(tree), encoding="utf-8")
            sources_path.write_text(json.dumps(sources), encoding="utf-8")

            line = brief_compiler.format_archived_vital_certs_line("pMother", tree, tree_path=tree_path)
            self.assertIn("DO NOT RE-HUNT", line)
            self.assertIn("`S901`", line)
            self.assertIn("`S902`", line)


if __name__ == "__main__":
    unittest.main()
