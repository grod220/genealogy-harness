"""Regression test for 2026-12-30 closeout tactical fix:
private_evidence.inventory --exclude-prefix skipping in-flight worker contribution dirs.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from genealogy_harness.engine import private_evidence


class TestPrivateEvidenceInventoryExcludePrefix(unittest.TestCase):
    def test_exclude_prefix_skips_active_worker_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            committed_dir = root / "documents/family-history/contributions/done-wave"
            active_dir = root / "documents/family-history/contributions/active-worker"
            committed_dir.mkdir(parents=True)
            active_dir.mkdir(parents=True)
            (committed_dir / "scan1.jpg").write_bytes(b"fake-jpg-bytes-1")
            (active_dir / "scratch.jpg").write_bytes(b"in-flight-bytes")
            manifest = root / "project/private-evidence-manifest.json"
            manifest.parent.mkdir(parents=True)

            private_evidence.inventory(
                root=root,
                manifest_path=manifest,
                exclude_prefixes=["documents/family-history/contributions/active-worker/"],
            )
            data = json.loads(manifest.read_text())
            paths = [entry["path"] for entry in data["files"]]
            self.assertEqual(paths, ["documents/family-history/contributions/done-wave/scan1.jpg"])


if __name__ == "__main__":
    unittest.main()
