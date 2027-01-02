"""End-to-end synthetic workflow test from a completely isolated temporary archive."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from genealogy_harness import cli

SAMPLE_GEDCOM = """0 HEAD
1 SOUR SYNTHETIC
1 GEDC
2 VERS 5.5.1
0 @I1@ INDI
1 NAME Jordan /Vance/
1 SEX M
1 BIRT
2 DATE 14 MAY 1992
2 PLAC Portland, Oregon, USA
0 @I2@ INDI
1 NAME David /Vance/
1 SEX M
1 BIRT
2 DATE 11 MAR 1964
2 PLAC Tacoma, Washington, USA
0 @I3@ INDI
1 NAME Arthur /Vance/
1 SEX M
1 BIRT
2 DATE 4 FEB 1935
2 PLAC Spokane, Washington, USA
1 DEAT
2 DATE 19 NOV 2012
2 PLAC Tacoma, Washington, USA
0 @I4@ INDI
1 NAME Marta /Lindholm/
1 SEX F
1 BIRT
2 DATE 17 JUN 1938
2 PLAC Gothenburg, Sweden
1 DEAT
2 DATE 8 JAN 2019
2 PLAC Tacoma, Washington, USA
0 @F1@ FAM
1 HUSB @I2@
1 CHIL @I1@
0 @F2@ FAM
1 HUSB @I3@
1 WIFE @I4@
1 CHIL @I2@
1 MARR
2 DATE 12 AUG 1961
2 PLAC Tacoma, Washington, USA
0 TRLR
"""


class TestEndToEndSyntheticWorkflow(unittest.TestCase):
    def test_init_brief_claim_patch_audit_portals_site_and_export_with_git(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ged_in = tmp_path / "seed.ged"
            ged_in.write_text(SAMPLE_GEDCOM, encoding="utf-8")
            archive = tmp_path / "vance-archive"

            # 1. Day-0 init WITH default Git enabled + GEDCOM import
            rc = cli.main([
                "init", str(archive),
                "--title", "Vance Family Ledger",
                "--root-name", "Jordan Vance",
                "--gedcom", str(ged_in),
            ])
            self.assertEqual(rc, 0)
            self.assertTrue((archive / "site/index.html").is_file())
            self.assertTrue((archive / "site/data.js").is_file())

            # Make an initial commit so git branch `main` has HEAD
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=archive, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=archive, check=True)
            subprocess.run(["git", "add", "."], cwd=archive, check=True)
            subprocess.run(["git", "commit", "-q", "--no-gpg-sign", "-m", "Initial scaffold"], cwd=archive, check=True)

            site_js = (archive / "site/data.js").read_text(encoding="utf-8")
            site_data = json.loads(site_js.removeprefix("window.FAMILY_DATA = ").removesuffix(";\n"))
            self.assertEqual(site_data["stats"]["people"], 4)
            self.assertGreaterEqual(len(site_data["config"]["worlds"]), 2)

            # 2. Headline Day-0 commands: audit, brief, portals (including --archive=DIR syntax!)
            self.assertEqual(cli.main([f"--archive={archive}", "audit", "--strict", "--compact"]), 0)
            self.assertEqual(cli.main(["brief", "--person", "martaLindholm", f"--archive={archive}"]), 0)
            self.assertEqual(
                cli.main([
                    "portals", "configure", "archion.de",
                    "--plan", "monthly",
                    "--expires", "2030-01-31",
                    "--browser-mode", "mcp",
                    "--archive", str(archive),
                ]),
                0,
            )
            self.assertEqual(cli.main(["portals", "--archive", str(archive)]), 0)

            # 3. Stage a structured delta referencing a shared source mentioning a living person
            contrib = archive / "research/contributions/w1-sweden"
            contrib.mkdir(parents=True)
            delta_file = contrib / "proposed-delta.json"
            delta_file.write_text(
                json.dumps(
                    {
                        "add_sources": [
                            {
                                "id": "auto",
                                "alias": "src_gothenburg",
                                "title": "Gothenburg Parish Baptismal Register 1938",
                                "type": "parish register",
                                "url": "https://riksarkivet.example/gothenburg-1938-p42",
                                "review": "Inspected baptismal entry naming parents of Marta Lindholm (shared by Jordan Vance).",
                            }
                        ],
                        "add_people": [
                            {
                                "id": "erikLindholm",
                                "name": "Erik Lindholm",
                                "aliases": [],
                                "events": [
                                    {
                                        "type": "birth",
                                        "date": "1908",
                                        "place": "Gothenburg, Sweden",
                                        "source": "src_gothenburg",
                                        "status": "documented",
                                    }
                                ],
                                "sources": ["src_gothenburg"],
                            }
                        ],
                        "add_relationships": [
                            {
                                "type": "parent",
                                "parent": "erikLindholm",
                                "child": "martaLindholm",
                                "parent_kind": "biological",
                                "status": "verified",
                                "basis": "original_record",
                                "sources": ["src_gothenburg"],
                                "note": "Named as father on 1938 Gothenburg baptismal act.",
                            }
                        ],
                        "add_coverage": [
                            {
                                "id": "auto",
                                "repository": "Swedish National Archives",
                                "locality": "Gothenburg",
                                "series": "Births",
                                "years": "1905-1910",
                                "names_checked": ["Lindholm"],
                                "status": "exhausted_with_hits",
                                "scope": "Index and parish book",
                                "checked_date": "2026-01-16",
                                "run_id": "w1-sweden",
                            }
                        ],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                cli.main(["patch", str(delta_file), "--dry-run", "--auto-ids", "--archive", str(archive)]),
                0,
            )

            from genealogy_harness.engine import integrity
            (contrib / "second-reading.md").write_text(
                "Reviewer: verifier-2\nEvidence locator: parish register page 2\n"
                "Literal reading: Erik named as father\nIntegration disposition: verified\n"
                f"Proposal SHA256: {integrity.digest(json.loads(delta_file.read_text()))}\n"
            )
            # On default Git `main`, acquire integration claim token via `genealogy claim`
            claim_proc = subprocess.run(
                [sys.executable, "-m", "genealogy_harness.cli", "claim", "claim", "integration", "--owner", "test-w1", "--archive", str(archive)],
                capture_output=True,
                text=True,
                check=True,
            )
            token = json.loads(claim_proc.stdout)["token"]
            self.assertTrue(token)

            self.assertEqual(
                cli.main(["patch", str(delta_file), "--auto-ids", "--token", token, "--mark-integrated", "--archive", str(archive)]),
                0,
            )
            self.assertEqual(
                cli.main(["claim", "release", "integration", "--token", token, "--archive", str(archive)]),
                0,
            )
            self.assertTrue((contrib / ".integrated.json").is_file())

            # 4. Validate registries, verify custom static override preservation, and test --redact-living build
            self.assertEqual(cli.main(["audit", "--strict", "--compact", "--archive", str(archive)]), 0)
            self.assertEqual(cli.main(["coverage", "validate", "--archive", str(archive)]), 0)

            custom_marker = "<!-- custom archive override -->"
            (archive / "site/index.html").write_text(custom_marker, encoding="utf-8")
            self.assertEqual(cli.main(["build-site", "--archive", str(archive)]), 0)
            self.assertEqual((archive / "site/index.html").read_text(encoding="utf-8"), custom_marker)

            redacted_dir = tmp_path / "public-preview"
            self.assertEqual(
                cli.main(["build-site", "--archive", str(archive), "--out", str(redacted_dir), "--redact-living"]),
                0,
            )
            redacted_raw = (redacted_dir / "data.js").read_text(encoding="utf-8")
            self.assertNotIn("jordanVance", redacted_raw)
            self.assertNotIn("Jordan Vance", redacted_raw)
            redacted_data = json.loads(
                redacted_raw
                .removeprefix("window.FAMILY_DATA = ")
                .removesuffix(";\n")
            )
            self.assertEqual(redacted_data["stats"]["people"], 5)
            self.assertTrue(redacted_data["living_redacted"])
            living_pubs = [p for p in redacted_data["people"] if p.get("living") is True]
            self.assertTrue(living_pubs)
            self.assertTrue(all(str(p["id"]).startswith("living-") for p in living_pubs))
            self.assertTrue(all(p["name"] == "Living" and p["events"] == [] for p in living_pubs))

            # 5. Export GEDCOM 7.0 with living redaction (including inside shared SOUR notes!)
            ged_out = tmp_path / "exported.ged"
            self.assertEqual(
                cli.main(["export-gedcom", "--no-living", "--out", str(ged_out), "--archive", str(archive)]),
                0,
            )
            ged_text = ged_out.read_text(encoding="utf-8")
            self.assertIn("1 SOUR GENEALOGY_HARNESS", ged_text)
            self.assertIn("Erik /Lindholm/", ged_text)
            self.assertNotIn("14 MAY 1992", ged_text)
            self.assertNotIn("Jordan Vance", ged_text)


if __name__ == "__main__":
    unittest.main()
