"""Unit and end-to-end tests for browser_shot_harvester and private_evidence fallback."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
import zlib

from genealogy_harness.engine import browser_shot_harvester as bsh
from genealogy_harness.engine import private_evidence
from genealogy_harness.filelock import lock_exclusive, unlock


def _make_minimal_png(width: int = 2, height: int = 2, rgb: tuple[int, int, int] = (12, 34, 56)) -> bytes:
    """Build a valid minimal RGB PNG with proper CRC and IEND trailer."""
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    idat = zlib.compress(raw)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


class TestBrowserShotHarvester(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.brain = self.root / "brain"
        self.repo = self.root / "repo"
        self.harvest_root = self.repo / ".cache" / "harvested-shots"
        self.brain.mkdir(parents=True)
        self.repo.mkdir(parents=True)
        (self.repo / "project").mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _sandbox(self, conv_id: str) -> Path:
        sdir = self.brain / conv_id / "browser_sandbox" / "screenshots"
        sdir.mkdir(parents=True, exist_ok=True)
        return sdir

    def test_intentional_capture_filter(self) -> None:
        self.assertFalse(bsh.is_intentional_capture("step_1.png"))
        self.assertFalse(bsh.is_intentional_capture("step_594.png"))
        self.assertFalse(bsh.is_intentional_capture("STEP_12.PNG"))
        self.assertFalse(bsh.is_intentional_capture(".hidden_shot.png"))
        self.assertFalse(bsh.is_intentional_capture("step_25_shot_1.txt"))

        self.assertTrue(bsh.is_intentional_capture("step_25_shot_1.png"))
        self.assertTrue(bsh.is_intentional_capture("step_403_shot_1_shot.png"))
        self.assertTrue(bsh.is_intentional_capture("step_343_shot_1_sample_record_1850.png"))
        self.assertTrue(bsh.is_intentional_capture("custom_capture.jpg"))
        self.assertTrue(bsh.is_intentional_capture("custom_capture.webp"))

    def test_complete_image_guard_defers_partial_png(self) -> None:
        sdir = self._sandbox("conv-partial")
        full_png = _make_minimal_png(rgb=(100, 150, 200))
        partial_png = full_png[:-12]  # missing IEND trailer

        shot = sdir / "step_10_shot_1.png"
        shot.write_bytes(partial_png)
        (sdir / "step_10.png").write_bytes(full_png)  # automatic step frame -> ignored

        dir_mtimes: dict[str, float] = {}
        r1 = bsh.harvest_once(
            run_id="run-partial",
            brain_dir=self.brain,
            harvest_root=self.harvest_root,
            min_mtime=time.time() - 60,
            dir_mtimes=dir_mtimes,
        )
        self.assertEqual(r1["harvested_now"], 0)
        self.assertEqual(r1["deferred_incomplete"], 1)
        # Incomplete file must invalidate cached dir_mtime so next tick retries.
        self.assertNotIn("conv-partial", dir_mtimes)

        # Now complete the PNG write.
        shot.write_bytes(full_png)
        r2 = bsh.harvest_once(
            run_id="run-partial",
            brain_dir=self.brain,
            harvest_root=self.harvest_root,
            min_mtime=time.time() - 60,
            dir_mtimes=dir_mtimes,
        )
        self.assertEqual(r2["harvested_now"], 1)
        self.assertEqual(r2["deferred_incomplete"], 0)
        self.assertEqual(r2["total_harvested"], 1)
        self.assertEqual(r2["new_files"][0]["filename"], "step_10_shot_1.png")

    def test_eviction_survival_resolve_collect_and_private_evidence_fallback(self) -> None:
        sdir = self._sandbox("conv-archion")
        png_early = _make_minimal_png(rgb=(11, 22, 33))
        png_late = _make_minimal_png(rgb=(44, 55, 66))
        sha_early = hashlib.sha256(png_early).hexdigest()

        early_path = sdir / "step_25_shot_1.png"
        late_path = sdir / "step_220_shot_1.png"
        early_path.write_bytes(png_early)
        (sdir / "step_25.png").write_bytes(png_early)

        # Harvester catches the early hit while it is still in the ring buffer.
        res1 = bsh.harvest_once(
            run_id="run-archion-band",
            brain_dir=self.brain,
            harvest_root=self.harvest_root,
            min_mtime=time.time() - 60,
        )
        self.assertEqual(res1["harvested_now"], 1)

        # Simulate ring-buffer eviction of early_path while late_path remains live.
        early_path.unlink()
        late_path.write_bytes(png_late)

        # 1. resolve_shots recovers evicted early_path AND reports live late_path.
        resolved = bsh.resolve_shots(
            [str(early_path), str(late_path)],
            brain_dir=self.brain,
            harvest_root=self.harvest_root,
        )
        self.assertEqual(resolved[0]["status"], "harvested_fallback")
        self.assertEqual(resolved[0]["sha256"], sha_early)
        self.assertEqual(resolved[1]["status"], "live")

        # 2. collect_shots gathers BOTH evicted and live captures cleanly.
        out_dir = self.root / "collected"
        col = bsh.collect_shots(
            "conv-archion",
            out_dir,
            brain_dir=self.brain,
            harvest_root=self.harvest_root,
            run_id="run-archion-band",
        )
        self.assertEqual(col["copied_count"], 2)
        self.assertEqual(col["missing"], [])
        self.assertEqual((out_dir / "step_25_shot_1.png").read_bytes(), png_early)
        self.assertEqual((out_dir / "step_220_shot_1.png").read_bytes(), png_late)

        # 3. private_evidence.acquire() transparently uses harvested fallback for evicted source!
        rec = private_evidence.acquire(
            self.repo,
            run_id="run-archion-band",
            name="100001_B010R_hit.png",
            reference="Archion 100001 Bild 10R",
            publisher="Archion",
            url="https://www.archion.de/p/test/",
            source_file=str(early_path),
            skip_manifest=True,
            verify_image=True,
            auto_index=False,
        )
        self.assertEqual(rec["sha256"], sha_early)
        self.assertEqual(rec["copied_from"], "step_25_shot_1.png")
        self.assertTrue(rec["harvested_fallback"])
        self.assertEqual(rec["harvested_run_id"], "run-archion-band")
        acquired_file = self.repo / rec["path"]
        self.assertTrue(acquired_file.is_file())
        self.assertEqual(acquired_file.read_bytes(), png_early)

        # 4. Tampered harvested copy must fail SHA-256 check and NOT be returned.
        harvested_copy = Path(resolved[0]["resolved_path"])
        harvested_copy.write_bytes(_make_minimal_png(rgb=(99, 99, 99)))
        self.assertIsNone(bsh.resolve_evicted_source(self.repo, early_path))

    def test_watch_loop_single_instance_lock_and_live_harvest(self) -> None:
        # Hold the lock manually to confirm second watch exits cleanly as already_running.
        self.harvest_root.mkdir(parents=True, exist_ok=True)
        pid_file = self.harvest_root / "harvester.pid"
        pid_file.write_text(json.dumps({"pid": os.getpid(), "run_id": "run-holder"}), encoding="utf-8")
        lock_path = self.harvest_root / "harvester.lock"
        with lock_path.open("a+", encoding="utf-8") as fh:
            lock_exclusive(fh, blocking=False)
            try:
                res = bsh.watch_loop(
                    "run-dup",
                    brain_dir=self.brain,
                    harvest_root=self.harvest_root,
                    max_runtime_seconds=1.0,
                )
                self.assertEqual(res["status"], "already_running")
                self.assertTrue(res["existing"]["alive"])
            finally:
                unlock(fh)
        pid_file.unlink(missing_ok=True)

        # Run a brief live watch loop while a new browser sandbox appears mid-run.
        sdir = self._sandbox("conv-live")
        png = _make_minimal_png(rgb=(7, 8, 9))

        def _writer() -> None:
            time.sleep(0.12)
            (sdir / "step_42_shot_1.png").write_bytes(png)

        t = threading.Thread(target=_writer)
        t.start()
        summary = bsh.watch_loop(
            "run-live",
            brain_dir=self.brain,
            harvest_root=self.harvest_root,
            interval=0.05,
            max_runtime_seconds=0.8,
        )
        t.join()
        self.assertEqual(summary["status"], "stopped")
        self.assertEqual(summary["harvested_session"], 1)
        st = bsh.status_summary(self.harvest_root, run_id="run-live")
        self.assertEqual(st["runs"][0]["total_shots"], 1)
        self.assertEqual(st["runs"][0]["by_conv"]["conv-live"], 1)

    def test_prune_removes_only_old_runs(self) -> None:
        old_dir = self.harvest_root / "run-old"
        new_dir = self.harvest_root / "run-new"
        old_dir.mkdir(parents=True)
        new_dir.mkdir(parents=True)
        old_mp = old_dir / "manifest.json"
        new_mp = new_dir / "manifest.json"
        old_mp.write_text(json.dumps({"run_id": "run-old", "shots": {}}), encoding="utf-8")
        new_mp.write_text(json.dumps({"run_id": "run-new", "shots": {}}), encoding="utf-8")
        old_ts = time.time() - (20 * 86400)
        os.utime(old_mp, (old_ts, old_ts))

        res = bsh.prune_harvested(self.harvest_root, older_than_days=14.0)
        self.assertEqual(res["removed"], ["run-old"])
        self.assertEqual(res["kept"], ["run-new"])
        self.assertFalse(old_dir.exists())
        self.assertTrue(new_dir.exists())

    def test_default_max_runtime_covers_long_overnight_runs(self) -> None:
        self.assertGreaterEqual(bsh.DEFAULT_MAX_RUNTIME_SECONDS, 16 * 3600.0)
        parsed = bsh._build_parser().parse_args(["watch", "--run-id", "demo-run"])
        self.assertEqual(parsed.max_runtime_seconds, bsh.DEFAULT_MAX_RUNTIME_SECONDS)

    def test_collect_auto_scans_all_run_subdirs_without_run_id_or_manifest(self) -> None:
        png_a = _make_minimal_png(rgb=(1, 2, 3))
        png_b = _make_minimal_png(rgb=(4, 5, 6))
        # File A sits in run-alpha with no manifest entry (simulates unflushed/disk-only mirror)
        dir_a = self.harvest_root / "run-alpha" / "conv-scan"
        dir_a.mkdir(parents=True)
        (dir_a / "step_12_shot_1.png").write_bytes(png_a)
        # File B sits in run-beta with a valid manifest
        sdir = self._sandbox("conv-scan")
        (sdir / "step_34_shot_1.png").write_bytes(png_b)
        bsh.harvest_once(
            run_id="run-beta",
            brain_dir=self.brain,
            harvest_root=self.harvest_root,
            min_mtime=time.time() - 60,
        )
        # Evict live sandbox file so collect must pull from both run-alpha and run-beta
        (sdir / "step_34_shot_1.png").unlink()
        dest = self.root / "collected"
        res = bsh.collect_shots(
            "conv-scan",
            dest,
            brain_dir=self.brain,
            harvest_root=self.harvest_root,
            run_id=None,
        )
        self.assertEqual(res["copied_count"], 2)
        self.assertEqual(res["missing"], [])
        self.assertEqual({f["filename"] for f in res["files"]}, {"step_12_shot_1.png", "step_34_shot_1.png"})
        self.assertTrue((dest / "step_12_shot_1.png").is_file())
        self.assertTrue((dest / "step_34_shot_1.png").is_file())


if __name__ == "__main__":
    unittest.main()
