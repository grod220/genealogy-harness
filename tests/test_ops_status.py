"""Regression tests for read-only ops_status aggregator, heartbeat, mtime caching, and localhost server."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock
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
        self.assertEqual(snap["banner"]["items"], [])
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
        self.assertEqual(len(snap2["banner"]["items"]), 1)
        self.assertEqual(snap2["banner"]["items"][0]["owner"], "antigravity")
        self.assertIn("familysearch.org", snap2["banner"]["items"][0]["url"])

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
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(resp.read().decode("utf-8")), {"ok": True})
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertIn("banner", data)
                self.assertIn("results", data)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as resp:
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


if __name__ == "__main__":
    unittest.main()
