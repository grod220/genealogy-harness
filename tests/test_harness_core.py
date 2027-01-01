"""Unit tests for genealogy_harness config, CLI, GEDCOM intake, and PII leak guard."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

from genealogy_harness import cli, config, gedcom_import, pii_guard

FIXTURE = Path(__file__).resolve().parent / "fixtures/vance_morales"


class TestConfigAndInit(unittest.TestCase):
    def test_auto_derives_grandparent_worlds_when_config_missing(self) -> None:
        cfg = config.load_archive_config(FIXTURE)
        self.assertIsNone(cfg["config_path"])
        self.assertEqual(cfg["archive"]["default_root"], "jordanVance")
        self.assertEqual(cfg["primary_root_ids"], ["jordanVance"])
        world_anchors = [a for w in cfg["worlds"] for a in w["anchors"]]
        self.assertIn("arthurVance", world_anchors)
        self.assertIn("martaLindholm", world_anchors)
        self.assertIn("claireKowalski", world_anchors)
        self.assertEqual(cfg["privacy"]["living_cutoff_years"], 110)
        self.assertTrue(cfg["harness_compat_ok"])

    def test_harness_compat_enforces_version_specifier(self) -> None:
        ok, _ = config.check_harness_compat(">=0.2,<1.0", "0.2.1")
        self.assertTrue(ok)
        bad, msg = config.check_harness_compat(">=2.0,<3.0", "0.2.1")
        self.assertFalse(bad)
        self.assertIn("does not satisfy", msg)

    def test_cli_init_and_doctor_on_fresh_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "new-family-archive"
            rc = cli.main(["init", str(dest), "--title", "Vance Ledger", "--root-name", "Jordan Vance", "--no-git"])
            self.assertEqual(rc, 0)
            self.assertTrue((dest / "archive.config.json").is_file())
            self.assertTrue((dest / "family/tree.json").is_file())
            self.assertTrue((dest / "AGENTS.md").is_file())
            self.assertIn("openancestry.org/agent.md", (dest / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertTrue((dest / "CLAUDE.md").is_file())
            self.assertTrue((dest / ".ledger/local/portals.json").is_file())

            loaded = config.load_archive_config(dest)
            self.assertEqual(loaded["archive"]["title"], "Vance Ledger")
            self.assertEqual(loaded["archive"]["default_root"], "jordanVance")

            self.assertEqual(cli.main(["doctor", "--archive", str(dest), "--drift", "--json"]), 0)

    def test_init_gedcom_with_notes_infers_root_and_copies_notes(self) -> None:
        ged_utf16 = (
            "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n"
            "0 @I1@ INDI\n1 NAME José /Núñez/\n1 SEX M\n1 BIRT\n2 DATE 1995\n"
            "1 FAMC @F1@\n2 PEDI adopted\n"
            "1 NOTE First line\n2 CONT Second line\n"
            "0 @I2@ INDI\n1 NAME Elena /Núñez/\n1 SEX F\n1 BIRT\n2 DATE 1965\n"
            "0 @F1@ FAM\n1 WIFE @I2@\n1 CHIL @I1@\n"
            "0 TRLR\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ged_file = tmp_path / "family_utf16.ged"
            ged_file.write_bytes(ged_utf16.encode("utf-16"))
            notes_file = tmp_path / "oral-notes.md"
            notes_file.write_text("# Interview notes\nGrandmother lived in Oaxaca.\n", encoding="utf-8")
            dest = tmp_path / "nunez-archive"

            # Omit --root-name: should infer José Núñez, NOT leak "Jordan Vance"
            rc = cli.main([
                "init", str(dest),
                "--title", "Nunez Ledger",
                "--gedcom", str(ged_file),
                "--notes", str(notes_file),
                "--no-git",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue((dest / "notes/oral-notes.md").is_file())

            cfg = config.load_archive_config(dest)
            self.assertEqual(cfg["archive"]["default_root"], "joseNunez")
            self.assertIn("José Núñez", cfg["archive"]["subtitle"])
            self.assertNotIn("Jordan", cfg["archive"]["subtitle"])

            tree = json.loads((dest / "family/tree.json").read_text(encoding="utf-8"))
            parent_edges = [r for r in tree["relationships"] if r["type"] == "parent"]
            self.assertEqual(len(parent_edges), 1)
            self.assertEqual(parent_edges[0]["parent_kind"], "adoptive")
            jose = next(p for p in tree["people"] if p["id"] == "joseNunez")
            self.assertEqual(jose.get("living"), True)
            self.assertIn("Second line", jose.get("summary", ""))

            # Overwrite protection without --force
            rc_fail = cli.main(["import-gedcom", str(ged_file), "--archive", str(dest)])
            self.assertEqual(rc_fail, 1)
            rc_ok = cli.main(["import-gedcom", str(ged_file), "--archive", str(dest), "--force"])
            self.assertEqual(rc_ok, 0)
            self.assertTrue((dest / "family/tree.json.bak").is_file())

    def test_doctor_drift_flags_duplicated_engine_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "drift-archive"
            self.assertEqual(cli.main(["init", str(dest), "--root-name", "Sam Rivera", "--no-git"]), 0)
            tools_dir = dest / "tools"
            tools_dir.mkdir()
            (tools_dir / "tree_audit.py").write_text("# duplicated copy\n" * 60, encoding="utf-8")
            self.assertEqual(cli.main(["doctor", "--archive", str(dest), "--drift"]), 1)
            # Replace with thin shim -> passes
            (tools_dir / "tree_audit.py").write_text(
                "from genealogy_harness.engine.tree_audit import *\n", encoding="utf-8"
            )
            self.assertEqual(cli.main(["doctor", "--archive", str(dest), "--drift"]), 0)


class TestPiiGuard(unittest.TestCase):
    def test_detects_paths_windows_emails_secrets_camelcase_and_accents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            denylist = root / "deny.txt"
            denylist.write_text("# Private\nSecretSurname\nValdes\n", encoding="utf-8")
            sample = root / "sample.py"
            sample.write_text(
                f'MAC = "/{"Users"}/example/private"\n'
                f'WIN = r"C:\\{"Users"}\\alice\\Desktop\\tree.ged"\n'
                'EMAIL = "person' + '@gmail.com"\n'
                'SAFE_EMAIL = "user@users.noreply.github.com"\n'
                'KEY = "sk-' + '1234567890abcdefghijklmnop"  # pii-guard: allow\n'
                'ACCENT = "Valdés"\n'
                'CAMEL = "mariaSecretSurname"\n'
                f'OK = "/{"Users"}/ignored/ok"  # pii-guard: allow\n',
                encoding="utf-8",
            )
            findings = pii_guard.scan_directory(root, denylist_path=denylist, ignore_files={"deny.txt"})
            rules = {f["rule"] for f in findings}
            self.assertIn("local_macos_home_path", rules)
            self.assertIn("local_windows_home_path", rules)
            self.assertIn("personal_email", rules)
            self.assertIn("openai_api_key", rules)  # allow must NOT bypass secrets
            self.assertIn("denylist:Valdes", rules)  # NFKD accent fold
            self.assertIn("denylist:SecretSurname", rules)  # camelCase match
            self.assertEqual(len(findings), 6)

    def test_exported_denylist_catches_ancestor_names_and_record_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive, repo = Path(tmp) / "archive", Path(tmp) / "repo"
            (archive / "family").mkdir(parents=True)
            (archive / "project").mkdir()
            repo.mkdir()
            people = [
                {"id": "p1", "name": "Anna Thornquist (Zellmark)", "aliases": ["Thornquist Anna"], "living": False},
                {"id": "p5", "name": "Otto Thornquist"},
                {"id": "p7", "name": "Otto Beispielßen"},
                {"id": "p8", "name": "Otto De Anna"},
                {"id": "p2", "name": "Casey Q. Sharp", "living": False},
                {"id": "p3", "name": "Anna Maria"},
                {"id": "p6", "name": "Maria Quistmar"},
                {"id": "p4", "name": "Maria Patch", "aliases": ["Maria baptism"]},
            ]
            (archive / "family/tree.json").write_text(json.dumps({"people": people}), encoding="utf-8")
            (archive / "family/sources.json").write_text(
                json.dumps({"sources": [{"id": "S1", "title": "Death cert D-X-1900-0001234", "date": "19000101"}]}),
                encoding="utf-8",
            )
            (archive / "project/search-coverage.json").write_text(
                json.dumps({"entries": [{"archival_id": "9X8Y-Z7W; film 7654321"}]}), encoding="utf-8"
            )
            denylist = Path(tmp) / "deny.txt"
            pii_guard.export_denylist_from_archive(archive, denylist)

            def matches(text: str) -> set[str]:
                (repo / "sample.txt").write_text(text, encoding="utf-8")
                return {str(f["match"]) for f in pii_guard.scan_directory(repo, denylist_path=denylist)}

            # Deceased ancestors count, and punctuation or a dropped middle initial does not hide a name
            self.assertEqual(matches("hansZellmark and THORNQUIST"), {"Zellmark", "THORNQUIST"})
            self.assertEqual(matches("Casey Q Sharp"), {"Casey Q Sharp"})
            self.assertEqual(matches("Beispielßen; Otto de Anna"), {"Beispielssen", "Otto de Anna"})
            self.assertEqual(matches("Sharp, then Casey Sharp"), {"Casey Sharp"})
            self.assertEqual(matches("cert 0001234, film 7654321, ark 9X8Y-Z7W"), {"0001234", "7654321", "9X8Y Z7W"})
            self.assertEqual(matches("Anna Maria: a sharp patch, baptism on 19000101, HTTP-403"), set())

    def test_nonexistent_target_fails_and_sdist_is_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            missing = tmp_path / "does-not-exist"
            self.assertEqual(pii_guard.main([str(missing)]), 2)

            sdist = tmp_path / "pkg-0.1.0.tar.gz"
            payload = f'LEAK = "/{"Users"}/bob/secret"\n'.encode("utf-8")
            with tarfile.open(sdist, "w:gz") as tf:
                ti = tarfile.TarInfo("pkg-0.1.0/mod.py")
                ti.size = len(payload)
                tf.addfile(ti, io.BytesIO(payload))
            self.assertEqual(pii_guard.main([str(sdist)]), 1)

            whl = tmp_path / "pkg-0.1.0-py3-none-any.whl"
            with zipfile.ZipFile(whl, "w") as zf:
                zf.writestr("pkg/clean.py", "X = 1\n")
            self.assertEqual(pii_guard.main([str(whl)]), 0)

    def test_history_keeps_scanning_user_pii_in_actions_pull_requests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            private_domain = "@gmail.com"
            env = dict(
                os.environ,
                GIT_AUTHOR_NAME="Fixture Author",
                GIT_AUTHOR_EMAIL="fixture@example.com",
                GIT_COMMITTER_NAME="Fixture Committer",
                GIT_COMMITTER_EMAIL="fixture@example.com",
            )

            def git(*args: str, **identity: str) -> str:
                return subprocess.check_output(
                    ["git", *args], cwd=root, env={**env, **identity}, text=True
                ).strip()

            git("init", "-q", "-b", "main")
            (root / "sample.txt").write_text("blob" + private_domain, encoding="utf-8")
            git("add", "sample.txt")
            tree = git("write-tree")
            base = git("commit-tree", tree, "-m", "Base")
            head = git(
                "commit-tree", tree, "-p", base, "-m", "User commit",
                GIT_AUTHOR_EMAIL="author" + private_domain,
            )
            merge = git(
                "commit-tree", tree, "-p", base, "-p", head,
                "-m", f"Merge {head} into {base}", "-m", "message" + private_domain,
                GIT_AUTHOR_EMAIL="synthetic" + private_domain,
                GIT_COMMITTER_NAME="GitHub", GIT_COMMITTER_EMAIL="noreply" + "@github.com",
            )
            git("update-ref", "refs/heads/main", base)
            git("update-ref", "refs/heads/feature", head)
            git("checkout", "--quiet", "--detach", merge)

            event = root / ".git" / "event.json"
            event.write_text(
                json.dumps({"number": 42, "pull_request": {"head": {"sha": head}, "base": {"sha": base}}}),
                encoding="utf-8",
            )
            actions_env = {
                "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_WORKSPACE": str(root), "GITHUB_EVENT_PATH": str(event),
                "GITHUB_REF": "refs/pull/42/merge", "GITHUB_SHA": merge,
            }

            def emails(**overrides: str) -> set[str]:
                with mock.patch.dict(os.environ, {**actions_env, **overrides}):
                    return {str(f["match"]) for f in pii_guard.scan_history(root) if f["rule"] == "personal_email"}

            self.assertEqual(emails(), {prefix + private_domain for prefix in ("author", "message", "blob")})

            # A push or a claimed merge with inconsistent event data keeps all metadata in scope.
            self.assertIn("synthetic" + private_domain, emails(GITHUB_EVENT_NAME="push"))
            self.assertIn("synthetic" + private_domain, emails(GITHUB_SHA=head))
            event.write_text(
                json.dumps({"number": 42, "pull_request": {"head": {"sha": base}, "base": {"sha": base}}}),
                encoding="utf-8",
            )
            self.assertIn("synthetic" + private_domain, emails())

    def test_pii_guard_living_person_canary(self) -> None:
        import secrets

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "archive"
            out_repo = Path(tmp) / "public-export"
            (archive / "family").mkdir(parents=True)
            out_repo.mkdir()
            token = secrets.token_hex(3).upper()
            given = f"Soren{token}"
            surname = f"Kestrel{token}"
            (archive / "family/tree.json").write_text(
                json.dumps({"people": [{"id": "liv1", "name": f"{given} {surname}", "living": True, "born": "1998"}]}),
                encoding="utf-8",
            )
            denylist = Path(tmp) / "canary-deny.txt"
            pii_guard.export_denylist_from_archive(archive, denylist)

            sample = out_repo / "notes.md"
            sample.write_text(f"Exported record mentioning {given} {surname}.\n", encoding="utf-8")
            self.assertEqual(pii_guard.main([str(out_repo), "--denylist", str(denylist)]), 1)

            sample.write_text("Exported record with living people redacted.\n", encoding="utf-8")
            self.assertEqual(pii_guard.main([str(out_repo), "--denylist", str(denylist)]), 0)

    def test_harness_repo_passes_builtin_pii_guard(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        findings = pii_guard.scan_directory(repo_root)
        self.assertEqual(findings, [], f"Unexpected PII/path findings: {findings}")


if __name__ == "__main__":
    unittest.main()


class SpanishLiteralReadingPassesPendingScreen(unittest.TestCase):
    """A faithful Spanish literal reading must not be rejected as an unfinished review.

    Regression for a real blocker found on 2026-12-24: the pending screen used a
    case-insensitive \\btodo\\b, and many Spanish-language civil acts
    contain "Todo lo cual presenciaron como testigos" and "de todo ello, como
    Secretario, certifico". Quoting the act faithfully therefore made the review
    unsignable, and the failure was reported as "Second reading still pending",
    which points the author at the wrong thing entirely.
    """

    def _review(self, body):
        import tempfile, pathlib
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "second-reading.md").write_text(body, encoding="utf-8")
        return d

    def _run(self, body, digest="d" * 64):
        from genealogy_harness.engine import integrity
        return integrity.require_review({"__digest_sha256": digest}, self._review(body))

    def _body(self, literal, disposition="verified"):
        return (
            "Reviewer: blind-reader\n"
            "Proposal SHA256: " + "d" * 64 + "\n"
            "Evidence locator: Example civil register, act 1 of 1 January 1890\n"
            "Literal reading: " + literal + "\n"
            "Integration disposition: " + disposition + "\n"
        )

    def test_spanish_act_boilerplate_is_not_a_pending_marker(self):
        for literal in (
            "Todo lo cual presenciaron como testigos Don Fulano de Tal.",
            "de todo ello, como Secretario, certifico.",
            "naturales todos de este termino municipal, y son difuntos.",
        ):
            with self.subTest(literal=literal):
                try:
                    self._run(self._body(literal))
                except ValueError as exc:
                    self.assertNotIn("still pending", str(exc), literal)

    def test_todo_line_at_line_start_is_still_a_pending_marker(self):
        for literal, marker in (
            ("reading fine", "\nTODO: check the folio\n"),
            ("reading fine", "\n- todo: check the folio\n"),
            ("reading fine", "\nThis is a to-do item\n"),
            ("reading fine", "\nNot yet reviewed\n"),
            ("reading fine", "\n[pending]\n"),
        ):
            with self.subTest(marker=marker.strip()):
                with self.assertRaises(ValueError) as cm:
                    self._run(self._body(literal) + marker)
                self.assertIn("still pending", str(cm.exception))
