"""Unit tests for blind_stage, search_log positive controls, and tree_audit load-bearing link blast radius."""

from __future__ import annotations

import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from genealogy_harness.engine import blind_stage, check_contribution, search_log, tree_audit


def _make_png_with_metadata(comment: str) -> bytes:
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    raw = b"\x00\x10\x20\x30\x40\x50\x60" * 2
    idat = zlib.compress(raw)
    txt = b"Comment\x00" + comment.encode("utf-8")
    exif = b"MM\x00*\x00\x00\x00\x08" + comment.encode("utf-8")
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"tEXt", txt)
        + _chunk(b"eXIf", exif)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


def _make_jpeg_with_metadata(comment: str) -> bytes:
    com_body = comment.encode("utf-8")
    com_seg = b"\xff\xfe" + struct.pack(">H", len(com_body) + 2) + com_body
    exif_body = b"Exif\x00\x00" + comment.encode("utf-8")
    app1_seg = b"\xff\xe1" + struct.pack(">H", len(exif_body) + 2) + exif_body
    jfif_body = b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    app0_seg = b"\xff\xe0" + struct.pack(">H", len(jfif_body) + 2) + jfif_body
    return b"\xff\xd8" + app0_seg + app1_seg + com_seg + b"\xff\xda\x00\x02\x00\xff\xd9"


def _make_webp_with_metadata(comment: str) -> bytes:
    vp8x = bytearray(10)
    vp8x[0] = 0x08 | 0x04  # EXIF + XMP flags set
    exif = comment.encode("utf-8")
    if len(exif) % 2 == 1:
        exif_pad = exif + b"\x00"
    else:
        exif_pad = exif
    vp8l = b"\x2f\x00\x00\x00"
    body = (
        b"VP8X" + struct.pack("<I", len(vp8x)) + bytes(vp8x)
        + b"EXIF" + struct.pack("<I", len(exif)) + exif_pad
        + b"VP8L" + struct.pack("<I", len(vp8l)) + vp8l
    )
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


class BlindStageEngineTests(unittest.TestCase):
    def test_strips_png_jpeg_webp_metadata_and_isolates_key(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            p_png = base / "1840-baptism-thomas-vance.png"
            p_jpg = base / "1812-marriage-clara-morales.jpg"
            p_webp = base / "1790-tax-roll-vance.webp"
            p_png.write_bytes(_make_png_with_metadata("LEAK_PNG_VANCE"))
            p_jpg.write_bytes(_make_jpeg_with_metadata("LEAK_JPG_MORALES"))
            p_webp.write_bytes(_make_webp_with_metadata("LEAK_WEBP_VANCE"))

            out_dir = base / "blind_reader"
            bad_key = out_dir / "key.json"
            with self.assertRaises(ValueError):
                blind_stage.stage_blind_images([p_png], out_dir, bad_key)

            good_key = base / "secret_key.json"
            res = blind_stage.stage_blind_images(
                [p_png, p_jpg, p_webp], out_dir, good_key, seed=42
            )
            self.assertEqual(res["count"], 3)
            staged_files = sorted(p.name for p in out_dir.iterdir())
            self.assertEqual(len(staged_files), 3)
            for fname in staged_files:
                self.assertTrue(fname.startswith("scan_0"))
                self.assertNotIn("vance", fname.lower())
                self.assertNotIn("morales", fname.lower())
                raw = (out_dir / fname).read_bytes()
                self.assertNotIn(b"LEAK_PNG_VANCE", raw)
                self.assertNotIn(b"LEAK_JPG_MORALES", raw)
                self.assertNotIn(b"LEAK_WEBP_VANCE", raw)

    def test_stages_only_the_scans_listed_for_the_blind_reader(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            contrib = root / "research/contributions/run-a"
            media = root / "documents/family-history/contributions/run-a"
            contrib.mkdir(parents=True)
            media.mkdir(parents=True)
            for name in ("page_left.png", "page_left_crop.png"):
                (media / name).write_bytes(_make_png_with_metadata(name))
            report = contrib / "report.md"

            def staged() -> set[str]:
                bundle = blind_stage.stage_contribution_blind_bundle(root, contrib)
                return {Path(item["original_path"]).name for item in bundle["items"].values()}

            report.write_text("# Report\n\n## For the blind reader\n\nEvery saved page.\n", encoding="utf-8")
            self.assertEqual(staged(), {"page_left.png", "page_left_crop.png"})

            report.write_text(
                "## For the blind reader\n\n- `page_left_crop.png` is entry 4.\n\n## Other saved pages\n\n- page_left.png\n",
                encoding="utf-8",
            )
            self.assertEqual(staged(), {"page_left_crop.png"})
            key = json.loads((root / ".cache/blind-stage/run-a/key.json").read_text(encoding="utf-8"))
            self.assertEqual([Path(p).name for p in key["not_staged"]], ["page_left.png"])


class PositiveControlCoverageTests(unittest.TestCase):
    def test_indexed_and_api_negative_searches_require_positive_control(self) -> None:
        bad_row = {
            "id": "auto",
            "repository": "Synthetic State Archive",
            "locality": "Oakridge",
            "series": "Deaths Index",
            "years": "1850-1860",
            "names_checked": ["Thomas Vance"],
            "status": "exhausted_negative",
            "evidence_level": "full_read",
            "search_method": "indexed_query",
            "scope": "Searched full online name index for 1850-1860",
            "run_id": "test-run-01",
        }
        err = search_log.negative_evidence_contradiction(bad_row)
        self.assertIsNotNone(err)
        self.assertIn("positive_control", err or "")

        probs = check_contribution.coverage_row_problems(bad_row, 0, "proposed-delta.json")
        self.assertTrue(any("positive_control" in p for p in probs))

        good_row = {
            **bad_row,
            "positive_control": "Verified control record 'Arthur Vance, 1854 death #19' returned by same query",
        }
        self.assertIsNone(search_log.negative_evidence_contradiction(good_row))
        self.assertEqual(check_contribution.coverage_row_problems(good_row, 0, "proposed-delta.json"), [])

        # Unindexed visual full-read sweeps without search_method stay backwards compatible.
        visual_row = {
            k: v for k, v in bad_row.items() if k != "search_method"
        }
        visual_row["scope"] = "Visually read every page of unindexed parish death book frames 1-94"
        self.assertIsNone(search_log.negative_evidence_contradiction(visual_row))


class LoadBearingLinksAuditTests(unittest.TestCase):
    def test_ranks_weak_links_closest_to_root_and_counts_upstream_blast_radius(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            tree = {
                "root": "rootVance",
                "people": [
                    {"id": "rootVance", "name": "Jordan Vance", "sex": "M", "events": []},
                    {"id": "fatherVance", "name": "Arthur Vance", "sex": "M", "events": []},
                    {"id": "gfVance", "name": "Thomas Vance", "sex": "M", "events": []},
                    {"id": "ggfVance", "name": "Edward Vance", "sex": "M", "events": []},
                    {"id": "ggmVance", "name": "Clara Morales", "sex": "F", "events": []},
                ],
                "relationships": [
                    {
                        "type": "parent",
                        "parent": "fatherVance",
                        "child": "rootVance",
                        "status": "verified",
                        "sources": ["S1"],
                    },
                    {
                        "type": "parent",
                        "parent": "gfVance",
                        "child": "fatherVance",
                        "status": "likely",
                        "basis": "family_memory",
                        "sources": ["S2"],
                    },
                    {
                        "type": "parent",
                        "parent": "ggfVance",
                        "child": "gfVance",
                        "status": "verified",
                        "sources": ["S1"],
                    },
                    {
                        "type": "parent",
                        "parent": "ggmVance",
                        "child": "gfVance",
                        "status": "verified",
                        "sources": ["S1"],
                    },
                ],
            }
            sources = {
                "sources": [
                    {"id": "S1", "title": "1900 Civil Birth Register Scan", "type": "civil register"},
                    {"id": "S2", "title": "Grandmother Interview Note", "type": "family recollection"},
                ]
            }
            tp = base / "tree.json"
            sp = base / "sources.json"
            tp.write_text(json.dumps(tree), encoding="utf-8")
            sp.write_text(json.dumps(sources), encoding="utf-8")

            report = tree_audit.audit_load_bearing_links(tp, sp)
            # In synthetic workspace without archive.config.json NORTH_STAR_ROOTS may default toarchive root if matched;
            # verify gfVance link carries 3 upstream ancestors (gfVance, ggfVance, ggmVance).
            self.assertEqual(report["load_bearing_weak_count"], 1)
            link = report["links"][0]
            self.assertEqual(link["child"], "fatherVance")
            self.assertEqual(link["parent"], "gfVance")
            self.assertEqual(link["min_gen"], 2)
            self.assertEqual(link["upstream_ancestors"], 3)
            self.assertEqual(link["exclusive_dependents"], 3)
            self.assertIn("family_memory_only", link["weaknesses"])


if __name__ == "__main__":
    unittest.main()
