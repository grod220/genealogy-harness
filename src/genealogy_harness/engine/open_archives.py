"""Read-only registry & CLI helper for open non-browser primary digital archives, browser-only portals, and WAF/PoW-gated hosts.

Enforces the 3-tier respectful access hierarchy without mandatory third-party packages (Python 3.11+ stdlib):
  1. Local disk / cached exports first (local scans, search coverage ledgers, exported DNA CSVs).
  2. Official/open non-browser primary archive APIs, IIIF servers, and unauthenticated public repositories
     across North/South America, Pan-European aggregators, and 29 European countries.
  3. Authenticated or WAF-protected portals (FamilySearch, Ancestry, Newspapers.com, Archion, GRO,
     ScotlandsPeople, Fold3, GEDmatch, 23andMe) -> real signed-in browser ONLY (never private-API scraping
     or cookie-replay), while explicitly flagging Anubis PoW, Cloudflare, and Imperva-gated hosts that
     non-browser HTTP workers must skip immediately with 0 retries.

Archive owners can register additional custom adapters or gated hosts in `archive.config.json` under
`"open_archives": {"adapters": [...], "gated_hosts": [...], "browser_only_portals": [...]}`.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
import html as _html
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlparse
import xml.etree.ElementTree as ET

from genealogy_harness.config import ARCHIVE_CONFIG_FILENAME, resolve_archive_root


PUBLIC_WEB_DISCOVERY = (
    "After local checks, if the usual sources stall or before proposing online exhaustion, "
    "check `python3 tools/open_archives.py discover --country \"<country>\"` (cached 116-country source directory), "
    "`python3 tools/open_archives.py us-census-1940` / `us-census-1950` for open U.S. Census leads + direct NARA scans, "
    "or use an available public web search tool within scope without a site filter. Try the historical "
    "place, date range and record type in the local language; when an archive has not digitized records, search "
    "ancestor names and historical places inside archival file titles to identify exact shelfmarks. Follow citations "
    "from local societies, university collections and specialist publications. Keep living people and private data out of queries. "
    "Before unattended fetches run `python3 tools/open_archives.py check URL --require-open --json`. "
    "Proceed only on exit 0. For unknown URLs (4), hand the exact public link and question to the "
    "coordinator for individual assessment. If search is unavailable, hand off the query. "
    "Search snippets, file titles, OCR datasets and unread pages are leads only. Never count them as proof or exhaustion."
)


@dataclass(frozen=True)
class OpenArchiveAdapter:
    id: str
    name: str
    regions: tuple[str, ...]
    keywords: tuple[str, ...]
    host: str
    endpoint: str
    access_method: str
    holdings: str
    notes: str = ""
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class GatedHostEntry:
    host: str
    gate_type: str  # anubis_pow | mod_repudiator_pow | human_verification | cloudflare_challenge | bot_detection
    regions: tuple[str, ...]
    reason: str
    open_alternative: str
    keywords: tuple[str, ...] = ()


@dataclass(frozen=True)
class BrowserOnlyPortalEntry:
    host: str
    name: str
    max_concurrency: int
    local_first: str
    guidance: str
    aliases: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Built-in Zero-PII Open Non-Browser Archive Catalog (Americas + 29 European Countries)
# ---------------------------------------------------------------------------

OPEN_ARCHIVES: tuple[OpenArchiveAdapter, ...] = (
    # --- Pan-European ---
    OpenArchiveAdapter(
        id="matricula-online",
        name="Matricula Online (European Diocesan Parish Registers)",
        regions=("europe", "austria", "germany", "westphalia", "lower_saxony", "bavaria", "poland", "slovenia", "luxembourg"),
        keywords=(
            "matricula", "catholic", "parish", "kirchenbuch", "matriken", "diocese",
            "vienna", "wien", "graz", "linz", "salzburg", "passau", "paderborn", "muenster",
            "osnabrueck", "hildesheim", "vechta", "maribor", "luxembourg",
        ),
        host="data.matricula-online.eu",
        endpoint="https://data.matricula-online.eu/en/",
        access_method="Open parish register metadata & tile viewer (respect portal_status pacing)",
        holdings="Digitized baptism, marriage, and burial registers across Austrian, German, Polish, Slovenian, Serbian, Bosnian, Italian, and Luxembourg dioceses",
    ),
    OpenArchiveAdapter(
        id="europeana-open",
        name="Europeana Cultural Heritage Portal",
        regions=("europe",),
        keywords=("europeana", "europe", "cultural heritage", "photograph", "manuscript", "map"),
        host="www.europeana.eu",
        endpoint="https://www.europeana.eu/en & https://api.europeana.eu/record/v2/search.json",
        access_method="Open web catalog, IIIF manifests, and REST search API",
        holdings="Digitized photographs, newspapers, maps, books, and manuscripts aggregated from 3,000+ European institutions",
        aliases=("europeana.eu", "api.europeana.eu"),
    ),
    OpenArchiveAdapter(
        id="archives-portal-europe",
        name="Archives Portal Europe (APE)",
        regions=("europe",),
        keywords=("archives portal europe", "finding aid", "ead", "european archives", "inventory"),
        host="www.archivesportaleurope.net",
        endpoint="https://www.archivesportaleurope.net/",
        access_method="Open archival EAD finding-aid search across national & regional European archives",
        holdings="Cross-border archival descriptions, fonds shelfmarks, and links to digitized primary series across 30+ European countries",
        aliases=("archivesportaleurope.net",),
    ),
    OpenArchiveAdapter(
        id="arolsen-archives",
        name="Arolsen Archives (International Center on Nazi Persecution)",
        regions=("europe", "germany", "poland", "austria", "ukraine", "netherlands", "france"),
        keywords=("arolsen", "displaced persons", "forced labor", "holocaust", "iro", "postwar migration", "persecution"),
        host="arolsen-archives.org",
        endpoint="https://collections.arolsen-archives.org/en/search",
        access_method="Open online archive search & digitized document viewer",
        holdings="WWII persecution records, forced-labor cards, concentration camp files, IRO displaced-persons dossiers, and postwar emigration lists",
        aliases=("www.arolsen-archives.org", "collections.arolsen-archives.org"),
    ),
    # --- United States & Americas ---
    OpenArchiveAdapter(
        id="internet-archive-open",
        name="Internet Archive Open Books, Inside-Book FTS & Reverse Address OCR",
        regions=("us_general", "canada", "caribbean", "puerto_rico", "europe", "uk"),
        keywords=(
            "internet archive", "city directory", "county history", "gazetteer", "yearbook",
            "california", "new york", "pennsylvania", "massachusetts", "virginia", "maryland",
            "ohio", "illinois", "michigan", "wisconsin", "iowa", "missouri", "texas", "maine",
            "nova scotia", "ontario", "quebec", "puerto rico",
        ),
        host="archive.org",
        endpoint=(
            "https://archive.org/services/search/beta/page_production/?service_backend=fts "
            "(`genealogy open-archives ia-fulltext` / `ia-address`) & https://archive.org/advancedsearch.php"
        ),
        access_method="Open FTS inside-page OCR API, metadata JSON API & public JP2/PDF leaf scans (no login/PoW)",
        holdings="40M+ digitized North American & European city directories, county histories, gazetteers, census/NARA microfilm copies, and newspapers",
        notes="`advancedsearch.php` searches item metadata only; use `ia-fulltext` or `ia-address` to search inside page OCR.",
        aliases=("www.archive.org",),
    ),
    OpenArchiveAdapter(
        id="loc-chronicling-america",
        name="Library of Congress — Chronicling America Open JSON API",
        regions=("us_general", "puerto_rico"),
        keywords=("chronicling america", "library of congress", "loc", "historic newspaper", "us newspaper"),
        host="www.loc.gov",
        endpoint="https://www.loc.gov/collections/chronicling-america/?fo=json&q=<query> & https://www.loc.gov/item/<id>/?fo=json",
        access_method="Open official JSON API & public-domain newspaper PDF/JP2 scans (if Cloudflare-challenged, use `sanborn`, `loc-labs`, or `american-stories`)",
        holdings="Historic US & Puerto Rico digitized newspapers (1756-1963) with full-text OCR & downloadable page scans",
        aliases=("loc.gov",),
    ),
    OpenArchiveAdapter(
        id="loc-sanborn-s3",
        name="Library of Congress Sanborn Fire Insurance Maps (AWS Open Data S3)",
        regions=("us_general", "puerto_rico"),
        keywords=(
            "sanborn", "fire insurance", "city map", "street map", "ward", "block",
            "new york", "massachusetts", "illinois", "indiana", "iowa", "ohio", "pennsylvania",
            "california", "virginia", "maryland", "michigan", "wisconsin", "missouri", "texas",
        ),
        host="loc-sanborn-maps.s3.us-west-2.amazonaws.com",
        endpoint="https://loc-sanborn-maps.s3.us-west-2.amazonaws.com/metadata.csv (`genealogy open-archives sanborn`)",
        access_method="Zero-Cloudflare AWS Open Data S3 metadata CSV & direct JPEG sheet listing (no key required)",
        holdings="50,600+ historic U.S. Sanborn Fire Insurance Map volumes (~440k street/lot-level JPEG sheets)",
    ),
    OpenArchiveAdapter(
        id="loc-labs-open-data",
        name="Library of Congress LC Labs Open Data Packages (Directories & Books)",
        regions=("us_general", "puerto_rico"),
        keywords=(
            "lc labs", "telephone directory", "city directory", "digitized books", "stereographs",
            "library of congress", "new york", "brooklyn", "boston", "chicago", "philadelphia",
        ),
        host="data.labs.loc.gov",
        endpoint="https://data.labs.loc.gov/packages/ (`genealogy open-archives loc-labs`)",
        access_method="Zero-Cloudflare open CSV metadata packages (no key required)",
        holdings="3,500+ digitized U.S. telephone directory reels (1891-1988), U.S. city directory holdings, 90k digitized books, and 39k stereographs",
    ),
    OpenArchiveAdapter(
        id="harvard-american-stories",
        name="Harvard AmericanStories (Chronicling America OCR 1770-1964)",
        regions=("us_general", "puerto_rico"),
        keywords=("american stories", "chronicling america", "historic newspaper", "us newspaper", "obituary"),
        host="huggingface.co",
        endpoint="https://huggingface.co/datasets/dell-research-harvard/AmericanStories (`genealogy open-archives american-stories`)",
        access_method="Zero-Cloudflare Hugging Face open dataset (CC-BY-4.0 yearly tarballs; inspect size with `--list-years`)",
        holdings="~20M layout-parsed Chronicling America public-domain U.S. newspaper pages (1770-1964) searchable locally offline",
    ),
    OpenArchiveAdapter(
        id="us-census-1940-open",
        name="Transcription Collective — Open 1940 U.S. Census (CC BY 4.0) & NARA T627 S3 Scans",
        regions=("us_general",),
        keywords=(
            "1940 census", "us census", "united states census", "census 1940",
            "t627", "nara 1940", "transcription collective", "federal census",
        ),
        host="nara-1940-census.s3.us-east-2.amazonaws.com",
        endpoint="https://huggingface.co/datasets/trans-co/us-census (`genealogy open-archives us-census-1940`) & https://nara-1940-census.s3.us-east-2.amazonaws.com/<page>",
        access_method="Open CC-BY-4.0 per-state Parquet readings (48 states + DC) + direct unauthenticated public-domain NARA T627 S3 JPEG scans",
        holdings="Full-count 1940 U.S. Census (131.8M deduplicated people across 3.71M pages, 48 states + DC; excludes AK/HI/PR/territories) with 1935 residence, occupation, wages, and direct primary scan URLs",
        notes="PP-OCR machine readings (~92% exact name agreement; lead-only). Always open/download the NARA S3 scan URL before citing or patching.",
    ),
    OpenArchiveAdapter(
        id="us-census-1950-open",
        name="U.S. National Archives — Open 1950 U.S. Census Search API & IIIF Scans",
        regions=("us_general", "puerto_rico"),
        keywords=(
            "1950 census", "us census", "united states census", "census 1950",
            "nara 1950", "1950census", "federal census", "puerto rico",
        ),
        host="1950census.archives.gov",
        endpoint="https://1950census.archives.gov/api/search (`genealogy open-archives us-census-1950`) & IIIF full-res scans",
        access_method="Open official NARA JSON name-index API + direct unauthenticated IIIF JPEG scans (zero Cloudflare, covers all states + DC + Puerto Rico/territories)",
        holdings="Official 1950 U.S. Census schedules & machine-assisted name transcriptions across all 50 states, D.C., Puerto Rico, and territories",
        notes="Search API uses automated OCR/transcription leads; always inspect/download the IIIF primary JPEG scan (`--fetch-scan`) before citing or patching.",
    ),
    OpenArchiveAdapter(
        id="ma-digital-commonwealth",
        name="Digital Commonwealth — Massachusetts Open Collections JSON API",
        regions=("us_general", "massachusetts"),
        keywords=("massachusetts", "boston", "salem", "worcester", "plymouth", "digital commonwealth", "new england"),
        host="www.digitalcommonwealth.org",
        endpoint="https://www.digitalcommonwealth.org/search.json?q=<query>",
        access_method="Open Blacklight JSON API & IIIF public-domain images (no login/PoW)",
        holdings="Massachusetts municipal archives, directories, photographs, maps, and town records",
        aliases=("digitalcommonwealth.org",),
    ),
    OpenArchiveAdapter(
        id="mo-sos-death-certificates",
        name="Missouri Secretary of State — Digital Death Certificates (1910-1975)",
        regions=("us_general", "missouri"),
        keywords=("missouri", "st louis", "kansas city", "death certificate", "sos mo"),
        host="s1.sos.mo.gov",
        endpoint="https://s1.sos.mo.gov/Records/Archives/ArchivesMvc/DeathCertificates",
        access_method="Open public index & direct public-domain Missouri death certificate PDF scans (no login)",
        holdings="Official statewide Missouri death certificates 1910-1975 naming parents, birthplaces, informants, and burial places",
    ),
    OpenArchiveAdapter(
        id="ga-archives-vault",
        name="Georgia Archives Virtual Vault (CONTENTdm JSON & IIIF)",
        regions=("us_general", "georgia"),
        keywords=("georgia", "atlanta", "savannah", "gadeaths", "georgia archives"),
        host="vault.georgiaarchives.org",
        endpoint="https://vault.georgiaarchives.org/digital/bl/dmwebservices/index.php & /digital/iiif/<alias>/<ptr>/full/full/0/default.jpg",
        access_method="Open CONTENTdm JSON API & direct IIIF JPEG downloads (no login/PoW)",
        holdings="Georgia death certificates (1919-1943), county deeds/wills, and historical photographs",
    ),
    OpenArchiveAdapter(
        id="nara-catalog-api",
        name="U.S. National Archives (NARA) Catalog API",
        regions=("us_general", "puerto_rico"),
        keywords=("nara", "national archives", "pension", "naturalization", "passenger", "draft", "federal"),
        host="catalog.archives.gov",
        endpoint="https://catalog.archives.gov/api/v2/records/search?q=<query>",
        access_method="Open official JSON catalog API & digitized federal record scans",
        holdings="NARA archival descriptions, digitized military/pension/naturalization/immigration files, and microfilm metadata",
    ),
    OpenArchiveAdapter(
        id="hathitrust-bib-api",
        name="HathiTrust Bibliographic JSON API",
        regions=("us_general", "europe"),
        keywords=("hathitrust", "bibliographic", "oclc", "lccn"),
        host="catalog.hathitrust.org",
        endpoint="https://catalog.hathitrust.org/api/volumes/brief/<id_type>/<id>.json",
        access_method="Open official Bibliographic JSON API (ONLY `/api/volumes/` is open; HTML `/Record/` and `babel.hathitrust.org` are HTTP-403 gated)",
        holdings="Bibliographic metadata, OCLC/LCCN/ISBN volume lookups, and public-domain rights checks for historical books & directories",
    ),
    OpenArchiveAdapter(
        id="msa-maryland-online",
        name="Archives of Maryland Online (MSA)",
        regions=("us_general", "maryland"),
        keywords=("maryland", "anne arundel", "baltimore", "colonial maryland"),
        host="msa.maryland.gov",
        endpoint="https://msa.maryland.gov/megafile/msa/speccol/sc2900/sc2908/html/",
        access_method="Open direct PDFs & HTML volumes (no login/PoW)",
        holdings="Colonial & state Maryland probate, land, testamentary, assembly, and provincial court volumes",
    ),
    OpenArchiveAdapter(
        id="ohio-memory-open",
        name="Ohio Memory Digital Collections",
        regions=("us_general", "ohio"),
        keywords=("ohio", "columbus", "cincinnati", "cleveland", "ohiomemory"),
        host="ohiomemory.org",
        endpoint="https://ohiomemory.org/digital/collection/<coll>/id/<id>",
        access_method="Open CONTENTdm HTTP/IIIF item metadata & scans",
        holdings="Digitized Ohio historical newspapers, county directories, and archival photographs",
        aliases=("www.ohiomemory.org",),
    ),
    OpenArchiveAdapter(
        id="ufdc-dloc-caribbean",
        name="UFDC / Digital Library of the Caribbean (dLOC)",
        regions=("caribbean", "puerto_rico", "us_general"),
        keywords=("ufdc", "dloc", "caribbean", "puerto rico", "cuba", "haiti", "jamaica", "florida"),
        host="ufdcimages.uflib.ufl.edu",
        endpoint="https://www.dloc.com/ & https://ufdcimages.uflib.ufl.edu/UF/...",
        access_method="Open HTTP METS XML, page OCR text, and native JP2 scans",
        holdings="Digitized 19th- and early-20th-century Puerto Rican, Caribbean, and Florida newspapers, gazettes, and directories",
        aliases=("ufdc.ufl.edu", "www.ufdc.ufl.edu"),
    ),
    OpenArchiveAdapter(
        id="nyc-historical-vital-records",
        name="NYC Municipal Archives — Historical Vital Records & Free Indexes",
        regions=("us_general", "new_york"),
        keywords=("new york", "nyc", "manhattan", "brooklyn", "bronx", "queens", "staten island", "vital records", "birth", "death", "marriage"),
        host="a860-historicalvitalrecords.nyc.gov",
        endpoint="https://a860-historicalvitalrecords.nyc.gov/ & https://www.nyc.gov/site/records/historical-records/historical-vital-records.page",
        access_method="Open digitized NYC birth, death, and marriage certificates & free municipal indexes (1855-1949; no subscription)",
        holdings="11.6M+ digitized New York City historical vital certificates with certificate numbers, marriage partners, and parent details",
        aliases=("historicalvitalrecords.nyc.gov",),
    ),
    OpenArchiveAdapter(
        id="enslaved-and-last-seen-open",
        name="Enslaved.org & Last Seen: Finding Family After Slavery",
        regions=("us_general", "african_american", "caribbean"),
        keywords=("enslaved", "freedmen", "african american", "1870", "information wanted", "emancipation", "slavery", "reconstruction"),
        host="enslaved.org",
        endpoint="https://enslaved.org/ & https://informationwanted.org/",
        access_method="Open linked-data person/event search (Enslaved.org) & searchable post-emancipation newspaper 'Information Wanted' ads (Last Seen)",
        holdings="Documented records of enslaved & liberated people across the Americas, plus thousands of Reconstruction-era family reunification ads naming pre-1870 relatives and locations",
        aliases=("informationwanted.org", "www.informationwanted.org"),
    ),
    OpenArchiveAdapter(
        id="queensland-open-archives",
        name="Queensland State Archives — Open Genealogical Name Indexes",
        regions=("australia", "oceania"),
        keywords=("australia", "queensland", "brisbane", "immigration", "passenger", "convict", "electoral", "oceania"),
        host="data.qld.gov.au",
        endpoint="https://www.data.qld.gov.au/organization/queensland-state-archives & https://www.archivessearch.qld.gov.au/",
        access_method="Open CKAN CSV/JSON datasets (100+ archival name indexes) & public archival catalog",
        holdings="Open downloadable Queensland immigration lists, assisted passenger indexes, probate/intestacy indexes, land records, and institutional registers",
        aliases=("www.data.qld.gov.au", "archivessearch.qld.gov.au", "www.archivessearch.qld.gov.au"),
    ),
    OpenArchiveAdapter(
        id="brazil-museu-imigracao",
        name="Museu da Imigracao do Estado de Sao Paulo — Acervo Digital",
        regions=("brazil", "south_america", "italy", "portugal", "spain", "germany"),
        keywords=("brazil", "brasil", "sao paulo", "santos", "hospedaria", "imigracao"),
        host="acervodigital.museudaimigracao.org.br",
        endpoint="https://acervodigital.museudaimigracao.org.br/",
        access_method="Open HTTP digital archive catalog & passenger/hostel register scans (`<= 1 req/s`)",
        holdings="Hospedaria de Imigrantes de Sao Paulo landing books, Santos ship manifests, and immigrant registrations",
    ),
    # --- Italy ---
    OpenArchiveAdapter(
        id="atto-italian-historical-atlas",
        name="Atto Italian Historical Atlas (1563-2026) & Parrocchie Directory",
        regions=("italy", "southern_italy", "calabria", "campania", "sicily", "piemonte", "lombardia", "veneto"),
        keywords=("italy", "italian", "comuni soppressi", "parrocchie", "antenati", "liste di leva", "paternita", "calabria", "campania", "sicily", "napoli", "reggio"),
        host="youratto.com",
        endpoint="https://youratto.com/",
        access_method="Open web pre-flight lookup for Italian comuni soppressi (merged/renamed towns), province shifts, and parish pointers before querying Portale Antenati",
        holdings="Historical Italian municipal jurisdictions (1563-2026) and parish pointers; pair with paternita/maternita ('fu'/'di') verification, baptism margin-note checks, and Liste di Leva military fallback",
        aliases=("www.youratto.com",),
    ),
    OpenArchiveAdapter(
        id="antenati-iiif-cli",
        name="Portale Antenati — Italian State Archives Open IIIF",
        regions=("italy", "campania", "calabria", "sicily", "liguria", "puglia", "piemonte", "lombardia", "toscana", "veneto"),
        keywords=(
            "antenati", "italy", "italia", "stato civile", "nati", "matrimoni", "morti", "processetti",
            "napoli", "reggio calabria", "palermo", "genova", "torino", "milano", "firenze", "venezia", "bari",
        ),
        host="antenati.cultura.gov.it",
        endpoint="`genealogy antenati search|manifest|fetch|acquire` (IIIF + Referer header)",
        access_method="Open IIIF via `genealogy antenati` CLI",
        holdings="Digitized Italian civil registration (Napoleonic, Restoration, and post-1866 Stato Civile + Allegati/Processetti)",
    ),
    OpenArchiveAdapter(
        id="salerno-liste-di-leva",
        name="Archivio di Stato di Salerno — Open Liste di Leva",
        regions=("italy", "campania"),
        keywords=("campania", "cilento", "amalfi", "liste di leva"),
        host="assa.cultura.gov.it",
        endpoint="https://assa.cultura.gov.it/vistadb/listeleva.php (`genealogy open-archives italy-leva --archive salerno`)",
        access_method="Open HTTP search table (`<= 1 req/s` polite lock)",
        holdings="548,000+ provincial military conscription entries naming birth date, comune, father, and mother's maiden surname",
    ),
    OpenArchiveAdapter(
        id="cosenza-postercosenza",
        name="Archivio di Stato di Cosenza — PosterCosenza Liste di Leva",
        regions=("italy", "calabria"),
        keywords=("cosenza", "calabria", "postercosenza", "liste di leva"),
        host="postercosenza.cultura.gov.it",
        endpoint="https://postercosenza.cultura.gov.it/ricerca-anagrafica/ (`genealogy open-archives italy-leva --archive cosenza`)",
        access_method="Open HTTP anagrafica query (`<= 1 req/s` polite lock)",
        holdings="Calabrian military conscription & civil index entries naming birth town, year, father, and mother",
    ),
    OpenArchiveAdapter(
        id="cognomix-surname-triangulate",
        name="Cognomix Multi-Surname Commune Triangulation",
        regions=("italy",),
        keywords=("cognomix", "italy", "italia", "comune", "triangulate"),
        host="www.cognomix.it",
        endpoint="`genealogy open-archives cognomix-triangulate --surnames S1,S2 --region REG --province PROV`",
        access_method="Open HTTP commune-level surname distribution pages (`<= 1 req/s`; lead-generation only)",
        holdings="Commune-level surname distributions across all 20 Italian regions and ~8,000 comuni",
        aliases=("cognomix.it",),
    ),
    OpenArchiveAdapter(
        id="italian-parish-records-open",
        name="ItalianParishRecords.org Open Parish & Civil Indexes",
        regions=("italy", "sicily", "calabria", "campania"),
        keywords=("italianparishrecords", "sicily", "sicilia", "parrocchia"),
        host="www.italianparishrecords.org",
        endpoint="https://www.italianparishrecords.org/",
        access_method="Open static HTML town directory + public index spreadsheets/PDFs",
        holdings="Volunteer-transcribed parish & civil register indexes for Italian and Sicilian municipalities",
        aliases=("italianparishrecords.org",),
    ),
    OpenArchiveAdapter(
        id="internet-culturale-italy",
        name="Internet Culturale & Biblioteca Digitale Italiana (BEIC)",
        regions=("italy",),
        keywords=("internetculturale", "beic", "italian library", "manoscritti"),
        host="www.internetculturale.it",
        endpoint="https://www.internetculturale.it/ & https://www.beic.it/",
        access_method="Open Italian union library catalog & digitized books/periodicals",
        holdings="Historical Italian books, manuscripts, maps, almanacs, and regional periodicals",
        aliases=("internetculturale.it", "www.beic.it", "beic.it"),
    ),
    # --- Germany ---
    OpenArchiveAdapter(
        id="landesarchiv-bw-ofs21",
        name="State Archives of Baden-Wuerttemberg (OFS21)",
        regions=("germany", "baden", "wuerttemberg"),
        keywords=("baden", "wuerttemberg", "wurttemberg", "stuttgart", "karlsruhe", "freiburg", "standesbuecher"),
        host="www2.landesarchiv-bw.de",
        endpoint="https://www2.landesarchiv-bw.de/ofs21/ & https://www.landesarchiv-bw.de/plink/?f=<id>",
        access_method="Open HTTP Lucene search & Public Domain JPEG scans (no login/PoW)",
        holdings="Baden civil church-book duplicates (Standesbuecher 1810-1870), emigration files, village estate inventories, and maps",
        aliases=("www.landesarchiv-bw.de", "landesarchiv-bw.de"),
    ),
    OpenArchiveAdapter(
        id="bsb-mdz-iiif-ocr",
        name="Bavarian State Library (BSB / MDZ) Open IIIF & OCR API",
        regions=("germany", "bavaria", "prussia"),
        keywords=("bavaria", "bayern", "munich", "muenchen", "prussia", "preussen", "rangliste", "bsb", "mdz"),
        host="api.digitale-sammlungen.de",
        endpoint="https://api.digitale-sammlungen.de/iiif/presentation/v2/<bsb_id>/manifest & /ocr/<bsb_id>/<page>",
        access_method="Open IIIF v2/v3 & ALTO/JSON OCR API (use `api.digitale-sammlungen.de`; NEVER hit Anubis-gated `www.digitale-sammlungen.de`)",
        holdings="Digitized German historical books, Prussian Ranglisten (1869-1899), city directories, gazetteers, and manuscripts",
    ),
    OpenArchiveAdapter(
        id="k10plus-sru",
        name="K10plus German Library Union Catalog (SRU XML API)",
        regions=("germany", "prussia", "bavaria", "saxony_anhalt", "lower_saxony", "westphalia"),
        keywords=("k10plus", "germany", "adressbuch", "ortssippenbuch", "ortsfamilienbuch"),
        host="sru.k10plus.de",
        endpoint="https://sru.k10plus.de/opac-de-627",
        access_method="Open SRU/XML bibliographic catalog query (no PoW)",
        holdings="German academic/state library holdings & shelfmarks for historical directories, yearbooks, and local family books",
    ),
    OpenArchiveAdapter(
        id="compgen-digibib-iiif",
        name="CompGen DigiBib Open REST & IIIF API",
        regions=("germany", "prussia", "saxony_anhalt", "westphalia"),
        keywords=("digibib", "compgen", "adressbuch", "adressbuecher", "magdeburg", "ofb", "ortssippenbuch", "ortsfamilienbuch"),
        host="www.digibib.genealogy.net",
        endpoint="https://www.digibib.genealogy.net/viewer/api/v1/records/list & /viewer/api/v1/records/<id>/manifest/",
        access_method="Open REST & IIIF v2/v3 API (query `/viewer/api/v1/` JSON/IIIF directly)",
        holdings="Digitized German historical city and regional address books (Adressbuecher)",
        aliases=("digibib.genealogy.net",),
    ),
    OpenArchiveAdapter(
        id="compgen-des-files",
        name="CompGen DES Indexed Databases & Scan Files",
        regions=("germany", "prussia", "saxony_anhalt", "westphalia"),
        keywords=("compgen", "verlustlisten", "casualty list", "adressbuch"),
        host="des.genealogy.net",
        endpoint="https://des.genealogy.net/search/allProjects & https://files.genealogy.net/DES/<volume>/<file>.jpg",
        access_method="Open HTTP search across 1,000+ volunteer-indexed German projects & direct JPEG scans",
        holdings="WWI Austro-German Verlustlisten (casualty rolls), indexed German city directories, and civil/church transcriptions",
        aliases=("files.genealogy.net",),
    ),
    OpenArchiveAdapter(
        id="lagis-hessen-api",
        name="LAGIS Hessen & Arcinsys Hessen Digitalisate",
        regions=("germany", "hessen"),
        keywords=("hessen", "kassel", "marburg", "darmstadt", "wiesbaden", "lagis", "arcinsys"),
        host="www.lagis-hessen.de",
        endpoint="https://www.lagis-hessen.de/de/api/gsearch/sn/lagis?suchbegriff=<query> & https://digitalisate-he.arcinsys.de/",
        access_method="Open HTTP JSON search API & public-domain Arcinsys JPEG scans",
        holdings="Hessische Auswanderer (222k+ emigrants), Historisches Ortslexikon, and Hessian civil registration (Personenstandsregister)",
        aliases=("lagis-hessen.de", "digitalisate-he.arcinsys.de", "arcinsys.hessen.de"),
    ),
    OpenArchiveAdapter(
        id="arcinsys-niedersachsen",
        name="Arcinsys Niedersachsen & GWLB Hannover Digital Collections",
        regions=("germany", "lower_saxony"),
        keywords=("niedersachsen", "lower saxony", "hannover", "hanover", "braunschweig", "oldenburg", "osnabrueck"),
        host="www.arcinsys.niedersachsen.de",
        endpoint="https://www.arcinsys.niedersachsen.de/ & https://digitale-sammlungen.gwlb.de/",
        access_method="Open HTTP archival finding aids & public-domain JPEG/METS/IIIF digitalisate",
        holdings="Lower Saxony State Archives (Hannover, Oldenburg, Wolfenbuettel, Osnabrueck, Stade, Aurich) & GWLB historical volumes",
        aliases=(
            "arcinsys.niedersachsen.de",
            "www.arcinsys-digitalisate.niedersachsen.de",
            "arcinsys-digitalisate.niedersachsen.de",
            "digitale-sammlungen.gwlb.de",
        ),
    ),
    OpenArchiveAdapter(
        id="lasa-sachsen-anhalt-opensearch",
        name="Landesarchiv Sachsen-Anhalt (LASA OpenSearch)",
        regions=("germany", "saxony_anhalt", "prussia"),
        keywords=("sachsen-anhalt", "saxony-anhalt", "magdeburg", "merseburg", "dessau", "lasa"),
        host="recherche.landesarchiv.sachsen-anhalt.de",
        endpoint="https://recherche.landesarchiv.sachsen-anhalt.de/",
        access_method="Open HTTP Atom/OpenSearch archival finding-aid catalog",
        holdings="Saxony-Anhalt state archival catalogs covering civil duplicates, court/estate files, and manorial rolls",
    ),
    OpenArchiveAdapter(
        id="bundesarchiv-invenio",
        name="German Federal Archives — Invenio",
        regions=("germany", "prussia"),
        keywords=("bundesarchiv", "invenio", "federal archives", "reichsmarine", "wehrmacht", "german military"),
        host="invenio.bundesarchiv.de",
        endpoint="https://invenio.bundesarchiv.de/",
        access_method="Open online archival catalog & selected free digitized federal/military dossiers",
        holdings="German Federal Archives descriptions and digitized government, imperial navy, military, and biographical files",
    ),
    OpenArchiveAdapter(
        id="archive-nrw",
        name="North Rhine-Westphalia Archives Portal (Archive in NRW)",
        regions=("germany", "westphalia", "rhineland"),
        keywords=("north rhine-westphalia", "nordrhein-westfalen", "nrw", "westphalia", "westfalen", "rhineland", "cologne", "koeln", "duesseldorf", "muenster", "detmold"),
        host="www.archive.nrw.de",
        endpoint="https://www.archive.nrw.de/",
        access_method="Open state & municipal archival portal and digitized civil-registration death registers (Sterberegister)",
        holdings="Digitized NRW civil death registers (1874-1938), church-book duplicates, and state/municipal archive finding aids",
        aliases=("archive.nrw.de",),
    ),
    # --- Austria ---
    OpenArchiveAdapter(
        id="anno-austria-newspapers",
        name="ANNO — Austrian Newspapers Online & ONB Digital",
        regions=("austria", "europe", "hungary", "czechia", "croatia", "slovenia", "poland"),
        keywords=("austria", "oesterreich", "vienna", "wien", "hapsburg", "austro-hungarian", "anno", "onb", "graz", "innsbruck", "salzburg", "trieste", "bohemia", "galicia"),
        host="anno.onb.ac.at",
        endpoint="https://anno.onb.ac.at/ & https://onb.digital/",
        access_method="Open full-text newspaper search, page scans, and ONB IIIF digital collections",
        holdings="Millions of digitized newspaper, official gazette, and directory pages from Austria and the former Austro-Hungarian Empire (1568-1950s)",
        aliases=("onb.digital", "www.onb.digital"),
    ),
    # --- Netherlands & Belgium ---
    OpenArchiveAdapter(
        id="openarchieven-nl-be",
        name="Open Archives (OpenArchieven) — Dutch & Belgian Genealogy Aggregator & API",
        regions=("netherlands", "belgium"),
        keywords=("netherlands", "dutch", "belgium", "flemish", "openarchieven", "burgerlijke stand", "dtb"),
        host="www.openarchieven.nl",
        endpoint="https://www.openarchieven.nl/ & https://api.openarchieven.nl/1.1/records/search.json",
        access_method="Open REST/JSON search API (A2A genealogy records) & direct links to provincial/municipal scans",
        holdings="Aggregated Dutch & Belgian civil registration (Burgerlijke Stand), pre-1811 church registers (DTB), population registers, and notarial acts",
        aliases=("openarchieven.nl", "api.openarchieven.nl"),
    ),
    OpenArchiveAdapter(
        id="wiewaswie-netherlands",
        name="WieWasWie & National Archives of the Netherlands",
        regions=("netherlands",),
        keywords=("wiewaswie", "netherlands", "dutch", "nationaal archief", "rotterdam", "utrecht", "the hague", "groningen", "friesland", "zeeland"),
        host="www.wiewaswie.nl",
        endpoint="https://www.wiewaswie.nl/en/ & https://www.nationaalarchief.nl/en/research",
        access_method="Open searchable person indexes, VOC/colonial muster rolls, and linked archival scans",
        holdings="Dutch civil births/marriages/deaths, parish books, population registers, military service, and colonial/emigration indexes",
        aliases=("wiewaswie.nl", "www.nationaalarchief.nl", "nationaalarchief.nl"),
    ),
    OpenArchiveAdapter(
        id="delpher-amsterdam-nl",
        name="Delpher Dutch Historical Press & Amsterdam City Archives",
        regions=("netherlands",),
        keywords=("delpher", "amsterdam", "dutch newspaper", "kranten", "bevolkingsregister"),
        host="www.delpher.nl",
        endpoint="https://www.delpher.nl/ & https://archief.amsterdam/",
        access_method="Open full-text OCR newspaper/book search & Amsterdam municipal population/notarial scan viewers",
        holdings="Centuries of Dutch newspapers/books/periodicals (Delpher) plus Amsterdam population registers, baptism/marriage/burial indexes, and notarial deeds",
        aliases=("delpher.nl", "archief.amsterdam"),
    ),
    OpenArchiveAdapter(
        id="agatha-belgium",
        name="State Archives of Belgium (AGATHA) & KBR Belgica",
        regions=("belgium",),
        keywords=("belgium", "belgie", "belgique", "flanders", "wallonia", "brussels", "antwerp", "ghent", "liege", "bruges", "agatha", "belgica"),
        host="agatha.arch.be",
        endpoint="https://agatha.arch.be/en/ & https://www.kbr.be/en/",
        access_method="Open person index search & KBR Belgica digital library (free State Archives account required to open parish/civil scan images)",
        holdings="Belgian parish registers, civil registration acts,searchable person indexes, and Royal Library of Belgium historical press/maps",
        notes="Person search and Belgica library are open; viewing parish/civil image frames on AGATHA requires signing into a free account.",
        aliases=("www.kbr.be", "kbr.be"),
    ),
    # --- Nordic Countries (Denmark, Norway, Sweden, Finland, Iceland) ---
    OpenArchiveAdapter(
        id="arkivalieronline-denmark",
        name="Danish National Archives (Arkivalieronline) & Royal Danish Library",
        regions=("denmark", "scandinavia"),
        keywords=("denmark", "danish", "danmark", "copenhagen", "jutland", "schleswig", "rigsarkivet", "arkivalieronline", "kirkeboger", "folketalling"),
        host="www.rigsarkivet.dk",
        endpoint="https://www.rigsarkivet.dk/arkivalieronline/ & https://www.kb.dk/en/find-materials/collections",
        access_method="Open unauthenticated church-book, census, probate & military image viewers",
        holdings="Digitized Danish parish registers (Kirkeboger), censuses (1787-1940), probate protocols, military levying rolls, and Royal Library newspapers/maps",
        aliases=("rigsarkivet.dk", "arkivalieronline.dk", "www.arkivalieronline.dk", "www.kb.dk", "kb.dk"),
    ),
    OpenArchiveAdapter(
        id="digitalarkivet-norway",
        name="National Archives of Norway (Digitalarkivet) & National Library",
        regions=("norway", "scandinavia"),
        keywords=("norway", "norwegian", "norge", "oslo", "bergen", "trondheim", "stavanger", "digitalarkivet", "kirkeboker", "bygdebok"),
        host="www.digitalarkivet.no",
        endpoint="https://www.digitalarkivet.no/en/ & https://www.nb.no/",
        access_method="Open searchable transcribed censuses/parish records, IIIF image viewers & REST APIs",
        holdings="Complete Norwegian censuses, digitized Lutheran parish books, probate registers, emigrant protocols, and National Library local histories (bygdeboker)",
        notes="Digitalarkivet is globally open; some National Library (`nb.no`) books have Norwegian IP restrictions.",
        aliases=("digitalarkivet.no", "media.digitalarkivet.no", "www.nb.no", "nb.no"),
    ),
    OpenArchiveAdapter(
        id="riksarkivet-sweden",
        name="National Archives of Sweden (Digital Research Room) & Historical Press",
        regions=("sweden", "scandinavia"),
        keywords=("sweden", "swedish", "sverige", "stockholm", "gothenburg", "goteborg", "malmo", "smaland", "skane", "riksarkivet", "husforhorslangder"),
        host="sok.riksarkivet.se",
        endpoint="https://sok.riksarkivet.se/digitala-forskarsalen & https://tidningar.kb.se/ & https://www.alvin-portal.org/",
        access_method="Open free parish/household-examination viewers, NAD/IIIF APIs, and historical Swedish newspapers",
        holdings="Free digitized Swedish church books, household examination rolls (Husforhorslangder), censuses, estate inventories (Bouppteckningar), and older Swedish newspapers",
        aliases=("riksarkivet.se", "www.riksarkivet.se", "tidningar.kb.se", "www.alvin-portal.org", "alvin-portal.org"),
    ),
    OpenArchiveAdapter(
        id="astia-finna-finland",
        name="National Archives of Finland (Astia), Finna & National Library Digital Press",
        regions=("finland", "scandinavia"),
        keywords=("finland", "finnish", "suomi", "helsinki", "turku", "viipuri", "karelia", "ostrobothnia", "astia", "finna", "kansalliskirjasto", "sshy"),
        host="astia.narc.fi",
        endpoint="https://astia.narc.fi/ & https://api.finna.fi/v1/search & https://digi.kansalliskirjasto.fi/ & https://www.sukuhistoria.fi/sshy/index_eng.htm",
        access_method="Open digitized church/communion books, Finna REST API, and full-text Finnish/Swedish historical newspapers",
        holdings="Finnish Lutheran & Orthodox parish books, communion rolls (Rippikirjat), tax/court records, historical newspapers, and SSHY free parish scans",
        aliases=("www.finna.fi", "finna.fi", "api.finna.fi", "digi.kansalliskirjasto.fi", "www.sukuhistoria.fi", "sukuhistoria.fi"),
    ),
    OpenArchiveAdapter(
        id="manntal-timarit-iceland",
        name="Icelandic Census Database (Manntal.is) & Timarit.is Newspapers",
        regions=("iceland", "scandinavia"),
        keywords=("iceland", "icelandic", "reykjavik", "manntal", "timarit", "faroe", "greenland"),
        host="manntal.is",
        endpoint="https://manntal.is/ & https://timarit.is/",
        access_method="Open searchable patronymic census database & full-text North Atlantic historical newspapers",
        holdings="Searchable Icelandic censuses (1703-1920) and digitized newspapers/periodicals from Iceland, Greenland, and the Faroe Islands",
        aliases=("www.manntal.is", "timarit.is", "www.timarit.is"),
    ),
    # --- United Kingdom & Ireland ---
    OpenArchiveAdapter(
        id="nationalarchives-uk-discovery",
        name="UK National Archives (Discovery) & British History Online",
        regions=("uk", "england", "cymru"),
        keywords=("england", "united kingdom", "london", "yorkshire", "devon", "somerset", "essex", "suffolk", "norfolk", "kent", "pcc will", "prerogative court"),
        host="discovery.nationalarchives.gov.uk",
        endpoint="https://discovery.nationalarchives.gov.uk/ & https://www.british-history.ac.uk/ & https://www.thelondonarchives.org/",
        access_method="Open UK archival catalog, British History Online primary texts, and selected free downloadable digital microfilms",
        holdings="PCC wills (PROB 11), military/naval service descriptions, merchant seamen, naturalizations, Victoria County Histories, and London Archives catalog",
        aliases=("www.british-history.ac.uk", "british-history.ac.uk", "www.thelondonarchives.org", "thelondonarchives.org"),
    ),
    OpenArchiveAdapter(
        id="nls-scotland-digital",
        name="National Library of Scotland — Digital Gallery & Historic Maps",
        regions=("uk", "scotland"),
        keywords=("scotland", "scottish", "edinburgh", "glasgow", "aberdeen", "dundee", "highlands", "lanarkshire", "ayrshire"),
        host="digital.nls.uk",
        endpoint="https://digital.nls.uk/ & https://maps.nls.uk/",
        access_method="Open digitized Scottish post-office directories, gazetteers, chapbooks & high-resolution Ordnance Survey maps",
        holdings="850+ Scottish Post Office directories (1773-1911), military lists, clan/local histories, and georeferenced British parish/townland maps",
        notes="For statutory Scottish BMD registers (1855+) and Old Parish Registers, use a signed-in browser on `scotlandspeople.gov.uk`.",
        aliases=("maps.nls.uk",),
    ),
    OpenArchiveAdapter(
        id="nlw-cymru-digital",
        name="Llyfrgell Genedlaethol Cymru (Welsh Probate Wills & Newspapers Online)",
        regions=("uk", "cymru"),
        keywords=("welsh", "cymru", "cardiff", "swansea", "monmouthshire", "glamorgan", "carmarthenshire", "pembrokeshire", "llgc"),
        host="www.llgc.org.uk",
        endpoint="https://www.llgc.org.uk/ & https://papuraunewydd.llgc.org.uk/",
        access_method="Open free digitized pre-1858 Welsh probate wills, tithe maps & full-text Welsh Newspapers Online (up to 1919)",
        holdings="Over 190,000 digitized pre-1858 Welsh diocesan wills/inventories, 1.1M+ Welsh newspaper pages, and parish tithe apportionment maps",
        aliases=("llgc.org.uk", "papuraunewydd.llgc.org.uk", "archifau.llgc.org.uk"),
    ),
    OpenArchiveAdapter(
        id="proni-ulster-records",
        name="Public Record Office (PRONI — Ulster Online Records)",
        regions=("uk", "ulster", "ireland"),
        keywords=("ulster", "belfast", "antrim", "down", "armagh", "derry", "londonderry", "tyrone", "fermanagh", "proni"),
        host="www.nidirect.gov.uk",
        endpoint="https://www.nidirect.gov.uk/proni",
        access_method="Open searchable Ulster probate calendars, valuation revision books, street directories & freeholders' records",
        holdings="PRONI Will Calendars (1858-1965 with pre-1900 willbook images), Ulster Valuation Revision Books (1864-1933), and Belfast street directories",
        aliases=("nidirect.gov.uk", "apps.proni.gov.uk"),
    ),
    OpenArchiveAdapter(
        id="nationalarchives-ireland-genealogy",
        name="National Archives of Ireland — Census & Genealogy Portal",
        regions=("ireland",),
        keywords=("ireland", "irish", "cork", "galway", "limerick", "kerry", "mayo", "tipperary", "clare", "wexford", "donegal", "tithe applotment"),
        host="nationalarchives.ie",
        endpoint="https://nationalarchives.ie/collections/genealogy-website/ & https://catalogue.nli.ie/ & https://repository.dri.ie/",
        access_method="Open free 1901/1911 Irish census household returns, Tithe Applotment Books & Soldiers' Wills",
        holdings="Complete 1901 & 1911 Census of Ireland schedules, surviving 1821-1851 fragments, Tithe Applotment Books, Will Registers, and NLI/DRI catalogs",
        notes="Note: `civilrecords.irishgenealogy.ie` (which also added free 1864-1870 civil death register images in Dec 2026) and `registers.nli.ie` serve Cloudflare challenges to CLI HTTP clients; open those in a real browser.",
        aliases=("www.nationalarchives.ie", "census.nationalarchives.ie", "genealogy.nationalarchives.ie", "catalogue.nli.ie", "repository.dri.ie"),
    ),
    # --- France, Switzerland & Luxembourg ---
    OpenArchiveAdapter(
        id="francearchives-anom-mdh",
        name="FranceArchives, ANOM Overseas Civil Registers & Memoire des Hommes",
        regions=("france",),
        keywords=("france", "paris", "alsace", "lorraine", "normandy", "brittany", "bordeaux", "lyon", "marseille", "etat civil", "archives departementales", "anom"),
        host="francearchives.gouv.fr",
        endpoint="https://francearchives.gouv.fr/ & https://recherche-anom.culture.gouv.fr/ & https://www.memoiredeshommes.defense.gouv.fr/",
        access_method="Open national finding-aid portal linking departmental civil/parish archives, overseas civil registers, and military casualty/service files",
        holdings="National index to France departmental Etat Civil/parish scans, ANOM colonial civil registers, and WWI/military service dossiers",
        notes="BnF `gallica.bnf.fr` blocks automated HTTP clients with 403; open Gallica press/directories in a visible browser or via `archive.org`.",
        aliases=("recherche-anom.culture.gouv.fr", "www.memoiredeshommes.defense.gouv.fr", "memoiredeshommes.defense.gouv.fr"),
    ),
    OpenArchiveAdapter(
        id="e-rara-switzerland",
        name="Swiss Digital Collections (e-rara, e-periodica & Swiss Federal Archives)",
        regions=("switzerland",),
        keywords=("switzerland", "swiss", "schweiz", "suisse", "zurich", "zuerich", "bern", "basel", "geneva", "ticino", "vaud", "aargau"),
        host="www.e-rara.ch",
        endpoint="https://www.e-rara.ch/ & https://www.e-periodica.ch/ & https://www.bar.admin.ch/en/online-access",
        access_method="Open IIIF rare books/maps, Swiss regional historical/genealogical journals, and Federal Archives catalog",
        holdings="Digitized Swiss cantonal histories, directories, armorials, maps, journals, and federal emigration/citizenship finding aids",
        notes="`e-newspaperarchives.ch` blocks automated CLI requests (HTTP 403); inspect Swiss newspapers in a visible browser.",
        aliases=("e-rara.ch", "www.e-periodica.ch", "e-periodica.ch", "www.bar.admin.ch", "bar.admin.ch"),
    ),
    OpenArchiveAdapter(
        id="eluxemburgensia-luxembourg",
        name="National Library of Luxembourg — eluxemburgensia",
        regions=("luxembourg",),
        keywords=("luxembourg", "luxemburg", "eluxemburgensia"),
        host="eluxemburgensia.lu",
        endpoint="https://eluxemburgensia.lu/",
        access_method="Open digitized Luxembourg historical newspapers, censuses/directories & periodicals",
        holdings="Full-text searchable Luxembourg newspapers (1840s-1950s) and historical monographs; pair with `data.matricula-online.eu` for parish registers",
        aliases=("www.eluxemburgensia.lu",),
    ),
    # --- Spain & Portugal ---
    OpenArchiveAdapter(
        id="boe-gaceta-de-madrid",
        name="Agencia Estatal BOE — Gaceta de Madrid (1661-1959)",
        regions=("spain", "puerto_rico", "caribbean"),
        keywords=("spain", "espana", "madrid", "gaceta de madrid", "boe", "spanish gazette"),
        host="www.boe.es",
        endpoint="https://www.boe.es/buscar/gazeta.php",
        access_method="Open HTTP full-text search & direct Public Domain PDF downloads",
        holdings="Official Spanish Gazette (1661-1959) covering royal decrees, military/civil appointments, probate/court notices, and overseas territories",
        aliases=("boe.es",),
    ),
    OpenArchiveAdapter(
        id="pares-prensa-spain",
        name="PARES Spanish State Archives, Prensa Historica & Galiciana",
        regions=("spain",),
        keywords=("spain", "espana", "spanish", "galicia", "asturias", "andalusia", "catalonia", "basque", "canary islands", "sevilla", "barcelona", "pares", "galiciana"),
        host="pares.cultura.gob.es",
        endpoint="https://pares.cultura.gob.es/ & https://prensahistorica.mcu.es/ & https://biblioteca.galiciana.gal/ & https://bdh.bne.es/",
        access_method="Open Spanish State Archives digitized dossiers, Ministry of Culture historical newspapers, and Galician regional press",
        holdings="Archivo General de Indias passenger/emigration licenses, military/notarial/chancellery records, regional Spanish newspapers, and Hispanic Digital Library",
        notes="Note: `hemerotecadigital.bne.es` blocks automated CLI requests with HTTP 403; use `prensahistorica.mcu.es` or `boe.es` for CLI sweeps.",
        aliases=("prensahistorica.mcu.es", "bvpb.mcu.es", "bdh.bne.es", "biblioteca.galiciana.gal"),
    ),
    OpenArchiveAdapter(
        id="digitarq-tombo-portugal",
        name="Portuguese National Archives (Digitarq) & Tombo.pt Parish Index",
        regions=("portugal",),
        keywords=("portugal", "portuguese", "lisbon", "lisboa", "porto", "azores", "acores", "madeira", "coimbra", "braga", "digitarq", "tombo"),
        host="digitarq.arquivos.pt",
        endpoint="https://digitarq.arquivos.pt/ & https://tombo.pt/en & https://bndigital.bnportugal.gov.pt/",
        access_method="Open digitized Portuguese district/national parish registers, passport books & structured municipality index",
        holdings="Portuguese Catholic baptism, marriage, and burial books (1530s-1911) across mainland districts, Azores, and Madeira, plus passport & notarial series",
        aliases=("tombo.pt", "www.tombo.pt", "bndigital.bnportugal.gov.pt"),
    ),
    # --- Poland, Czechia, Slovakia & Hungary ---
    OpenArchiveAdapter(
        id="sbc-polona-fbc-poland",
        name="Polish Digital Libraries (SBC Katowice GraphQL, Polona & FBC Federation)",
        regions=("poland", "prussia", "silesia", "pomerania", "galicia"),
        keywords=("poland", "polish", "polska", "warsaw", "krakow", "poznan", "gdansk", "danzig", "szczecin", "stettin", "wroclaw", "breslau", "silesia", "pomerania", "polona", "fbc"),
        host="www.sbc.org.pl",
        endpoint="https://www.sbc.org.pl/graphql & https://polona.pl/ & https://fbc.pionier.net.pl/ & https://pbc.gda.pl/ & https://www.wbc.poznan.pl/",
        access_method="Open GraphQL/REST catalogs, IIIF manifests & direct PDF/DjVu/JPEG downloads",
        holdings="Polish & former Prussian/Galician city directories, Prussian Ranglisten (1875-1914), newspapers, maps, and regional publications",
        notes="Polish State Archives `szukajwarchiwach.gov.pl` uses Imperva human verification; navigate Szukaj vital/parish scans via a real browser.",
        aliases=("sbc.org.pl", "polona.pl", "www.polona.pl", "fbc.pionier.net.pl", "pbc.gda.pl", "www.wbc.poznan.pl", "wbc.poznan.pl"),
    ),
    OpenArchiveAdapter(
        id="czech-regional-parish-archives",
        name="Czech Regional Digital Archives (Porta Fontium, Trebon, Prague, Acta Publica & Opava)",
        regions=("czechia", "bohemia", "moravia", "silesia", "bavaria"),
        keywords=("czech", "czechia", "bohemia", "moravia", "prague", "praha", "brno", "plzen", "pilsen", "trebon", "opava", "olomouc", "matriky", "portafontium", "actapublica"),
        host="www.portafontium.eu",
        endpoint=(
            "https://www.portafontium.eu/ & https://digi.ceskearchivy.cz/ & https://ebadatelna.soapraha.cz/ "
            "& https://www.mza.cz/actapublica/ & https://digi.archives.cz/ & https://www.digitalniknihovna.cz/"
        ),
        access_method="Open unauthenticated Czech state regional parish-book (Matriky), serf-census & land-register scan viewers",
        holdings="Complete digitized Catholic, Protestant, and Jewish vital registers, 1651+ serf/population rolls, and land cadastres across Bohemia, Moravia & Czech Silesia",
        aliases=(
            "portafontium.eu",
            "digi.ceskearchivy.cz",
            "ebadatelna.soapraha.cz",
            "www.mza.cz",
            "mza.cz",
            "digi.archives.cz",
            "www.digitalniknihovna.cz",
            "digitalniknihovna.cz",
        ),
    ),
    OpenArchiveAdapter(
        id="slovakiana-slovakia",
        name="Slovakiana & Slovak National Digital Library (DIKDA)",
        regions=("slovakia",),
        keywords=("slovakia", "slovak", "bratislava", "presov", "kosice", "nitra", "slovakiana", "dikda"),
        host="www.slovakiana.sk",
        endpoint="https://www.slovakiana.sk/ & https://dikda.snk.sk/",
        access_method="Open Slovak cultural heritage documents, maps, photographs & out-of-copyright historical publications",
        holdings="Digitized Slovak historical documents, maps, regional monographs, and periodicals",
        aliases=("slovakiana.sk", "dikda.snk.sk"),
    ),
    OpenArchiveAdapter(
        id="hungaricana-mnl-hungary",
        name="Hungaricana & National Archives of Hungary Databases Online",
        regions=("hungary", "transylvania", "slovakia", "croatia"),
        keywords=("hungary", "hungarian", "magyar", "budapest", "hungaricana", "conscriptiones", "urbarium"),
        host="hungaricana.hu",
        endpoint="https://hungaricana.hu/en/ & https://adatbazisokonline.mnl.gov.hu/ & https://mek.oszk.hu/",
        access_method="Open searchable Hungarian archival databases, 1715/1728 tax censuses, city directories, maps & charters",
        holdings="Kingdom of Hungary tax censuses, urbarial rolls, Budapest/regional address directories, cadastral maps, and historical books",
        aliases=("www.hungaricana.hu", "adatbazisokonline.mnl.gov.hu", "mek.oszk.hu"),
    ),
    # --- Baltics, Balkans & Eastern Europe ---
    OpenArchiveAdapter(
        id="saaga-digar-estonia",
        name="National Archives of Estonia (Saaga) & DIGAR Digital Archive",
        regions=("estonia", "baltics"),
        keywords=("estonia", "estonian", "tallinn", "tartu", "livonia", "saaga", "digar", "hingeloendid"),
        host="www.ra.ee",
        endpoint="https://www.ra.ee/dgs/explorer.php & https://www.digar.ee/arhiiv/en",
        access_method="Open digitized church books, family lists (Personaalia), soul revisions & Estonian newspapers",
        holdings="Estonian Lutheran & Orthodox parish books, 1782-1858 soul revisions (Hingeloendid), conscription lists, and DIGAR historical press",
        aliases=("ra.ee", "www.digar.ee", "digar.ee"),
    ),
    OpenArchiveAdapter(
        id="raduraksti-latvia",
        name="Latvian National Archives (Raduraksti) & National Digital Library",
        regions=("latvia", "baltics"),
        keywords=("latvia", "latvian", "riga", "courland", "latgale", "livonia", "raduraksti"),
        host="raduraksti.arhivi.lv",
        endpoint="https://raduraksti.arhivi.lv/ & https://digitalabiblioteka.lv/",
        access_method="Open Latvian National Digital Library & Raduraksti catalog (free registration required to open Raduraksti parish/census scan images)",
        holdings="Latvian Lutheran, Catholic, Orthodox & Rabbinate vital books, 1897 All-Russia Census sheets for Latvia, soul revisions, and Latvian press",
        notes="Free account login is required on `raduraksti.arhivi.lv` to view full scan frames.",
        aliases=("digitalabiblioteka.lv", "www.digitalabiblioteka.lv"),
    ),
    OpenArchiveAdapter(
        id="epaveldas-lithuania",
        name="Lithuanian Cultural Heritage (ePaveldas) & Electronic Archive (EAIS)",
        regions=("lithuania", "baltics"),
        keywords=("lithuania", "lithuanian", "vilnius", "kaunas", "klaipeda", "memel", "epaveldas", "metrikai"),
        host="www.epaveldas.lt",
        endpoint="https://www.epaveldas.lt/ & https://lvia.archyvai.lrv.lt/en/",
        access_method="Open digitized Lithuanian Catholic/other church metric books, historical press & archival catalogs",
        holdings="Digitized 17th-20th century Lithuanian parish baptism/marriage/burial registers (Metrikai), manuscripts, and state archive finding aids",
        aliases=("epaveldas.lt", "lvia.archyvai.lrv.lt"),
    ),
    OpenArchiveAdapter(
        id="nsk-croatia-dlib-slovenia",
        name="Croatian National Library Digital Collections & Digital Library of Slovenia",
        regions=("croatia", "slovenia", "adriatic"),
        keywords=("croatia", "croatian", "zagreb", "dalmatia", "istria", "rijeka", "split", "dubrovnik", "slovenia", "slovenian", "ljubljana", "carniola", "dlib"),
        host="digitalna.nsk.hr",
        endpoint="https://digitalna.nsk.hr/ & https://starehrvatskenovine.nsk.hr/ & https://www.dlib.si/",
        access_method="Open digitized Croatian & Slovenian historical newspapers, books, maps, and directories",
        holdings="Historical Croatian and Slovenian periodicals, regional directories, maps, and monographs (pair with `data.matricula-online.eu` for Slovenian parish books)",
        aliases=("starehrvatskenovine.nsk.hr", "www.dlib.si", "dlib.si"),
    ),
    OpenArchiveAdapter(
        id="genealogica-romania",
        name="National Archives of Romania Genealogy Portal & Bucharest Digital Library",
        regions=("romania", "transylvania"),
        keywords=("romania", "romanian", "bucharest", "bucuresti", "transylvania", "cluj", "iasi", "banat", "bukovina", "genealogica"),
        host="genealogica.ro",
        endpoint="https://genealogica.ro/ & https://digitool.bibmet.ro/",
        access_method="Open digitized Romanian parish & civil-status registers from participating county branches",
        holdings="Digitized Mitrice/Stare Civila parish and civil vital registers across participating Romanian county archives plus Bucharest Digital Library",
        aliases=("www.genealogica.ro", "digitool.bibmet.ro"),
    ),
    OpenArchiveAdapter(
        id="searcharchives-ukraine",
        name="Ukrainian State Archives Inter-Archival Portal & Libraria Periodicals",
        regions=("ukraine", "galicia"),
        keywords=("ukraine", "ukrainian", "kyiv", "kiev", "lviv", "lwow", "lemberg", "odessa", "odesa", "kharkiv", "volhynia", "podolia", "metric book"),
        host="searcharchives.net.ua",
        endpoint="https://searcharchives.net.ua/ & https://libraria.ua/",
        access_method="Open centralized search across digitized Ukrainian state archive fondos, metric books, confession lists & revision tales",
        holdings="Orthodox, Greek Catholic, Latin Catholic, and Jewish metric books, revision lists, and Ukrainian historical newspapers",
        aliases=("www.searcharchives.net.ua", "libraria.ua", "www.libraria.ua"),
    ),
    OpenArchiveAdapter(
        id="gak-greece-archives",
        name="General State Archives of Greece (Archiomnimon) & SearchCulture.gr",
        regions=("greece",),
        keywords=("greece", "greek", "athens", "peloponnese", "crete", "thessaloniki", "corfu", "ionian", "aegean", "archiomnimon", "mitroa arrenon"),
        host="www.archives.gak.gr",
        endpoint="http://www.archives.gak.gr/ & https://www.searchculture.gr/",
        access_method="Open Greek State Archives catalog/scans (electoral rolls, male registers, dowry/notarial books) & SearchCulture aggregator",
        holdings="Digitized 19th/20th-century Greek electoral lists, male registers (Mitroa Arrenon), notarial protocols, and Greek cultural-heritage collections",
        aliases=("archives.gak.gr", "arxeiomnimon.gak.gr", "www.searchculture.gr", "searchculture.gr"),
    ),
)


# ---------------------------------------------------------------------------
# Browser-Only Authenticated / Metered Portals
# ---------------------------------------------------------------------------

BROWSER_ONLY_PORTALS: tuple[BrowserOnlyPortalEntry, ...] = (
    BrowserOnlyPortalEntry(
        host="familysearch.org",
        name="FamilySearch",
        max_concurrency=1,
        local_first="Check local search coverage, mapped film landmarks, and open national archives first.",
        guidance="Use 1 signed-in browser tab (2 concurrent tabs invalidate OAuth); NEVER script private endpoints or replay cookies.",
        aliases=("www.familysearch.org", "ident.familysearch.org"),
    ),
    BrowserOnlyPortalEntry(
        host="ancestry.com",
        name="Ancestry",
        max_concurrency=1,
        local_first="Check local evidence files and open primary archive APIs (`genealogy open-archives lookup`) first.",
        guidance="Use 1 signed-in browser session; NEVER reverse-engineer private XHR/GraphQL APIs or replay cookies.",
        aliases=(
            "www.ancestry.com", "search.ancestry.com", "www.ancestrylibrary.com",
            "ancestry.co.uk", "www.ancestry.co.uk", "ancestry.de", "ancestry.ca",
            "ancestry.com.au", "ancestry.it", "ancestry.fr", "ancestry.se", "ancestry.ie",
        ),
    ),
    BrowserOnlyPortalEntry(
        host="newspapers.com",
        name="Newspapers.com",
        max_concurrency=1,
        local_first="Try open newspaper APIs first (`www.loc.gov`, `archive.org`, `anno.onb.ac.at`, `delpher.nl`, `tidningar.kb.se`, `papuraunewydd.llgc.org.uk`).",
        guidance="Turnstile-protected commercial portal: use 1 signed-in browser session; NEVER replay cookies or bypass challenges.",
        aliases=("www.newspapers.com", "go.newspapers.com"),
    ),
    BrowserOnlyPortalEntry(
        host="you.23andme.com",
        name="23andMe",
        max_concurrency=1,
        local_first="Query local exported DNA match CSVs first.",
        guidance="Strict MFA & anti-scraping: NEVER script private APIs or replay cookies; use real signed-in browser only.",
        aliases=("23andme.com", "www.23andme.com", "auth.23andme.com"),
    ),
    BrowserOnlyPortalEntry(
        host="www.archion.de",
        name="Archion",
        max_concurrency=1,
        local_first="Check open German state archives (`www2.landesarchiv-bw.de`, `www.lagis-hessen.de`, `data.matricula-online.eu`, `api.digitale-sammlungen.de`) first.",
        guidance="Paid Protestant church-book viewer: use 1 signed-in browser session honoring `genealogy portals` caps; NEVER script tile endpoints.",
        aliases=("archion.de",),
    ),
    BrowserOnlyPortalEntry(
        host="www.fold3.com",
        name="Fold3",
        max_concurrency=1,
        local_first="Check NARA Catalog API (`catalog.archives.gov`), `archive.org`, and `www.loc.gov` first.",
        guidance="Commercial military portal: use 1 signed-in browser session; NEVER scrape private tile endpoints.",
        aliases=("fold3.com", "img.fold3.com"),
    ),
    BrowserOnlyPortalEntry(
        host="www.gedmatch.com",
        name="GEDmatch",
        max_concurrency=1,
        local_first="Check local DNA exports first and acquire a metered session via `genealogy portals start-session gedmatch.com`.",
        guidance="Strict rate-limit enforcement: <=1 browser tab, human-paced delays, zero One-to-One loops, zero curl/cookie-replay.",
        aliases=("gedmatch.com", "app.gedmatch.com", "beta.gedmatch.com", "genesis.gedmatch.com"),
    ),
    BrowserOnlyPortalEntry(
        host="www.gro.gov.uk",
        name="General Register Office (UK — England & Cymru)",
        max_concurrency=1,
        local_first="Check free `discovery.nationalarchives.gov.uk` and open parish/probate collections first.",
        guidance="Free account login required for mother's-maiden-name/age BMD index search; certificate PDFs/images require paid order.",
        aliases=("gro.gov.uk",),
    ),
    BrowserOnlyPortalEntry(
        host="www.scotlandspeople.gov.uk",
        name="ScotlandsPeople",
        max_concurrency=1,
        local_first="Check free open Scottish directories and maps on `digital.nls.uk` and `maps.nls.uk` first.",
        guidance="Account sign-in required for statutory BMD/OPR/census index search; viewing most original register images requires paid credits.",
        aliases=("scotlandspeople.gov.uk",),
    ),
)


# ---------------------------------------------------------------------------
# Known Bot / PoW / Cloudflare / Imperva-Gated Hosts (CLI Workers MUST Skip)
# ---------------------------------------------------------------------------

GATED_HOSTS: tuple[GatedHostEntry, ...] = (
    GatedHostEntry(
        host="www.digitale-sammlungen.de",
        gate_type="anubis_pow",
        regions=("germany", "bavaria", "prussia"),
        reason="BSB/MDZ web UI serves Anubis Proof-of-Work challenge.",
        open_alternative="Query open `api.digitale-sammlungen.de/iiif` & `/ocr` endpoints directly.",
    ),
    GatedHostEntry(
        host="digipress.digitale-sammlungen.de",
        gate_type="anubis_pow",
        regions=("germany", "bavaria", "prussia"),
        reason="BSB DigiPress web UI serves Anubis Proof-of-Work challenge.",
        open_alternative="Use `api.digitale-sammlungen.de` or `www.sbc.org.pl/graphql`.",
    ),
    GatedHostEntry(
        host="digital.slub-dresden.de",
        gate_type="anubis_pow",
        regions=("germany", "saxony_anhalt", "prussia"),
        reason="SLUB Dresden digital collections serve Anubis PoW gate to non-browser clients.",
        open_alternative="Pivot to `api.digitale-sammlungen.de`, `sru.k10plus.de`, `www.sbc.org.pl/graphql`, or `archive.org`.",
        keywords=("slub", "dresden", "saxony"),
    ),
    GatedHostEntry(
        host="deutsche-digitale-bibliothek.de",
        gate_type="anubis_pow",
        regions=("germany",),
        reason="Deutsche Digitale Bibliothek (DDB) web UI serves Anubis PoW gate.",
        open_alternative="Query underlying open state archive APIs directly (`www2.landesarchiv-bw.de`, `www.lagis-hessen.de`, `sru.k10plus.de`, `www.europeana.eu`).",
    ),
    GatedHostEntry(
        host="dfg-viewer.de",
        gate_type="anubis_pow",
        regions=("germany",),
        reason="DFG-Viewer serves Anubis PoW gate.",
        open_alternative="Fetch the underlying archive's open IIIF/METS/JPEG endpoint directly.",
    ),
    GatedHostEntry(
        host="www.archivportal-d.de",
        gate_type="anubis_pow",
        regions=("germany",),
        reason="Archivportal-D serves Anubis PoW gate.",
        open_alternative="Use `www.archivesportaleurope.net` or state archive catalogs (`www2.landesarchiv-bw.de`, `www.arcinsys.niedersachsen.de`, `www.archive.nrw.de`).",
        keywords=("archivportal", "archivportal-d"),
    ),
    GatedHostEntry(
        host="wiki.genealogy.net",
        gate_type="anubis_pow",
        regions=("germany", "prussia"),
        reason="CompGen GenWiki serves Anubis PoW challenge.",
        open_alternative="Use open `des.genealogy.net`, `www.digibib.genealogy.net/viewer/api/v1/`, or state archive APIs.",
    ),
    GatedHostEntry(
        host="gov.genealogy.net",
        gate_type="anubis_pow",
        regions=("germany", "hessen", "prussia"),
        reason="CompGen GOV gazetteer serves Anubis PoW challenge.",
        open_alternative="Use `www.lagis-hessen.de` Ortslexikon API, `sru.k10plus.de`, or `www2.landesarchiv-bw.de`.",
        keywords=("gov", "gazetteer", "hessen", "kurhessen", "frankenau"),
    ),
    GatedHostEntry(
        host="adressbuecher.genealogy.net",
        gate_type="anubis_pow",
        regions=("germany", "prussia"),
        reason="CompGen Adressbuecher HTML portal serves Anubis PoW challenge.",
        open_alternative="Query open `www.digibib.genealogy.net/viewer/api/v1/`, `des.genealogy.net`, or `archive.org`.",
        keywords=("adressbuch", "adressbuecher"),
    ),
    GatedHostEntry(
        host="gedbas.genealogy.net",
        gate_type="anubis_pow",
        regions=("germany",),
        reason="CompGen GEDBAS database serves Anubis PoW challenge.",
        open_alternative="Skip user-compiled trees; verify directly in primary parish/civil archives.",
        keywords=("gedbas",),
    ),
    GatedHostEntry(
        host="www.online-ofb.de",
        gate_type="anubis_pow",
        regions=("germany",),
        reason="CompGen Online-OFB serves Anubis PoW challenge.",
        open_alternative="Skip without bypassing; inspect primary registers via Matricula, state archives, or signed-in Archion.",
        keywords=("online-ofb", "ortssippenbuch", "ortsfamilienbuch"),
    ),
    GatedHostEntry(
        host="ofb.genealogy.net",
        gate_type="anubis_pow",
        regions=("germany", "prussia"),
        reason="CompGen OFB portal serves Anubis PoW challenge.",
        open_alternative="Skip without bypassing; inspect primary registers via Matricula, state archives, or signed-in Archion.",
        keywords=("ofb", "ortssippenbuch", "ortsfamilienbuch", "online-ofb"),
    ),
    GatedHostEntry(
        host="www.bavarikon.de",
        gate_type="anubis_pow",
        regions=("germany", "bavaria"),
        reason="Bavarikon serves Anubis PoW challenge to non-browser clients.",
        open_alternative="Query `api.digitale-sammlungen.de` directly.",
        keywords=("bavarikon",),
    ),
    GatedHostEntry(
        host="www.dilibri.de",
        gate_type="anubis_pow",
        regions=("germany", "rhineland"),
        reason="dilibri Rheinland-Pfalz serves Anubis PoW challenge.",
        open_alternative="Use `sru.k10plus.de`, `www2.landesarchiv-bw.de`, or `archive.org`.",
        keywords=("dilibri", "koblenz"),
    ),
    GatedHostEntry(
        host="zs.thulb.uni-jena.de",
        gate_type="mod_repudiator_pow",
        regions=("germany",),
        reason="ThULB Jena digital collections serve mod_repudiator PoW challenge.",
        open_alternative="Use `sru.k10plus.de`, `api.digitale-sammlungen.de`, or `archive.org`.",
        keywords=("thulb", "jena", "thuringia"),
    ),
    GatedHostEntry(
        host="zeitpunkt.nrw",
        gate_type="bot_detection",
        regions=("germany", "westphalia", "rhineland"),
        reason="Zeitpunkt NRW newspaper portal presents browser verification to non-browser clients.",
        open_alternative="Open in a visible browser or locate title holdings via `sru.k10plus.de` / `www.europeana.eu`.",
        keywords=("zeitpunkt", "nrw"),
    ),
    GatedHostEntry(
        host="registers.nli.ie",
        gate_type="cloudflare_challenge",
        regions=("ireland",),
        reason="National Library of Ireland parish registers return HTTP 403 Cloudflare challenge to non-browser HTTP clients.",
        open_alternative="Open in a real visible browser or use signed-in Ancestry/FamilySearch Irish Catholic Parish Register mirrors.",
        keywords=("ireland", "irish", "nli"),
    ),
    GatedHostEntry(
        host="civilrecords.irishgenealogy.ie",
        gate_type="cloudflare_challenge",
        regions=("ireland",),
        reason="IrishGenealogy.ie civil records return HTTP 403 Cloudflare challenge to non-browser HTTP clients.",
        open_alternative="Open `irishgenealogy.ie` in a real visible browser or check signed-in FamilySearch/Ancestry civil indexes.",
        keywords=("ireland", "irish", "irishgenealogy"),
    ),
    GatedHostEntry(
        host="gallica.bnf.fr",
        gate_type="bot_detection",
        regions=("france",),
        reason="BnF Gallica returns HTTP 403 automated client block to non-browser HTTP sweeps.",
        open_alternative="Open Gallica in a visible browser, or check `francearchives.gouv.fr`, `www.europeana.eu`, and `archive.org`.",
        keywords=("gallica", "bnf", "france"),
    ),
    GatedHostEntry(
        host="hemerotecadigital.bne.es",
        gate_type="bot_detection",
        regions=("spain", "puerto_rico"),
        reason="BNE Hemeroteca Digital returns HTTP 403 automated client block.",
        open_alternative="Use open `www.boe.es` (Gaceta de Madrid), `prensahistorica.mcu.es`, or `archive.org`.",
        keywords=("hemeroteca", "hemerotecadigital", "bne"),
    ),
    GatedHostEntry(
        host="e-newspaperarchives.ch",
        gate_type="bot_detection",
        regions=("switzerland",),
        reason="Swiss `e-newspaperarchives.ch` returns HTTP 403 bot block to non-browser HTTP clients.",
        open_alternative="Open in a visible browser or check `www.e-periodica.ch` and `www.e-rara.ch`.",
        keywords=("switzerland", "swiss", "e-newspaperarchives"),
    ),
    GatedHostEntry(
        host="szukajwarchiwach.gov.pl",
        gate_type="human_verification",
        regions=("poland", "prussia", "pomerania", "silesia", "galicia"),
        reason="Polish State Archives (Szukaj w Archiwach) serves Imperva/Incapsula JS & checkbox verification to CLI requests.",
        open_alternative="Never bypass Imperva; navigate in a real browser honoring `genealogy portals` pacing, or check `www.sbc.org.pl` / `fbc.pionier.net.pl` for directories.",
        keywords=("poland", "polish", "pomerania", "silesia", "szukaj"),
    ),
    GatedHostEntry(
        host="www.cadutigrandeguerra.it",
        gate_type="bot_detection",
        regions=("italy",),
        reason="Italian WWI Albo d'Oro returns HTTP 999 automated client block.",
        open_alternative="Inspect in a visible browser or verify death/military acts in `antenati.cultura.gov.it` / Liste di Leva.",
        keywords=("caduti", "grande guerra", "albo d'oro"),
    ),
    GatedHostEntry(
        host="catalog.hathitrust.org",
        gate_type="bot_detection",
        regions=("us_general", "europe"),
        reason="HathiTrust HTML `/Record/` pages return HTTP 403 automated scrape block.",
        open_alternative="Query ONLY HathiTrust Bibliographic API (`https://catalog.hathitrust.org/api/volumes/brief/...`) or `archive.org`.",
        keywords=("hathitrust",),
    ),
    GatedHostEntry(
        host="babel.hathitrust.org",
        gate_type="bot_detection",
        regions=("us_general", "europe"),
        reason="HathiTrust Babel web/search endpoints return HTTP 403 Forbidden to automated clients.",
        open_alternative="Use HathiTrust `/api/volumes/` Bibliographic JSON API or `archive.org` inside-book FTS.",
        keywords=("hathitrust", "babel"),
    ),
    GatedHostEntry(
        host="cdnc.ucr.edu",
        gate_type="cloudflare_challenge",
        regions=("us_general",),
        reason="California Digital Newspaper Collection serves Cloudflare Turnstile challenge.",
        open_alternative="Never bypass Turnstile; use `www.loc.gov` Chronicling America JSON API, `archive.org`, or signed-in browser.",
        keywords=("cdnc", "california newspaper"),
    ),
    GatedHostEntry(
        host="nyshistoricnewspapers.org",
        gate_type="bot_detection",
        regions=("us_general",),
        reason="NYS Historic Newspapers returns HTTP 403 Forbidden to non-browser HTTP clients.",
        open_alternative="Use `www.loc.gov` Chronicling America JSON API, `archive.org`, or a visible browser.",
        keywords=("nyshistoricnewspapers",),
    ),
    GatedHostEntry(
        host="texashistory.unt.edu",
        gate_type="human_verification",
        regions=("us_general",),
        reason="Portal to Texas History serves human-verification challenge on item views.",
        open_alternative="Inspect in a visible browser or check `www.loc.gov` Chronicling America and `archive.org`.",
    ),
    GatedHostEntry(
        host="www.legacy.com",
        gate_type="cloudflare_challenge",
        regions=("us_general",),
        reason="Legacy.com returns Cloudflare HTTP 403 challenge to non-browser clients.",
        open_alternative="Use open newspaper APIs or signed-in browser obituary indexes.",
        keywords=("legacy", "obituary"),
    ),
    GatedHostEntry(
        host="www.geni.com",
        gate_type="human_verification",
        regions=("us_general", "europe"),
        reason="Geni serves human-verification challenges and hosts user-compiled secondary trees.",
        open_alternative="Skip without bypassing; verify claims in primary archival registers.",
    ),
    GatedHostEntry(
        host="apps.ilsos.gov",
        gate_type="bot_detection",
        regions=("us_general",),
        reason="Illinois Secretary of State CyberDrive vital indexes return Akamai HTTP 403 Access Denied to non-browser clients.",
        open_alternative="Inspect in a visible browser or check FamilySearch Illinois vital collections and Internet Archive.",
        keywords=("illinois", "chicago", "ilsos", "cyberdrive"),
    ),
    GatedHostEntry(
        host="cemla.com",
        gate_type="human_verification",
        regions=("south_america",),
        reason="CEMLA Argentine arrival database requires interactive CAPTCHA verification.",
        open_alternative="Never automate around CAPTCHA; check open civil/census collections or inspect manually in browser.",
        keywords=("argentina", "buenos aires", "cemla"),
    ),
    GatedHostEntry(
        host="salemdeeds.com",
        gate_type="imperva_cli_gated",
        regions=("us_general", "massachusetts"),
        reason="Southern Essex District Registry of Deeds (salemdeeds.com) serves an Imperva/Incapsula 302 redirect loop to non-browser HTTP clients.",
        open_alternative="Inspect in a real visible browser (free public registry, no login required) or check FamilySearch Essex County Massachusetts land films.",
        keywords=("essex", "salem", "massachusetts", "deeds"),
    ),
)

_GATED_HOST_ALIASES: dict[str, str] = {
    "www.salemdeeds.com": "salemdeeds.com",
    "digitale-sammlungen.de": "www.digitale-sammlungen.de",
    "slub-dresden.de": "digital.slub-dresden.de",
    "www.slub-dresden.de": "digital.slub-dresden.de",
    "www.deutsche-digitale-bibliothek.de": "deutsche-digitale-bibliothek.de",
    "www.dfg-viewer.de": "dfg-viewer.de",
    "archivportal-d.de": "www.archivportal-d.de",
    "online-ofb.de": "www.online-ofb.de",
    "www.ofb.genealogy.net": "ofb.genealogy.net",
    "irishgenealogy.ie": "civilrecords.irishgenealogy.ie",
    "www.irishgenealogy.ie": "civilrecords.irishgenealogy.ie",
    "www.e-newspaperarchives.ch": "e-newspaperarchives.ch",
    "www.szukajwarchiwach.gov.pl": "szukajwarchiwach.gov.pl",
    "www.nyshistoricnewspapers.org": "nyshistoricnewspapers.org",
    "legacy.com": "www.legacy.com",
    "geni.com": "www.geni.com",
    "www.cemla.com": "cemla.com",
}


def _load_custom_registry(
    archive_root: Path | None = None,
) -> tuple[tuple[OpenArchiveAdapter, ...], tuple[BrowserOnlyPortalEntry, ...], tuple[GatedHostEntry, ...]]:
    """Merge built-in registry with optional `open_archives` extensions from `<archive>/archive.config.json`."""
    try:
        root = Path(archive_root).expanduser().resolve() if archive_root else resolve_archive_root()
    except Exception:
        root = None

    cfg_Section: dict[str, Any] = {}
    if root is not None:
        cfg_file = root / ARCHIVE_CONFIG_FILENAME
        if cfg_file.is_file():
            try:
                raw = json.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("open_archives"), dict):
                    cfg_Section = raw["open_archives"]
            except (OSError, json.JSONDecodeError):
                cfg_Section = {}

    extra_open: list[OpenArchiveAdapter] = []
    ext_map: dict[str, dict[str, Any]] = {}
    raw_ext = cfg_Section.get("adapter_extensions")
    if isinstance(raw_ext, dict):
        for k, v in raw_ext.items():
            if isinstance(v, dict):
                ext_map[str(k)] = v

    for item in cfg_Section.get("adapters") or []:
        if isinstance(item, dict) and item.get("id") and item.get("host"):
            extra_open.append(
                OpenArchiveAdapter(
                    id=str(item["id"]),
                    name=str(item.get("name") or item["id"]),
                    regions=tuple(str(r) for r in (item.get("regions") or ())),
                    keywords=tuple(str(k) for k in (item.get("keywords") or ())),
                    host=str(item["host"]),
                    endpoint=str(item.get("endpoint") or item["host"]),
                    access_method=str(item.get("access_method") or "Custom archive adapter"),
                    holdings=str(item.get("holdings") or ""),
                    notes=str(item.get("notes") or ""),
                    aliases=tuple(str(a) for a in (item.get("aliases") or ())),
                )
            )

    merged_builtins: list[OpenArchiveAdapter] = []
    for a in OPEN_ARCHIVES:
        ext = ext_map.get(a.id)
        if ext:
            merged_builtins.append(
                OpenArchiveAdapter(
                    id=a.id,
                    name=a.name,
                    regions=tuple(dict.fromkeys((*a.regions, *(str(r) for r in (ext.get("regions") or ()))))),
                    keywords=tuple(dict.fromkeys((*a.keywords, *(str(k) for k in (ext.get("keywords") or ()))))),
                    host=a.host,
                    endpoint=a.endpoint,
                    access_method=a.access_method,
                    holdings=a.holdings,
                    notes=str(ext.get("notes") or a.notes),
                    aliases=tuple(dict.fromkeys((*a.aliases, *(str(al) for al in (ext.get("aliases") or ()))))),
                )
            )
        else:
            merged_builtins.append(a)

    extra_browser: list[BrowserOnlyPortalEntry] = []
    for item in cfg_Section.get("browser_only_portals") or []:
        if isinstance(item, dict) and item.get("host"):
            extra_browser.append(
                BrowserOnlyPortalEntry(
                    host=str(item["host"]),
                    name=str(item.get("name") or item["host"]),
                    max_concurrency=int(item.get("max_concurrency") or 1),
                    local_first=str(item.get("local_first") or ""),
                    guidance=str(item.get("guidance") or "Use signed-in browser only."),
                    aliases=tuple(str(a) for a in (item.get("aliases") or ())),
                )
            )

    extra_gated: list[GatedHostEntry] = []
    for item in cfg_Section.get("gated_hosts") or []:
        if isinstance(item, dict) and item.get("host"):
            extra_gated.append(
                GatedHostEntry(
                    host=str(item["host"]),
                    gate_type=str(item.get("gate_type") or "bot_detection"),
                    regions=tuple(str(r) for r in (item.get("regions") or ())),
                    reason=str(item.get("reason") or "Configured gated host"),
                    open_alternative=str(item.get("open_alternative") or "Skip without bypassing."),
                    keywords=tuple(str(k) for k in (item.get("keywords") or ())),
                )
            )

    return (
        (*extra_open, *merged_builtins),
        (*extra_browser, *BROWSER_ONLY_PORTALS),
        (*extra_gated, *GATED_HOSTS),
    )


def _extract_host_and_path(url_or_host: str) -> tuple[str, str]:
    raw = (url_or_host or "").strip()
    if not raw:
        return "", ""
    if "://" in raw:
        parsed = urlparse(raw)
        return (parsed.hostname or "").lower(), (parsed.path or "").lower()
    if "/" in raw:
        host_part, path_part = raw.split("/", 1)
        return host_part.split(":", 1)[0].lower(), "/" + path_part.lower()
    return raw.split(":", 1)[0].lower(), ""


def check_host(url_or_host: str, *, archive_root: Path | None = None) -> dict[str, Any]:
    """Report the access tier ('open', 'gated', 'browser_only', 'unknown') and route scope without network calls."""
    result = _check_access_tier(url_or_host, archive_root=archive_root)
    target = (url_or_host or "").strip()
    if not target:
        return result
    url = urlparse(target if "://" in target else "//" + target)
    path = url.path.lower().rstrip("/")
    host = result["host"]
    scope = None
    if host == "archive.org" or host.endswith(".archive.org"):
        if path in {"/advancedsearch.php", "/search"} or path.startswith("/metadata/"):
            scope = "catalog"
        elif path.startswith("/services/search/beta/page_production"):
            scope = "ocr"
        elif re.fullmatch(r"/details/[^/]+", path):
            scope = "catalog"
    elif host in {"loc.gov", "www.loc.gov"}:
        if path.startswith("/item/") or (
            path.startswith("/resource/") and "list" in parse_qs(url.query).get("st", [])
        ):
            scope = "catalog"
    elif host in {"dloc.com", "www.dloc.com"}:
        if path.startswith("/title-sets/") and path.endswith("/browse"):
            scope = "catalog"
        elif path.endswith("/search") and "pagetext" in parse_qs(url.query):
            scope = "ocr"
    elif host in {"huggingface.co", "datasets-server.huggingface.co"}:
        if "trans-co/us-census" in target.lower() or "americanstories" in target.lower():
            scope = "ocr"
    elif host == "1950census.archives.gov" and path.startswith("/api/search"):
        scope = "ocr"
    if result.get("adapter_id") == "hathitrust-bib-api":
        scope = "catalog"
    if scope:
        result.update(
            target=target,
            route_scope=scope,
            scan_access="unverified",
            coverage_guidance=(
                "Log this exact locator and its catalog or OCR scope. Count only original pages "
                "actually opened and legible. Stop this route if the scan is private, blocked, or fails to load."
            ),
        )
    return result


def _check_access_tier(url_or_host: str, *, archive_root: Path | None = None) -> dict[str, Any]:
    host, path = _extract_host_and_path(url_or_host)
    if not host:
        return {"host": "", "status": "unknown", "entry": None}

    open_list, browser_list, gated_list = _load_custom_registry(archive_root)

    # Path-aware open API exception: HathiTrust Bibliographic API (/api/volumes/) is OPEN
    # even though HTML catalog.hathitrust.org/Record/ and babel.hathitrust.org are HTTP-403 gated.
    if host == "catalog.hathitrust.org" and path.startswith("/api/volumes/"):
        for a in open_list:
            if a.id == "hathitrust-bib-api":
                return {
                    "host": host,
                    "status": "open",
                    "adapter_id": a.id,
                    "endpoint": a.endpoint,
                    "holdings": a.holdings,
                    "entry": asdict(a),
                }

    for p in browser_list:
        phost = p.host.lower()
        paliases = tuple(al.lower() for al in p.aliases)
        if (
            host == phost
            or host in paliases
            or host.endswith("." + phost)
            or any(host.endswith("." + al) for al in paliases)
        ):
            return {
                "host": host,
                "status": "browser_only",
                "portal": p.name,
                "max_concurrency": p.max_concurrency,
                "local_first": p.local_first,
                "guidance": p.guidance,
                "entry": asdict(p),
            }

    canon_gated = _GATED_HOST_ALIASES.get(host, host)
    for g in gated_list:
        ghost = g.host.lower()
        if canon_gated == ghost or host.endswith("." + ghost):
            if host == "api.digitale-sammlungen.de":
                break
            return {
                "host": host,
                "status": "gated",
                "gate_type": g.gate_type,
                "reason": g.reason,
                "open_alternative": g.open_alternative,
                "entry": asdict(g),
            }

    # Pass 1: exact host match (including bare/www.) takes precedence over alias matches
    for a in open_list:
        if a.id == "hathitrust-bib-api":
            continue
        ahost = a.host.lower()
        bare_a = ahost.removeprefix("www.")
        if host == ahost or (not ahost.startswith("local:") and host in {bare_a, f"www.{bare_a}"}):
            return {
                "host": host,
                "status": "open",
                "adapter_id": a.id,
                "endpoint": a.endpoint,
                "holdings": a.holdings,
                "entry": asdict(a),
            }
    # Pass 2: explicit alias match
    for a in open_list:
        if a.id == "hathitrust-bib-api":
            continue
        aaliases = tuple(al.lower() for al in a.aliases)
        if host in aaliases or any(host in {al.removeprefix("www."), f"www.{al.removeprefix('www.')}"} for al in aaliases):
            return {
                "host": host,
                "status": "open",
                "adapter_id": a.id,
                "endpoint": a.endpoint,
                "holdings": a.holdings,
                "entry": asdict(a),
            }

    return {"host": host, "status": "unknown", "entry": None}


def _term_matches(term: str, low_text: str) -> bool:
    """Match a keyword/region on ASCII alphanumeric word boundaries."""
    if not term:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", low_text) is not None


def lookup_archives(query: str, *, archive_root: Path | None = None) -> dict[str, Any]:
    """Match locality, country, region, or record-type text against open archive adapters & gated hosts."""
    low = (query or "").lower()
    open_list, _, gated_list = _load_custom_registry(archive_root)

    scored_adapters: list[tuple[int, int, OpenArchiveAdapter]] = []
    matched_regions: list[str] = []

    for idx, adapter in enumerate(open_list):
        region_hits = sum(
            1
            for r in adapter.regions
            if _term_matches(r.replace("_", " "), low) or _term_matches(r, low)
        )
        kw_hits = sum(1 for kw in adapter.keywords if _term_matches(kw, low))
        host_hit = 2 if (adapter.host.lower() in low or any(al.lower() in low for al in adapter.aliases)) else 0
        total_hits = region_hits + kw_hits + host_hit
        if total_hits > 0:
            scored_adapters.append((-total_hits, idx, adapter))
            direct_regs = [
                reg for reg in adapter.regions
                if reg != "europe" and (_term_matches(reg.replace("_", " "), low) or _term_matches(reg, low))
            ]
            if direct_regs:
                for reg in direct_regs:
                    if reg not in matched_regions:
                        matched_regions.append(reg)
            else:
                # Keyword/host-only hit: avoid leaking all sibling regions of multi-country
                # emigration hubs (e.g. Brazil matching Italy -> dragging Germany/Spain).
                fallback_regs = [r for r in adapter.regions if r != "europe"]
                if len(fallback_regs) > 3:
                    fallback_regs = fallback_regs[:1]
                for reg in fallback_regs:
                    if reg not in matched_regions:
                        matched_regions.append(reg)
            if not matched_regions:
                for reg in adapter.regions:
                    if reg not in matched_regions:
                        matched_regions.append(reg)

    scored_adapters.sort(key=lambda item: (item[0], item[1]))
    matched_adapters = [adapter for _, _, adapter in scored_adapters]

    region_set = set(matched_regions)
    matched_gated: list[GatedHostEntry] = []
    for g in gated_list:
        region_direct = any(
            _term_matches(r.replace("_", " "), low) or _term_matches(r, low)
            for r in g.regions
        )
        kw_direct = any(_term_matches(kw, low) for kw in g.keywords)
        if g.host.lower() in low or any(r in region_set for r in g.regions if r != "europe") or region_direct or kw_direct:
            matched_gated.append(g)
            for reg in g.regions:
                if reg not in matched_regions and (region_direct or kw_direct):
                    matched_regions.append(reg)

    return {
        "query": query,
        "matched_regions": matched_regions,
        "open_archives": [asdict(a) for a in matched_adapters],
        "gated_hosts": [asdict(g) for g in matched_gated],
    }


_IMAGE_MAGIC_PREFIXES: tuple[bytes, ...] = (
    b"\xff\xd8\xff",                    # JPEG
    b"\x89PNG\r\n\x1a\n",               # PNG
    b"GIF87a",                          # GIF87a
    b"GIF89a",                          # GIF89a
    b"II*\x00",                         # TIFF LE
    b"MM\x00*",                         # TIFF BE
    b"\x00\x00\x00\x0cjP  \r\n\x87\n",  # JPEG 2000 (JP2)
    b"\xff\x4f\xff\x51",                # JPEG 2000 codestream
    b"%PDF-",                           # PDF
)

_HTTP200_CHALLENGE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("anubis", re.compile(r"anubis|making\s+sure\s+you['\u2019]?re\s+not\s+a\s+bot|proof[- ]of[- ]work", re.I)),
    ("cloudflare", re.compile(r"cloudflare|cf-challenge|turnstile|performing\s+security\s+verification|just\s+a\s+moment", re.I)),
    ("imperva_hcaptcha", re.compile(r"imperva|incapsula|hcaptcha|recaptcha|verify\s+you\s+are\s+human", re.I)),
)


def detect_http200_challenge(
    *,
    content_type: str = "",
    payload: bytes = b"",
    expected_kind: str = "image",
) -> dict[str, Any]:
    """Detect HTTP 200 HTML bot-challenge payloads disguised as IIIF images or JSON responses.

    Never attempts to solve or bypass any challenge; returns a structured stop signal so
    callers abort immediately without queueing further requests or saving HTML under `.jpg`.
    """
    head = bytes(payload[:4096]) if payload else b""
    ct = (content_type or "").lower()

    if expected_kind == "image":
        if any(head.startswith(magic) for magic in _IMAGE_MAGIC_PREFIXES):
            return {"is_challenge": False, "challenge_type": None, "reason": "valid binary image header"}
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return {"is_challenge": False, "challenge_type": None, "reason": "valid webp image header"}

    text_head = head.decode("utf-8", errors="ignore")
    looks_html = ("text/html" in ct) or bool(re.search(r"<!doctype\s+html|<html\b|<head\b", text_head, re.I))
    if looks_html:
        for kind, pat in _HTTP200_CHALLENGE_PATTERNS:
            if pat.search(text_head):
                return {
                    "is_challenge": True,
                    "challenge_type": kind,
                    "reason": f"HTTP 200 HTML {kind} bot challenge returned instead of {expected_kind}; stop immediately",
                }
        if expected_kind in {"image", "json"}:
            return {
                "is_challenge": True,
                "challenge_type": "html_error_page",
                "reason": f"HTTP 200 HTML page returned instead of {expected_kind} (content_type={content_type or 'unknown'})",
            }
    return {"is_challenge": False, "challenge_type": None, "reason": "ok"}


_REFUSAL_LOOK_BYTES = 60_000
_REFUSAL_SHORT_TEXT = 1_500
_REFUSAL_STATUS_MAP: dict[int, str] = {
    401: "login",
    402: "paywall",
    403: "blocked",
    407: "blocked",
    408: "error",
    451: "blocked",
}
_REFUSAL_LABELS: dict[str, str] = {
    "captcha": "a human-verification / bot challenge",
    "too_many": "HTTP 429 / rate limit",
    "login": "a login or expired-session wall",
    "paywall": "a subscription / payment wall",
    "blocked": "an access-denied / block page",
    "error": "a server or timeout error",
}
_REFUSAL_MARKS: tuple[tuple[str, re.Pattern[str] | None, re.Pattern[str]], ...] = (
    (
        "captcha",
        re.compile(r"cf-challenge|_cf_chl_opt|captcha-delivery\.com|px-captcha|anubis_challenge|incapsula incident id", re.I),
        re.compile(
            r"just a moment|attention required|captcha|challenges\.cloudflare\.com|not a (?:ro)?bot\b"
            r"|are you (?:a )?(?:human|robot)|you are (?:a )?human|human verification|security check"
            r"|checking your browser|unusual traffic|pardon our interruption|\banubis\b|_incapsula_resource|datadome"
            r"|javascript and cookies|sicherheitsüberprüfung|kein roboter|geen robot",
            re.I,
        ),
    ),
    (
        "too_many",
        None,
        re.compile(r"too many requests|rate limit|request limit|quota (?:has been )?exceeded|zu viele anfragen", re.I),
    ),
    (
        "login",
        None,
        re.compile(
            r"""type=["']?password|(?:sign|log) ?in to (?:continue|view|see|access|read)|please (?:sign|log) ?in"""
            r"|log ?in required|you must (?:be )?(?:sign|logg?)(?:ed)? ?in|session (?:has )?expired|anmeldung erforderlich",
            re.I,
        ),
    ),
    (
        "paywall",
        None,
        re.compile(
            r"subscribe to (?:view|continue|read|see|access)|subscription (?:is )?required|start (?:your|a) free trial"
            r"|become a member to|upgrade to (?:view|see|access)|payment required|nur für abonnenten",
            re.I,
        ),
    ),
    (
        "blocked",
        re.compile(r"error code:? 10(?:06|07|08|10|12|15|20)\b|the requested url was rejected", re.I),
        re.compile(
            r"access (?:is |was |has been )?denied|forbidden|have been blocked|(?:is|was|been) (?:blocked|banned)"
            r"|permission to access|request blocked|zugriff verweigert|toegang geweigerd",
            re.I,
        ),
    ),
    (
        "error",
        None,
        re.compile(
            r"\b50[0-4] (?:internal|bad|service|gateway)|error:? 50[0-4]\b|internal server error|bad gateway"
            r"|service (?:is )?(?:temporarily )?unavailable|gateway time-?out|temporarily unavailable|serverfehler",
            re.I,
        ),
    ),
)


def detect_refusal(*, status: int | None = None, body: bytes | str = "") -> dict[str, Any]:
    """Classify an HTTP status + page snippet into a typed refusal so blocks are never logged as 'not found'."""
    if status in (404, 410):
        return {"is_refusal": False, "kind": None, "reason": "ok"}
    if status == 429:
        return {"is_refusal": True, "kind": "too_many", "reason": _REFUSAL_LABELS["too_many"]}
    text = (
        body[:_REFUSAL_LOOK_BYTES].decode("utf-8", errors="replace")
        if isinstance(body, (bytes, bytearray))
        else str(body or "")[:_REFUSAL_LOOK_BYTES]
    )
    if text:
        # Valid JSON 200 data payloads (e.g. search hits containing "forbidden marriage")
        # must not trip HTML refusal heuristics — but explicit error-only JSON payloads
        # like {"error": "Too Many Requests"} MUST still be inspected!
        stripped_json = text.lstrip()
        if (status is None or status == 200) and stripped_json.startswith(("{", "[")):
            try:
                parsed_j = json.loads(stripped_json)
                is_err_only = (
                    isinstance(parsed_j, dict)
                    and any(k in parsed_j for k in ("error", "errors", "message", "detail", "status_message"))
                    and not any(k in parsed_j for k in ("hits", "results", "response", "items", "docs", "records", "data", "entries"))
                )
                if not is_err_only:
                    return {"is_refusal": False, "kind": None, "reason": "ok"}
            except ValueError:
                pass
        title_m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
        title_txt = _html.unescape(title_m.group(1)) if title_m else ""
        stripped = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", text, flags=re.I | re.S)
        visible = _html.unescape(re.sub(r"<[^>]*>", " ", stripped))
        is_short = len("".join(visible.split())) <= _REFUSAL_SHORT_TEXT
        for kind, sure_pat, words_pat in _REFUSAL_MARKS:
            if (sure_pat and sure_pat.search(text)) or (title_txt and words_pat.search(title_txt)) or (is_short and words_pat.search(text)):
                return {"is_refusal": True, "kind": kind, "reason": _REFUSAL_LABELS[kind]}
    fallback = _REFUSAL_STATUS_MAP.get(status or 0) or ("error" if (status or 0) >= 500 else None)
    if fallback:
        return {"is_refusal": True, "kind": fallback, "reason": f"HTTP {status} ({_REFUSAL_LABELS[fallback]})"}
    return {"is_refusal": False, "kind": None, "reason": "ok"}


class _StdlibHtmlExtractor(HTMLParser):
    """Zero-dependency stdlib HTML link & visible-text extractor."""

    def __init__(self, base_url: str = "") -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.links: list[dict[str, str]] = []
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False
        self._current_link: dict[str, str] | None = None
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript"}:
            self._skip_depth += 1
            return
        if t == "title":
            self._in_title = True
        elif t == "a":
            attr_map = {k.lower(): (v or "") for k, v in attrs if k}
            href = attr_map.get("href", "").strip()
            if href:
                resolved = urljoin(self.base_url, href) if self.base_url else href
                self._current_link = {
                    "href": href,
                    "url": resolved,
                    "title": " ".join(attr_map.get("title", "").split()),
                    "text": "",
                }
                self._link_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript"}:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if t == "title":
            self._in_title = False
        elif t == "a" and self._current_link is not None:
            self._current_link["text"] = " ".join("".join(self._link_text).split())
            self.links.append(self._current_link)
            self._current_link = None
            self._link_text = []

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
        if self._current_link is not None:
            self._link_text.append(data)
        self.text_parts.append(data)


def parse_html_document(html_text: str, *, base_url: str = "") -> dict[str, Any]:
    """Parse HTML title, links, and visible text using Python stdlib `html.parser`."""
    parser = _StdlibHtmlExtractor(base_url=base_url)
    parser.feed(html_text or "")
    parser.close()
    if parser._current_link is not None:
        parser._current_link["text"] = " ".join("".join(parser._link_text).split())
        parser.links.append(parser._current_link)
        parser._current_link = None
    return {
        "parser": "html.parser",
        "title": " ".join("".join(parser.title_parts).split()),
        "links": parser.links,
        "text": " ".join("".join(parser.text_parts).split()),
    }


def extract_html_links(
    html_text: str,
    *,
    base_url: str = "",
    filter_pattern: str | None = None,
) -> list[dict[str, str]]:
    """Extract deduplicated links from HTML using stdlib `html.parser`."""
    doc = parse_html_document(html_text, base_url=base_url)
    rx = re.compile(filter_pattern, re.I) if filter_pattern else None
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, str]] = []
    for item in doc["links"]:
        if rx and not any(rx.search(field) for field in (item["url"], item["href"], item["text"], item["title"])):
            continue
        key = (item["url"], item["text"])
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# Polite Rate-Limited Open-Archive Live Query Helpers (<= 1 req/s file-locked)
# ---------------------------------------------------------------------------

_POLITE_UA = "GenealogyHarnessOpenAdapter/1.0 (polite genealogical research; <=1 req/s)"


def _ratelimit_state_path(host: str = "") -> Path:
    safe_host = re.sub(r"[^a-z0-9._-]+", "_", (host or "global").strip().lower()).strip("_") or "global"
    fname = f"open_archives_rl_{safe_host[:64]}.json" if host else "open_archives_ratelimit.json"
    try:
        root = resolve_archive_root()
        cache_dir = root / ".cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir / fname
    except Exception:
        return Path(tempfile.gettempdir()) / f"genealogy_harness_{fname}"


def _polite_fetch_text(url: str, *, min_interval_sec: float = 1.05, timeout: int = 25) -> str:
    """Fetch an open HTTP endpoint with per-host non-blocking slot reservation & latency-first pacing.

    Holds the per-host lock ONLY long enough to compute/reserve the next slot timestamp and releases
    it BEFORE network I/O, so independent open-archive hosts run in full parallel and slow responses
    on one host never stall another. Never retries 403/429 challenges.
    """
    import time
    import urllib.error
    import urllib.parse
    import urllib.request
    from genealogy_harness.filelock import exclusive_lock

    host = (urllib.parse.urlparse(url).hostname or "global").lower()
    state_file = _ratelimit_state_path(host)
    lock_file = state_file.with_suffix(".lock")

    # Reserve our per-host slot under lock, then release BEFORE sleeping or doing network I/O.
    sleep_for = 0.0
    with exclusive_lock(lock_file):
        st: dict[str, Any] = {}
        if state_file.is_file():
            try:
                loaded = json.loads(state_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    st = loaded
            except (OSError, ValueError):
                st = {}
        now_s = time.time()
        adaptive_scale = float(st.get("scale", 1.0) or 1.0)
        eff_interval = max(0.35, min(6.0, float(min_interval_sec) / max(0.35, adaptive_scale)))
        next_slot = max(now_s, float(st.get("next_slot_ts", st.get("last_ts", 0.0)) or 0.0))
        sleep_for = max(0.0, next_slot - now_s)
        st["next_slot_ts"] = next_slot + eff_interval
        st["last_ts"] = next_slot
        try:
            state_file.write_text(json.dumps(st), encoding="utf-8")
        except OSError:
            pass

    if sleep_for > 0:
        time.sleep(min(sleep_for, 60.0))

    req = urllib.request.Request(
        url,
        headers={"User-Agent": _POLITE_UA, "Accept": "application/json, text/html;q=0.9,*/*;q=0.8"},
    )
    t0 = time.monotonic()
    refused = False
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            content_type = resp.headers.get("Content-Type", "")
            chal = detect_http200_challenge(content_type=content_type, payload=raw, expected_kind="any")
            if chal["is_challenge"]:
                refused = True
                raise RuntimeError(f"{chal['reason']} ({url})")
            ref = detect_refusal(status=getattr(resp, "status", 200), body=raw)
            if ref["is_refusal"]:
                refused = True
                raise RuntimeError(
                    f"Refusal ({ref['kind']}): {ref['reason']} from {url} (stopped immediately with 0 retries)"
                )
            charset = resp.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = b""
        try:
            err_body = exc.read(_REFUSAL_LOOK_BYTES) if hasattr(exc, "read") else b""
        except Exception:
            err_body = b""
        ref = detect_refusal(status=exc.code, body=err_body)
        if exc.code in (403, 429, 503) or ref["is_refusal"]:
            refused = True
        kind_tag = f" [{ref['kind']}]" if ref["is_refusal"] else ""
        raise RuntimeError(f"HTTP {exc.code}{kind_tag} from {url} (stopped immediately with 0 retries)") from exc
    finally:
        latency_ms = (time.monotonic() - t0) * 1000.0
        try:
            from genealogy_harness.engine import capacity_governor as _cg

            with exclusive_lock(lock_file):
                st2: dict[str, Any] = {}
                if state_file.is_file():
                    try:
                        loaded = json.loads(state_file.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            st2 = loaded
                    except (OSError, ValueError):
                        st2 = {}
                gov = _cg.update_probing_state(
                    st2.get("governor"),
                    origin=host,
                    queries=1,
                    latency_ms=latency_ms,
                    refused=refused,
                )
                st2["governor"] = gov
                st2["scale"] = gov["scale"]
                st2["last_ts"] = time.time()
                state_file.write_text(json.dumps(st2), encoding="utf-8")
        except Exception:
            pass
    return text


def query_ia_fulltext(query: str, *, limit: int = 10, fetch_fn=None) -> dict[str, Any]:
    """Search inside digitized book/directory OCR text on Internet Archive (`service_backend=fts`)."""
    q = (query or "").strip()
    if not q:
        raise ValueError("query_ia_fulltext requires a non-empty query string")
    fetcher = fetch_fn or _polite_fetch_text

    def _run_once(q_str: str) -> tuple[str, dict[str, Any]]:
        params = {
            "user_query": q_str,
            "service_backend": "fts",
            "hits_per_page": max(1, min(int(limit), 50)),
            "page": 1,
        }
        url = f"https://archive.org/services/search/beta/page_production/?{urlencode(params)}"
        return url, json.loads(fetcher(url))

    fallback_used = False
    active_q = q
    try:
        api_url, payload = _run_once(active_q)
    except (HTTPError, RuntimeError) as exc:
        is_400 = (isinstance(exc, HTTPError) and exc.code == 400) or (
            isinstance(exc, RuntimeError) and "HTTP 400" in str(exc)
        )
        if not is_400:
            raise
        err_msg = f"HTTP {exc.code}: {exc.reason}" if isinstance(exc, HTTPError) else str(exc)
        unquoted = re.sub(r"\s+", " ", re.sub(r'["\'()]+', " ", q)).strip()
        if unquoted and unquoted != q:
            try:
                api_url, payload = _run_once(unquoted)
                active_q = unquoted
                fallback_used = True
            except (HTTPError, RuntimeError) as exc2:
                err_msg2 = f"HTTP {exc2.code}: {exc2.reason}" if isinstance(exc2, HTTPError) else str(exc2)
                return {
                    "ok": False,
                    "adapter": "internet-archive-open",
                    "route_scope": "ocr",
                    "original_query": q,
                    "query": unquoted,
                    "fallback_used": True,
                    "api_url": "",
                    "total": 0,
                    "hits": [],
                    "error": f"{err_msg2} (both original and unquoted IA full-text queries rejected)",
                    "note": "IA full-text search rejected query syntax; try fewer boolean terms or browse catalog metadata.",
                }
        else:
            return {
                "ok": False,
                "adapter": "internet-archive-open",
                "route_scope": "ocr",
                "original_query": q,
                "query": q,
                "fallback_used": False,
                "api_url": "",
                "total": 0,
                "hits": [],
                "error": f"{err_msg} (IA full-text search rejected query syntax)",
                "note": "IA full-text search rejected query syntax; simplify terms or query catalog metadata.",
            }

    body = payload.get("response", {}).get("body", {})
    hits_container = body.get("hits", {})
    raw_hits = hits_container.get("hits", []) if isinstance(hits_container, dict) else []
    total = hits_container.get("total", len(raw_hits)) if isinstance(hits_container, dict) else len(raw_hits)
    hits: list[dict[str, Any]] = []
    for item in raw_hits[: max(1, int(limit))]:
        fields = item.get("fields", {}) if isinstance(item, dict) else {}
        ident = str(fields.get("identifier") or "").strip()
        highlight = item.get("highlight", {}) if isinstance(item, dict) else {}
        snippets: list[str] = []
        if isinstance(highlight, dict):
            for vals in highlight.values():
                if isinstance(vals, list):
                    for v in vals:
                        cleaned = re.sub(r"<[^>]+>", "", str(v)).strip()
                        if cleaned:
                            snippets.append(cleaned)
        hits.append({
            "identifier": ident,
            "title": fields.get("title", ""),
            "year": fields.get("year") or fields.get("date", ""),
            "creator": fields.get("creator", ""),
            "url": f"https://archive.org/details/{ident}" if ident else "",
            "snippets": snippets[:3],
        })
    res: dict[str, Any] = {
        "ok": True,
        "adapter": "internet-archive-open",
        "route_scope": "ocr",
        "query": active_q,
        "api_url": api_url,
        "total": total,
        "hits": hits,
        "note": "OCR hits/misses are discovery leads only; open native JP2/PDF page scans to verify.",
    }
    if fallback_used:
        res["fallback_used"] = True
        res["original_query"] = q
    return res


def build_reverse_address_query(street_number: str, street_name: str, city: str = "") -> str:
    """Build an inside-book OCR boolean query for a street address across cardinal-direction variants."""
    num = re.sub(r"[^\w\-]", "", (street_number or "").strip())
    street = re.sub(r"\s+", " ", (street_name or "").replace('"', "").strip())
    if not num or not street:
        raise ValueError("Both street_number and street_name are required for reverse address search.")
    variants = [f'"{num} {street}"']
    if not re.match(r"^(?:[NSEW]\.?|North|South|East|West)\b", street, re.I):
        for d in ("N", "S", "E", "W", "North", "South", "East", "West"):
            variants.append(f'"{num} {d} {street}"')
    addr_clause = "(" + " OR ".join(variants) + ")"
    city_clean = re.sub(r"\s+", " ", (city or "").replace('"', "").strip())
    return f'{addr_clause} AND "{city_clean}"' if city_clean else addr_clause


def query_ia_address(
    street_number: str,
    street_name: str,
    city: str = "",
    *,
    limit: int = 10,
    fetch_fn=None,
) -> dict[str, Any]:
    """Search Internet Archive inside-book OCR by street address to locate households with garbled surname spellings."""
    q = build_reverse_address_query(street_number, street_name, city)
    res = query_ia_fulltext(q, limit=limit, fetch_fn=fetch_fn)
    res["address_inputs"] = {"number": street_number, "street": street_name, "city": city}
    return res


# ---------------------------------------------------------------------------
# Zero-Cloudflare LoC Open Data Channels (Sanborn S3, LC Labs, AmericanStories)
# ---------------------------------------------------------------------------

SANBORN_S3_BASE = "https://loc-sanborn-maps.s3.us-west-2.amazonaws.com"
HF_AMERICAN_STORIES_API = "https://huggingface.co/api/datasets/dell-research-harvard/AmericanStories/tree/main"
HF_AMERICAN_STORIES_RESOLVE = "https://huggingface.co/datasets/dell-research-harvard/AmericanStories/resolve/main"
HF_US_CENSUS_1940_API = "https://huggingface.co/api/datasets/trans-co/us-census/tree/main/1940_cleaned/people"
HF_US_CENSUS_1940_RESOLVE = "https://huggingface.co/datasets/trans-co/us-census/resolve/main/1940_cleaned/people"
NARA_1940_SCAN_BASE = "https://nara-1940-census.s3.us-east-2.amazonaws.com"
NARA_1950_API_SEARCH = "https://1950census.archives.gov/api/search"
NARA_1950_IIIF_BASE = "https://1950census.archives.gov/iiif/2"
US_CENSUS_1940_ATTRIBUTION = (
    "Transcription Collective, US Census: open readings of the handwritten pages, "
    "https://huggingface.co/datasets/trans-co/us-census, CC BY 4.0"
)
DANMUNZ_DIRECTORY_URL = (
    "https://gist.githubusercontent.com/danmunz/85b7725536aed8730d5b7f25018d78c2/raw"
)
DANMUNZ_DIRECTORY_GIST = "https://gist.github.com/danmunz/85b7725536aed8730d5b7f25018d78c2"
DANMUNZ_CACHE_NAME = "danmunz_genealogy_sources.json"

_US_CENSUS_1940_STATES: dict[str, str] = {
    "al": "Alabama", "ar": "Arkansas", "az": "Arizona", "ca": "California",
    "co": "Colorado", "ct": "Connecticut", "dc": "District of Columbia", "de": "Delaware",
    "fl": "Florida", "ga": "Georgia", "ia": "Iowa", "id": "Idaho",
    "il": "Illinois", "in": "Indiana", "ks": "Kansas", "ky": "Kentucky",
    "la": "Louisiana", "ma": "Massachusetts", "md": "Maryland", "me": "Maine",
    "mi": "Michigan", "mn": "Minnesota", "mo": "Missouri", "ms": "Mississippi",
    "mt": "Montana", "nc": "North Carolina", "nd": "North Dakota", "ne": "Nebraska",
    "nh": "New Hampshire", "nj": "New Jersey", "nm": "New Mexico", "nv": "Nevada",
    "ny": "New York", "oh": "Ohio", "ok": "Oklahoma", "or": "Oregon",
    "pa": "Pennsylvania", "ri": "Rhode Island", "sc": "South Carolina", "sd": "South Dakota",
    "tn": "Tennessee", "tx": "Texas", "ut": "Utah", "va": "Virginia",
    "vt": "Vermont", "wa": "Washington", "wi": "Wisconsin", "wv": "West Virginia",
    "wy": "Wyoming",
}
_US_CENSUS_1940_EXCLUDED: dict[str, str] = {
    "ak": "Alaska", "alaska": "Alaska",
    "hi": "Hawaii", "hawaii": "Hawaii",
    "pr": "Puerto Rico", "puerto rico": "Puerto Rico",
    "gu": "Guam", "guam": "Guam",
    "vi": "U.S. Virgin Islands", "virgin islands": "U.S. Virgin Islands",
    "as": "American Samoa", "american samoa": "American Samoa",
}
_US_CENSUS_1940_STATE_LOOKUP: dict[str, str] = {
    **{code: code for code in _US_CENSUS_1940_STATES},
    **{name.lower(): code for code, name in _US_CENSUS_1940_STATES.items()},
    "washington dc": "dc",
    "washington d.c.": "dc",
    "d.c.": "dc",
}
_US_CENSUS_1940_COLS: tuple[str, ...] = (
    "page", "state", "county", "district", "line", "household",
    "name", "relation", "relation_std", "sex", "race", "age", "age_years",
    "marital", "birthplace", "birthplace_std", "citizen",
    "city1935", "county1935", "state1935", "state1935_std",
    "occupation", "industry", "wage", "home_value", "rent", "duplicate_of",
)
LOC_LABS_PACKAGES: dict[str, dict[str, str]] = {
    "digitized-books": {
        "title": "Selected Digitized Books (90k+ books)",
        "metadata_csv": "https://data.labs.loc.gov/digitized-books/metadata.csv",
        "portal": "https://data.labs.loc.gov/digitized-books/",
    },
    "telephone": {
        "title": "Digitized Telephone Directories, 1891-1988 (3,511 reels)",
        "metadata_csv": "https://data.labs.loc.gov/telephone/metadata.csv",
        "portal": "https://data.labs.loc.gov/telephone/",
    },
    "city-directories": {
        "title": "U.S. City Directory Holdings Inventory",
        "metadata_csv": "https://data.labs.loc.gov/directories/by-directory-type/City%20Directories/metadata.csv",
        "portal": "https://data.labs.loc.gov/directories/",
    },
    "stereographs": {
        "title": "Stereograph Card Images, 1850s-1924 (39k+ views)",
        "metadata_csv": "https://data.labs.loc.gov/stereographs/metadata.csv",
        "portal": "https://data.labs.loc.gov/stereographs/",
    },
    "free-to-use": {
        "title": "Free to Use and Reuse Sets",
        "metadata_csv": "https://data.labs.loc.gov/free-to-use/metadata.csv",
        "portal": "https://data.labs.loc.gov/free-to-use/",
    },
}


def _open_archives_cache_dir(cache_dir: Path | str | None = None) -> Path:
    if cache_dir is not None:
        d = Path(cache_dir).expanduser().resolve()
    else:
        try:
            d = resolve_archive_root() / ".cache" / "open_archives"
        except Exception:
            d = Path(tempfile.gettempdir()) / "genealogy_harness_open_archives"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _polite_download_file(url: str, dest: Path, *, timeout: int = 180) -> Path:
    """Stream an open-data CSV or tarball to disk atomically with refusal & length verification (0 retries on 403/429)."""
    import os
    import urllib.error
    import urllib.request
    import uuid

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f"{dest.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.part"
    req = urllib.request.Request(url, headers={"User-Agent": _POLITE_UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            raw_cl = resp.headers.get("Content-Length") if hasattr(resp, "headers") and resp.headers else None
            expected_bytes = int(raw_cl) if (raw_cl and str(raw_cl).strip().isdigit()) else None
            first = b""
            written = 0
            with open(tmp, "wb") as out_f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    if not first:
                        first = chunk[:4096]
                        ref = detect_refusal(status=status, body=first)
                        if ref["is_refusal"]:
                            raise RuntimeError(f"Refusal ({ref['kind']}): {ref['reason']} from {url}")
                    out_f.write(chunk)
                    written += len(chunk)
            if expected_bytes is not None and written < expected_bytes:
                raise RuntimeError(
                    f"Truncated download from {url}: received {written} of {expected_bytes} expected bytes"
                )
    except urllib.error.HTTPError as exc:
        tmp.unlink(missing_ok=True)
        err_body = exc.read(_REFUSAL_LOOK_BYTES) if hasattr(exc, "read") else b""
        ref = detect_refusal(status=exc.code, body=err_body)
        kind_tag = f" [{ref['kind']}]" if ref["is_refusal"] else ""
        raise RuntimeError(f"HTTP {exc.code}{kind_tag} downloading {url} (stopped immediately with 0 retries)") from exc
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dest)
    return dest


def _extract_year(text: str | None) -> int | None:
    m = re.search(r"\b(1[5-9]\d{2}|20\d{2})\b", str(text or ""))
    return int(m.group(1)) if m else None


def _year_in_range(date_text: str | None, y_from: int | None, y_to: int | None) -> bool:
    if y_from is None and y_to is None:
        return True
    y = _extract_year(date_text)
    if y is None:
        return False
    return (y_from is None or y >= y_from) and (y_to is None or y <= y_to)


def _ensure_cached_csv(
    url: str,
    cache_name: str,
    *,
    cache_dir: Path | str | None = None,
    refresh_cache: bool = False,
    fetch_fn=None,
    download_fn=None,
) -> Path:
    dest = _open_archives_cache_dir(cache_dir) / cache_name
    if dest.is_file() and dest.stat().st_size > 0 and not refresh_cache:
        return dest
    if download_fn is not None:
        download_fn(url, dest)
    elif fetch_fn is not None:
        dest.write_text(fetch_fn(url), encoding="utf-8")
    else:
        _polite_download_file(url, dest, timeout=180)
    return dest


def query_sanborn(
    *,
    state: str = "",
    city: str = "",
    county: str = "",
    query: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    list_sheets: str = "",
    limit: int = 25,
    refresh_cache: bool = False,
    cache_dir: Path | str | None = None,
    fetch_fn=None,
    download_fn=None,
) -> dict[str, Any]:
    """Query zero-Cloudflare LoC Sanborn Fire Insurance Maps on AWS Open Data S3."""
    if list_sheets:
        if not state.strip():
            raise ValueError("--list-sheets requires --state (e.g., --state Iowa)")
        prefix = f"maps-by-state/{state.strip()}/data/{list_sheets.strip()}_"
        url = f"{SANBORN_S3_BASE}/?{urlencode({'list-type': '2', 'prefix': prefix, 'max-keys': '1000'})}"
        fetcher = fetch_fn or _polite_fetch_text
        root = ET.fromstring(fetcher(url))
        ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
        sheets: list[dict[str, Any]] = []
        for elem in root.findall("s3:Contents", ns):
            key = elem.findtext("s3:Key", "", ns)
            if not key.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            sheets.append({
                "key": key,
                "filename": Path(key).name,
                "bytes": int(elem.findtext("s3:Size", "0", ns) or 0),
                "url": f"{SANBORN_S3_BASE}/{quote(key, safe='/')}",
            })
        sheets.sort(
            key=lambda item: (
                int(m.group(1)) if (m := re.search(r"_(\d+)\.[a-z]+$", item["filename"].lower())) else 999999,
                item["filename"],
            )
        )
        return {
            "adapter": "loc-sanborn-s3",
            "sanborn_id": list_sheets.strip(),
            "state": state.strip(),
            "sheet_count": len(sheets),
            "sheets": sheets,
        }

    csv.field_size_limit(min(sys.maxsize, 10_000_000))
    csv_path = _ensure_cached_csv(
        f"{SANBORN_S3_BASE}/metadata.csv",
        "sanborn_metadata.csv",
        cache_dir=cache_dir,
        refresh_cache=refresh_cache,
        fetch_fn=fetch_fn,
        download_fn=download_fn,
    )
    st_q, ct_q, co_q, tx_q = (v.strip().lower() for v in (state, city, county, query))
    matches: list[dict[str, Any]] = []
    scanned = 0
    with open(csv_path, "r", encoding="utf-8", errors="replace", newline="") as fh:
        for row in csv.DictReader(fh):
            scanned += 1
            st_val = (row.get("State_text") or row.get("State_Region") or "").strip()
            ct_val = (row.get("City_text") or "").strip()
            co_val = (row.get("County_text") or row.get("County") or "").strip()
            title = (row.get("Title") or "").strip()
            dt = (row.get("Date") or "").strip()
            if st_q and st_q not in st_val.lower():
                continue
            if ct_q and ct_q not in ct_val.lower() and ct_q not in title.lower():
                continue
            if co_q and co_q not in co_val.lower() and co_q not in title.lower():
                continue
            if not _year_in_range(dt, year_from, year_to):
                continue
            if tx_q and tx_q not in " ".join((title, st_val, ct_val, co_val, row.get("Notes") or "", row.get("Location_text") or "")).lower():
                continue
            sid_m = re.search(r"(sanborn[0-9A-Za-z_]+)", row.get("Id") or "")
            sid = sid_m.group(1) if sid_m else ""
            matches.append({
                "sanborn_id": sid,
                "title": title,
                "date": dt,
                "city": ct_val,
                "county": co_val,
                "state": st_val,
                "sheets": int(float(row["Number_of_files"])) if row.get("Number_of_files") else None,
                "loc_url": (row.get("Id") or "").replace("http://", "https://"),
                "s3_prefix": f"{SANBORN_S3_BASE}/maps-by-state/{st_val}/data/{sid}_" if (sid and st_val) else None,
            })
    matches.sort(key=lambda r: (r["date"] or "9999", r["city"], r["sanborn_id"]))
    return {
        "adapter": "loc-sanborn-s3",
        "cache_path": str(csv_path),
        "total_scanned": scanned,
        "total_matches": len(matches),
        "results": matches[: max(1, int(limit))],
    }


def query_loc_labs(
    package: str = "list",
    *,
    query: str = "",
    state: str = "",
    city: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 25,
    refresh_cache: bool = False,
    cache_dir: Path | str | None = None,
    fetch_fn=None,
    download_fn=None,
) -> dict[str, Any]:
    """Query zero-Cloudflare LC Labs open metadata packages (telephone/city directories, books, stereographs)."""
    pkg_key = (package or "list").strip().lower()
    if pkg_key == "list":
        return {"adapter": "loc-labs-open-data", "packages": LOC_LABS_PACKAGES}
    if pkg_key not in LOC_LABS_PACKAGES:
        raise ValueError(f"Unknown LC Labs package {package!r}; choose from: {', '.join(sorted(LOC_LABS_PACKAGES))}")
    csv.field_size_limit(min(sys.maxsize, 10_000_000))
    csv_path = _ensure_cached_csv(
        LOC_LABS_PACKAGES[pkg_key]["metadata_csv"],
        f"labs_{pkg_key}_metadata.csv",
        cache_dir=cache_dir,
        refresh_cache=refresh_cache,
        fetch_fn=fetch_fn,
        download_fn=download_fn,
    )
    tokens = [t.lower() for t in (query or "").split() if t.strip()]
    st_q, ct_q = state.strip().lower(), city.strip().lower()
    results: list[dict[str, Any]] = []
    scanned = 0
    total_matches = 0
    with open(csv_path, "r", encoding="utf-8", errors="replace", newline="") as fh:
        for row in csv.DictReader(fh):
            scanned += 1
            title = (row.get("Title") or row.get("title") or "").strip()
            dt = (row.get("Date") or row.get("date") or row.get("Date_text") or "").strip()
            loc_str = " | ".join(
                filter(
                    None,
                    (
                        row.get("Location_text"), row.get("Location_full_name"), row.get("location"),
                        row.get("location_city"), row.get("location_state"), row.get("State_Region"),
                        row.get("State_region"), row.get("Locality"), row.get("Location_State"),
                    ),
                )
            )
            if st_q and st_q not in loc_str.lower() and st_q not in title.lower():
                continue
            if ct_q and ct_q not in loc_str.lower() and ct_q not in title.lower():
                continue
            if not _year_in_range(dt, year_from, year_to):
                continue
            if tokens:
                blob = " ".join(str(v or "") for v in row.values()).lower()
                if not all(tok in blob for tok in tokens):
                    continue
            total_matches += 1
            if len(results) < max(1, int(limit)):
                item_url = (row.get("Id") or row.get("id") or row.get("url") or row.get("Item_URL") or "").replace("http://", "https://")
                results.append({"title": title, "date": dt, "location": loc_str, "url": item_url})
    return {
        "adapter": "loc-labs-open-data",
        "package": pkg_key,
        "cache_path": str(csv_path),
        "total_scanned": scanned,
        "total_matches": total_matches,
        "results": results,
    }


def query_american_stories(
    *,
    year: int | None = None,
    query: str = "",
    newspaper: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    list_years: bool = False,
    download_year: bool = False,
    limit: int = 25,
    cache_dir: Path | str | None = None,
    fetch_fn=None,
    download_fn=None,
) -> dict[str, Any]:
    """List or search Harvard AmericanStories Chronicling America OCR tarballs (1770-1964, zero Cloudflare)."""
    if list_years or year is None:
        fetcher = fetch_fn or _polite_fetch_text
        items = json.loads(fetcher(HF_AMERICAN_STORIES_API))
        years: list[dict[str, Any]] = []
        for x in items:
            m = re.match(r"^faro_(\d{4})\.tar\.gz$", str(x.get("path") or ""))
            if not m:
                continue
            yr = int(m.group(1))
            if (year_from is not None and yr < year_from) or (year_to is not None and yr > year_to):
                continue
            years.append({
                "year": yr,
                "file": x["path"],
                "size_mib": round(int(x.get("size") or 0) / (1024 * 1024), 1),
                "url": f"{HF_AMERICAN_STORIES_RESOLVE}/{x['path']}",
            })
        years.sort(key=lambda r: r["year"])
        return {"adapter": "harvard-american-stories", "count": len(years), "years": years}

    fname = f"faro_{int(year)}.tar.gz"
    tar_path = _open_archives_cache_dir(cache_dir) / "american_stories" / fname
    if not tar_path.is_file():
        if not download_year:
            raise ValueError(
                f"{fname} is not cached at {tar_path}. Check size with `american-stories --list-years` "
                "and re-run with `--download-year` to fetch this single year tarball."
            )
        url = f"{HF_AMERICAN_STORIES_RESOLVE}/{fname}"
        if download_fn is not None:
            download_fn(url, tar_path)
        else:
            _polite_download_file(url, tar_path, timeout=600)

    if not query.strip():
        return {
            "adapter": "harvard-american-stories",
            "year": int(year),
            "cached_tarball": str(tar_path),
            "size_mib": round(tar_path.stat().st_size / (1024 * 1024), 1),
        }

    tokens = [t.lower() for t in query.split() if t.strip()]
    paper_q = newspaper.strip().lower()
    hits: list[dict[str, Any]] = []
    pages_scanned = 0
    cap = max(1, int(limit))
    with tarfile.open(tar_path, "r:gz") as tf:
        for member in tf:
            if not member.isfile() or not member.name.endswith(".json"):
                continue
            pages_scanned += 1
            fobj = tf.extractfile(member)
            if not fobj:
                continue
            try:
                page = json.loads(fobj.read().decode("utf-8", errors="replace"))
            except Exception:
                continue
            info = page.get("lccn") if isinstance(page.get("lccn"), dict) else {"lccn": page.get("lccn")}
            ed = page.get("edition") if isinstance(page.get("edition"), dict) else {"edition": page.get("edition")}
            page_no = page.get("page_number")
            if page_no in (None, "", "na"):
                pm = re.search(r"_p(\d+)_", member.name)
                page_no = int(pm.group(1)) if pm else None
            paper_name = str(page.get("newspaper_name") or info.get("title") or info.get("lccn") or "")
            if paper_q and paper_q not in f"{paper_name} {info.get('lccn') or ''}".lower():
                continue
            for art in page.get("full articles", []) or []:
                headline = str(art.get("headline") or "")
                body_txt = str(art.get("article") or "")
                combined = f"{headline} {body_txt}".lower()
                if all(tok in combined for tok in tokens):
                    hits.append({
                        "date": ed.get("date") or page.get("date"),
                        "newspaper": paper_name,
                        "lccn": info.get("lccn"),
                        "page": page_no,
                        "headline": headline[:180],
                        "snippet": body_txt[:400],
                    })
                    if len(hits) >= cap:
                        break
            if len(hits) >= cap:
                break
    return {
        "adapter": "harvard-american-stories",
        "route_scope": "ocr",
        "year": int(year),
        "query": query,
        "pages_scanned": pages_scanned,
        "returned": len(hits),
        "hits": hits,
        "note": "OCR hits/misses are discovery leads only; inspect original newspaper page scans to verify.",
    }


# ---------------------------------------------------------------------------
# Transcription Collective Open 1940 U.S. Census (CC BY 4.0) & NARA T627 S3
# ---------------------------------------------------------------------------


def _normalize_nara_1940_page(page: str) -> str:
    """Normalize either a bare `population-schedules/...` page path or a full NARA S3 scan URL."""
    cleaned = (page or "").strip()
    if not cleaned:
        return ""
    low = cleaned.lower()
    prefix = NARA_1940_SCAN_BASE.lower().rstrip("/") + "/"
    if low.startswith(prefix):
        cleaned = cleaned[len(prefix):]
    return cleaned.lstrip("/")


def nara_1940_scan_url(page: str) -> str:
    """Resolve a `trans-co/us-census` `page` path to its direct public-domain NARA T627 S3 scan URL."""
    cleaned = (page or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith(("http://", "https://")):
        return cleaned
    return f"{NARA_1940_SCAN_BASE}/{quote(cleaned.lstrip('/'), safe='/')}"


def _resolve_us_census_1940_state(state: str) -> str:
    key = re.sub(r"\s+", " ", (state or "").strip().lower())
    if not key:
        raise ValueError("--state is required (e.g. 'ca', 'California', 'md', 'ny', or 'dc')")
    if key in _US_CENSUS_1940_EXCLUDED:
        label = _US_CENSUS_1940_EXCLUDED[key]
        raise ValueError(
            f"{label} is not included in trans-co/us-census (the 1940 open dataset covers the 48 contiguous U.S. states and D.C. only; "
            "Alaska, Hawaii, Puerto Rico, and other territories are excluded)."
        )
    code = _US_CENSUS_1940_STATE_LOOKUP.get(key)
    if not code:
        raise ValueError(f"Unrecognized U.S. state '{state}' (expected 2-letter code or state name among 48 contiguous states + DC)")
    return code


def _sql_lit(val: str) -> str:
    cleaned = str(val).replace("\x00", "")
    return "'" + cleaned.replace("'", "''") + "'"


def _build_us_census_1940_sql(
    source_expr: str,
    *,
    name_tokens: list[str],
    county: str,
    district: str,
    age: int | None,
    age_tol: int,
    birthplace: str,
    city1935: str,
    occupation: str,
    household_page: str,
    household: str,
    include_duplicates: bool,
    limit: int,
) -> tuple[str, list[Any]]:
    cols = ", ".join(_US_CENSUS_1940_COLS)
    clauses: list[str] = []
    params: list[Any] = []
    if not include_duplicates and not household_page:
        clauses.append("duplicate_of IS NULL")
    if household_page:
        clauses.append("page = ?")
        params.append(household_page.strip().lstrip("/"))
        if household:
            clauses.append("lower(coalesce(household, '')) = ?")
            params.append(household.strip().lower())
    for tok in name_tokens:
        clauses.append("lower(coalesce(name, '')) LIKE ?")
        params.append(f"%{tok}%")
    if county:
        c_slug = re.sub(r"\s+", "-", county.strip().lower())
        clauses.append("(lower(coalesce(county, '')) LIKE ? OR lower(coalesce(county, '')) LIKE ?)")
        params.extend([f"%{county.strip().lower()}%", f"%{c_slug}%"])
    if district:
        clauses.append("lower(coalesce(district, '')) = ?")
        params.append(district.strip().lower())
    if age is not None:
        tol = max(0, int(age_tol))
        clauses.append("age_years BETWEEN ? AND ?")
        params.extend([int(age) - tol, int(age) + tol])
    if birthplace:
        bp = f"%{birthplace.strip().lower()}%"
        clauses.append("(lower(coalesce(birthplace_std, '')) LIKE ? OR lower(coalesce(birthplace, '')) LIKE ?)")
        params.extend([bp, bp])
    if city1935:
        c35 = f"%{city1935.strip().lower()}%"
        clauses.append(
            "(lower(coalesce(city1935, '')) LIKE ? OR lower(coalesce(county1935, '')) LIKE ? OR lower(coalesce(state1935_std, '')) LIKE ?)"
        )
        params.extend([c35, c35, c35])
    if occupation:
        occ = f"%{occupation.strip().lower()}%"
        clauses.append("(lower(coalesce(occupation, '')) LIKE ? OR lower(coalesce(industry, '')) LIKE ?)")
        params.extend([occ, occ])

    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    order_sql = " ORDER BY line ASC" if household_page else " ORDER BY county, district, page, line"
    sql = f"SELECT {cols} FROM read_parquet({source_expr}){where_sql}{order_sql} LIMIT {max(1, int(limit))}"
    return sql, params


def _interpolate_sql_for_cli(sql: str, params: list[Any]) -> str:
    parts = sql.split("?")
    if len(parts) - 1 != len(params):
        raise RuntimeError("Internal SQL parameter mismatch")
    out: list[str] = [parts[0]]
    for p, tail in zip(params, parts[1:]):
        if isinstance(p, int):
            out.append(str(p))
        else:
            out.append(_sql_lit(str(p)))
        out.append(tail)
    return "".join(out)


def _run_parquet_census_query(
    parquet_target: str,
    *,
    is_remote: bool,
    name_tokens: list[str],
    county: str,
    district: str,
    age: int | None,
    age_tol: int,
    birthplace: str,
    city1935: str,
    occupation: str,
    household_page: str,
    household: str,
    include_duplicates: bool,
    limit: int,
) -> tuple[str, list[dict[str, Any]]]:
    """Execute a 1940 census Parquet query via Python duckdb, duckdb CLI, or pyarrow (in preference order)."""
    # 1. Python `duckdb` module
    try:
        import duckdb  # type: ignore
    except ImportError:
        duckdb = None  # type: ignore

    if duckdb is not None:
        con = duckdb.connect(":memory:")
        try:
            sql, params = _build_us_census_1940_sql(
                "?",
                name_tokens=name_tokens,
                county=county,
                district=district,
                age=age,
                age_tol=age_tol,
                birthplace=birthplace,
                city1935=city1935,
                occupation=occupation,
                household_page=household_page,
                household=household,
                include_duplicates=include_duplicates,
                limit=limit,
            )
            cur = con.execute(sql, [parquet_target, *params])
            col_names = [d[0] for d in (cur.description or [])]
            rows = [dict(zip(col_names, r)) for r in cur.fetchall()]
            return "duckdb-python", rows
        finally:
            con.close()

    # 2. System `duckdb` CLI binary (version-independent across Python 3.11-3.15+)
    duckdb_bin = shutil.which("duckdb")
    if duckdb_bin:
        sql, params = _build_us_census_1940_sql(
            _sql_lit(parquet_target),
            name_tokens=name_tokens,
            county=county,
            district=district,
            age=age,
            age_tol=age_tol,
            birthplace=birthplace,
            city1935=city1935,
            occupation=occupation,
            household_page=household_page,
            household=household,
            include_duplicates=include_duplicates,
            limit=limit,
        )
        full_sql = _interpolate_sql_for_cli(sql, params)
        proc = subprocess.run(
            [duckdb_bin, "-json", "-c", full_sql],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"duckdb CLI failed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()[:400]}")
        raw = (proc.stdout or "").strip()
        rows = json.loads(raw) if raw else []
        return "duckdb-cli", rows

    # 3. Python `pyarrow.parquet` (local cached state Parquet only)
    if not is_remote:
        try:
            import pyarrow.parquet as pq  # type: ignore
        except ImportError:
            pq = None  # type: ignore
        if pq is not None:
            pf = pq.ParquetFile(parquet_target)
            avail_cols = [c for c in _US_CENSUS_1940_COLS if c in pf.schema.names]
            rows: list[dict[str, Any]] = []
            c_low = county.strip().lower()
            c_slug = re.sub(r"\s+", "-", c_low)
            d_low = district.strip().lower()
            bp_low = birthplace.strip().lower()
            c35_low = city1935.strip().lower()
            occ_low = occupation.strip().lower()
            hp_norm = household_page.strip().lstrip("/")
            hh_low = household.strip().lower()
            tol = max(0, int(age_tol))
            cap = max(1, int(limit))
            for batch in pf.iter_batches(batch_size=32768, columns=avail_cols):
                for rec in batch.to_pylist():
                    if not include_duplicates and not hp_norm and rec.get("duplicate_of") is not None:
                        continue
                    if hp_norm and str(rec.get("page") or "") != hp_norm:
                        continue
                    if hp_norm and hh_low and str(rec.get("household") or "").strip().lower() != hh_low:
                        continue
                    if name_tokens:
                        nm = str(rec.get("name") or "").lower()
                        if not all(tok in nm for tok in name_tokens):
                            continue
                    if c_low:
                        ct = str(rec.get("county") or "").lower()
                        if c_low not in ct and c_slug not in ct:
                            continue
                    if d_low and str(rec.get("district") or "").strip().lower() != d_low:
                        continue
                    if age is not None:
                        ay = rec.get("age_years")
                        if ay is None or abs(int(ay) - int(age)) > tol:
                            continue
                    if bp_low:
                        bp_blob = f"{rec.get('birthplace_std') or ''} {rec.get('birthplace') or ''}".lower()
                        if bp_low not in bp_blob:
                            continue
                    if c35_low:
                        c35_blob = f"{rec.get('city1935') or ''} {rec.get('county1935') or ''} {rec.get('state1935_std') or ''}".lower()
                        if c35_low not in c35_blob:
                            continue
                    if occ_low:
                        occ_blob = f"{rec.get('occupation') or ''} {rec.get('industry') or ''}".lower()
                        if occ_low not in occ_blob:
                            continue
                    rows.append(rec)
                    if len(rows) >= cap:
                        break
                if len(rows) >= cap:
                    break
            if hp_norm:
                rows.sort(key=lambda r: int(r.get("line") or 0))
            return "pyarrow", rows

    raise RuntimeError(
        "No Parquet query backend is installed (checked Python `duckdb`, `duckdb` CLI, and `pyarrow`). "
        "Install one to query 1940 U.S. Census state Parquet files locally or over HTTPS: "
        "`brew install duckdb` (recommended across all Python versions) or `pip install 'genealogy-harness[census]'`."
    )


def query_us_census_1940(
    *,
    state: str = "",
    name: str = "",
    surname: str = "",
    given: str = "",
    county: str = "",
    district: str = "",
    age: int | None = None,
    age_tol: int = 3,
    birthplace: str = "",
    city1935: str = "",
    occupation: str = "",
    household_page: str = "",
    household: str = "",
    include_duplicates: bool = False,
    list_states: bool = False,
    download_state: bool = False,
    remote_parquet: bool = False,
    fetch_scan: str = "",
    scan_dest: Path | str | None = None,
    limit: int = 25,
    cache_dir: Path | str | None = None,
    fetch_fn=None,
    download_fn=None,
    query_rows_fn=None,
) -> dict[str, Any]:
    """Query Transcription Collective's open CC-BY-4.0 1940 U.S. Census Parquets & fetch NARA T627 S3 scans."""
    if fetch_scan.strip():
        norm_scan = _normalize_nara_1940_page(fetch_scan)
        url = nara_1940_scan_url(norm_scan)
        fname = Path(norm_scan).name or "nara_1940_scan.jpg"
        dest = Path(scan_dest).expanduser().resolve() if scan_dest else (_open_archives_cache_dir(cache_dir) / "us_census_1940" / "scans" / fname)
        if download_fn is not None:
            download_fn(url, dest)
        else:
            _polite_download_file(url, dest, timeout=180)
        head = dest.read_bytes()[:12] if dest.is_file() else b""
        if not head.startswith(b"\xff\xd8\xff"):
            chal = detect_http200_challenge(content_type="", payload=head, expected_kind="image")
            raise RuntimeError(
                f"Downloaded NARA scan at {dest} is not a valid JPEG (challenge={chal.get('challenge_type') or 'unknown'})."
            )
        return {
            "adapter": "us-census-1940-open",
            "page": norm_scan,
            "scan_url": url,
            "saved_path": str(dest),
            "bytes": dest.stat().st_size,
            "source_license": "U.S. National Archives (RG 29, microfilm T627), public domain",
        }

    if list_states or (not state.strip() and not household_page.strip()):
        fetcher = fetch_fn or _polite_fetch_text
        items = json.loads(fetcher(HF_US_CENSUS_1940_API))
        states: list[dict[str, Any]] = []
        for x in items:
            m = re.match(r"^1940_cleaned/people/([a-z]{2})\.parquet$", str(x.get("path") or ""))
            if not m:
                continue
            st_code = m.group(1)
            states.append({
                "state": st_code,
                "name": _US_CENSUS_1940_STATES.get(st_code, st_code.upper()),
                "file": x["path"],
                "size_mib": round(int(x.get("size") or 0) / (1024 * 1024), 1),
                "url": f"{HF_US_CENSUS_1940_RESOLVE}/{st_code}.parquet",
            })
        states.sort(key=lambda r: r["state"])
        return {
            "adapter": "us-census-1940-open",
            "count": len(states),
            "total_mib": round(sum(s["size_mib"] for s in states), 1),
            "excluded_territories": ["Alaska", "Hawaii", "Puerto Rico", "other territories"],
            "attribution": US_CENSUS_1940_ATTRIBUTION,
            "states": states,
        }

    # Normalize full NARA S3 scan URLs passed to --household-page and infer state if omitted
    hh_page_norm = _normalize_nara_1940_page(household_page)
    st_input = state.strip()
    if not st_input and hh_page_norm:
        pm = re.match(r"^population-schedules/([a-z]{2})/", hh_page_norm.lower())
        if pm:
            st_input = pm.group(1)
    st_code = _resolve_us_census_1940_state(st_input)
    remote_url = f"{HF_US_CENSUS_1940_RESOLVE}/{st_code}.parquet"
    parquet_path = _open_archives_cache_dir(cache_dir) / "us_census_1940" / f"{st_code}.parquet"

    if download_state and not parquet_path.is_file():
        if download_fn is not None:
            download_fn(remote_url, parquet_path)
        else:
            _polite_download_file(remote_url, parquet_path, timeout=600)

    tokens_raw = " ".join(part for part in (name, surname, given) if part and part.strip())
    name_tokens = [t.lower() for t in re.split(r"[\s,]+", tokens_raw) if t.strip()]
    has_query = any([name_tokens, county.strip(), district.strip(), age is not None, birthplace.strip(), city1935.strip(), occupation.strip(), hh_page_norm])

    if download_state and not has_query:
        return {
            "adapter": "us-census-1940-open",
            "state": st_code,
            "state_name": _US_CENSUS_1940_STATES[st_code],
            "cached_parquet": str(parquet_path),
            "size_mib": round(parquet_path.stat().st_size / (1024 * 1024), 1),
            "attribution": US_CENSUS_1940_ATTRIBUTION,
        }

    if not has_query:
        raise ValueError("Provide at least one filter (--name/--surname/--given, --county, --district, --age, --birthplace, --city1935, --occupation, or --household-page) or pass --download-state.")

    use_remote = False
    target = str(parquet_path)
    if not parquet_path.is_file():
        if remote_parquet:
            use_remote = True
            target = remote_url
        elif query_rows_fn is None:
            raise ValueError(
                f"{st_code}.parquet is not cached at {parquet_path}. Check size with `us-census-1940 --list-states`, "
                "re-run with `--download-state` to cache this state offline, or pass `--remote-parquet` (with duckdb) to query over HTTPS."
            )

    if query_rows_fn is not None:
        backend, rows = "injected", list(query_rows_fn(target, {
            "state": st_code,
            "name_tokens": name_tokens,
            "county": county,
            "district": district,
            "age": age,
            "age_tol": age_tol,
            "birthplace": birthplace,
            "city1935": city1935,
            "occupation": occupation,
            "household_page": hh_page_norm,
            "household": household,
            "include_duplicates": include_duplicates,
            "limit": limit,
        }))
    else:
        backend, rows = _run_parquet_census_query(
            target,
            is_remote=use_remote,
            name_tokens=name_tokens,
            county=county,
            district=district,
            age=age,
            age_tol=age_tol,
            birthplace=birthplace,
            city1935=city1935,
            occupation=occupation,
            household_page=hh_page_norm,
            household=household,
            include_duplicates=include_duplicates,
            limit=limit,
        )

    enriched: list[dict[str, Any]] = []
    for r in rows[: max(1, int(limit))]:
        item = dict(r)
        item["scan_url"] = nara_1940_scan_url(str(item.get("page") or ""))
        enriched.append(item)

    return {
        "adapter": "us-census-1940-open",
        "route_scope": "ocr",
        "lead_only": True,
        "backend": backend,
        "source": target,
        "state": st_code,
        "state_name": _US_CENSUS_1940_STATES[st_code],
        "returned": len(enriched),
        "hits": enriched,
        "attribution": US_CENSUS_1940_ATTRIBUTION,
        "note": (
            "PP-OCR machine readings (~92% letter-for-letter name agreement; not human-verified; excludes AK/HI/PR). "
            "Treat hits and misses as discovery leads only — inspect the primary NARA T627 `scan_url` (or `--fetch-scan <page>`) before citing or patching."
        ),
    }


# ---------------------------------------------------------------------------
# U.S. National Archives Open 1950 U.S. Census Search API & IIIF Scans
# ---------------------------------------------------------------------------

_US_CENSUS_1950_STATES: dict[str, str] = {
    **_US_CENSUS_1940_STATES,
    "ak": "Alaska",
    "hi": "Hawaii",
    "pr": "Puerto Rico",
    "gu": "Guam",
    "vi": "Virgin Islands",
    "as": "American Samoa",
    "cz": "Panama Canal Zone",
}
_US_CENSUS_1950_STATE_LOOKUP: dict[str, str] = {
    **{code: code.upper() for code in _US_CENSUS_1950_STATES},
    **{name.lower(): code.upper() for code, name in _US_CENSUS_1950_STATES.items()},
    "washington dc": "DC",
    "washington d.c.": "DC",
    "d.c.": "DC",
}


def nara_1950_scan_url(image_path: str, *, width: int = 2400) -> str:
    """Build a direct public-domain NARA 1950 Census IIIF JPEG scan URL from an API `image` path."""
    cleaned = (image_path or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith(("http://", "https://")):
        if cleaned.endswith("/info.json"):
            base = cleaned[: -len("/info.json")]
            return f"{base}/full/{max(400, int(width))},/0/default.jpg"
        return cleaned
    return f"{NARA_1950_IIIF_BASE}/{quote(cleaned.lstrip('/'), safe='')}/full/{max(400, int(width))},/0/default.jpg"


def query_us_census_1950(
    *,
    state: str = "",
    county: str = "",
    ed: str = "",
    name: str = "",
    page: int = 1,
    size: int = 25,
    fetch_scan: str = "",
    scan_dest: Path | str | None = None,
    width: int = 2400,
    cache_dir: Path | str | None = None,
    fetch_fn=None,
    download_fn=None,
) -> dict[str, Any]:
    """Query NARA's open 1950 U.S. Census JSON API & download primary IIIF JPEG scans (zero Cloudflare)."""
    if fetch_scan.strip():
        url = nara_1950_scan_url(fetch_scan, width=width)
        raw_name = Path(fetch_scan.strip().split("/full/")[0].split("?")[0]).name
        fname = raw_name if raw_name.lower().endswith((".jpg", ".jpeg")) else "nara_1950_scan.jpg"
        dest = (
            Path(scan_dest).expanduser().resolve()
            if scan_dest
            else (_open_archives_cache_dir(cache_dir) / "us_census_1950" / "scans" / fname)
        )
        if download_fn is not None:
            download_fn(url, dest)
        else:
            _polite_download_file(url, dest, timeout=180)
        head = dest.read_bytes()[:12] if dest.is_file() else b""
        if not head.startswith(b"\xff\xd8\xff"):
            chal = detect_http200_challenge(content_type="", payload=head, expected_kind="image")
            raise RuntimeError(
                f"Downloaded NARA 1950 scan at {dest} is not a valid JPEG (challenge={chal.get('challenge_type') or 'unknown'})."
            )
        return {
            "adapter": "us-census-1950-open",
            "image": fetch_scan.strip(),
            "scan_url": url,
            "saved_path": str(dest),
            "bytes": dest.stat().st_size,
            "source_license": "U.S. National Archives (RG 29, 1950 Census), public domain",
        }

    params: dict[str, str] = {
        "page": str(max(1, int(page))),
        "size": str(max(1, min(100, int(size)))),
    }
    st_clean = re.sub(r"\s+", " ", (state or "").strip().lower())
    if st_clean:
        st_abbr = _US_CENSUS_1950_STATE_LOOKUP.get(st_clean)
        if not st_abbr:
            raise ValueError(f"Unrecognized 1950 U.S. Census state/territory '{state}' (e.g. CA, NY, PR, DC)")
        params["state"] = st_abbr
    if county.strip():
        params["county"] = county.strip()
    if ed.strip():
        params["ed"] = ed.strip()
    if name.strip():
        params["name"] = name.strip()
    if len(params) <= 2:
        raise ValueError("Provide at least one filter (--state, --county, --ed, or --name) or pass --fetch-scan.")

    url = f"{NARA_1950_API_SEARCH}?{urlencode(params)}"
    fetcher = fetch_fn or _polite_fetch_text
    payload = json.loads(fetcher(url))
    raw_results = payload.get("results") or []
    hits: list[dict[str, Any]] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        img_path = str(item.get("image") or "")
        hi_names = ((item.get("highlight") or {}).get("transcribe.name") or [])
        hits.append({
            "schedule_id": item.get("scheduleId"),
            "state": item.get("state"),
            "abbr": item.get("abbr"),
            "county": item.get("county"),
            "ed": item.get("ed"),
            "image": img_path,
            "scan_url": nara_1950_scan_url(img_path, width=width),
            "matched_names": hi_names,
            "transcribed_rows": len(item.get("transcribe") or []),
            "viewer_url": f"https://1950census.archives.gov/search/?{urlencode({'state': item.get('abbr') or '', 'county': item.get('county') or '', 'ed': item.get('ed') or ''})}",
        })
    return {
        "adapter": "us-census-1950-open",
        "route_scope": "ocr",
        "lead_only": True,
        "query_url": url,
        "total": int(payload.get("total") or 0),
        "page": int(payload.get("page") or page),
        "returned": len(hits),
        "hits": hits,
        "note": (
            "Official NARA 1950 Census name index is machine-assisted OCR (lead-only; covers all 50 states, D.C., and Puerto Rico/territories). "
            "Inspect/download the primary IIIF `scan_url` (or `--fetch-scan <image>`) before citing or patching."
        ),
    }


# ---------------------------------------------------------------------------
# Global Community Genealogy Source Directory (Dan Munz JSON, 116+ countries)
# ---------------------------------------------------------------------------

_COUNTRY_ALIASES: dict[str, str] = {
    "us": "united states",
    "usa": "united states",
    "u.s.": "united states",
    "u.s.a.": "united states",
    "uk": "united kingdom",
    "u.k.": "united kingdom",
    "england": "united kingdom",
    "scotland": "united kingdom",
    "wales": "united kingdom",
    "czech republic": "czechia",
    "bohemia": "czechia",
    "moravia": "czechia",
    "prussia": "germany",
}


def sync_source_directory(
    *,
    cache_dir: Path | str | None = None,
    refresh: bool = True,
    fetch_fn=None,
    download_fn=None,
) -> dict[str, Any]:
    """Download and cache Dan Munz's global genealogy-sources-by-country.json directory."""
    dest = _open_archives_cache_dir(cache_dir) / DANMUNZ_CACHE_NAME
    if refresh or not dest.is_file() or dest.stat().st_size == 0:
        if download_fn is not None:
            download_fn(DANMUNZ_DIRECTORY_URL, dest)
        elif fetch_fn is not None:
            dest.write_text(fetch_fn(DANMUNZ_DIRECTORY_URL), encoding="utf-8")
        else:
            _polite_download_file(DANMUNZ_DIRECTORY_URL, dest, timeout=120)
    data = json.loads(dest.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "countries" not in data:
        raise ValueError(f"Unexpected source directory JSON schema at {dest}")
    counts = (data.get("metadata") or {}).get("counts") or {}
    return {
        "directory_source": DANMUNZ_DIRECTORY_GIST,
        "cache_path": str(dest),
        "countries_or_territories": counts.get("countries_or_territories", len(data.get("countries") or {})),
        "regional_and_community_groups": counts.get(
            "regional_and_community_groups", len(data.get("regional_and_community") or {})
        ),
        "total_entries": counts.get(
            "total_entries",
            len(data.get("general") or [])
            + sum(len(v) for v in (data.get("regional_and_community") or {}).values() if isinstance(v, list))
            + sum(len(v) for v in (data.get("countries") or {}).values() if isinstance(v, list)),
        ),
    }


def _resolve_directory_attributions(entries: list[dict[str, Any]], metadata: dict[str, Any]) -> list[str]:
    repos = metadata.get("repositories") or []
    repo_index: list[tuple[str, str]] = []
    for r in repos:
        if not isinstance(r, dict):
            continue
        credit = str(r.get("credit") or "").strip()
        if not credit:
            continue
        for key in ("url", "download"):
            u = str(r.get(key) or "").strip().rstrip("/")
            if u:
                repo_index.append((u.lower(), credit))
    seen: set[str] = set()
    credits: list[str] = []
    for e in entries:
        for ref in e.get("references") or []:
            r_low = str(ref or "").strip().lower()
            if not r_low:
                continue
            for prefix, credit in repo_index:
                if r_low.startswith(prefix) and credit not in seen:
                    seen.add(credit)
                    credits.append(credit)
            if "x.com/uuuutya" in r_low:
                c = "@Uuuutya (archival file-title search tip: https://x.com/Uuuutya/status/2137940068425982159)"
                if c not in seen:
                    seen.add(c)
                    credits.append(c)
            if "x.com/emiramverdi" in r_low:
                c = "@EmiramVerdi (ArcHive lead: https://x.com/EmiramVerdi/status/2138009079427592672)"
                if c not in seen:
                    seen.add(c)
                    credits.append(c)
    return credits


def discover_sources(
    *,
    country: str = "",
    region: str = "",
    query: str = "",
    language: str = "",
    access_filter: str = "all",
    include_general: bool = False,
    include_guidance: bool = False,
    sync: bool = False,
    limit: int = 25,
    cache_dir: Path | str | None = None,
    archive_root: Path | None = None,
    fetch_fn=None,
    download_fn=None,
) -> dict[str, Any]:
    """Search the cached global genealogy source directory (116+ countries) with live gatekeeper cross-checks & attributions."""
    cache_path = _open_archives_cache_dir(cache_dir) / DANMUNZ_CACHE_NAME
    if sync or (not cache_path.is_file() and (fetch_fn is not None or download_fn is not None)):
        sync_source_directory(cache_dir=cache_dir, refresh=True, fetch_fn=fetch_fn, download_fn=download_fn)
    if not cache_path.is_file():
        raise ValueError(
            f"Global source directory is not cached at {cache_path}. Run `genealogy open-archives discover --sync` first."
        )

    data = json.loads(cache_path.read_text(encoding="utf-8"))
    metadata = data.get("metadata") or {}
    c_raw = country.strip().lower()
    c_norm = _COUNTRY_ALIASES.get(c_raw, c_raw)
    r_low = region.strip().lower()
    lang_low = language.strip().lower()
    q_tokens = [t.lower() for t in query.split() if t.strip()]
    af = (access_filter or "all").strip().lower()
    if af not in {"all", "open", "browser_only", "gated", "unknown", "non_gated"}:
        raise ValueError(f"Unsupported --access-filter '{access_filter}'")

    candidates: list[tuple[str, str, dict[str, Any]]] = []
    if include_general or (not c_norm and not r_low):
        for item in data.get("general") or []:
            if isinstance(item, dict):
                candidates.append(("general", "general", item))
    for grp, items in (data.get("regional_and_community") or {}).items():
        if not isinstance(items, list):
            continue
        if r_low and r_low not in grp.lower():
            continue
        if c_norm and not r_low:
            # Also include regional groups explicitly mentioning the country name
            if c_norm not in grp.lower():
                continue
        for item in items:
            if isinstance(item, dict):
                candidates.append(("regional_and_community", grp, item))
    for cname, items in (data.get("countries") or {}).items():
        if not isinstance(items, list):
            continue
        if c_norm and c_norm != cname.lower() and c_norm not in cname.lower():
            continue
        if r_low and not c_norm:
            continue
        for item in items:
            if isinstance(item, dict):
                candidates.append(("countries", cname, item))

    matched: list[dict[str, Any]] = []
    total_matched = 0
    cap = max(1, int(limit))
    for section, group, item in candidates:
        langs = item.get("language") or []
        if isinstance(langs, str):
            langs = [langs]
        if lang_low and not any(lang_low in str(lg).lower() for lg in langs):
            continue
        url = str(item.get("url") or "").strip()
        src_name = str(item.get("source") or "").strip()
        notes = str(item.get("notes") or "").strip()
        if q_tokens:
            blob = f"{src_name} {notes} {url} {group}".lower()
            if not all(tok in blob for tok in q_tokens):
                continue
        gate = check_host(url, archive_root=archive_root) if url else {"status": "unknown", "host": ""}
        acc_status = str(gate.get("status") or "unknown")
        if af == "non_gated" and acc_status == "gated":
            continue
        if af not in {"all", "non_gated"} and acc_status != af:
            continue
        total_matched += 1
        if len(matched) < cap:
            rec: dict[str, Any] = {
                "section": section,
                "group": group,
                "source": src_name,
                "url": url,
                "language": langs,
                "notes": notes,
                "access_status": acc_status,
                "references": item.get("references") or [],
            }
            if gate.get("adapter_id"):
                rec["adapter_id"] = gate["adapter_id"]
            if gate.get("gate_type"):
                rec["gate_type"] = gate["gate_type"]
            if gate.get("portal"):
                rec["portal"] = gate["portal"]
            matched.append(rec)

    res: dict[str, Any] = {
        "adapter": "global-source-directory",
        "directory_source": DANMUNZ_DIRECTORY_GIST,
        "cache_path": str(cache_path),
        "filters": {
            "country": country,
            "region": region,
            "query": query,
            "language": language,
            "access_filter": af,
        },
        "total_matches": total_matched,
        "returned": len(matched),
        "results": matched,
        "attributions": _resolve_directory_attributions(matched, metadata),
        "note": (
            "Directory entries are discovery leads curated across community repositories; respect each entry's "
            "`access_status` (`open` vs `browser_only` vs `gated` vs `unknown`) and never batch-fetch `unknown` or `gated` URLs unattended."
        ),
    }
    if include_guidance and isinstance(metadata.get("search_guidance"), dict):
        sg = metadata["search_guidance"]
        res["search_guidance"] = {
            k: sg[k]
            for k in ("selection", "reading_records", "finding_aids", "archival_file_titles", "military_unit_diaries", "archive_requests", "evidence_limits")
            if k in sg
        }
    return res


def _cognomix_slug(text: str) -> str:
    s = (text or "").strip().upper()
    s = re.sub(r"['\u2019`]", "_", s)
    s = re.sub(r"\s+", "_", s)
    return re.sub(r"[^A-Z0-9_\-]", "", s)


def parse_cognomix_province_html(html_text: str) -> dict[str, float]:
    """Extract {comune_name: weight} from a Cognomix province surname distribution page."""
    counts: dict[str, float] = {}
    for m in re.finditer(
        r"<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>\s*([0-9]+(?:[.,][0-9]+)?)\s*</td>",
        html_text or "",
        re.I | re.S,
    ):
        comune = re.sub(r"<[^>]+>", "", m.group(1)).strip()
        val_str = m.group(2).replace(",", ".")
        if comune and len(comune) <= 60:
            try:
                counts[comune] = max(counts.get(comune, 0.0), float(val_str))
            except ValueError:
                pass
    for m in re.finditer(
        r'mappe-dei-cognomi-italiani/[^"\'<>]+/[^"\'<>]+/[^"\'<>]+/([A-Za-z0-9_\-%]+)[^<>]*>([^<]+)<([^<\n]{0,40})',
        html_text or "",
        re.I,
    ):
        label = m.group(2).strip() or m.group(1).replace("_", " ").title()
        tail = m.group(3)
        num_m = re.search(r"([0-9]+(?:[.,][0-9]+)?)", tail)
        weight = float(num_m.group(1).replace(",", ".")) if num_m else 1.0
        if label and label.lower() not in {"italia", "mappa", "cognomi"}:
            counts[label] = max(counts.get(label, 0.0), weight)
    return counts


def triangulate_cognomix_surnames(
    surnames: list[str],
    region: str,
    province: str,
    *,
    limit: int = 15,
    fetch_fn=None,
) -> dict[str, Any]:
    """Intersect commune distributions of 2+ linked surnames within an Italian province."""
    cleaned = [s.strip() for s in surnames if s and s.strip()]
    if len(cleaned) < 2:
        raise ValueError("Provide at least 2 surnames (e.g. spouses or chain-migration neighbors) to triangulate.")
    reg_slug = _cognomix_slug(region)
    prov_slug = _cognomix_slug(province)
    if not reg_slug or not prov_slug:
        raise ValueError("Both --region and --province are required for Cognomix commune triangulation.")

    fetcher = fetch_fn or _polite_fetch_text
    per_surname: dict[str, dict[str, float]] = {}
    urls: dict[str, str] = {}
    for s in cleaned:
        slug = _cognomix_slug(s)
        url = f"https://www.cognomix.it/mappe-dei-cognomi-italiani/{quote(slug)}/{quote(reg_slug)}/{quote(prov_slug)}"
        urls[s] = url
        per_surname[s] = parse_cognomix_province_html(fetcher(url))

    all_comuni: dict[str, str] = {}
    norm_maps: dict[str, dict[str, float]] = {}
    for s, cmap in per_surname.items():
        nm: dict[str, float] = {}
        for cname, w in cmap.items():
            key = cname.strip().lower()
            all_comuni.setdefault(key, cname.strip())
            nm[key] = w
        norm_maps[s] = nm

    ranked: list[dict[str, Any]] = []
    for key, display_name in all_comuni.items():
        present = {s: norm_maps[s][key] for s in cleaned if key in norm_maps[s]}
        if not present:
            continue
        combined = round(sum(math.log1p(v) for v in present.values()) * (len(present) ** 2), 3)
        ranked.append({
            "comune": display_name,
            "matched_surnames_count": len(present),
            "total_surnames_queried": len(cleaned),
            "surname_weights": present,
            "score": combined,
        })

    ranked.sort(key=lambda r: (-r["matched_surnames_count"], -r["score"], r["comune"]))
    overlapping = [r for r in ranked if r["matched_surnames_count"] >= 2]
    return {
        "adapter": "cognomix-surname-triangulate",
        "lead_only": True,
        "surnames": cleaned,
        "region": reg_slug,
        "province": prov_slug,
        "urls": urls,
        "overlapping_comuni_count": len(overlapping),
        "candidates": (overlapping or ranked)[: max(1, int(limit))],
        "note": "Onomastic triangulation narrows candidate villages only; verify in Antenati civil registers, parish books, or Liste di Leva.",
    }


class _HTMLTableParser(HTMLParser):
    """Lightweight stdlib HTML table extractor for open state-archive result tables."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._cur_table: list[list[str]] = []
        self._cur_row: list[str] = []
        self._cur_cell: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t == "table":
            self._in_table = True
            self._cur_table = []
        elif t == "tr" and self._in_table:
            self._in_row = True
            self._cur_row = []
        elif t in ("td", "th") and self._in_row:
            self._in_cell = True
            self._cur_cell = []

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cur_cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("td", "th") and self._in_cell:
            self._in_cell = False
            self._cur_row.append(re.sub(r"\s+", " ", "".join(self._cur_cell)).strip())
        elif t == "tr" and self._in_row:
            self._in_row = False
            if any(self._cur_row):
                self._cur_table.append(self._cur_row)
        elif t == "table" and self._in_table:
            self._in_table = False
            if self._cur_table:
                self.tables.append(self._cur_table)


def query_italy_leva(
    archive: str,
    surname: str,
    *,
    given: str = "",
    comune: str = "",
    limit: int = 25,
    fetch_fn=None,
) -> dict[str, Any]:
    """Query open Salerno (`assa.cultura.gov.it`) or Cosenza (`postercosenza.cultura.gov.it`) Liste di Leva."""
    arch = (archive or "").strip().lower()
    sname = (surname or "").strip()
    if not sname:
        raise ValueError("surname is required for italy-leva search")
    fetcher = fetch_fn or _polite_fetch_text
    if arch == "salerno":
        params = {"cognome": sname}
        if given.strip():
            params["nome"] = given.strip()
        if comune.strip():
            params["comune"] = comune.strip()
        url = f"https://assa.cultura.gov.it/vistadb/listeleva.php?{urlencode(params)}"
        adapter_id = "salerno-liste-di-leva"
    elif arch == "cosenza":
        params = {"cognome": sname}
        if given.strip():
            params["nome"] = given.strip()
        if comune.strip():
            params["luogo_nascita"] = comune.strip()
        url = f"https://postercosenza.cultura.gov.it/ricerca-anagrafica/?{urlencode(params)}"
        adapter_id = "cosenza-postercosenza"
    else:
        raise ValueError(f"Unsupported italy-leva archive '{archive}' (expected 'salerno' or 'cosenza')")

    html_text = fetcher(url)
    tp = _HTMLTableParser()
    tp.feed(html_text)
    rows: list[dict[str, str] | list[str]] = []
    for tbl in tp.tables:
        if len(tbl) < 2:
            continue
        headers = [h.strip().lower() for h in tbl[0]]
        use_dict = any(headers) and len(set(headers)) == len(headers)
        for r in tbl[1:]:
            if use_dict and len(r) == len(headers):
                rows.append(dict(zip(tbl[0], r)))
            else:
                rows.append(r)
            if len(rows) >= max(1, int(limit)):
                break
        if len(rows) >= max(1, int(limit)):
            break
    return {
        "adapter": adapter_id,
        "archive": arch,
        "surname": sname,
        "given": given,
        "comune": comune,
        "url": url,
        "rows_returned": len(rows),
        "rows": rows,
    }


def format_brief_hints(
    text: str,
    max_archives: int = 3,
    max_gated: int = 5,
    *,
    archive_root: Path | None = None,
) -> list[str]:
    """Return 0-2 compact markdown bullet lines for `brief_compiler.py` (~35-70 tokens max)."""
    res = lookup_archives(text, archive_root=archive_root)
    lines: list[str] = []
    if res["open_archives"]:
        bits = [f"{a['name']} (`{a['host']}`)" for a in res["open_archives"][:max_archives]]
        lines.append(f"- **Open Non-Browser Archives:** {'; '.join(bits)}")
    low_txt = (text or "").lower()
    yrs = [int(y) for y in re.findall(r"\b(1[6-9]\d\d|20\d\d)\b", low_txt)]
    is_1940_era = (
        "1940" in low_txt
        or any(1920 <= y <= 1950 for y in yrs)
        or (bool(yrs) and 1840 <= min(yrs) <= 1940 <= max(yrs))
    )
    is_1950_era = (
        "1950" in low_txt
        or any(1930 <= y <= 1965 for y in yrs)
        or (bool(yrs) and 1850 <= min(yrs) <= 1950 <= max(yrs))
    )
    if "us_general" in res["matched_regions"] and is_1940_era:
        lines.append(
            "- **Open 1940 U.S. Census (48 states + DC):** `genealogy open-archives us-census-1940 --state <st> --surname <name>` (OCR lead + direct NARA T627 S3 scan)."
        )
    if ({"us_general", "puerto_rico"} & set(res["matched_regions"])) and is_1950_era:
        lines.append(
            "- **Open 1950 U.S. Census (50 states + DC + PR):** `genealogy open-archives us-census-1950 --state <st> --name <name>` (NARA API lead + direct IIIF scan)."
        )
    if res["gated_hosts"]:
        low = (text or "").lower()
        sorted_gated = sorted(
            res["gated_hosts"],
            key=lambda g: (
                0 if (g["host"] in low or any(_term_matches(kw, low) for kw in g.get("keywords", ()))) else 1,
                0 if g["gate_type"] in ("anubis_pow", "mod_repudiator_pow") else 1,
                g["host"],
            ),
        )
        g_bits = [f"`{g['host']}` ({g['gate_type']})" for g in sorted_gated[:max_gated]]
        lines.append(f"- **Gated Hosts (SKIP / NEVER BYPASS):** {', '.join(g_bits)}")
    if not res["open_archives"]:
        cache_file = (
            (archive_root / ".cache" / "open_archives" / DANMUNZ_CACHE_NAME)
            if archive_root is not None
            else (_open_archives_cache_dir() / DANMUNZ_CACHE_NAME)
        )
        if cache_file.is_file():
            lines.append(
                "- **Global Source Directory (116 countries cached):** run `genealogy open-archives discover --country \"<country>\"` to surface additional primary leads & attributions."
            )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    lu = sub.add_parser("lookup", help="Look up open non-browser archives and gated hosts for a country/locality/region")
    lu.add_argument("query", nargs="+", help="Country, region, city, or record-type keywords")
    lu.add_argument("--compact", action="store_true")
    lu.add_argument("--json", action="store_true")

    ck = sub.add_parser("check", help="Check whether a URL or host is an open adapter, browser-only portal, or gated host")
    ck.add_argument("target", help="URL or hostname to check")
    ck.add_argument("--json", action="store_true")
    ck.add_argument(
        "--require-open",
        action="store_true",
        help="Allow only registered open non-browser adapters (exit 0=open, 2=gated, 3=browser_only, 4=unknown).",
    )

    ls = sub.add_parser("list", help="List registered open archive adapters, browser-only portals, and gated hosts")
    ls.add_argument("--gated-only", action="store_true")
    ls.add_argument("--region", default="", help="Optional country/region filter (e.g. 'sweden', 'czechia', 'ireland')")
    ls.add_argument("--json", action="store_true")

    pl = sub.add_parser("parse-links", help="Extract links from a saved HTML page via stdlib html.parser")
    pl.add_argument("html_file", help="Path to local HTML file (or '-' for stdin)")
    pl.add_argument("--base-url", default="", help="Optional base URL to resolve relative hrefs")
    pl.add_argument("--filter", dest="filter_pattern", default=None, help="Optional regex filter across URL/text/title")
    pl.add_argument("--limit", type=int, default=100)
    pl.add_argument("--json", action="store_true")

    iaf = sub.add_parser("ia-fulltext", help="Search inside digitized book/directory OCR text on Internet Archive")
    iaf.add_argument("query", nargs="+", help="Full-text query string")
    iaf.add_argument("--limit", type=int, default=10)
    iaf.add_argument("--json", action="store_true")

    iaa = sub.add_parser("ia-address", help="Reverse street-address inside-book OCR search on Internet Archive")
    iaa.add_argument("--number", required=True, help="Street building number")
    iaa.add_argument("--street", required=True, help="Street name without number")
    iaa.add_argument("--city", default="", help="Optional city/town filter")
    iaa.add_argument("--limit", type=int, default=10)
    iaa.add_argument("--json", action="store_true")

    cog = sub.add_parser("cognomix-triangulate", help="Intersect 2+ surnames across communes in an Italian province via Cognomix")
    cog.add_argument("--surnames", required=True, help="Comma-separated surnames (2+ required)")
    cog.add_argument("--region", required=True, help="Italian region (e.g. 'CAMPANIA', 'CALABRIA', 'SICILIA')")
    cog.add_argument("--province", required=True, help="Italian province name (e.g. 'NAPOLI', 'COSENZA')")
    cog.add_argument("--limit", type=int, default=15)
    cog.add_argument("--json", action="store_true")

    ilv = sub.add_parser("italy-leva", help="Query open Southern Italian provincial Liste di Leva (Salerno or Cosenza)")
    ilv.add_argument("--archive", required=True, choices=("salerno", "cosenza"))
    ilv.add_argument("--surname", required=True)
    ilv.add_argument("--given", default="")
    ilv.add_argument("--comune", default="")
    ilv.add_argument("--limit", type=int, default=25)
    ilv.add_argument("--json", action="store_true")

    sb = sub.add_parser("sanborn", help="Search LoC Sanborn Fire Insurance Maps via AWS Open Data S3 (zero Cloudflare)")
    sb.add_argument("--state", default="", help="U.S. state name (e.g. Iowa, Massachusetts)")
    sb.add_argument("--city", default="", help="City or town name")
    sb.add_argument("--county", default="", help="County name")
    sb.add_argument("--query", default="", help="Optional free-text filter")
    sb.add_argument("--year-from", type=int, default=None)
    sb.add_argument("--year-to", type=int, default=None)
    sb.add_argument("--list-sheets", default="", help="Sanborn volume ID (e.g. sanborn02552_004) to list S3 JPEG sheets")
    sb.add_argument("--refresh-cache", action="store_true")
    sb.add_argument("--limit", type=int, default=25)
    sb.add_argument("--json", action="store_true")

    ll = sub.add_parser("loc-labs", help="Search LC Labs open metadata packages (telephone/city directories, books, stereographs)")
    ll.add_argument("package", nargs="?", default="list", choices=("list", *sorted(LOC_LABS_PACKAGES)))
    ll.add_argument("--query", default="")
    ll.add_argument("--state", default="")
    ll.add_argument("--city", default="")
    ll.add_argument("--year-from", type=int, default=None)
    ll.add_argument("--year-to", type=int, default=None)
    ll.add_argument("--refresh-cache", action="store_true")
    ll.add_argument("--limit", type=int, default=25)
    ll.add_argument("--json", action="store_true")

    ams = sub.add_parser("american-stories", help="List or search Harvard AmericanStories Chronicling America OCR tarballs (1770-1964)")
    ams.add_argument("--list-years", action="store_true", help="List available year tarballs and sizes from Hugging Face")
    ams.add_argument("--year", type=int, default=None, help="Specific year tarball to search locally")
    ams.add_argument("--download-year", action="store_true", help="Download the requested year tarball into local cache if missing")
    ams.add_argument("--query", default="", help="All-tokens search query across article headlines & OCR text")
    ams.add_argument("--newspaper", default="", help="Optional newspaper title or LCCN filter")
    ams.add_argument("--year-from", type=int, default=None)
    ams.add_argument("--year-to", type=int, default=None)
    ams.add_argument("--limit", type=int, default=25)
    ams.add_argument("--json", action="store_true")

    c40 = sub.add_parser(
        "us-census-1940",
        help="Search Transcription Collective's open CC-BY-4.0 1940 U.S. Census (48 states + DC) & fetch NARA T627 S3 scans",
    )
    c40.add_argument("--list-states", action="store_true", help="List all 49 available state Parquet files and sizes")
    c40.add_argument("--state", default="", help="2-letter state code or name (48 contiguous states + DC; excludes AK/HI/PR)")
    c40.add_argument("--download-state", action="store_true", help="Download and cache this state's Parquet file offline")
    c40.add_argument("--remote-parquet", action="store_true", help="Query Hugging Face Parquet directly via HTTPS (requires duckdb)")
    c40.add_argument("--name", default="", help="Full or partial name tokens (all tokens matched case-insensitively)")
    c40.add_argument("--surname", default="", help="Surname token filter")
    c40.add_argument("--given", default="", help="Given-name token filter")
    c40.add_argument("--county", default="", help="County substring filter")
    c40.add_argument("--district", default="", help="Exact Enumeration District (e.g. 21-15)")
    c40.add_argument("--age", type=int, default=None, help="Target age in 1940")
    c40.add_argument("--age-tol", type=int, default=3, help="Age tolerance (+/- years, default 3)")
    c40.add_argument("--birthplace", default="", help="Birthplace substring filter")
    c40.add_argument("--city1935", default="", help="1935 residence city/county/state substring filter")
    c40.add_argument("--occupation", default="", help="Occupation or industry substring filter")
    c40.add_argument("--household-page", default="", help="Exact `page` path to fetch full household / page lines")
    c40.add_argument("--household", default="", help="Optional household number filter when using --household-page")
    c40.add_argument("--include-duplicates", action="store_true", help="Include double-photographed pages (excluded by default)")
    c40.add_argument("--fetch-scan", default="", help="Download the primary NARA T627 JPEG scan for a `page` path")
    c40.add_argument("--scan-dest", default="", help="Optional output path when using --fetch-scan")
    c40.add_argument("--limit", type=int, default=25)
    c40.add_argument("--json", action="store_true")

    c50 = sub.add_parser(
        "us-census-1950",
        help="Search NARA's open 1950 U.S. Census JSON API (all states + DC + PR) & fetch IIIF scans",
    )
    c50.add_argument("--state", default="", help="2-letter state/territory code or name (e.g. CA, NY, PR, DC)")
    c50.add_argument("--county", default="", help="County or municipio filter")
    c50.add_argument("--ed", default="", help="Enumeration District filter (e.g. 38-243)")
    c50.add_argument("--name", default="", help="Name search query")
    c50.add_argument("--page", type=int, default=1)
    c50.add_argument("--size", type=int, default=25)
    c50.add_argument("--fetch-scan", default="", help="Download primary NARA 1950 IIIF JPEG scan for an API `image` path")
    c50.add_argument("--scan-dest", default="", help="Optional output path when using --fetch-scan")
    c50.add_argument("--width", type=int, default=2400, help="IIIF JPEG width when using --fetch-scan (default 2400)")
    c50.add_argument("--json", action="store_true")

    disc = sub.add_parser(
        "discover",
        help="Search Dan Munz's cached 116-country genealogy source directory with gatekeeper status & repository attributions",
    )
    disc.add_argument("--sync", action="store_true", help="Download/refresh the latest genealogy-sources-by-country.json into cache")
    disc.add_argument("--country", default="", help="Country or territory filter (e.g. Germany, Italy, Poland, Croatia, United States)")
    disc.add_argument("--region", default="", help="Regional/community group filter (e.g. Galicia, Habsburg, Jewish, passenger)")
    disc.add_argument("--query", default="", help="Keyword filter across source title, notes, and URL")
    disc.add_argument("--language", default="", help="Language filter (e.g. German, Italian, Polish, English)")
    disc.add_argument(
        "--access-filter",
        default="all",
        choices=("all", "open", "browser_only", "gated", "unknown", "non_gated"),
        help="Filter results by live open_archives gatekeeper status",
    )
    disc.add_argument("--include-general", action="store_true", help="Include worldwide `general` resources alongside country/region hits")
    disc.add_argument("--guidance", action="store_true", help="Include structured archival search_guidance (file titles, military diaries, finding aids)")
    disc.add_argument("--limit", type=int, default=25)
    disc.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "ia-fulltext":
        res = query_ia_fulltext(" ".join(args.query), limit=args.limit)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        print(f"Internet Archive FTS ({res['total']} total hits for {res['query']!r}; showing {len(res['hits'])}):")
        for h in res["hits"]:
            print(f"  - [{h['year'] or '?'}] {h['title']} ({h['url']})")
            for snip in h["snippets"]:
                print(f'      "{snip}"')
        return 0

    if args.command == "ia-address":
        res = query_ia_address(args.number, args.street, args.city, limit=args.limit)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        print(f"Internet Archive Reverse-Address FTS ({res['total']} total hits for {res['query']!r}):")
        for h in res["hits"]:
            print(f"  - [{h['year'] or '?'}] {h['title']} ({h['url']})")
            for snip in h["snippets"]:
                print(f'      "{snip}"')
        return 0

    if args.command == "cognomix-triangulate":
        s_list = [x.strip() for x in args.surnames.split(",") if x.strip()]
        res = triangulate_cognomix_surnames(s_list, args.region, args.province, limit=args.limit)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        print(
            f"Cognomix Triangulation ({', '.join(res['surnames'])} in {res['province']}, {res['region']}): "
            f"{res['overlapping_comuni_count']} overlapping comune(s)"
        )
        for c in res["candidates"]:
            print(f"  - {c['comune']} (matched {c['matched_surnames_count']}/{c['total_surnames_queried']}, score={c['score']}): {c['surname_weights']}")
        return 0

    if args.command == "italy-leva":
        res = query_italy_leva(args.archive, args.surname, given=args.given, comune=args.comune, limit=args.limit)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        print(f"Italy Liste di Leva [{res['archive']}] ({res['rows_returned']} row(s) from {res['url']}):")
        for row in res["rows"]:
            print(f"  - {row}")
        return 0

    if args.command == "sanborn":
        res = query_sanborn(
            state=args.state,
            city=args.city,
            county=args.county,
            query=args.query,
            year_from=args.year_from,
            year_to=args.year_to,
            list_sheets=args.list_sheets,
            limit=args.limit,
            refresh_cache=args.refresh_cache,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        if "sheets" in res:
            print(f"Sanborn S3 sheets for {res['sanborn_id']} ({res['state']}): {res['sheet_count']} sheet(s)")
            for sh in res["sheets"]:
                print(f"  - {sh['filename']} ({sh['bytes']} B): {sh['url']}")
            return 0
        print(f"Sanborn Maps ({res['total_matches']} matches across {res['total_scanned']} rows; showing {len(res['results'])}):")
        for r in res["results"]:
            print(f"  - [{r['date'] or '?'}] {r['city']}, {r['state']} — {r['sanborn_id']} ({r['sheets'] or '?'} sheets) | {r['title']}")
        return 0

    if args.command == "loc-labs":
        res = query_loc_labs(
            args.package,
            query=args.query,
            state=args.state,
            city=args.city,
            year_from=args.year_from,
            year_to=args.year_to,
            limit=args.limit,
            refresh_cache=args.refresh_cache,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        if "packages" in res:
            print("LC Labs Open Data Packages (zero Cloudflare):")
            for k, meta in res["packages"].items():
                print(f"  - {k}: {meta['title']} ({meta['portal']})")
            return 0
        print(f"LC Labs [{res['package']}] ({res['total_matches']} matches across {res['total_scanned']} rows; showing {len(res['results'])}):")
        for r in res["results"]:
            print(f"  - [{r['date'] or '?'}] {r['title']} ({r['location']}) | {r['url']}")
        return 0

    if args.command == "american-stories":
        res = query_american_stories(
            year=args.year,
            query=args.query,
            newspaper=args.newspaper,
            year_from=args.year_from,
            year_to=args.year_to,
            list_years=args.list_years,
            download_year=args.download_year,
            limit=args.limit,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        if "years" in res:
            print(f"Harvard AmericanStories ({res['count']} year tarball(s)):")
            for y in res["years"]:
                print(f"  - {y['year']}: {y['file']} ({y['size_mib']} MiB)")
            return 0
        if "hits" in res:
            print(f"Harvard AmericanStories {res['year']} ({res['returned']} hit(s) across {res['pages_scanned']} pages):")
            for h in res["hits"]:
                print(f"  - [{h['date'] or '?'}] {h['newspaper']} p.{h['page'] or '?'} — {h['headline'] or '(no headline)'}")
            return 0
        print(f"Cached {res['cached_tarball']} ({res['size_mib']} MiB)")
        return 0

    if args.command == "us-census-1940":
        res = query_us_census_1940(
            state=args.state,
            name=args.name,
            surname=args.surname,
            given=args.given,
            county=args.county,
            district=args.district,
            age=args.age,
            age_tol=args.age_tol,
            birthplace=args.birthplace,
            city1935=args.city1935,
            occupation=args.occupation,
            household_page=args.household_page,
            household=args.household,
            include_duplicates=args.include_duplicates,
            list_states=args.list_states,
            download_state=args.download_state,
            remote_parquet=args.remote_parquet,
            fetch_scan=args.fetch_scan,
            scan_dest=args.scan_dest or None,
            limit=args.limit,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        if "saved_path" in res:
            print(f"Saved NARA 1940 T627 scan ({res['bytes']} B): {res['saved_path']}\n  URL: {res['scan_url']}")
            return 0
        if "states" in res:
            print(f"Open 1940 U.S. Census ({res['count']} state Parquets, {res['total_mib']} MiB total; excludes AK/HI/PR):")
            for st in res["states"]:
                print(f"  - {st['state'].upper()} ({st['name']}): {st['size_mib']} MiB")
            return 0
        if "cached_parquet" in res:
            print(f"Cached 1940 Census {res['state_name']} ({res['size_mib']} MiB): {res['cached_parquet']}")
            return 0
        print(
            f"Open 1940 U.S. Census [{res['state_name']}] via {res['backend']} "
            f"({res['returned']} hit(s); OCR lead-only — verify primary scan):"
        )
        for h in res["hits"]:
            print(
                f"  - {h.get('name') or '?'} | {h.get('relation_std') or h.get('relation') or '?'}, "
                f"age {h.get('age_years') if h.get('age_years') is not None else (h.get('age') or '?')}, "
                f"bp {h.get('birthplace_std') or h.get('birthplace') or '?'} | "
                f"{h.get('county') or '?'} ED {h.get('district') or '?'} hh {h.get('household') or '?'} line {h.get('line') or '?'}"
            )
            if h.get("occupation") or h.get("city1935"):
                print(f"      occ: {h.get('occupation') or '-'} ({h.get('industry') or '-'}) | 1935: {h.get('city1935') or '-'} {h.get('state1935_std') or ''}".rstrip())
            print(f"      scan: {h['scan_url']}")
        print(f"Attribution: {res['attribution']}")
        return 0

    if args.command == "us-census-1950":
        res = query_us_census_1950(
            state=args.state,
            county=args.county,
            ed=args.ed,
            name=args.name,
            page=args.page,
            size=args.size,
            fetch_scan=args.fetch_scan,
            scan_dest=args.scan_dest or None,
            width=args.width,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        if "saved_path" in res:
            print(f"Saved NARA 1950 scan ({res['bytes']} B): {res['saved_path']}\n  URL: {res['scan_url']}")
            return 0
        print(f"Open 1950 U.S. Census ({res['total']} total hits, showing {res['returned']}; OCR lead-only — verify primary scan):")
        for h in res["hits"]:
            names_str = ", ".join(h["matched_names"][:5]) if h.get("matched_names") else "(ED match)"
            print(f"  - {h.get('county') or '?'}, {h.get('abbr') or '?'} ED {h.get('ed') or '?'} [{names_str}]")
            print(f"      scan: {h['scan_url']}")
        return 0

    if args.command == "discover":
        if args.sync and not any([args.country, args.region, args.query, args.language, args.include_general, args.guidance]):
            info = sync_source_directory(refresh=True)
            if args.json:
                print(json.dumps(info, indent=2, ensure_ascii=False))
                return 0
            print(
                f"Synced global source directory: {info['total_entries']} entries across "
                f"{info['countries_or_territories']} countries/territories & {info['regional_and_community_groups']} regional groups\n"
                f"  Cache: {info['cache_path']}"
            )
            return 0
        res = discover_sources(
            country=args.country,
            region=args.region,
            query=args.query,
            language=args.language,
            access_filter=args.access_filter,
            include_general=args.include_general,
            include_guidance=args.guidance,
            sync=args.sync,
            limit=args.limit,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        print(
            f"Global Source Directory ({res['total_matches']} match(es), showing {res['returned']}; "
            f"access={res['filters']['access_filter']}):"
        )
        for item in res["results"]:
            tag = item["access_status"].upper()
            if item.get("gate_type"):
                tag += f":{item['gate_type']}"
            elif item.get("adapter_id"):
                tag += f":{item['adapter_id']}"
            langs = ", ".join(item["language"]) if item.get("language") else "?"
            print(f"  - [{tag}] {item['source']} ({item['group']} | {langs}) — {item['url']}")
            if item.get("notes"):
                print(f"      {item['notes'][:180]}")
        if res.get("attributions"):
            print("Source Acknowledgments:")
            for cr in res["attributions"]:
                print(f"  - {cr}")
        if res.get("search_guidance"):
            print("Search Guidance:")
            for k, v in res["search_guidance"].items():
                print(f"  - {k}: {v}")
        return 0

    if args.command == "parse-links":
        raw_html = sys.stdin.read() if args.html_file == "-" else Path(args.html_file).read_text(encoding="utf-8", errors="replace")
        doc = parse_html_document(raw_html, base_url=args.base_url)
        links = extract_html_links(raw_html, base_url=args.base_url, filter_pattern=args.filter_pattern)
        shown = links[: max(0, args.limit)]
        if args.json:
            print(json.dumps({"parser": doc["parser"], "title": doc["title"], "total_links": len(links), "links": shown}, indent=2, ensure_ascii=False))
            return 0
        print(f"Parsed HTML via {doc['parser']} (title={doc['title']!r}): {len(links)} link(s) matched (showing {len(shown)})")
        for item in shown:
            label = item["text"] or item["title"] or "(no text)"
            print(f"  - {label}: {item['url']}")
        return 0

    if args.command == "lookup":
        q = " ".join(args.query)
        res = lookup_archives(q)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        if args.compact:
            hints = format_brief_hints(q)
            print("\n".join(hints) if hints else f"No open-archive or gated-host matches for: {q}")
            return 0
        print(f"Open Archive Registry lookup: {q!r} (regions: {', '.join(res['matched_regions']) or 'none'})")
        if res["open_archives"]:
            print("Open Non-Browser Archives:")
            for a in res["open_archives"]:
                print(f"  - [{a['id']}] {a['name']} — {a['endpoint']} | {a['holdings']}")
        else:
            print("Open Non-Browser Archives: none matched")
        if res["gated_hosts"]:
            print("Known Gated Hosts (SKIP / DO NOT BYPASS):")
            for g in res["gated_hosts"]:
                print(f"  - {g['host']} [{g['gate_type']}]: {g['reason']} -> {g['open_alternative']}")
        return 0

    if args.command == "check":
        res = check_host(args.target)
        access_code = {"open": 0, "gated": 2, "browser_only": 3}.get(res["status"], 4)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return access_code if args.require_open else 0
        st = res["status"].upper()
        if res.get("route_scope"):
            print(f"[{res['route_scope'].upper()}] {res['target']} | {res['coverage_guidance']}")
        if res["status"] == "gated":
            print(f"[{st}] {res['host']} ({res['gate_type']}): {res['reason']} | Alt: {res['open_alternative']}")
            return 2
        if res["status"] == "browser_only":
            print(f"[{st}] {res['host']} ({res['portal']}, max <={res['max_concurrency']}): {res['local_first']} | {res['guidance']}")
            return 3
        if res["status"] == "open":
            print(f"[{st}] {res['host']} ({res['adapter_id']}): {res['endpoint']}")
            return 0
        print(f"[UNKNOWN] {res['host'] or args.target}: not in open/gated/browser_only registry")
        return access_code if args.require_open else 0

    open_list, browser_list, gated_list = _load_custom_registry()
    reg_filter = args.region.strip().lower()
    if reg_filter:
        open_list = tuple(a for a in open_list if any(reg_filter in r.lower() for r in a.regions) or any(reg_filter in k.lower() for k in a.keywords))
        gated_list = tuple(g for g in gated_list if any(reg_filter in r.lower() for r in g.regions) or any(reg_filter in k.lower() for k in g.keywords))

    payload = {
        "open_archives": [] if args.gated_only else [asdict(a) for a in open_list],
        "browser_only_portals": [] if (args.gated_only or reg_filter) else [asdict(p) for p in browser_list],
        "gated_hosts": [asdict(g) for g in gated_list],
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    if not args.gated_only:
        print(f"Open Non-Browser Primary Archives ({len(open_list)}):")
        for a in open_list:
            print(f"  - {a.id}: {a.name} ({a.host}) — {a.holdings}")
        if not reg_filter:
            print(f"Browser-Only Portals ({len(browser_list)}):")
            for p in browser_list:
                print(f"  - {p.host} ({p.name}, max <={p.max_concurrency}): {p.local_first}")
    print(f"Known Gated Hosts to Skip ({len(gated_list)}):")
    for g in gated_list:
        print(f"  - {g.host} [{g.gate_type}] -> {g.open_alternative}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
