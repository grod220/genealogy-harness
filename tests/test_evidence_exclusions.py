"""Regression tests for cache & compiler-artifact exclusions in private_evidence."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess

from genealogy_harness.engine import private_evidence


class TestEvidenceExclusions(unittest.TestCase):
    def test_parallel_acquisition_uses_configured_media_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "inventory.json"
            manifest.write_text('{"files": []}', encoding="utf-8")
            scan = root / "documents/fieldwork/new/scan.jpg"
            scan.parent.mkdir(parents=True)
            scan.write_bytes(b"sample")
            with patch.object(private_evidence, "ROOT", root), \
                    patch.object(private_evidence, "MANIFEST", manifest), \
                    patch.object(private_evidence, "_contributions_media_dir", return_value="documents/fieldwork"), \
                    patch("sys.argv", ["private_evidence", "check", "--ignore-untracked-contributions"]), \
                    patch("subprocess.run") as git:
                git.return_value = subprocess.CompletedProcess([], 0, "")
                private_evidence.main()
                self.assertIn("documents/fieldwork", git.call_args.args[0])
                git.return_value = subprocess.CompletedProcess([], 0, "research/contributions/new/report.md")
                with self.assertRaisesRegex(ValueError, "need inventory"):
                    private_evidence.main()
                git.return_value = subprocess.CompletedProcess([], 1, "")
                with self.assertRaisesRegex(ValueError, "Git index"):
                    private_evidence.main()

    def test_excludes_swift_and_broker_caches_anywhere_under_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            contrib = root / "documents/family-history/contributions/run-demo"
            real_scan = contrib / "parish_1736_marriage.png"
            real_scan.parent.mkdir(parents=True, exist_ok=True)
            real_scan.write_bytes(b"\x89PNG\r\n\x1a\nfake")

            ignored_files = [
                contrib / ".cache/swift-cache/ABC/AppKit-123.pcm",
                contrib / ".cache/image-broker/run-demo/delivered/page1.jpg",
                contrib / ".swift-cache/XYZ/Foundation-456.pcm",
                contrib / "ModuleCache.noindex/Swift-789.pcm",
                contrib / "__pycache__/helper.pyc",
                contrib / "screen/contact_sheet.jpg",
                contrib / "stray_module.pcm",
                contrib / "stray.swiftmodule",
                root / "documents/.cache/temp.jpg",
            ]
            for path in ignored_files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"cache-bytes")

            found = private_evidence.evidence_files(root)
            self.assertEqual(found, [real_scan])

            for path in ignored_files:
                self.assertTrue(
                    private_evidence.is_ignored_evidence_path(path, root),
                    f"Expected ignored: {path}",
                )
            self.assertFalse(private_evidence.is_ignored_evidence_path(real_scan, root))

    def test_inventory_skips_cache_dirs_and_counts_only_real_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            contrib = root / "documents/family-history/contributions/run-clean"
            real_scan = contrib / "record.pdf"
            real_scan.parent.mkdir(parents=True, exist_ok=True)
            real_scan.write_bytes(b"%PDF-1.4\n%test\n")

            cache_pcm = contrib / ".swift-cache/AA14/AppKit.pcm"
            cache_pcm.parent.mkdir(parents=True, exist_ok=True)
            cache_pcm.write_bytes(b"binary-pcm-cache")

            manifest = root / "project/private-evidence-manifest.json"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            records = private_evidence.inventory(root=root, manifest_path=manifest, full=True)
            self.assertEqual([r["path"] for r in records], ["documents/family-history/contributions/run-clean/record.pdf"])


if __name__ == "__main__":
    unittest.main()
