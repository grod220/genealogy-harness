"""Tests for Improvement Round 5 fixes (pure stdlib unittest, zero PII)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from genealogy_harness.engine import (
    blackboard,
    browser_shot_harvester,
    ops_status_fleet,
    portal_status,
    town_indexer,
    tree_audit,
)


def _minimal_png_bytes(payload: bytes = b"TEST") -> bytes:
    return b"\x89PNG\r\n\x1a\n" + payload + b"\x00\x00\x00\x00IEND\xaeB`\x82"


class Round5TreeAuditAdoptiveTests(unittest.TestCase):
    def test_folder_slug_and_branch_anchor_do_not_sever_biological_parent(self) -> None:
        bio_rel = {
            "type": "parent",
            "parent": "p_father",
            "child": "p_child",
            "note": (
                "Example biological line. Locators: "
                "documents/family-history/contributions/w99-sample-adoptive-20260101/cert.jpg"
            ),
        }
        branch_anchor_rel = {
            "type": "parent",
            "parent": "p_gran",
            "child": "p_mom",
            "note": "Synthetic adoptive line (through adoptive mother Jane Doe); biological parent of Jane.",
        }
        self.assertFalse(tree_audit.is_adoptive_or_legal_non_bio(bio_rel, [bio_rel]))
        self.assertFalse(tree_audit.is_adoptive_or_legal_non_bio(branch_anchor_rel, [branch_anchor_rel]))

    def test_explicit_parent_kind_and_legacy_prefix_still_detected(self) -> None:
        explicit_adopt = {"type": "parent", "parent": "a", "child": "c", "parent_kind": "adoptive", "note": ""}
        explicit_bio = {"type": "parent", "parent": "b", "child": "c", "parent_kind": "biological", "note": "Adoptive father text"}
        legacy_adopt = {"type": "parent", "parent": "a2", "child": "c2", "note": "Adoptive father per 1945 decree."}
        legacy_legal = {"type": "parent", "parent": "l1", "child": "c3", "note": "Legal / documented father on birth act."}
        competing_bio = {"type": "parent", "parent": "b1", "child": "c3", "parent_kind": "biological", "note": "DNA match"}
        self.assertTrue(tree_audit.is_adoptive_or_legal_non_bio(explicit_adopt, [explicit_adopt]))
        self.assertFalse(tree_audit.is_adoptive_or_legal_non_bio(explicit_bio, [explicit_bio]))
        self.assertTrue(tree_audit.is_adoptive_or_legal_non_bio(legacy_adopt, [legacy_adopt]))
        self.assertTrue(tree_audit.is_adoptive_or_legal_non_bio(legacy_legal, [legacy_legal, competing_bio]))


class Round5PortalStatusSafetyTests(unittest.TestCase):
    def test_challenge_beats_film_level_rewrite_on_familysearch_and_ancestry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "portal-status.json"
            rec, _ = portal_status._record_usage_unlocked(
                "familysearch.org",
                queries=1,
                status="blocked",
                note="captcha challenge shown on viewer",
                path=p,
            )
            self.assertEqual(rec["status"], "turnstile")
            rec2, _ = portal_status._record_usage_unlocked(
                "ancestry.com",
                queries=1,
                status="blocked",
                note="Verify you are human prompt encountered",
                path=p,
            )
            self.assertEqual(rec2["status"], "turnstile")
            p2 = Path(tmp) / "portal-status-clean.json"
            rec3, _ = portal_status._record_usage_unlocked(
                "familysearch.org",
                queries=1,
                status="blocked",
                note="Image Restricted single film",
                path=p2,
            )
            self.assertEqual(rec3["status"], "ok")

    def test_ia_lending_restricted_helper(self) -> None:
        self.assertTrue(portal_status.is_ia_lending_restricted({"metadata": {"access-restricted-item": "true"}}))
        self.assertTrue(portal_status.is_ia_lending_restricted({"collection": ["inlibrary", "americana"]}))
        self.assertFalse(portal_status.is_ia_lending_restricted({"metadata": {"collection": ["americana"]}}))
        self.assertFalse(portal_status.is_ia_lending_restricted(None))


class Round5TownIndexerSeeAlsoTests(unittest.TestCase):
    def test_inline_and_standalone_see_also_headings_and_transactional_replace(self) -> None:
        sample = "\n".join([
            "BIRTHS.",
            "ALDER",
            "John, s. Thomas and Mary, May 1, 1740.",
            "ASH (see also Ashe), Elias, s. George and Sarah, June 3, 1745.",
            "Hannah, d. Elias and Ann, July 4, 1770.",
            "BIRCH (see",
            "also Burche), Samuel, s. Robert and Jane, Aug. 5, 1752.",
            "CEDAR, see Ceder.",
            "Martha, d. Joseph and Ruth, Sept. 6, 1760.",
            "MAPLE (John, m.r.), s. Henry and Mary, Oct. 7, 1765.",
        ])
        events = town_indexer.parse_vr_entries(sample, town="Exampletown", volume_id="VOL-TEST-1")
        by_given = {(e.surname, e.given_name): e for e in events}
        self.assertIn(("ALDER", "John"), by_given)
        self.assertIn(("ASH", "Elias"), by_given)
        self.assertIn(("ASH", "Hannah"), by_given)
        self.assertIn(("BIRCH", "Samuel"), by_given)
        self.assertIn(("CEDAR", "Martha"), by_given)
        # Ensure real data parenthetical was NOT stripped as a see-also heading
        self.assertFalse(any(e.given_name.lower().startswith("see") for e in events))

        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "vr.txt"
            txt.write_text(sample, encoding="utf-8")
            db = Path(tmp) / "ledger.db"
            conn = town_indexer.connect(db)
            try:
                inserted1 = town_indexer.parse_vr_text(conn, txt, town="Exampletown", volume_id="VOL-TEST-1")
                self.assertGreaterEqual(inserted1, 5)
                # Mutate one row to stale surname, then re-ingest with replace_existing=True to repair it.
                conn.execute("UPDATE events SET surname='WRONG' WHERE given_name='Elias'")
                conn.commit()
                town_indexer.parse_vr_text(
                    conn, txt, town="Exampletown", volume_id="VOL-TEST-1", replace_existing=True
                )
                rows = [r["surname"] for r in conn.execute("SELECT surname FROM events WHERE given_name='Elias'").fetchall()]
                self.assertEqual(rows, ["ASH"])
            finally:
                conn.close()


class Round5BlackboardReleaseTests(unittest.TestCase):
    def test_release_by_archival_id_slug_and_ambiguous_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            res1 = blackboard.lease_unit(
                archival_id="unit-alpha",
                band="1700-1710",
                service="claude",
                run_id="run-r5",
                root=root,
            )
            self.assertTrue(res1["granted"])
            # Wrong generation must still fail
            bad = blackboard.release_unit(
                unit_id="unit-alpha",
                service="claude",
                run_id="run-r5",
                generation="deadbeef",
                root=root,
            )
            self.assertFalse(bad["released"])
            self.assertEqual(bad["reason"], "generation_mismatch")
            # Ambiguous multi-band release without band must fail with 'ambiguous'
            res2 = blackboard.lease_unit(
                archival_id="unit-alpha",
                band="1711-1720",
                service="claude",
                run_id="run-r5",
                root=root,
            )
            self.assertTrue(res2["granted"])
            amb = blackboard.release_unit(
                unit_id="unit-alpha",
                service="claude",
                run_id="run-r5",
                root=root,
            )
            self.assertFalse(amb["released"])
            self.assertEqual(amb["reason"], "ambiguous")
            # Passing band + generation releases uniquely by archival_id slug
            ok1 = blackboard.release_unit(
                unit_id="unit-alpha",
                band="1700-1710",
                service="claude",
                run_id="run-r5",
                generation=res1["lease"]["generation"],
                root=root,
            )
            self.assertTrue(ok1["released"])
            # Explicit force=True releases remaining single matching lease when service+run match
            ok2 = blackboard.release_unit(
                unit_id="unit-alpha",
                band="1711-1720",
                service="claude",
                run_id="run-r5",
                force=True,
                root=root,
            )
            self.assertTrue(ok2["released"])


class Round5HarvesterAndFleetTests(unittest.TestCase):
    def test_collect_shots_honors_explicit_step_file_and_verifies_harvested_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            brain = Path(tmp) / "brain"
            harvest = Path(tmp) / "harvest"
            dest = Path(tmp) / "dest"
            conv = "conv-test-1"
            sdir = brain / conv / "browser_sandbox" / "screenshots"
            sdir.mkdir(parents=True)
            (sdir / "step_63.png").write_bytes(_minimal_png_bytes(b"STEP63"))
            # Tampered harvested fallback should be rejected
            hdir = harvest / "run-x" / conv
            hdir.mkdir(parents=True)
            tampered = hdir / "step_10_shot_1.png"
            tampered.write_bytes(_minimal_png_bytes(b"CORRUPT"))
            manifest = {
                "schema_version": 1,
                "run_id": "run-x",
                "shots": {
                    f"{conv}/step_10_shot_1.png": {
                        "conv_id": conv,
                        "filename": "step_10_shot_1.png",
                        "harvested_path": str(tampered),
                        "sha256": hashlib.sha256(b"EXPECTED_DIFFERENT").hexdigest(),
                    }
                },
            }
            (harvest / "run-x" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            res = browser_shot_harvester.collect_shots(
                conv,
                dest,
                brain_dir=brain,
                harvest_root=harvest,
                filenames=["step_63.png", "step_10_shot_1.png"],
            )
            self.assertEqual([c["filename"] for c in res["files"]], ["step_63.png"])
            self.assertEqual(res["missing"], ["step_10_shot_1.png"])

    def test_fleet_reconciles_matching_portal_lock_and_browser_lease_without_double_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
            resolver = ops_status_fleet.PersonLineResolver(root)
            portals_out = [
                {
                    "origin": "familysearch.org",
                    "label": "FamilySearch",
                    "browser_owner": "antigravity",
                    "active_session": {
                        "owner": "antigravity-v2-run5",
                        "service": "antigravity",
                        "planned_queries": 39,
                        "started_utc": now.isoformat(),
                        "age_minutes": 2.0,
                        "expires_in_minutes": 20.0,
                    },
                }
            ]
            leases_out = [
                {
                    "unit_id": "u1",
                    "service": "antigravity",
                    "archival_id": "fs-run5-w2-film",
                    "band": "img-1-39",
                    "run_id": "v2-run5",
                    "age_minutes": 2.0,
                    "expires_in_minutes": 15.0,
                },
                {
                    "unit_id": "u2",
                    "service": "antigravity",
                    "archival_id": "rb-run5-w4-pages",
                    "band": "P060-P099",
                    "run_id": "v2-run5",
                    "age_minutes": 1.0,
                    "expires_in_minutes": 15.0,
                },
            ]
            fleet = ops_status_fleet.collect_live_fleet(
                root,
                now_dt=now,
                arch_cfg={},
                portals_out=portals_out,
                active_leases_out=leases_out,
                active_run_id="v2-run5",
                resolver=resolver,
                live_procs=([], []),
            )
            # FS lock + FS lease merge into 1; RB lease stays separate -> total 2, NOT 3!
            self.assertEqual(fleet["running_count"], 2)
            self.assertEqual(fleet["by_provider"].get("antigravity"), 2)


if __name__ == "__main__":
    unittest.main()
