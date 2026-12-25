#!/usr/bin/env python3
"""Unit tests for deterministic stage_contribution and idempotent wave_close."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from genealogy_harness.engine import blackboard, portal_status, wave_ops


def _make_png(path: Path) -> Path:
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 32, 24, 8, 2, 0, 0, 0)
    idat = zlib.compress((b"\x00" + bytes([120, 140, 160]) * 32) * 24)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b""))
    return path


class TestWaveOps(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "family").mkdir(parents=True, exist_ok=True)
        (self.root / "project").mkdir(parents=True, exist_ok=True)
        (self.root / "research" / "contributions").mkdir(parents=True, exist_ok=True)
        (self.root / "family" / "tree.json").write_text(
            json.dumps(
                {
                    "people": [{"id": "personAlpha", "name": "Alpha Test", "events": []}],
                    "relationships": [],
                }
            ),
            encoding="utf-8",
        )
        (self.root / "family" / "sources.json").write_text(json.dumps({"sources": []}), encoding="utf-8")
        (self.root / "project" / "search-coverage.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
        (self.root / "project" / "frontier-ceilings.json").write_text(json.dumps({"ceilings": []}), encoding="utf-8")
        (self.root / "project" / "disambiguations.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
        (self.root / "project" / "hypotheses.json").write_text(json.dumps({"hypotheses": []}), encoding="utf-8")
        (self.root / "project" / "private-evidence-manifest.json").write_text(
            json.dumps({"files": []}), encoding="utf-8"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_stage_contribution_validates_and_writes_cleanly(self) -> None:
        # Non-canonical source type rejected BEFORE writing any files.
        bad_spec = {
            "run_id": "demo-stage-bad",
            "summary": "Bad source type",
            "add_sources": [{"title": "X", "type": "not_a_real_type", "url": "https://example.org/1"}],
        }
        with self.assertRaises(ValueError):
            wave_ops.stage_contribution(bad_spec, root=self.root)
        self.assertFalse((self.root / "research" / "contributions" / "demo-stage-bad").exists())

        # Valid spec writes report.md + proposed-delta.json and passes dry-run + check_contribution.
        good_spec = {
            "run_id": "demo-stage-ok",
            "title": "Demo Parish Sweep",
            "lineage": "Alpha line",
            "outcome": "exhausted_negative",
            "summary": "Read all 10 pages in full; no entry for Alpha Test.",
            "findings": ["Pages 1-10 checked page by page."],
            "add_coverage": [
                {
                    "repository": "DemoArchive",
                    "locality": "Demo Parish",
                    "series": "baptisms",
                    "years": "1800-1805",
                    "scope": "Vol 1 pp. 1-10",
                    "names_checked": ["Alpha Test"],
                    "status": "exhausted_negative",
                    "evidence_level": "full_read",
                    "people": ["personAlpha"],
                }
            ],
        }
        res = wave_ops.stage_contribution(good_spec, root=self.root, strict_check=True)
        self.assertTrue(res["ok"], res)
        self.assertTrue(Path(res["report_path"]).is_file())
        self.assertTrue(Path(res["delta_path"]).is_file())
        self.assertIsNotNone(res["dry_run_summary"])

    def test_restaging_only_the_delta_keeps_a_hand_written_report(self) -> None:
        lead = {"run_id": "demo-restage", "add_leads": []}
        first = wave_ops.stage_contribution({**lead, "summary": "First pass."}, root=self.root)
        report = Path(first["report_path"])
        report.write_text("# Demo sweep\n\nWritten by hand.\n", encoding="utf-8")
        wave_ops.stage_contribution(lead, root=self.root, overwrite=True)
        self.assertIn("Written by hand.", report.read_text(encoding="utf-8"))
        wave_ops.stage_contribution({**lead, "summary": "Second pass."}, root=self.root, overwrite=True)
        self.assertIn("Second pass.", report.read_text(encoding="utf-8"))

    def test_stage_contribution_requires_explicit_evidence_level_for_absence_claims(self) -> None:
        base_cov = {
            "repository": "DemoArchive",
            "locality": "Demo Parish",
            "series": "burials",
            "years": "1790-1799",
            "scope": "Vol 2",
            "names_checked": ["Alpha Test"],
            "status": "exhausted_negative",
            "people": ["personAlpha"],
        }
        with self.assertRaises(ValueError) as ctx:
            wave_ops.stage_contribution({"run_id": "demo-no-ev", "add_coverage": [base_cov]}, root=self.root)
        self.assertIn("evidence_level", str(ctx.exception))
        with self.assertRaises(ValueError):
            wave_ops.stage_contribution(
                {"run_id": "demo-no-ev-ceil", "add_ceilings": [{"person_id": "personAlpha", "state": "online_exhausted", "reason": "x"}]},
                root=self.root,
            )
        self.assertFalse((self.root / "research" / "contributions" / "demo-no-ev").exists())

    def test_check_contribution_rejects_legacy_absence_claim_without_evidence_level(self) -> None:
        from genealogy_harness.engine import check_contribution

        run_dir = self.root / "research" / "contributions" / "legacy-run"
        run_dir.mkdir(parents=True)
        (run_dir / "report.md").write_text("# Legacy\n\n## New leads\n\nNone identified.\n\n## Handoff\n\nDone.\n", encoding="utf-8")
        (run_dir / "proposed-delta.json").write_text(
            json.dumps({
                "add_coverage": [{
                    "id": "auto",
                    "run_id": "legacy-run",
                    "repository": "DemoArchive",
                    "locality": "Demo Parish",
                    "series": "burials",
                    "years": "1790-1799",
                    "scope": "Vol 2",
                    "names_checked": ["Alpha Test"],
                    "status": "exhausted_negative",
                    "people": ["personAlpha"],
                }]
            }),
            encoding="utf-8",
        )
        prev = check_contribution.ROOT
        try:
            check_contribution.ROOT = self.root
            rep = check_contribution.inspect_contribution(run_dir)
        finally:
            check_contribution.ROOT = prev
        self.assertFalse(rep["ok"])
        self.assertTrue(any("omits evidence_level" in w for w in rep["issues"]), rep["issues"])

    def test_wave_close_is_idempotent_and_opens_next_wave(self) -> None:
        pstatus = self.root / "portal-status.json"
        session = portal_status.start_session("archion.de", owner="agy:w1", planned_queries=10, path=pstatus)
        lease = blackboard.lease_unit(
            archival_id="archion:vol-1",
            band="1800-1810",
            person_id="personAlpha",
            service="agy",
            run_id="demo-w1",
            root=self.root,
        )
        self.assertTrue(lease["granted"])

        src_img = _make_png(self.root / "scratch_scan.png")
        acq = [
            {
                "name": "demo_baptism_1801.png",
                "file": str(src_img),
                "url": "https://example.org/scan/1",
                "reference": "Demo Parish Vol 1 p. 4",
                "publisher": "DemoArchive",
                "verify_image": True,
            }
        ]
        stage_spec = {
            "run_id": "demo-w1",
            "summary": "Acquired scan and logged full-read coverage.",
            "add_coverage": [
                {
                    "repository": "DemoArchive",
                    "locality": "Demo Parish",
                    "series": "baptisms",
                    "years": "1800-1810",
                    "scope": "Vol 1",
                    "names_checked": ["Alpha Test"],
                    "status": "exhausted_with_hits",
                    "evidence_level": "full_read",
                    "people": ["personAlpha"],
                }
            ],
        }

        res1 = wave_ops.wave_close(
            root=self.root,
            run_id="demo-w1",
            idempotency_key="demo-w1-close",
            origin="archion.de",
            queries=7,
            portal_owner="agy:w1",
            portal_status_path=pstatus,
            unit_id=lease["unit_id"],
            generation=lease["lease"]["generation"], session_id=session["session_id"],
            service="agy",
            acquire_files=acq,
            stage_spec=stage_spec,
            next_origin="familysearch.org",
            next_planned_queries=15,
            next_owner="agy:w2",
            next_archival_id="fs:film-999",
            next_band="1810-1820",
            next_person_id="personAlpha",
            next_run_id="demo-w2",
        )
        self.assertTrue(res1["ok"], res1)
        self.assertEqual(res1["acquired"][0]["status"], "acquired")
        self.assertFalse(res1["portal_recorded"]["skipped"])
        self.assertTrue(res1["next_session"]["allowed"])
        self.assertTrue(res1["next_lease"]["granted"])

        # Retry with the same idempotency_key -> must NOT double-count portal queries or fail on existing file!
        res2 = wave_ops.wave_close(
            root=self.root,
            run_id="demo-w1",
            idempotency_key="demo-w1-close",
            origin="archion.de",
            queries=7,
            portal_owner="agy:w1",
            portal_status_path=pstatus,
            unit_id=lease["unit_id"],
            generation=lease["lease"]["generation"], session_id=session["session_id"],
            service="agy",
            acquire_files=acq,
        )
        self.assertTrue(res2["ok"], res2)
        self.assertEqual(res2["acquired"][0]["status"], "already_acquired")
        self.assertTrue(res2["portal_recorded"]["skipped"])
        # Confirm portal_status recorded exactly 7 queries, NOT 14!
        data = portal_status.load_status(pstatus)
        events = data["portals"]["archion.de"].get("usage_log", [])
        self.assertEqual(sum(int(e.get("queries", 0)) for e in events), 7)


if __name__ == "__main__":
    unittest.main()
