"""Parity & regression tests for fast normalization, corpus matching, and OCC head loading."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unicodedata
import unittest

from genealogy_harness.engine import blackboard, check_contribution, integrity, tree_audit


def _ref_strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


class TestFastNormalizationParity(unittest.TestCase):
    def test_strip_accents_and_normalize_token_match_reference(self) -> None:
        samples = [
            "",
            "Plain ASCII 123",
            "Müller-Schönherr, Musterstadt",
            "María Álvarez (Ejemplo, P.R.)",
            "San Giovanni di Esempio — Provincia Esempio",
            "Beispielhausen / Tal\t\n  1680-1720",
            "Straße & Weiß",
            "e\u0301cole",
            "Łódź / Gdańsk / Wrocław",
        ]
        for s in samples:
            self.assertEqual(tree_audit.strip_accents(s), _ref_strip_accents(s), f"mismatch for {s!r}")
            # Reference normalize_token
            import re

            ref_norm = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", _ref_strip_accents(s).lower())).strip()
            self.assertEqual(tree_audit.normalize_token(s), ref_norm, f"norm mismatch for {s!r}")

    def test_fold_token_parity(self) -> None:
        self.assertEqual(blackboard._fold_token("Strauß"), blackboard._fold_token("Strauss"))
        self.assertEqual(blackboard._fold_token("Müller"), blackboard._fold_token("Muller"))
        self.assertEqual(blackboard._fold_token("GROẞ"), blackboard._fold_token("Gross"))
        self.assertEqual(blackboard._fold_token(""), "")


class TestCorpusMatcherAndUnintegratedRuns(unittest.TestCase):
    def test_corpus_matcher_exact_and_substring_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "project/branches").mkdir(parents=True)
            (root / "project/branches/demo.md").write_text(
                "Cited exact: research/contributions/2026-12-28-alpha-run/report.md\n"
                "Longer token: prefix-subrun123-suffix.json\n"
                "Special chars: folder with spaces/report.md\n",
                encoding="utf-8",
            )
            in_corpus = check_contribution._build_corpus_matcher(root)
            self.assertTrue(in_corpus("2026-12-28-alpha-run"))
            self.assertTrue(in_corpus("subrun123"))
            self.assertTrue(in_corpus("prefix-subrun123"))
            self.assertTrue(in_corpus("folder with spaces"))
            self.assertFalse(in_corpus("2026-12-28-never-cited-run"))
            self.assertFalse(in_corpus("missing with spaces"))

    def test_find_unintegrated_runs_handles_all_states(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "project/branches").mkdir(parents=True)
            contrib = root / "research/contributions"
            contrib.mkdir(parents=True)

            # 1. Cited report-only run -> ignored
            (contrib / "cited-report-run").mkdir()
            (contrib / "cited-report-run/report.md").write_text("Done.\n", encoding="utf-8")
            (root / "project/branches/main.md").write_text(
                "See cited-report-run and cited-delta-no-receipt.\n", encoding="utf-8"
            )

            # 2. Report-only run with .integrated.json -> ignored
            (contrib / "integrated-report-run").mkdir()
            (contrib / "integrated-report-run/report.md").write_text("Done.\n", encoding="utf-8")
            (contrib / "integrated-report-run/.integrated.json").write_text("{}", encoding="utf-8")

            # 3. Superseded run -> ignored
            (contrib / "superseded-run").mkdir()
            (contrib / "superseded-run/.superseded.json").write_text("{}", encoding="utf-8")
            (contrib / "superseded-run/proposed-delta.json").write_text("{}", encoding="utf-8")

            # 4. Matched delta receipt -> ignored
            delta = {"add_coverage": []}
            (contrib / "matched-delta-run").mkdir()
            (contrib / "matched-delta-run/proposed-delta.json").write_text(json.dumps(delta), encoding="utf-8")
            (contrib / "matched-delta-run/.integrated.json").write_text(
                json.dumps({
                    "patch_file": "proposed-delta.json",
                    "proposal_sha256": integrity.digest(delta),
                    "operation_counts": integrity.counts(delta),
                }),
                encoding="utf-8",
            )

            # 5. Cited delta without receipt -> held
            (contrib / "cited-delta-no-receipt").mkdir()
            (contrib / "cited-delta-no-receipt/proposed-delta.json").write_text(json.dumps(delta), encoding="utf-8")

            # 6. Actionable uncited delta -> unintegrated with hold=None
            (contrib / "fresh-pending-run").mkdir()
            (contrib / "fresh-pending-run/report.md").write_text("Report body.\n", encoding="utf-8")
            (contrib / "fresh-pending-run/proposed-delta.json").write_text(json.dumps(delta), encoding="utf-8")

            runs = check_contribution.find_unintegrated_runs(root, include_merged_phantoms=True)
            by_id = {r["run_id"]: r for r in runs}
            self.assertEqual(set(by_id.keys()), {"cited-delta-no-receipt", "fresh-pending-run"})
            self.assertEqual(by_id["cited-delta-no-receipt"]["hold"], "referenced without a matching receipt")
            self.assertIsNone(by_id["fresh-pending-run"]["hold"])
            self.assertTrue(by_id["fresh-pending-run"]["has_report"])


if __name__ == "__main__":
    unittest.main()
