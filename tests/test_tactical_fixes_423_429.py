"""Regression tests for tactical harness fixes FRIC-423 and FRIC-425–FRIC-429."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from genealogy_harness.engine import (
    brief_compiler,
    check_contribution,
    film_map,
    image_broker,
    portal_status,
    search_log,
)


def _make_png(path: Path, size: tuple[int, int] = (32, 24)) -> Path:
    w, h = size

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    idat = zlib.compress((b"\x00" + bytes([150, 150, 150]) * w) * h)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b""))
    return path


def _init_git_archive(repo: Path) -> None:
    (repo / "family").mkdir(parents=True, exist_ok=True)
    (repo / "project").mkdir(parents=True, exist_ok=True)
    (repo / "research" / "contributions").mkdir(parents=True, exist_ok=True)
    (repo / "family" / "tree.json").write_text(json.dumps({"people": [], "relationships": []}), encoding="utf-8")
    (repo / "family" / "sources.json").write_text(json.dumps({"sources": []}), encoding="utf-8")
    (repo / "project" / "tasks.json").write_text(json.dumps({"tasks": []}), encoding="utf-8")
    (repo / "project" / "frontier-ceilings.json").write_text(json.dumps({"ceilings": []}), encoding="utf-8")
    (repo / "project" / "search-coverage.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
    (repo / "project" / "disambiguations.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
    (repo / "project" / "hypotheses.json").write_text(json.dumps({"hypotheses": []}), encoding="utf-8")
    (repo / "project" / "private-evidence-manifest.json").write_text(json.dumps({"files": []}), encoding="utf-8")
    for cmd in (
        ["git", "init", "--quiet"],
        ["git", "config", "user.name", "Test"],
        ["git", "config", "user.email", "test@example.com"],
        ["git", "config", "commit.gpgsign", "false"],
        ["git", "add", "."],
        ["git", "-c", "commit.gpgsign=false", "commit", "-qm", "init"],
    ):
        subprocess.run(cmd, cwd=repo, check=True, capture_output=True, text=True)


class TestTacticalFixes423To429(unittest.TestCase):
    def test_fric_425_check_contribution_rejects_private_media_binaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "research" / "contributions" / "demo-media-run"
            run_dir.mkdir(parents=True)
            (run_dir / "report.md").write_text(
                "# Demo Run\n\n## Outcome\nChecked parish register.\n\n## New leads\nNone identified.\n\n## Handoff\nDone.\n",
                encoding="utf-8",
            )
            ok_rep = check_contribution.inspect_contribution(run_dir, validate_patch=False)
            self.assertTrue(ok_rep["ok"], ok_rep["issues"])

            (run_dir / "scans").mkdir()
            (run_dir / "scans" / "page01.jpg").write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
            (run_dir / "certificate.pdf").write_bytes(b"%PDF-1.4\n")
            bad_rep = check_contribution.inspect_contribution(run_dir, validate_patch=False)
            self.assertFalse(bad_rep["ok"])
            joined = "\n".join(bad_rep["issues"])
            self.assertIn("FRIC-425", joined)
            self.assertIn("scans/page01.jpg", joined)
            self.assertIn("certificate.pdf", joined)

    def test_fric_426_portal_status_releases_lock_by_owner_or_session_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            psp = Path(tmp) / "portal-status.json"
            now = datetime(2026, 12, 12, 20, 0, 0, tzinfo=timezone.utc)

            # 1. Matching owner without session_id cleanly releases lock
            s1 = portal_status.start_session("archion.de", owner="agy-w1", planned_queries=10, path=psp, now=now)
            self.assertTrue(s1["allowed"])
            r1 = portal_status.record_usage("archion.de", queries=5, owner="agy-w1", status="ok", path=psp, now=now)
            self.assertFalse(r1["stale"])
            self.assertTrue(r1["lock_released"])
            self.assertNotIn("active_session", portal_status.load_status(psp)["portals"]["archion.de"])

            # 2. Matching session_id without owner cleanly releases lock
            s2 = portal_status.start_session("archion.de", owner="agy-w2", planned_queries=10, path=psp, now=now + timedelta(minutes=2))
            self.assertTrue(s2["allowed"])
            r2 = portal_status.record_usage("archion.de", queries=4, session_id=s2["session_id"], status="ok", path=psp, now=now + timedelta(minutes=2))
            self.assertFalse(r2["stale"])
            self.assertTrue(r2["lock_released"])
            self.assertNotIn("active_session", portal_status.load_status(psp)["portals"]["archion.de"])

            # 3. Mismatched owner or wrong session_id stays stale and preserves lock + warns on CLI
            s3 = portal_status.start_session("archion.de", owner="agy-w3", planned_queries=10, path=psp, now=now + timedelta(minutes=5))
            self.assertTrue(s3["allowed"])
            r_wrong_owner = portal_status.record_usage("archion.de", queries=1, owner="other-worker", status="ok", path=psp, now=now + timedelta(minutes=5))
            self.assertTrue(r_wrong_owner["stale"])
            self.assertFalse(r_wrong_owner["lock_released"])
            self.assertEqual(r_wrong_owner["active_session_owner"], "agy-w3")
            self.assertIn("active_session", portal_status.load_status(psp)["portals"]["archion.de"])

            out_buf, err_buf = io.StringIO(), io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = portal_status.main([
                    "record-usage", "archion.de", "--queries", "1", "--owner", "wrong", "--path", str(psp),
                ])
            self.assertEqual(rc, 2)
            self.assertIn("lock_released=False", out_buf.getvalue())
            self.assertIn("WARNING: stale/mismatched", err_buf.getvalue())

    def test_fric_428_task_claim_recovers_dead_pid_and_recover_stale_integration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_git_archive(repo)

            def _claim(*extra: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, "-m", "genealogy_harness.engine.task_claim", *extra],
                    cwd=repo, capture_output=True, text=True, check=False,
                )

            # 1. Dead local PID on integration is auto-recovered by next claimant
            first = json.loads(_claim("claim", "integration", "--owner", "dead-worker").stdout)
            claim_file = repo / ".git" / "agent-claims" / "integration" / "claim.json"
            rec = json.loads(claim_file.read_text(encoding="utf-8"))
            rec["pid"] = 99999999
            rec["hostname"] = socket.gethostname()
            claim_file.write_text(json.dumps(rec), encoding="utf-8")

            second_proc = _claim("claim", "integration", "--owner", "live-worker")
            self.assertEqual(second_proc.returncode, 0, second_proc.stderr)
            second = json.loads(second_proc.stdout)
            self.assertEqual(second["recovered_run_id"], first["run_id"])
            self.assertNotEqual(second["token"], first["token"])

            # 2. TTL-expired integration without PID still blocks by default, but succeeds with --recover-stale
            rec2 = json.loads(claim_file.read_text(encoding="utf-8"))
            rec2.pop("pid", None)
            rec2["heartbeat_utc"] = (datetime.now(timezone.utc) - timedelta(minutes=35)).isoformat()
            claim_file.write_text(json.dumps(rec2), encoding="utf-8")

            blocked = _claim("claim", "integration", "--owner", "third-worker")
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("--recover-stale", blocked.stderr)

            recovered = _claim("claim", "integration", "--owner", "third-worker", "--recover-stale")
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            rec_out = json.loads(recovered.stdout)
            self.assertEqual(rec_out["recovered_run_id"], second["run_id"])

    def test_fric_423_search_log_preserves_entry_order_on_replace_and_append(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / "search-coverage.json"
            base_entry = {
                "repository": "DemoArchive",
                "locality": "Musterstadt",
                "series": "Taufen",
                "years": "1700-1710",
                "archival_id": "100001",
                "names_checked": ["Zellmark"],
                "status": "exhausted_negative",
                "evidence_level": "full_read",
                "scope": "Initial scope",
                "checked_date": "2026-12-12",
                "run_id": "test-run-1",
                "source_ids": [],
                "notes": "",
            }
            initial = {
                "schema_version": 1,
                "entries": [
                    {**base_entry, "id": "COV-1000"},
                    {**base_entry, "id": "COV-999"},
                    {**base_entry, "id": "COV-050"},
                ],
            }
            reg.write_text(json.dumps(initial, indent=2), encoding="utf-8")

            # Replace middle entry COV-999 in-place without reordering COV-1000 or COV-050
            parser = search_log.build_parser()
            args_rep = parser.parse_args([
                "--file", str(reg), "add", "--id", "COV-999",
                "--repository", "DemoArchive", "--locality", "Musterstadt",
                "--series", "Taufen", "--years", "1700-1710", "--names", "Zellmark",
                "--status", "exhausted_negative", "--evidence-level", "full_read",
                "--scope", "Updated scope in place", "--run-id", "test-run-2",
            ])
            search_log.cmd_add(args_rep)
            after_rep = json.loads(reg.read_text(encoding="utf-8"))["entries"]
            self.assertEqual([e["id"] for e in after_rep], ["COV-1000", "COV-999", "COV-050"])
            self.assertEqual(after_rep[1]["scope"], "Updated scope in place")

            # Append new entry COV-1001 at end without resorting prior rows
            args_new = parser.parse_args([
                "--file", str(reg), "add", "--id", "COV-1001",
                "--repository", "DemoArchive", "--locality", "Musterstadt",
                "--series", "Trauungen", "--years", "1700-1710", "--names", "Zellmark",
                "--status", "exhausted_negative", "--evidence-level", "full_read",
                "--scope", "Appended entry", "--run-id", "test-run-3",
            ])
            search_log.cmd_add(args_new)
            after_new = json.loads(reg.read_text(encoding="utf-8"))["entries"]
            self.assertEqual([e["id"] for e in after_new], ["COV-1000", "COV-999", "COV-050", "COV-1001"])

    def test_fric_429_frame_anchor_interpolation_and_brief_hints(self) -> None:
        # 1. Extract from both structured landmarks and free-text scopes
        landmarks = [
            {"range": "1-70", "label": "Item 1: 1816-1847"},  # multi-decade block -> ignored
            {"range": "7", "label": "1866 start"},
            {"range": "150", "label": "Apr 1872"},
            {"range": "260", "label": "Aug-Sep 1876"},
        ]
        anc = film_map.extract_frame_year_anchors(landmarks=landmarks)
        self.assertEqual(len(anc), 3)
        est = film_map.interpolate_frame(anc, 1874.0, total_images=720)
        self.assertIsNotNone(est)
        assert est is not None
        self.assertEqual(est["method"], "interpolated")
        self.assertGreater(est["estimated_frame"], 150)
        self.assertLess(est["estimated_frame"], 260)

        txt_anc = film_map.extract_frame_year_anchors(
            texts=["Archion 100001 Bild 56 -> 1703, Bild 75 -> 1709 (chronological baptisms)"]
        )
        self.assertEqual([(f, y) for f, y, _ in txt_anc], [(56, 1703.0), (75, 1709.0)])
        est_txt = film_map.interpolate_frame(txt_anc, 1706.0)
        self.assertIsNotNone(est_txt)
        assert est_txt is not None
        self.assertEqual(est_txt["estimated_frame"], 66)

        # 2. Verify brief_compiler surfaces calibrated starting-frame hints
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "family").mkdir()
            (root / "project").mkdir()
            tree = {
                "people": [{
                    "id": "hansZellmark",
                    "name": "Hans Zellmark",
                    "events": [{"type": "birth", "date": "1706", "place": "Musterstadt, Saxony-Anhalt", "source": "S1"}],
                }],
                "relationships": [],
            }
            (root / "family" / "tree.json").write_text(json.dumps(tree), encoding="utf-8")
            fake_cov = {
                "entries": [{
                    "id": "COV-500",
                    "repository": "Archion",
                    "locality": "Musterstadt",
                    "series": "Taufen",
                    "years": "1700-1715",
                    "archival_id": "Archion 100001",
                    "names_checked": ["Zellmark"],
                    "status": "exhausted_negative",
                    "scope": "Musterstadt KB: Bild 56 -> 1703, Bild 75 -> 1709",
                    "notes": "",
                    "people": ["hansZellmark"],
                }]
            }
            with mock.patch.object(brief_compiler, "load_registry", return_value=fake_cov), \
                 mock.patch.object(brief_compiler, "lookup_films", return_value=[]), \
                 mock.patch.object(brief_compiler, "query_disambig", return_value=[]), \
                 mock.patch.object(brief_compiler, "query_hypotheses", return_value=[]), \
                 mock.patch.object(brief_compiler, "evaluate_portals", return_value={"needs_user": []}):
                brief = brief_compiler.compile_brief(
                    person_id="hansZellmark",
                    tree_path=root / "family" / "tree.json",
                    db_path=root / ".cache" / "missing.db",
                    include_fan=False,
                    include_lifepath=False,
                    include_dna=False,
                )
            self.assertIn("Frame calibration hint", brief)
            self.assertIn("Archion 100001", brief)
            self.assertIn("~frame 66", brief)

    def test_fric_429_image_broker_remaining_budget_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            imgs = [_make_png(root / "raw" / f"p{i}.png") for i in range(1, 5)]
            image_broker.init_broker("run-budget-tel", archive_root=root, max_full_images=4, max_sheets=2, max_crops=6)
            image_broker.register_frames("run-budget-tel", imgs, archive_root=root)

            def _fake_sheet(_batch, _frames, path, **_kw):
                shutil.copyfile(imgs[0], path)

            with mock.patch.object(image_broker, "_render_sheet_pillow", side_effect=_fake_sheet):
                sh = image_broker.build_contact_sheets("run-budget-tel", archive_root=root, cols=2, rows=2)
            self.assertEqual(sh["sheets_remaining"], 1)
            self.assertEqual(sh["full_images_remaining"], 4)
            self.assertEqual(sh["crops_remaining"], 6)
            self.assertIn("remaining_mb", sh)
            self.assertFalse(sh["crop_recommended"])

            # After delivering 1 full image, 3 remain -> triggers crop_recommended=True + budget_warning
            d1 = image_broker.deliver_frame("run-budget-tel", "F0001", archive_root=root)
            self.assertEqual(d1["full_images_remaining"], 3)
            self.assertEqual(d1["sheets_remaining"], 1)
            self.assertEqual(d1["crops_remaining"], 6)
            self.assertIn("bytes_remaining", d1)
            self.assertTrue(d1["crop_recommended"])
            self.assertIn("budget_warning", d1)

            st = image_broker.broker_status("run-budget-tel", archive_root=root)
            self.assertEqual(st["remaining"]["full_images_remaining"], 3)
            self.assertTrue(st["remaining"]["crop_recommended"])

    def test_p0_search_log_add_preserves_existing_metadata_fields_on_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / "search-coverage.json"
            reg.write_text(json.dumps({
                "schema_version": 1,
                "entries": [{
                    "id": "COV-500",
                    "repository": "Demo State Archive",
                    "locality": "Beispielhausen",
                    "series": "Feldmark map",
                    "years": "1761",
                    "archival_id": "v0000001",
                    "names_checked": ["Tarnholt"],
                    "status": "exhausted_negative",
                    "evidence_level": "full_read",
                    "scope": "Old scope",
                    "checked_date": "2026-12-12",
                    "run_id": "run-1",
                    "source_ids": ["S100"],
                    "url": "https://example.com/record/v0000001",
                    "person_ids": ["ottoTarnholt"],
                    "people": ["ottoTarnholt"],
                    "result_summary": "Keep me intact",
                    "notes": "Original note",
                }],
            }, indent=2), encoding="utf-8")

            parser = search_log.build_parser()
            args = parser.parse_args([
                "--file", str(reg), "add", "--id", "COV-500",
                "--repository", "Demo State Archive", "--locality", "Beispielhausen",
                "--series", "Feldmark map", "--years", "1761", "--names", "Tarnholt,Tarnhold",
                "--status", "exhausted_negative", "--evidence-level", "full_read",
                "--scope", "Updated scope reading all 100 parcels", "--run-id", "run-2",
            ])
            search_log.cmd_add(args)
            updated = json.loads(reg.read_text(encoding="utf-8"))["entries"][0]
            self.assertEqual(updated["scope"], "Updated scope reading all 100 parcels")
            self.assertEqual(updated["url"], "https://example.com/record/v0000001")
            self.assertEqual(updated["person_ids"], ["ottoTarnholt"])
            self.assertEqual(updated["people"], ["ottoTarnholt"])
            self.assertEqual(updated["archival_id"], "v0000001")
            self.assertEqual(updated["source_ids"], ["S100"])
            self.assertEqual(updated["notes"], "Original note")
            self.assertEqual(updated["result_summary"], "Keep me intact")

    def test_p0_ocr_screening_contradiction_rejected_across_all_gates(self) -> None:
        from genealogy_harness.engine import tree_patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_git_archive(root)
            reg = root / "project" / "search-coverage.json"

            # 1. search_log rejects exhausted_negative claiming OCR screen
            parser = search_log.build_parser()
            bad_args = parser.parse_args([
                "--file", str(reg), "add", "--repository", "Internet Archive",
                "--locality", "Musterstadt", "--series", "History vols", "--years", "1700-1800",
                "--names", "Brandequist", "--status", "exhausted_negative", "--evidence-level", "full_read",
                "--scope", "Full OCR screen across 5 digitized volumes (_djvu.txt)", "--run-id", "r1",
            ])
            with self.assertRaises(ValueError) as ctx:
                search_log.cmd_add(bad_args)
            self.assertIn("partial_band", str(ctx.exception))

            # 2. Same OCR screen succeeds as partial_band
            ok_args = parser.parse_args([
                "--file", str(reg), "add", "--repository", "Internet Archive",
                "--locality", "Musterstadt", "--series", "History vols", "--years", "1700-1800",
                "--names", "Brandequist", "--status", "partial_band",
                "--scope", "Full OCR screen across 5 digitized volumes (_djvu.txt)", "--run-id", "r1",
            ])
            search_log.cmd_add(ok_args)

            # 3. tree_patch rejects OCR-only exhausted_negative, accepts explicit visual full read
            bad_delta = {
                "add_coverage": [{
                    "id": "COV-900",
                    "repository": "PBC",
                    "locality": "Danzig",
                    "series": "Addressbook",
                    "years": "1880",
                    "names_checked": ["Zellmark"],
                    "status": "exhausted_negative",
                    "evidence_level": "full_read",
                    "scope": "Apple-Vision-OCR-screened all 154 pages",
                    "checked_date": "2026-12-12",
                    "run_id": "r2",
                }]
            }
            with self.assertRaises(ValueError) as ctx2:
                tree_patch.apply_patch(bad_delta, root=root, dry_run=True)
            self.assertIn("partial_band", str(ctx2.exception))

            good_delta = {
                "add_coverage": [{
                    **bad_delta["add_coverage"][0],
                    "scope": "Visually read every page at 1:1 native resolution after OCR missed Fraktur.",
                }]
            }
            res = tree_patch.apply_patch(good_delta, root=root, dry_run=True)
            self.assertIn("COV-900", res["added_coverage"])

            # 4. check_contribution rejects OCR-only exhausted_negative in proposed-delta.json
            run_dir = root / "research" / "contributions" / "r2"
            run_dir.mkdir(parents=True)
            (run_dir / "report.md").write_text(
                "# R2\n\n## Outcome\nScreened.\n\n## New leads\nNone identified.\n\n## Handoff\nDone.\n",
                encoding="utf-8",
            )
            (run_dir / "proposed-delta.json").write_text(json.dumps(bad_delta), encoding="utf-8")
            rep = check_contribution.inspect_contribution(run_dir, validate_patch=False)
            self.assertFalse(rep["ok"])
            self.assertTrue(any("partial_band" in i for i in rep["issues"]))

    def test_p1_image_broker_crop_context_pad_expands_and_clamps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = _make_png(root / "raw" / "page.png", size=(100, 80))
            image_broker.init_broker("run-pad", archive_root=root, max_full_images=2, max_sheets=1, max_crops=4)
            # Dimension probing needs Pillow, sips or ffprobe, none of which a bare install guarantees
            with mock.patch.object(image_broker, "_probe_image_dims", return_value=(100, 80)):
                image_broker.register_frames("run-pad", [img], archive_root=root)

            captured: list[tuple[int, int, int, int]] = []

            def _fake_crop(src: Path, dest: Path, box: tuple[int, int, int, int]) -> None:
                captured.append(box)
                shutil.copyfile(src, dest)

            with mock.patch.object(image_broker, "_crop_image", side_effect=_fake_crop):
                res = image_broker.deliver_frame(
                    "run-pad", "F0001", archive_root=root, box=(20, 15, 30, 20), context_pad=10
                )
                clamped = image_broker.deliver_frame(
                    "run-pad", "F0001", archive_root=root, box=(5, 5, 90, 70), context_pad=25
                )
            self.assertEqual(res["effective_box"], [10, 5, 50, 40])
            self.assertEqual(res["context_pad"], 10)
            self.assertEqual(captured[0], (10, 5, 50, 40))
            # Clamped to image dimensions (0, 0, 100, 80)
            self.assertEqual(clamped["effective_box"], [0, 0, 100, 80])
            self.assertEqual(captured[1], (0, 0, 100, 80))


if __name__ == "__main__":
    unittest.main()
