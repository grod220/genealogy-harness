"""Offline behavior of the town index and scheduler-facing API."""

from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from genealogy_harness.engine import town_indexer as ledger


MA_TEXT = """BIRTHS
[Page 17]
SMITH
John, s. of Samuel and Mary, Jan. 1, 1720.
Abigail, d. of Samuel and Mary, 3 Feb. 1723.
MARRIAGES
p. 31
SMITH, John, and Sarah Jones, June 9, 1745.
DEATHS
42
SMITH, John, husb. of Sarah, Dec. 5, 1786.
"""


class TownIndexerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = self.root / ledger.DEFAULT_DB
        self.conn = ledger.connect(self.db)
        self.addCleanup(self.conn.close)

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def write_json(self, relative, data):
        return self.write(relative, json.dumps(data))

    def test_schema_wal_and_fts_tracks_event_changes(self):
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(self.conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(ledger.stats(self.conn), {
            "volumes": 0, "events": 0, "scan_index": 0, "indexed": 0, "unindexed": 0,
            "vision_ocr": 0, "transcribed": 0, "field_readings": 0,
        })
        book = self.write("vr.txt", "BIRTHS\nSMITH, John, s. of Samuel and Mary, Jan. 1, 1720.")
        self.assertEqual(ledger.parse_vr_text(self.conn, book, town="Concord, MA", volume_id="concord"), 1)
        find = "SELECT given_name FROM events_fts WHERE events_fts MATCH ?"
        with closing(ledger.connect(self.db)) as reader:
            self.assertEqual(reader.execute(find, ("surname:smith",)).fetchone()[0], "John")
            with self.conn:
                self.conn.execute("UPDATE events SET given_name='Jonathan'")
            self.assertEqual(reader.execute(find, ("given_name:jonathan",)).fetchone()[0], "Jonathan")
            self.assertIsNone(reader.execute(find, ("given_name:john",)).fetchone())
            with self.conn:
                self.conn.execute("DELETE FROM events")
            self.assertIsNone(reader.execute(find, ("surname:smith",)).fetchone())

    def test_ma_records_parentage_spouse_pages_and_dates(self):
        book = self.write("vr.txt", MA_TEXT)
        self.assertEqual(ledger.parse_vr_text(self.conn, book, town="Concord, MA", volume_id="concord"), 4)
        self.assertEqual(ledger.parse_vr_text(self.conn, book, town="Concord, MA", volume_id="concord"), 0)
        rows = self.conn.execute(
            "SELECT event_type, surname, given_name, father, mother, spouse, date_raw, page_ref "
            "FROM events ORDER BY year"
        ).fetchall()
        self.assertEqual([tuple(row) for row in rows], [
            ("birth", "SMITH", "John", "Samuel", "Mary", "", "Jan. 1, 1720.", "17"),
            ("birth", "SMITH", "Abigail", "Samuel", "Mary", "", "3 Feb. 1723.", "17"),
            ("marriage", "SMITH", "John", "", "", "Sarah Jones", "June 9, 1745.", "31"),
            ("death", "SMITH", "John", "", "", "Sarah", "Dec. 5, 1786.", "42"),
        ])
        self.assertEqual(tuple(self.conn.execute(
            "SELECT entry_count, year_start, year_end FROM volumes"
        ).fetchone()), (4, 1720, 1786))

    def test_barbour_parish_rows_and_duplicate_entries(self):
        barbour = "HALL\nJoseph, s. of Thomas & Lydia, b. 12 May 1726, 2:47"
        (event,) = ledger.parse_vr_entries(barbour, town="Wallingford, CT", volume_id="hall")
        self.assertEqual((event.event_type, event.page_ref, event.father, event.mother, event.year),
                         ("birth", "2:47", "Thomas", "Lydia", 1726))
        header = "Page\tEvent type\tSurname\tGiven name\tDate\tFather\tMother\tWitnesses\n"
        row = "19\tbaptism\tFontaine\tAnne\t1730-11-18\tJean\tClaire\tPaul; Rose\n"
        events = ledger.parse_vr_entries(header + row * 2, town="Annapolis Royal, NS", volume_id="parish")
        self.assertEqual(len(events), 2)
        self.assertNotEqual(events[0].event_id, events[1].event_id)
        self.assertEqual((events[0].event_type, events[0].page_ref), ("baptism", "19"))
        self.assertEqual(json.loads(events[0].witnesses_json), ["Paul", "Rose"])

    def test_running_headers_keep_the_active_surname_and_section(self):
        headers = (
            "EXAMPLE BIRTHS.", "18  EXAMPLE TOWN BIRTHS.", "EXAMPLE BIRTHS.  19", "BIRTHS.",
            "VITAL RECORDS", "INTENTIONS", "APPENDIX", "VITAL RECORDS OF EXAMPLE TOWN",
            "EXAMPLE TOWN MASSACHUSETTS", "TO THE YEAR 1850",
            "SS^ EXAMPLE BIRTHS, MARRIAGES, AND DEATHS,", "BIRTHS [20]",
        )
        text = "EXAMPLE BIRTHS.\nSMITH, John, Jan. 1, 1720.\n"
        text += "".join(f"{header}\nAnna, Jan. {i}, 1721.\n" for i, header in enumerate(headers, 1))
        text += "EXAMPLE MARRIAGES\nJohn, and Sarah, Jan. 1, 1745.\nDEATHS.\nJohn, Jan. 1, 1786.\n"
        events = ledger.parse_vr_entries(text, town="Example Town, MA", volume_id="example")
        self.assertEqual([event.surname_norm for event in events], ["smith"] * (len(headers) + 3))
        self.assertEqual([event.page_ref for event in events[2:4]], ["18", "19"])
        self.assertEqual(events[-3].page_ref, "20")
        self.assertEqual([event.event_type for event in events[-3:]], ["birth", "marriage", "death"])

    def test_only_approved_remote_input_reaches_url_opener(self):
        with patch.object(ledger, "build_opener") as opener:
            for url in ("http://archive.org/download/abc/abc_djvu.txt",
                        "https://archive.org/details/abc",
                        "https://archive.org.example/download/abc/abc_djvu.txt"):
                with self.assertRaises(ValueError):
                    ledger.parse_vr_text(self.conn, url, town="Concord", volume_id="a")
            opener.assert_not_called()

    def test_field_provenance_round_trip_and_verified_conflict(self):
        book = self.write("vr.txt", MA_TEXT)
        ledger.parse_vr_text(self.conn, book, town="Concord, MA", volume_id="concord")
        event_id = self.conn.execute("SELECT event_id FROM events WHERE given_name='Abigail'").fetchone()[0]
        record = {"event_id": event_id, "scan_path": "documents/concord.jpg", "field_name": "mother",
                  "literal_value": "Mary", "normalized_value": "mary", "reader_provider": "manual",
                  "verified_flag": True}
        with self.conn:
            reading = ledger.record_field_reading(self.conn, **record)
            self.assertEqual(ledger.record_field_reading(self.conn, **record), reading)
            ledger.record_field_reading(self.conn, **{**record, "literal_value": "Marey", "verified_flag": False})
        with closing(ledger.connect(self.db)) as reader:
            self.assertEqual(ledger.get_field_readings(reader, event_id, "mother", verified_only=True), [reading])
            self.assertEqual(ledger.settled_field_reading(reader, event_id, "mother"), reading)
            self.assertEqual(ledger.stats(reader)["field_readings"], 2)
        with self.conn:
            ledger.record_field_reading(self.conn, **{**record, "literal_value": "Mercy"})
        self.assertIsNone(ledger.settled_field_reading(self.conn, event_id, "mother"))

    def test_ingest_scans_reports_and_sources_is_incremental(self):
        scan = "documents/family-history/contributions/w42/register.jpg"
        self.write(scan, b"saved frame")
        self.write("documents/replacement.pdf", b"page one")
        self.write("research/contributions/w42/detail.png", b"crop")
        self.write("research/contributions/w42/report.md", """# Whole spread

| Event type | Surname | Given name | Date | Town | Father | Mother | Page | Source |
|---|---|---|---|---|---|---|---|---|
| baptism | Smith | James | 12 Jan 1725 | Concord, MA | John | Anna | 22 | S012 |
| burial | Hall | Ruth | 2 May 1790 | Concord, MA | | | 22 | S012 |

| Date | Event | Northbridge VR (1906) Citation |
|---|---|---|
| 29 Jun 1768 | **Owen Bramwell** m. **Clara Voss** | Marriages, p. 163 |
| 15 Dec 1780 | **Clara Bramwell**, d. Owen & Clara | Births, p. 24 |
| 26 Mar 1797 | Henrik Keller int. Hannah Ryan | Marriages, p. 233 |
""")
        self.write_json("family/sources.json", {"sources": [
            {"id": "S012", "title": "Parish register", "path": scan, "place": "Concord, MA",
             "url": "https://example.test/record", "reference": "p. 22"},
            {"id": "S013", "title": "Ruth Hall, Concord death 1790, p. 22", "path": scan},
            {"id": "S014", "title": "Town death register", "events": [
                {"type": "death", "name": "Anne Brown", "date": "1777", "place": "Boston, MA", "page_ref": "55"},
            ]},
        ]})
        first = ledger.ingest_local_scans(self.conn, self.root, limit=1)
        self.assertEqual(first["scans_added_or_updated"], 1)
        self.assertEqual(first["events_added"], 6)
        second = ledger.ingest_local_scans(self.conn, self.root)
        self.assertEqual(second, {"scans_added_or_updated": 2, "events_added": 0, "field_readings_added": 0})
        self.assertEqual(ledger.ingest_local_scans(self.conn, self.root), dict.fromkeys(second, 0))

        event = self.conn.execute("SELECT event_id FROM events WHERE given_name='James'").fetchone()[0]
        (citation,) = ledger.get_field_readings(self.conn, event, "citation")
        self.assertEqual(citation.scan_path, scan)
        self.assertIn("S012", citation.literal_value)
        self.assertIn("https://example.test/record", citation.literal_value)
        self.assertFalse(citation.verified_flag)
        self.assertEqual(ledger.stats(self.conn)["unindexed"], 3)
        self.assertEqual(self.conn.execute(
            "SELECT locality FROM events WHERE spouse='Clara Voss'"
        ).fetchone()[0], "Northbridge")
        with self.conn:
            self.conn.execute("UPDATE scan_index SET ocr_status='transcribed' WHERE rel_path = ?", (scan,))
        self.assertEqual(ledger.stats(self.conn)["indexed"], 1)
        self.write(scan, b"new capture")
        self.assertEqual(ledger.ingest_local_scans(self.conn, self.root)["scans_added_or_updated"], 1)
        self.assertEqual(ledger.stats(self.conn)["unindexed"], 3)

    def test_match_exact_canonical_and_phonetic_in_plausible_town_and_year(self):
        self.write_json("archive.config.json", {"surnames": {"canonical_map": {"Alvae": "Alva"}}})
        rows = (
            ("exact", "ALVA", "Concord, MA", 1720),
            ("canonical", "ALVAE", "Concord, Massachusetts", 1721),
            ("phonetic", "ALFA", "Concord, MA", 1719),
            ("same-town-other-state", "ALVA", "Concord, NH", 1720),
            ("other-town", "ALVA", "Boston, MA", 1720),
            ("outside-birth-window", "ALVA", "Concord, MA", 1770),
        )
        for volume, name, town, year in rows:
            book = self.write(volume + ".txt", f"BIRTHS\n{name}, Owen, Apr. 5, {year}.")
            ledger.parse_vr_text(self.conn, book, town=town, volume_id=volume)
        self.write_json("family/tree.json", {"root": "root", "people": [
            {"id": "root", "name": "Descendant"},
            {"id": "a", "name": "Owen Alva", "events": [
                {"type": "birth", "date": "about 1720", "place": "Concord, Middlesex County, Massachusetts, USA"},
            ]},
        ], "relationships": [{"type": "parent", "child": "root", "parent": "a", "status": "verified"}]})
        matches = ledger.match_frontier(self.conn, self.root)
        self.assertEqual([hit["event"]["volume_id"] for hit in matches], ["exact", "canonical", "phonetic"])
        self.assertEqual([hit["surname_match"] for hit in matches], ["exact", "canonical", "phonetic"])
        self.assertTrue(all(hit["label"] == "lead_only" and hit["person_id"] == "a" for hit in matches))
        self.assertEqual(ledger.match_frontier(self.conn, self.root, limit=1), matches[:1])

    def test_backlog_counts_corpus_intersection_and_unique_open_leaves(self):
        self.write("documents/shared.jpg", b"scan one")
        self.write("documents/dark.jpg", b"scan two")
        self.write("research/contributions/run/report.md", "notes")
        ledger.ingest_local_scans(self.conn, self.root, limit=1)
        # Scandir visits dark.jpg first.
        with closing(sqlite3.connect(self.root / ".cache/corpus.db")) as corpus, corpus:
            corpus.execute("CREATE TABLE visual_docs (rel_path TEXT PRIMARY KEY)")
            corpus.executemany("INSERT INTO visual_docs VALUES (?)",
                               [("documents/dark.jpg",), ("documents/removed.jpg",)])
        targets = [
            ledger.FrontierLeaf("a", "Smith", ("Concord, MA", "Concord, Massachusetts"), 1720),
            ledger.FrontierLeaf("b", "Brown", ("Concord, MA", "Truro, Nova Scotia"), 1815,
                                ceiling_state="needs_proof"),
            ledger.FrontierLeaf("c", "North", ("Truro, NS",), 1830, ceiling_state="offline_wall"),
            ledger.FrontierLeaf("d", "Mills", ("Truro, NS",), 1930),
        ]
        report = ledger.audit_backlog(self.conn, self.root, leaves=targets)
        self.assertEqual((report["saved_scans"], report["ledger_registered"], report["corpus_indexed"],
                          report["indexed_in_both"], report["unindexed_in_either"]), (2, 1, 1, 1, 1))
        self.assertEqual(report["towns"], [
            {"town": "Concord", "region": "Massachusetts", "leaf_count": 2},
            {"town": "Truro", "region": "Nova Scotia", "leaf_count": 1},
        ])

    def test_undated_frontier_matches_broad_places_with_parent_corroboration(self):
        self.write("tools/frontier.py", "")
        self.write_json("family/tree.json", {"people": [
            {"id": "leaf", "name": "Owen Alva"},
            {"id": "father", "name": "Henrik Alva", "sex": "M"},
            {"id": "mother", "name": "Clara Voss", "sex": "F"},
        ], "relationships": [
            {"type": "parent", "child": "leaf", "parent": "father", "status": "verified"},
            {"type": "parent", "child": "leaf", "parent": "mother", "status": "verified"},
        ]})
        rows = (
            ("town", "Example, Test County, MA", "ALVA, Owen, s. Henrik and Clara", 1724),
            ("county", "Other, Test Co., MA", "ALVA, Owen, s. Henrik and Clara", 1724),
            ("state", "Other, MA", "ALVA, Owen, s. Henrik and Clara", 1749),
            ("lower-bound", "Other, MA", "ALVA, Owen, s. Henrik and Clara", 1679),
            ("wrong-state", "Other, Test County, NH", "ALVA, Owen, s. Henrik and Clara", 1724),
            ("wrong-parent", "Other, MA", "ALVA, Owen, s. Henrik and Ruth", 1724),
            ("wrong-given", "Other, MA", "ALVA, James, s. Henrik and Clara", 1724),
            ("phonetic", "Other, MA", "ALFA, Owen, s. Henrik and Clara", 1724),
            ("no-parent", "Other, MA", "ALVA, Owen", 1724),
            ("too-early", "Other, MA", "ALVA, Owen, s. Henrik and Clara", 1678),
            ("too-late", "Other, MA", "ALVA, Owen, s. Henrik and Clara", 1750),
        )
        for volume, place, entry, year in rows:
            book = self.write(volume + ".txt", f"BIRTHS\n{entry}, Jan. 1, {year}.")
            ledger.parse_vr_text(self.conn, book, town=place, volume_id=volume)
        wire = [{"person_id": "leaf", "name": "Owen Alva", "est_birth_year": None,
                 "generation": 9, "score": 0.9, "ceiling_state": "needs_proof"}]
        for places, expected in (
            (["Example, MA", "massachusetts"], {"town", "county", "state", "lower-bound"}),
            (["Test County, MA"], {"town", "county"}),
        ):
            with self.subTest(places=places), patch.object(
                ledger.subprocess, "run", return_value=ledger.subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps([{**wire[0], "localities": places}]),
                ),
            ):
                matches = ledger.match_frontier(self.conn, self.root)
                self.assertEqual({hit["event"]["volume_id"] for hit in matches}, expected)
                self.assertTrue(all(hit["label"] == "lead_only" for hit in matches))
                if len(places) == 2:
                    self.assertEqual(matches[0]["event"]["volume_id"], "town")

    def test_archive_frontier_uses_tree_places_to_restore_region_context(self):
        self.write("tools/frontier.py", "")
        self.write_json("family/tree.json", {"people": [{
            "id": "a", "name": "Owen Alva", "surname": "Alva",
            "events": [{"type": "birth", "place": "Concord, Middlesex County, Massachusetts, USA"}],
        }]})
        wire = [{"person_id": "a", "name": "Owen Alva", "localities": ["concord", "massachusetts"],
                 "est_birth_year": 1720, "score": 0.9, "ceiling_state": "needs_proof"}]
        with patch.object(ledger.subprocess, "run", return_value=ledger.subprocess.CompletedProcess(
            [], 0, stdout=json.dumps(wire),
        )):
            report = ledger.audit_backlog(self.conn, self.root)
        self.assertEqual(report["towns"], [{"town": "Concord", "region": "Massachusetts", "leaf_count": 1}])

    def test_stats_cli_json(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(ledger.main(["stats", "--json"], root=self.root), 0)
        self.assertEqual(json.loads(output.getvalue()), ledger.stats(self.conn))


if __name__ == "__main__":
    unittest.main()
