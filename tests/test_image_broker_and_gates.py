#!/usr/bin/env python3
"""Unit tests for image_broker, epistemic evidence_level gates, and portal_status --quiet-banner."""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import struct
import tempfile
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from genealogy_harness.engine import check_contribution, image_broker, portal_status, tree_patch


def _make_png(path: Path, color: tuple[int, int, int] = (180, 170, 160), size: tuple[int, int] = (160, 120)) -> Path:
    """Write a valid RGB PNG using pure Python stdlib (zero Pillow dependency)."""
    w, h = size
    r, g, b = color

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes([r, g, b]) * w
    idat = zlib.compress(row * h, level=6)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    return path


class TestImageBrokerAndGates(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "family").mkdir(parents=True, exist_ok=True)
        (self.root / "project").mkdir(parents=True, exist_ok=True)
        (self.root / "research" / "contributions").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_broker_register_sheet_deliver_and_hard_budget_exceeded(self) -> None:
        raw_dir = self.root / "raw_scans"
        imgs = [_make_png(raw_dir / f"scan_{i:02d}.png", color=(100 + i * 20, 120, 140)) for i in range(1, 6)]

        init_data = image_broker.init_broker(
            "run-demo-01",
            archive_root=self.root,
            max_full_images=2,
            max_sheets=1,
            max_crops=1,
        )
        self.assertEqual(init_data["budget"]["max_full_images"], 2)

        reg = image_broker.register_frames("run-demo-01", imgs, archive_root=self.root)
        self.assertEqual(reg["registered"], 5)
        self.assertEqual(len(reg["frames"]), 5)

        # Stub rendering so the ledger test can exercise both success and denial
        # with the bare wheel and no system imaging tools.
        def render_sheet(_batch, _frames, path, **_options):
            shutil.copyfile(imgs[0], path)

        with mock.patch.object(image_broker, "_render_sheet_pillow", side_effect=render_sheet) as render:
            sheet_res = image_broker.build_contact_sheets(
                "run-demo-01", archive_root=self.root, cols=3, rows=2
            )
            self.assertEqual(sheet_res["sheets_created"], 1)
            self.assertTrue(Path(sheet_res["sheets"][0]["path"]).is_file())

            with self.assertRaises(PermissionError):
                image_broker.build_contact_sheets(
                    "run-demo-01", archive_root=self.root, frame_ids=["F0001"], cols=2, rows=2
                )
            render.assert_called_once()

        # Deliver 2 full frames -> succeeds, evidence_level upgrades to full_read.
        d1 = image_broker.deliver_frame("run-demo-01", "F0001", archive_root=self.root)
        d2 = image_broker.deliver_frame("run-demo-01", "F0002", archive_root=self.root)
        self.assertEqual(d1["evidence_level"], "full_read")
        self.assertEqual(d2["evidence_level"], "full_read")
        self.assertTrue(Path(d1["delivered_path"]).is_file())

        # 3rd full frame must fail BEFORE delivering bytes (exit code 3 via CLI).
        with self.assertRaises(PermissionError):
            image_broker.deliver_frame("run-demo-01", "F0003", archive_root=self.root)

        rc = image_broker.main(["--archive", str(self.root), "deliver", "--run-id", "run-demo-01", "--frame", "F0003"])
        self.assertEqual(rc, image_broker.BUDGET_EXCEEDED_EXIT_CODE)

        def render_crop(src, dest, _box):
            shutil.copyfile(src, dest)

        # Crop delivery respects max_crops=1.
        with mock.patch.object(image_broker, "_crop_image", side_effect=render_crop) as render:
            crop1 = image_broker.deliver_frame("run-demo-01", "F0001", archive_root=self.root, box=(10, 10, 80, 60))
            self.assertTrue(Path(crop1["delivered_path"]).is_file())
            with self.assertRaises(PermissionError):
                image_broker.deliver_frame("run-demo-01", "F0002", archive_root=self.root, box=(10, 10, 80, 60))
            render.assert_called_once()

        # Recall canary selects unread / sheet_triage frames.
        sample = image_broker.sample_rejects("run-demo-01", archive_root=self.root, count=2, seed=42)
        self.assertEqual(len(sample["frame_ids"]), 2)
        for fid in sample["frame_ids"]:
            self.assertIn(fid, {"F0003", "F0004", "F0005"})

        status = image_broker.broker_status("run-demo-01", archive_root=self.root)
        self.assertEqual(status["evidence_levels"].get("full_read"), 2)
        self.assertEqual(status["evidence_levels"].get("sheet_triage"), 3)
        self.assertGreaterEqual(status["budget"]["budget_denials"], 3)

    @unittest.skipUnless(
        importlib.util.find_spec("PIL") or shutil.which("ffmpeg"), "requires Pillow or ffmpeg"
    )
    def test_broker_renders_jpeg_sheet_and_crop(self) -> None:
        scans = [_make_png(self.root / f"scan-{i}.png", color=(i * 10, 120, 140)) for i in (1, 2)]
        image_broker.register_frames("demo-render", scans, archive_root=self.root)

        sheet = image_broker.build_contact_sheets(
            "demo-render", archive_root=self.root, cols=2, rows=1, tile_width=320, max_tile_height=320
        )["sheets"][0]
        self.assertEqual([cell["frame_id"] for cell in sheet["cells"]], ["F0001", "F0002"])
        self.assertTrue(Path(sheet["path"]).read_bytes().startswith(b"\xff\xd8"))

        crop = image_broker.deliver_frame("demo-render", "F0001", archive_root=self.root, box=(10, 10, 80, 60))
        self.assertTrue(Path(crop["delivered_path"]).read_bytes().startswith(b"\xff\xd8"))

    def test_epistemic_evidence_level_gate_in_tree_patch_and_check_contribution(self) -> None:
        # Minimal valid archive files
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

        # 1. tree_patch rejects exhausted_negative coverage with evidence_level='sheet_triage'.
        bad_cov_delta = {
            "add_coverage": [
                {
                    "id": "COV-001",
                    "repository": "DemoArchive",
                    "locality": "Demo Parish",
                    "series": "baptisms",
                    "years": "1800-1810",
                    "scope": "Vol 1, 1800-1810",
                    "run_id": "demo-epistemic-run",
                    "checked_date": "2026-12-09",
                    "names_checked": ["Alpha Test"],
                    "status": "exhausted_negative",
                    "evidence_level": "sheet_triage",
                    "people": ["personAlpha"],
                }
            ]
        }
        with self.assertRaises(ValueError) as ctx1:
            tree_patch.apply_patch(bad_cov_delta, root=self.root, dry_run=True)
        self.assertIn("evidence_level", str(ctx1.exception))

        # 2. tree_patch rejects add_ceilings with evidence_level='unread'.
        bad_ceil_delta = {
            "add_ceilings": [
                {
                    "person_id": "personAlpha",
                    "state": "online_exhausted",
                    "evidence_level": "unread",
                    "reason": "Skimmed thumbnails only",
                }
            ]
        }
        with self.assertRaises(ValueError) as ctx2:
            tree_patch.apply_patch(bad_ceil_delta, root=self.root, dry_run=True)
        self.assertIn("evidence_level", str(ctx2.exception))

        # 3. tree_patch accepts full_read.
        good_delta = {
            "add_coverage": [
                {
                    "id": "COV-002",
                    "repository": "DemoArchive",
                    "locality": "Demo Parish",
                    "series": "baptisms",
                    "years": "1800-1810",
                    "scope": "Vol 1, 1800-1810",
                    "run_id": "demo-epistemic-run",
                    "checked_date": "2026-12-09",
                    "names_checked": ["Alpha Test"],
                    "status": "exhausted_negative",
                    "evidence_level": "full_read",
                    "people": ["personAlpha"],
                }
            ],
            "add_ceilings": [
                {
                    "person_id": "personAlpha",
                    "state": "online_exhausted",
                    "evidence_level": "full_read",
                    "reason": "All 12 frames read page by page",
                }
            ],
        }
        summary = tree_patch.apply_patch(good_delta, root=self.root, dry_run=True)
        self.assertIn("COV-002", summary["added_coverage"])
        self.assertIn("personAlpha", summary["added_ceilings"])

        # 4. check_contribution flags low evidence_level AND broker denials.
        run_dir = self.root / "research" / "contributions" / "demo-epistemic-run"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "report.md").write_text("# Demo Report\n- Finding: none\n", encoding="utf-8")
        combined_bad = {
            "add_coverage": bad_cov_delta["add_coverage"],
            "add_ceilings": bad_ceil_delta["add_ceilings"],
        }
        (run_dir / "proposed-delta.json").write_text(json.dumps(combined_bad, indent=2), encoding="utf-8")

        image_broker.init_broker("demo-epistemic-run", archive_root=self.root, max_full_images=1)
        img = _make_png(self.root / "raw_one.png")
        img2 = _make_png(self.root / "raw_two.png")
        image_broker.register_frames("demo-epistemic-run", [img, img2], archive_root=self.root)
        image_broker.deliver_frame("demo-epistemic-run", "F0001", archive_root=self.root)
        with self.assertRaises(PermissionError):
            image_broker.deliver_frame("demo-epistemic-run", "F0002", archive_root=self.root)

        with mock.patch.object(check_contribution, "ROOT", self.root):
            rep = check_contribution.inspect_contribution(run_dir)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("evidence_level" in i for i in rep["issues"]), rep["issues"])
        self.assertIsNotNone(rep["broker_ledger"])
        self.assertEqual(rep["broker_ledger"]["budget_denials"], 1)
        self.assertTrue(any("budget denial" in w for w in rep["warnings"]), rep["warnings"])

    def test_portal_status_quiet_banner(self) -> None:
        state_path = self.root / "portal-status.json"
        buf = io.StringIO()
        with mock.patch.object(portal_status, "DEFAULT_PATH", state_path), redirect_stdout(buf):
            rc = portal_status.main(["budget", "familysearch.org", "--quiet-banner"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Portal Budget [ALLOWED]", out)
        self.assertIn("Contract (familysearch.org):", out)
        # Compact output should be <= 3 lines (not the 20-line verbose guardrail banner).
        self.assertLessEqual(len([ln for ln in out.splitlines() if ln.strip()]), 3)

    def test_partial_band_broker_denial_is_advisory_not_strict_warning_and_visual_audit_advisory(self) -> None:
        # FRIC-448 + FRIC-449:
        # (1) Pure partial_band delta with image_broker denial emits broker_advisory (not strict warning).
        # (2) Scan-backed +people/+rels without second-reading.md emits visual_audit_advisory.
        run_dir = self.root / "research" / "contributions" / "demo-partial-visual-run"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "report.md").write_text(
            "## Outcome\nPartial band check found a candidate marriage scan.\n\n"
            "## New leads\nNone identified.\n\n## Handoff\nStaged candidate.\n",
            encoding="utf-8",
        )
        img_rel = "documents/family-history/contributions/demo-partial-visual-run/scan1.png"
        _make_png(self.root / img_rel)
        delta = {
            "run_id": "demo-partial-visual-run",
            "add_sources": [
                {
                    "id": "auto",
                    "alias": "S_SCAN",
                    "title": "Sample register scan",
                    "type": "parish register",
                    "path": img_rel,
                }
            ],
            "add_people": [
                {"id": "candPerson1", "name": "Candidate Person", "branch": "maternal", "living": False}
            ],
            "add_coverage": [
                {
                    "id": "auto",
                    "run_id": "demo-partial-visual-run",
                    "person_ids": ["candPerson1"],
                    "names_checked": ["Candidate Person"],
                    "locality": "Musterstadt",
                    "repository": "FamilySearch",
                    "series": "Taufen",
                    "years": "1790-1800",
                    "status": "partial_band",
                    "evidence_level": "full_read",
                    "scope": "Checked two pages",
                }
            ],
        }
        (run_dir / "proposed-delta.json").write_text(json.dumps(delta, indent=2), encoding="utf-8")

        image_broker.init_broker("demo-partial-visual-run", archive_root=self.root, max_full_images=1)
        f1 = _make_png(self.root / "p_one.png")
        f2 = _make_png(self.root / "p_two.png")
        image_broker.register_frames("demo-partial-visual-run", [f1, f2], archive_root=self.root)
        image_broker.deliver_frame("demo-partial-visual-run", "F0001", archive_root=self.root)
        with self.assertRaises(PermissionError):
            image_broker.deliver_frame("demo-partial-visual-run", "F0002", archive_root=self.root)

        with mock.patch.object(check_contribution, "ROOT", self.root):
            rep = check_contribution.inspect_contribution(run_dir, validate_patch=False)
        self.assertTrue(rep["ok"], rep["issues"])
        self.assertEqual(rep["warnings"], [])
        self.assertTrue(any("budget denial" in a for a in rep["broker_advisory"]), rep["broker_advisory"])
        self.assertTrue(
            any("neutral-filename cross-model visual blind check" in a for a in rep["visual_audit_advisory"]),
            rep["visual_audit_advisory"],
        )

        # Adding a companion second-reading.md clears visual_audit_advisory
        (run_dir / "second-reading.md").write_text(
            "Independent blind reading of scan1.png confirms entry verbatim: 'Candidate Person 1795'.\n",
            encoding="utf-8",
        )
        with mock.patch.object(check_contribution, "ROOT", self.root):
            rep2 = check_contribution.inspect_contribution(run_dir, validate_patch=False)
        self.assertEqual(rep2["visual_audit_advisory"], [])


if __name__ == "__main__":
    unittest.main()
