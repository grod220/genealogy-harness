"""Unit tests for the Harness v2 Adaptive Capacity Governor & Fix Round #1 upgrades."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from genealogy_harness.engine import capacity_governor as cg
from genealogy_harness.engine import integrity
from genealogy_harness.engine import portal_status as ps
from genealogy_harness.engine import route_compiler as rc
from genealogy_harness.engine import town_indexer as ti


class TestCapacityGovernor(unittest.TestCase):
    def test_governor_modes(self) -> None:
        self.assertEqual(cg.governor_mode("archion.de"), "fixed")
        self.assertEqual(cg.governor_mode("gedmatch.com"), "fixed")
        self.assertEqual(cg.governor_mode("newspapers.com"), "fixed")
        self.assertEqual(cg.governor_mode("familysearch.org"), "guarded")
        self.assertEqual(cg.governor_mode("ancestry.com"), "guarded")
        self.assertEqual(cg.governor_mode("data.matricula-online.eu"), "guarded")
        self.assertEqual(cg.governor_mode("archive.org"), "probing")

    def test_distinguished_403_exponential_backoff(self) -> None:
        h1 = cg.classify_403_backoff("archion.de", 1, note="expired tile 403")
        self.assertEqual(h1["action"], "backoff")
        self.assertEqual(h1["cooldown_minutes"], 15)
        self.assertEqual(h1["status"], "rate_limited")

        h2 = cg.classify_403_backoff("archion.de", 2, note="tile 403")
        self.assertEqual(h2["cooldown_minutes"], 45)

        h3 = cg.classify_403_backoff("archion.de", 3, note="tile 403")
        self.assertEqual(h3["cooldown_minutes"], 120)

        h4 = cg.classify_403_backoff("archion.de", 4, note="tile 403")
        self.assertEqual(h4["action"], "manual_hold")
        self.assertEqual(h4["status"], "blocked")

        notice = cg.classify_403_backoff("archion.de", 1, note="Direct notice: account suspended for AGB violation")
        self.assertEqual(notice["action"], "manual_hold")
        self.assertEqual(notice["status"], "blocked")

    def test_probing_latency_first_and_cubic_settle(self) -> None:
        now = datetime(2026, 12, 29, 5, 0, tzinfo=timezone.utc)
        st = None
        # 20 clean fast loads should ramp probing open archive from 1.0 -> 1.1
        for _ in range(20):
            st = cg.update_probing_state(st, origin="archive.org", queries=1, latency_ms=200.0, refused=False, now=now)
        self.assertGreater(st["scale"], 1.0)
        # Sustained latency spike should cut rate -15% BEFORE any 429
        prev = st["scale"]
        for _ in range(5):
            st = cg.update_probing_state(st, origin="archive.org", queries=1, latency_ms=900.0, refused=False, now=now)
        self.assertLess(st["scale"], prev)
        # Fixed mode NEVER ramps above 1.0 even after 50 clean loads
        st_fixed = None
        for _ in range(50):
            st_fixed = cg.update_probing_state(st_fixed, origin="archion.de", queries=1, latency_ms=150.0, refused=False, now=now)
        self.assertEqual(st_fixed["scale"], 1.0)

    def test_streaming_record_load_no_double_count_and_lease_renewal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "project").mkdir()
            psp = root / "project/portal-status.json"
            t0 = datetime(2026, 12, 29, 5, 0, tzinfo=timezone.utc)
            sess = ps.start_session("archion.de", owner="agy-w1", planned_queries=50, path=psp, now=t0)
            self.assertTrue(sess["allowed"])
            sid = sess["session_id"]

            # Stream 10 loads at t0+20m -> renews lease and stamps at t0+20m
            t1 = t0 + timedelta(minutes=20)
            rload = ps.record_load("archion.de", owner="agy-w1", session_id=sid, count=10, latency_ms=320.0, path=psp, now=t1)
            self.assertTrue(rload["lease_renewed"])
            self.assertEqual(rload["usage_last_hour"], 10)
            self.assertEqual(rload["session_logged_total"], 10)

            # Close session with total 15 queries at t0+35m -> only +5 net added (total 15, NOT 25!)
            t2 = t0 + timedelta(minutes=35)
            close = ps.record_usage("archion.de", queries=15, owner="agy-w1", session_id=sid, status="ok", path=psp, now=t2)
            self.assertEqual(close["usage_last_hour"], 15)
            self.assertTrue(close["lock_released"])

    def test_endpoint_isolation_fs_fts_vs_viewer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "project").mkdir()
            psp = root / "project/portal-status.json"
            t0 = datetime(2026, 12, 29, 5, 0, tzinfo=timezone.utc)
            # Hit 2nd consecutive 429 on FTS -> 30m cooldown, 10m site-wide safety pause
            ps.record_usage("familysearch.org", queries=5, owner="agy-w1", status="rate_limited", endpoint_class="fts", path=psp, now=t0)
            ps.record_usage("familysearch.org", queries=1, owner="agy-w1", status="rate_limited", endpoint_class="fts", path=psp, now=t0 + timedelta(minutes=11))

            # At +5m (inside 10m site-wide safety pause): BOTH fts and viewer blocked
            t_in = t0 + timedelta(minutes=16)
            self.assertFalse(ps.evaluate_budget("familysearch.org", 1, path=psp, now=t_in, endpoint_class="viewer")["allowed"])
            self.assertFalse(ps.evaluate_budget("familysearch.org", 1, path=psp, now=t_in, endpoint_class="fts")["allowed"])

            # At +12m (after 10m site-wide safety pause, while 30m fts cooldown still active):
            # viewer is ALLOWED via endpoint isolation, while fts remains BLOCKED!
            t_after = t0 + timedelta(minutes=23)
            ev_v = ps.evaluate_budget("familysearch.org", 1, path=psp, now=t_after, endpoint_class="viewer")
            ev_f = ps.evaluate_budget("familysearch.org", 1, path=psp, now=t_after, endpoint_class="fts")
            self.assertTrue(ev_v["allowed"])
            self.assertTrue(ev_v["endpoint_isolated"])
            self.assertFalse(ev_f["allowed"])

    def test_cooperative_browser_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "project").mkdir()
            (root / ".ledger/local").mkdir(parents=True)
            (root / ".ledger/local/portals.json").write_text(json.dumps({
                "schema_version": 1,
                "preferences": {
                    "enforce_single_browser_owner": True,
                    "cooperative_browser_handoff": True,
                    "portal_browser_owners": {"ancestry.com": "codex"},
                },
            }), encoding="utf-8")
            psp = root / "project/portal-status.json"
            now = datetime(2026, 12, 29, 5, 0, tzinfo=timezone.utc)
            # When idle, Antigravity is allowed cleanly under cooperative handoff
            ev = ps.evaluate_budget("ancestry.com", 5, owner="agy-w1", path=psp, now=now)
            self.assertTrue(ev["allowed"])
            # When Codex holds an active session, Antigravity is still blocked by active_session lock
            ps.start_session("ancestry.com", owner="codex-w1", planned_queries=10, path=psp, now=now)
            ev2 = ps.evaluate_budget("ancestry.com", 5, owner="agy-w1", path=psp, now=now + timedelta(minutes=1))
            self.assertFalse(ev2["allowed"])

    def test_integrity_cl_cx_tokens_and_route_volume_span_and_vr_headers(self) -> None:
        self.assertEqual(integrity.detect_provider("v2-run1-20261229-cl-town"), "claude")
        self.assertEqual(integrity.detect_provider("v2-run1-20261229-cx-city"), "codex")
        spans = {"ARCHION-900001": (1762, 1772)}
        self.assertFalse(rc._volume_overlaps_window("ARCHION-900001", 1653, 1744, spans))
        self.assertTrue(rc._volume_overlaps_window("ARCHION-900001", 1760, 1775, spans))
        sample = "CONCORD BIRTHS, MARRIAGES, AND DEATHS\n12\nALVA\nThomas, s. Henrik and Clara, Jan. 5, 1680.\n"
        evs = ti.parse_vr_entries(sample, town="Concord", volume_id="test:concord")
        self.assertTrue(all("CONCORD" not in (e.surname or "").upper() for e in evs))
        self.assertTrue(any(e.surname == "ALVA" for e in evs))


if __name__ == "__main__":
    unittest.main()
