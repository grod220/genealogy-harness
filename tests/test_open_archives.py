"""Deterministic zero-network unit tests for `genealogy open-archives` and brief integration."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

from genealogy_harness import cli
from genealogy_harness.engine import brief_compiler, open_archives


class TestOpenArchivesEngine(unittest.TestCase):
    def test_european_and_north_american_country_lookups(self) -> None:
        cases = {
            "Gothenburg Sweden": "riksarkivet-sweden",
            "Copenhagen Jutland Denmark": "arkivalieronline-denmark",
            "Bergen Norway": "digitalarkivet-norway",
            "Helsinki Finland": "astia-finna-finland",
            "Reykjavik Iceland": "manntal-timarit-iceland",
            "Rotterdam Netherlands": "openarchieven-nl-be",
            "Antwerp Belgium": "agatha-belgium",
            "Trebon Bohemia Czechia": "czech-regional-parish-archives",
            "Poznan Pomerania Poland": "sbc-polona-fbc-poland",
            "Vienna Austria": "anno-austria-newspapers",
            "Karlsruhe Baden": "landesarchiv-bw-ofs21",
            "Munich Bavaria": "bsb-mdz-iiif-ocr",
            "Glasgow Scotland": "nls-scotland-digital",
            "Cardiff Cymru": "nlw-cymru-digital",
            "Belfast Ulster": "proni-ulster-records",
            "Cork Ireland": "nationalarchives-ireland-genealogy",
            "Bordeaux France": "francearchives-anom-mdh",
            "Zurich Switzerland": "e-rara-switzerland",
            "Galicia Spain": "pares-prensa-spain",
            "Azores Portugal": "digitarq-tombo-portugal",
            "Napoli Italy": "antenati-iiif-cli",
            "Zagreb Croatia": "nsk-croatia-dlib-slovenia",
            "Tallinn Estonia": "saaga-digar-estonia",
            "Riga Latvia": "raduraksti-latvia",
            "Vilnius Lithuania": "epaveldas-lithuania",
            "Budapest Hungary": "hungaricana-mnl-hungary",
            "Bucharest Romania": "genealogica-romania",
            "Lviv Ukraine": "searcharchives-ukraine",
            "Athens Greece": "gak-greece-archives",
            "Chronicling America": "loc-chronicling-america",
        }
        for query, expected_id in cases.items():
            with self.subTest(query=query):
                res = open_archives.lookup_archives(query)
                found_ids = {a["id"] for a in res["open_archives"]}
                self.assertIn(expected_id, found_ids)

        # Ireland lookup surfaces both open census portal and Cloudflare-gated parish/civil warnings
        ireland = open_archives.lookup_archives("Cork Ireland")
        gated_hosts = {g["host"] for g in ireland["gated_hosts"]}
        self.assertIn("registers.nli.ie", gated_hosts)
        self.assertIn("civilrecords.irishgenealogy.ie", gated_hosts)

    def test_host_classification_and_require_open_exit_codes(self) -> None:
        # 1. Open endpoints (exit 0)
        for url in (
            "https://api.digitale-sammlungen.de/iiif/presentation/v2/bsb1000/manifest",
            "https://sok.riksarkivet.se/digitala-forskarsalen",
            "https://www.openarchieven.nl/",
            "https://digi.ceskearchivy.cz/",
            "https://maps.nls.uk/",
            "https://catalog.hathitrust.org/api/volumes/brief/oclc/12345.json",
        ):
            with self.subTest(url=url):
                info = open_archives.check_host(url)
                self.assertEqual(info["status"], "open")
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = open_archives.main(["check", url, "--require-open", "--json"])
                self.assertEqual(rc, 0)

        # Route-scope tagging on metadata/OCR endpoints
        ht = open_archives.check_host("https://catalog.hathitrust.org/api/volumes/brief/oclc/12345.json")
        self.assertEqual(ht.get("route_scope"), "catalog")
        ia_fts = open_archives.check_host("https://archive.org/services/search/beta/page_production/?service_backend=fts")
        self.assertEqual(ia_fts.get("route_scope"), "ocr")

        # 2. Bot/PoW/Cloudflare-gated hosts (exit 2)
        for gated_url in (
            "https://www.digitale-sammlungen.de/en/",
            "https://digital.slub-dresden.de/",
            "https://registers.nli.ie/",
            "https://irishgenealogy.ie/",
            "https://gallica.bnf.fr/",
            "https://szukajwarchiwach.gov.pl/",
            "https://catalog.hathitrust.org/Record/001234",
        ):
            with self.subTest(gated_url=gated_url):
                info = open_archives.check_host(gated_url)
                self.assertEqual(info["status"], "gated")
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = open_archives.main(["check", gated_url, "--require-open", "--json"])
                self.assertEqual(rc, 2)

        # 3. Authenticated / commercial browser-only portals (exit 3)
        for portal_url in (
            "https://www.familysearch.org/en/search/",
            "https://www.ancestry.com/search/",
            "https://www.archion.de/en/",
            "https://www.scotlandspeople.gov.uk/",
            "https://www.gro.gov.uk/gro/content/certificates/",
        ):
            with self.subTest(portal_url=portal_url):
                info = open_archives.check_host(portal_url)
                self.assertEqual(info["status"], "browser_only")
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = open_archives.main(["check", portal_url, "--require-open", "--json"])
                self.assertEqual(rc, 3)

        # 4. Unlisted host (exit 4 under --require-open, exit 0 diagnostic --json)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(open_archives.main(["check", "https://unlisted.example.org/", "--json"]), 0)
            self.assertEqual(open_archives.main(["check", "https://unlisted.example.org/", "--require-open", "--json"]), 4)

    def test_custom_archive_config_extensions_and_cli_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "archive.config.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "archive": {"title": "Synthetic Ledger", "default_root": "jordanVance"},
                        "open_archives": {
                            "adapters": [
                                {
                                    "id": "custom-county-society",
                                    "name": "Synthetic County Historical Archive",
                                    "regions": ["cascadia"],
                                    "keywords": ["cascadia", "syntheticburgh"],
                                    "host": "archive.syntheticburgh.example.org",
                                    "endpoint": "https://archive.syntheticburgh.example.org/api",
                                    "holdings": "Digitized pioneer tax rolls",
                                }
                            ],
                            "gated_hosts": [
                                {
                                    "host": "gated.syntheticburgh.example.org",
                                    "gate_type": "anubis_pow",
                                    "regions": ["cascadia"],
                                    "reason": "Synthetic PoW gate",
                                    "open_alternative": "Use archive.syntheticburgh.example.org/api",
                                }
                            ],
                        },
                    }
                ),
                encoding="utf-8",
            )
            res = open_archives.lookup_archives("Syntheticburgh", archive_root=root)
            self.assertEqual(res["open_archives"][0]["id"], "custom-county-society")
            self.assertEqual(res["gated_hosts"][0]["host"], "gated.syntheticburgh.example.org")
            self.assertEqual(
                open_archives.check_host("https://archive.syntheticburgh.example.org/api/v1", archive_root=root)["status"],
                "open",
            )

            # Top-level `genealogy open-archives` CLI integration (dispatched as engine subprocess)
            import os
            import subprocess
            import sys

            src_dir = str(Path(__file__).resolve().parents[1] / "src")
            env = dict(os.environ, PYTHONPATH=src_dir)
            proc = subprocess.run(
                [sys.executable, "-m", "genealogy_harness.cli", "--archive", str(root), "open-archives", "list", "--region", "sweden", "--json"],
                capture_output=True,
                text=True,
                env=env,
                check=True,
            )
            listed = json.loads(proc.stdout)
            self.assertTrue(any(a["id"] == "riksarkivet-sweden" for a in listed["open_archives"]))

    def test_http200_challenge_detection_and_offline_helpers(self) -> None:
        # Valid PNG header passes
        png_head = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        self.assertFalse(open_archives.detect_http200_challenge(content_type="image/png", payload=png_head)["is_challenge"])

        # Disguised HTTP 200 Anubis & Cloudflare HTML pages are caught
        anubis_html = b"<!DOCTYPE html><html><head><title>Making sure you're not a bot!</title></head><body>Anubis</body></html>"
        chal = open_archives.detect_http200_challenge(content_type="text/html", payload=anubis_html, expected_kind="image")
        self.assertTrue(chal["is_challenge"])
        self.assertEqual(chal["challenge_type"], "anubis")

        # Offline stubbed Internet Archive reverse-address search
        fake_ia = json.dumps(
            {
                "response": {
                    "body": {
                        "hits": {
                            "total": 1,
                            "hits": [
                                {
                                    "fields": {"identifier": "tacoma_dir_1940", "title": "Tacoma Directory 1940", "year": "1940"},
                                    "highlight": {"text": ["<em>414</em> Pine St — Arthur Vance"]},
                                }
                            ],
                        }
                    }
                }
            }
        )
        ia_res = open_archives.query_ia_address("414", "Pine", "Tacoma", fetch_fn=lambda _u: fake_ia)
        self.assertEqual(ia_res["total"], 1)
        self.assertEqual(ia_res["hits"][0]["identifier"], "tacoma_dir_1940")

        # Offline HTML link extraction
        links = open_archives.extract_html_links(
            '<html><title>Index</title><a href="/reg/1890.pdf">Register 1890</a><a href="/about">About</a></html>',
            base_url="https://example.org",
            filter_pattern=r"\.pdf$",
        )
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["url"], "https://example.org/reg/1890.pdf")

    def test_brief_compiler_emits_swedish_open_archive_hints_out_of_the_box(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "sweden-test"
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(cli.main(["init", str(root), "--no-git", "--root-name", "Marta Lindholm"]), 0)
            tree_path = root / "family/tree.json"
            tree = json.loads(tree_path.read_text(encoding="utf-8"))
            tree["people"][0]["living"] = False
            tree["people"][0]["events"] = [{"type": "birth", "date": "1908", "place": "Gothenburg, Sweden", "source": "S001"}]
            tree_path.write_text(json.dumps(tree, indent=2), encoding="utf-8")

            brief = brief_compiler.compile_brief(
                person_id="martaLindholm",
                tree_path=tree_path,
                db_path=root / ".cache/corpus.db",
            )
            self.assertIn("Open Non-Browser Archives:", brief)
            self.assertIn("sok.riksarkivet.se", brief)

    def test_detect_refusal_and_search_log_blocking(self) -> None:
        from genealogy_harness.engine import search_log

        self.assertEqual(
            open_archives.detect_refusal(status=403, body="<title>Just a moment...</title><div id='cf-challenge'></div>")["kind"],
            "captcha",
        )
        self.assertEqual(open_archives.detect_refusal(status=429, body="")["kind"], "too_many")
        self.assertEqual(
            open_archives.detect_refusal(status=200, body="<html><title>Sign in to continue</title><input type='password'></html>")["kind"],
            "login",
        )
        self.assertEqual(
            open_archives.detect_refusal(status=200, body="<html><title>Subscribe to view</title><p>Subscription required</p></html>")["kind"],
            "paywall",
        )
        self.assertEqual(open_archives.detect_refusal(status=503, body="Service Unavailable")["kind"], "error")
        # 404/410 and long normal pages with a login link in the nav are NOT refusals
        self.assertFalse(open_archives.detect_refusal(status=404, body="Not found")["is_refusal"])
        long_normal = "<html><title>Parish Register 1880</title><body><a href='/login'>Sign in</a>" + (" entry data " * 300) + "</body></html>"
        self.assertFalse(open_archives.detect_refusal(status=200, body=long_normal)["is_refusal"])

        # search_log refuses to record a refusal as exhausted_negative
        with tempfile.TemporaryDirectory() as tmp:
            cov_path = Path(tmp) / "search-coverage.json"
            html_block = Path(tmp) / "block.html"
            html_block.write_text("<html><title>Just a moment...</title><div>Checking your browser</div></html>", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                search_log.main([
                    "--file", str(cov_path), "add",
                    "--repository", "State Archive", "--locality", "Albany, NY",
                    "--series", "Vital Index", "--years", "1880-1890",
                    "--names", "Alderford", "--status", "exhausted_negative",
                    "--evidence-level", "full_read", "--scope", "Index 1880-1890",
                    "--run-id", "test-refusal", "--http-status", "403", "--body-file", str(html_block),
                ])
            self.assertIn("captcha", str(ctx.exception))
            # Logging access_blocked succeeds and captures refusal_kind
            search_log.main([
                "--file", str(cov_path), "add",
                "--repository", "State Archive", "--locality", "Albany, NY",
                "--series", "Vital Index", "--years", "1880-1890",
                "--names", "Alderford", "--status", "access_blocked",
                "--scope", "Index 1880-1890", "--run-id", "test-refusal",
                "--http-status", "403", "--body-file", str(html_block),
            ])
            saved = json.loads(cov_path.read_text(encoding="utf-8"))["entries"][0]
            self.assertEqual(saved["refusal_kind"], "captcha")

    def test_zero_cloudflare_loc_adapters_offline(self) -> None:
        import tarfile

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            # 1. Sanborn CSV search + S3 XML sheet listing
            fake_sanborn_csv = (
                "Id,Title,Date,City_text,County_text,State_text,Number_of_files,Notes\n"
                "http://www.loc.gov/item/sanborn02552_004/,Sanborn Map of Dubuque,1891,Dubuque,Dubuque,Iowa,12,Key map\n"
                "http://www.loc.gov/item/sanborn09999_001/,Sanborn Map of Utica,1884,Utica,Oneida,New York,6,\n"
            )
            sb_res = open_archives.query_sanborn(
                state="Iowa", city="Dubuque", year_from=1885, year_to=1900,
                cache_dir=cache, fetch_fn=lambda _u: fake_sanborn_csv,
            )
            self.assertEqual(sb_res["total_matches"], 1)
            self.assertEqual(sb_res["results"][0]["sanborn_id"], "sanborn02552_004")

            fake_s3_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                '<Contents><Key>maps-by-state/Iowa/data/sanborn02552_004_10.jpg</Key><Size>200</Size></Contents>'
                '<Contents><Key>maps-by-state/Iowa/data/sanborn02552_004_2.jpg</Key><Size>150</Size></Contents>'
                '</ListBucketResult>'
            )
            sheets = open_archives.query_sanborn(
                state="Iowa", list_sheets="sanborn02552_004", fetch_fn=lambda _u: fake_s3_xml,
            )
            self.assertEqual([s["filename"] for s in sheets["sheets"]], [
                "sanborn02552_004_2.jpg", "sanborn02552_004_10.jpg",
            ])

            # 2. LC Labs list & CSV filtering
            self.assertIn("telephone", open_archives.query_loc_labs("list")["packages"])
            fake_labs_csv = (
                "Id,Title,Date,Location_text\n"
                "http://www.loc.gov/item/tel001/,Brooklyn Telephone Directory,1915,Brooklyn New York\n"
            )
            labs_res = open_archives.query_loc_labs(
                "telephone", city="Brooklyn", year_from=1910, year_to=1920,
                cache_dir=cache, fetch_fn=lambda _u: fake_labs_csv,
            )
            self.assertEqual(labs_res["total_matches"], 1)
            self.assertTrue(labs_res["results"][0]["url"].startswith("https://"))

            # 3. Harvard AmericanStories list-years & cached tarball search
            fake_hf = json.dumps([
                {"path": "faro_1885.tar.gz", "size": 10 * 1024 * 1024},
                {"path": "README.md", "size": 100},
            ])
            yrs = open_archives.query_american_stories(list_years=True, fetch_fn=lambda _u: fake_hf)
            self.assertEqual(yrs["count"], 1)
            self.assertEqual(yrs["years"][0]["year"], 1885)

            tar_dir = cache / "american_stories"
            tar_dir.mkdir(parents=True, exist_ok=True)
            tar_path = tar_dir / "faro_1885.tar.gz"
            page_json = json.dumps({
                "lccn": {"lccn": "sn84000001", "title": "Cedar Valley Gazette"},
                "edition": {"date": "1885-04-12"},
                "page_number": "na",
                "full articles": [{"headline": "Estate Notice", "article": "Executors of Thomas Bramwell met Monday."}],
            }).encode("utf-8")
            with tarfile.open(tar_path, "w:gz") as tf:
                ti = tarfile.TarInfo("1885_p3_scan.json")
                ti.size = len(page_json)
                tf.addfile(ti, io.BytesIO(page_json))
            am_res = open_archives.query_american_stories(year=1885, query="Bramwell estate", cache_dir=cache)
            self.assertEqual(am_res["returned"], 1)
            self.assertEqual(am_res["hits"][0]["page"], 3)

    def test_check_contribution_blocks_unresolved_uncertainty_on_promoted_claims(self) -> None:
        from genealogy_harness.engine import check_contribution

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            delta_bad = {
                "add_sources": [
                    {
                        "id": "S999",
                        "source_grade": "primary_original",
                        "literal_quote": "son of Johan [?Alderford] and Anna [Bramwell|Bramwel]",
                    }
                ],
                "add_relationships": [
                    {"parent": "p1", "child": "p2", "type": "parent", "status": "documented", "sources": ["S999"]}
                ],
            }
            issues, _ = check_contribution.preverify_lint(delta_bad, root=root)
            self.assertTrue(any("unresolved uncertainty marker" in i for i in issues), issues)

            # Candidate/likely claims may retain inline uncertainty markers
            delta_ok = {
                "add_sources": delta_bad["add_sources"],
                "add_relationships": [
                    {"parent": "p1", "child": "p2", "type": "parent", "status": "candidate", "sources": ["S999"]}
                ],
            }
            issues_ok, _ = check_contribution.preverify_lint(delta_ok, root=root)
            self.assertFalse(any("unresolved uncertainty marker" in i for i in issues_ok), issues_ok)


if __name__ == "__main__":
    unittest.main()
