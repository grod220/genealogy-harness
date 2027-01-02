"""Comprehensive regression tests for Waves A-D audit fixes (2027-01-02)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from genealogy_harness import cli, gedcom_import, mcp_server
from genealogy_harness.engine import (
    blackboard,
    check_contribution,
    claim_verifier,
    export_gedcom,
    integrity,
    interval_ledger,
    open_archives,
    portal_status,
    search_log,
    sub_budget,
    tree_audit,
    tree_patch,
    wave_ops,
)
from genealogy_harness.site_engine import build_site


class AuditFixesWaveAToDTests(unittest.TestCase):
    def test_us_census_1940_duckdb_cli_backend_no_nameerror(self) -> None:
        fake_proc = mock.Mock(returncode=0, stdout=json.dumps([{"name": "vance arthur", "page": "p1"}]), stderr="")
        with (
            mock.patch.dict("sys.modules", {"duckdb": None}),
            mock.patch("shutil.which", return_value="/usr/local/bin/duckdb"),
            mock.patch("subprocess.run", return_value=fake_proc) as run_mock,
        ):
            backend, rows = open_archives._run_parquet_census_query(
                "/tmp/fake.parquet",
                is_remote=False,
                name_tokens=["vance"],
                county="",
                district="",
                age=None,
                age_tol=2,
                birthplace="",
                city1935="",
                occupation="",
                household_page="p1",
                household="12",
                include_duplicates=False,
                limit=5,
            )
        self.assertEqual(backend, "duckdb-cli")
        self.assertEqual(len(rows), 1)
        self.assertTrue(run_mock.called)

    def test_export_gedcom_root_all_preserves_collaterals_and_foster_and_redacts_strictly(self) -> None:
        tree = {
            "root": "rootPerson",
            "people": [
                {"id": "rootPerson", "name": "Jordan Vance", "living": True, "aliases": ["Jordy Vance"], "events": []},
                {"id": "parentAlive", "name": "Alice Carter", "birth": "1980", "events": []},
                {
                    "id": "childDeceased",
                    "name": "Bob Carter",
                    "birth": "2005",
                    "death": "2019",
                    "events": [{"type": "death", "date": "2019"}],
                    "summary": "Survived by mother Alice Carter and cousin Jordy Vance.",
                },
                {
                    "id": "deadWithAfterNote",
                    "name": "Martin Novak",
                    "birth": "1930",
                    "events": [{"type": "death", "date": "1995", "place": "Post, Texas", "note": "died after surgery"}],
                },
                {"id": "fosterParent", "name": "Clara Lind", "birth": "1900", "events": [{"type": "death", "date": "1975"}]},
                {"id": "collateralSibling", "name": "Unlinked Collateral", "birth": "1902", "events": [{"type": "death", "date": "1980"}]},
            ],
            "relationships": [
                {"type": "parent", "parent": "parentAlive", "child": "childDeceased", "status": "documented", "sources": ["S1"]},
                {"type": "parent", "parent": "fosterParent", "child": "deadWithAfterNote", "parent_kind": "foster", "status": "candidate", "sources": ["S1"]},
            ],
        }
        sources = {"sources": [{"id": "S1", "title": "Parish register naming Jordy Vance", "type": "parish register"}]}
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp) / "tree.json"
            sp = Path(tmp) / "sources.json"
            tp.write_text(json.dumps(tree), encoding="utf-8")
            sp.write_text(json.dumps(sources), encoding="utf-8")

            ged_all, stats_all = export_gedcom.export_gedcom(
                tree_path=tp, sources_path=sp, root_choice="all", no_living=True, fmt="7.0"
            )
            self.assertEqual(stats_all["individuals"], 6)
            self.assertIn("Unlinked /Collateral/", ged_all)
            # Living parent with deceased child MUST stay redacted
            self.assertNotIn("Alice /Carter/", ged_all)
            self.assertNotIn("Alice Carter", ged_all)
            self.assertNotIn("Jordy Vance", ged_all)
            # Confirmed death with "died after surgery" & "Post, Texas" MUST NOT be falsely redacted
            self.assertIn("Martin /Novak/", ged_all)
            # Foster pedigree & candidate uncertainty preserved in GEDCOM 7.0
            self.assertIn("2 PEDI FOSTER", ged_all)
            self.assertIn("2 NOTE [Epistemic status: candidate]", ged_all)

    def test_init_refuses_overwrite_of_existing_tree_without_force_and_backs_up_with_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            arch = Path(tmp) / "existing-arch"
            (arch / "family").mkdir(parents=True)
            orig = {"people": [{"id": "keepMe", "name": "Keep Me"}], "relationships": []}
            (arch / "family/tree.json").write_text(json.dumps(orig), encoding="utf-8")
            rc = cli.main(["init", str(arch), "--root-name", "New Person"])
            self.assertNotEqual(rc, 0)
            self.assertEqual(json.loads((arch / "family/tree.json").read_text())["people"][0]["id"], "keepMe")

            rc_force = cli.main(["init", str(arch), "--root-name", "New Person", "--force"])
            self.assertEqual(rc_force, 0)
            backups = list((arch / ".ledger/local/backups").glob("init-*/family/tree.json"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(json.loads(backups[0].read_text())["people"][0]["id"], "keepMe")

    def test_interval_ledger_iso_dates_mortgage_and_blackboard_isolation(self) -> None:
        self.assertEqual(interval_ledger.parse_year_intervals("1823-11-24"), [(1823, 1823)])
        self.assertEqual(interval_ledger.parse_year_intervals("1823-11-24 to 1825-03-01"), [(1823, 1825)])
        self.assertNotEqual(interval_ledger.canonical_record_class("Mortgage deeds 1850-1880"), "death_burial")
        self.assertEqual(interval_ledger.canonical_record_class("Atti di Morti 1850-1880"), "death_burial")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            (root / "project").mkdir()
            (root / "project/search-coverage.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
            blackboard.record_negative_band(
                archival_id="ARCHION-123456",
                band="Taufen 1800-1810",
                surname_skel="novak",
                service="codex",
                run_id="r1",
                scope="index negative",
                root=root,
            )
            # Different surname must NOT collide with exhausted band for 'novak'
            col_other = blackboard.check_collision(
                archival_id="ARCHION-123456",
                band="Taufen 1800-1810",
                surname_skel="lindholm",
                root=root,
            )
            self.assertFalse(col_other["collision"])
            # Informal negative broadcast without evidence_level='full_read' must not become full_read coverage
            ledger = interval_ledger.build_interval_ledger(root, include_blackboard=True)
            vr = ledger.volumes.get(("ARCHION-123456", "baptism_birth"))
            self.assertIsNotNone(vr)
            self.assertEqual(vr.full_read_years, [])
            self.assertEqual(vr.partial_years, [(1800, 1810)])

    def test_tree_patch_identity_basis_merge_and_update_hypotheses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "family").mkdir()
            (root / "project").mkdir()
            tree = {
                "schema_version": 2,
                "root": "child1",
                "people": [
                    {"id": "child1", "name": "Anna Novak", "events": [{"type": "birth", "date": "1840", "status": "documented", "source": "S1"}], "sources": ["S1"]},
                    {"id": "par1", "name": "Johann Novak", "events": [{"type": "residence", "date": "1840", "place": "Berlin", "status": "documented", "source": "S1"}], "sources": ["S1"]},
                    {
                        "id": "parDup",
                        "name": "J. Novak",
                        "living": True,
                        "events": [{"type": "residence", "date": "1840", "place": "Potsdam", "status": "documented", "source": "S1"}],
                        "sources": ["S1"],
                    },
                ],
                "relationships": [
                    {"type": "parent", "parent": "par1", "child": "child1", "status": "likely", "note": "initial", "sources": ["S1"]}
                ],
            }
            sources = {"sources": [{"id": "S1", "title": "Parish baptism register 1840", "type": "parish register", "source_grade": "primary_original"}]}
            hyps = {
                "hypotheses": [
                    {
                        "id": "HYP-001",
                        "branch": "novak",
                        "claim": "Johann Novak is father of Anna Novak",
                        "discriminating_test": "Check 1840 baptism register",
                        "status": "open",
                    }
                ]
            }
            (root / "family/tree.json").write_text(json.dumps(tree), encoding="utf-8")
            (root / "family/sources.json").write_text(json.dumps(sources), encoding="utf-8")
            (root / "project/hypotheses.json").write_text(json.dumps(hyps), encoding="utf-8")

            # Reject documented parent edge with inferred_same_person at write time
            bad_patch = {
                "update_relationships": [
                    {"type": "parent", "parent": "par1", "child": "child1", "status": "documented", "identity_basis": "inferred_same_person"}
                ]
            }
            with self.assertRaises(ValueError):
                tree_patch.apply_patch(bad_patch, root=root, dry_run=True)

            # Persist valid direct_match identity_basis, update_hypotheses, and lossless merge_people
            good_patch = {
                "author": "codex-w1",
                "update_relationships": [
                    {"type": "parent", "parent": "par1", "child": "child1", "status": "documented", "identity_basis": "direct_match"}
                ],
                "update_hypotheses": [
                    {"id": "HYP-001", "status": "supported", "resolution": "Verified via S1"}
                ],
                "merge_people": [{"keep": "par1", "drop": "parDup", "note": "Same individual"}],
            }
            cdir = root / "research/contributions/codex-w1-test"
            cdir.mkdir(parents=True)
            prop_path = cdir / "proposed-delta.json"
            prop_path.write_text(json.dumps(good_patch, indent=2), encoding="utf-8")
            sha = integrity.digest(good_patch)
            (cdir / "second-reading.md").write_text(
                f"**Reviewer:** claude/opus-5-6\n"
                f"**Proposal SHA256:** {sha}\n"
                f"**Evidence locator:** Parish register 1840 p. 12\n"
                f"**Literal reading:** Anna Novak, father Johann Novak (estate suit pending in court)\n"
                f"**Integration disposition:** verified\n",
                encoding="utf-8",
            )
            tree_patch.apply_patch(good_patch, root=root, dry_run=False, proposal_path=prop_path)
            new_tree = json.loads((root / "family/tree.json").read_text())
            rel = new_tree["relationships"][0]
            self.assertEqual(rel.get("identity_basis"), "direct_match")
            kept = next(p for p in new_tree["people"] if p["id"] == "par1")
            self.assertTrue(kept.get("living"))
            places = {e.get("place") for e in kept.get("events", [])}
            self.assertEqual(places, {"Berlin", "Potsdam"})
            new_hyps = json.loads((root / "project/hypotheses.json").read_text())
            self.assertEqual(new_hyps["hypotheses"][0]["status"], "supported")

    def test_classify_source_grade_word_boundaries_and_blast_radius(self) -> None:
        self.assertEqual(
            tree_audit.classify_source_grade({"type": "secondary reference", "title": "William Smith biography"}),
            "secondary_compiled",
        )
        self.assertEqual(
            tree_audit.classify_source_grade({"type": "secondary reference", "title": "Family history with baptism and marriage notes"}),
            "secondary_compiled",
        )
        self.assertEqual(
            tree_audit.classify_source_grade({"type": "secondary reference", "title": "Parish index 1810"}),
            "primary_derivative",
        )
        self.assertEqual(
            tree_audit.classify_source_grade({"type": "secondary reference", "title": "Last will and testament 1810"}),
            "primary_original",
        )
        self.assertEqual(
            tree_audit.classify_source_grade({"type": "parish_register", "title": "Musterstadt Kirchenbuch 1742"}),
            "primary_original",
        )
        tree = {
            "root": "c1",
            "people": [
                {"id": "c1", "name": "Child One", "events": []},
                {"id": "p1", "name": "Parent One", "events": []},
                {"id": "gp1", "name": "Grandparent One", "events": []},
            ],
            "relationships": [
                {"type": "parent", "parent": "p1", "child": "c1", "status": "documented", "identity_basis": "inferred_same_person", "sources": ["S1"]},
                {"type": "parent", "parent": "gp1", "child": "p1", "status": "documented", "sources": ["S1"]},
            ],
        }
        sources = {"sources": [{"id": "S1", "title": "Compiled index", "type": "secondary compilation / index"}]}
        with tempfile.TemporaryDirectory() as tmp:
            arch = Path(tmp)
            (arch / "family").mkdir()
            (arch / "archive.config.json").write_text(
                json.dumps({"primary_root_ids": ["c1"]}), encoding="utf-8"
            )
            tp = arch / "family/tree.json"
            sp = arch / "family/sources.json"
            tp.write_text(json.dumps(tree), encoding="utf-8")
            sp.write_text(json.dumps(sources), encoding="utf-8")
            res = tree_audit.audit_load_bearing_links(tp, sp, archive_root=arch)
            self.assertGreaterEqual(len(res["links"]), 1)
            self.assertIn("foundation_risk", res["links"][0])

    def test_event_proves_death_and_site_redaction_hardening(self) -> None:
        self.assertFalse(export_gedcom._event_proves_death({"type": "death", "date": "Living"}, 2027))
        self.assertFalse(export_gedcom._event_proves_death({"type": "death", "date": "2035"}, 2027))
        self.assertFalse(export_gedcom._event_proves_death({"type": "burial", "note": "alive per family"}, 2027))
        self.assertTrue(export_gedcom._event_proves_death({"type": "death", "date": "1995", "place": "Post, Texas", "note": "died after surgery"}, 2027))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "arch"
            out = Path(tmp) / "out"
            (root / "family").mkdir(parents=True)
            out.mkdir(parents=True)
            # Pre-seed stale private chunks that must be removed on redacted build
            for stale in ("data-stories.js", "data-collection.js", "data-evocations.js", "data-progress.js"):
                (out / stale).write_text("PRIVATE LEAK", encoding="utf-8")
            tree = {
                "root": "liv1",
                "people": [
                    {
                        "id": "liv1",
                        "name": "Jane Q Doe",
                        "aliases": ["Janie Doe"],
                        "living": True,
                        "role_label": "Daughter of Jane Q Doe",
                        "branch": "Doe branch",
                        "events": [{"type": "birth", "date": "1985-04-12"}],
                    },
                    {
                        "id": "dec1",
                        "name": "Arthur Doe",
                        "birth": "1900",
                        "events": [{"type": "death", "date": "1975"}],
                        "role_label": "Grandfather of Jane Doe",
                        "aliases": ["Art (grandfather of Janie Doe)"],
                        "summary": "Remembered by Doe, Jane.",
                    },
                ],
                "relationships": [
                    {"type": "parent", "parent": "dec1", "child": "liv1", "status": "documented", "shared_parent": "Jane Q Doe", "sources": ["S1"]},
                ],
            }
            secret_local = "/" + "Users" + "/private/secret.jpg"
            sources = {
                "sources": [
                    {
                        "id": "S1",
                        "title": "Record naming Jane Doe",
                        "type": "parish register",
                        "local_file": secret_local,
                        "files": ["documents/private.jpg"],
                    }
                ]
            }
            (root / "family/tree.json").write_text(json.dumps(tree), encoding="utf-8")
            (root / "family/sources.json").write_text(json.dumps(sources), encoding="utf-8")
            build_site.build_site(archive_root=root, output_dir=out, redact_living=True)
            for stale in ("data-stories.js", "data-collection.js", "data-evocations.js", "data-progress.js"):
                self.assertFalse((out / stale).exists(), f"{stale} should be cleaned on redacted build")
            data_js = (out / "data.js").read_text(encoding="utf-8")
            for forbidden in ("Jane Q Doe", "Jane Doe", "Janie Doe", "Doe, Jane", "liv1", secret_local, "documents/private.jpg"):
                self.assertNotIn(forbidden, data_js)

    def test_gedcom_import_deat_y_priv_conc_and_resn_locked(self) -> None:
        ged = (
            "0 @I1@ INDI\n1 NAME Dead /Relative/\n1 BIRT\n2 DATE 1700\n1 DEAT\n2 DATE 1750\n1 RESN locked\n"
            "0 @I2@ INDI\n1 NAME Alive /Relative/\n1 BIRT\n2 DATE 1980\n1 DEAT\n2 DATE AFT 2020\n"
            "0 @I3@ INDI\n1 NAME Private /Person/\n1 BIRT\n2 DATE 1890\n1 _PRIV Y\n"
            "0 @I4@ INDI\n1 NAME Space /Tester/\n1 DEAT Y\n1 NOTE Alpha\n2 CONC  Beta\n0 TRLR\n"
        )
        people, _, _ = gedcom_import.parse_gedcom(ged)
        by_name = {p["name"]: p for p in people}
        self.assertIs(by_name["Dead Relative"].get("living"), False)
        self.assertIsNot(by_name["Alive Relative"].get("living"), False)
        self.assertIs(by_name["Private Person"].get("living"), True)
        self.assertIn("Alpha Beta", by_name["Space Tester"].get("summary", ""))

    def test_detect_refusal_valid_json_and_error_json_and_claim_verifier(self) -> None:
        ref_ok = open_archives.detect_refusal(status=200, body='{"title": "Forbidden marriage dispensation 1821", "hits": 1}')
        self.assertFalse(ref_ok["is_refusal"])
        ref_err = open_archives.detect_refusal(status=200, body='{"error": "Too Many Requests"}')
        self.assertTrue(ref_err["is_refusal"])
        provs_single = claim_verifier.author_providers({"author": "Claude Sonnet", "run_id": "codex-w1"}, "codex-w1-test")
        self.assertEqual(provs_single, {"claude"})
        provs_joint = claim_verifier.author_providers({"author": "Claude and Gemini"}, "run-joint")
        self.assertEqual(provs_joint, {"claude", "gemini"})
        self.assertIn("claude", sub_budget.DEFAULT_PROVIDER_CONFIGS)

    def test_interval_ledger_partial_iso_and_mort_forms(self) -> None:
        self.assertEqual(interval_ledger.parse_year_intervals("1823-11"), [(1823, 1823)])
        self.assertEqual(interval_ledger.parse_year_intervals("1823-11-24T00:00:00"), [(1823, 1823)])
        self.assertEqual(interval_ledger.canonical_record_class("Atti di morte 1850"), "death_burial")
        self.assertEqual(interval_ledger.canonical_record_class("Liber mortuorum / mortos 1790"), "death_burial")

    def test_mcp_server_readonly_tools_and_protocol_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            arch = Path(tmp) / "mcp-arch"
            self.assertEqual(cli.main(["init", str(arch), "--root-name", "Jordan Vance"]), 0)
            init_resp = mcp_server.handle_rpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, archive_root=arch)
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "genealogy-harness-readonly")
            list_resp = mcp_server.handle_rpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, archive_root=arch)
            tool_names = {t["name"] for t in list_resp["result"]["tools"]}
            self.assertIn("blast_radius_audit", tool_names)
            self.assertIn("lookup_open_archives", tool_names)
            call_resp = mcp_server.handle_rpc_message(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_people", "arguments": {"query": "Jordan"}}},
                archive_root=arch,
            )
            self.assertFalse(call_resp["result"]["isError"])
            payload = json.loads(call_resp["result"]["content"][0]["text"])
            self.assertEqual(payload["returned"], 1)
            # Malformed payloads & notifications must adhere to JSON-RPC 2.0
            self.assertEqual(mcp_server.handle_rpc_message([], archive_root=arch)["error"]["code"], -32600)
            self.assertEqual(
                mcp_server.handle_rpc_message({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": [1]}, archive_root=arch)["error"]["code"],
                -32602,
            )
            self.assertIsNone(mcp_server.handle_rpc_message({"jsonrpc": "2.0", "method": "ping"}, archive_root=arch))

    def test_search_log_positive_control_inferred_and_negated_visual_read(self) -> None:
        entry = {
            "status": "exhausted_negative",
            "series": "Indexed search of county marriages",
            "scope": "OCR search only, not visually read",
        }
        # Default preserves legacy compatibility when search_method is omitted
        self.assertIsNone(search_log.missing_positive_control_error(entry))
        # Opt-in inferred mode catches negated visual read + omitted search_method
        err = search_log.missing_positive_control_error(entry, check_inferred=True)
        self.assertIsNotNone(err)
        self.assertIn("positive_control", err)

    def test_pii_guard_allow_denylist_boundary(self) -> None:
        from genealogy_harness import pii_guard

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sample.py"
            p.write_text('PATH = "/' + 'Users/exampleuser/secret.txt"  # pii-guard: allow-denylist\n', encoding="utf-8")
            findings = pii_guard.scan_directory(Path(tmp))
            self.assertTrue(findings, "allow-denylist must NOT suppress built-in path/secret rules")

    def test_hour1_soak_fixes_blackboard_rw_occ_boundary_and_open_archives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. CLI --evidence-level flag + split-year boundary adjacency + sheet_triage non-blocking
            rc = blackboard.main([
                "--root", str(root), "negative",
                "--archival-id", "FS-DGS-999",
                "--band", "Defunciones Libros 14-11 (1890-1893)",
                "--surname-skel", "vance",
                "--service", "agy",
                "--run-id", "r1",
                "--evidence-level", "full_read",
            ])
            self.assertEqual(rc, 0)
            # Split-year adjacent band (1885-1890) shares only endpoint year 1890 -> must NOT block
            adj = blackboard.lease_unit(
                archival_id="FS-DGS-999",
                band="Defunciones Libros 10-1 (1885-1890)",
                surname_skel="vance",
                service="agy",
                run_id="r2",
                root=root,
            )
            self.assertTrue(adj["granted"], adj)
            # Interior overlap (1891-1892) -> MUST still block
            ov = blackboard.lease_unit(
                archival_id="FS-DGS-999",
                band="Defunciones Libro 12 (1891-1892)",
                surname_skel="vance",
                service="agy",
                run_id="r3",
                root=root,
            )
            self.assertFalse(ov["granted"])
            # Explicit sheet_triage negative must NOT block a full_read lease
            blackboard.record_negative_band(
                archival_id="FS-DGS-888",
                band="Baptisms 1800-1810",
                surname_skel="novak",
                service="agy",
                run_id="r4",
                evidence_level="sheet_triage",
                root=root,
            )
            triage_lease = blackboard.lease_unit(
                archival_id="FS-DGS-888",
                band="Baptisms 1800-1810",
                surname_skel="novak",
                service="agy",
                run_id="r5",
                root=root,
            )
            self.assertTrue(triage_lease["granted"])

        # 2. Read-Write OCC: two append-only add_coverage deltas sharing a person_id stay singletons,
        # while a writer (merge_people) + reader (add_coverage) still conflict.
        cov_a = {"add_coverage": [{"id": "auto", "archival_id": "A1", "years": "1700-1710", "person_ids": ["p1"]}]}
        cov_b = {"add_coverage": [{"id": "auto", "archival_id": "A2", "years": "1711-1720", "person_ids": ["p1"]}]}
        plan_rw = blackboard.occ_partition_deltas([("covA", cov_a), ("covB", cov_b)], existing_pids={"p1"}, existing_sids=set())
        self.assertEqual(sorted(plan_rw["conflict_free_singletons"]), ["covA", "covB"])
        merge_p1 = {"merge_people": [{"keep": "p1", "drop": "p2"}]}
        plan_wr = blackboard.occ_partition_deltas([("covA", cov_a), ("mergeP1", merge_p1)], existing_pids={"p1", "p2"}, existing_sids=set())
        self.assertEqual(plan_wr["conflict_free_singletons"], [])
        self.assertEqual(len(plan_wr["conflict_clusters"]), 1)

        # 3. Open archives: salemdeeds.com gated + Calabria Italy does not leak Brazil/Germany/Spain regions
        sd = open_archives.check_host("https://www.salemdeeds.com/default.aspx")
        self.assertEqual(sd["status"], "gated")
        self.assertEqual(sd["gate_type"], "imperva_cli_gated")
        lk = open_archives.lookup_archives("Calabria Italy comuni soppressi")
        for leaked in ("brazil", "south_america", "germany", "spain", "portugal"):
            self.assertNotIn(leaked, lk["matched_regions"])

        # 4. search_log CLI --surname alias
        with tempfile.TemporaryDirectory() as td:
            cov_file = Path(td) / "search-coverage.json"
            cov_file.write_text(json.dumps({"entries": []}), encoding="utf-8")
            self.assertIn(search_log.main(["--file", str(cov_file), "check", "--surname", "Vance"]), (0, None))


if __name__ == "__main__":
    unittest.main()
