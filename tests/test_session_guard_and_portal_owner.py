"""Regression tests for single-browser-owner enforcement, idle keepalive, sleep guard, and auth alerts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
import math
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from genealogy_harness.engine import portal_status, session_guard, wave_ops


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
            mock.patch.object(session_guard, "_process_identity", return_value=("Mon Dec 28 17:00:00 2026", "caffeinate")),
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

    def test_foreground_awake_releases_lock_before_wait_so_stop_never_deadlocks(self) -> None:
        started_wait = threading.Event()
        release_wait = threading.Event()

        class _FakeProc:
            pid = 515151

            def wait(self) -> int:
                started_wait.set()
                release_wait.wait(timeout=3.0)
                return 0

            def terminate(self) -> None:
                release_wait.set()

        ac_power = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with (
            mock.patch.object(session_guard, "_caffeinate_path", return_value="/usr/bin/caffeinate"),
            mock.patch.object(session_guard, "power_status", return_value=ac_power),
            mock.patch.object(session_guard.subprocess, "Popen", return_value=_FakeProc()),
            mock.patch.object(session_guard, "_process_identity", return_value=("Mon Dec 28 17:00:00 2026", "caffeinate")),
            mock.patch.object(session_guard, "_pid_is_alive", return_value=True),
            mock.patch.object(session_guard.os, "kill", side_effect=lambda _pid, _sig: release_wait.set()),
        ):
            out: dict = {}

            def _run_fg() -> None:
                out["res"] = session_guard.start_awake(
                    run_id="fg-test", max_hours=1.0, foreground=True, state_dir=self.sdir, now=self.now
                )

            th = threading.Thread(target=_run_fg, daemon=True)
            th.start()
            self.assertTrue(started_wait.wait(timeout=2.0))
            # stop_awake MUST acquire .awake.lock immediately without deadlocking!
            stopped = session_guard.stop_awake(state_dir=self.sdir)
            th.join(timeout=2.0)
            self.assertTrue(stopped["stopped"])
            self.assertEqual(stopped["terminated_pid"], 515151)
            self.assertFalse(th.is_alive())

    def test_stop_awake_refuses_to_signal_reused_non_caffeinate_pid(self) -> None:
        self.sdir.mkdir(parents=True, exist_ok=True)
        (self.sdir / "awake.json").write_text(
            json.dumps(
                {
                    "caffeinate_pid": 777777,
                    "lstart": "Mon Dec 28 10:00:00 2026",
                    "comm": "caffeinate",
                    "run_id": "stale",
                    "started_utc": self.now.isoformat(timespec="seconds"),
                    "expires_utc": (self.now + timedelta(hours=2)).isoformat(timespec="seconds"),
                }
            ),
            encoding="utf-8",
        )
        # Reused PID now belongs to an unrelated process (different comm & lstart)
        with (
            mock.patch.object(session_guard, "_pid_is_alive", return_value=True),
            mock.patch.object(session_guard, "_process_identity", return_value=("Mon Dec 28 16:59:00 2026", "python3")),
            mock.patch.object(session_guard.os, "kill") as mocked_kill,
        ):
            res = session_guard.stop_awake(state_dir=self.sdir)
        self.assertTrue(res["stopped"])
        self.assertIsNone(res["terminated_pid"])
        mocked_kill.assert_not_called()

    def test_start_awake_replaces_expiring_guard_when_longer_horizon_requested(self) -> None:
        self.sdir.mkdir(parents=True, exist_ok=True)
        (self.sdir / "awake.json").write_text(
            json.dumps(
                {
                    "caffeinate_pid": 111111,
                    "lstart": "Mon Dec 28 10:00:00 2026",
                    "comm": "caffeinate",
                    "run_id": "old-run",
                    "started_utc": (self.now - timedelta(hours=15, minutes=55)).isoformat(timespec="seconds"),
                    "expires_utc": (self.now + timedelta(minutes=5)).isoformat(timespec="seconds"),
                }
            ),
            encoding="utf-8",
        )
        fake_new = mock.Mock(pid=222222)
        ac_power = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with (
            mock.patch.object(session_guard, "_caffeinate_path", return_value="/usr/bin/caffeinate"),
            mock.patch.object(session_guard, "power_status", return_value=ac_power),
            mock.patch.object(session_guard, "_process_identity", return_value=("Mon Dec 28 10:00:00 2026", "caffeinate")),
            mock.patch.object(session_guard, "_pid_is_alive", return_value=True),
            mock.patch.object(session_guard.subprocess, "Popen", return_value=fake_new) as mocked_popen,
            mock.patch.object(session_guard.os, "kill") as mocked_kill,
        ):
            r = session_guard.start_awake(run_id="new-long-run", max_hours=16.0, state_dir=self.sdir, now=self.now)
        self.assertTrue(r["active"])
        self.assertFalse(r["already_running"])
        self.assertEqual(r["caffeinate_pid"], 222222)
        mocked_kill.assert_called_once()
        mocked_popen.assert_called_once()

    def test_pmset_not_charging_and_require_ac_rejects_unknown_power(self) -> None:
        not_chg = session_guard.parse_pmset_batt(
            "Now drawing from 'AC Power'\n -InternalBattery-0\t80%; AC attached; not charging present: true\n"
        )
        self.assertTrue(not_chg["on_ac"])
        self.assertFalse(not_chg["charging"])

        unknown_pwr = {"supported": True, "on_ac": None, "battery_pct": None, "charging": False, "warning": None}
        with (
            mock.patch.object(session_guard, "_caffeinate_path", return_value="/usr/bin/caffeinate"),
            mock.patch.object(session_guard, "power_status", return_value=unknown_pwr),
        ):
            res = session_guard.start_awake(run_id="unk", require_ac=True, state_dir=self.sdir, now=self.now)
        self.assertFalse(res["active"])
        self.assertEqual(res["reason"], "on_battery_ac_required")

    def test_downtime_rejects_nan_inf_negative_and_ntfy_enforces_https_and_strips_note(self) -> None:
        for bad in (-1.0, math.nan, math.inf, -math.inf):
            with self.assertRaises(ValueError):
                session_guard.log_downtime("login", bad, state_dir=self.sdir, now=self.now)

        # Plain http:// ntfy_url must be rejected
        ok_http, detail_http = session_guard._send_ntfy("http://ntfy.sh/test", "Title", "Body")
        self.assertFalse(ok_http)
        self.assertIn("https", detail_http)

        # Outbound notification body must NOT leak private free-form `note`
        captured: list[str] = []

        def _fake_macos(_title: str, body: str) -> tuple[bool, str]:
            captured.append(body)
            return True, "ok"

        with mock.patch.object(session_guard, "_send_macos_notification", side_effect=_fake_macos):
            session_guard.notify_auth_expired(
                "familysearch.org",
                label="FamilySearch",
                login_url="https://www.familysearch.org/en/search/",
                note="SECRET_PRIVATE_ANCESTOR_DETAIL",
                notifications_cfg={"enabled": True, "macos": True},
                state_dir=self.sdir,
                now=self.now,
            )
        self.assertEqual(len(captured), 1)
        self.assertNotIn("SECRET_PRIVATE_ANCESTOR_DETAIL", captured[0])


class PortalOwnerAndWaveCloseHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        # This fixture enables all three channels. Keep every delivery inside the test.
        self.send_macos = self.enterContext(
            mock.patch.object(session_guard, "_send_macos_notification", return_value=(True, "ok"))
        )
        self.send_imessage = self.enterContext(
            mock.patch.object(session_guard, "_send_imessage", return_value=(True, "ok"))
        )
        self.send_ntfy = self.enterContext(
            mock.patch.object(session_guard, "_send_ntfy", return_value=(True, "ok"))
        )
        self.tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self.tmp.name)
        (self.archive_root / "project").mkdir(parents=True)
        (self.archive_root / ".ledger/local").mkdir(parents=True)
        (self.archive_root / ".git").mkdir(parents=True)
        self.psp = self.archive_root / "project/portal-status.json"
        self.psp.write_text(json.dumps({"schema_version": 1, "portals": {}}), encoding="utf-8")
        self.local_cfg_path = self.archive_root / ".ledger/local/portals.json"
        self.local_cfg_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "subscriptions": {},
                    "preferences": {
                        "browser_mode": "antigravity",
                        "enforce_single_browser_owner": True,
                        "portal_browser_owners": {
                            "archion.de": "antigravity",
                            "ancestry.com": "codex",
                        },
                        "notifications": {
                            "enabled": True,
                            "macos": True,
                            "imessage_to": "+15551234567",
                            "ntfy_url": "https://ntfy.invalid/private-topic-token",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        self.now = datetime(2026, 12, 28, 17, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_unrecognized_owner_fails_closed_and_blocked_portal_defers_verify_live(self) -> None:
        portal_status.clear_cooldown("archion.de", path=self.psp, now=self.now)
        # Unrecognized owner string like date-prefixed run_id must fail CLOSED when enforcement is on
        chk = portal_status.evaluate_budget("archion.de", owner="2026-12-28-mystery", path=self.psp, now=self.now)
        self.assertFalse(chk["allowed"])
        self.assertTrue(any("unrecognized" in r or "browser_owner_mismatch" in r for r in chk["reasons"]))

        # Blocked portal with active cooldown stays deferred in auth_preflight (not verify_live)
        portal_status.record_usage(
            "ancestry.com",
            queries=1,
            owner="codex-w1",
            status="turnstile",
            path=self.psp,
            now=self.now,
        )
        apf = portal_status.auth_preflight(path=self.psp, now=self.now + timedelta(minutes=5))
        self.assertNotIn("ancestry.com", [x["origin"] for x in apf["verify_live"]])
        self.assertIn("ancestry.com", [x["origin"] for x in apf["deferred"]])

    def test_first_ever_auth_expired_notifies_and_configure_redacts_secrets(self) -> None:
        res = portal_status.record_usage(
            "familysearch.org",
            queries=0,
            owner="agy-first",
            status="auth_expired",
            client="browser",
            path=self.psp,
            now=self.now,
        )
        self.send_macos.assert_called_once()
        self.send_imessage.assert_called_once_with("+15551234567", mock.ANY)
        self.send_ntfy.assert_called_once_with("https://ntfy.invalid/private-topic-token", mock.ANY, mock.ANY)
        self.assertTrue(res["notification"]["sent"])

        # configure --json must redact imessage_to and ntfy_url
        buf = io.StringIO()
        with (
            mock.patch.dict("os.environ", {"GENEALOGY_LOCAL_STATE_DIR": str(self.archive_root / ".ledger/local")}),
            mock.patch("sys.stdout", buf),
        ):
            rc = portal_status.main(["configure", "--json"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertNotIn("+15551234567", out)
        self.assertNotIn("private-topic-token", out)
        self.assertIn("[redacted]", out)

    def test_wave_close_next_wave_uses_portal_owner_over_date_prefixed_run_id(self) -> None:
        now_live = datetime.now(timezone.utc)
        portal_status.clear_cooldown("archion.de", path=self.psp, now=now_live)
        res = wave_ops.wave_close(
            root=self.archive_root,
            run_id="2026-12-28-wave-1",
            portal_owner="agy-w1",
            portal_status_path=self.psp,
            next_origin="archion.de",
            next_planned_queries=5,
            next_run_id="2026-12-28-wave-2",
        )
        self.assertTrue(res["next_session"]["allowed"], msg=str(res))


if __name__ == "__main__":
    unittest.main()
