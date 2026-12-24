"""Regression tests for cross-model blind review enforcement and hypotheses update CLI."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from genealogy_harness.engine import check_contribution, hypotheses, integrity


class TestCrossModelAndHypUpdate(unittest.TestCase):
    def test_same_provider_self_review_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "overnight-codex-w95-test"
            run_dir.mkdir()
            delta = {
                "run_id": "overnight-codex-w95-test",
                "requires_review": True,
                "add_relationships": [
                    {
                        "type": "parent",
                        "parent": "p1",
                        "child": "p2",
                        "status": "likely",
                        "basis": "indirect_records",
                    }
                ],
            }
            (run_dir / "proposed-delta.json").write_text(json.dumps(delta), encoding="utf-8")
            (run_dir / "report.md").write_text(
                "# Test\n\n## Outcome\nPromoted parent.\n\n## New leads\nNone identified.\n\n## Handoff\nDone.\n",
                encoding="utf-8",
            )
            digest = integrity.digest(delta)
            (run_dir / "second-reading.md").write_text(
                f"Reviewer: Codex (gpt-6.2-sol)\nEvidence locator: scan 1\n"
                f"Literal reading: \"parent p1 of child p2\"\n"
                f"Proposal SHA256: {digest}\nStatus: verified\nIntegration disposition: verified\n",
                encoding="utf-8",
            )
            res = check_contribution.inspect_contribution(run_dir)
            self.assertTrue(
                any("Same-provider self-review detected" in w for w in res["warnings"]),
                f"Expected same-provider warning, got: {res['warnings']}",
            )

            # Cross-model reviewer (Gemini reviewing Codex) should NOT trigger warning
            (run_dir / "second-reading.md").write_text(
                f"Reviewer: Gemini Flash\nEvidence locator: scan 1\n"
                f"Literal reading: \"parent p1 of child p2\"\n"
                f"Proposal SHA256: {digest}\nStatus: verified\nIntegration disposition: verified\n",
                encoding="utf-8",
            )
            res_ok = check_contribution.inspect_contribution(run_dir)
            self.assertFalse(
                any("Same-provider self-review detected" in w for w in res_ok["warnings"]),
                f"Unexpected same-provider warning: {res_ok['warnings']}",
            )

    def test_hypotheses_update_subcommand(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "family").mkdir()
            (root / "project").mkdir()
            (root / "family/tree.json").write_text(json.dumps({"people": [{"id": "p1", "name": "Test"}]}), encoding="utf-8")
            (root / "family/sources.json").write_text(
                json.dumps({"sources": [{"id": "S1"}, {"id": "S2"}, {"id": "S3"}]}),
                encoding="utf-8",
            )
            hpath = root / "project/hypotheses.json"
            hpath.write_text(
                json.dumps(
                    {
                        "hypotheses": [
                            {
                                "id": "HYP-001",
                                "branch": "test",
                                "person_ids": ["p1"],
                                "claim": "Initial claim",
                                "status": "open",
                                "supporting_sources": ["S1"],
                                "contradicting_sources": [],
                                "discriminating_test": "Check register",
                                "depends_on": [],
                                "updated_date": "2026-01-01",
                                "notes": "initial",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(hypotheses, "ROOT", root):
                rc = hypotheses.main(
                    [
                        "--file",
                        str(hpath),
                        "update",
                        "HYP-001",
                        "--status",
                        "refuted",
                        "--add-contradicting",
                        "S2,S3",
                        "--notes",
                        "Refuted by primary probate",
                    ]
                )
            self.assertEqual(rc, 0)
            updated = json.loads(hpath.read_text(encoding="utf-8"))["hypotheses"][0]
            self.assertEqual(updated["status"], "refuted")
            self.assertEqual(updated["contradicting_sources"], ["S2", "S3"])
            self.assertEqual(updated["notes"], "Refuted by primary probate")


if __name__ == "__main__":
    unittest.main()
