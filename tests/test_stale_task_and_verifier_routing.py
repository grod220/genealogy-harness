"""Regression tests for stale-resolved task guardrails and Plane 4 verifier routing."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from genealogy_harness.engine import sub_budget, task_claim


class StaleResolvedTaskGuardrailTests(unittest.TestCase):
    def _sample_task(self, people: list[str], **overrides) -> dict:
        base = {
            "id": "SAMPLE-004",
            "status": "ready",
            "priority": 3,
            "title": "Trace sample parish frontier leaves",
            "people": people,
            "question": "Do sample parish and county records extend these lines?",
            "next_action": "Search FamilySearch/Ancestry for missing parents.",
            "completion": "Parent pairs integrated.",
            "work_plan": {
                "target_record": "FamilySearch/Ancestry parish records",
                "expected_value": "Advance line",
                "scope": "One bounded sweep",
                "effort_limit": "1 session",
                "stop_when": "Parents found",
                "reopen_when": "New films open",
            },
        }
        base.update(overrides)
        return base

    def test_load_established_parent_counts_ignores_candidate_and_likely(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "family").mkdir()
            tree = {
                "people": [{"id": "a"}, {"id": "b"}, {"id": "f1"}, {"id": "m1"}, {"id": "f2"}, {"id": "m2"}],
                "relationships": [
                    {"type": "parent", "child": "a", "parent": "f1", "status": "verified"},
                    {"type": "parent", "child": "a", "parent": "m1", "status": "documented"},
                    {"type": "parent", "child": "b", "parent": "f2", "status": "strongly_supported"},
                    {"type": "parent", "child": "b", "parent": "m2", "status": "candidate"},
                ],
            }
            (root / "family/tree.json").write_text(json.dumps(tree), encoding="utf-8")
            counts = task_claim.load_established_parent_counts(root)
            self.assertEqual(counts["a"], 2)
            self.assertEqual(counts["b"], 1)

    def test_stale_guardrail_blocks_all_resolved_and_allows_partial_or_exempt(self) -> None:
        counts = {"p1": 2, "p2": 2, "p3": 1}

        # All targets already have >=2 established parents -> blocked
        stale = self._sample_task(["p1", "p2"])
        err = task_claim.check_stale_resolved_task(stale, counts)
        self.assertIsNotNone(err)
        self.assertIn("Stale-resolved task guardrail", err)

        # At least one open target -> allowed
        mixed = self._sample_task(["p1", "p3"])
        self.assertIsNone(task_claim.check_stale_resolved_task(mixed, counts))

        # Portrait / DNA / explicit allow_resolved_targets -> allowed
        portrait = self._sample_task(["p1", "p2"], workstream="portrait")
        self.assertIsNone(task_claim.check_stale_resolved_task(portrait, counts))

        dna = self._sample_task(["p1", "p2"], title="Triangulate DNA cluster for p1 and p2")
        self.assertIsNone(task_claim.check_stale_resolved_task(dna, counts))

        override = self._sample_task(["p1", "p2"], allow_resolved_targets=True)
        self.assertIsNone(task_claim.check_stale_resolved_task(override, counts))
        self.assertIsNone(task_claim.check_stale_resolved_task(stale, counts, allow_resolved=True))


class VerifierProviderRoutingTests(unittest.TestCase):
    def test_recommend_surfaces_claude_and_codex_as_plane4_verifiers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "sub-budget.json"
            now = 1_796_700_000.0
            snap = {
                "source": "codex_app_server",
                "observed_ts": now,
                "used_percent": 35.0,
                "ordinary_usage_allowed": True,
                "resets_at": int(now + 86400 * 3),
                "window_duration_minutes": 10080,
                "all_windows_expired": False,
            }
            with patch.object(sub_budget, "_now_ts", return_value=now):
                rec = sub_budget.recommend_plane2_routing(
                    total_slots=4,
                    state_path=state_path,
                    codex_snapshot_override=snap,
                    codex_logged_in_override=(True, "ok"),
                    claude_available_override=True,
                    now_ts=now,
                )
            self.assertEqual(rec["verifier_providers"], ["claude", "codex"])
            self.assertEqual(rec["verifier_routing"]["visual"], ["claude", "codex"])
            self.assertEqual(rec["verifier_routing"]["text"], ["codex", "claude"])
            txt = sub_budget.format_recommend_text(rec)
            self.assertIn("verifiers   : claude, codex", txt)
            self.assertIn("codex, claude (text-only", txt)

            # When Codex utilization is warm (>= 60%), text-only verification falls back to Claude first.
            warm_snap = dict(snap, used_percent=65.0)
            with patch.object(sub_budget, "_now_ts", return_value=now):
                rec_warm = sub_budget.recommend_plane2_routing(
                    total_slots=4,
                    state_path=state_path,
                    codex_snapshot_override=warm_snap,
                    codex_logged_in_override=(True, "ok"),
                    claude_available_override=True,
                    now_ts=now,
                )
            self.assertEqual(rec_warm["verifier_routing"]["text"], ["claude", "codex"])

            with patch.object(sub_budget, "_now_ts", return_value=now):
                rec_no_claude = sub_budget.recommend_plane2_routing(
                    total_slots=4,
                    state_path=state_path,
                    codex_snapshot_override=snap,
                    codex_logged_in_override=(True, "ok"),
                    claude_available_override=True,
                    exclude_providers=["claude"],
                    now_ts=now,
                )
            self.assertEqual(rec_no_claude["verifier_providers"], ["codex"])
            self.assertEqual(rec_no_claude["verifier_routing"]["text"], ["codex"])


if __name__ == "__main__":
    unittest.main()
