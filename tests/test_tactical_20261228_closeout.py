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
        # An entry without an archival_id still names its book in the series text.
        fake_cov.append({**fake_cov[0], "id": "COV-0", "archival_id": "", "series": "Burials 1650 (book 9988776)"})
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
        self.assertIn("More covered IDs (5 omitted):", brief)
        self.assertIn("`9988776`", brief)
        for i in range(1, 10):
            self.assertIn(f"ARCHIVE:MUST-{i:02d}", brief)

    def test_ceiling_nudge_skips_person_with_two_documented_parents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "family").mkdir()
            (root / "project").mkdir()
            contrib = root / "research/contributions/run-test-fric621"
            contrib.mkdir(parents=True)
            (root / "family/tree.json").write_text(
                json.dumps({
                    "people": [
                        {"id": "childDoc", "name": "Marta Lindholm"},
                        {"id": "childOpen", "name": "Sven Lindholm"},
                        {"id": "father1", "name": "Erik Lindholm"},
                        {"id": "mother1", "name": "Astrid Lindholm"},
                    ],
                    "relationships": [
                        {"type": "parent", "parent": "father1", "child": "childDoc", "status": "documented"},
                        {"type": "parent", "parent": "mother1", "child": "childDoc", "status": "verified"},
                        {"type": "parent", "parent": "father1", "child": "childOpen", "status": "documented"},
                    ],
                }),
                encoding="utf-8",
            )
            (root / "project/frontier-ceilings.json").write_text(
                json.dumps({"ceilings": []}), encoding="utf-8"
            )
            (root / "project/search-coverage.json").write_text(
                json.dumps({
                    "entries": [
                        {"id": "COV-1", "status": "exhausted_negative", "evidence_level": "full_read", "people": ["childDoc", "childOpen"]},
                        {"id": "COV-2", "status": "exhausted_negative", "evidence_level": "full_read", "people": ["childDoc", "childOpen"]},
                    ]
                }),
                encoding="utf-8",
            )
            (contrib / "report.md").write_text(
                "# Test\n## Outcome\nNegative sweep.\n## New leads\nNone identified.\n## Handoff\nDone.\n",
                encoding="utf-8",
            )
            (contrib / "proposed-delta.json").write_text(
                json.dumps({
                    "run_id": "run-test-fric621",
                    "add_coverage": [
                        {
                            "id": "auto",
                            "run_id": "run-test-fric621",
                            "checked_date": "2026-12-28",
                            "locality": "Musterstadt",
                            "repository": "Archive",
                            "series": "Baptisms",
                            "years": "1650-1660",
                            "names_checked": ["Lindholm"],
                            "status": "exhausted_negative",
                            "evidence_level": "full_read",
                            "scope": "Full sequential read of all pages.",
                            "people": ["childDoc", "childOpen"],
                        }
                    ],
                }),
                encoding="utf-8",
            )
            with mock.patch.object(check_contribution, "ROOT", root):
                res = check_contribution.inspect_contribution(contrib)
            advisories = " ".join(res.get("ceiling_advisory") or [])
            self.assertNotIn("childDoc", advisories)
            self.assertIn("childOpen", advisories)


if __name__ == "__main__":
    unittest.main()
