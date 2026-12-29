"""Comprehensive unit tests for upgrades inspired by sliday/genealogy-research.

Covers:
  1. `independence_group` copy-chain deduplication (epistemic, tree_audit, tree_patch, check_contribution)
  2. Forensic artifact integrity checks (private_evidence.inspect_artifact & batch duplicate_of)
  3. Deeper chronology, biological, corruption, privacy, & GEDCOM --baseline diff checks
  4. Stdlib multilingual HTR/OCR search engine (PAGE/ALTO XML, gaps, umlauts, Latin/Slavic, --known CSV)
  5. Film-map landmark anomaly audit, closed-frame avoidance, and persistent stop-points
  6. Scan-tools frame sequence audit (+ optional Pillow spread & evidence-crop with context)
  7. Blind A/B behavioral evals runner (`evals/compare.py` parsing, scoring, escalation, anti-bloat)
  8. Open-archives catalog additions (NYC vitals, Enslaved.org/Last Seen, Queensland, Ireland note)
"""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from genealogy_harness import pii_guard
from genealogy_harness.engine import (
    epistemic,
    export_gedcom,
    film_map,
    htr_search,
    open_archives,
    private_evidence,
    scan_tools,
    tree_audit,
)

try:
    from PIL import Image as _PILImage  # type: ignore[import-not-found]
    HAS_PILLOW = True
except ImportError:
    HAS_PILLOW = False


def _load_compare_module():
    spec = importlib.util.spec_from_file_location("harness_eval_compare", REPO_ROOT / "evals/compare.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestIndependenceGroup(unittest.TestCase):
    def test_copy_chain_collapses_mirrors_and_flags_verified_inflation(self) -> None:
        sources_by_id = {
            "S001": {
                "id": "S001",
                "title": "Civil birth scan 1879 act 28",
                "type": "civil register",
                "source_grade": "primary_original",
                "independence_group": "AP-TEST-1879-ACT28",
            },
            "S002": {
                "id": "S002",
                "title": "Online index mirroring 1879 act 28",
                "type": "published transcription / index",
                "source_grade": "primary_derivative",
                "independence_group": "ap-test-1879-act28",
            },
            "S003": {
                "id": "S003",
                "title": "1902 Marriage certificate",
                "type": "civil register",
                "source_grade": "primary_original",
                "independence_group": "AP-TEST-1902-MARR4",
            },
        }
        collapsed = epistemic.analyze_independence_groups(["S001", "S002"], sources_by_id)
        self.assertTrue(collapsed["collapsed_copies"])
        self.assertEqual(collapsed["distinct_chains"], 1)

        independent = epistemic.analyze_independence_groups(["S001", "S003"], sources_by_id)
        self.assertFalse(independent["collapsed_copies"])
        self.assertEqual(independent["distinct_chains"], 2)

        # normalize_epistemic warns on verified relationship backed only by collapsed copies
        _, _, _, warns = epistemic.normalize_epistemic(
            {"status": "verified", "note": "Birth act + mirror"},
            ["S001", "S002"],
            sources_by_id,
            kind="relationship",
        )
        self.assertTrue(any("collapse to 1 independent documentary chain" in w for w in warns))

    def test_tree_audit_detects_copy_chain_sha256_conflict_and_placeholder(self) -> None:
        sha = "a" * 64
        tree = {
            "schema_version": 2,
            "root": "pChild",
            "people": [
                {"id": "pChild", "name": "Clara Vance", "events": []},
                {"id": "pDad", "name": "Arthur Vance", "events": []},
            ],
            "relationships": [
                {
                    "type": "parent",
                    "parent": "pDad",
                    "child": "pChild",
                    "status": "verified",
                    "sources": ["S001", "S002"],
                    "note": "Mirrored record",
                }
            ],
        }
        sources_by_id = {
            "S001": {"id": "S001", "type": "civil register", "independence_group": "GRP-1", "sha256": sha},
            "S002": {"id": "S002", "type": "published transcription / index", "independence_group": "grp-1"},
            "S003": {"id": "S003", "type": "civil register", "independence_group": "GRP-2", "sha256": sha},
            "S004": {"id": "S004", "type": "census", "independence_group": "unknown"},
        }
        issues = tree_audit.audit_independence_groups(tree, sources_by_id)
        codes = {i.code for i in issues}
        self.assertIn("COPY_CHAIN_INFLATION", codes)
        self.assertIn("INDEPENDENCE_SHA256_CONFLICT", codes)
        self.assertIn("INDEPENDENCE_PLACEHOLDER", codes)


class TestChronologyCorruptionAndPrivacy(unittest.TestCase):
    def test_tree_audit_extended_chronology_and_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp) / "tree.json"
            spath = Path(tmp) / "sources.json"
            tree = {
                "schema_version": 2,
                "root": "kid1",
                "people": [
                    {
                        "id": "mom",
                        "name": "Marta Lindholm",
                        "sex": "F",
                        "events": [
                            {"type": "birth", "date": "1850-01-01", "status": "documented", "source": "S001"},
                            {"type": "death", "date": "1900-05-10", "status": "documented", "source": "S001", "note": "aged 70"},
                            {"type": "burial", "date": "1900-09-01", "status": "documented", "source": "S001"},
                            {"type": "probate", "date": "1899-01-01", "status": "documented", "source": "S001"},
                        ],
                    },
                    {
                        "id": "kid1",
                        "name": "Jоhn Vance",  # mixed Cyrillic 'о'
                        "events": [
                            {"type": "birth", "date": "1875-01-10", "status": "documented", "source": "S001"},
                            {"type": "residence", "date": "188O", "place": "MÃ¼nchen", "status": "documented", "source": "S001"},
                            {"type": "census", "date": "1990-01-01", "place": "#NAME?", "status": "documented", "source": "S001"},
                        ],
                    },
                    {
                        "id": "kid2",
                        "name": "Anna Vance",
                        "events": [
                            {"type": "birth", "date": "1875-04-15", "status": "documented", "source": "S001"},
                        ],
                    },
                    {
                        "id": "infantOk",
                        "name": "Leo Vance",
                        "events": [
                            {"type": "birth", "date": "1880-05-01", "status": "documented", "source": "S001"},
                            {"type": "death", "date": "1880-05-23", "status": "documented", "source": "S001", "note": "aged 22 days"},
                            {"type": "probate", "date": "1879-01-01", "status": "documented", "source": "S001", "note": "Named executor on brother's estate"},
                        ],
                    },
                ],
                "relationships": [
                    {"type": "parent", "parent": "mom", "child": "kid1", "status": "documented", "sources": ["S001"], "note": "birth"},
                    {"type": "parent", "parent": "mom", "child": "kid2", "status": "documented", "sources": ["S001"], "note": "birth"},
                    {"type": "spouse", "person1": "kid1", "person2": "kid2", "status": "candidate", "sources": ["S001"], "note": "test"},
                ],
            }
            sources = {"sources": [{"id": "S001", "title": "Test", "type": "civil register", "url": "https://example.org/1"}]}
            tpath.write_text(json.dumps(tree), encoding="utf-8")
            spath.write_text(json.dumps(sources), encoding="utf-8")

            report = tree_audit.audit_tree(tpath, sources_path=spath)
            warn_codes = {w["code"] for w in report["warnings"]}
            self.assertIn("SIBLING_SPACING_IMPLAUSIBLE", warn_codes)
            self.assertIn("PROBATE_BEFORE_DEATH", warn_codes)
            self.assertIn("LATE_BURIAL", warn_codes)
            self.assertIn("AGE_AT_DEATH_MISMATCH", warn_codes)
            self.assertIn("MIXED_SCRIPT_NAME", warn_codes)
            self.assertIn("MOJIBAKE_TEXT", warn_codes)
            self.assertIn("TYPO_YEAR", warn_codes)
            self.assertIn("SPREADSHEET_ERROR_VALUE", warn_codes)
            self.assertIn("EVENT_OVER_MAX_LIFESPAN", warn_codes)
            self.assertIn("CLOSE_KIN_SPOUSE", warn_codes)
            # Infant "aged 22 days" and third-party executor probate must NOT false-positive
            infant_warns = [w for w in report["warnings"] if "infantOk" in w["person_ids"]]
            self.assertEqual(infant_warns, [])

    def test_pii_guard_catches_url_auth_and_dna_kit(self) -> None:
        text = (
            "link: https://example.org/doc?access_" + "token=abc123456789xyz\n"
            "creds: https://alice" + ":secretpass@example.org/private\n"
            "kit: GEDmatch " + "kit " + "A" + "123456\n"
        )
        findings = pii_guard.scan_text("sample.md", text)
        rules = {f["rule"] for f in findings}
        self.assertIn("url_auth_query_param", rules)
        self.assertIn("url_embedded_credentials", rules)
        self.assertIn("dna_kit_identifier", rules)

    def test_gedcom_baseline_diff_and_privacy_warnings(self) -> None:
        old_ged = "\n".join([
            "0 HEAD",
            "1 GEDC",
            "2 VERS 5.5.1",
            "0 @I1@ INDI",
            "1 NAME Elena /Vance/",
            "1 SEX F",
            "1 BIRT",
            "2 DATE 14 MAY 1988",
            "2 PLAC Portland, Oregon",
            "2 SOUR @S1@",
            "1 NOTE Long biographical note that should not silently vanish during export.",
            "0 @S1@ SOUR",
            "1 TITL Civil Register",
            "1 REPO @R1@",
            "2 CALN BOX-42-FOLIO-9",
            "0 TRLR",
            "",
        ])
        new_ged = "\n".join([
            "0 HEAD",
            "1 GEDC",
            "2 VERS 5.5.1",
            "0 @I1@ INDI",
            "1 NAME Living",
            "1 SEX F",
            "1 NOTE Still mentions Elena ",
            "2 CONC Vance in a split line (1988- ) at /Us" + "ers/alice/private/",
            "0 @S1@ SOUR",
            "1 TITL Civil Register",
            "0 TRLR",
            "",
        ])
        ok, errs, counts = export_gedcom.validate_gedcom(new_ged)
        self.assertTrue(ok, errs)
        warns = counts["warnings"]
        self.assertTrue(any("local home-folder path" in w for w in warns))
        self.assertTrue(any("(YYYY- )" in w for w in warns))
        self.assertTrue(any("redacted record" in w for w in warns))

        diff = export_gedcom.diff_gedcom(old_ged, new_ged)
        self.assertEqual(diff["summary"]["redacted_name_leak_count"], 1)
        self.assertEqual(diff["redacted_name_leaks"][0]["token"], "Elena Vance")
        self.assertEqual(len(diff["lost_call_numbers"]), 1)


class TestForensicArtifacts(unittest.TestCase):
    def test_inspect_artifact_catches_truncated_pdf_zip_zeros_login_json_and_dups(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            ok_pdf = td / "good.pdf"
            ok_pdf.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
            dup_pdf = td / "good_copy.pdf"
            dup_pdf.write_bytes(ok_pdf.read_bytes())
            cut_pdf = td / "cut.pdf"
            cut_pdf.write_bytes(b"%PDF-1.4\n1 0 obj\n<<truncated")
            zeros = td / "zeros.jpg"
            zeros.write_bytes(b"\x00" * 512)
            login_jpg = td / "login.jpg"
            login_jpg.write_bytes(b"<!DOCTYPE html><html><body>Please sign in to view this scan</body></html>")
            s3_err = td / "expired.pdf"
            s3_err.write_bytes(b"<?xml version='1.0'?><Error><Code>AccessDenied</Code></Error>")
            json_err = td / "leads.json"
            json_err.write_bytes(b'{"error": "rate_limited", "status": 429}')
            cut_zip = td / "bad.zip"
            cut_zip.write_bytes(b"PK\x03\x04truncated_payload")
            ok_zip = td / "ok.zip"
            with zipfile.ZipFile(ok_zip, "w") as zf:
                zf.writestr("a.txt", "hello")
            cut_wav = td / "cut.wav"
            cut_wav.write_bytes(b"RIFF" + struct.pack("<I", 9999) + b"WAVEfmt ")

            self.assertTrue(private_evidence.inspect_artifact(ok_pdf)["ok"])
            self.assertTrue(private_evidence.inspect_artifact(ok_zip)["ok"])
            self.assertFalse(private_evidence.inspect_artifact(cut_pdf)["ok"])
            self.assertFalse(private_evidence.inspect_artifact(zeros)["ok"])
            res_login = private_evidence.inspect_artifact(login_jpg)
            self.assertFalse(res_login["ok"])
            self.assertIn("login", (res_login["error"] or "").lower())
            self.assertFalse(private_evidence.inspect_artifact(s3_err)["ok"])
            self.assertFalse(private_evidence.inspect_artifact(json_err)["ok"])
            self.assertFalse(private_evidence.inspect_artifact(cut_zip)["ok"])
            self.assertFalse(private_evidence.inspect_artifact(cut_wav)["ok"])

            batch = private_evidence.inspect_artifacts_batch([ok_pdf, dup_pdf])
            self.assertTrue(batch["ok"])
            self.assertEqual(batch["duplicate_count"], 1)
            self.assertEqual(batch["files"][1]["duplicate_of"], str(ok_pdf))


class TestHtrSearch(unittest.TestCase):
    def test_multilingual_gaps_wraps_xml_and_known_canary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            # 1. TXT with umlaut digram, Latin genitive, Polish fleeting vowel, inline gap, and line wrap
            (td / "p01.txt").write_text(
                "[1] Anno 1842 Petri Boehm filius Kow[illegible: 2 letters]ski\n"
                "[2] et Krawca de Nowa-\n"
                "[3] kowska\n",
                encoding="utf-8",
            )
            # 2. PAGE XML with pre-reform Cyrillic + Transkribus abbrev expansion
            (td / "p02.xml").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<PcGts><Page imageFilename="leaf_02.jpg"><TextRegion>'
                '<TextLine custom="abbrev {offset:0; length:4; expansion:Johannes;}">'
                '<TextEquiv><Unicode>Бѣлая Марія Ив.</Unicode></TextEquiv>'
                "</TextLine></TextRegion></Page></PcGts>",
                encoding="utf-8",
            )
            # 3. ALTO XML
            (td / "p03.xml").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<alto><Description><sourceImageInformation><fileName>folio_03.tif</fileName></sourceImageInformation></Description>'
                '<Layout><Page><PrintSpace><TextBlock><TextLine>'
                '<String CONTENT="Olai"/><String CONTENT="Lindholm"/>'
                "</TextLine></TextBlock></PrintSpace></Page></Layout></alto>",
                encoding="utf-8",
            )

            # Umlaut digram Böhm -> Boehm + Latin Petrus -> Petri + inline gap Kowalski
            r1 = htr_search.search_corpus([td], ["Böhm", "Petrus", "Kowalski"])
            self.assertEqual(r1["total_matches"], 1)
            self.assertTrue(r1["matches"][0]["file"].endswith("p01.txt"))

            # Polish fleeting vowel Krawiec -> Krawca + hyphen wrap Nowakowska
            r2 = htr_search.search_corpus([td], ["Krawiec", "Nowakowska"])
            self.assertEqual(r2["total_matches"], 1)

            # Pre-reform Cyrillic Белый -> Бѣлая + Марья -> Марія + Transkribus abbrev Johannes
            r3 = htr_search.search_corpus([td], ["Белый", "Марья", "Johannes"])
            self.assertEqual(r3["total_matches"], 1)
            self.assertEqual(r3["matches"][0]["source_image"], "leaf_02.jpg")

            # ALTO XML + Latin Olaus -> Olai
            r4 = htr_search.search_corpus([td], ["Olaus", "Lindholm"])
            self.assertEqual(r4["total_matches"], 1)
            self.assertEqual(r4["matches"][0]["source_image"], "folio_03.tif")

            # --known CSV recall canary
            known = td / "known.csv"
            with known.open("w", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["file", "term"])
                w.writerow(["p01.txt", "Böhm"])
                w.writerow(["p03.xml", "Olaus"])
            canary = htr_search.evaluate_known_canary([td], known)
            self.assertEqual(canary["recall"], 1.0)
            self.assertEqual(canary["missed"], 0)


class TestFilmMapAndScanTools(unittest.TestCase):
    def test_film_map_anomalies_skip_frames_and_stop_point(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "film-maps.json"
            entry = {
                "id": "film-1",
                "repository": "Archion",
                "locality": "Musterstadt",
                "series": "Taufen 1820-1840",
                "access": "unlocked",
                "total_images": 100,
                "landmarks": [
                    {"range": "10", "label": "1820"},
                    {"range": "30", "label": "1830"},
                    {"range": "50", "label": "1825"},  # backward!
                    {"range": "80", "label": "1890"},  # outside span!
                ],
            }
            film_map.upsert_film(entry, path=fp)
            warns = film_map.audit_film_landmarks(entry)
            codes = {w["code"] for w in warns}
            self.assertIn("BACKWARD_YEAR_LANDMARK", codes)
            self.assertIn("YEAR_OUTSIDE_SERIES_SPAN", codes)

            # Closed-frame avoidance in interpolate_frame
            anchors = [(10, 1820.0, "1820"), (30, 1830.0, "1830")]
            est = film_map.interpolate_frame(anchors, 1825.0, total_images=100, skip_frames={20, 21})
            assert est is not None
            self.assertEqual(est["adjusted_from"], 20)
            self.assertEqual(est["estimated_frame"], 19)

            # CLI set-stop persists stop_point
            rc = film_map.main(["set-stop", "--id", "film-1", "--stop-after", "40", "--then", "Write archive", "--path", str(fp)])
            self.assertEqual(rc, 0)
            loaded = film_map.load_maps(fp)["films"][0]
            self.assertEqual(loaded["stop_point"], {"stop_after": 40, "then": "Write archive"})

    def test_scan_tools_audit_frames_and_optional_pillow_spread_crop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            # Minimal valid 1x1 PNG bytes
            png_bytes = (
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
                b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
            )
            (td / "frame_001.png").write_bytes(png_bytes)
            (td / "frame_001 (1).png").write_bytes(png_bytes)  # duplicate suffix
            (td / "frame_003.png").write_bytes(png_bytes)      # frame 2 missing
            (td / "frame_004.png").write_bytes(b"<html><body>Please sign in</body></html>")
            (td / "FS_0045678912.png").write_bytes(png_bytes)  # long FS ID ignored

            res = scan_tools.audit_scan_folder(td)
            self.assertEqual(res["missing_ranges"], [[2, 2]])
            self.assertIn("1", res["duplicate_frames"])
            self.assertIn("FS_0045678912.png", res["unnumbered_files"])
            self.assertEqual(len(res["corrupt_files"]), 1)

            if HAS_PILLOW:
                left = td / "left.png"
                right = td / "right.png"
                _PILImage.new("RGB", (200, 300), (240, 235, 220)).save(left)
                _PILImage.new("RGB", (200, 300), (225, 235, 240)).save(right)
                spread_out = td / "spread.jpg"
                sp = scan_tools.build_facing_spread(left, right, spread_out, y_band=(0.2, 0.8))
                self.assertTrue(spread_out.is_file())
                self.assertGreater(sp["width"], 400)

                crop_dir = td / "crops"
                cp = scan_tools.crop_evidence_with_context(
                    left, (0.1, 0.2, 0.8, 0.6), crop_dir, label="Baptism 1842", locator="f.12v"
                )
                self.assertTrue(Path(cp["crop_file"]).is_file())
                self.assertTrue(Path(cp["context_file"]).is_file())
                self.assertEqual(len(cp["source_sha256"]), 64)
                with self.assertRaises(ValueError):
                    scan_tools.crop_evidence_with_context(left, (0.1, 0.2, 1.5, 0.6), crop_dir)


class TestBehavioralEvalsAndOpenArchives(unittest.TestCase):
    def test_evals_suite_parses_and_mock_ab_escalation_works(self) -> None:
        cmp_mod = _load_compare_module()
        scenarios = cmp_mod.load_scenarios(REPO_ROOT / "evals")
        self.assertGreaterEqual(len(scenarios), 12)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            old_dir, new_dir = td / "old", td / "new"
            (old_dir / "docs").mkdir(parents=True)
            (new_dir / "docs").mkdir(parents=True)
            (old_dir / "docs/a.md").write_text("old", encoding="utf-8")
            (new_dir / "docs/a.md").write_text("new", encoding="utf-8")
            (new_dir / "docs/unopened.md").write_text("unopened", encoding="utf-8")

            def fake_answer(prompt: str, cwd: Path) -> dict:
                is_new = cwd.name == "new"
                return {"text": "GOOD" if is_new else "BAD", "files": ["docs/a.md"]}

            def fake_judge(sc, ans: str) -> list[dict]:
                good = ans == "GOOD"
                return [
                    {"number": i, "happened": (exp if good else not exp), "reason": "mock"}
                    for i, (exp, _) in enumerate(sc.checks, 1)
                ]

            runner = cmp_mod.EvalRunner(td / "cache", answer_fn=fake_answer, judge_fn=fake_judge)
            rep = cmp_mod.compare_versions(
                scenarios[:2], runner, old_dir, "oldhash", new_dir, "newhash", stage_sizes=(1, 3)
            )
            self.assertEqual(rep["overall"], "better")
            self.assertEqual(rep["better"], 2)
            self.assertEqual(rep["scenarios"][0]["trials"], 3)
            self.assertIn("docs/unopened.md", rep["untested_docs"])
            self.assertNotIn("docs/a.md", rep["untested_docs"])

            # Anti-bloat --try-rule stops at 2/2 when current version already passes
            bloat = cmp_mod.try_rule_bloat_check(scenarios[0], runner, new_dir, "newhash")
            self.assertEqual(bloat["result"], "ALREADY_PASSES")
            self.assertEqual(bloat["total_trials"], 2)

    def test_open_archives_new_adapters_discoverable(self) -> None:
        ids = {a.id for a in open_archives.OPEN_ARCHIVES}
        self.assertIn("nyc-historical-vital-records", ids)
        self.assertIn("enslaved-and-last-seen-open", ids)
        self.assertIn("queensland-open-archives", ids)
        nyc_hits = open_archives.lookup_archives("manhattan")
        self.assertTrue(any(a["id"] == "nyc-historical-vital-records" for a in nyc_hits["open_archives"]))


if __name__ == "__main__":
    unittest.main()
