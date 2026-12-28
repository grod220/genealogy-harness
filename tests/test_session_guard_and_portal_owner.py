"""Regression tests for single-browser-owner enforcement, idle keepalive, sleep guard, and auth alerts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from genealogy_harness.engine import portal_status, session_guard


class SingleBrowserOwnerAndKeepaliveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self.tmp.name)
        (self.archive_root / "project").mkdir(parents=True)
        (self.archive_root / ".ledger/local").mkdir(parents=True)
        self.psp = self.archive_root / "project/portal-status.json"
        self.psp.write_text(json.dumps({"schema_version": 1, "portals": {}}), encoding="utf-8")
        self.local_cfg_path = self.archive_root / ".ledger/local/portals.json"
        self.now = datetime(2026, 12, 28, 17, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_local_cfg(self, prefs: dict) -> None:
        payload = {"schema_version": 1, "subscriptions": {}, "preferences": prefs}
        self.local_cfg_path.write_text(json.dumps(payload), encoding="utf-8")

    def test_single_browser_owner_blocks_cross_family_and_preserves_wait_queue(self) -> None:
        self._write_local_cfg(
            {
                "browser_mode": "antigravity",
                "enforce_single_browser_owner": True,
                "portal_browser_owners": {
                    "archion.de": "antigravity",
                    "familysearch.org": "antigravity",
                },
            }
        )
        portal_status.clear_cooldown("archion.de", path=self.psp, now=self.now)

        # Codex attempting browser session on Antigravity-owned portal is denied without polluting wait_queue
        denied = portal_status.start_session(
            "archion.de", owner="codex-20261228-w1", planned_queries=5, path=self.psp, now=self.now
        )
        self.assertFalse(denied["allowed"])
        self.assertEqual(denied["browser_owner"], "antigravity")
        self.assertTrue(any("browser_owner_mismatch" in r for r in denied["reasons"]))
        state = portal_status.load_status(self.psp)
        self.assertNotIn("wait_queue", state["portals"]["archion.de"])

        # Claude is also denied on browser client, but CLI client is NOT blocked by browser ownership
        denied_cl = portal_status.evaluate_budget(
            "archion.de", owner="claude-w2", client="browser", path=self.psp, now=self.now
        )
        self.assertFalse(denied_cl["allowed"])
        allowed_cli = portal_status.evaluate_budget(
            "archion.de", owner="claude-w2", client="cli", path=self.psp, now=self.now
        )
        self.assertTrue(allowed_cli["allowed"])

        # Antigravity / goal / gemini owners succeed normally
        for ok_owner in ("agy-w1-archion", "goal-20261228-archion", "gemini-w1"):
            chk = portal_status.evaluate_budget("archion.de", owner=ok_owner, path=self.psp, now=self.now)
            self.assertTrue(chk["allowed"], f"Expected {ok_owner} to be allowed")

        # Explicit --force-owner allows intentional transfer
        forced = portal_status.start_session(
            "archion.de",
            owner="codex-timed-run",
            planned_queries=5,
            force_owner=True,
            path=self.psp,
            now=self.now,
        )
        self.assertTrue(forced["allowed"])

    def test_keepalive_due_flags_idle_familysearch_only_when_ok_and_unlocked(self) -> None:
        self._write_local_cfg(
            {
                "browser_mode": "antigravity",
                "enforce_single_browser_owner": True,
                "keepalive_idle_minutes": {"familysearch.org": 20},
            }
        )
        portal_status.clear_cooldown("familysearch.org", ttl_hours=6.0, path=self.psp, now=self.now)

        # Fresh at +10m -> not due
        ka_early = portal_status.evaluate_keepalive(path=self.psp, now=self.now + timedelta(minutes=10))
        self.assertEqual(ka_early["due"], [])

        # Idle at +25m -> due!
        ka_due = portal_status.evaluate_keepalive(path=self.psp, now=self.now + timedelta(minutes=25))
        self.assertEqual(len(ka_due["due"]), 1)
        self.assertEqual(ka_due["due"][0]["origin"], "familysearch.org")
        self.assertEqual(ka_due["due"][0]["browser_owner"], "antigravity")
        self.assertIn("https://www.familysearch.org/en/search/", ka_due["due"][0]["url"])

        # Surfaced in auth_preflight too
        apf = portal_status.auth_preflight(path=self.psp, now=self.now + timedelta(minutes=25))
        self.assertEqual(len(apf["keepalive_due"]), 1)

        # Active session suppresses keepalive
        slot = portal_status.start_session(
            "familysearch.org", owner="agy-w1", planned_queries=5, path=self.psp, now=self.now + timedelta(minutes=26)
        )
        self.assertTrue(slot["allowed"])
        ka_busy = portal_status.evaluate_keepalive(path=self.psp, now=self.now + timedelta(minutes=27))
        self.assertEqual(ka_busy["due"], [])

        # Zero-query keepalive record resets idle clock
        portal_status.record_usage(
            "familysearch.org",
            queries=0,
            owner="agy-w1",
            session_id=slot["session_id"],
            status="ok",
            note="keepalive",
            path=self.psp,
            now=self.now + timedelta(minutes=28),
        )
        ka_reset = portal_status.evaluate_keepalive(path=self.psp, now=self.now + timedelta(minutes=35))
        self.assertEqual(ka_reset["due"], [])

        # Past TTL (6h+) is skipped in favor of auth_preflight live check
        ka_stale = portal_status.evaluate_keepalive(path=self.psp, now=self.now + timedelta(hours=7))
        self.assertEqual(ka_stale["due"], [])

    def test_familysearch_guardrail_includes_session_longevity_and_tab_hygiene(self) -> None:
        bg = portal_status.evaluate_budget("familysearch.org", requested_queries=5, path=self.psp, now=self.now)
        guard = bg["prompt_guardrail"]
        self.assertIn("Keep me signed in for 2 weeks", guard)
        self.assertIn("/en/library/books/", guard)
        self.assertIn("keepalive-due", guard)

    def test_auth_expired_notification_fires_once_and_ignores_private_browser(self) -> None:
        self._write_local_cfg(
            {
                "notifications": {
                    "enabled": True,
                    "macos": True,
                    "cooldown_minutes": 30,
                }
            }
        )
        portal_status.clear_cooldown("familysearch.org", path=self.psp, now=self.now)

        with mock.patch.object(session_guard, "_send_macos_notification", return_value=(True, "ok")) as mocked_send:
            # Isolated private_browser auth_expired must NOT trigger an alert
            portal_status.record_usage(
                "familysearch.org",
                queries=0,
                owner="claude-pane",
                status="auth_expired",
                client="private_browser",
                path=self.psp,
                now=self.now + timedelta(minutes=1),
            )
            self.assertEqual(mocked_send.call_count, 0)

            # Real browser auth_expired fires alert once
            res = portal_status.record_usage(
                "familysearch.org",
                queries=0,
                owner="agy-w1",
                status="auth_expired",
                note="Redirected to ident.familysearch.org",
                client="browser",
                path=self.psp,
                now=self.now + timedelta(minutes=2),
            )
            self.assertEqual(mocked_send.call_count, 1)
            self.assertTrue(res["notification"]["sent"])

            # Repeat auth_expired within cooldown window is deduplicated
            portal_status.clear_cooldown("familysearch.org", path=self.psp, now=self.now + timedelta(minutes=5))
            res2 = portal_status.record_usage(
                "familysearch.org",
                queries=0,
                owner="agy-w2",
                status="auth_expired",
                client="browser",
                path=self.psp,
                now=self.now + timedelta(minutes=10),
            )
            self.assertEqual(mocked_send.call_count, 1)
            self.assertEqual(res2["notification"]["reason"], "dedup_cooldown")

            # After 30m cooldown elapses, a fresh expiry notifies again
            portal_status.clear_cooldown("familysearch.org", path=self.psp, now=self.now + timedelta(minutes=35))
            res3 = portal_status.record_usage(
                "familysearch.org",
                queries=0,
                owner="agy-w3",
                status="auth_expired",
                client="browser",
                path=self.psp,
                now=self.now + timedelta(minutes=40),
            )
            self.assertEqual(mocked_send.call_count, 2)
            self.assertTrue(res3["notification"]["sent"])


class SessionGuardUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.sdir = Path(self.tmp.name) / "session-guard"
        self.now = datetime(2026, 12, 28, 17, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_awake_lifecycle_idempotent_and_cleans_stale_pid(self) -> None:
        fake_proc = mock.Mock(pid=424242)
        ac_power = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with (
            mock.patch.object(session_guard, "_caffeinate_path", return_value="/usr/bin/caffeinate"),
            mock.patch.object(session_guard, "power_status", return_value=ac_power),
            mock.patch.object(session_guard.subprocess, "Popen", return_value=fake_proc) as mocked_popen,
            mock.patch.object(session_guard, "_pid_is_alive", return_value=True),
            mock.patch.object(session_guard.os, "kill") as mocked_kill,
        ):
            r1 = session_guard.start_awake(run_id="test-run", max_hours=4.0, state_dir=self.sdir, now=self.now)
            self.assertTrue(r1["active"])
            self.assertFalse(r1["already_running"])
            self.assertEqual(r1["caffeinate_pid"], 424242)
            self.assertEqual(mocked_popen.call_count, 1)

            # Second start is idempotent and does NOT spawn a duplicate caffeinate
            r2 = session_guard.start_awake(run_id="test-run-2", max_hours=4.0, state_dir=self.sdir, now=self.now)
            self.assertTrue(r2["active"])
            self.assertTrue(r2["already_running"])
            self.assertEqual(mocked_popen.call_count, 1)

            st = session_guard.awake_status(state_dir=self.sdir, now=self.now + timedelta(minutes=30))
            self.assertTrue(st["active"])
            self.assertAlmostEqual(st["remaining_minutes"], 210.0)

            stopped = session_guard.stop_awake(state_dir=self.sdir)
            self.assertTrue(stopped["stopped"])
            self.assertEqual(stopped["terminated_pid"], 424242)
            mocked_kill.assert_called_once()
            self.assertFalse((self.sdir / "awake.json").exists())

    def test_awake_graceful_fallback_when_caffeinate_missing(self) -> None:
        with mock.patch.object(session_guard, "_caffeinate_path", return_value=None):
            res = session_guard.start_awake(run_id="linux-ci", state_dir=self.sdir, now=self.now)
            self.assertFalse(res["active"])
            self.assertFalse(res["supported"])
            self.assertEqual(res["reason"], "caffeinate_unavailable")

    def test_notify_dry_run_does_not_write_dedup_state(self) -> None:
        res = session_guard.notify_auth_expired(
            "familysearch.org",
            label="FamilySearch",
            login_url="https://www.familysearch.org/en/search/",
            notifications_cfg={"enabled": True, "macos": True, "ntfy_url": "https://ntfy.sh/example-topic"},
            state_dir=self.sdir,
            dry_run=True,
            now=self.now,
        )
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["planned_channels"], ["macos", "ntfy"])
        self.assertFalse((self.sdir / "notify-state.json").exists())

    def test_pmset_battery_warning_and_require_ac_guard(self) -> None:
        batt = session_guard.parse_pmset_batt(
            "Now drawing from 'Battery Power'\n -InternalBattery-0\t19%; discharging; 0:30 remaining present: true\n"
        )
        self.assertFalse(batt["on_ac"])
        self.assertEqual(batt["battery_pct"], 19)
        self.assertIn("BATTERY power (19%)", batt["warning"])

        ac = session_guard.parse_pmset_batt(
            "Now drawing from 'AC Power'\n -InternalBattery-0\t88%; charging; 0:15 remaining present: true\n"
        )
        self.assertTrue(ac["on_ac"])
        self.assertIsNone(ac["warning"])

        with mock.patch.object(session_guard, "power_status", return_value=batt):
            res = session_guard.start_awake(run_id="unplugged", require_ac=True, state_dir=self.sdir, now=self.now)
            self.assertFalse(res["active"])
            self.assertEqual(res["reason"], "on_battery_ac_required")

    def test_downtime_logging_and_windowed_summary(self) -> None:
        session_guard.log_downtime(
            "login", 45, origin="familysearch.org", note="overnight auth drop", state_dir=self.sdir, now=self.now - timedelta(days=1)
        )
        session_guard.log_downtime(
            "sleep", 120, origin="archion.de", note="lid closed", state_dir=self.sdir, now=self.now - timedelta(hours=2)
        )
        session_guard.log_downtime(
            "login", 15, origin="familysearch.org", state_dir=self.sdir, now=self.now - timedelta(days=10)
        )
        summary = session_guard.downtime_summary(days=7, state_dir=self.sdir, now=self.now)
        self.assertEqual(summary["total_events"], 2)
        self.assertAlmostEqual(summary["total_minutes"], 165.0)
        self.assertEqual(summary["by_cause"][0]["cause"], "sleep")
        self.assertAlmostEqual(summary["by_cause"][0]["minutes"], 120.0)
        self.assertEqual(summary["by_cause"][1]["cause"], "login")
        self.assertAlmostEqual(summary["by_cause"][1]["minutes"], 45.0)


if __name__ == "__main__":
    unittest.main()
