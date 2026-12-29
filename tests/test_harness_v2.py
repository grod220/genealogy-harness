"""Unit tests for Harness v2 core modules:
- interval_ledger (interval algebra, canonical volume extraction, coverage hygiene)
- blackboard interval-overlap deduplication
- portal_status auth_required=False TTL exemption
- route_compiler & rolling_scheduler (checkpoints, watchdog, snapshot)
- ops_status rolling_v2 integration
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from genealogy_harness.engine import blackboard as bb
from genealogy_harness.engine import interval_ledger as il
from genealogy_harness.engine import ops_status
from genealogy_harness.engine import portal_status as ps
from genealogy_harness.engine import rolling_scheduler as rs
from genealogy_harness.engine import route_compiler as rc


class TestIntervalAlgebra(unittest.TestCase):
    def test_merge_and_subtract_intervals(self) -> None:
        self.assertEqual(il.merge_intervals([(1705, 1710), (1700, 1704), (1720, 1725)]), [(1700, 1710), (1720, 1725)])
        rem = il.subtract_intervals([(1700, 1730)], [(1705, 1712), (1725, 1740)])
        self.assertEqual(rem, [(1700, 1704), (1713, 1724)])
        self.assertEqual(il.intervals_overlap([(1700, 1715)], [(1710, 1725)]), [(1710, 1715)])
        self.assertEqual(il.intervals_overlap([(1700, 1710)], [(1711, 1720)]), [])

    def test_year_and_frame_parsing(self) -> None:
        self.assertEqual(il.parse_year_intervals("Taufen 1705-12 & 1713-1720"), [(1705, 1720)])
        self.assertEqual(il.parse_frame_intervals("Bild 12-45 and imgs 46-60"), [(12, 60)])

    def test_canonical_volume_extraction(self) -> None:
        self.assertEqual(il.canonical_volume_id("ARCHION-900001", repo="Archion"), "ARCHION-900001")
        self.assertEqual(il.canonical_volume_id("", repo="FamilySearch", series="DGS 009000001 Item 2"), "DGS-009000001")
        self.assertEqual(il.canonical_volume_id("", repo="Matricula Online", series="KB004-20-S"), "MAT-KB004-20-S")


class TestBlackboardIntervalOverlap(unittest.TestCase):
    def test_overlapping_bands_blocked_while_disjoint_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".git").mkdir()
            (root / ".cache").mkdir()
            r1 = bb.lease_unit(
                archival_id="ARCHION-900001",
                band="1700-1720",
                person_id="p1",
                service="agy",
                run_id="r1",
                root=root,
            )
            self.assertTrue(r1["granted"])
            # Overlapping band from different run must collide!
            r2 = bb.lease_unit(
                archival_id="ARCHION-900001",
                band="1715-1735",
                person_id="p2",
                service="codex",
                run_id="r2",
                root=root,
            )
            self.assertFalse(r2["granted"])
            self.assertEqual(r2["reason"], "active_interval_lease_overlap")
            self.assertEqual(r2["overlap"], [[1715, 1720]])
            # Disjoint band on the same volume is allowed!
            r3 = bb.lease_unit(
                archival_id="ARCHION-900001",
                band="1721-1740",
                person_id="p3",
                service="codex",
                run_id="r3",
                root=root,
            )
            self.assertTrue(r3["granted"])


class TestPortalNoAuthTTL(unittest.TestCase):
    def test_public_portal_does_not_expire_on_auth_ttl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "portal-status.json"
            old_ts = (datetime.now(timezone.utc) - timedelta(hours=18)).isoformat(timespec="seconds")
            p.write_text(json.dumps({
                "portals": {
                    "data.matricula-online.eu": {
                        "status": "ok",
                        "auth_required": False,
                        "ttl_hours": 6.0,
                        "checked_utc": old_ts,
                    },
                    "ancestry.com": {
                        "status": "ok",
                        "auth_required": True,
                        "ttl_hours": 6.0,
                        "checked_utc": old_ts,
                    },
                }
            }), encoding="utf-8")
            ev = ps.evaluate_portals(origins=["data.matricula-online.eu", "ancestry.com"], path=p)
            self.assertIn("data.matricula-online.eu", ev["ready"])
            self.assertNotIn("data.matricula-online.eu", ev["stale"])
            self.assertIn("ancestry.com", ev["stale"])


class TestRollingSchedulerAndCheckpoints(unittest.TestCase):
    def test_checkpoint_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ent = rs.save_checkpoint(
                root,
                portal="archion.de",
                docket_id="DOCKET-ARCHION-900001",
                volume="ARCHION-900001",
                page="42",
                loads_done=18,
                owner="agy-test",
                note="Paused at 1714 baptisms",
            )
            self.assertEqual(ent["page"], "42")
            ckpts = rs.load_checkpoints(root)
            self.assertIn("archion.de", ckpts)
            self.assertEqual(ckpts["archion.de"]["volume"], "ARCHION-900001")
            self.assertTrue(rs.clear_checkpoint(root, "archion.de"))
            self.assertEqual(rs.load_checkpoints(root), {})

    def test_ops_status_renders_rolling_v2_section(self) -> None:
        html = ops_status.render_html()
        self.assertIn("ops-rolling-v2", html)
        self.assertIn("Idle-Portal Watchdog", html)


if __name__ == "__main__":
    unittest.main()
