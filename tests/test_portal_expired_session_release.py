"""Regression tests for portal_status expired active_session release and pruning."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
from pathlib import Path
import tempfile
import unittest

from genealogy_harness.engine import portal_status


class TestPortalExpiredSessionRelease(unittest.TestCase):
    def test_matching_owner_and_session_cleanly_release_after_ttl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            psp = Path(tmp) / "portal-status.json"
            t0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
            origin = "example-archive.org"

            # 1. Matching session_id after TTL elapsed cleanly closes without stale warning.
            s1 = portal_status.start_session(
                origin, owner="worker-1", planned_queries=10, ttl_minutes=30, path=psp, now=t0
            )
            self.assertTrue(s1["allowed"])
            r1 = portal_status.record_usage(
                origin,
                queries=10,
                owner="worker-1",
                session_id=s1["session_id"],
                status="ok",
                path=psp,
                now=t0 + timedelta(minutes=75),
            )
            self.assertFalse(r1["stale"])
            self.assertTrue(r1["lock_released"])
            self.assertNotIn("active_session", portal_status.load_status(psp)["portals"][origin])

            # 2. Matching owner (without session_id) after TTL elapsed also releases cleanly.
            t2 = t0 + timedelta(minutes=85)
            s2 = portal_status.start_session(
                origin, owner="worker-2", planned_queries=10, ttl_minutes=30, path=psp, now=t2
            )
            self.assertTrue(s2["allowed"])
            r2 = portal_status.record_usage(
                origin,
                queries=8,
                owner="worker-2",
                status="ok",
                path=psp,
                now=t2 + timedelta(minutes=50),
            )
            self.assertFalse(r2["stale"])
            self.assertTrue(r2["lock_released"])
            self.assertNotIn("active_session", portal_status.load_status(psp)["portals"][origin])

    def test_mismatched_caller_stays_stale_and_prunes_dead_expired_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            psp = Path(tmp) / "portal-status.json"
            t0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
            origin = "example-archive.org"

            s1 = portal_status.start_session(
                origin, owner="worker-a", planned_queries=10, ttl_minutes=15, path=psp, now=t0
            )
            self.assertTrue(s1["allowed"])

            # Different owner reports after TTL elapsed: still flagged stale, lock_released=False,
            # and dead expired active_session is pruned instead of lingering.
            r_mismatch = portal_status.record_usage(
                origin,
                queries=5,
                owner="worker-b",
                status="ok",
                path=psp,
                now=t0 + timedelta(minutes=45),
            )
            self.assertTrue(r_mismatch["stale"])
            self.assertFalse(r_mismatch["lock_released"])
            self.assertNotIn("active_session", portal_status.load_status(psp)["portals"][origin])

    def test_cli_record_usage_exits_zero_for_matching_expired_owner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            psp = Path(tmp) / "portal-status.json"
            past = datetime.now(timezone.utc) - timedelta(hours=2)
            origin = "example-archive.org"
            s1 = portal_status.start_session(
                origin, owner="long-band-worker", planned_queries=10, ttl_minutes=30, path=psp, now=past
            )
            self.assertTrue(s1["allowed"])

            out_buf, err_buf = io.StringIO(), io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = portal_status.main([
                    "record-usage",
                    origin,
                    "--queries",
                    "10",
                    "--owner",
                    "long-band-worker",
                    "--session-id",
                    s1["session_id"],
                    "--status",
                    "ok",
                    "--path",
                    str(psp),
                ])
            self.assertEqual(rc, 0)
            self.assertIn("lock_released=True", out_buf.getvalue())
            self.assertEqual(err_buf.getvalue(), "")
            self.assertNotIn("active_session", portal_status.load_status(psp)["portals"][origin])


if __name__ == "__main__":
    unittest.main()
