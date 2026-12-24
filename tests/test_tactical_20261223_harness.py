"""Regression tests for 2026-12-23 tactical harness improvements."""

import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from genealogy_harness.engine import brief_compiler, check_contribution, task_claim


class TestTacticalHarnessFixes20261223(unittest.TestCase):
    def test_release_integration_skips_prune_by_default_and_prunes_on_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / ".git/agent-claims"
            claim_dir = store / "integration"
            claim_dir.mkdir(parents=True)
            (claim_dir / "claim.json").write_text(
                json.dumps({"task": "integration", "owner": "test", "token": "tok123", "run_id": "r1"}),
                encoding="utf-8",
            )
            parser = argparse.ArgumentParser()
            args_default = argparse.Namespace(
                command="release", task="integration", token="tok123", prune=False, no_prune=False
            )
            with patch.object(task_claim, "checkpoint_claim_work"), patch.object(
                task_claim, "prune_worktrees"
            ) as mock_prune:
                task_claim.mutate_claim(args_default, parser, root, [], {}, claim_dir)
                mock_prune.assert_not_called()
                self.assertFalse(claim_dir.exists())

            # Re-create claim and verify explicit --prune still runs prune_worktrees.
            claim_dir.mkdir(parents=True)
            (claim_dir / "claim.json").write_text(
                json.dumps({"task": "integration", "owner": "test", "token": "tok456", "run_id": "r2"}),
                encoding="utf-8",
            )
            args_prune = argparse.Namespace(
                command="release", task="integration", token="tok456", prune=True, no_prune=False
            )
            with patch.object(task_claim, "checkpoint_claim_work"), patch.object(
                task_claim, "prune_worktrees", return_value={"removed_count": 0, "trimmed_asset_bytes": 0, "errors": []}
            ) as mock_prune:
                task_claim.mutate_claim(args_prune, parser, root, [], {}, claim_dir)
                mock_prune.assert_called_once()

    def test_check_contribution_skips_paleographic_markers(self):
        text = "Reading: [..](V) and [...](?) plus [real](notes.md)."
        dests = list(check_contribution._markdown_destinations(text))
        self.assertEqual(dests, ["notes.md"])

    def test_coverage_row_problems_flags_hardcoded_cov_id_and_invalid_evidence_level(self):
        row = {
            "id": "COV-9999",
            "run_id": "r1",
            "repository": "Ancestry",
            "locality": "Musterhafen",
            "series": "Coll 10001",
            "years": "1800-1810",
            "names_checked": ["Quistmar"],
            "scope": "Vol 1",
            "status": "partial_band",
            "evidence_level": "index_only",
        }
        probs = check_contribution.coverage_row_problems(row, 0, "proposed-delta.json")
        joined = "\n".join(probs)
        self.assertIn("hardcoded id 'COV-9999'", joined)
        self.assertIn("invalid evidence_level 'index_only'", joined)

        row_ok = dict(row, id="auto", evidence_level="sheet_triage")
        self.assertEqual(check_contribution.coverage_row_problems(row_ok, 0, "proposed-delta.json"), [])

    def test_brief_compiler_suppresses_stale_peer_clue_already_closed_in_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "family").mkdir()
            (repo / "project").mkdir()
            (repo / ".cache").mkdir()
            tree_path = repo / "family/tree.json"
            tree_path.write_text(
                json.dumps({
                    "people": [{"id": "pTest", "name": "Test Person", "events": []}],
                    "relationships": [],
                }),
                encoding="utf-8",
            )
            (repo / "family/sources.json").write_text(json.dumps({"sources": []}), encoding="utf-8")
            (repo / "project/search-coverage.json").write_text(
                json.dumps({
                    "entries": [
                        {
                            "id": "COV-9934",
                            "people": ["pTest"],
                            "series": "ANC-10001-0000001 Vol. 1001",
                            "scope": "Complete read of Vol. 1001",
                            "status": "exhausted_negative",
                        }
                    ]
                }),
                encoding="utf-8",
            )
            from genealogy_harness.engine import blackboard

            blackboard.record_clue(
                person_id="pTest",
                summary="ANC-10001-0000001 Vol. 1001 remains unread.",
                service="gemini",
                run_id="old-w1",
                root=repo,
            )
            blackboard.record_clue(
                person_id="pTest",
                summary="Check FHL 100001 Musterdorf baptisms next.",
                service="gemini",
                run_id="new-w2",
                root=repo,
            )
            brief = brief_compiler.compile_brief(person_id="pTest", tree_path=tree_path)
            self.assertNotIn("Vol. 1001 remains unread", brief)
            self.assertIn("FHL 100001", brief)

    def test_sub_budget_browser_active_shifts_plane2_slots_toward_claude(self):
        from genealogy_harness.engine import sub_budget

        with tempfile.TemporaryDirectory() as tmp:
            sp = Path(tmp) / "sub-budget.json"
            st = sub_budget.load_state(state_path=sp)
            st["providers"]["claude"]["plane2_role"] = "primary"
            st["providers"]["claude"]["capacity_weight"] = 1.5
            st["providers"]["claude"]["max_workers"] = 4
            st["providers"]["claude"]["allow_high_concurrency"] = True
            st["providers"]["gemini"]["capacity_weight"] = 1.2
            sub_budget.save_state(st, state_path=sp)

            rec = sub_budget.recommend_plane2_routing(
                total_slots=6,
                state_path=sp,
                offline=True,
                persist=False,
                claude_available_override=True,
                codex_logged_in_override=(True, "ok"),
                codex_snapshot_override={"source": "codex_app_server", "used_percent": 50.0},
                browser_active=True,
            )
            self.assertEqual(rec["focus"], "claude")
            self.assertGreaterEqual(rec["allocations"]["claude"], 3)
            self.assertGreater(rec["allocations"]["claude"], rec["allocations"]["gemini"])


if __name__ == "__main__":
    unittest.main()
