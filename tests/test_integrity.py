"""Synthetic regression coverage for the shared integration and reservation boundaries."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from genealogy_harness.engine import blackboard as bb
from genealogy_harness.engine import check_contribution, integrity, portal_status as portals, tree_patch, wave_ops


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.status = self.root / "project/portal-status.json"
        self.status.parent.mkdir()
        self.unit = dict(root=self.root, service="test", run_id="w", archival_id="unit")
        self.origin = "example.org"
        self.delta = {"author": "producer", "merge_people": [{"keep": "alpha", "drop": "beta"}]}

    def review(self, directory, reviewer="other", disposition="verified"):
        (directory / "second-reading.md").write_text(
            f"Reviewer: {reviewer}\nProposal SHA256: {integrity.digest(self.delta)}\n"
            "Evidence locator: register, page 1\nLiteral reading: two names for the same child\n"
            f"Integration disposition: {disposition}\n", encoding="utf-8")

    def test_closing_search_requires_an_independent_revision_bound_reading(self):
        self.delta = {"author": "codex", "add_ceilings": [
            {"person_id": "alpha", "state": "offline_wall", "evidence_level": "full_read",
             "reason": "The only copy is in storage."}]}
        path = self.root / "proposed-delta.json"
        path.write_text(json.dumps(self.delta))
        self.assertTrue(integrity.consequential(self.delta))
        self.assertFalse(integrity.consequential({"add_ceilings": []}))
        with self.assertRaisesRegex(ValueError, "Missing independent"):
            integrity.verify_bundle(self.delta, path, [])
        for reviewer in ("codex-reader", "other"):
            self.review(self.root, reviewer)
            with self.assertRaisesRegex(ValueError, "provider"):
                integrity.verify_bundle(self.delta, path, [])
        self.review(self.root, "claude-reader")
        receipt = integrity.verify_bundle(self.delta, path, [self.root])
        self.assertEqual(receipt[self.root.resolve()]["reviewer"], "claude-reader")
        self.delta["add_ceilings"][0]["reason"] = "A different conclusion"
        path.write_text(json.dumps(self.delta))
        with self.assertRaisesRegex(ValueError, "another proposal revision"):
            integrity.verify_bundle(self.delta, path, [])

    def test_review_is_revision_bound_and_independent(self):
        for name, outcome in (("producer", "verified"), ("other", "qualified"), ("other", "rejected")):
            self.review(self.root, name, outcome)
            with self.assertRaises(ValueError):
                integrity.require_review(self.delta, self.root)
        self.review(self.root)
        self.assertEqual(integrity.require_review(self.delta, self.root), "other")
        with self.assertRaisesRegex(ValueError, "revision"):
            integrity.require_review(dict(self.delta, notes="new"), self.root)

    def test_review_requires_a_different_model_provider(self):
        """A consequential change may not be checked by the same company's model that proposed it."""
        same_provider = {"author": "codex-w3-archion", "merge_people": [{"keep": "alpha", "drop": "beta"}]}
        self.delta = same_provider
        self.review(self.root, reviewer="codex/gpt-6.2-sol")
        with self.assertRaisesRegex(ValueError, "different model provider"):
            integrity.require_review(same_provider, self.root)

        # A reviewer from another company is accepted.
        self.review(self.root, reviewer="claude/opus-5-6")
        self.assertEqual(integrity.require_review(same_provider, self.root), "claude/opus-5-6")

        # An unidentifiable provider on either side must never be guessed at, and never blocks.
        self.review(self.root, reviewer="verifier-2")
        self.assertEqual(integrity.require_review(same_provider, self.root), "verifier-2")
        neutral = {"author": "overnight-w7", "merge_people": [{"keep": "alpha", "drop": "beta"}]}
        self.delta = neutral
        self.review(self.root, reviewer="codex/gpt-6.2-sol")
        self.assertEqual(integrity.require_review(neutral, self.root), "codex/gpt-6.2-sol")

        # A neutral author field cannot mask a provider-tagged run_id.
        masked = {"author": "wave-4", "run_id": "codex-w4-archion", "merge_people": [{"keep": "alpha", "drop": "beta"}]}
        self.delta = masked
        self.review(self.root, reviewer="codex/gpt-6.2-sol")
        with self.assertRaisesRegex(ValueError, "different model provider"):
            integrity.require_review(masked, self.root)

        # Explicit author takes precedence over a different provider in run_id.
        claude_in_codex = {
            "author": "Claude Sonnet",
            "run_id": "codex-wave-1",
            "merge_people": [{"keep": "alpha", "drop": "beta"}],
        }
        self.delta = claude_in_codex
        self.review(self.root, reviewer="Claude Opus")
        with self.assertRaisesRegex(ValueError, "different model provider"):
            integrity.require_review(claude_in_codex, self.root)

        # Parenthetical commentary about the author in Reviewer: must not falsely trigger a same-provider block.
        codex_delta = {"author": "codex-w85", "merge_people": [{"keep": "alpha", "drop": "beta"}]}
        self.delta = codex_delta
        rev = "claude-opus-5-6-w85-blind-verifier (proposal author: codex)"
        self.review(self.root, reviewer=rev)
        self.assertEqual(integrity.require_review(codex_delta, self.root), rev)

    def test_detect_provider_names_only_what_is_stated(self):
        self.assertEqual(integrity.detect_provider("codex-w2 gpt-6.1-terra"), "codex")
        self.assertEqual(integrity.detect_provider("Claude Opus"), "claude")
        self.assertEqual(integrity.detect_provider("Gemini Helium (Medium)"), "gemini")
        self.assertEqual(integrity.detect_provider("overnight-20261221-demo-gem-w30"), "gemini")
        self.assertEqual(integrity.detect_provider("agy-20261222-w4"), "gemini")
        self.assertEqual(integrity.detect_provider("opencode-codex-w1"), "opencode")
        self.assertEqual(
            integrity.detect_provider("claude-opus-5-6-w85-blind-verifier (proposal author: codex)"),
            "claude",
        )
        self.assertIsNone(integrity.detect_provider("overnight-20261222-w4"))
        # Place/surname/German-word prefixes must not false-positive as provider aliases.
        self.assertIsNone(integrity.detect_provider("run-20261223-gemstones-w1"))
        self.assertIsNone(integrity.detect_provider("gemeinde-sample-w2"))
        self.assertIsNone(integrity.detect_provider("carbonara-sample-w1"))
        self.assertIsNone(integrity.detect_provider("legacy-pedagogy-check"))
        self.assertIsNone(integrity.detect_provider("neonatal-check"))
        self.assertIsNone(integrity.detect_provider(""))
        self.assertIsNone(integrity.detect_provider(None))

    def test_review_allows_pending_in_prose_but_rejects_pending_headers_and_placeholders(self):
        # Ordinary English "pending" inside body caveats below a verified header must not false-positive (FRIC-443).
        base = (
            f"Reviewer: other\nProposal SHA256: {integrity.digest(self.delta)}\n"
            "Evidence locator: register, page 1\nLiteral reading: two names for the same child\n"
            "Integration disposition: verified\n\n"
        )
        (self.root / "second-reading.md").write_text(
            base + "Notes: Keep alternate spelling noted pending a higher-resolution capture.\n",
            encoding="utf-8",
        )
        self.assertEqual(integrity.require_review(self.delta, self.root), "other")
        # Genuine unreviewed placeholders & header-field "pending" must still be rejected.
        bad_variants = [
            base.replace("Integration disposition: verified", "Integration disposition: pending"),
            base.replace("Evidence locator: register, page 1", "Evidence locator: pending scan"),
            base + "Notes: [pending] full transcription.\n",
            base + "Notes: TODO verify year.\n",
            base + "Status: pending\n",
            base + "Notes: awaiting review by paleographer.\n",
        ]
        for body in bad_variants:
            (self.root / "second-reading.md").write_text(body, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "pending"):
                integrity.require_review(self.delta, self.root)

    def test_batch_must_include_and_verify_every_marked_constituent(self):
        other = self.root / "other-run"
        other.mkdir()
        path = other / "proposed-delta.json"
        path.write_text(json.dumps(self.delta))
        self.review(self.root)
        batch = self.root / "batch.json"
        batch.write_text(json.dumps(self.delta))
        with self.assertRaisesRegex(ValueError, "Missing independent"):
            integrity.verify_bundle(self.delta, batch, [other])
        self.review(other)
        receipt = integrity.verify_bundle(self.delta, batch, [other])[other.resolve()]
        (other / ".integrated.json").write_text(json.dumps(receipt))
        self.assertEqual(check_contribution.receipt_status(other, path), "matched")
        path.write_text(json.dumps(dict(self.delta, notes="changed")))
        self.assertNotEqual(check_contribution.receipt_status(other, path), "matched")
        with self.assertRaisesRegex(ValueError, "Unapplied"):
            integrity.verify_bundle({}, None, [other])

    def test_alias_removal_is_exact_and_requires_independent_review(self):
        person = {"id": "alpha", "name": "Alpha", "aliases": ["First", "Other"]}
        family = self.root / "family"
        family.mkdir()
        tree = family / "tree.json"
        tree.write_text(json.dumps({"people": [person], "relationships": []}))
        (family / "sources.json").write_text('{"sources": []}')
        row = {"id": "alpha", "remove_aliases": ["First"]}
        self.delta = {"author": "producer", "update_people": [row]}
        integrity.validate_shape(self.delta)
        self.assertTrue(integrity.consequential(self.delta))
        with self.assertRaisesRegex(ValueError, "Independent"):
            integrity.verify_bundle(self.delta, None, [])
        for invalid in ("First", [], ["  "], ["First", "First"], [None]):
            row["remove_aliases"] = invalid
            with self.assertRaisesRegex(ValueError, "remove_aliases"):
                integrity.validate_shape(self.delta)
        row["remove_aliases"] = ["first"]
        with self.assertRaisesRegex(ValueError, "one exact alias"):
            tree_patch.apply_patch(self.delta, root=self.root, dry_run=True)
        row["remove_aliases"] = ["First"]
        row["add_aliases"] = ["First"]
        with self.assertRaisesRegex(ValueError, "same alias"):
            integrity.validate_shape(self.delta)
        del row["add_aliases"]
        path = self.root / "proposed-delta.json"
        path.write_text(json.dumps(self.delta))
        self.review(self.root)
        tree_patch.apply_patch(self.delta, root=self.root, proposal_path=path)
        self.assertEqual(json.loads(tree.read_text())["people"][0]["aliases"], ["Other"])

    def test_citation_repair_is_local_exact_and_reviewed(self):
        sources = {"S1", "S2", "S3"}
        for key in ("update_relationships", "update_people"):
            row = {"replace_sources": {"S1": "S2"}}
            delta = {key: [row]}
            integrity.validate_shape(delta)
            self.assertTrue(integrity.consequential(delta))
            with self.assertRaisesRegex(ValueError, "Independent"):
                integrity.verify_bundle(delta, None, [])
            for invalid in ({}, {"S1": "S1"}, {"S1": ""}, ["S2"], {"S1": "S2", "S2": "S3"}):
                with self.assertRaisesRegex(ValueError, "replace_sources"):
                    integrity.validate_shape({key: [{"replace_sources": invalid}]})
            for ids in (["S1"], ["S1", "S2"], ["S1", "S3"]):
                target = {"sources": ids}
                tree_patch._replace_citations(target, row, sources)
                self.assertEqual(target["sources"], (["S3"] if "S3" in ids else []) + ["S2"])
            for target in ({"sources": ["S3"]}, {"sources": ["S1", "S1"]},
                           {"sources": ["S1"], "events": [{"source": "S1"}]}):
                with self.assertRaises(ValueError):
                    tree_patch._replace_citations(target, row, sources)
            with self.assertRaisesRegex(ValueError, "Unknown citation"):
                tree_patch._replace_citations({"sources": ["S1"]}, row, {"S1"})

    def test_mixed_unknown_operations_leave_no_writes(self):
        delta = {"add_people": [{"id": "example"}], "add_events": []}
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            tree_patch.apply_patch(delta, root=self.root, mark_dirs=[self.root])
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            wave_ops._normalize_delta(delta, run_id="demo")
        self.assertFalse((self.root / ".integrated.json").exists())

    def test_reused_owner_cannot_release_new_generation(self):
        now = datetime.now(timezone.utc)
        first = bb.lease_unit(**self.unit, now=now, ttl_minutes=5)
        second = bb.lease_unit(**self.unit, now=now + timedelta(minutes=6))
        args = dict(root=self.root, unit_id=first["unit_id"], service="test", run_id="w",
                    now=now + timedelta(minutes=7))
        for token in (None, first["lease"]["generation"]):
            self.assertFalse(bb.release_unit(**args, generation=token)["released"])
        self.assertTrue(bb.release_unit(**args, generation=second["lease"]["generation"])["released"])

    def test_reused_owner_cannot_clear_successor_portal(self):
        now = datetime.now(timezone.utc)
        args = dict(path=self.status, owner="worker")
        first = portals.start_session(self.origin, now=now, ttl_minutes=5, **args)
        later = now + timedelta(minutes=6)
        second = portals.start_session(self.origin, now=later, **args)
        report = portals.record_usage(self.origin, 3, now=later, session_id=first["session_id"], **args)
        self.assertTrue(report["stale"])
        self.assertEqual(report["usage_last_hour"], 3)
        active = portals.load_status(self.status)["portals"][self.origin]["active_session"]
        self.assertEqual(active["session_id"], second["session_id"])

    def test_denied_next_lease_rolls_back_own_session(self):
        bb.lease_unit(**self.unit)
        res = wave_ops.wave_close(root=self.root, run_id="other", next_origin=self.origin,
                                  next_archival_id="unit", portal_status_path=self.status)
        self.assertFalse(res["ok"])
        self.assertTrue(res["next_session"]["rolled_back"])
        self.assertNotIn("active_session", portals.load_status(self.status)["portals"][self.origin])

    def test_worktrees_use_common_portal_state(self):
        linked = self.root / "linked"
        linked.mkdir()
        (linked / ".git").touch()
        common = self.root / ".git"
        common.mkdir()
        with patch.object(bb, "git_common_dir", return_value=common):
            self.assertEqual(portals.shared_path(linked / "project/portal-status.json"), self.status.resolve())

    def test_conflicting_payloads_are_not_fast_merges(self):
        result = bb.occ_partition_deltas([("changed", {"add_people": [{"id": "x", "name": "new"}]})],
                                         existing_pids={"x"}, existing_sids=set())
        self.assertEqual(result["cas_stale_id_collisions_with_head"], ["changed"])
        self.assertFalse(result["conflict_free_singletons"])
        self.assertFalse(result["already_merged_phantoms"])

    def test_lease_ttl_clamped_to_max_cap(self):
        now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
        res = bb.lease_unit(**self.unit, ttl_minutes=4320, now=now)
        self.assertTrue(res["granted"])
        expected_max = (now + timedelta(minutes=bb.MAX_LEASE_TTL_MINUTES)).isoformat(timespec="seconds")
        self.assertEqual(res["lease"]["expires_utc"], expected_max)

    def test_occ_plan_flags_name_locality_near_dups_against_head(self):
        head_people = [
            {
                "id": "ottoZoellmarkMusterstadt",
                "name": "Otto Zöllmark",
                "events": [{"type": "residence", "place": "Musterstadt, Westphalia, Germany"}],
            },
            {
                "id": "thomasThornquistSrDevon",
                "name": "Thomas Thornquist Sr.",
                "events": [{"type": "probate", "place": "Examplebury, Devonshire, England"}],
            },
        ]
        deltas = [
            ("dup_zollmark", {
                "add_people": [{
                    "id": "ottoZollmarkParish",
                    "name": "Otto Zollmark",
                    "events": [{"type": "marriage", "place": "Musterstadt, Prussia"}],
                }],
            }),
            ("dup_thornquist", {
                "add_people": [{
                    "id": "thomasThornquistDevon",
                    "name": "Thomas Thornquist (Thornquest)",
                    "events": [{"type": "note", "place": "South Parish, Examplebury, Devonshire"}],
                }],
            }),
            ("distinct_locality", {
                "add_people": [{
                    "id": "ottoZollmarkElsewhere",
                    "name": "Otto Zollmark",
                    "events": [{"type": "birth", "place": "Beispielhausen, Germany"}],
                }],
            }),
        ]
        plan = bb.occ_partition_deltas(
            deltas,
            existing_pids={"ottoZoellmarkMusterstadt", "thomasThornquistSrDevon"},
            existing_sids=set(),
            existing_people=head_people,
        )
        self.assertEqual(plan["conflict_free_singletons"], ["distinct_locality"])
        self.assertEqual(sorted(plan["near_dup_collisions_with_head"]), ["dup_thornquist", "dup_zollmark"])
        self.assertEqual(plan["near_dup_collisions_with_head"]["dup_zollmark"][0]["head_id"], "ottoZoellmarkMusterstadt")
        self.assertEqual(plan["near_dup_collisions_with_head"]["dup_thornquist"][0]["head_id"], "thomasThornquistSrDevon")

    def test_review_accepts_multiline_markdown_block_fields_and_rejects_empty(self):
        # Independent reviewers (e.g. Claude) naturally format multi-item Evidence locator / Literal reading
        # starting on the line right after the colon; accept non-empty block text while still rejecting empty/pending.
        (self.root / "second-reading.md").write_text(
            f"Reviewer: Claude\nDate: 2026-12-21\nProposal SHA256: {integrity.digest(self.delta)}\n"
            "Evidence locator:\n(1) Example County Deed Book p. 100\n\n"
            "Literal reading:\n(1) Ann Thornquist a daughter of said deceased\n\n"
            "Evaluation:\nAll facts match.\n\n"
            "Integration disposition: verified\n",
            encoding="utf-8",
        )
        self.assertEqual(integrity.require_review(self.delta, self.root), "Claude")
        # Empty block right before the next header must still fail.
        (self.root / "second-reading.md").write_text(
            f"Reviewer: Claude\nProposal SHA256: {integrity.digest(self.delta)}\n"
            "Evidence locator: register, page 1\n"
            "Literal reading:\n\n"
            "Evaluation: All facts match.\n"
            "Integration disposition: verified\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "Literal reading"):
            integrity.require_review(self.delta, self.root)

    def test_review_accepts_verifier_header_alias_and_rejects_duplicates(self):
        # FRIC-501: cross-model blind verifiers sometimes emit 'Verifier:' instead of 'Reviewer:'.
        (self.root / "second-reading.md").write_text(
            f"Verifier: codex/gpt-6.2-sol\nDate: 2026-12-21\nProposal SHA256: {integrity.digest(self.delta)}\n"
            "Evidence locator: Example County Will Book 9 pp. 2-4\n"
            "Literal reading: son Caleb Thornquist named co-executor.\n"
            "Evaluation: All facts match.\n"
            "Integration disposition: verified\n",
            encoding="utf-8",
        )
        self.assertEqual(integrity.require_review(self.delta, self.root), "codex/gpt-6.2-sol")
        # Both Reviewer: and Verifier: together must still fail single-field check.
        (self.root / "second-reading.md").write_text(
            f"Reviewer: Claude\nVerifier: Codex\nProposal SHA256: {integrity.digest(self.delta)}\n"
            "Evidence locator: register, page 1\n"
            "Literal reading: exact text.\n"
            "Integration disposition: verified\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "one Reviewer field"):
            integrity.require_review(self.delta, self.root)

    def test_update_sources_allows_title_in_shape_validation(self):
        # Allow correcting inaccurate index/file locators in existing canonical source titles.
        delta = {
            "update_sources": [
                {
                    "id": "S14252",
                    "title": "Dauphin Co. OC Index N-Z — Andrew Stricker 1796 (Files 4 & 6; B:10 & B:161)",
                    "review": "Corrected row alignment.",
                }
            ]
        }
        integrity.validate_shape(delta)
        with self.assertRaisesRegex(ValueError, "Unsupported update_sources"):
            integrity.validate_shape({"update_sources": [{"id": "S14252", "bogus_field": "x"}]})
