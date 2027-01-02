from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from genealogy_harness.engine import blackboard, portal_status


class CliAliasesAndBlackboardReleaseTests(unittest.TestCase):
    def test_blackboard_release_with_matching_generation_token(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            leased = blackboard.lease_unit(
                archival_id="MATRICULA-TEST",
                band="1650-1660",
                service="antigravity-browser",
                run_id="run-test-1",
                root=root,
            )
            self.assertTrue(leased["granted"])
            uid = leased["unit_id"]
            gen = leased["lease"]["generation"]

            # Wrong generation must be rejected even if service/run_id match.
            bad_gen = blackboard.release_unit(
                unit_id=uid,
                generation="0" * 32,
                service="antigravity-browser",
                run_id="run-test-1",
                root=root,
            )
            self.assertFalse(bad_gen["released"])
            self.assertEqual(bad_gen["reason"], "generation_mismatch")

            # Wrong explicit service must be rejected even if generation matches.
            bad_svc = blackboard.release_unit(
                unit_id=uid,
                generation=gen,
                service="other-service",
                run_id="",
                root=root,
            )
            self.assertFalse(bad_svc["released"])
            self.assertEqual(bad_svc["reason"], "not_current_holder")

            # Matching unforgeable generation token succeeds when service/run_id omitted.
            ok = blackboard.release_unit(
                unit_id=uid,
                generation=gen,
                service="",
                run_id="",
                root=root,
            )
            self.assertTrue(ok["released"])
            self.assertEqual(ok["lease"]["service"], "antigravity-browser")
            self.assertEqual(ok["lease"]["run_id"], "run-test-1")

    def test_exhausted_marriage_band_does_not_block_baptisms_of_the_same_volume(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            blackboard.record_negative_band(
                archival_id="ARCHION:900001",
                band="Bilder 11-19 (Trauungen 1708-1720)",
                service="codex",
                run_id="run-old",
                root=root,
            )

            def lease(band: str) -> dict:
                return blackboard.lease_unit(
                    archival_id="ARCHION:900001", band=band, service="claude", run_id="run-new", root=root
                )

            self.assertTrue(lease("Taufen 1711-1713")["granted"])
            self.assertFalse(
                blackboard.check_collision(archival_id="ARCHION:900001", band="Taufen 1711-1713", run_id="run-new", root=root)["collision"]
            )
            # The same record class, and a request that names no class, still collide.
            for band in ("Trauungen 1711-1713", "1711-1713"):
                refused = lease(band)
                self.assertFalse(refused["granted"], band)
                self.assertEqual(refused["reason"], "negative_band_interval_overlap")

    def test_blackboard_leases_alias_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rc = blackboard.main(["--root", td, "leases", "--json"])
            self.assertEqual(rc, 0)

    def test_portal_status_status_alias_and_outcome_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "portal-status.json"
            p.write_text(json.dumps({"portals": {}, "usage_log": []}), encoding="utf-8")
            rc1 = portal_status.main(["status", "--path", str(p), "--json"])
            self.assertEqual(rc1, 0)
            rc2 = portal_status.main(
                ["record-usage", "archion.de", "--queries", "3", "--outcome", "ok", "--path", str(p), "--json"]
            )
            self.assertEqual(rc2, 0)


if __name__ == "__main__":
    unittest.main()
