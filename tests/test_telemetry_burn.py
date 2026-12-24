#!/usr/bin/env python3
"""Unit tests for timestamped multi-provider telemetry burn parser."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import tempfile
import unittest
from pathlib import Path

from genealogy_harness.telemetry import burn


class TestTelemetryBurn(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_collect_burn_filters_window_and_deduplicates_all_three_providers(self) -> None:
        # 1. Antigravity / Gemini fixture (1 out-of-window turn + 2 in-window turns)
        ag_file = self.root / "gemini" / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
        ag_file.parent.mkdir(parents=True, exist_ok=True)
        ag_lines = [
            {"type": "PLANNER_RESPONSE", "created_at": "2026-12-09T01:00:00Z", "model": "model-a", "input_tokens": 99999, "cache_read_tokens": 0, "output_tokens": 500},
            {"type": "PLANNER_RESPONSE", "created_at": "2026-12-09T10:15:00Z", "model": "model-a", "input_tokens": 1000, "cache_read_tokens": 5000, "output_tokens": 200},
            {"type": "PLANNER_RESPONSE", "created_at": "2026-12-09T11:30:00Z", "model": "model-a", "input_tokens": 500, "cache_read_tokens": 6000, "output_tokens": 100},
        ]
        ag_file.write_text("\n".join(json.dumps(x) for x in ag_lines) + "\n", encoding="utf-8")

        # 2. Codex fixture (turn_context + 1 out-of-window + 1 in-window + 1 duplicate heartbeat!)
        cx_file = self.root / "codex" / "2026" / "12" / "09" / "rollout-1.jsonl"
        cx_file.parent.mkdir(parents=True, exist_ok=True)
        cx_lines = [
            {"type": "turn_context", "timestamp": "2026-12-09T02:00:00Z", "payload": {"model": "codex-x"}},
            {
                "type": "event_msg",
                "timestamp": "2026-12-09T02:01:00Z",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "last_token_usage": {"input_tokens": 5000, "cached_input_tokens": 1000, "cache_write_input_tokens": 0, "output_tokens": 100},
                        "total_token_usage": {"input_tokens": 5000, "output_tokens": 100, "total_tokens": 5100},
                    },
                },
            },
            {
                "type": "event_msg",
                "timestamp": "2026-12-09T11:00:00Z",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "last_token_usage": {"input_tokens": 10000, "cached_input_tokens": 7000, "cache_write_input_tokens": 500, "output_tokens": 300},
                        "total_token_usage": {"input_tokens": 15000, "output_tokens": 400, "total_tokens": 15400},
                    },
                },
            },
            # Duplicate heartbeat with identical total_token_usage -> must NOT double-count!
            {
                "type": "event_msg",
                "timestamp": "2026-12-09T11:00:05Z",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "last_token_usage": {"input_tokens": 10000, "cached_input_tokens": 7000, "cache_write_input_tokens": 500, "output_tokens": 300},
                        "total_token_usage": {"input_tokens": 15000, "output_tokens": 400, "total_tokens": 15400},
                    },
                },
            },
        ]
        cx_file.write_text("\n".join(json.dumps(x) for x in cx_lines) + "\n", encoding="utf-8")

        # 3. Claude Code fixture (2 streaming chunks sharing message.id + 1 out-of-window message)
        cl_file = self.root / "claude" / "proj-a" / "sess-1.jsonl"
        cl_file.parent.mkdir(parents=True, exist_ok=True)
        cl_lines = [
            {
                "timestamp": "2026-12-09T03:00:00Z",
                "message": {
                    "id": "msg_old",
                    "model": "claude-z",
                    "usage": {"input_tokens": 888, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 0, "output_tokens": 50},
                },
            },
            {
                "timestamp": "2026-12-09T10:45:00Z",
                "message": {
                    "id": "msg_stream_1",
                    "model": "claude-z",
                    "usage": {"input_tokens": 10, "cache_read_input_tokens": 4000, "cache_creation_input_tokens": 2000, "output_tokens": 20},
                },
            },
            {
                "timestamp": "2026-12-09T10:45:02Z",
                "message": {
                    "id": "msg_stream_1",
                    "model": "claude-z",
                    "usage": {"input_tokens": 10, "cache_read_input_tokens": 4000, "cache_creation_input_tokens": 2000, "output_tokens": 420},
                },
            },
        ]
        cl_file.write_text("\n".join(json.dumps(x) for x in cl_lines) + "\n", encoding="utf-8")

        now_dt = datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)
        rep = burn.collect_burn(
            window_hours=5.0,
            now=now_dt,
            log_roots={
                "gemini": self.root / "gemini",
                "codex": self.root / "codex",
                "claude": self.root / "claude",
            },
        )
        totals = {r["provider"]: r for r in rep["provider_totals"]}
        self.assertEqual(totals["gemini"]["turns"], 2)
        self.assertEqual(totals["gemini"]["fresh_input"], 1500)
        self.assertEqual(totals["gemini"]["cache_read"], 11000)
        self.assertEqual(totals["gemini"]["output"], 300)

        self.assertEqual(totals["codex"]["turns"], 1)
        self.assertEqual(totals["codex"]["fresh_input"], 2500)  # 10000 - 7000 - 500
        self.assertEqual(totals["codex"]["cache_read"], 7000)
        self.assertEqual(totals["codex"]["cache_write"], 500)
        self.assertEqual(totals["codex"]["output"], 300)

        self.assertEqual(totals["claude"]["turns"], 1)
        self.assertEqual(totals["claude"]["fresh_input"], 10)
        self.assertEqual(totals["claude"]["cache_read"], 4000)
        self.assertEqual(totals["claude"]["cache_write"], 2000)
        self.assertEqual(totals["claude"]["output"], 420)

        table = burn.format_burn_table(rep)
        self.assertIn("Timestamped Multi-Provider Burn", table)
        self.assertIn("codex-x", table)
        # Ensure zero file paths or message IDs leak into formatted output
        self.assertNotIn("msg_stream_1", table)
        self.assertNotIn(str(self.root), table)

    def test_collect_burn_ingests_and_deduplicates_codex_wave_summaries(self) -> None:
        wave_dir = self.root / "waves"
        wave_dir.mkdir(parents=True, exist_ok=True)
        wave_payload = {
            "wave": "agy-test-w1",
            "finished_utc": "2026-12-09T11:30:00+00:00",
            "results": [
                {
                    "id": "job-old",
                    "finished_utc": "2026-12-09T01:00:00+00:00",
                    "usage": {"model": "gpt-6.2-sol", "session_hash": "oldhash", "unsplit_total_tokens": 999999},
                },
                {
                    "id": "job-in-window",
                    "finished_utc": "2026-12-09T11:20:00+00:00",
                    "usage": {"model": "gpt-6.2-sol", "session_hash": "h1", "unsplit_total_tokens": 120000},
                },
                {
                    "id": "job-scout",
                    "finished_utc": "2026-12-09T11:25:00+00:00",
                    "usage": {"model": "gpt-6-luna", "session_hash": "h2", "unsplit_total_tokens": 45000},
                },
            ],
        }
        (wave_dir / "codex-wave-w1.json").write_text(json.dumps(wave_payload), encoding="utf-8")
        # Duplicate summary file with identical session_hash+timestamp+tokens must not double-count
        (wave_dir / "codex-wave-w1-dup.json").write_text(json.dumps(wave_payload), encoding="utf-8")

        now_dt = datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)
        rep = burn.collect_burn(
            window_hours=5.0,
            now=now_dt,
            providers=["codex"],
            log_roots={"codex": self.root / "missing_codex_sessions"},
            codex_wave_roots=[wave_dir],
        )
        totals = {r["provider"]: r for r in rep["provider_totals"]}
        self.assertEqual(totals["codex"]["turns"], 2)
        self.assertEqual(totals["codex"]["unsplit_total"], 165000)
        self.assertEqual(totals["codex"]["fresh_input"], 0)
        by_m = {r["model"]: r for r in rep["by_model"]}
        self.assertEqual(by_m["gpt-6.2-sol"]["unsplit_total"], 120000)
        self.assertEqual(by_m["gpt-6-luna"]["unsplit_total"], 45000)
        table = burn.format_burn_table(rep)
        self.assertIn("UnsplitTot", table)
        self.assertIn("gpt-6-luna", table)
        self.assertNotIn("job-in-window", table)


if __name__ == "__main__":
    unittest.main()
