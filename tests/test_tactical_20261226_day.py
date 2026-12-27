"""Regression tests for tactical fixes (2026-12-26):
- FRIC-608: private_evidence.py check --ignore-untracked-contributions
- FRIC-609: check_contribution.py canonical source type enforcement
- FRIC-610: check_contribution.py OCR-only full_read guard
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE_SRC = Path(__file__).resolve().parents[1] / "src"
if str(ENGINE_SRC) not in sys.path:
    sys.path.insert(0, str(ENGINE_SRC))

from genealogy_harness.engine import check_contribution as cc


class TestTactical20261226Harness(unittest.TestCase):
    def test_ocr_only_full_read_rejected(self) -> None:
        row = {
            "id": "auto",
            "repository": "Public Digital Library",
            "locality": "Alderford, Northshire",
            "series": "Alderford Town Directory (djvu.txt only)",
            "years": "1880-1890",
            "names_checked": ["Jane Doe"],
            "scope": "OCR-only search across text layer; no page images read.",
            "status": "partial_band",
            "evidence_level": "full_read",
            "run_id": "test-run-ocr",
        }
        probs = cc.coverage_row_problems(row, 0, "proposed-delta.json")
        self.assertTrue(
            any("evidence_level='full_read'" in p for p in probs),
            f"Expected OCR-only full_read rejection, got: {probs}",
        )

    def test_visual_read_with_ocr_screening_allowed(self) -> None:
        row = {
            "id": "auto",
            "repository": "Public Digital Library",
            "locality": "Alderford, Northshire",
            "series": "Alderford Town Directory",
            "years": "1880-1890",
            "names_checked": ["Jane Doe"],
            "scope": "OCR-only triage narrowed hits, then visually read page images pp. 12-14.",
            "status": "partial_band",
            "evidence_level": "full_read",
            "run_id": "test-run-vis",
        }
        probs = cc.coverage_row_problems(row, 0, "proposed-delta.json")
        self.assertFalse(
            any("evidence_level='full_read'" in p for p in probs),
            f"Did not expect rejection when visually read is stated: {probs}",
        )

    def test_noncanonical_source_type_flagged_in_check_contribution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            run_dir = Path(td) / "test-run-src-type"
            run_dir.mkdir(parents=True)
            (run_dir / "report.md").write_text(
                "# Test Report\n\n## Outcome\nNo change.\n\n## Handoff\nDone.\n\n## New leads\nNone identified.\n",
                encoding="utf-8",
            )
            delta = {
                "run_id": "test-run-src-type",
                "add_sources": [
                    {
                        "id": "auto",
                        "title": "Alderford Parish Book 1700",
                        "type": "original parish register",
                        "source_grade": "primary_original",
                    }
                ],
            }
            (run_dir / "proposed-delta.json").write_text(json.dumps(delta), encoding="utf-8")
            result = cc.inspect_contribution(run_dir, validate_patch=False)
            issues = result.get("issues", [])
            self.assertTrue(
                any("non-canonical type 'original parish register'" in i for i in issues),
                f"Expected non-canonical source type issue, got: {issues}",
            )

    def test_add_people_inherits_unambiguous_branch_from_relative(self) -> None:
        from genealogy_harness.engine import tree_patch as tp

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "family").mkdir()
            (root / "project").mkdir()
            tree = {
                "root": "sampleChild",
                "people": [{"id": "sampleChild", "name": "Sample Child", "branch": "branchAlpha", "events": [], "sources": ["S001"]}],
                "relationships": [],
            }
            sources = {"sources": [{"id": "S001", "title": "Parish Book", "type": "parish register", "source_grade": "primary_original", "url": "https://example.org/1"}]}
            (root / "family/tree.json").write_text(json.dumps(tree), encoding="utf-8")
            (root / "family/sources.json").write_text(json.dumps(sources), encoding="utf-8")
            (root / "project/search-coverage.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
            (root / "project/disambiguations.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
            (root / "project/hypotheses.json").write_text(json.dumps({"hypotheses": []}), encoding="utf-8")
            (root / "project/frontier-ceilings.json").write_text(json.dumps({"ceilings": []}), encoding="utf-8")
            (root / "project/research-leads.md").write_text("# Research Leads\n", encoding="utf-8")

            patch = {
                "add_people": [{"id": "sampleParent", "name": "Sample Parent", "sources": ["S001"]}],
                "add_relationships": [
                    {
                        "type": "parent",
                        "parent": "sampleParent",
                        "child": "sampleChild",
                        "status": "candidate",
                        "sources": ["S001"],
                        "note": "Named as candidate parent in parish note.",
                    }
                ],
            }
            pfile = root / "proposed-delta.json"
            pfile.write_text(json.dumps(patch), encoding="utf-8")
            tp._apply_patch(
                patch,
                root,
                False,
                True,
                True,
                False,
                True,
                proposal_path=pfile,
            )
            saved = json.loads((root / "family/tree.json").read_text(encoding="utf-8"))
            added = next(p for p in saved["people"] if p["id"] == "sampleParent")
            self.assertEqual(added.get("branch"), "branchAlpha")

            # Also verify single-person CLI contribution dir auto-binds omitted people:[pid] on add_coverage
            cli_dir = root / "research/contributions/wave1-cl-1-sampleParent"
            cli_dir.mkdir(parents=True)
            cov_patch = {
                "add_coverage": [
                    {
                        "id": "auto",
                        "repository": "Public Archive",
                        "locality": "Sampletown",
                        "series": "Town Book 1",
                        "years": "1720-1740",
                        "names_checked": ["Sample Parent"],
                        "scope": "Checked pp. 1-40 visually.",
                        "status": "partial_band",
                        "evidence_level": "full_read",
                        "run_id": "wave1-cl-1-sampleParent",
                    }
                ]
            }
            cov_file = cli_dir / "proposed-delta.json"
            cov_file.write_text(json.dumps(cov_patch), encoding="utf-8")
            tp._apply_patch(
                cov_patch,
                root,
                False,
                True,
                True,
                False,
                True,
                proposal_path=cov_file,
            )
            saved_cov = json.loads((root / "project/search-coverage.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_cov["entries"][0].get("people"), ["sampleParent"])


if __name__ == "__main__":
    unittest.main()
