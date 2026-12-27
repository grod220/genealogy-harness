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


if __name__ == "__main__":
    unittest.main()
