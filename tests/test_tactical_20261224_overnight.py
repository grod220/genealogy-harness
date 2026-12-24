"""Regression tests for 2026-12-24 overnight tactical fixes (solo=None auto-detect & empty-delta warning)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from genealogy_harness.engine import check_contribution, sub_budget


class TestSoloAutoDetectWorkerSlot(unittest.TestCase):
    def test_claude_solo_none_admits_multi_provider_and_clamps_when_truly_solo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "sub-budget.json"
            state = sub_budget.load_state(state_path=state_path)
            state["providers"]["claude"]["enabled"] = True
            state["providers"]["claude"]["plane2_role"] = "primary"
            state["providers"]["claude"]["max_workers"] = 4
            state["providers"]["gemini"]["enabled"] = True
            state["providers"]["gemini"]["plane2_role"] = "primary"
            state["providers"]["codex"]["enabled"] = False
            sub_budget.save_state(state, state_path=state_path)

            # Multi-provider mode (Gemini is healthy primary): unmetered Claude unlocks up to 4 slots
            # (matching recommend_plane2_routing's browser_active claude=4 allocation), 5th is provider_busy.
            with (
                sub_budget.worker_slot("claude", state_path=state_path, solo=None, offline=True, claude_available_override=True) as d1,
                sub_budget.worker_slot("claude", state_path=state_path, solo=None, offline=True, claude_available_override=True) as d2,
                sub_budget.worker_slot("claude", state_path=state_path, solo=None, offline=True, claude_available_override=True) as d3,
                sub_budget.worker_slot("claude", state_path=state_path, solo=None, offline=True, claude_available_override=True) as d4,
                sub_budget.worker_slot("claude", state_path=state_path, solo=None, offline=True, claude_available_override=True) as d5,
            ):
                self.assertEqual((d1, d2, d3, d4), ("", "", "", ""))
                self.assertEqual(d5, "provider_busy")

            # Verify recommend_plane2_routing with browser_active=True allocates 4 to Claude while Gemini takes 2.
            rec = sub_budget.recommend_plane2_routing(
                total_slots=6,
                state_path=state_path,
                offline=True,
                persist=False,
                claude_available_override=True,
                browser_active=True,
            )
            self.assertEqual(rec["providers"]["claude"]["recommended_max_workers"], 4)
            self.assertEqual(rec["allocations"]["claude"], 4)

            # Truly solo mode (Gemini also disabled): solo-provider collapse guard clamps unmetered Claude to 2
            state["providers"]["gemini"]["enabled"] = False
            sub_budget.save_state(state, state_path=state_path)
            with (
                sub_budget.worker_slot("claude", state_path=state_path, solo=None, offline=True, claude_available_override=True) as s1,
                sub_budget.worker_slot("claude", state_path=state_path, solo=None, offline=True, claude_available_override=True) as s2,
                sub_budget.worker_slot("claude", state_path=state_path, solo=None, offline=True, claude_available_override=True) as s3,
            ):
                self.assertEqual((s1, s2), ("", ""))
                self.assertEqual(s3, "provider_busy")


class TestEmptyDeltaWarning(unittest.TestCase):
    def test_empty_delta_emits_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            run_dir = Path(td) / "goal-20261224-empty-delta"
            run_dir.mkdir()
            (run_dir / "report.md").write_text(
                "# Empty delta test\n\n## Outcome\nNo records changed.\n\n## New leads\nNone identified.\n\n## Handoff\nDone.\n",
                encoding="utf-8",
            )
            (run_dir / "proposed-delta.json").write_text(
                json.dumps({"run_id": run_dir.name}),
                encoding="utf-8",
            )
            res = check_contribution.inspect_contribution(run_dir, validate_patch=False)
            self.assertTrue(any("zero substantive operations (empty delta)" in w for w in res["warnings"]), res["warnings"])


if __name__ == "__main__":
    unittest.main()
