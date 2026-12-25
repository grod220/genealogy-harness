"""Regression tests for harness fixes surfaced by the 2h Codex-only run:
1. check_contribution coverage schema parity with tree_patch (e.g. missing repository) + dry-run validation.
2. check_contribution relative Markdown broken-link detection (matching check_project.py).
3. task_claim rejection of dead, self, and ephemeral parent-shell PIDs (`--pid $$` trap).
4. Mixed-case camelCase person-bearing run IDs in private_evidence, checkpoint, and stage_contribution.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from genealogy_harness.engine import check_contribution, checkpoint, friction_log, private_evidence, task_claim, tree_patch, wave_ops


def _init_minimal_archive(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=repo, check=True)
    (repo / "family").mkdir(parents=True, exist_ok=True)
    (repo / "project").mkdir(parents=True, exist_ok=True)
    (repo / "research" / "contributions").mkdir(parents=True, exist_ok=True)
    (repo / "documents" / "contributions").mkdir(parents=True, exist_ok=True)
    (repo / "family" / "tree.json").write_text(
        json.dumps({"root": "p1", "people": [{"id": "p1", "name": "Test Ancestor"}], "relationships": []}, indent=2),
        encoding="utf-8",
    )
    (repo / "family" / "sources.json").write_text(json.dumps({"sources": []}, indent=2), encoding="utf-8")
    (repo / "project" / "search-coverage.json").write_text(
        json.dumps({"schema_version": 1, "entries": []}, indent=2), encoding="utf-8"
    )
    (repo / "project" / "disambiguations.json").write_text(
        json.dumps({"schema_version": 1, "entries": []}, indent=2), encoding="utf-8"
    )
    (repo / "project" / "hypotheses.json").write_text(
        json.dumps({"schema_version": 1, "hypotheses": []}, indent=2), encoding="utf-8"
    )
    (repo / "project" / "frontier-ceilings.json").write_text(
        json.dumps({"schema_version": 1, "ceilings": []}, indent=2), encoding="utf-8"
    )
    (repo / "project" / "research-leads.md").write_text("# Research Leads\n\n## Open\n", encoding="utf-8")
    (repo / "project" / "tasks.json").write_text(json.dumps({"tasks": []}, indent=2), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)


class TestCodexRunFixes(unittest.TestCase):
    def test_check_contribution_catches_missing_coverage_repository_and_dry_run_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)
            run_dir = repo / "research" / "contributions" / "codex-w3-cli-1-samplePersonAlpha"
            run_dir.mkdir(parents=True)
            (run_dir / "report.md").write_text(
                "# Report\n\n## Outcome\nChecked Sample Parish index.\n\n"
                "## New leads\nNone identified.\n\n## Handoff\nDone.\n",
                encoding="utf-8",
            )
            bad_delta = {
                "add_coverage": [
                    {
                        "id": "auto",
                        "run_id": run_dir.name,
                        "locality": "Sample Parish",
                        "series": "Index",
                        "years": "1690-1720",
                        "names_checked": ["Sample Ancestor"],
                        "status": "partial_band",
                        "scope": "Checked pp. 1-3.",
                        # Deliberately omits required `repository`!
                    }
                ]
            }
            (run_dir / "proposed-delta.json").write_text(json.dumps(bad_delta, indent=2), encoding="utf-8")

            prev_root = check_contribution.ROOT
            check_contribution.ROOT = repo
            try:
                rep = check_contribution.inspect_contribution(run_dir, validate_patch=True)
                self.assertFalse(rep["ok"])
                joined = "\n".join(rep["issues"])
                self.assertIn("missing required field(s): repository", joined)
                self.assertIn("tree_patch dry run failed", joined)

                # Fix the missing repository -> both structural check and dry run pass!
                bad_delta["add_coverage"][0]["repository"] = "Demo Index PDF"
                (run_dir / "proposed-delta.json").write_text(json.dumps(bad_delta, indent=2), encoding="utf-8")
                rep_ok = check_contribution.inspect_contribution(run_dir, validate_patch=True)
                self.assertTrue(rep_ok["ok"], f"Unexpected issues: {rep_ok['issues']}")

                # Already-integrated delta skips tree_patch dry run (avoids self-collision).
                bad_delta["add_sources"] = [{"id": "S999", "title": "Bad", "type": "census"}]  # missing path/url
                (run_dir / "proposed-delta.json").write_text(json.dumps(bad_delta, indent=2), encoding="utf-8")
                from genealogy_harness.engine import integrity
                proposal = json.loads((run_dir / "proposed-delta.json").read_text())
                (run_dir / ".integrated.json").write_text(json.dumps({
                    "proposal_sha256": integrity.digest(proposal), "operation_counts": integrity.counts(proposal),
                    "patch_file": "proposed-delta.json"}), encoding="utf-8")
                rep_int = check_contribution.inspect_contribution(run_dir, validate_patch=True)
                self.assertTrue(rep_int["ok"], f"Integrated delta should skip dry run: {rep_int['issues']}")
            finally:
                check_contribution.ROOT = prev_root

    def test_check_contribution_catches_broken_relative_local_links_with_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)
            sibling = repo / "research" / "contributions" / "run-20261207-w9-portal-sample"
            sibling.mkdir(parents=True)
            (sibling / "second-reading.md").write_text("# Second reading\n", encoding="utf-8")

            run_dir = repo / "research" / "contributions" / "codex-w1-cli-3-samplePersonBeta"
            run_dir.mkdir(parents=True)
            (run_dir / "notes.md").write_text("# Notes\n", encoding="utf-8")
            (run_dir / "report.md").write_text(
                "# Report\n\n## Outcome\n"
                "See [notes](notes.md), [web](https://example.org/x), and "
                "[broken](../run-20261207-w9-portal/second-reading.md).\n\n"
                "## New leads\nNone identified.\n\n## Handoff\nDone.\n",
                encoding="utf-8",
            )

            prev_root = check_contribution.ROOT
            check_contribution.ROOT = repo
            try:
                rep = check_contribution.inspect_contribution(run_dir)
                self.assertFalse(rep["ok"])
                joined = "\n".join(rep["issues"])
                self.assertIn("Broken local link", joined)
                self.assertIn("run-20261207-w9-portal-sample", joined)

                # Fix the link -> passes cleanly.
                (run_dir / "report.md").write_text(
                    (run_dir / "report.md").read_text(encoding="utf-8").replace(
                        "../run-20261207-w9-portal/second-reading.md",
                        "../run-20261207-w9-portal-sample/second-reading.md",
                    ),
                    encoding="utf-8",
                )
                rep_ok = check_contribution.inspect_contribution(run_dir)
                self.assertTrue(rep_ok["ok"], f"Unexpected issues: {rep_ok['issues']}")
            finally:
                check_contribution.ROOT = prev_root

    def test_pid_probe_leaves_live_worker_running(self) -> None:
        # Probe inside a disposable process. A terminating probe on Windows
        # can exit with code 0 before the child prints its result.
        probe = (
            "import os; "
            "from genealogy_harness.engine.task_claim import pid_is_alive; "
            "print(pid_is_alive(os.getpid()), pid_is_alive(0), pid_is_alive(-1))"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, text=True, timeout=10, check=True
        )
        self.assertEqual(result.stdout.strip(), "True False False")

    def test_task_claim_rejects_ephemeral_self_dead_and_parent_shell_pid(self) -> None:
        self_pid = os.getpid()
        parent_pid = os.getppid()
        # Self PID rejected
        self.assertIsNotNone(task_claim.ephemeral_pid_problem(self_pid, self_pid=self_pid, parent_pid=parent_pid))
        # Dead PID rejected
        self.assertIsNotNone(task_claim.ephemeral_pid_problem(99999999, self_pid=self_pid, parent_pid=parent_pid))
        # Keep the shell-policy checks independent of the system process table.
        with mock.patch.object(task_claim, "pid_is_alive", return_value=True):
            # Parent shell PID rejected by default (the `--pid $$` trap)
            shell_err = task_claim.ephemeral_pid_problem(
                parent_pid, self_pid=self_pid, parent_pid=parent_pid, command_name="zsh"
            )
            self.assertIsNotNone(shell_err)
            self.assertIn("parent `zsh` shell", shell_err)
            # Allowed with explicit --allow-shell-pid
            self.assertIsNone(
                task_claim.ephemeral_pid_problem(
                    parent_pid, allow_shell_pid=True, self_pid=self_pid, parent_pid=parent_pid, command_name="zsh"
                )
            )
            # Non-shell parent worker (e.g. long-running python3 orchestrator) allowed
            self.assertIsNone(
                task_claim.ephemeral_pid_problem(
                    parent_pid, self_pid=self_pid, parent_pid=parent_pid, command_name="python3"
                )
            )

        # End-to-end CLI invocation with a dead PID must exit non-zero and leave no claim behind.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)
            proc = subprocess.run(
                [sys.executable, "-m", "genealogy_harness.engine.task_claim", "claim", "integration",
                 "--owner", "test-owner", "--pid", "99999999"],
                cwd=repo,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("not running", proc.stderr + proc.stdout)
            self.assertFalse((repo / ".git" / "agent-claims" / "integration").exists())

    def test_acquire_registers_a_file_already_copied_into_the_evidence_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)

            def acquire(name: str, source: Path):
                return private_evidence.acquire(
                    repo, run_id="demo-run", name=name, reference="Demo register p. 1",
                    publisher="DemoArchive", source_file=str(source),
                    skip_manifest=True, auto_index=False,
                )

            first = Path(tmp) / "first.txt"
            first.write_text("page one", encoding="utf-8")
            folder = (repo / acquire("first.txt", first)["path"]).parent

            # Copied in by hand: same bytes and no provenance row, so it gets registered.
            stray = folder / "stray.txt"
            stray.write_text("page two", encoding="utf-8")
            record = acquire("stray.txt", stray)
            rows = json.loads((folder / "provenance.json").read_text())["files"]
            self.assertEqual([row["path"] for row in rows].count(record["path"]), 1)
            self.assertEqual(stray.read_text(encoding="utf-8"), "page two")

            # A registered file, or different bytes under the same name, is still refused.
            other = folder / "other.txt"
            other.write_text("page three", encoding="utf-8")
            for name, source in (("stray.txt", stray), ("other.txt", first)):
                with self.assertRaisesRegex(ValueError, "Already acquired"):
                    acquire(name, source)
            self.assertEqual(other.read_text(encoding="utf-8"), "page three")

    def test_mixed_case_run_id_accepted_by_private_evidence_checkpoint_and_stage(self) -> None:
        mixed_id = "codex-2h-20261209-w6-cli-1-samplePersonGamma"
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)
            sample = Path(tmp) / "scan.txt"
            sample.write_text("parish register extract", encoding="utf-8")

            # private_evidence.acquire accepts camelCase run IDs
            res = private_evidence.acquire(
                repo,
                run_id=mixed_id,
                name="scan.txt",
                reference="Demo Archive Series 1 Vol 2",
                publisher="DemoArchive",
                source_file=str(sample),
                skip_manifest=True,
                auto_index=False,
            )
            self.assertTrue((repo / res["path"]).is_file())

            # Path traversal and dotted/spaced run IDs still rejected
            for bad in ("../escape", "bad.run", "bad run"):
                with self.assertRaises(ValueError):
                    private_evidence.acquire(
                        repo,
                        run_id=bad,
                        name="scan2.txt",
                        reference="Ref",
                        publisher="Pub",
                        source_file=str(sample),
                        skip_manifest=True,
                        auto_index=False,
                    )

            # checkpoint.run_of recognizes camelCase run IDs
            self.assertEqual(checkpoint.run_of(f"research/contributions/{mixed_id}/report.md"), mixed_id)
            self.assertEqual(checkpoint.run_of(f"documents/contributions/{mixed_id}/scan.txt"), mixed_id)

            # wave_ops.stage_contribution accepts camelCase run IDs
            staged = wave_ops.stage_contribution(
                {
                    "run_id": mixed_id,
                    "title": "Test mixed-case staging",
                    "outcome": "Verified mixed-case run ID handling end to end.",
                    "delta": {},
                },
                root=repo,
                dry_run_patch=False,
                run_check=True,
            )
            self.assertTrue(staged["ok"], f"Staging failed: {staged}")


if __name__ == "__main__":
    unittest.main()


class StaleDisclaimerAdvisory(unittest.TestCase):
    """A record corrected by appending leads with its most obsolete sentence.

    Both fixtures are anonymized from real summaries that blind readers caught on the
    night of 2026-12-23. Neither was false; in each, the disclaimer had been superseded
    by a reading recorded later in the very same paragraph.
    """

    INDEX_ONLY = (
        "A child of Sample Ancestor and Demo Parent of Sample Parish. "
        "Found by querying the index on the PARENTS rather than on the child. "
        "INDEX ONLY. No act image was opened for anyone in this contribution. "
        "DECLARANT OF HIS OWN BROTHER'S DEATH: a blind reader opened the full opening of "
        "Sample Parish act 134 and found him declaring 'como hermano del finado'."
    )
    NOBODY_HAS_SEEN = (
        "Of Sample Parish. Married Demo Spouse there on 2 April 1845 per the published "
        "study. Every statement here is a secondary reading of a parish act that nobody "
        "in this project has seen. An original names him: the act says 'nieto por linea "
        "materna de Don Sample Ancestor'."
    )
    # Correctly rewritten: the reading leads, the disclaimer scopes a different source.
    CORRECTED = (
        "AN ORIGINAL NAMES HIM. The act says 'nieto por linea materna de Don Sample "
        "Ancestor', read in the viewer by two people independently. Everything here that "
        "comes from the 1845 marriage act remains a secondary reading of a parish act "
        "that nobody in this project has seen."
    )

    def _advisory_for(self, summary: str) -> list:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)
            run_dir = repo / "research" / "contributions" / "demo-w1-staleDisclaimer"
            run_dir.mkdir(parents=True)
            (run_dir / "report.md").write_text(
                "# Report\n\n## Outcome\nOne summary.\n\n## New leads\nNone identified.\n\n"
                "## Handoff\nDone.\n",
                encoding="utf-8",
            )
            (run_dir / "proposed-delta.json").write_text(
                json.dumps({"update_people": [{"id": "demoPersonAlpha", "summary": summary}]}, indent=2),
                encoding="utf-8",
            )
            prev_root = check_contribution.ROOT
            check_contribution.ROOT = repo
            try:
                rep = check_contribution.inspect_contribution(run_dir, validate_patch=False)
            finally:
                check_contribution.ROOT = prev_root
            return rep.get("stale_disclaimer_advisory") or []

    def test_index_only_before_a_reading_is_flagged(self) -> None:
        adv = self._advisory_for(self.INDEX_ONLY)
        self.assertEqual(len(adv), 1, adv)
        self.assertIn("demoPersonAlpha", adv[0])

    def test_nobody_has_seen_before_a_reading_is_flagged(self) -> None:
        adv = self._advisory_for(self.NOBODY_HAS_SEEN)
        self.assertEqual(len(adv), 1, adv)

    def test_disclaimer_after_the_reading_is_not_flagged(self) -> None:
        """The correctly-rewritten form must stay silent, or the check is noise."""
        self.assertEqual(self._advisory_for(self.CORRECTED), [])

    def test_advisory_never_blocks_integration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)
            run_dir = repo / "research" / "contributions" / "demo-w2-staleDisclaimer"
            run_dir.mkdir(parents=True)
            (run_dir / "report.md").write_text(
                "# Report\n\n## Outcome\nOne summary.\n\n## New leads\nNone identified.\n\n"
                "## Handoff\nDone.\n",
                encoding="utf-8",
            )
            (run_dir / "proposed-delta.json").write_text(
                json.dumps({"update_people": [{"id": "demoPersonAlpha", "summary": self.INDEX_ONLY}]}, indent=2),
                encoding="utf-8",
            )
            prev_root = check_contribution.ROOT
            check_contribution.ROOT = repo
            try:
                rep = check_contribution.inspect_contribution(run_dir, validate_patch=False)
            finally:
                check_contribution.ROOT = prev_root
            self.assertTrue(rep["stale_disclaimer_advisory"])
            self.assertTrue(rep["ok"], f"Advisory must not block: {rep['issues']}")


class UpdateCoverageCorrectsProseOnly(unittest.TestCase):
    """An integrated coverage note must be correctable; a coverage CLAIM must not.

    Before this op existed there was no way to take back a wrong sentence in
    search-coverage.json: add_coverage only appends, so a false note could be buried
    under a contradicting entry but never corrected (FRIC-549).
    """

    def _repo_with_coverage(self, tmp: str):
        repo = Path(tmp) / "archive"
        repo.mkdir()
        _init_minimal_archive(repo)
        cov_path = repo / "project" / "search-coverage.json"
        cov = json.loads(cov_path.read_text(encoding="utf-8")) if cov_path.is_file() else {"entries": []}
        cov.setdefault("entries", []).append(
            {
                "id": "COV-999001",
                "run_id": "demo-w1",
                "repository": "Demo Index",
                "locality": "Sample Parish",
                "series": "Deaths",
                "years": "1917",
                "names_checked": ["Sample Ancestor"],
                "status": "exhausted_with_hits",
                "scope": "Both acts on the page read in full.",
                "notes": "A sentence that turned out to be wrong.",
                "checked_date": "2026-12-24",
            }
        )
        cov_path.parent.mkdir(parents=True, exist_ok=True)
        cov_path.write_text(json.dumps(cov, indent=2, ensure_ascii=False), encoding="utf-8")
        return repo, cov_path

    def _apply(self, repo: Path, patch: dict):
        # dry_run still loads, stages and validates search-coverage.json in full; it
        # just does not write. That is what we want here: the canonical write path is
        # gated behind a live integration claim, which a temp repo has no business
        # holding, and every rule under test fires during staging.
        return tree_patch.apply_patch(patch, root=repo, dry_run=True)

    def test_notes_are_corrected_in_place_without_adding_an_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, cov_path = self._repo_with_coverage(tmp)
            summary = self._apply(repo, {
                "run_id": "demo-w2",
                "update_coverage": [{"id": "COV-999001", "notes": "The corrected sentence."}],
            })
            self.assertEqual(summary.get("updated_coverage"), ["COV-999001"])
            self.assertEqual(summary.get("added_coverage"), [], "update_coverage must not append an entry")
            # The on-disk claim is untouched by a dry run, which is the point.
            row = next(
                r for r in json.loads(cov_path.read_text(encoding="utf-8"))["entries"]
                if r["id"] == "COV-999001"
            )
            self.assertEqual(row["status"], "exhausted_with_hits", "claim fields must be untouched")

    def test_a_coverage_claim_cannot_be_loosened_after_integration(self) -> None:
        """The guard that matters: no silent upgrade of an unread band to 'exhausted'."""
        for field, value in (
            ("status", "exhausted_negative"),
            ("years", "1850-1950"),
            ("evidence_level", "full_read"),
            ("names_checked", ["Someone Else"]),
            ("repository", "Another Archive"),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                repo, cov_path = self._repo_with_coverage(tmp)
                with self.assertRaises(ValueError) as ctx:
                    self._apply(repo, {
                        "run_id": "demo-w2",
                        "update_coverage": [{"id": "COV-999001", field: value}],
                    })
                msg = str(ctx.exception).lower()
                # Either gate may catch it first: integrity.validate_shape rejects the
                # key at shape level, tree_patch rejects it at apply level. Both are
                # correct; what must never happen is the field going through.
                self.assertTrue(
                    "cannot change" in msg or "unsupported" in msg,
                    f"{field} was not rejected: {ctx.exception}",
                )
                self.assertIn(field, str(ctx.exception))

    def test_unknown_coverage_id_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = self._repo_with_coverage(tmp)
            with self.assertRaises(ValueError) as ctx:
                self._apply(repo, {
                    "run_id": "demo-w2",
                    "update_coverage": [{"id": "COV-404404", "notes": "no such entry"}],
                })
            self.assertIn("unknown coverage id", str(ctx.exception).lower())

    def test_empty_notes_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, _ = self._repo_with_coverage(tmp)
            with self.assertRaises(ValueError):
                self._apply(repo, {
                    "run_id": "demo-w2",
                    "update_coverage": [{"id": "COV-999001", "notes": "   "}],
                })


class StaleDisclaimerScansEveryProseField(unittest.TestCase):
    """A claim written once is usually written four times (FRIC-551).

    A reviewer names the field its objection landed in; the author fixes exactly that
    field; the same sentence goes on standing in the event detail, the source review,
    the coverage scope and the lead. Scanning only person summaries misses all of those.
    """

    STALE = (
        "ACQUIRED PURELY TO ELIMINATE, AND IT DOES. No original was read for anyone else in "
        "this sweep. A blind reader opened the register and the act says otherwise."
    )

    def _advisory(self, patch: dict) -> list:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)
            run_dir = repo / "research" / "contributions" / "demo-w3-proseFields"
            run_dir.mkdir(parents=True)
            (run_dir / "report.md").write_text(
                "# Report\n\n## Outcome\nOne claim.\n\n## New leads\nNone identified.\n\n"
                "## Handoff\nDone.\n",
                encoding="utf-8",
            )
            (run_dir / "proposed-delta.json").write_text(json.dumps(patch, indent=2), encoding="utf-8")
            prev_root = check_contribution.ROOT
            check_contribution.ROOT = repo
            try:
                return check_contribution.inspect_contribution(
                    run_dir, validate_patch=False
                ).get("stale_disclaimer_advisory") or []
            finally:
                check_contribution.ROOT = prev_root

    def test_source_review_is_scanned(self) -> None:
        adv = self._advisory({"add_sources": [{"id": "S999", "review": self.STALE}]})
        self.assertEqual(len(adv), 1, adv)
        self.assertIn("review", adv[0])

    def test_coverage_scope_is_scanned(self) -> None:
        adv = self._advisory({"add_coverage": [{"id": "COV-999", "scope": self.STALE}]})
        self.assertEqual(len(adv), 1, adv)
        self.assertIn("scope", adv[0])

    def test_event_detail_is_scanned(self) -> None:
        """The field a reviewer is least likely to name, and the one it hides in."""
        adv = self._advisory(
            {"update_people": [{"id": "demoPersonAlpha", "add_events": [{"type": "death", "detail": self.STALE}]}]}
        )
        self.assertEqual(len(adv), 1, adv)
        self.assertIn("add_events[].detail", adv[0])

    def test_lead_and_disambiguation_prose_are_scanned(self) -> None:
        adv = self._advisory({
            "add_leads": [{"title": "t", "origin": "o", "question": self.STALE, "next_action": "n"}],
            "add_disambiguations": [{"id": "DIS-999", "reason_excluded": self.STALE}],
        })
        self.assertEqual(len(adv), 2, adv)

    def test_one_claim_in_four_places_is_reported_four_times(self) -> None:
        """The whole point: the author must see every copy, not the first one."""
        adv = self._advisory({
            "add_sources": [{"id": "S999", "review": self.STALE}],
            "add_coverage": [{"id": "COV-999", "scope": self.STALE}],
            "update_people": [{
                "id": "demoPersonAlpha",
                "summary": self.STALE,
                "add_events": [{"type": "death", "detail": self.STALE}],
            }],
        })
        self.assertEqual(len(adv), 4, adv)


class ShadowedEventWarnsOnAppendedDuplicate(unittest.TestCase):
    """add_events APPENDS. A wave that reads the original behind an index-backed
    event usually means to REPLACE it, and nothing was checking (FRIC-552).
    """

    def _apply(self, events: list, add: list) -> list:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)
            tree_file = repo / "family" / "tree.json"
            tree = json.loads(tree_file.read_text(encoding="utf-8"))
            tree["people"][0]["events"] = events
            tree_file.write_text(json.dumps(tree, indent=2), encoding="utf-8")
            patch = {
                "run_id": "demo-w1-shadow",
                "add_sources": [{"id": "auto", "alias": "SRC_X", "title": "Demo register act", "type": "civil register", "path": "documents/demo.jpg"}],
                "update_people": [{"id": tree["people"][0]["id"], "add_events": add}],
            }
            out = tree_patch.apply_patch(patch, root=repo, dry_run=True)
            return out.get("shadowed_events") or []

    def test_second_death_is_flagged_even_on_a_different_date(self) -> None:
        """A person has exactly one death. Two is always a mistake, dates aside."""
        flagged = self._apply(
            [{"type": "death", "date": "1885-07-14", "status": "likely", "source": "SRC_X"}],
            [{"type": "death", "date": "1885-07-15", "status": "documented", "source": "SRC_X"}],
        )
        self.assertEqual(len(flagged), 1, flagged)
        self.assertEqual(flagged[0]["type"], "death")
        self.assertIn("singular", flagged[0]["reason"])

    def test_the_real_case_same_date_index_then_original(self) -> None:
        flagged = self._apply(
            [{"type": "death", "date": "1885-07-14", "status": "likely", "basis": "indirect_records", "source": "SRC_X"}],
            [{"type": "death", "date": "1885-07-14", "status": "documented", "basis": "original_record", "source": "SRC_X"}],
        )
        self.assertEqual(len(flagged), 1, flagged)
        self.assertEqual(flagged[0]["existing_status"], "likely")
        self.assertEqual(flagged[0]["new_status"], "documented")

    def test_repeatable_event_on_a_different_date_is_not_flagged(self) -> None:
        """Someone can live in two places. Only an exact date clash is suspicious."""
        self.assertEqual(
            self._apply(
                [{"type": "residence", "date": "1910", "status": "documented", "source": "SRC_X"}],
                [{"type": "residence", "date": "1920", "status": "documented", "source": "SRC_X"}],
            ),
            [],
        )

    def test_repeatable_event_on_the_same_date_is_flagged(self) -> None:
        flagged = self._apply(
            [{"type": "residence", "date": "1910", "status": "documented", "source": "SRC_X"}],
            [{"type": "residence", "date": "1910", "status": "documented", "source": "SRC_X"}],
        )
        self.assertEqual(len(flagged), 1, flagged)
        self.assertIn("same type and date", flagged[0]["reason"])

    def test_replacing_via_events_is_silent(self) -> None:
        """The correct fix must not trip the warning it exists to prompt."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "archive"
            repo.mkdir()
            _init_minimal_archive(repo)
            tree_file = repo / "family" / "tree.json"
            tree = json.loads(tree_file.read_text(encoding="utf-8"))
            tree["people"][0]["events"] = [{"type": "death", "date": "1885-07-14", "status": "likely", "source": "SRC_X"}]
            tree_file.write_text(json.dumps(tree, indent=2), encoding="utf-8")
            out = tree_patch.apply_patch(
                {
                    "run_id": "demo-w1-shadow",
                    "add_sources": [{"id": "auto", "alias": "SRC_X", "title": "Demo register act", "type": "civil register", "path": "documents/demo.jpg"}],
                    "update_people": [{
                        "id": tree["people"][0]["id"],
                        "events": [{"type": "death", "date": "1885-07-14", "status": "documented", "source": "SRC_X"}],
                    }],
                },
                root=repo,
                dry_run=True,
            )
            self.assertEqual(out.get("shadowed_events") or [], [])

    def test_a_clean_first_event_is_silent(self) -> None:
        self.assertEqual(
            self._apply([], [{"type": "death", "date": "1885-07-14", "status": "documented", "source": "SRC_X"}]), []
        )


class FrictionLogPathTests(unittest.TestCase):
    def test_a_file_that_is_not_a_log_gets_a_plain_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wrong = Path(tmp) / "some_tool.py"
            wrong.write_text("import json\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not a friction log"):
                friction_log.load_entries(wrong)
