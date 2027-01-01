"""Unit tests for dual-repo runtime improvements:
1. Blackboard & private_evidence read-only .git fallback to .cache (CRDT union).
2. Incremental private_evidence.inventory() stat-cache reuse & --full invalidation.
3. tree_audit / tree_patch --dry-run parity for site/lives.json occupation sources.
4. check_contribution / blackboard OCC filtering of .integrated.json, .superseded.json, and no-op deltas.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from genealogy_harness.engine import blackboard, check_contribution, private_evidence, tree_audit, tree_patch


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)


class TestDualRepoFixes(unittest.TestCase):
    def test_blackboard_falls_back_to_cache_and_unions_crdt_when_git_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_git_repo(repo)
            # First write a lease into normal writable .git
            res1 = blackboard.lease_unit(
                archival_id="FILM-001",
                band="1800-1810",
                service="coordinator",
                run_id="run-a",
                root=repo,
            )
            self.assertTrue(res1["granted"])
            git_dir = repo / ".git"
            self.assertTrue((git_dir / "nexus-blackboard.jsonl").is_file())

            # Simulate workspace-write sandbox where .git is read-only.
            # POSIX non-root enforces chmod 0555 on directories; Windows NTFS ignores
            # directory chmod bits, so fall back to mocking _can_write_dir for .git there.
            use_real_chmod = os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() != 0
            orig_can_write = blackboard._can_write_dir

            def _readonly_git_can_write(directory: Path) -> bool:
                if Path(directory).resolve() == git_dir.resolve():
                    return False
                return orig_can_write(directory)

            if use_real_chmod:
                os.chmod(git_dir, 0o555)
            else:
                blackboard._can_write_dir = _readonly_git_can_write
            try:
                events_p, lock_p = blackboard.blackboard_paths(repo)
                self.assertEqual(events_p.parent.name, ".cache")
                self.assertEqual(lock_p.parent.name, ".cache")

                # Worker can still broadcast negative bands and leases via .cache
                neg = blackboard.record_negative_band(
                    archival_id="FILM-002",
                    band="1810-1820",
                    service="codex",
                    run_id="run-b",
                    scope="empty",
                    root=repo,
                )
                self.assertTrue(neg["unit_id"])

                # CRDT load_state merges BOTH .git and .cache logs seamlessly
                state = blackboard.load_state(repo)
                self.assertIn(res1["unit_id"], state.leases)
                self.assertIn(neg["unit_id"], state.negative_bands)

                # Collision check sees coordinator's .git lease even while .git is read-only
                coll = blackboard.check_collision(
                    archival_id="FILM-001",
                    band="1800-1810",
                    service="codex",
                    run_id="run-b",
                    root=repo,
                )
                self.assertTrue(coll["collision"])
                self.assertEqual(coll["reason"], "active_unit_lease")
            finally:
                if use_real_chmod:
                    os.chmod(git_dir, 0o755)
                else:
                    blackboard._can_write_dir = orig_can_write

            # Coordinator with writable .git also sees the worker's .cache negative band
            state_after = blackboard.load_state(repo)
            self.assertIn(neg["unit_id"], state_after.negative_bands)

    def test_private_evidence_incremental_inventory_and_readonly_git_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_git_repo(repo)
            (repo / "project").mkdir()
            doc_dir = repo / "documents/sample"
            doc_dir.mkdir(parents=True)
            f1 = doc_dir / "scan1.txt"
            f2 = doc_dir / "scan2.txt"
            f1.write_text("alpha", encoding="utf-8")
            f2.write_text("beta", encoding="utf-8")

            manifest = repo / "project/private-evidence-manifest.json"
            recs1 = private_evidence.inventory(root=repo, manifest_path=manifest)
            self.assertEqual(len(recs1), 2)
            self.assertTrue((repo / ".cache/evidence-stat-cache.json").is_file())

            # Incremental pass on unchanged files should NOT invoke digest()
            hash_calls: list[Path] = []
            orig_digest = private_evidence.digest

            def counting_digest(p: Path) -> str:
                hash_calls.append(Path(p))
                return orig_digest(p)

            private_evidence.digest = counting_digest
            try:
                recs2 = private_evidence.inventory(root=repo, manifest_path=manifest)
                self.assertEqual(len(recs2), 2)
                self.assertEqual(hash_calls, [])

                # Modifying one file triggers hashing ONLY for that file
                f2.write_text("beta-updated-longer", encoding="utf-8")
                recs3 = private_evidence.inventory(root=repo, manifest_path=manifest)
                self.assertEqual(len(recs3), 2)
                self.assertEqual([p.name for p in hash_calls], ["scan2.txt"])

                # full=True hashes every file regardless of cache
                hash_calls.clear()
                recs4 = private_evidence.inventory(root=repo, manifest_path=manifest, full=True)
                self.assertEqual(len(recs4), 2)
                self.assertEqual(sorted(p.name for p in hash_calls), ["scan1.txt", "scan2.txt"])

                # verify(use_stat_cache=True) reuses cache without hashing, but catches byte tampering
                hash_calls.clear()
                private_evidence.verify(recs4, repo, use_stat_cache=True)
                self.assertEqual(hash_calls, [])
                f1.write_text("ALPHA", encoding="utf-8")  # same size, newer mtime & different bytes
                st = f1.stat()
                os.utime(f1, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
                with self.assertRaises(ValueError):
                    private_evidence.verify(recs4, repo, use_stat_cache=True)
            finally:
                private_evidence.digest = orig_digest

            # Read-only .git and existing evidence.lock falls back to .cache/evidence.lock
            git_dir = repo / ".git"
            ev_lock = git_dir / "evidence.lock"
            if ev_lock.exists():
                os.chmod(ev_lock, 0o444)
            os.chmod(git_dir, 0o555)
            try:
                lock_p = private_evidence._evidence_lock_path(repo)
                self.assertEqual(lock_p.parent.name, ".cache")
                self.assertEqual(lock_p.name, "evidence.lock")
            finally:
                os.chmod(git_dir, 0o755)
                if ev_lock.exists():
                    os.chmod(ev_lock, 0o644)

    def test_tree_audit_and_patch_dry_run_catch_unlinked_occupation_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            (repo / "family").mkdir(parents=True)
            (repo / "site").mkdir(parents=True)
            (repo / "project").mkdir(parents=True)
            tree_data = {
                "schema_version": 2,
                "root": "p1",
                "people": [
                    {
                        "id": "p1",
                        "name": "Alex Doe",
                        "sources": [],
                        "events": [
                            {"type": "military", "date": "1778", "status": "documented", "source": "S1"}
                        ],
                    }
                ],
                "relationships": [],
            }
            sources_data = {
                "sources": [
                    {"id": "S1", "title": "Roll 1", "type": "military record"},
                    {"id": "S2", "title": "Roll 2", "type": "military record"},
                ]
            }
            lives_data = {
                "occupations": {
                    "p1": [{"label": "Soldier", "kind": "army", "source": "S1", "year": 1778}]
                }
            }
            (repo / "family/tree.json").write_text(json.dumps(tree_data), encoding="utf-8")
            (repo / "family/sources.json").write_text(json.dumps(sources_data), encoding="utf-8")
            (repo / "site/lives.json").write_text(json.dumps(lives_data), encoding="utf-8")

            ok_audit = tree_audit.audit_tree(repo / "family/tree.json", archive_root=repo)
            self.assertEqual(ok_audit["error_count"], 0)

            # Drop S1 from p1.sources and events -> must fail with OCCUPATION_UNLINKED_SOURCE
            broken_tree = json.loads(json.dumps(tree_data))
            broken_tree["people"][0]["sources"] = ["S2"]
            broken_tree["people"][0]["events"] = [
                {"type": "military", "date": "1778", "status": "documented", "source": "S2"}
            ]
            (repo / "family/tree.json").write_text(json.dumps(broken_tree), encoding="utf-8")
            bad_audit = tree_audit.audit_tree(repo / "family/tree.json", archive_root=repo)
            codes = {i["code"] for i in bad_audit["errors"]}
            self.assertIn("OCCUPATION_UNLINKED_SOURCE", codes)

            # Restore valid tree and verify tree_patch dry-run raises ValueError on dropped occupation source S1
            (repo / "family/tree.json").write_text(json.dumps(tree_data), encoding="utf-8")
            bad_delta = {
                "update_people": [
                    {
                        "id": "p1",
                        "add_sources": ["S2"],
                        "events": [
                            {"type": "military", "date": "1778", "status": "documented", "source": "S2"}
                        ],
                    }
                ]
            }
            with self.assertRaises(ValueError) as ctx:
                tree_patch.apply_patch(bad_delta, root=repo, dry_run=True)
            self.assertIn("Occupation source S1 in site/lives.json is not linked to p1", str(ctx.exception))

    def test_occ_plan_filters_integrated_superseded_and_noop_deltas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            (repo / "family").mkdir(parents=True)
            (repo / "project").mkdir(parents=True)
            (repo / "family/tree.json").write_text(json.dumps({"people": [], "relationships": []}), encoding="utf-8")
            (repo / "family/sources.json").write_text(json.dumps({"sources": []}), encoding="utf-8")
            (repo / "project/search-coverage.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
            _init_git_repo(repo)
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "--no-gpg-sign", "-m", "init"], cwd=repo, check=True)

            contrib = repo / "research/contributions"
            # 1. Integrated run
            d_int = contrib / "run-integrated"
            d_int.mkdir(parents=True)
            (d_int / "proposed-delta.json").write_text(json.dumps({"add_leads": [{"title": "x"}]}), encoding="utf-8")
            from genealogy_harness.engine import integrity
            proposal = json.loads((d_int / "proposed-delta.json").read_text())
            (d_int / ".integrated.json").write_text(json.dumps({
                "proposal_sha256": integrity.digest(proposal), "operation_counts": integrity.counts(proposal),
                "patch_file": "proposed-delta.json"}), encoding="utf-8")

            # 2. Superseded run
            d_sup = contrib / "run-superseded"
            d_sup.mkdir(parents=True)
            (d_sup / "proposed-delta.json").write_text(json.dumps({"add_people": [{"id": "pX"}]}), encoding="utf-8")
            (d_sup / ".superseded.json").write_text(json.dumps({"superseded_by": "run-real"}), encoding="utf-8")

            # 3. Empty no-op delta
            d_noop = contrib / "run-noop"
            d_noop.mkdir(parents=True)
            (d_noop / "proposed-delta.json").write_text(json.dumps({"run_id": "run-noop"}), encoding="utf-8")

            # 4. Real pending delta
            d_real = contrib / "run-real"
            d_real.mkdir(parents=True)
            (d_real / "proposed-delta.json").write_text(
                json.dumps({"add_people": [{"id": "pReal", "name": "Real Person"}]}),
                encoding="utf-8",
            )

            unint_ids = [r["run_id"] for r in check_contribution.find_unintegrated_runs(repo)]
            self.assertNotIn("run-integrated", unint_ids)
            self.assertNotIn("run-superseded", unint_ids)
            self.assertIn("run-real", unint_ids)

            plan = blackboard.build_live_occ_plan(repo)
            self.assertEqual(plan["conflict_free_singletons"], ["run-real"])
            self.assertEqual(plan["noop_skipped"], ["run-noop"])
            self.assertEqual(plan["active_pending_deltas"], 1)

    def test_evidence_files_prunes_scratch_and_avoids_per_file_config_reload(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            (repo / "family").mkdir(parents=True)
            cfg = {
                "archive": {"default_root": "p1"},
                "perspectives": [{"id": "p1", "label": "P1", "tier": "primary_bio"}],
                "worlds": [{"id": "w1", "name": "W1", "anchors": ["p1"]}],
                "paths": {"contributions_media_dir": "documents/contributions"},
            }
            (repo / "archive.config.json").write_text(json.dumps(cfg), encoding="utf-8")
            # Intentionally invalid tree.json: config loader must NOT touch it when config is complete
            (repo / "family/tree.json").write_text("{invalid json", encoding="utf-8")

            from genealogy_harness import config as gh_config

            loaded = gh_config.load_archive_config(repo)
            self.assertEqual(loaded["archive"]["default_root"], "p1")

            run_dir = repo / "documents/contributions/run-01"
            (run_dir / "crops").mkdir(parents=True)
            (run_dir / "screen").mkdir(parents=True)
            for idx in range(5):
                (run_dir / f"doc_{idx}.jpg").write_bytes(b"img")
            (run_dir / "crops/crop_0.jpg").write_bytes(b"crop")
            (run_dir / "screen/thumb.jpg").write_bytes(b"thumb")
            (run_dir / ".DS_Store").write_bytes(b"ds")

            with mock.patch.object(
                private_evidence,
                "_contributions_media_dir",
                wraps=private_evidence._contributions_media_dir,
            ) as spy:
                found = private_evidence.evidence_files(repo)
                self.assertEqual(spy.call_count, 1)
            rel_names = sorted(p.relative_to(repo).as_posix() for p in found)
            self.assertEqual(
                rel_names,
                [f"documents/contributions/run-01/doc_{idx}.jpg" for idx in range(5)],
            )

    def test_load_disambiguated_pairs_honors_pairwise_distinct_from_person_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            (repo / "family").mkdir(parents=True)
            (repo / "project").mkdir(parents=True)
            dis_data = {
                "entries": [
                    {
                        "id": "DIS-1",
                        "namesake_name": "Example Alderpot (fl. 1665) vs. Example Birchpan (fl. 1665)",
                        "distinct_from_person_ids": ["pAlderpot", "pBirchpan"],
                        "proven_identity": "Two distinct competing candidate fathers.",
                    },
                    {
                        "id": "DIS-2",
                        "namesake_name": "External Unrelated Namesake (1670)",
                        "distinct_from_person_ids": ["pUnrelatedA", "pUnrelatedB"],
                        "proven_identity": "Unrelated townsman ruled out against two residents.",
                    },
                ]
            }
            (repo / "project/disambiguations.json").write_text(json.dumps(dis_data), encoding="utf-8")
            pairs = tree_audit._load_disambiguated_pairs(repo / "family/tree.json")
            self.assertIn(("pAlderpot", "pBirchpan"), pairs)
            self.assertNotIn(("pUnrelatedA", "pUnrelatedB"), pairs)


if __name__ == "__main__":
    unittest.main()
