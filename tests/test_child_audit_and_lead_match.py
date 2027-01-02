"""Zero-network unit tests for FRIC-536 (child-count audit) and FRIC-654 (book/page lead matching)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from genealogy_harness.engine import tree_audit, tree_patch


class TestChildCountAuditAndLeadMatcher(unittest.TestCase):
    def test_child_count_extractor_multilingual_and_birth_order_guard(self) -> None:
        self.assertEqual(
            [n for n, _ in tree_audit.extract_claimed_child_counts("Left seven living children at death.")],
            [7],
        )
        self.assertEqual(
            [n for n, _ in tree_audit.extract_claimed_child_counts("Registro: 8 hijos legitimos nombrados.")],
            [8],
        )
        self.assertEqual(
            [n for n, _ in tree_audit.extract_claimed_child_counts("Survived by 4 sons and 3 daughters.")],
            [7],
        )
        self.assertEqual(
            [n for n, _ in tree_audit.extract_claimed_child_counts("Padre di cinque figli viventi.")],
            [5],
        )
        # Birth-order phrases about the subject being one of N children must NOT be counted as their offspring
        self.assertEqual(
            tree_audit.extract_claimed_child_counts("She was the youngest of 9 children in the village."),
            [],
        )
        self.assertEqual(
            tree_audit.extract_claimed_child_counts("Third of seven children born to the couple."),
            [],
        )

    def test_audit_child_counts_requires_two_title_tokens_and_ranks_direct_ancestors_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fam = root / "family"
            fam.mkdir()
            tree_path = fam / "tree.json"
            sources_path = fam / "sources.json"

            tree_data = {
                "root": "pRoot",
                "people": [
                    {"id": "pRoot", "name": "Jordan Vance", "sources": [], "events": []},
                    {"id": "pDirect", "name": "Mateo Navarro Ortega", "sources": ["S1", "S3"], "events": []},
                    {"id": "pCollateral", "name": "Elena Navarro", "sources": ["S2"], "events": []},
                    {"id": "pSharedViewer", "name": "Tomas Ortega", "sources": ["S1"], "events": []},
                    {"id": "pChild1", "name": "Lucas Navarro", "sources": [], "events": []},
                ],
                "relationships": [
                    {"type": "parent", "parent": "pDirect", "child": "pRoot", "status": "documented", "sources": ["S1"]},
                    {"type": "parent", "parent": "pDirect", "child": "pChild1", "status": "documented", "sources": ["S1"]},
                ],
            }
            sources_data = {
                "sources": [
                    {
                        "id": "S1",
                        "title": "Civil Death Act 1885: Mateo Navarro Ortega (8 children named)",
                        "type": "civil_record",
                        "url": "https://example.org/s1",
                        "review": "Death record naming 8 children of Mateo Navarro Ortega.",
                    },
                    {
                        "id": "S2",
                        "title": "Probate Inventory 1892: Elena Navarro",
                        "type": "probate",
                        "url": "https://example.org/s2",
                        "review": "Estate divided among six surviving children.",
                    },
                    {
                        "id": "S3",
                        "title": "Single token Navarro parish roll",
                        "type": "parish_record",
                        "url": "https://example.org/s3",
                        "review": "Mentions 12 children in the parish.",
                    },
                ]
            }
            tree_path.write_text(json.dumps(tree_data), encoding="utf-8")
            sources_path.write_text(json.dumps(sources_data), encoding="utf-8")

            res = tree_audit.audit_child_counts(tree_path, sources_path)
            self.assertEqual(res["gap_count"], 2)
            self.assertEqual(res["direct_ancestor_gap_count"], 1)
            # Direct ancestor ranks ahead of collateral even if missing counts tie
            self.assertEqual(res["gaps"][0]["person_id"], "pDirect")
            self.assertTrue(res["gaps"][0]["is_direct_ancestor"])
            self.assertEqual(res["gaps"][0]["tree_children"], 2)
            self.assertEqual(res["gaps"][0]["source_children"], 8)
            self.assertEqual(res["gaps"][0]["missing_children"], 6)
            # pSharedViewer shares only 1 token ("Ortega") with S1 title, so S1 must NOT be attributed to them
            flagged_ids = {g["person_id"] for g in res["gaps"]}
            self.assertNotIn("pSharedViewer", flagged_ids)
            # S3 shares only 1 token ("Navarro") with pDirect title, so 12 children must NOT override 8
            self.assertEqual(res["gaps"][0]["source_children"], 8)

    def test_book_page_locator_extraction_and_apply_patch_open_lead_advisory(self) -> None:
        locs = tree_patch.extract_book_page_locators("Newberry County Deed Book G, pp. 142-144; DGS 007891234 img 88")
        self.assertIn(("book:g", "p:142"), locs)
        self.assertIn(("book:g", "p:143"), locs)
        self.assertIn(("book:g", "p:144"), locs)
        self.assertIn(("dgs:7891234", "img:88"), locs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "family").mkdir()
            (root / "project").mkdir()
            (root / "family/tree.json").write_text(
                json.dumps({"root": "p1", "people": [{"id": "p1", "name": "Arthur Vance", "events": [], "sources": []}], "relationships": []}),
                encoding="utf-8",
            )
            (root / "family/sources.json").write_text(json.dumps({"sources": []}), encoding="utf-8")
            (root / "project/research-leads.md").write_text(
                "# Leads\n\n"
                "### LEAD-010 — Read 1804 conveyance in Deed Book G, p. 143\n\n"
                "- **State:** `inbox`.\n"
                "- **Question:** Check Deed Book G, page 143 for grantor heirs.\n\n"
                "### LEAD-011 — Already closed deed in Book G, p. 143\n\n"
                "- **State:** `closed` (2026-12-01).\n\n"
                "### LEAD-012 — Check Will Liber 4, fol. 22\n\n"
                "- **State:** `queued`.\n",
                encoding="utf-8",
            )

            delta = {
                "add_sources": [
                    {
                        "id": "auto",
                        "title": "County Deed Book G, pp. 142-144 (1804 conveyance)",
                        "type": "land_record",
                        "url": "https://example.org/deed-g-142",
                        "review": "Read in full.",
                    }
                ]
            }
            summary = tree_patch.apply_patch(delta, root=root, dry_run=True, auto_ids=True)
            matches = summary["open_leads_matching_added_sources"]
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["lead_id"], "LEAD-010")
            self.assertEqual(matches[0]["source_id"], "S1")
            self.assertIn("book:g p:143", matches[0]["matched_locators"])

            # Closing LEAD-010 in the same patch suppresses the advisory
            delta_with_close = dict(delta, close_leads=[{"id": "LEAD-010", "reason": "Filed as S1"}])
            summary2 = tree_patch.apply_patch(delta_with_close, root=root, dry_run=True, auto_ids=True)
            self.assertEqual(summary2["open_leads_matching_added_sources"], [])


if __name__ == "__main__":
    unittest.main()
