"""Regression tests for overnight tactical fixes (FRIC-437, FRIC-438, FRIC-439).

1. FRIC-437: epistemic.normalize_epistemic recognizes source_grade='primary_original'
   and hyphen/underscore normalized ORIGINAL_VITAL_TYPES without false-positive warnings.
2. FRIC-438: tree_patch.apply_patch refuses non-dry-run re-apply when a sibling
   .integrated.json receipt already exists, unless force=True (while dry_run still works).
3. FRIC-439: task_claim.py claim and recover accept --json without argparse errors.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from genealogy_harness.engine import brief_compiler, epistemic, portal_status, tree_patch


class BriefEventEvidenceTests(unittest.TestCase):
    def test_brief_uses_later_original_without_hiding_the_marriage(self) -> None:
        events = [
            {"type": "birth", "date": "1901", "status": "candidate", "source": "S1"},
            {"type": "marriage", "date": "1924-05-16", "status": "candidate", "source": "S2"},
            {"type": "birth", "date": "1901-02-03", "status": "verified", "source": "S3"},
        ]
        tree = {"people": [{"id": "p1", "name": "Test Person", "events": events}]}
        line = brief_compiler.extract_subgraph(tree, "p1")[0]
        self.assertIn("birth 1901-02-03 () [S3]", line)
        self.assertIn("marriage 1924-05-16~candidate", line)
        self.assertNotIn("[S1]", line)

    def test_brief_preserves_competing_dates_and_explicitly_disputed_events(self) -> None:
        events = [
            {"type": "birth", "date": "1901", "status": "candidate", "source": "S1"},
            {"type": "marriage", "date": "1924-05-16", "status": "disputed", "source": "S2"},
            {"type": "birth", "date": "1901-02-03", "status": "verified", "source": "S3"},
            {"type": "birth", "date": "1901-02-04", "status": "documented", "source": "S4"},
            {"type": "marriage", "date": "1924-05-16", "status": "documented", "source": "S5"},
        ]
        tree = {"people": [{"id": "p1", "name": "Test Person", "events": events}]}
        line = brief_compiler.extract_subgraph(tree, "p1")[0]
        self.assertIn("birth 1901~candidate", line)
        self.assertIn("marriage 1924-05-16~disputed", line)


class TestOvernightTacticalFixes(unittest.TestCase):
    def test_fric437_primary_original_source_grade_and_hyphen_type(self) -> None:
        sources = {
            "S_PARISH_HYPHEN": {
                "id": "S_PARISH_HYPHEN",
                "type": "parish-register",
                "source_grade": "primary_original",
                "title": "Musterstadt Parish 1702 Marriage",
            },
            "S_GRADE_ONLY": {
                "id": "S_GRADE_ONLY",
                "type": "church_record",
                "source_grade": "primary_original",
                "title": "Church Register Scan",
            },
            "S_DERIVATIVE": {
                "id": "S_DERIVATIVE",
                "type": "secondary compilation / index",
                "source_grade": "secondary_compiled",
                "title": "Index Only",
            },
        }
        rel = {"type": "parent", "status": "verified", "basis": "original_record"}

        _, _, _, warns_hyphen = epistemic.normalize_epistemic(
            rel, ["S_PARISH_HYPHEN"], sources, kind="relationship"
        )
        self.assertEqual(warns_hyphen, [])

        _, _, _, warns_grade = epistemic.normalize_epistemic(
            rel, ["S_GRADE_ONLY"], sources, kind="relationship"
        )
        self.assertEqual(warns_grade, [])

        _, _, _, warns_deriv = epistemic.normalize_epistemic(
            rel, ["S_DERIVATIVE"], sources, kind="relationship"
        )
        self.assertTrue(any("lacks a primary original source" in w for w in warns_deriv))

    def test_fric438_refuse_double_apply_when_integrated_receipt_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            contrib = root / "research" / "contributions" / "sample-run"
            contrib.mkdir(parents=True)
            proposal = contrib / "proposed-delta.json"
            delta = {"add_sources": []}
            proposal.write_text(json.dumps(delta), encoding="utf-8")
            (contrib / ".integrated.json").write_text(
                json.dumps({"integrated_date": "2026-12-14", "proposal_sha256": "abc"}),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "Contribution already integrated"):
                tree_patch.apply_patch(
                    delta,
                    root=root,
                    dry_run=False,
                    proposal_path=proposal,
                    force=False,
                )

    def test_fric439_task_claim_accepts_json_flag_on_claim_and_recover(self) -> None:
        for subcmd in ("claim", "recover"):
            proc = subprocess.run(
                [sys.executable, "-m", "genealogy_harness.engine.task_claim", subcmd, "--help"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("--json", proc.stdout, f"Missing --json flag on task_claim {subcmd}")

    def test_brief_compiler_extract_primary_localities_ranks_clean_places(self) -> None:
        person = {
            "id": "p1",
            "name": "Casey Q. Sample",
            "events": [
                {"type": "residence", "place": "Eureka, Humboldt County, California, USA (notes list wife)"},
                {"type": "residence", "place": "Eureka, Humboldt County, California, USA"},
                {"type": "census", "place": "Pasadena, Los Angeles County, California, USA (candidate trace)"},
            ],
        }
        locs = brief_compiler._extract_primary_localities(person)
        self.assertEqual(locs[0], "Eureka")
        self.assertIn("Los Angeles County", locs)
        self.assertNotIn("angeles", [x.lower() for x in locs])
        self.assertNotIn("wife", [x.lower() for x in locs])
        self.assertNotIn("list", [x.lower() for x in locs])

    def test_portal_auth_preflight_and_public_archive_daily_caps(self) -> None:
        self.assertGreaterEqual(portal_status.RATE_POLICIES["data.matricula-online.eu"]["max_queries_per_day"], 450)
        self.assertEqual(portal_status.RATE_POLICIES["szukajwarchiwach.gov.pl"]["max_queries_per_day"], 450)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "portal-status.json"
            now_iso = "2026-12-14T17:00:00+00:00"
            p.write_text(json.dumps({
                "schema_version": 1,
                "portals": {
                    "familysearch.org": {"status": "auth_expired", "checked_utc": now_iso, "note": "Signed out"},
                    "archion.de": {"status": "auth_expired", "checked_utc": "2026-12-14T10:00:00+00:00", "note": "Stale expired"},
                    "ancestry.com": {"status": "ok", "checked_utc": now_iso},
                    "newspapers.com": {"status": "ok", "checked_utc": "2026-12-13T01:00:00+00:00"},
                    "gpa.eastview.com": {"status": "ok", "checked_utc": now_iso},
                },
            }), encoding="utf-8")
            res = portal_status.auth_preflight(
                path=p,
                stale_ok_hours=12.0,
                stale_auth_hours=1.0,
                now=datetime(2026, 12, 14, 17, 15, tzinfo=timezone.utc),
            )
            self.assertTrue(res["has_user_action"])
            self.assertEqual([r["origin"] for r in res["action_required"]], ["familysearch.org"])
            self.assertEqual(sorted(r["origin"] for r in res["verify_live"]), ["archion.de", "newspapers.com"])
            self.assertEqual(sorted(r["origin"] for r in res["ready"]), ["ancestry.com"])

            # Default auth_preflight (no stale_ok_hours override) must match each portal's own ttl_hours (6h).
            res_default = portal_status.auth_preflight(
                path=p,
                now=datetime(2026, 12, 14, 23, 15, tzinfo=timezone.utc),
            )
            self.assertEqual(
                sorted(r["origin"] for r in res_default["verify_live"]),
                ["ancestry.com", "archion.de", "familysearch.org", "newspapers.com"],
            )
            self.assertNotIn("gpa.eastview.com", {r["origin"] for r in res_default["verify_live"]})
            self.assertNotIn("gpa.eastview.com", {r["origin"] for r in res_default["action_required"]})
            self.assertEqual(res_default["ready"], [])

    def test_auth_preflight_defers_active_security_cooldown_until_single_probe(self) -> None:
        now = datetime(2026, 12, 16, 15, tzinfo=timezone.utc)
        origin = "newspapers.com"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "portal-status.json"
            portal_status.record_usage(origin, queries=0, status="ok", note="Signed in", path=path, now=now)
            hit = portal_status.record_usage(origin, queries=1, status="turnstile", path=path, now=now)
            until = datetime.fromisoformat(hit["cooldown_until_utc"])

            for checked_at in (now + timedelta(minutes=5), until - timedelta(minutes=1)):
                with self.subTest(checked_at=checked_at):
                    result = portal_status.auth_preflight(path=path, now=checked_at)
                    self.assertFalse(result["has_user_action"])
                    self.assertNotIn(origin, {row["origin"] for row in result["verify_live"]})
                    self.assertNotIn(origin, {row["origin"] for row in result["ready"]})
                    [deferred] = result["deferred"]
                    self.assertEqual(deferred["origin"], origin)
                    self.assertEqual(deferred["cooldown_until_utc"], hit["cooldown_until_utc"])
                    self.assertIn("Security challenge", deferred["note"])
                    self.assertFalse(portal_status.evaluate_budget(origin, path=path, now=checked_at)["allowed"])

            result = portal_status.auth_preflight(path=path, now=until)
            self.assertFalse(result["has_user_action"])
            self.assertEqual(result["deferred"], [])
            [probe] = [row for row in result["verify_live"] if row["origin"] == origin]
            self.assertEqual(probe["status"], "turnstile_recheck")
            self.assertIn("one live check", probe["action"])


if __name__ == "__main__":
    unittest.main()
