"""Regression tests for read-only ops_status aggregator, heartbeat, mtime caching, and localhost server."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request

from genealogy_harness.engine import blackboard, ops_status, portal_status, session_guard


class OpsStatusEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for rel in (
            "family",
            "project",
            "site",
            ".ledger/local",
            ".cache/run-baselines",
            ".cache/run-summaries",
            ".cache/run-notes",
            ".cache/timed-runs",
            ".cache/session-guard",
            "research/contributions",
            ".git",
        ):
            (self.root / rel).mkdir(parents=True, exist_ok=True)
        (self.root / "family/tree.json").write_text(json.dumps({"root": "p1", "people": [{"id": "p1", "name": "Test"}], "relationships": []}), encoding="utf-8")
        (self.root / "family/sources.json").write_text(json.dumps({"sources": []}), encoding="utf-8")
        (self.root / "project/frontier-ceilings.json").write_text(json.dumps({"ceilings": []}), encoding="utf-8")
        (self.root / "site/portraits.json").write_text(json.dumps({"portraits": []}), encoding="utf-8")
        (self.root / "project/private-evidence-manifest.json").write_text(json.dumps({"files": []}), encoding="utf-8")
        (self.root / "project/portal-status.json").write_text(json.dumps({"schema_version": 1, "portals": {}}), encoding="utf-8")
        (self.root / ".ledger/local/portals.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "subscriptions": {"archion": {"expires": "2027-01-03", "active": True}},
                    "preferences": {
                        "browser_mode": "antigravity",
                        "enforce_single_browser_owner": True,
                        "portal_browser_owners": {
                            "archion.de": "antigravity",
                            "familysearch.org": "antigravity",
                            "ancestry.com": "codex",
                            "newspapers.com": "codex",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        self.now = datetime(2026, 12, 28, 19, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_heartbeat_merge_and_reset_on_new_run(self) -> None:
        s1 = ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="run-alpha",
            phase="preflight",
            wave=0,
            next_step="Launch wave 1",
            now=self.now,
        )
        self.assertEqual(s1["run_id"], "run-alpha")
        self.assertEqual(s1["phase"], "preflight")
        self.assertEqual(s1["wave"], 0)

        s2 = ops_status.write_heartbeat(
            archive_root=self.root,
            phase="research",
            wave=2,
            now=self.now + timedelta(minutes=15),
        )
        self.assertEqual(s2["run_id"], "run-alpha")
        self.assertEqual(s2["phase"], "research")
        self.assertEqual(s2["wave"], 2)
        self.assertEqual(s2["next_step"], "Launch wave 1")
        self.assertEqual(s2["started_utc"], s1["started_utc"])

        # New run resets run-scoped fields
        s3 = ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="run-beta",
            phase="preflight",
            now=self.now + timedelta(hours=2),
        )
        self.assertEqual(s3["run_id"], "run-beta")
        self.assertNotIn("wave", s3)
        self.assertNotIn("next_step", s3)

    def test_false_login_filtering_and_honest_clock_separation(self) -> None:
        psp = self.root / "project/portal-status.json"
        # Old low-priority portal auth_expired from 20 days ago MUST NOT trigger top action banner
        portal_status.record_usage(
            "fold3.com", queries=0, owner="old", status="auth_expired", path=psp, now=self.now - timedelta(days=20)
        )
        portal_status.clear_cooldown("archion.de", path=psp, now=self.now - timedelta(minutes=10))
        portal_status.clear_cooldown("familysearch.org", path=psp, now=self.now - timedelta(minutes=10))
        portal_status.clear_cooldown("ancestry.com", path=psp, now=self.now - timedelta(minutes=10))
        portal_status.clear_cooldown("newspapers.com", path=psp, now=self.now - timedelta(minutes=10))
        portal_status.clear_cooldown("gpa.eastview.com", path=psp, now=self.now - timedelta(minutes=10))

        # Sleep guard awake ceiling is 16h -> MUST NOT appear as run.planned_end_utc!
        (self.root / ".cache/session-guard/awake.json").write_text(
            json.dumps(
                {
                    "caffeinate_pid": 999999,
                    "run_id": "run-open",
                    "started_utc": self.now.isoformat(timespec="seconds"),
                    "expires_utc": (self.now + timedelta(hours=16)).isoformat(timespec="seconds"),
                }
            ),
            encoding="utf-8",
        )
        ops_status.write_heartbeat(archive_root=self.root, run_id="run-open", phase="research", wave=3, now=self.now - timedelta(minutes=2))

        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 95, "charging": True, "warning": None}
        with (
            mock.patch.object(session_guard, "power_status", return_value=ac_pwr),
            mock.patch.object(session_guard, "_pid_is_alive", return_value=True),
        ):
            snap = ops_status.collect_status(self.root, now=self.now)

        self.assertEqual(snap["banner"]["state"], "all_clear")
        # No queued work uses the signed-out site, so it is a quiet note and nothing more
        self.assertEqual([(i["kind"], i["severity"]) for i in snap["banner"]["items"]], [("signed_out_idle", "info")])
        self.assertEqual(snap["run"]["clock_mode"], "open_ended")
        self.assertIsNone(snap["run"]["planned_end_utc"])
        self.assertTrue(snap["system"]["sleep_guard"]["active"])
        self.assertEqual(snap["subscriptions"][0]["origin"], "archion.de")
        self.assertEqual(snap["subscriptions"][0]["days_remaining"], 6)

        # Now expire a priority portal (familysearch.org) -> MUST trigger action_needed banner with antigravity owner
        portal_status.record_usage(
            "familysearch.org", queries=0, owner="agy-w1", status="auth_expired", path=psp, now=self.now - timedelta(minutes=5)
        )
        with (
            mock.patch.object(session_guard, "power_status", return_value=ac_pwr),
            mock.patch.object(session_guard, "_pid_is_alive", return_value=True),
        ):
            snap2 = ops_status.collect_status(self.root, now=self.now)
        self.assertEqual(snap2["banner"]["state"], "action_needed")
        (ask,) = [i for i in snap2["banner"]["items"] if i["severity"] != "info"]
        self.assertEqual(ask["owner"], "antigravity")
        self.assertIn("familysearch.org", ask["url"])

    def test_stale_ok_portal_and_high_battery_do_not_raise_warning_banner(self) -> None:
        psp = self.root / "project/portal-status.json"
        for host in ("archion.de", "familysearch.org", "newspapers.com", "gpa.eastview.com"):
            portal_status.clear_cooldown(host, path=psp, now=self.now - timedelta(minutes=10))
        # Open-access portal (gpa.eastview.com) marked auth_expired must NEVER trigger a sign-in banner
        portal_status.record_usage(
            "gpa.eastview.com", queries=0, owner="agy-w1", status="auth_expired", path=psp, now=self.now - timedelta(minutes=5)
        )
        # Stale-TTL ok portal (>12h old, never auth_expired) must NOT raise a top Warning banner
        portal_status.clear_cooldown("ancestry.com", path=psp, now=self.now - timedelta(hours=18))

        high_batt = {
            "supported": True,
            "on_ac": False,
            "battery_pct": 100,
            "charging": False,
            "warning": "On battery power.",
        }
        with mock.patch.object(session_guard, "power_status", return_value=high_batt):
            snap_high = ops_status.collect_status(self.root, now=self.now)
        self.assertEqual(snap_high["banner"]["state"], "all_clear")
        self.assertEqual(snap_high["banner"]["items"], [])

        # Low battery (<=25%) MUST still raise a warning banner
        low_batt = {
            "supported": True,
            "on_ac": False,
            "battery_pct": 20,
            "charging": False,
            "warning": "Low battery power.",
        }
        with mock.patch.object(session_guard, "power_status", return_value=low_batt):
            snap_low = ops_status.collect_status(self.root, now=self.now)
        self.assertEqual(snap_low["banner"]["state"], "warning")
        self.assertEqual(len(snap_low["banner"]["items"]), 1)
        self.assertEqual(snap_low["banner"]["items"][0]["kind"], "battery_warning")
        self.assertIn("20%", snap_low["banner"]["items"][0]["title"])

    def test_blackboard_mtime_cache_avoids_reparse_until_modified(self) -> None:
        bb_path, _ = blackboard.blackboard_paths(self.root)
        bb_path.parent.mkdir(parents=True, exist_ok=True)
        bb_path.write_text("", encoding="utf-8")

        collector = ops_status.OpsStatusCollector(self.root)
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with (
            mock.patch.object(session_guard, "power_status", return_value=ac_pwr),
            mock.patch.object(blackboard, "load_state", wraps=blackboard.load_state) as spy_load,
        ):
            collector.collect(now=self.now)
            collector.collect(now=self.now + timedelta(seconds=10))
            self.assertEqual(spy_load.call_count, 1)

            # Mutate blackboard file -> cache invalidates and reparses once
            bb_path.write_text(
                json.dumps({"event": "note", "ts_utc": self.now.isoformat()}) + "\n",
                encoding="utf-8",
            )
            collector.collect(now=self.now + timedelta(seconds=20))
            self.assertEqual(spy_load.call_count, 2)

    def test_results_summary_live_notes_and_retractions(self) -> None:
        (self.root / ".cache/current-run").write_text("demo-run-1\n", encoding="utf-8")
        (self.root / ".cache/run-notes/demo-run-1.jsonl").write_text(
            "\n".join(
                [
                    json.dumps({"id": "N1", "kind": "breakthrough", "impact": "major", "line": "Musterstadt", "anchor": "Root", "text": "Confirmed 1712 baptism."}),
                    json.dumps({"id": "N2", "kind": "find", "impact": "find", "text": "False namesake."}),
                    json.dumps({"action": "retract", "retracted_id": "N2"}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        (self.root / ".cache/run-summaries/demo-run-1.json").write_text(
            json.dumps(
                {
                    "current": {
                        "captured_utc": self.now.isoformat(timespec="seconds"),
                        "combined_closed_pct": 88.0,
                        "line_a_closed_pct": 99.0,
                        "line_b_closed_pct": 77.0,
                        "direct_ancestors": 500,
                        "bio_portraits_covered": 20,
                        "bio_portraits_eligible": 80,
                        "ceilings_count": 120,
                        "evidence_files": 900,
                    },
                    "verdict": {"tier": "Strong", "grade": "A-", "summary": "Closed 3 registers."},
                    "deltas": {"direct_ancestors": 2, "people": 4, "bio_portraits": 1, "ceilings": 3, "evidence_files": 12},
                    "highlights_bullets": ["- Found 1712 baptism in Musterstadt."],
                    "wall_bullets": ["- Register gap 1680-1690."],
                    "needs_input_bullets": [],
                    "next_best_strike": "Check 1720 marriage register.",
                    "elapsed_hours": 2.5,
                    "active_hours": 2.1,
                    "markdown": "**Run health (2.5h wall / ~2.1h active, 4 waves, stop: Completed planned bands):** OK",
                }
            ),
            encoding="utf-8",
        )
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap = ops_status.collect_status(self.root, now=self.now)

        res = snap["results"]
        self.assertEqual(res["selected_run_id"], "demo-run-1")
        self.assertEqual([n["id"] for n in res["live_notes"]], ["N1"])
        self.assertEqual(res["summary"]["verdict_grade"], "A-")
        self.assertEqual(res["summary"]["stop_reason"], "Completed planned bands")
        self.assertEqual(res["summary"]["waves"], 4)
        self.assertEqual(res["summary"]["headline_metrics"]["combined_pct"], 88.0)

    def test_http_server_serves_endpoints_and_never_writes_under_site(self) -> None:
        before_site = sorted(p.relative_to(self.root / "site").as_posix() for p in (self.root / "site").rglob("*"))
        srv = ops_status.make_server(self.root, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=15) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(resp.read().decode("utf-8")), {"ok": True})
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=15) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertIn("banner", data)
                self.assertIn("results", data)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=15) as resp:
                self.assertEqual(resp.status, 200)
                html = resp.read().decode("utf-8")
                self.assertIn("<!doctype html>", html.lower())
                self.assertIn("/api/status", html)
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2)
        after_site = sorted(p.relative_to(self.root / "site").as_posix() for p in (self.root / "site").rglob("*"))
        self.assertEqual(before_site, after_site)

    def test_host_header_rebinding_protection_and_csp_and_unknown_run_404(self) -> None:
        srv = ops_status.make_server(self.root, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            # Foreign Host header must be rejected with 403 (DNS rebinding guard)
            req_evil = urllib.request.Request(f"http://127.0.0.1:{port}/api/status", headers={"Host": "evil.example"})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_evil, timeout=15)
            self.assertEqual(ctx.exception.code, 403)

            # Valid loopback request returns 200 with frame-ancestors CSP
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=15) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Security-Policy"), "frame-ancestors 'none'")

            # Unknown ?run= returns explicit 404 (never silently falls back)
            with self.assertRaises(urllib.error.HTTPError) as ctx404:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status?run=does-not-exist", timeout=15)
            self.assertEqual(ctx404.exception.code, 404)
            body = json.loads(ctx404.exception.read().decode("utf-8"))
            self.assertEqual(body["error"], "unknown_run")
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2)

    def test_non_loopback_requires_allow_remote_and_bearer_token(self) -> None:
        with self.assertRaises(ValueError):
            ops_status.make_server(self.root, host="0.0.0.0", port=0)
        with self.assertRaises(ValueError):
            ops_status.make_server(self.root, host="0.0.0.0", port=0, allow_remote=True, auth_token="")

        srv = ops_status.make_server(self.root, host="127.0.0.1", port=0, auth_token="secret-xyz")
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx_unauth:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=15)
            self.assertEqual(ctx_unauth.exception.code, 401)

            req_ok = urllib.request.Request(
                f"http://127.0.0.1:{port}/health",
                headers={"Authorization": "Bearer secret-xyz"},
            )
            with urllib.request.urlopen(req_ok, timeout=15) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2)

    def test_verify_live_and_corrupt_portal_json_never_show_all_clear(self) -> None:
        psp = self.root / "project/portal-status.json"
        for host in ("archion.de", "ancestry.com", "newspapers.com", "gpa.eastview.com"):
            portal_status.clear_cooldown(host, path=psp, now=self.now - timedelta(minutes=10))
        # Priority portal auth_expired >1h ago -> verify_live -> MUST NOT show all_clear
        portal_status.record_usage(
            "familysearch.org",
            queries=0,
            owner="agy-old",
            status="auth_expired",
            path=psp,
            now=self.now - timedelta(hours=3),
        )
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap = ops_status.collect_status(self.root, now=self.now)
        self.assertNotEqual(snap["banner"]["state"], "all_clear")
        self.assertEqual(snap["banner"]["state"], "action_needed")

        # Corrupt portal-status.json -> MUST surface portal_data_error / warning (never all_clear)
        psp.write_text("{corrupt json", encoding="utf-8")
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap_bad = ops_status.collect_status(self.root, now=self.now)
        self.assertNotEqual(snap_bad["banner"]["state"], "all_clear")
        self.assertTrue(any(item["kind"] == "portal_data_error" for item in snap_bad["banner"]["items"]))

    def test_malformed_jsonl_velocity_and_downtime_never_crash_collect(self) -> None:
        (self.root / ".cache/run-velocity.jsonl").write_text("123\n[]\n\"str\"\n{\"bad\": true}\n", encoding="utf-8")
        (self.root / ".cache/session-guard/downtime.jsonl").write_text("[]\n{\"ts_utc\": \"bad\", \"minutes\": \"NaN\"}\n", encoding="utf-8")
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap = ops_status.collect_status(self.root, now=self.now)
        self.assertIn("banner", snap)
        self.assertEqual(snap["system"]["downtime_7d"]["total_events"], 0)

    def test_heartbeat_list_waiting_and_preserve_run_id_and_only_if_active(self) -> None:
        s1 = ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="coord-run-1",
            phase="research",
            waiting_on_user=["Sign into portal A", "Confirm branch B"],
            now=self.now,
        )
        self.assertEqual(s1["waiting_on_user"], "Sign into portal A · Confirm branch B")

        # Worker heartbeat with preserve_run_id=True must NOT clobber coord-run-1
        s2 = ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="worker-sub-99",
            phase="research",
            preserve_run_id=True,
            only_if_active=True,
            now=self.now + timedelta(minutes=5),
        )
        self.assertEqual(s2["run_id"], "coord-run-1")

        # Complete the run, then ensure only_if_active=True never reopens it
        ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="coord-run-1",
            phase="completed",
            clear_waiting=True,
            now=self.now + timedelta(minutes=10),
        )
        s3 = ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="worker-late-1",
            phase="research",
            preserve_run_id=True,
            only_if_active=True,
            now=self.now + timedelta(minutes=15),
        )
        self.assertEqual(s3["phase"], "completed")
        self.assertEqual(s3["run_id"], "coord-run-1")

    def test_completed_run_freezes_elapsed_and_overdue_timed_run_preserves_negative_remaining(self) -> None:
        (self.root / ".cache/run-summaries/done-run.json").write_text(
            json.dumps(
                {
                    "current": {"captured_utc": (self.now - timedelta(hours=5)).isoformat(timespec="seconds")},
                    "verdict": {"tier": "Strong", "grade": "A", "summary": "Closed."},
                    "deltas": {"direct_ancestors": 3, "people": 5, "bio_portraits": 1, "ceilings": 2, "evidence_files": 9},
                    "elapsed_hours": 1.5,
                    "active_hours": 1.2,
                }
            ),
            encoding="utf-8",
        )
        ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="done-run",
            phase="completed",
            started_utc=(self.now - timedelta(hours=8)).isoformat(timespec="seconds"),
            now=self.now - timedelta(hours=6),
        )
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap = ops_status.collect_status(self.root, now=self.now)
        # Elapsed must be frozen at archived 1.5h = 90.0m, NOT 8h = 480.0m
        self.assertAlmostEqual(snap["run"]["elapsed_minutes"], 90.0)
        self.assertEqual(snap["run"]["deltas"]["bio_ancestors_delta"], 3)
        self.assertEqual(snap["run"]["deltas"]["people_delta"], 5)

        # Overdue timed run preserves negative remaining_minutes
        ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="timed-overdue",
            phase="research",
            started_utc=(self.now - timedelta(hours=2)).isoformat(timespec="seconds"),
            planned_end_utc=(self.now - timedelta(minutes=15)).isoformat(timespec="seconds"),
            now=self.now - timedelta(minutes=1),
        )
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap_over = ops_status.collect_status(self.root, now=self.now)
        self.assertEqual(snap_over["run"]["clock_mode"], "timed")
        self.assertAlmostEqual(snap_over["run"]["remaining_minutes"], -15.0)

    def test_perspective_binding_ignores_dict_key_order(self) -> None:
        perspectives = [
            {"id": "p_alpha", "label": "Alpha"},
            {"id": "p_beta", "label": "Beta"},
        ]
        # Deliberately put p_beta before p_alpha in JSON dict
        cur = {
            "perspectives": {
                "p_beta": {"closed_pct": 64.2},
                "p_alpha": {"closed_pct": 91.8},
            }
        }
        la, pa, lb, pb = ops_status._extract_perspective_lines(cur, perspectives)
        self.assertEqual((la, pa, lb, pb), ("Alpha", 91.8, "Beta", 64.2))

    def test_stale_while_revalidate_coalesces_concurrent_queue_refreshes(self) -> None:
        collector = ops_status.OpsStatusCollector(self.root)
        calls = 0
        done = threading.Event()

        def slow_occ_plan(_root: Path) -> dict:
            nonlocal calls
            calls += 1
            time.sleep(0.15)
            done.set()
            return {
                "active_pending_deltas": 7,
                "needs_blind_review_count": 1,
                "held_count": 1,
                "conflict_free_singleton_count": 6,
            }

        # Seed an expired queue cache entry so SWR returns stale immediately and coalesces bg refresh
        collector._queue_cache = (
            0.0,
            {"unintegrated_actionable": 2, "held_for_review": 0, "held_total": 0, "singletons": 2, "source_age_sec": 0.0},
        )
        with mock.patch.object(blackboard, "build_live_occ_plan", side_effect=slow_occ_plan):
            t0 = time.monotonic()
            q1, _ = collector._get_queue(time.time())
            q2, _ = collector._get_queue(time.time())
            elapsed = time.monotonic() - t0
            self.assertEqual(q1["unintegrated_actionable"], 2)
            self.assertEqual(q2["unintegrated_actionable"], 2)
            self.assertLess(elapsed, 0.1)
            self.assertTrue(done.wait(timeout=2.0))
            time.sleep(0.05)
            self.assertEqual(calls, 1)
            q3, _ = collector._get_queue(time.time())
            self.assertEqual(q3["unintegrated_actionable"], 7)

    def test_collect_status_read_only_does_not_unlink_expired_awake_json(self) -> None:
        awake_file = self.root / ".cache/session-guard/awake.json"
        awake_file.write_text(
            json.dumps(
                {
                    "caffeinate_pid": 999999,
                    "run_id": "expired-run",
                    "started_utc": (self.now - timedelta(hours=20)).isoformat(timespec="seconds"),
                    "expires_utc": (self.now - timedelta(hours=4)).isoformat(timespec="seconds"),
                }
            ),
            encoding="utf-8",
        )
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with (
            mock.patch.object(session_guard, "power_status", return_value=ac_pwr),
            mock.patch.object(session_guard, "_pid_is_alive", return_value=False),
        ):
            snap = ops_status.collect_status(self.root, now=self.now)
        self.assertFalse(snap["system"]["sleep_guard"]["active"])
        self.assertTrue(awake_file.exists())

    def test_ensure_server_and_stop_server_lifecycle(self) -> None:
        # Pick an ephemeral free loopback port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        res1 = ops_status.ensure_server(self.root, host="127.0.0.1", port=port, wait_seconds=25.0)
        try:
            self.assertTrue(res1["ok"], f"ensure_server failed: {res1}")
            self.assertFalse(res1["already_running"])
            self.assertEqual(res1["url"], f"http://127.0.0.1:{port}/")

            # Second ensure_server is idempotent
            res2 = ops_status.ensure_server(self.root, host="127.0.0.1", port=port, wait_seconds=2.0)
            self.assertTrue(res2["ok"])
            self.assertTrue(res2["already_running"])
        finally:
            stopped = ops_status.stop_server(self.root)
            self.assertTrue(stopped["stopped"])
            self.assertIsNotNone(stopped["terminated_pid"])

    def test_readonly_blackboard_never_writes_checkpoint_and_preserves_lease_age(self) -> None:
        bb_file = self.root / ".cache/nexus-blackboard.jsonl"
        lines = []
        # Exceed 16 KB checkpoint threshold to prove readonly=True never creates checkpoint files
        for i in range(120):
            lines.append(
                json.dumps(
                    {
                        "kind": "lease",
                        "unit_id": f"old-{i}",
                        "service": "codex",
                        "run_id": "run-old",
                        "person_id": f"person{i}",
                        "archival_id": "ARCH-1",
                        "band": f"p.{i}",
                        "released": True,
                        "ts_utc": (self.now - timedelta(hours=3)).isoformat(timespec="seconds"),
                        "expires_utc": (self.now - timedelta(hours=2)).isoformat(timespec="seconds"),
                        "clock": [i + 1, f"old-{i}"],
                    }
                )
            )
        lines.append(
            json.dumps(
                {
                    "kind": "lease",
                    "unit_id": "live-1",
                    "service": "agy",
                    "run_id": "run-live",
                    "person_id": "branchAlpha",
                    "archival_id": "ARCHION-99",
                    "band": "1750-1770",
                    "released": False,
                    "ts_utc": (self.now - timedelta(minutes=8)).isoformat(timespec="seconds"),
                    "expires_utc": (self.now + timedelta(minutes=30)).isoformat(timespec="seconds"),
                    "clock": [999, "run-live"],
                }
            )
        )
        bb_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertGreater(bb_file.stat().st_size, 16384)

        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap = ops_status.collect_status(self.root, now=self.now)

        # Must NEVER write checkpoint or probe files on disk
        self.assertFalse((self.root / ".cache/nexus-blackboard.checkpoint.json").exists())
        self.assertFalse((self.root / ".git/nexus-blackboard.checkpoint.json").exists())
        self.assertFalse((self.root / ".git/.bb-write-probe").exists())
        leases = snap["agents"]["active_leases"]
        self.assertEqual(len(leases), 1)
        self.assertEqual(leases[0]["service"], "antigravity")
        self.assertIsNotNone(leases[0]["age_minutes"])
        self.assertAlmostEqual(leases[0]["age_minutes"], 8.0, delta=0.2)

    def test_multi_signal_liveness_suppresses_false_stale_heartbeat_warning(self) -> None:
        psp = self.root / "project/portal-status.json"
        for host in ("archion.de", "familysearch.org", "ancestry.com", "newspapers.com", "gpa.eastview.com"):
            portal_status.clear_cooldown(host, path=psp, now=self.now - timedelta(minutes=5))
        # Active FamilySearch session started 4m ago
        raw = json.loads(psp.read_text(encoding="utf-8"))
        raw["portals"]["familysearch.org"]["active_session"] = {
            "owner": "agy-run-live-w4",
            "service": "agy",
            "started_utc": (self.now - timedelta(minutes=4)).isoformat(timespec="seconds"),
            "expires_utc": (self.now + timedelta(minutes=40)).isoformat(timespec="seconds"),
            "planned_queries": 50,
        }
        psp.write_text(json.dumps(raw), encoding="utf-8")
        # Coordinator heartbeat is 30m old, but portal session is 4m old
        ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="run-live",
            phase="research",
            wave=4,
            now=self.now - timedelta(minutes=30),
        )
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap = ops_status.collect_status(self.root, now=self.now)

        self.assertFalse(snap["run"]["heartbeat_stale"])
        self.assertAlmostEqual(snap["run"]["last_activity_age_minutes"], 4.0, delta=0.2)
        self.assertEqual(snap["run"]["last_activity_source"], "FamilySearch session")
        self.assertEqual(snap["banner"]["state"], "all_clear")

    def test_velocity_includes_zeros_and_separates_cohorts(self) -> None:
        rows = [
            {"run_id": "r1", "resolved_per_hour": 0.0, "active_hours": 1.0, "metric": "frontier_v2"},
            {"run_id": "r2", "resolved_per_hour": 0.0, "active_hours": 2.0, "metric": "frontier_v2"},
            {"run_id": "r3", "resolved_per_hour": 0.0, "active_hours": 1.5, "metric": "frontier_v2"},
            {"run_id": "r4", "resolved_per_hour": 1.2, "active_hours": 2.0, "metric": "frontier_v2"},
            {"run_id": "r5", "leaves_per_hour": 2.0, "active_hours": 1.0},
            {"run_id": "r6", "leaves_per_hour": 0.0, "active_hours": 1.0},
        ]
        (self.root / ".cache/run-velocity.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap = ops_status.collect_status(self.root, now=self.now)
        vel = snap["run"]["velocity"]
        self.assertTrue(vel["available"])
        self.assertEqual(vel["total_runs"], 6)
        self.assertEqual(vel["zero_runs"], 4)
        self.assertEqual(vel["positive_runs"], 2)
        self.assertEqual(vel["cohorts"]["frontier_v2"]["count"], 4)
        self.assertEqual(vel["cohorts"]["legacy"]["count"], 2)

    def test_historical_run_selection_does_not_overwrite_live_banner(self) -> None:
        psp = self.root / "project/portal-status.json"
        for host in ("archion.de", "familysearch.org", "ancestry.com", "newspapers.com", "gpa.eastview.com"):
            portal_status.clear_cooldown(host, path=psp, now=self.now - timedelta(minutes=5))
        (self.root / ".cache/run-summaries/old-run.json").write_text(
            json.dumps(
                {
                    "current": {"captured_utc": (self.now - timedelta(days=3)).isoformat(timespec="seconds"), "combined_closed_pct": 70.0},
                    "verdict": {"tier": "Low-Yield", "grade": "C-", "summary": "Old summary."},
                    "deltas": {"direct_ancestors": 0, "people": 0},
                }
            ),
            encoding="utf-8",
        )
        ops_status.write_heartbeat(archive_root=self.root, run_id="live-run", phase="research", wave=2, now=self.now - timedelta(minutes=2))
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap = ops_status.collect_status(self.root, selected_run="old-run", now=self.now)

        self.assertEqual(snap["run"]["run_id"], "live-run")
        self.assertTrue(snap["run"]["active"])
        self.assertEqual(snap["results"]["selected_run_id"], "old-run")
        self.assertNotIn("old-run", snap["banner"]["subline"])

    def test_active_run_on_battery_with_sleep_guard_raises_sleep_risk_warning(self) -> None:
        psp = self.root / "project/portal-status.json"
        for host in ("archion.de", "familysearch.org", "ancestry.com", "newspapers.com", "gpa.eastview.com"):
            portal_status.clear_cooldown(host, path=psp, now=self.now - timedelta(minutes=5))
        (self.root / ".cache/session-guard/awake.json").write_text(
            json.dumps(
                {
                    "caffeinate_pid": 999999,
                    "run_id": "run-batt",
                    "started_utc": self.now.isoformat(timespec="seconds"),
                    "expires_utc": (self.now + timedelta(hours=12)).isoformat(timespec="seconds"),
                }
            ),
            encoding="utf-8",
        )
        ops_status.write_heartbeat(archive_root=self.root, run_id="run-batt", phase="research", wave=1, now=self.now - timedelta(minutes=2))
        high_batt = {"supported": True, "on_ac": False, "battery_pct": 85, "charging": False, "warning": "On battery."}
        with (
            mock.patch.object(session_guard, "power_status", return_value=high_batt),
            mock.patch.object(session_guard, "_pid_is_alive", return_value=True),
        ):
            snap_high = ops_status.collect_status(self.root, now=self.now)
        self.assertEqual(snap_high["banner"]["state"], "all_clear")
        self.assertTrue(snap_high["system"]["sleep_guard"]["battery_risk"])

        low_batt = {"supported": True, "on_ac": False, "battery_pct": 20, "charging": False, "warning": None}
        with (
            mock.patch.object(session_guard, "power_status", return_value=low_batt),
            mock.patch.object(session_guard, "_pid_is_alive", return_value=True),
        ):
            snap = ops_status.collect_status(self.root, now=self.now)
        self.assertEqual(snap["banner"]["state"], "warning")
        self.assertTrue(any(it["kind"] == "battery_sleep_risk" for it in snap["banner"]["items"]))
        self.assertTrue(snap["system"]["sleep_guard"]["battery_risk"])

    def test_viz_shows_priority_line_added_after_latest_summary(self) -> None:
        cfg = {
            "secondary_roots": [
                {"id": "oldLine", "root_id": "oldRoot", "name": "Old", "priority_line": True},
                {"id": "newLine", "root_id": "newRoot", "name": "New", "priority_line": True},
                {"id": "quietLine", "root_id": "quietRoot", "name": "Quiet"},
            ]
        }
        (self.root / "family").mkdir(exist_ok=True)
        (self.root / "family/tree.json").write_text(
            json.dumps(
                {
                    "people": [{"id": i} for i in ("oldRoot", "newRoot", "quietRoot", "parentA", "parentB")],
                    "relationships": [
                        {"type": "parent", "child": "newRoot", "parent": "parentA"},
                        {"type": "parent", "child": "newRoot", "parent": "parentB"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        (self.root / "project/frontier-ceilings.json").write_text(
            json.dumps({"ceilings": [{"person_id": "parentB", "state": "offline_wall"}]}), encoding="utf-8"
        )
        rows = ops_status.ops_status_viz._unmeasured_priority_lines(self.root, cfg, {"oldLine"})
        self.assertEqual([r["id"] for r in rows], ["newLine"])
        self.assertEqual((rows[0]["ancestors"], rows[0]["open_leaves"]), (2, 1))
        self.assertIsNone(rows[0]["closed_pct"])

    def test_viz_endpoint_returns_lineage_runway_portraits_campaign_geo(self) -> None:
        (self.root / "archive.config.json").write_text(
            json.dumps(
                {
                    "archive": {"title": "Test Archive"},
                    "perspectives": [{"id": "perspA", "label": "Alpha"}, {"id": "perspB", "label": "Beta"}],
                    "secondary_roots": [{"id": "secLine1", "root_id": "secRoot1", "name": "SecLine", "lineage_type": "step_family"}],
                    "worlds": [{"id": "region1", "name": "Region One", "short": "Region One", "country": "Central Europe", "side": "perspB", "color": "#42c478"}],
                    "anchor_labels": {"legalAnchor1": {"anchor": "Legal parent", "world": "region1", "lineage": "adoptive_legal"}},
                }
            ),
            encoding="utf-8",
        )
        (self.root / ".cache/run-summaries/r1.json").write_text(
            json.dumps(
                {
                    "current": {
                        "captured_utc": "2026-12-27T12:00:00+00:00",
                        "combined_closed_pct": 85.0,
                        "perspectives": [{"id": "perspA", "label": "Alpha", "closed_pct": 99.0}, {"id": "perspB", "label": "Beta", "closed_pct": 71.0}],
                        "direct_ancestors": 1000,
                        "bio_portraits_covered": 21,
                        "bio_portraits_eligible": 96,
                        "ceilings_count": 500,
                        "ceilings_by_state": {"historical_floor": 200, "offline_wall": 250, "online_exhausted": 50},
                        "evidence_files": 40000,
                        "bio_ggps": [
                            {"id": "branchAlpha", "name": "Branch Alpha", "short_name": "Branch Alpha", "side": "perspB", "closed_pct": 36.8, "hard_closed_pct": 36.8, "soft_exhausted_pct": 0.0, "needs_proof_pct": 10.0, "open_pct": 53.2, "open_leaves": 48, "needs_proof": 9, "walls_closed_leaves": 20, "ancestors": 126, "avg_gen": 7.0, "max_gen": 13, "earliest_year": 1628}
                        ],
                        "inlaw_lines": [
                            {"id": "secLine1", "name": "SecLine", "short_name": "SecLine", "closed_pct": 0.4, "hard_closed_pct": 0.0, "soft_exhausted_pct": 0.4, "needs_proof_pct": 20.4, "open_pct": 79.1, "open_leaves": 109, "needs_proof": 22, "walls_closed_leaves": 16, "ancestors": 264, "avg_gen": 6.1, "max_gen": 22, "earliest_year": 1460}
                        ],
                    },
                    "verdict": {"tier": "Strong", "grade": "A"},
                    "deltas": {"direct_ancestors": 5, "ceilings": 10, "evidence_files": 50},
                }
            ),
            encoding="utf-8",
        )
        (self.root / "project/progress-history.jsonl").write_text(
            json.dumps({"date": "2026-12-27", "people": 5000, "perspa_closed_pct": 99.0, "perspb_closed_pct": 71.0}) + "\n",
            encoding="utf-8",
        )
        (self.root / "site/places.json").write_text(
            json.dumps({"places": [{"id": "muster", "name": "Musterstadt", "modern": "Musterstadt", "region": "Central Europe", "setting": "region1", "lat": 51.0, "lon": 10.0}]}),
            encoding="utf-8",
        )
        srv = ops_status.make_server(self.root, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=15) as r1:
                st = json.loads(r1.read().decode("utf-8"))
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/viz", timeout=15) as r2:
                self.assertEqual(r2.status, 200)
                vz = json.loads(r2.read().decode("utf-8"))
            self.assertEqual(st["viz_version"], vz["viz_version"])
            self.assertEqual(len(vz["lineage"]["bio_lines"]), 1)
            self.assertEqual(len(vz["lineage"]["priority_lines"]), 1)
            self.assertEqual(len(vz["lineage"]["adoptive_legal_anchors"]), 1)
            self.assertEqual(vz["archion_runway"]["open_bio_leaves"], 48)
            self.assertIsNone(vz["archion_runway"]["daily_cap"])
            self.assertEqual(vz["portraits"]["bio_covered"], 21)
            self.assertEqual(len(vz["geography"]["places"]), 1)
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2)

    def test_worker_registry_lifecycle_and_person_to_line_resolution(self) -> None:
        (self.root / "archive.config.json").write_text(
            json.dumps(
                {
                    "archive": {"title": "Test Archive"},
                    "perspectives": [{"id": "perspA", "label": "Alpha"}, {"id": "perspB", "label": "Beta"}],
                    "secondary_roots": [
                        {
                            "id": "secLine1",
                            "root_id": "secRoot1",
                            "name": "SecLine",
                            "family_group_label": "Sec Group",
                            "lineage_type": "step_family",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        (self.root / ".cache/run-summaries/r1.json").write_text(
            json.dumps(
                {
                    "current": {
                        "captured_utc": self.now.isoformat(timespec="seconds"),
                        "bio_ggps": [
                            {"id": "branchAlpha", "name": "Branch Alpha", "short_name": "Branch Alpha", "side": "perspB"}
                        ],
                    }
                }
            ),
            encoding="utf-8",
        )
        (self.root / "family/tree.json").write_text(
            json.dumps(
                {
                    "root": "perspB",
                    "people": [
                        {"id": "branchAlpha", "name": "Branch Alpha"},
                        {"id": "ancestorLeaf", "name": "Ancestor Leaf"},
                        {"id": "secRoot1", "name": "Sec Root"},
                        {"id": "secAncestor", "name": "Sec Ancestor"},
                    ],
                    "relationships": [
                        {"child": "branchAlpha", "parent": "ancestorLeaf", "type": "parent", "status": "verified"},
                        {"child": "secRoot1", "parent": "secAncestor", "type": "parent", "status": "verified"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        ac_pwr = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with (
            mock.patch.object(session_guard, "power_status", return_value=ac_pwr),
            mock.patch.object(session_guard, "_pid_is_alive", side_effect=lambda p: p == 11111),
        ):
            ops_status.register_worker(
                "claude-w1",
                archive_root=self.root,
                provider="claude",
                model="claude-sonnet",
                role="workhorse",
                plane=2,
                task="Ceiling closure sweep",
                person_id="ancestorLeaf",
                pid=11111,
                now=self.now - timedelta(minutes=3),
            )
            ops_status.register_worker(
                "codex-dead",
                archive_root=self.root,
                provider="codex",
                model="codex-sol",
                role="verifier",
                plane=4,
                task="Dead verifier",
                person_id="secAncestor",
                pid=22222,
                now=self.now - timedelta(minutes=5),
            )
            # Recent contribution directory for secondary line
            cdir = self.root / "research/contributions/run-w1-codex-secAncestor"
            cdir.mkdir(parents=True, exist_ok=True)
            (cdir / "report.md").write_text("# Report\n", encoding="utf-8")

            snap = ops_status.collect_status(self.root, now=self.now)

        fleet = snap["fleet"]
        self.assertEqual(fleet["running_count"], 1)
        thr = fleet["threads"][0]
        self.assertEqual(thr["worker_id"], "claude-w1")
        self.assertEqual(thr["person_name"], "Ancestor Leaf")
        self.assertEqual(thr["line_id"], "branchAlpha")
        self.assertEqual(thr["line_label"], "Branch Alpha")
        self.assertEqual(thr["side_label"], "Beta")
        self.assertEqual(thr["kinship"], "biological")
        self.assertTrue(any(r["line_id"] == "secLine1" and r["kinship"] == "step_family" for r in fleet["recent_35m"]))

        # Finish live worker -> moves to recent_35m and running_count drops to 0
        ops_status.finish_worker("claude-w1", archive_root=self.root, status="done", now=self.now)
        with mock.patch.object(session_guard, "power_status", return_value=ac_pwr):
            snap2 = ops_status.collect_status(self.root, now=self.now)
        self.assertEqual(snap2["fleet"]["running_count"], 0)
        self.assertTrue(any(r["id"] == "claude-w1" and r["stage"] == "done" for r in snap2["fleet"]["recent_35m"]))

    def test_progressive_down_backoff_and_reset(self) -> None:
        self.assertAlmostEqual(portal_status._down_cooldown_hours(1) * 60.0, 5.0)
        self.assertAlmostEqual(portal_status._down_cooldown_hours(2) * 60.0, 15.0)
        self.assertAlmostEqual(portal_status._down_cooldown_hours(3) * 60.0, 45.0)
        self.assertAlmostEqual(portal_status._down_cooldown_hours(4) * 60.0, 120.0)
        self.assertAlmostEqual(portal_status._down_cooldown_hours(9) * 60.0, 120.0)

        psp = self.root / "project/portal-status.json"
        r1 = portal_status.set_portal("familysearch.org", "down", note="HTTP 503 blip", path=psp)
        self.assertEqual(r1["consecutive_down_hits"], 1)
        r2 = portal_status.set_portal("familysearch.org", "down", note="HTTP 503 again", path=psp)
        self.assertEqual(r2["consecutive_down_hits"], 2)
        rok = portal_status.set_portal("familysearch.org", "ok", note="Recovered", path=psp)
        self.assertEqual(rok["consecutive_down_hits"], 0)
        self.assertNotIn("cooldown_until_utc", rok)

    def test_browser_owner_labels_and_auto_retry_info_banner(self) -> None:
        self.assertEqual(
            ops_status.format_browser_owner("antigravity"),
            "the Antigravity browser pane (Gemini)",
        )
        self.assertEqual(ops_status.format_browser_owner("codex"), "the Codex Chrome profile")
        for name in ("claude", "chrome", "desktop"):
            self.assertEqual(ops_status.format_browser_owner(name), "your regular Chrome (used by Claude)")

        psp = self.root / "project/portal-status.json"
        for orig in ("archion.de", "ancestry.com", "newspapers.com", "gpa.eastview.com"):
            portal_status.clear_cooldown(orig, path=psp, now=self.now - timedelta(minutes=5))
        portal_status.set_portal("familysearch.org", "down", note="HTTP 503", path=psp)
        # Re-read using a `now` right after set_portal so cooldown is active
        now_live = datetime.now(timezone.utc)
        snap = ops_status.collect_status(self.root, now=now_live)
        self.assertEqual(snap["banner"]["state"], "all_clear")
        info_items = [i for i in snap["banner"]["items"] if i["severity"] == "info"]
        self.assertTrue(any("upstream error" in i["title"].lower() and "no action needed" in i["badge"].lower() for i in info_items))

        portal_status.set_portal("familysearch.org", "auth_expired", note="Sign-in wall", path=psp)
        snap_auth = ops_status.collect_status(self.root, now=datetime.now(timezone.utc))
        self.assertEqual(snap_auth["banner"]["state"], "action_needed")
        fs_action = [i for i in snap_auth["banner"]["items"] if i["severity"] == "action" and i["origin"] == "familysearch.org"]
        self.assertEqual(len(fs_action), 1)
        self.assertIn("the Antigravity browser pane (Gemini)", fs_action[0]["detail"])

    def test_results_endpoint_and_ack_signin_loopback(self) -> None:
        # Seed baseline + new person + run notes + integrated delta
        run_id = "test-run-20261229"
        (self.root / ".cache/current-run").write_text(run_id, encoding="utf-8")
        baseline = {
            "captured_utc": "2026-12-29T10:00:00+00:00",
            "combined_closed_pct": 85.0,
            "people_count": 1,
            "direct_ancestors": 1,
            "portraits_count": 0,
            "perspectives": [
                {"id": "perspA", "label": "Alpha", "closed_pct": 98.0, "direct_ancestors": 1},
                {"id": "perspB", "label": "Beta", "closed_pct": 72.0, "direct_ancestors": 0},
            ],
            "inlaw_lines": [
                {"id": "secLine1", "short_name": "SecLine", "closed_pct": 1.0, "ancestors": 10, "open_leaves": 5, "needs_proof": 2}
            ],
            "snapshot_ids": {"people": ["p1"], "portraits": []},
        }
        (self.root / f".cache/run-baselines/{run_id}.json").write_text(json.dumps(baseline), encoding="utf-8")
        tree = {
            "root": "p1",
            "people": [
                {"id": "p1", "name": "Existing Person"},
                {
                    "id": "p2",
                    "name": "Johann Muster",
                    "branch": "Musterstadt",
                    "events": [{"type": "birth", "date": "1737", "place": "Musterstadt, Region One"}],
                    "sources": ["S1"],
                },
            ],
            "relationships": [],
        }
        (self.root / "family/tree.json").write_text(json.dumps(tree), encoding="utf-8")
        (self.root / "family/sources.json").write_text(json.dumps({"sources": [{"id": "S1"}]}), encoding="utf-8")
        (self.root / f".cache/run-notes/{run_id}.jsonl").write_text(
            json.dumps({"id": "n1", "ts_utc": "2026-12-29T11:00:00+00:00", "kind": "breakthrough", "text": "Found Musterstadt baptism!"}) + "\n",
            encoding="utf-8",
        )
        cdir = self.root / "research/contributions/demo-w1"
        cdir.mkdir(parents=True, exist_ok=True)
        (cdir / ".integrated.json").write_text(
            json.dumps(
                {
                    "integrated_date": "2026-12-29",
                    "reviewer": "Claude (opus)",
                    "added_people": ["p2"],
                    "added_sources": ["S1"],
                    "added_coverage": [],
                    "operation_counts": {"add_relationships": 1},
                }
            ),
            encoding="utf-8",
        )
        (cdir / "proposed-delta.json").write_text(
            json.dumps(
                {
                    "add_relationships": [
                        {"type": "parent", "parent": "p1", "child": "p2", "status": "documented", "sources": ["S1"]}
                    ]
                }
            ),
            encoding="utf-8",
        )
        psp = self.root / "project/portal-status.json"
        for orig in ("archion.de", "ancestry.com", "newspapers.com", "gpa.eastview.com"):
            portal_status.clear_cooldown(orig, path=psp)
        portal_status.set_portal("familysearch.org", "auth_expired", note="Needs login", path=psp)

        srv = ops_status.make_server(self.root, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # GET /results returns HTML 200
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/results", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                html = resp.read().decode("utf-8")
                for view in ("now", "lines", "runs", "system"):
                    self.assertIn(f'data-view="{view}"', html)

            # GET /api/results.json returns baseline-to-now diffs
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/results.json", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["headline"]["people_added"], 1)
                self.assertEqual(data["headline"]["sources_added"], 1)
                self.assertEqual(data["headline"]["proof_upgrades_count"], 1)
                self.assertEqual(data["headline"]["deltas_merged"], 1)
                self.assertEqual(len(data["highlights"]), 1)
                self.assertEqual(data["new_people_count"], 1)
                self.assertEqual(data["new_people_groups"][0]["people"][0]["name"], "Johann Muster")

            # Reject cross-origin POST /api/portal/ack-signin
            req_bad_orig = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/portal/ack-signin",
                data=json.dumps({"origin": "familysearch.org"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_bad_orig, timeout=5)
            self.assertEqual(ctx.exception.code, 403)

            # Reject unknown portal origin
            req_bad_portal = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/portal/ack-signin",
                data=json.dumps({"origin": "unknown.example"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(req_bad_portal, timeout=5)
            self.assertEqual(ctx2.exception.code, 400)

            # Valid POST /api/portal/ack-signin clears action_needed immediately
            req_ok = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/portal/ack-signin",
                data=json.dumps({"origin": "familysearch.org"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_ok, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                ack = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(ack["ok"])
                self.assertEqual(ack["status"], "auth_recheck")
                self.assertIn("user_signed_in_utc", ack)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
                self.assertNotEqual(st["banner"]["state"], "action_needed")
                self.assertTrue(any("Sign-in reported" in i["title"] for i in st["banner"]["items"]))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_run_not_finished_while_portal_lease_or_sleep_guard_active(self) -> None:
        psp = self.root / "project/portal-status.json"
        for orig in ("archion.de", "familysearch.org", "ancestry.com", "newspapers.com", "gpa.eastview.com"):
            portal_status.clear_cooldown(orig, path=psp, now=self.now - timedelta(minutes=5))
        ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="midrun-20261229",
            phase="completed",
            note="Mid-run checkpoint",
            now=self.now,
        )

        # No portal lock, no lease, no sleep guard -> genuinely finished
        s_idle = ops_status.collect_status(self.root, now=self.now)
        self.assertFalse(s_idle["run"]["active"])
        self.assertTrue(s_idle["run"]["finished"])

        # Active sleep guard for the run -> NOT finished
        with mock.patch.object(
            session_guard,
            "awake_status",
            return_value={"active": True, "run_id": "midrun-20261229", "caffeinate_pid": 12345},
        ):
            s_sg = ops_status.collect_status(self.root, now=self.now)
        self.assertTrue(s_sg["run"]["active"])
        self.assertFalse(s_sg["run"]["finished"])

        # Active blackboard lease -> NOT finished
        blackboard.lease_unit(
            archival_id="TEST-UNIT-1",
            service="codex",
            run_id="midrun-20261229",
            root=self.root,
            now=self.now,
        )
        s_lease = ops_status.collect_status(self.root, now=self.now)
        self.assertTrue(s_lease["run"]["active"])
        self.assertFalse(s_lease["run"]["finished"])

    def test_ui_template_privacy_a11y_and_operational_contracts(self) -> None:
        from genealogy_harness.engine import ops_status_results, ops_status_ui

        html = ops_status_ui.STATUS_PAGE_HTML
        # Archive-agnostic & privacy-clean: no hardcoded personal names or stale run counts
        self.assertNotIn("48 Run Closeouts", html)
        self.assertNotIn("48 archived runs", html)
        self.assertNotIn("Nov 27+", html)
        # Core accessibility, security, and live-run resilience hooks
        self.assertIn('class="skip-link"', html)
        self.assertIn("function safeColor(", html)
        self.assertIn("function safeSection(", html)
        self.assertIn("BG_POLL_MS", html)
        self.assertIn("state.detailsOpen", html)
        self.assertIn("proof_upgrades_total", html)
        self.assertIn("data-swim-hours", html)
        self.assertIn("parseResultsQuery", html)
        self.assertIn('id="drawer"', html)
        self.assertIn('id="cmdk-dialog"', html)
        self.assertNotIn("el.click()", html)

        # Verify embedded JS syntax when Node is available
        import re
        import shutil
        import subprocess

        node_bin = shutil.which("node")
        if node_bin:
            m = re.search(r"<script>([\s\S]*)</script>", html)
            self.assertIsNotNone(m)
            js_path = self.root / "ops_status_check.js"
            js_path.write_text(m.group(1), encoding="utf-8")
            proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"Embedded JS syntax error:\n{proc.stderr}")

        # Config-driven results grouping & perspective bio_splits
        (self.root / "archive.config.json").write_text(
            json.dumps(
                {
                    "archive": {"title": "Generic Test Archive"},
                    "perspectives": [
                        {"id": "pAlpha", "label": "Alpha"},
                        {"id": "pBeta", "label": "Beta"},
                    ],
                    "worlds": [{"id": "region1", "short": "North Valley", "side": "pAlpha"}],
                }
            ),
            encoding="utf-8",
        )
        (self.root / ".cache/current-run").write_text("cfg-run-1", encoding="utf-8")
        (self.root / ".cache/run-baselines/cfg-run-1.json").write_text(
            json.dumps(
                {
                    "captured_utc": "2026-12-29T08:00:00+00:00",
                    "people_count": 1,
                    "perspectives": [
                        {"id": "pAlpha", "label": "Alpha", "closed_pct": 80.0, "direct_ancestors": 10},
                        {"id": "pBeta", "label": "Beta", "closed_pct": 70.0, "direct_ancestors": 20},
                    ],
                    "snapshot_ids": {"people": ["p1"]},
                }
            ),
            encoding="utf-8",
        )
        (self.root / ".cache/run-summaries/cfg-run-1.json").write_text(
            json.dumps(
                {
                    "current": {
                        "captured_utc": "2026-12-29T10:00:00+00:00",
                        "perspectives": [
                            {"id": "pAlpha", "label": "Alpha", "closed_pct": 82.0, "direct_ancestors": 12},
                            {"id": "pBeta", "label": "Beta", "closed_pct": 71.0, "direct_ancestors": 21},
                        ],
                    }
                }
            ),
            encoding="utf-8",
        )
        (self.root / "family/tree.json").write_text(
            json.dumps(
                {
                    "root": "p1",
                    "people": [
                        {"id": "p1", "name": "Existing Root"},
                        {"id": "p2", "name": "Anna Example", "branch": "north-valley", "events": [{"type": "birth", "date": "1810", "place": "North Valley"}]},
                    ],
                    "relationships": [],
                }
            ),
            encoding="utf-8",
        )
        payload = ops_status_results.build_results_payload(self.root, run_id="cfg-run-1", now=self.now)
        self.assertEqual(payload["archive_title"], "Generic Test Archive")
        self.assertEqual(payload["new_people_groups"][0]["label"], "Alpha — North Valley")
        self.assertEqual(
            payload["headline"]["bio_splits"],
            [{"id": "pAlpha", "label": "Alpha", "added": 2}, {"id": "pBeta", "label": "Beta", "added": 1}],
        )
        self.assertIn("proof_upgrades_total", payload)
        self.assertIn("ceilings_advanced_total", payload)

    def test_browser_lock_and_lease_for_same_site_count_as_one_worker(self) -> None:
        psp = self.root / "project/portal-status.json"
        for origin in ("ancestry.com", "newspapers.com"):
            portal_status.start_session(origin, owner="antigravity-pair-run", planned_queries=20, path=psp, now=self.now)
        for unit in ("ancestry:sample-roll", "newspapers:sample-weekly"):
            blackboard.lease_unit(archival_id=unit, service="antigravity", run_id="pair-run", root=self.root, now=self.now)
        threads = ops_status.collect_status(self.root, now=self.now)["fleet"]["threads"]
        self.assertEqual(sorted(t["unit"] for t in threads), ["ancestry:sample-roll", "newspapers:sample-weekly"])

    def test_notes_match_lines_on_whole_surnames_only(self) -> None:
        from genealogy_harness.engine.ops_status_viz import _match_line_id

        lines = [{"id": "annaExample", "short_name": "Anna Example"}, {"id": "bf", "short_name": "Unknown parent (theory)"}]
        self.assertIsNone(_match_line_id({"text": "Hannah Muster and her parent Anna"}, lines))
        self.assertEqual(_match_line_id({"text": "Found the Example baptism"}, lines), "annaExample")

    def test_finished_run_totals_come_from_its_own_closeout_not_todays_tree(self) -> None:
        from genealogy_harness.engine import ops_status_results

        (self.root / ".cache/run-baselines/old-run.json").write_text(
            json.dumps({"captured_utc": "2026-12-20T08:00:00+00:00", "people_count": 1, "portraits_count": 0, "snapshot_ids": {"people": ["p1"]}}), encoding="utf-8"
        )
        (self.root / ".cache/run-summaries/old-run.json").write_text(
            json.dumps({"current": {"captured_utc": "2026-12-20T10:00:00+00:00", "people_count": 2, "portraits_count": 0}, "deltas": {"people": 1, "portraits": 0}}),
            encoding="utf-8",
        )
        people = [{"id": f"p{i}", "name": f"Example {i}"} for i in range(1, 8)]
        (self.root / "family/tree.json").write_text(json.dumps({"root": "p1", "people": people, "relationships": []}), encoding="utf-8")
        (self.root / "site/portraits.json").write_text(json.dumps({"portraits": [{"person": "p5"}, {"person": "p6"}]}), encoding="utf-8")
        head = ops_status_results.build_results_payload(self.root, run_id="old-run", now=self.now)["headline"]
        self.assertEqual((head["people_added"], head["portraits_added"]), (1, 0))

    def test_resolve_local_stop_time_accepts_the_day_after_the_time(self) -> None:
        now = datetime(2030, 3, 4, 13, 0, 0)
        for trailing, leading in (("5pm today", "today 5pm"), ("8:30 am tomorrow", "tomorrow 8:30 am")):
            self.assertEqual(
                ops_status.resolve_local_stop_time(trailing, now=now)["planned_end_utc"],
                ops_status.resolve_local_stop_time(leading, now=now)["planned_end_utc"],
            )
        with self.assertRaises(ValueError):
            ops_status.resolve_local_stop_time("today 5pm tomorrow", now=now)

    def test_resolve_local_stop_time_uses_host_timezone_and_flags_overdue(self) -> None:
        cet = timezone(timedelta(hours=1), name="CET")
        now_cet = datetime(2026, 12, 29, 13, 0, 0, tzinfo=cet)
        info = ops_status.resolve_local_stop_time("5:00 PM", now=now_cet, closeout_lead_minutes=20)
        # Note: resolve_local_stop_time converts `now` into host OS tz via .astimezone(),
        # so verify consistency between local target, UTC target, and delta seconds.
        parsed_local = datetime.fromisoformat(info["planned_end_local"])
        parsed_utc = datetime.fromisoformat(info["planned_end_utc"].replace("Z", "+00:00"))
        self.assertEqual(parsed_local.hour, 17)
        self.assertEqual(parsed_local.minute, 0)
        self.assertEqual(parsed_local.astimezone(timezone.utc), parsed_utc)
        self.assertIn(":00 PM ", info["planned_end_local_label"])
        self.assertEqual(info["closeout_alarm_seconds"], max(0, info["seconds_until_end"] - 1200))

        # Active research run past planned_end_utc emits an overdue warning banner
        past_end = (self.now - timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ops_status.write_heartbeat(
            archive_root=self.root,
            run_id="timed-overdue-run",
            phase="research",
            wave=3,
            planned_end_utc=past_end,
            now=self.now - timedelta(minutes=2),
        )
        snap = ops_status.collect_status(self.root, now=self.now)
        self.assertTrue(snap["run"]["planned_end_local_label"])
        self.assertLess(snap["run"]["remaining_minutes"], 0)
        overdue = [i for i in snap["banner"]["items"] if i["kind"] == "past_planned_end"]
        self.assertEqual(len(overdue), 1)
        self.assertEqual(overdue[0]["severity"], "warning")


if __name__ == "__main__":
    unittest.main()
