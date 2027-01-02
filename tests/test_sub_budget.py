"""Unit tests for subscription headroom guard, zero-credit-spillover enforcer, and load balancer."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess
import sys

from genealogy_harness.engine import sub_budget


def _make_codex_app_payload(
    *,
    used_percent: float = 40.0,
    resets_at: int = 1_800_000_000,
    ordinary_allowed: bool = True,
    rate_limit_reached_type: str | None = None,
    balance: str = "10000.0000",
    unlimited: bool = False,
    secondary_used: float | None = None,
) -> dict:
    rl: dict = {
        "limitId": "codex",
        "limitName": None,
        "primary": {
            "usedPercent": used_percent,
            "windowDurationMins": 10080,
            "resetsAt": resets_at,
        },
        "secondary": (
            {
                "usedPercent": secondary_used,
                "windowDurationMins": 300,
                "resetsAt": resets_at - 1000,
            }
            if secondary_used is not None
            else None
        ),
        "credits": {
            "hasCredits": True,
            "unlimited": unlimited,
            "balance": balance,
        },
        "spendControlReached": False,
        "planType": "pro",
        "rateLimitReachedType": rate_limit_reached_type,
    }
    return {
        "ordinaryUsageAllowed": ordinary_allowed,
        "rateLimits": rl,
        "rateLimitsByLimitId": {"codex": rl},
        "accountId": "secret-account-id-must-never-persist",
        "rateLimitResetCredits": {"availableCount": 1, "credits": [{"id": "secret-reset-id"}]},
    }


class SubBudgetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state_path = self.root / "sub-budget.json"
        self.now = 1_796_700_000.0
        clock = patch.object(sub_budget, "_now_ts", return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)
        no_live = patch.dict("os.environ", {"GENEALOGY_DISABLE_LIVE_QUOTA_PROBES": "1"})
        no_live.start()
        self.addCleanup(no_live.stop)
        self.future_reset = int(self.now + 86400 * 3)

    def test_worker_capacity_and_hosts_shared_between_processes(self) -> None:
        def child(provider, host):
            script = (
                "from genealogy_harness.engine import sub_budget as b\n"
                f"with b.worker_slot({provider!r}, state_path={str(self.state_path)!r}, hosts=[{host!r}]) as denial:\n"
                "    print(denial)"
            )
            return subprocess.check_output([sys.executable, "-c", script], text=True).strip()

        with sub_budget.worker_slot("gemini", state_path=self.state_path, hosts=["one"]) as first:
            self.assertFalse(first)
            self.assertEqual(child("test", "one"), "host_busy")
            with sub_budget.worker_slot("gemini", state_path=self.state_path, hosts=["two"]) as second:
                self.assertFalse(second)
                self.assertEqual(child("gemini", "three"), "provider_busy")
        self.assertFalse(child("gemini", "one"))

    def test_reduced_cap_counts_high_slots_and_damaged_state_does_not_admit(self) -> None:
        def slot():
            return sub_budget.worker_slot("gemini", solo=False, state_path=self.state_path)
        with contextlib.ExitStack() as held:
            with contextlib.ExitStack() as lower:
                self.assertFalse(lower.enter_context(slot()))
                self.assertFalse(lower.enter_context(slot()))
                self.assertFalse(held.enter_context(slot()))
                with slot() as full:
                    self.assertEqual(full, "provider_busy")
            state = sub_budget._default_state()
            state["providers"]["gemini"]["max_workers"] = 1
            sub_budget.save_state(state, state_path=self.state_path)
            with slot() as busy:
                self.assertEqual(busy, "provider_busy")
        self.state_path.write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError), slot():
            self.fail("Malformed budget must not reset the provider's limits")

    def test_slow_probe_does_not_erase_concurrent_stop(self) -> None:
        def concurrent_limit(**kwargs):
            sub_budget.record_provider_limit("codex", state_path=self.state_path)
            return dict(source="codex_app_server", observed_ts=self.now, used_percent=1), "ok"

        with patch.object(sub_budget, "probe_codex_app_server", side_effect=concurrent_limit):
            with sub_budget.worker_slot("codex", state_path=self.state_path,
                                        codex_logged_in_override=(True, "fixture")) as denial:
                self.assertEqual(denial, "blocked_cooldown")

    def test_shared_cooldown_survives_stale_telemetry_and_extends(self) -> None:
        state = sub_budget.load_state(state_path=self.state_path)
        sub_budget.record_provider_limit("custom", state_path=self.state_path)
        sub_budget.save_state(state, state_path=self.state_path, telemetry_only=True)
        with sub_budget.worker_slot("custom", state_path=self.state_path) as denial:
            self.assertEqual(denial, "blocked_cooldown")
        sub_budget.record_provider_limit("custom", state_path=self.state_path)
        row = sub_budget.load_state(state_path=self.state_path)["providers"]["custom"]
        self.assertEqual(sub_budget._parse_iso_ts(row["cooldown_until"]), self.now + 7200)

    def test_cached_snapshot_checked_by_observation_and_reset_regardless_of_feed(self) -> None:
        for age, reset in [(86401, self.future_reset), (30, self.now - 1)]:
            state = sub_budget._default_state()
            state["providers"]["codex"]["last_snapshot"] = dict(
                source="codex_app_server", observed_ts=self.now - age, used_percent=82,
                ordinary_usage_allowed=True, resets_at=reset)
            ev = sub_budget.evaluate_provider("codex", state=state, offline=True, codex_dir=self.root,
                                               codex_logged_in_override=(True, "fixture"))
            self.assertEqual(ev["status"], "throttled_stale")
            self.assertEqual(ev["recommended_max_workers"], 1)

    def test_normalization_strips_identifying_fields_and_tracks_max_window(self) -> None:
        raw = _make_codex_app_payload(
            used_percent=42.0,
            secondary_used=88.5,
            resets_at=self.future_reset,
        )
        snap = sub_budget.normalize_codex_rate_limits_payload(
            raw, source="codex_app_server", observed_ts=self.now, now_ts=self.now
        )
        blob = json.dumps(snap)
        self.assertNotIn("secret-account-id", blob)
        self.assertNotIn("secret-reset-id", blob)
        # Governing window is the higher-utilized active window (88.5%)
        self.assertEqual(snap["used_percent"], 88.5)
        self.assertEqual(snap["credits"]["balance"], 10000.0)
        self.assertFalse(snap["all_windows_expired"])

    def test_hard_cap_90_blocks_and_89_throttles(self) -> None:
        state = sub_budget._default_state()
        snap_89 = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=89.9, resets_at=self.future_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        ev_89 = sub_budget.evaluate_provider(
            "codex",
            state=state,
            codex_snapshot_override=snap_89,
            codex_logged_in_override=(True, "ok"),
            now_ts=self.now,
        )
        self.assertEqual(ev_89["status"], "throttled")
        self.assertTrue(ev_89["eligible"])
        self.assertEqual(ev_89["recommended_max_workers"], 2)

        snap_90 = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=90.0, resets_at=self.future_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        ev_90 = sub_budget.evaluate_provider(
            "codex",
            state=state,
            codex_snapshot_override=snap_90,
            codex_logged_in_override=(True, "ok"),
            now_ts=self.now,
        )
        self.assertEqual(ev_90["status"], "blocked_headroom")
        self.assertFalse(ev_90["eligible"])
        self.assertEqual(ev_90["recommended_max_workers"], 0)

    def test_zero_credit_spillover_blocks_on_ordinary_false_or_balance_drop(self) -> None:
        state = sub_budget._default_state()
        snap_credits = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(
                used_percent=100.0,
                ordinary_allowed=False,
                rate_limit_reached_type="rate_limit_reached",
                resets_at=self.future_reset,
                balance="12000.0",
            ),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        ev = sub_budget.evaluate_provider(
            "codex",
            state=state,
            codex_snapshot_override=snap_credits,
            codex_logged_in_override=(True, "ok"),
            now_ts=self.now,
        )
        self.assertEqual(ev["status"], "blocked_credits")
        self.assertFalse(ev["eligible"])

        # Even if used_percent looks < 90%, a paid credit balance drop in the same window must block!
        state2 = sub_budget._default_state()
        snap1 = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=50.0, resets_at=self.future_reset, balance="10000.0"),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        ev1 = sub_budget.evaluate_provider(
            "codex", state=state2, codex_snapshot_override=snap1, codex_logged_in_override=(True, "ok"), now_ts=self.now
        )
        self.assertTrue(ev1["eligible"])

        snap2 = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=55.0, resets_at=self.future_reset, balance="9850.5"),
            source="codex_app_server",
            observed_ts=self.now + 60,
            now_ts=self.now + 60,
        )
        ev2 = sub_budget.evaluate_provider(
            "codex",
            state=state2,
            codex_snapshot_override=snap2,
            codex_logged_in_override=(True, "ok"),
            now_ts=self.now + 60,
        )
        self.assertEqual(ev2["status"], "blocked_credits")
        self.assertTrue(ev2["credit_spend_detected"])
        self.assertAlmostEqual(ev2["credit_delta"], 149.5, places=2)

    def _record_usage(self, provider: str, used_pct: float, resets_at: str | None = None) -> None:
        argv = ["--state-path", str(self.state_path), "record-limit", provider, "--used-pct", str(used_pct)]
        if resets_at:
            argv += ["--resets-at", resets_at]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sub_budget.main(argv), 0)

    def test_unmetered_provider_without_reading_is_best_effort_and_readings_expire(self) -> None:
        # No live feed and no reading -> best-effort dispatch at normal caps (react to real quota errors).
        ev = sub_budget.evaluate_provider("gemini", state=sub_budget.load_state(state_path=self.state_path))
        self.assertEqual(ev["status"], "healthy")
        self.assertEqual(ev["recommended_max_workers"], 3)
        self.assertEqual(ev["telemetry_source"], "unknown_best_effort")
        self.assertTrue(any("best-effort" in r for r in ev["reasons"]))

        # A fresh 92%-used reading hard-blocks autonomous dispatch at the 90% cap.
        self._record_usage("gemini", 92.0)
        ev2 = sub_budget.evaluate_provider("gemini", state=sub_budget.load_state(state_path=self.state_path))
        self.assertEqual(ev2["status"], "blocked_headroom")
        self.assertEqual(ev2["recommended_max_workers"], 0)

        # Without a reset time the reading only holds for the manual TTL (default 5h), then best effort resumes.
        st = sub_budget.load_state(state_path=self.state_path)
        st["providers"]["gemini"]["manual_recorded_at"] = "2000-01-01T00:00:00Z"
        ev_old = sub_budget.evaluate_provider("gemini", state=st)
        self.assertEqual(ev_old["status"], "healthy")

        # Once a recorded reset time passes, the reading expires back to best effort.
        self._record_usage("gemini", 92.0, resets_at="2000-01-01T00:00:00Z")
        ev3 = sub_budget.evaluate_provider("gemini", state=sub_budget.load_state(state_path=self.state_path))
        self.assertEqual(ev3["status"], "healthy")

        # A real quota error recorded as a cooldown blocks dispatch until it lapses (the reactive path).
        with contextlib.redirect_stdout(io.StringIO()):
            sub_budget.main(["--state-path", str(self.state_path), "record-limit", "gemini", "--cooldown-minutes", "60"])
        ev4 = sub_budget.evaluate_provider("gemini", state=sub_budget.load_state(state_path=self.state_path))
        self.assertEqual(ev4["status"], "blocked_cooldown")

    def test_load_balancing_shifts_focus_to_gemini_when_codex_blocked_or_throttled(self) -> None:
        self._record_usage("gemini", 30.0)
        # 1) Codex blocked (100% / credits) -> Gemini (fresh 30% reading) leads under solo-provider collapse guard (3 metered slots, not 6!)
        snap_full = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=100.0, ordinary_allowed=False, resets_at=self.future_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        rec_full = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            codex_snapshot_override=snap_full,
            codex_logged_in_override=(True, "ok"),
            claude_available_override=True,
            now_ts=self.now,
        )
        self.assertEqual(rec_full["focus"], "gemini")
        self.assertEqual(rec_full["allocations"]["gemini"], 3)
        self.assertTrue(rec_full["solo_guard_applied"])
        self.assertEqual(rec_full["allocations"]["codex"], 0)
        self.assertEqual(rec_full["allocations"]["claude"], 0)

        # 2) Codex throttled (82%) -> Gemini capped at max_per_provider_workers (3), Codex <= 2
        snap_warn = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=82.0, ordinary_allowed=True, resets_at=self.future_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        rec_warn = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            codex_snapshot_override=snap_warn,
            codex_logged_in_override=(True, "ok"),
            claude_available_override=True,
            now_ts=self.now,
        )
        self.assertEqual(rec_warn["focus"], "gemini")
        self.assertEqual(rec_warn["allocations"]["gemini"], 3)
        self.assertLessEqual(rec_warn["allocations"]["codex"], 2)
        self.assertEqual(rec_warn["allocations"]["claude"], 0)

        # 3) Both healthy (Codex 15%) -> balanced split (3 + 3 = 6); Claude stays 0 (overflow-only)
        snap_ok = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=15.0, ordinary_allowed=True, resets_at=self.future_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        rec_ok = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            codex_snapshot_override=snap_ok,
            codex_logged_in_override=(True, "ok"),
            claude_available_override=True,
            now_ts=self.now,
        )
        self.assertEqual(rec_ok["allocations"]["gemini"], 3)
        self.assertEqual(rec_ok["allocations"]["codex"], 3)
        self.assertEqual(rec_ok["allocations"]["claude"], 0)
        self.assertEqual(rec_ok["total_slots_allocated"], 6)

    def test_load_balancing_shifts_to_codex_or_claude_when_gemini_in_cooldown(self) -> None:
        # Record a 60-min cooldown on Gemini via CLI
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = sub_budget.main(
                [
                    "--state-path",
                    str(self.state_path),
                    "record-limit",
                    "gemini",
                    "--cooldown-minutes",
                    "60",
                    "--note",
                    "temporary quota pause",
                ]
            )
        self.assertEqual(rc, 0)

        snap_ok = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=20.0, ordinary_allowed=True, resets_at=self.future_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        rec = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            codex_snapshot_override=snap_ok,
            codex_logged_in_override=(True, "ok"),
            claude_available_override=True,
        )
        self.assertEqual(rec["focus"], "codex")
        # Metered < 60% solo collapse guard -> 3 slots (not 6!)
        self.assertEqual(rec["allocations"]["codex"], 3)
        self.assertTrue(rec["solo_guard_applied"])
        self.assertEqual(rec["allocations"]["gemini"], 0)

        # If Codex is ALSO blocked, overflow shifts cleanly to Claude under solo guard (2 unmetered slots)
        self._record_usage("claude", 30.0)
        snap_full = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=95.0, ordinary_allowed=True, resets_at=self.future_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        rec_overflow = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            codex_snapshot_override=snap_full,
            codex_logged_in_override=(True, "ok"),
            claude_available_override=True,
        )
        self.assertEqual(rec_overflow["focus"], "claude")
        self.assertEqual(rec_overflow["allocations"]["claude"], 3)
        self.assertTrue(rec_overflow["solo_guard_applied"])

    def test_custom_provider_adapter_registry(self) -> None:
        class _DummyAdapter:
            name = "local_vllm"

            def probe(self, pstate, *, offline, now_ts, stale_hours, **kwargs):
                return {
                    "cli_ready": True,
                    "cli_detail": "ok",
                    "used_percent": 10.0,
                    "resets_at": None,
                    "ordinary_usage_allowed": True,
                    "credit_balance": None,
                    "credit_spend_detected": False,
                    "credit_delta": 0.0,
                    "credit_wall": False,
                    "telemetry_source": "dummy_rpc",
                    "telemetry_stale": False,
                    "snapshot": None,
                    "reasons": [],
                }

        sub_budget.register_provider_adapter("local_vllm", _DummyAdapter())
        try:
            state = sub_budget._default_state()
            state["providers"]["local_vllm"] = {
                "enabled": True,
                "plane2_role": "primary",
                "capacity_weight": 1.0,
                "max_workers": 3,
                "throttled_max_workers": 1,
                "hard_cap_percent": 90.0,
                "throttle_percent": 80.0,
                "allow_paid_credits": False,
                "paused": False,
                "runner_hint": "local vLLM worker",
            }
            ev = sub_budget.evaluate_provider("local_vllm", state=state, now_ts=self.now)
            self.assertEqual(ev["status"], "healthy")
            self.assertEqual(ev["used_percent"], 10.0)
            self.assertEqual(ev["telemetry_source"], "dummy_rpc")
        finally:
            sub_budget.PROVIDER_ADAPTERS.pop("local_vllm", None)

    def test_session_rollout_fallback_and_expired_window_handling(self) -> None:
        sess_dir = self.root / "codex_home" / "sessions" / "2026" / "12" / "08"
        sess_dir.mkdir(parents=True)
        rollout = sess_dir / "rollout-sample.jsonl"
        rollout.write_text(
            json.dumps(
                {
                    "timestamp": "2026-12-08T12:00:00Z",
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "rate_limits": {
                            "limit_id": "codex",
                            "primary": {
                                "used_percent": 92.0,
                                "window_minutes": 10080,
                                "resets_at": self.future_reset,
                            },
                            "credits": {"has_credits": True, "unlimited": False, "balance": "500.0"},
                            "plan_type": "pro",
                        },
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        snap, msg = sub_budget.probe_codex_sessions_fallback(self.root / "codex_home", now_ts=self.now)
        self.assertEqual(msg, "ok")
        assert snap is not None
        self.assertEqual(snap["used_percent"], 92.0)
        self.assertFalse(snap["all_windows_expired"])

        # After reset time has passed, old 92% window is expired -> not falsely blocking permanently, fail-safe capped at 1
        snap_after, _ = sub_budget.probe_codex_sessions_fallback(
            self.root / "codex_home", now_ts=float(self.future_reset + 60)
        )
        assert snap_after is not None
        self.assertTrue(snap_after["all_windows_expired"])
        self.assertIsNone(snap_after["used_percent"])
        state = sub_budget._default_state()
        ev_after = sub_budget.evaluate_provider(
            "codex",
            state=state,
            codex_snapshot_override=snap_after,
            codex_logged_in_override=(True, "ok"),
            now_ts=float(self.future_reset + 60),
        )
        self.assertEqual(ev_after["status"], "throttled_stale")
        self.assertEqual(ev_after["recommended_max_workers"], 1)

    def test_recommend_exclude_providers_enforced_without_mutating_state(self) -> None:
        # Both codex (10% used) and gemini (healthy best-effort) are eligible; excluding gemini
        # forces codex-only routing even with no cooldown on gemini, without mutating sub-budget.json.
        codex_snap = {
            "provider": "codex",
            "used_percent": 10.0,
            "resets_at": self.future_reset,
            "ordinary_usage_allowed": True,
            "has_credits": False,
            "credit_balance": 0.0,
            "captured_at": self.now,
        }
        rec = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            offline=True,
            persist=True,
            codex_snapshot_override=codex_snap,
            codex_logged_in_override=(True, "ok"),
            claude_available_override=False,
            exclude_providers=["gemini"],
            now_ts=self.now,
        )
        self.assertEqual(rec["focus"], "codex")
        self.assertEqual(rec["allocations"]["gemini"], 0)
        self.assertGreater(rec["allocations"]["codex"], 0)
        self.assertEqual(rec["excluded_providers"], ["gemini"])
        self.assertEqual(rec["providers"]["gemini"]["status"], "excluded_by_run")
        self.assertTrue(any("gemini: excluded_by_run" in note for note in rec["blocked_notes"]))

        # Subsequent call without exclude_providers sees gemini healthy again (no persisted mutation).
        rec2 = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            offline=True,
            persist=False,
            codex_snapshot_override=codex_snap,
            codex_logged_in_override=(True, "ok"),
            claude_available_override=False,
            now_ts=self.now,
        )
        self.assertGreater(rec2["allocations"]["gemini"], 0)
        self.assertEqual(rec2["excluded_providers"], [])

    def test_weekly_linear_pace_guard_clamps_ahead_of_pace_codex(self) -> None:
        # 5.5 days remaining in a 7-day (10080-min) window -> 1.5/7 = 21.4% elapsed -> linear target ~19.3%
        # At 41% used (+21.7% ahead > 12% margin), Codex must enter throttled_pace (1 specialist worker).
        early_reset = int(self.now + 86400 * 5.5)
        snap_ahead = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=41.0, ordinary_allowed=True, resets_at=early_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        state = sub_budget._default_state()
        ev_ahead = sub_budget.evaluate_provider(
            "codex",
            state=state,
            codex_snapshot_override=snap_ahead,
            codex_logged_in_override=(True, "ok"),
            now_ts=self.now,
        )
        self.assertEqual(ev_ahead["status"], "throttled_pace")
        self.assertTrue(ev_ahead["eligible"])
        self.assertEqual(ev_ahead["recommended_max_workers"], 1)
        self.assertGreater(ev_ahead["pace_ahead_percent"], 12.0)
        self.assertIsNotNone(ev_ahead["daily_budget_remaining_percent"])

        # Same window at 25% used (+5.7% ahead <= 12% margin) stays healthy at full workers.
        snap_on_pace = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=25.0, ordinary_allowed=True, resets_at=early_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        ev_ok = sub_budget.evaluate_provider(
            "codex",
            state=state,
            codex_snapshot_override=snap_on_pace,
            codex_logged_in_override=(True, "ok"),
            now_ts=self.now,
        )
        self.assertEqual(ev_ok["status"], "healthy")
        self.assertEqual(ev_ok["recommended_max_workers"], 3)

    def test_opencode_primary_high_concurrency_and_overflow_fallback(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                sub_budget.main(
                    [
                        "--state-path",
                        str(self.state_path),
                        "configure",
                        "opencode",
                        "--role",
                        "primary",
                        "--weight",
                        "2.5",
                        "--max-workers",
                        "5",
                        "--solo-max-workers",
                        "5",
                        "--allow-high-concurrency",
                        "--runner-hint",
                        "python3 tools/opencode_wave.py --bio-only",
                    ]
                ),
                0,
            )
            self.assertEqual(
                sub_budget.main(["--state-path", str(self.state_path), "configure", "gemini", "--role", "overflow"]),
                0,
            )
            self.assertEqual(
                sub_budget.main(["--state-path", str(self.state_path), "configure", "codex", "--role", "overflow"]),
                0,
            )
        with patch.object(sub_budget.OpencodeCliAdapter, "_find_opencode_bin", return_value="/usr/local/bin/opencode"):
            rec = sub_budget.recommend_plane2_routing(
                total_slots=6,
                state_path=self.state_path,
                codex_logged_in_override=(True, "ok"),
                codex_snapshot_override=sub_budget.normalize_codex_rate_limits_payload(
                    _make_codex_app_payload(used_percent=20.0, resets_at=self.future_reset),
                    source="codex_app_server",
                    observed_ts=self.now,
                    now_ts=self.now,
                ),
                claude_available_override=True,
                now_ts=self.now,
            )
        self.assertEqual(rec["focus"], "opencode")
        self.assertEqual(rec["allocations"]["opencode"], 5)
        self.assertEqual(rec["allocations"]["gemini"], 0)
        self.assertEqual(rec["allocations"]["codex"], 0)

    def test_codex_high_concurrency_solo_cap_and_high_slot_accounting(self) -> None:
        # FRIC-498: Lifting Codex to 4 solo workers preserves pace/hard-cap guardrails
        # and worker_slot still counts high-numbered slot index 3 when the cap later shrinks.
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                sub_budget.main(
                    [
                        "--state-path",
                        str(self.state_path),
                        "configure",
                        "codex",
                        "--max-workers",
                        "4",
                        "--solo-max-workers",
                        "4",
                        "--allow-high-concurrency",
                    ]
                ),
                0,
            )
            self.assertEqual(
                sub_budget.main(["--state-path", str(self.state_path), "record-limit", "gemini", "--cooldown-minutes", "60"]),
                0,
            )
            self.assertEqual(
                sub_budget.main(["--state-path", str(self.state_path), "record-limit", "claude", "--cooldown-minutes", "60"]),
                0,
            )

        snap_low = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=2.0, resets_at=self.future_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        rec = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            codex_logged_in_override=(True, "ok"),
            codex_snapshot_override=snap_low,
            claude_available_override=True,
            now_ts=self.now,
        )
        self.assertEqual(rec["focus"], "codex")
        self.assertEqual(rec["allocations"]["codex"], 4)
        self.assertTrue(rec["solo_guard_applied"])

        # Hard cap (>= 90%) still blocks completely.
        snap_cap = sub_budget.normalize_codex_rate_limits_payload(
            _make_codex_app_payload(used_percent=91.0, resets_at=self.future_reset),
            source="codex_app_server",
            observed_ts=self.now,
            now_ts=self.now,
        )
        rec_cap = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            codex_logged_in_override=(True, "ok"),
            codex_snapshot_override=snap_cap,
            claude_available_override=True,
            now_ts=self.now,
        )
        self.assertEqual(rec_cap["allocations"]["codex"], 0)

        # High-slot accounting: hold slot index 3, drop cap to 1, verify next slot is denied.
        def _slot():
            return sub_budget.worker_slot(
                "codex",
                solo=True,
                state_path=self.state_path,
                codex_logged_in_override=(True, "ok"),
                codex_snapshot_override=snap_low,
                now_ts=self.now,
            )

        with contextlib.ExitStack() as high_slot:
            with contextlib.ExitStack() as lower_slots:
                for _ in range(3):
                    self.assertEqual(lower_slots.enter_context(_slot()), "")
                self.assertEqual(high_slot.enter_context(_slot()), "")
                with _slot() as fifth:
                    self.assertEqual(fifth, "provider_busy")
            # Release slots 0..2 while slot 3 stays occupied, then clamp cap to 1.
            state = sub_budget.load_state(state_path=self.state_path)
            state["providers"]["codex"]["max_workers"] = 1
            state["providers"]["codex"]["solo_max_workers"] = 1
            sub_budget.save_state(state, state_path=self.state_path)
            with _slot() as denied:
                self.assertEqual(denied, "provider_busy")

    def test_record_limit_zero_cooldown_clears_existing_cooldown(self):
        rc1 = sub_budget.main([
            "--state-path", str(self.state_path),
            "record-limit", "claude", "--used-pct", "95", "--cooldown-minutes", "60",
            "--note", "quota hit",
        ])
        self.assertEqual(rc1, 0)
        st1 = sub_budget.load_state(state_path=self.state_path)
        self.assertIsNotNone(st1["providers"]["claude"]["cooldown_until"])

        rc2 = sub_budget.main([
            "--state-path", str(self.state_path),
            "record-limit", "claude", "--used-pct", "0", "--cooldown-minutes", "0",
        ])
        self.assertEqual(rc2, 0)
        st2 = sub_budget.load_state(state_path=self.state_path)
        self.assertIsNone(st2["providers"]["claude"]["cooldown_until"])
        self.assertIsNone(st2["providers"]["claude"]["cooldown_reason"])
        self.assertEqual(st2["providers"]["claude"]["manual_used_percent"], 0.0)

    def test_configure_disable_enable_and_three_way_primary(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                sub_budget.main(["--state-path", str(self.state_path), "configure", "opencode", "--disable"]),
                0,
            )
            self.assertEqual(
                sub_budget.main(["--state-path", str(self.state_path), "configure", "claude", "--role", "primary", "--weight", "1.0"]),
                0,
            )
        rec = sub_budget.recommend_plane2_routing(
            total_slots=6,
            state_path=self.state_path,
            codex_logged_in_override=(True, "ok"),
            codex_snapshot_override=sub_budget.normalize_codex_rate_limits_payload(
                _make_codex_app_payload(used_percent=20.0, resets_at=self.future_reset),
                source="codex_app_server",
                observed_ts=self.now,
                now_ts=self.now,
            ),
            claude_available_override=True,
            now_ts=self.now,
        )
        self.assertEqual(rec["providers"]["opencode"]["status"], "disabled")
        self.assertEqual(rec["allocations"]["opencode"], 0)
        self.assertEqual(sum(rec["allocations"][p] for p in ("gemini", "codex", "claude")), 6)
        self.assertGreater(rec["allocations"]["claude"], 0)
        self.assertGreater(rec["allocations"]["codex"], 0)
        self.assertGreater(rec["allocations"]["gemini"], 0)

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                sub_budget.main(["--state-path", str(self.state_path), "configure", "opencode", "--enable"]),
                0,
            )
        st = sub_budget.load_state(state_path=self.state_path)
        self.assertTrue(st["providers"]["opencode"]["enabled"])

        # Claude CLI quota phrases must trigger rate-limit detection.
        for phrase in (
            "You've hit your limit · resets 2pm",
            "You've hit your session limit",
            "5-hour limit reached",
        ):
            self.assertTrue(sub_budget.is_provider_rate_limit(1, phrase, ""), phrase)

        # --enable and --disable must be mutually exclusive.
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                sub_budget.main(["--state-path", str(self.state_path), "configure", "opencode", "--enable", "--disable"])

    def test_global_per_provider_cap_clamps_non_high_concurrency_providers(self) -> None:
        # FRIC-637: Without explicit allow_high_concurrency=True, policy.max_per_provider_workers
        # must clamp a provider's max_workers even when max_workers is present in state.
        state = sub_budget._default_state()
        state["policy"]["max_per_provider_workers"] = 2
        state["providers"]["codex"]["max_workers"] = 4
        state["providers"]["codex"]["allow_high_concurrency"] = False
        sub_budget.save_state(state, state_path=self.state_path)
        ev = sub_budget.evaluate_provider(
            "codex",
            state=state,
            codex_logged_in_override=(True, "ok"),
            codex_snapshot_override=sub_budget.normalize_codex_rate_limits_payload(
                _make_codex_app_payload(used_percent=10.0, resets_at=self.future_reset),
                source="codex_app_server",
                observed_ts=self.now,
                now_ts=self.now,
            ),
            now_ts=self.now,
        )
        self.assertEqual(ev["recommended_max_workers"], 2)


if __name__ == "__main__":
    unittest.main()
