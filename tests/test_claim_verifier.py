"""Tests for claim_verifier: dependency splitting, neutral packets, queue routing and recall canaries.

Every name, place and record number here is invented.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from genealogy_harness.engine import claim_verifier as cv
from genealogy_harness.engine import integrity


def edge(parent: str, child: str, *sources: str, note: str = "Named in the entry.") -> dict:
    return {"type": "parent", "parent": parent, "child": child, "status": "documented",
            "sources": list(sources), "note": note}


def person(pid: str, place: str, source: str) -> dict:
    return {"id": pid, "name": pid.title(), "sex": "M",
            "events": [{"type": "birth", "date": "1701-02-03", "place": place, "source": source,
                        "status": "documented"}]}


SOURCES = [
    {"id": "S1", "title": "Baptism of Ansel Quillfeather", "type": "parish register", "path": "documents/a_ansel.jpg"},
    {"id": "S2", "title": "Burial", "type": "parish register", "path": "documents/b.png"},
    {"id": "S3", "title": "Marriage", "type": "parish register", "path": "documents/c.tif"},
    {"id": "S4", "title": "Printed town history", "type": "published transcription", "path": "documents/town.md"},
    {"id": "S5", "title": "Archion 999001 Taufen", "type": "parish register", "repository": "Archion",
     "path": "documents/e.jpg"},
]


def base_delta() -> dict:
    """Two families in Oakmere, one in Fernwick, no shared records between them."""
    return {
        "author": "claude",
        "add_people": [person("ansel", "Oakmere, Nowhere", "S1"), person("bram", "Oakmere", "S2"),
                       person("corin", "Fernwick (Upper), Nowhere", "S3")],
        "add_relationships": [edge("ansel", "old1", "S1", "S2"), edge("bram", "old2", "S2"),
                              edge("corin", "old3", "S3")],
    }


class ArchiveCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.contribs = self.root / "research/contributions"
        self.contribs.mkdir(parents=True)
        (self.root / "archive.config.json").write_text("{}")
        self.write_family([], SOURCES)

    def write_family(self, people: list, sources: list) -> None:
        (self.root / "family").mkdir(exist_ok=True)
        (self.root / "family/tree.json").write_text(json.dumps({"people": people, "relationships": []}))
        (self.root / "family/sources.json").write_text(json.dumps({"sources": sources}))

    def stage(self, run_id: str, delta: dict, report: str = "# Report\n") -> Path:
        d = self.contribs / run_id
        d.mkdir(exist_ok=True)
        (d / "proposed-delta.json").write_text(json.dumps(delta))
        (d / "report.md").write_text(report)
        return d

    def review(self, directory: Path, reviewer: str, disposition: str = "verified", sha: str | None = None) -> None:
        delta = json.loads((directory / "proposed-delta.json").read_text())
        (directory / "second-reading.md").write_text(
            f"Reviewer: {reviewer}\nProposal SHA256: {sha or integrity.digest(delta)}\n"
            f"Evidence locator: page 4\nLiteral reading: Ansel, son of Bram\nIntegration disposition: {disposition}\n")


class SplitTests(unittest.TestCase):
    def split(self, delta: dict, **kw) -> list[cv.Cluster]:
        return cv.split_delta(delta, sources={s["id"]: s for s in SOURCES}, **kw)

    def test_partition_is_complete_and_grouped_by_locality(self) -> None:
        delta = base_delta()
        clusters = self.split(delta)
        self.assertEqual([c.locality for c in clusters], ["fernwick", "oakmere"])
        total: Counter = Counter()
        for c in clusters:
            total.update(integrity.mutations(c.delta))
        self.assertEqual(total, integrity.mutations(delta))

    def test_multi_unit_edge_stays_whole_and_caps_limit_packing(self) -> None:
        clusters = self.split(base_delta(), max_edges=1)
        self.assertEqual(len(clusters), 3)
        ansel = next(c for c in clusters if c.delta["add_people"][0]["id"] == "ansel")
        self.assertEqual(ansel.delta["add_relationships"][0]["sources"], ["S1", "S2"])
        self.assertEqual(ansel.scans, 2)

    def test_connected_component_over_cap_is_flagged_not_cut(self) -> None:
        delta = {"add_people": [person("ansel", "Oakmere", "S1")],
                 "add_relationships": [edge("ansel", f"kid{i}", "S1") for i in range(4)]}
        clusters = self.split(delta, max_edges=2)
        self.assertEqual(len(clusters), 1)
        self.assertTrue(clusters[0].oversized)

    def test_new_source_alias_binds_its_users(self) -> None:
        delta = {"add_sources": [{"id": "auto", "alias": "NEW", "title": "t", "type": "census", "path": "x.pdf"}],
                 "add_relationships": [edge("p1", "k1", "NEW"), edge("p2", "k2", "@NEW"), edge("p3", "k3", "S4")]}
        sizes = sorted(c.edges for c in self.split(delta, max_edges=1))
        self.assertEqual(sizes, [1, 2])

    def test_co_parents_and_corrections_stay_together(self) -> None:
        delta = {"add_relationships": [edge("pa", "kid", "S1"), edge("ma", "kid", "S1"), edge("new", "kid2", "S2"),
                                       edge("other", "kid3", "S3")],
                 "remove_relationships": [{"type": "parent", "parent": "wrong", "child": "kid2"}]}
        self.assertEqual(sorted(c.edges for c in self.split(delta, max_edges=1)), [1, 2, 2])

    def test_ceiling_is_bound_to_its_coverage(self) -> None:
        coverage = {"id": "COV-1", "locality": "Oakmere", "status": "exhausted_negative"}
        delta = {"add_coverage": [coverage, {**coverage, "id": "COV-2", "locality": "Fernwick"}],
                 "add_ceilings": [{"person_id": "old1", "state": "offline_wall", "coverage_ids": ["COV-1"]}]}
        held = next(c for c in self.split(delta) if "add_ceilings" in c.delta)
        self.assertEqual([r["id"] for r in held.delta["add_coverage"]], ["COV-1"])

    def test_digest_ignores_order_and_metadata(self) -> None:
        delta = base_delta()
        shuffled = {**copy.deepcopy(delta), "author": "someone", "description": "x"}
        for key in ("add_people", "add_relationships"):
            shuffled[key].reverse()
        self.assertEqual([c.claim_digest for c in self.split(delta)], [c.claim_digest for c in self.split(shuffled)])

    def test_digest_covers_evidence_path(self) -> None:
        moved = {s["id"]: {**s, "path": "documents/other.jpg"} for s in SOURCES}
        self.assertNotEqual(self.split(base_delta())[0].claim_digest,
                            cv.split_delta(base_delta(), sources=moved)[0].claim_digest)

    def test_correction_changes_only_its_own_cluster(self) -> None:
        before = self.split(base_delta(), max_edges=1)
        fixed = base_delta()
        fixed["add_relationships"][0]["note"] = "Corrected reading."
        after = self.split(fixed, max_edges=1)
        self.assertEqual(len({c.claim_digest for c in before} & {c.claim_digest for c in after}), 2)

    def test_prior_clusters_survive_removal_that_would_repack(self) -> None:
        delta = {"add_relationships": [edge(f"p{i}", f"k{i}", "S4") for i in range(6)]}
        before = self.split(delta, max_edges=2)
        first = next(c for c in before if c.delta["add_relationships"][0]["parent"] == "p0")
        fixed = {"add_relationships": delta["add_relationships"][1:]}
        siblings = {c.claim_digest for c in before} - {first.claim_digest}
        after = self.split(fixed, max_edges=2, prior_clusters=[c.atom_digests for c in before])
        self.assertLessEqual(siblings, {c.claim_digest for c in after})

    def test_invalid_input_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.split({"add_events": []})
        with self.assertRaises(ValueError):
            self.split(base_delta(), max_edges=0)


class EmitTests(ArchiveCase):
    def test_dry_run_writes_nothing(self) -> None:
        self.stage("run-a", base_delta())
        plan = cv.split_contribution(self.root, "run-a")
        self.assertEqual(len(plan["clusters"]), 2)
        self.assertEqual([p.name for p in self.contribs.iterdir()], ["run-a"])

    def test_emit_leaves_source_unchanged_and_is_repeatable(self) -> None:
        src = self.stage("run-a", base_delta())
        before = {p.name: p.read_bytes() for p in src.iterdir()}
        first = cv.split_contribution(self.root, "run-a", emit=True)
        self.assertEqual(before, {p.name: p.read_bytes() for p in src.iterdir()})
        self.assertEqual(len(first["emitted"]), 2)
        child = self.contribs / first["emitted"][0]
        self.assertEqual({p.name for p in child.iterdir()},
                         {"proposed-delta.json", "report.md", cv.PACKET_NAME, cv.KEY_NAME, cv.SPLIT_MANIFEST})
        delta = json.loads((child / "proposed-delta.json").read_text())
        integrity.validate_shape(delta)
        self.assertEqual(delta["author"], "claude")
        packet = json.loads((child / cv.PACKET_NAME).read_text())
        self.assertEqual(packet["proposal_sha256"], integrity.digest(delta))
        link = json.loads((child / cv.SPLIT_MANIFEST).read_text())
        self.assertEqual(link["parent_proposal_sha256"], integrity.digest(base_delta()))
        self.assertEqual(cv.split_contribution(self.root, "run-a", emit=True)["emitted"], [])

    def test_fixing_one_edge_keeps_the_sibling_review(self) -> None:
        self.stage("run-a", base_delta())
        plan = cv.split_contribution(self.root, "run-a", emit=True)
        names = {c["locality"]: c["child_run_id"] for c in plan["clusters"]}
        sibling = self.contribs / names["oakmere"]
        self.review(sibling, "codex")
        fixed = base_delta()
        fixed["add_relationships"][2]["note"] = "Corrected."
        self.stage("run-a", fixed)
        again = cv.split_contribution(self.root, "run-a", emit=True)
        self.assertEqual(again["stale_children"], [names["fernwick"]])
        self.assertEqual(len(again["emitted"]), 1)
        self.assertEqual(integrity.require_review(
            json.loads((sibling / "proposed-delta.json").read_text()), sibling), "codex")

    def test_report_review_trigger_reaches_every_child(self) -> None:
        delta = base_delta()
        for row in delta["add_relationships"]:
            row["status"] = "candidate"
        self.stage("run-a", delta, "Second reading required before use.\n")
        plan = cv.split_contribution(self.root, "run-a", emit=True)
        for name in plan["emitted"]:
            self.assertTrue(json.loads((self.contribs / name / "proposed-delta.json").read_text())["requires_review"])

    def test_emit_refuses_integrated_or_single_cluster(self) -> None:
        d = self.stage("run-a", base_delta())
        (d / ".integrated.json").write_text("{}")
        self.stage("run-b", {"add_relationships": [edge("p", "k", "S1")]})
        for run in ("run-a", "run-b"):
            with self.assertRaises(ValueError):
                cv.split_contribution(self.root, run, emit=True)


class PacketAndQueueTests(ArchiveCase):
    def test_packet_hides_author_conclusions(self) -> None:
        self.stage("run-ansel", base_delta())
        packet, key = cv.build_packet(self.root, "run-ansel")
        text = json.dumps(packet).lower()
        for leak in ("ansel", "bram", "quillfeather", "documented", "named in the entry", "oakmere", ".jpg"):
            self.assertNotIn(leak, text)
        self.assertIn("documents/a_ansel.jpg", key["locators"].values())
        self.assertEqual({e["label"] for e in packet["evidence"]}, set(key["locators"]))

    def test_routes_never_return_the_author(self) -> None:
        for modality in cv.VERIFIER_ROUTES:
            for author in ("claude", "codex", "gemini"):
                self.assertNotEqual(cv.route_verifier(modality, {author}).split(":")[0], author)
        self.assertEqual(cv.route_verifier("visual", set()), "claude:opus")
        self.assertEqual(cv.route_verifier("text", set()), "codex:gpt-6.2-sol")
        self.assertEqual(cv.route_verifier("text", {"claude", "codex", "gemini"}), "human:unassigned")

    def test_lane_tokens_identify_unsigned_authors(self) -> None:
        self.assertEqual(cv.author_providers({}, "wave-7-cl-2-somebody"), {"claude"})
        self.assertEqual(cv.author_providers({}, "wave-7-cx-2-somebody"), {"codex"})
        self.assertEqual(cv.author_providers({}, "wave-7-clover"), set())

    def test_queue_counts_states_and_routes(self) -> None:
        text_delta = {"author": "gemini", "add_relationships": [edge("p", "k", "S4")]}
        self.stage("visual-new", base_delta())
        self.stage("text-new", text_delta)
        self.review(self.stage("ok", text_delta), "codex")
        self.review(self.stage("declined", text_delta), "codex", "qualified")
        self.review(self.stage("old-revision", text_delta), "codex", "qualified", sha="0" * 64)
        self.review(self.stage("wave-cl-1-self", {**text_delta, "author": ""}), "Claude Opus")
        (self.stage("held", text_delta) / "HOLD.md").write_text("hold")
        self.stage("leads", {"add_leads": [{"title": "t"}]})
        self.stage("legacy", {"unknown_key": 1})
        (self.stage("done", base_delta()) / ".integrated.json").write_text("{}")
        (self.stage("retired", base_delta()) / ".superseded.json").write_text("{}")

        queue = cv.build_verification_queue(self.root)
        self.assertEqual(queue["summary"], {"pending": 4, "visual": 1, "text": 3, "verified": 1, "quarantined": 2,
                                            "invalid": 1, "not_required": 1, "split_parents": 0})
        items = {i["run_id"]: i for i in queue["items"]}
        self.assertEqual(items["visual-new"]["route"], "codex:gpt-6.1-terra")
        self.assertEqual(items["text-new"]["route"], "codex:gpt-6.2-sol")
        self.assertTrue(
            "different model provider" in items["wave-cl-1-self"]["reason"]
            or "authoring provider" in items["wave-cl-1-self"]["reason"]
        )
        self.assertTrue({"done", "retired", "leads"}.isdisjoint(items))

    def test_split_children_replace_an_unchanged_parent(self) -> None:
        self.stage("run-a", base_delta())
        cv.split_contribution(self.root, "run-a", emit=True)
        summary = cv.build_verification_queue(self.root)["summary"]
        self.assertEqual((summary["pending"], summary["split_parents"]), (2, 1))

    def test_empty_archive(self) -> None:
        self.contribs.rmdir()
        self.assertEqual(cv.build_verification_queue(self.root)["items"], [])


class CanaryTests(ArchiveCase):
    def setUp(self) -> None:
        super().setUp()

        def entry(pid: str, name: str, date: str, source: str = "S5", status: str = "documented", **extra) -> dict:
            return {"id": pid, "name": name, **extra, "events": [
                {"type": "baptism", "date": date, "place": "Oakmere, Nowhere", "source": source, "status": status}]}

        self.write_family([
            entry("a", "Johann Ansel Quillfeather", "1705-03-04"),
            entry("b", "Greta Müllerby", "1708-06-07"),
            entry("c", "Outside Range", "1790-01-01"),
            entry("d", "Vague Dateman", "about 1706"),
            entry("e", "Shaky Claimson", "1706-01-01", status="candidate"),
            entry("f", "Other Volume", "1706-01-01", source="S1"),
            entry("g", "Living Relative", "1706-05-05", living=True),
        ], SOURCES)

    def seed(self, **kw) -> dict:
        return cv.seed_canaries(self.root, **{"volume": "ARCHION-999001", "year_start": 1700, "year_end": 1710,
                                              "count": 3, **kw})

    def test_seed_uses_only_documented_entries_in_the_volume(self) -> None:
        seed = self.seed()
        self.assertEqual({c["person_id"] for c in seed["controls"]}, {"a", "b"})
        self.assertEqual(seed, self.seed())
        self.assertEqual({c["person_id"] for c in self.seed(volume="999001")["controls"]}, {"a", "b"})

    def test_seed_by_locality(self) -> None:
        seed = self.seed(volume="", locality="oakmere")
        self.assertEqual(seed["match"], "locality")
        self.assertEqual({c["person_id"] for c in seed["controls"]}, {"a", "b", "f"})

    def test_check_transcript_and_cards(self) -> None:
        transcript = "Anno 1705\nd. 4 Mart. Johan Ansel, Vater Hans Quillfeder\nAnno 1708\nGreta, T. des Muellerby\n"
        self.assertTrue(cv.check_canaries(self.seed(), [transcript])["ok"])
        cards = {"page": 3, "entries": [{"date": "1705-03-04", "name": "Ansel Quillfeather"},
                                        {"date": "1708-06-07", "name": "Greta Mullerby"}]}
        self.assertEqual(cv.check_canaries(self.seed(), [cards])["recall"], 1.0)

    def test_miss_wrong_year_and_scattered_names_fail(self) -> None:
        for text in ("1705 Ansel Quillfeather", "1706 Ansel Quillfeather\n1709 Greta Mullerby",
                     "1705 Ansel Smith\n1705 Hans Quillfeather\n1708 Greta Mullerby"):
            result = cv.check_canaries(self.seed(), [text])
            self.assertFalse(result["ok"], text)

    def test_no_controls_is_not_a_pass(self) -> None:
        seed = self.seed(year_start=1500, year_end=1510)
        self.assertEqual(seed["status"], "no_known_entries")
        result = cv.check_canaries(seed, ["1505 anything"])
        self.assertEqual((result["ok"], result["status"]), (False, "uncontrolled"))

    def test_threshold_defaults_and_bounds(self) -> None:
        self.assertEqual([cv.default_recall_threshold(n) for n in (1, 2, 3)], [1.0, 1.0, 0.95])
        self.assertTrue(cv.check_canaries(self.seed(), ["1708 Greta Mullerby"], threshold=0.5)["ok"])
        with self.assertRaises(ValueError):
            cv.check_canaries(self.seed(), [""], threshold=0)

    def test_cli_round_trip(self) -> None:
        def run(*argv: str) -> int:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return cv.main(["--root", str(self.root), *argv])

        seed, good, bad = (self.root / n for n in ("seed.json", "good.txt", "bad.txt"))
        good.write_text("1705 Ansel Quillfeather\n1708 Greta Mullerby\n")
        bad.write_text("1705 nobody\n")
        self.assertEqual(run("canary-seed", "--volume", "999001", "--years", "1700-1710", "--out", str(seed)), 0)
        self.assertEqual(run("canary-check", "--seed-file", str(seed), str(good)), 0)
        self.assertEqual(run("canary-check", "--seed-file", str(seed), str(bad)), 1)
        self.assertEqual(run("queue", "--json"), 0)
        self.assertEqual(run("split", "missing-run"), 2)


if __name__ == "__main__":
    unittest.main()
