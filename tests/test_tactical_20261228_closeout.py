import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from genealogy_harness.engine import brief_compiler, check_contribution, integrity


class TestTactical20261228Closeout(unittest.TestCase):
    """Regression tests for FRIC-619 and FRIC-620."""

    def test_consequential_respects_negated_disputed_reading(self):
        delta = {"add_sources": [{"id": "auto", "title": "Test"}]}
        self.assertFalse(
            integrity.consequential(
                delta,
                report="## Outcome\nNo disputed reading arose in this sweep.",
            )
        )
        self.assertFalse(
            integrity.consequential(
                delta,
                report="There is not any disputed transcription here.",
            )
        )
        self.assertTrue(
            integrity.consequential(
                delta,
                report="This entry contains a disputed reading of the surname.",
            )
        )
        self.assertTrue(
            integrity.consequential(
                delta,
                report="No disputed reading of the date, but the surname is a disputed reading.",
            )
        )
        self.assertIs(check_contribution.has_disputed_reading, integrity.has_disputed_reading)

    def test_brief_compiler_lists_omitted_covered_archival_ids(self):
        fake_cov = [
            {
                "id": f"COV-{i}",
                "status": "exhausted_negative",
                "locality": "Musterstadt",
                "series": f"Register {i}",
                "years": "1650-1660",
                "archival_id": f"ARCHIVE:MUST-{i:02d}",
                "scope": f"Full read of register {i}",
                "people": ["testPerson1"],
                "names_checked": ["Lindholm"],
            }
            for i in range(1, 10)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tree_path = Path(tmp) / "tree.json"
            tree_path.write_text(
                json.dumps({
                    "people": [{"id": "testPerson1", "name": "Marta Lindholm", "events": []}],
                    "relationships": [],
                }),
                encoding="utf-8",
            )
            with mock.patch.object(brief_compiler, "load_registry", return_value={"entries": fake_cov}), \
                 mock.patch.object(brief_compiler, "query_disambig", return_value=[]), \
                 mock.patch.object(brief_compiler, "query_hypotheses", return_value=[]):
                brief = brief_compiler.compile_brief(
                    person_id="testPerson1",
                    run_id="test-run",
                    tree_path=str(tree_path),
                )
        self.assertIn("More covered IDs (4 omitted):", brief)
        for i in range(1, 10):
            self.assertIn(f"ARCHIVE:MUST-{i:02d}", brief)


if __name__ == "__main__":
    unittest.main()
