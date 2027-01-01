from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout

from genealogy_harness import cli
from genealogy_harness.engine import collection_updates as cu


def _seed_synthetic_archive(root: Path) -> None:
    (root / "family").mkdir(parents=True, exist_ok=True)
    (root / "project").mkdir(parents=True, exist_ok=True)
    (root / "archive.config.json").write_text(
        json.dumps({"schema_version": 1, "archive": {"title": "Synthetic Archive", "default_root": "p0"}}),
        encoding="utf-8",
    )
    tree = {
        "schema_version": 2,
        "root": "p0",
        "people": [
            {"id": "p0", "name": "Living Owner", "living": True, "events": []},
            {
                "id": "pSomerset",
                "name": "Thomas Thatcher",
                "living": False,
                "events": [{"type": "baptism", "date": "1782", "place": "Sampleford, Somerset, England"}],
            },
            {
                "id": "pHampshireMA",
                "name": "Hannah Ireland",
                "living": False,
                "events": [{"type": "birth", "date": "1760", "place": "Amherst, Hampshire County, Massachusetts"}],
            },
            {
                "id": "pOntarioNY",
                "name": "Samuel Vance",
                "living": False,
                "events": [{"type": "residence", "date": "1835", "place": "Geneva, Ontario County, New York"}],
            },
            {
                "id": "pColonialVA",
                "name": "William Mercer",
                "living": False,
                "events": [{"type": "residence", "date": "1660", "place": "York County, Virginia"}],
            },
            {
                "id": "pWestVA",
                "name": "Clara Mercer",
                "living": False,
                "events": [{"type": "birth", "date": "1890", "place": "Tyler County, West Virginia"}],
            },
            {
                "id": "pPommern",
                "name": "Johann Brandt",
                "living": False,
                "events": [{"type": "residence", "date": "1852", "place": "Musterstadt, Pommern, Preußen"}],
            },
            {
                "id": "pDone",
                "name": "Closed Ancestor",
                "living": False,
                "events": [{"type": "birth", "date": "1820", "place": "Ontario, Canada"}],
            },
            {"id": "pFather", "name": "Father", "living": False, "events": []},
            {"id": "pMother", "name": "Mother", "living": False, "events": []},
        ],
        "relationships": [
            {"child": "pDone", "parent": "pFather", "type": "parent", "status": "verified"},
            {"child": "pDone", "parent": "pMother", "type": "parent", "status": "verified"},
        ],
    }
    (root / "family/tree.json").write_text(json.dumps(tree), encoding="utf-8")

    tasks = {
        "schema_version": 1,
        "tasks": [
            {
                "id": "TASK-001",
                "status": "waiting_access",
                "title": "Sweep Istria baptisms in FamilySearch Collection 9900101",
                "question": "Has FS collection 9900101 indexed 1740-1775 Croatia church books?",
            },
            {
                "id": "TASK-MARITIME",
                "status": "waiting_access",
                "title": "Check maritime levy roll from 1838",
                "question": "Does the 1838 maritime service roll name a birthplace?",
            },
            {
                "id": "TASK-DONE",
                "status": "done",
                "title": "Finished Alabama probate check",
                "question": "Alabama, Probate Records, 1809-1985",
            },
        ],
    }
    (root / "project/tasks.json").write_text(json.dumps(tasks), encoding="utf-8")

    ceilings = {
        "schema_version": 1,
        "entries": [
            {
                "person_id": "pSomerset",
                "state": "offline_wall",
                "reason": "Sampleford, Somerset, England parish registers 1760-1830 checked on FreeREG only.",
            },
            {
                "person_id": "pColonialVA",
                "state": "online_exhausted",
                "reason": "Colonial Virginia 1650-1670 records exhausted per Journal 1920 p. 44.",
            },
            {
                "person_id": "pMendozaPR",
                "state": "historical_floor",
                "reason": "Carlos Mendoza of Villa Ejemplo, Puerto Rico (1780).",
            },
        ],
    }
    (root / "project/frontier-ceilings.json").write_text(json.dumps(ceilings), encoding="utf-8")

    coverage = {
        "schema_version": 1,
        "entries": [
            {
                "id": "COV-1",
                "repository": "FamilySearch",
                "locality": "Istria, Croatia",
                "series": "Collection 9900101 baptisms",
                "years": "1740-1775",
                "status": "exhausted_negative",
                "scope": "Unindexed film sweep",
            }
        ],
    }
    (root / "project/search-coverage.json").write_text(json.dumps(coverage), encoding="utf-8")


class CollectionUpdatesTests(unittest.TestCase):
    def test_parse_html_and_wp_json_collections(self) -> None:
        html_body = (
            '<p><a href="https://www.familysearch.org/en/search/collection/9900101">'
            "Croatia, Church Books, 1516-1994</a></p>"
            '<p><a href="https://www.familysearch.org/en/search/collection/9900102">'
            "Germany, Prussia, Pomerania, Catholic and Lutheran Church Records, 1544-1966</a></p>"
            '<p><a href="https://familysearch.org/">FamilySearch</a></p>'
        )
        wp_payload = [
            {
                "id": 123,
                "date": "2026-12-31T08:46:28",
                "link": "https://example.org/fs-dec-2026/",
                "title": {"rendered": "FamilySearch New and Updated Collections &#8211; December 1-31, 2026"},
                "content": {"rendered": html_body},
            }
        ]
        parsed = cu.parse_json_collections(wp_payload)
        self.assertEqual(len(parsed), 2)
        croatia, pom = parsed[0], parsed[1]
        self.assertEqual(croatia.collection_id, "9900101")
        self.assertEqual(croatia.country, "croatia")
        self.assertEqual((croatia.year_start, croatia.year_end), (1516, 1994))
        self.assertEqual(croatia.source_post_date, "2026-12-31")
        self.assertEqual(pom.collection_id, "9900102")
        self.assertEqual(pom.country, "germany")
        self.assertEqual(pom.regions, ["prussia", "pomerania"])

    def test_exact_id_synonyms_and_false_positive_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _seed_synthetic_archive(root)
            targets = cu.load_archive_targets(root)

            colls = [
                cu.parse_collection_metadata("Croatia, Church Books, 1516-1994", collection_id="9900101"),
                cu.parse_collection_metadata("England, Somerset, Church Records, 1501-1999", collection_id="3000001"),
                cu.parse_collection_metadata("Germany, Prussia, Pomerania, Catholic and Lutheran Church Records, 1544-1966", collection_id="3000002"),
                # False-positive traps that MUST NOT match:
                cu.parse_collection_metadata("England, Hampshire, Parish Registers, 1538-1980", collection_id="3000003"),
                cu.parse_collection_metadata("Ireland, Civil Registration Indexes, 1845-1958", collection_id="3000004"),
                cu.parse_collection_metadata("Canada, Ontario, Marriages, 1800-1910", collection_id="3000005"),
                cu.parse_collection_metadata("Virginia, Vital Records, 1853-1934", collection_id="3000006"),
                cu.parse_collection_metadata("Alabama, Probate Records, 1809-1985", collection_id="3000007"),
                cu.parse_collection_metadata("France, Seine-Maritime, Civil Registration, 1793-1879", collection_id="3000008"),
                cu.parse_collection_metadata("Argentina, Mendoza, Censuses, 1778-1874", collection_id="3000009"),
            ]

            matches = cu.match_collections_to_archive(colls, targets)
            matched_ids = [m["collection"]["collection_id"] for m in matches]

            # Gold-standard exact ID match must rank first
            self.assertEqual(matched_ids[0], "9900101")
            self.assertTrue(matches[0]["exact_id_match"])

            # True geographic/synonym hits must match
            self.assertIn("3000001", matched_ids)  # Somerset England ceiling
            self.assertIn("3000002", matched_ids)  # Pommern -> Pomerania synonym

            # Every false-positive trap must be rejected cleanly
            self.assertNotIn("3000003", matched_ids)  # Hampshire County MA != Hampshire England
            self.assertNotIn("3000004", matched_ids)  # Surname "Ireland" != Ireland
            self.assertNotIn("3000005", matched_ids)  # Ontario County NY != Ontario Canada; pDone has 2 verified parents
            self.assertNotIn("3000006", matched_ids)  # 1660 VA outside 1853-1934 & West Virginia excluded
            self.assertNotIn("3000007", matched_ids)  # Done task excluded
            self.assertNotIn("3000008", matched_ids)  # Hyphenated Seine-Maritime must not match generic 'maritime'
            self.assertNotIn("3000009", matched_ids)  # Mendoza without Argentina must not match foreign surname/place

    def test_state_diff_and_cli_integration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _seed_synthetic_archive(root)
            feed_file = root / "feed.json"
            feed_file.write_text(
                json.dumps(
                    [
                        {
                            "title": "Croatia, Church Books, 1516-1994",
                            "collection_id": "9900101",
                            "source_post_date": "2026-12-31",
                        }
                    ]
                ),
                encoding="utf-8",
            )

            buf1 = io.StringIO()
            with redirect_stdout(buf1):
                rc1 = cu.main(["--archive", str(root), "--file", str(feed_file), "--save-state", "--json"])
            self.assertEqual(rc1, 0)
            out1 = json.loads(buf1.getvalue())
            self.assertEqual(out1["matched_collections"], 1)
            self.assertIsNotNone(out1["state_saved_to"])

            # Re-running with --since-last against same date yields 0 new collections
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cu.main(["--archive", str(root), "--file", str(feed_file), "--since-last", "--json"])
            self.assertEqual(rc2, 0)
            out2 = json.loads(buf2.getvalue())
            self.assertEqual(out2["total_collections_checked"], 0)
            self.assertEqual(out2["matched_collections"], 0)

            # Updating post date re-surfaces the collection
            feed_file.write_text(
                json.dumps(
                    [
                        {
                            "title": "Croatia, Church Books, 1516-1994",
                            "collection_id": "9900101",
                            "source_post_date": "2027-01-31",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                rc3 = cu.main(["--archive", str(root), "--file", str(feed_file), "--since-last", "--json"])
            self.assertEqual(rc3, 0)
            out3 = json.loads(buf3.getvalue())
            self.assertEqual(out3["matched_collections"], 1)

            # Top-level CLI dispatch `genealogy check-updates` works
            self.assertIn("check-updates", cli.ENGINE_COMMANDS)


if __name__ == "__main__":
    unittest.main()
