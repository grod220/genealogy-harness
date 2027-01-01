"""Regression tests for reviews read as one verdict, lost reviewer names and narrow searches."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from genealogy_harness.engine import brief_compiler, integrity, query_variants, wave_ops


class ReviewRecordTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.run = self.root / "research/contributions/demo-run"
        self.run.mkdir(parents=True)
        self.delta = {"author": "producer", "add_people": [{"id": "odaVexley", "name": "Oda Vexley"}]}
        self.path = self.run / "proposed-delta.json"
        self.path.write_text(json.dumps(self.delta), encoding="utf-8")

    def write_review(self, text):
        (self.run / "second-reading.md").write_text(text, encoding="utf-8")

    def drain(self):
        with patch.object(wave_ops.blackboard, "build_live_occ_plan",
                          return_value={"conflict_free_singletons": ["demo-run"]}), \
             patch.object(wave_ops.check_contribution, "inspect_contribution",
                          return_value={"ok": True, "needs_second_reading": False}):
            return wave_ops.occ_drain(root=self.root, dry_run=True)

    def test_partial_readings_are_never_merged_automatically(self):
        for text, reason in (
            ("Integration disposition: verified\n\nIntegration disposition: qualified\n", "review_disposition_qualified"),
            ("**Integration disposition:** `rejected`\n", "review_disposition_rejected"),
            ("Integration disposition: verified\n\nIntegration disposition: verified\n", "review_has_several_dispositions"),
            ("Review: pending\nIntegration disposition: verified\n", "review_pending"),
        ):
            with self.subTest(reason=reason):
                self.write_review(text)
                result = self.drain()
                self.assertEqual(result["ready"], [])
                self.assertEqual(result["skipped"], [{"dir": "demo-run", "reason": reason}])
        self.write_review("Integration disposition: verified\n")
        self.assertEqual(self.drain()["ready"], ["demo-run"])

    def test_receipt_names_a_reading_that_was_not_required(self):
        def receipt():
            return integrity.verify_bundle(self.delta, self.path, [self.run])[self.run]

        self.assertNotIn("second_reading", receipt())
        self.write_review("- **Reviewer:** other-reader\nProposal SHA256: " + "0" * 64
                          + "\nIntegration disposition: qualified\n")
        found = receipt()
        self.assertIsNone(found["reviewer"])
        self.assertEqual(found["second_reading"], {
            "reviewer": "other-reader", "dispositions": ["qualified"], "matches_proposal": False})
        self.write_review("Reviewer: <name>\nIntegration disposition: pending\n")
        self.assertNotIn("second_reading", receipt())


class NarrowSearchTests(unittest.TestCase):
    def test_given_name_spellings_work_in_both_directions(self):
        for name, other in (("Hortensia", "Ortensia"), ("Ortensia", "Hortensia"), ("Ysabel", "Isabel"),
                            ("Isabel", "Ysabel"), ("Gaspar", None), ("Theodor", "Teodor"), ("Ulises", "Ulizes")):
            with self.subTest(name=name):
                found = query_variants.given_name_variants(name)
                self.assertNotIn(name, found)
                if other:
                    self.assertIn(other, found)
        self.assertEqual(query_variants.given_name_variants(""), [])

    def test_brief_lists_spellings_and_says_what_a_ceiling_covers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "family/tree.json"
            tree.parent.mkdir()
            tree.write_text(json.dumps({"people": [{"id": "hv", "name": "Hortensia Vexley"}], "relationships": []}))
            for stop in (True, False):
                with patch.object(brief_compiler, "format_person_ceiling_brief_line",
                                  return_value=("- **Ceiling:** closed.", stop)):
                    brief = brief_compiler.compile_brief(person_id="hv", tree_path=tree)
                self.assertIn("Ortensia", brief)
                self.assertEqual("only the search for this person's parents" in brief, stop)


if __name__ == "__main__":
    unittest.main()
