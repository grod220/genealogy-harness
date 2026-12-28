"""Cached, retry-safe CLI helper for Portale Antenati registry search and IIIF retrieval."""

import argparse
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
ROOT = _resolve_archive_root()
CACHE_DIR = ROOT / ".cache/antenati"
MIN_IIIF_IMAGE_BYTES = 5120
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
ANTENATI_HEADERS = {
    "User-Agent": BROWSER_UA,
    "Referer": "https://antenati.cultura.gov.it/",
    "Accept": "text/html,application/json,image/jpeg,*/*;q=0.8",
}


class BlockedError(RuntimeError):
    """Raised when Portale Antenati returns HTTP 403 or a Cloudflare challenge."""


class EmptyResponseError(RuntimeError):
    """Raised when Portale Antenati returns an empty, truncated, or invalid payload after retries."""


def _is_valid_jpeg_payload(data):
    """Return True when bytes carry JPEG SOI and trailing EOI markers."""
    return len(data) >= 4 and data.startswith(b"\xff\xd8") and b"\xff\xd9" in data[-16:]


def http_get(url, timeout=45, retries=3, min_bytes=1, initial_delay=1.0, require_jpeg=False):
    """Fetch bytes from Portale Antenati with exponential backoff on transient failures.

    Retries transient HTTP 429/5xx, network errors, and empty/truncated HTTP 200 payloads
    (e.g., 0-byte or <5KB IIIF JPEG responses, FRIC-062).
    Never attempts to bypass HTTP 403 / Cloudflare blocks; raises BlockedError immediately.
    """
    delay = float(initial_delay)
    min_required = max(1, int(min_bytes))
    for attempt in range(retries + 1):
        req = Request(url, headers=ANTENATI_HEADERS)
        try:
            with urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                if b"cf-browser-verification" in data or b"Just a moment..." in data[:4096]:
                    raise BlockedError(f"Cloudflare challenge encountered at {url}")
                bad_reason = None
                if len(data) < min_required:
                    bad_reason = (
                        f"Empty/truncated response ({len(data)} bytes < {min_required} min) at {url}"
                    )
                elif require_jpeg and not _is_valid_jpeg_payload(data):
                    bad_reason = f"Incomplete or non-JPEG IIIF response ({len(data)} bytes) at {url}"
                if bad_reason:
                    if attempt < retries:
                        time.sleep(delay)
                        delay *= 2.0
                        continue
                    raise EmptyResponseError(f"{bad_reason} after {retries + 1} attempts")
                return data
        except HTTPError as err:
            if err.code == 403:
                raise BlockedError(f"HTTP 403 Forbidden at {url} (stopping without bypass)") from err
            if err.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(delay)
                delay *= 2.0
                continue
            raise
        except (URLError, TimeoutError, HTTPException):
            if attempt < retries:
                time.sleep(delay)
                delay *= 2.0
                continue
            raise
    raise EmptyResponseError(f"Failed to fetch {url} after {retries + 1} attempts")


def parse_page_spec(spec, max_page=None):
    """Parse a 1-based page specification like '1,3-5,42' into a sorted unique list."""
    pages = set()
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a_str, b_str = part.split("-", 1)
            a, b = int(a_str.strip()), int(b_str.strip())
            if a < 1 or b < a:
                raise ValueError(f"Invalid page range: {part}")
            for p in range(a, b + 1):
                if max_page is None or p <= max_page:
                    pages.add(p)
        else:
            p = int(part)
            if p < 1:
                raise ValueError(f"Invalid page number: {part}")
            if max_page is None or p <= max_page:
                pages.add(p)
    return sorted(pages)


def _extract_iiif_text(value):
    """Normalize an IIIF v2/v3 label or metadata value into a plain string."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        for item in value:
            txt = _extract_iiif_text(item)
            if txt:
                return txt
        return ""
    if isinstance(value, dict):
        if "@value" in value:
            return _extract_iiif_text(value["@value"])
        for v in value.values():
            txt = _extract_iiif_text(v)
            if txt:
                return txt
    return ""


def _parse_archive_name(text):
    """Extract an Italian State Archive or repository name from Antenati breadcrumb/HTML text."""
    if not text:
        return ""
    cleaned = " ".join(re.sub(r"<[^>]+>", " ", str(text)).split())
    m = re.search(r"(Archivio di Stato di [^>\|\n;/]+)", cleaned, re.I)
    if m:
        return m.group(1).strip(" -–—:,.")
    if ">" in cleaned:
        first = cleaned.split(">", 1)[0].strip(" -–—:,.")
        if first and any(kw in first.lower() for kw in ("archivio", "sezione", "comune", "biblioteca", "diocesi")):
            return first
    return ""


def derive_publisher(manifest_summary, explicit_publisher=None):
    """Resolve the archival publisher for an Antenati acquisition.

    Uses explicit_publisher verbatim when supplied; otherwise derives the real
    repository (e.g., Archivio di Stato di Firenze / Milano / Palermo)
    from Antenati manifest metadata instead of hardcoding a single archive.
    """
    if explicit_publisher and str(explicit_publisher).strip():
        return str(explicit_publisher).strip()
    if isinstance(manifest_summary, dict):
        pub = str(manifest_summary.get("publisher") or "").strip()
        if pub:
            return pub
        for field_name in ("archive", "archival_context", "label", "description"):
            arch = _parse_archive_name(manifest_summary.get(field_name, ""))
            if arch:
                return arch if "portale antenati" in arch.lower() else f"{arch} / Portale Antenati"
    return "Portale Antenati"


def extract_manifest_summary(ark_id, raw_manifest):
    """Normalize an Antenati IIIF v2/v3 manifest into a compact page list."""
    label = _extract_iiif_text(raw_manifest.get("label"))
    description = _extract_iiif_text(raw_manifest.get("description"))
    archival_context = ""
    for item in raw_manifest.get("metadata", []) or []:
        if not isinstance(item, dict):
            continue
        k = _extract_iiif_text(item.get("label")).lower()
        v = _extract_iiif_text(item.get("value"))
        if any(tag in k for tag in ("contesto", "conservatore", "archivio", "istituto")):
            archival_context = v
            break
    archive = (
        _parse_archive_name(archival_context)
        or _parse_archive_name(label)
        or _parse_archive_name(description)
        or _parse_archive_name(_extract_iiif_text(raw_manifest.get("attribution")))
        or _parse_archive_name(_extract_iiif_text(raw_manifest.get("requiredStatement")))
    )
    if not archive and isinstance(raw_manifest.get("provider"), list):
        for prov in raw_manifest["provider"]:
            if isinstance(prov, dict):
                archive = _parse_archive_name(_extract_iiif_text(prov.get("label")))
                if archive:
                    break
    publisher = (
        archive if (archive and "portale antenati" in archive.lower())
        else (f"{archive} / Portale Antenati" if archive else "Portale Antenati")
    )
    pages = []
    # IIIF v2 sequences/canvases
    canvases = []
    if "sequences" in raw_manifest:
        for seq in raw_manifest.get("sequences", []):
            canvases.extend(seq.get("canvases", []))
    elif "items" in raw_manifest:
        canvases = raw_manifest.get("items", [])

    for idx, canvas in enumerate(canvases, 1):
        c_label = canvas.get("label", str(idx))
        if isinstance(c_label, dict):
            c_label = next(iter(c_label.values()), [str(idx)])[0]
        c_id = canvas.get("@id") or canvas.get("id") or ""
        # Extract IIIF image service base URL
        service_url = ""
        images = canvas.get("images") or []
        if images:
            res = images[0].get("resource") or {}
            svc = res.get("service") or {}
            if isinstance(svc, list) and svc:
                svc = svc[0]
            if not isinstance(svc, dict):
                svc = {}
            service_url = svc.get("@id") or svc.get("id") or res.get("@id") or ""
        elif "items" in canvas:
            try:
                body = canvas["items"][0]["items"][0]["body"]
                svc = body.get("service") or []
                if isinstance(svc, list) and svc:
                    service_url = svc[0].get("id") or svc[0].get("@id") or ""
                elif isinstance(svc, dict):
                    service_url = svc.get("id") or svc.get("@id") or ""
                if not service_url:
                    service_url = body.get("id") or ""
            except (IndexError, KeyError, TypeError):
                service_url = ""
        service_url = re.sub(r"/full/.*$", "", service_url).rstrip("/")
        # Extract short canvas ARK token if present in canvas metadata or ID
        canvas_token = ""
        for candidate in (c_id, service_url):
            m = re.search(r"/([A-Za-z0-9]{7})(?:/|$)", candidate)
            if m and not m.group(1).isdigit():
                canvas_token = m.group(1)
                break
        viewer_url = (
            f"https://antenati.cultura.gov.it/ark:/12657/{ark_id}/{canvas_token}"
            if canvas_token
            else f"https://antenati.cultura.gov.it/ark:/12657/{ark_id}"
        )
        pages.append({
            "page": idx,
            "label": str(c_label),
            "canvas_token": canvas_token,
            "viewer_url": viewer_url,
            "iiif_base": service_url,
        })
    return {
        "ark_id": ark_id,
        "label": str(label or ""),
        "archive": archive,
        "publisher": publisher,
        "page_count": len(pages),
        "pages": pages,
    }


def load_manifest(ark_id, use_cache=True, cache_dir=CACHE_DIR):
    """Fetch and cache the compact manifest summary for an Antenati register ARK (e.g. an_ua20046159)."""
    if not re.fullmatch(r"an_ua\d+", ark_id):
        raise ValueError(f"Expected Antenati register ARK like an_ua20046159, got: {ark_id}")
    cache_path = cache_dir / f"{ark_id}.json"
    if use_cache and cache_path.is_file():
        return json.loads(cache_path.read_text())

    reg_url = f"https://antenati.cultura.gov.it/ark:/12657/{ark_id}"
    html = http_get(reg_url).decode("utf-8", "ignore")
    m = re.search(r"https://dam-antenati\.cultura\.gov\.it/antenati/containers/[^\"'\s]+/manifest", html)
    if not m:
        m2 = re.search(r"containers/([A-Za-z0-9_-]+)/manifest", html)
        if not m2:
            raise RuntimeError(f"Could not locate IIIF manifest URL in {reg_url}")
        manifest_url = f"https://dam-antenati.cultura.gov.it/antenati/containers/{m2.group(1)}/manifest"
    else:
        manifest_url = m.group(0)

    raw = json.loads(http_get(manifest_url).decode("utf-8"))
    summary = extract_manifest_summary(ark_id, raw)
    if not summary.get("archive"):
        html_arch = _parse_archive_name(html)
        if html_arch:
            summary["archive"] = html_arch
            summary["publisher"] = f"{html_arch} / Portale Antenati"
    summary["manifest_url"] = manifest_url
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    return summary


def search_registries(town, typology=None, year=None, size=100):
    """Query Portale Antenati search-registry HTML and extract matching an_ua units."""
    # Note: Antenati's search-registry/ endpoint returns 0 hits when s_sort=anno_asc is passed;
    # omit s_sort in the query string and sort extracted results by year in Python.
    params = {"localita": town, "s_size": str(min(int(size), 100))}
    if typology:
        params["s_facet_query"] = f"tipologia_ss:{typology}"
    if year:
        params["anno"] = str(year)
    url = "https://antenati.cultura.gov.it/search-registry/?" + urlencode(params)
    html = http_get(url).decode("utf-8", "ignore")
    results = []
    seen = set()
    for m in re.finditer(r"(?:https://antenati\.cultura\.gov\.it)?/ark:/12657/(an_ua\d+)", html):
        ark = m.group(1)
        if ark in seen:
            continue
        seen.add(ark)
        window = html[max(0, m.start() - 120):min(len(html), m.end() + 500)]
        plain = " ".join(re.sub(r"<[^>]+>", " ", window).split())
        yr_m = re.search(r"\b(18\d\d|19\d\d)\b", plain)
        results.append({
            "ark_id": ark,
            "url": f"https://antenati.cultura.gov.it/ark:/12657/{ark}",
            "year": yr_m.group(1) if yr_m else "",
            "snippet": plain[:220],
        })
    results.sort(key=lambda r: (r["year"] or "9999", r["ark_id"]))
    return {"query_url": url, "count": len(results), "results": results}


def iiif_image_url(iiif_base, width="max"):
    size_part = "max" if str(width) == "max" else f"{int(width)},"
    return f"{iiif_base}/full/{size_part}/0/default.jpg"


def cmd_search(args):
    data = search_registries(args.town, args.typology, args.year, args.size)
    if args.compact:
        rows = data["results"][: args.max_items]
        print(f"Antenati search ({args.town}): {data['count']} unit(s) (showing {len(rows)}):")
        for r in rows:
            print(f"- {r['ark_id']} ({r['year'] or '?'}): {r['snippet'][:120]}")
        return
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_manifest(args):
    data = load_manifest(args.ark_id, use_cache=not args.no_cache)
    pages = data["pages"]
    if args.tail:
        pages = pages[-args.tail:]
    if args.compact:
        shown = pages[: args.max_items]
        print(f"Manifest {data['ark_id']}: {data['page_count']} pages — {data['label']}")
        for p in shown:
            print(f"  p.{p['page']:04d}: {p.get('label','')} | {p['viewer_url']}")
        if len(pages) > len(shown):
            print(f"  ... {len(pages) - len(shown)} more page(s) omitted (use --tail N or --max-items).")
        return
    out = {
        "ark_id": data["ark_id"],
        "label": data["label"],
        "manifest_url": data.get("manifest_url", ""),
        "page_count": data["page_count"],
        "pages": pages,
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_fetch(args):
    data = load_manifest(args.ark_id, use_cache=not args.no_cache)
    by_page = {p["page"]: p for p in data["pages"]}
    if args.tail:
        start = max(1, data["page_count"] - args.tail + 1)
        target_pages = list(range(start, data["page_count"] + 1))
    elif args.pages:
        target_pages = parse_page_spec(args.pages, max_page=data["page_count"])
    else:
        raise ValueError("Provide --pages or --tail")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    retries = getattr(args, "retries", 3)
    for pno in target_pages:
        entry = by_page.get(pno)
        if not entry or not entry["iiif_base"]:
            continue
        img_url = iiif_image_url(entry["iiif_base"], args.width)
        img_bytes = http_get(
            img_url,
            retries=retries,
            min_bytes=MIN_IIIF_IMAGE_BYTES,
            require_jpeg=True,
        )
        if not img_bytes:
            raise EmptyResponseError(f"Refusing to write empty IIIF image for {args.ark_id} page {pno}")
        dest = out_dir / f"{args.ark_id}_p{pno:04d}.jpg"
        dest.write_bytes(img_bytes)
        saved.append({"page": pno, "path": str(dest), "viewer_url": entry["viewer_url"], "bytes": dest.stat().st_size})
        if args.delay > 0:
            time.sleep(args.delay)
    print(json.dumps({"ark_id": args.ark_id, "fetched": saved}, indent=2, ensure_ascii=False))


NON_JPEG_EXTENSIONS = frozenset({
    ".png", ".pdf", ".tif", ".tiff", ".jp2", ".webp", ".gif", ".heic",
    ".md", ".txt", ".json", ".html", ".htm", ".csv", ".xml",
})


def normalize_jpeg_name(name):
    """Ensure an acquired Antenati JPEG filename carries a .jpg/.jpeg extension.

    Returns (normalized_name, was_normalized). Raises ValueError on unsafe paths
    or non-JPEG file extensions so JPEG originals never fail site/provenance.py.
    """
    cleaned = str(name).strip()
    if not cleaned or Path(cleaned).name != cleaned or cleaned.startswith("."):
        raise ValueError(f"Use a plain file name: {name}")
    suffix = Path(cleaned).suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        return cleaned, False
    if suffix in NON_JPEG_EXTENSIONS:
        raise ValueError(
            f"Antenati IIIF originals are JPEG images; refusing non-JPEG extension '{suffix}' on '{cleaned}' "
            f"(use .jpg or omit extension)"
        )
    return f"{cleaned}.jpg", True


def cmd_acquire(args):
    sys.path.insert(0, str(ROOT / "tools"))
    import private_evidence

    normalized_name, appended = normalize_jpeg_name(args.name)
    if appended:
        print(
            f"Note: normalized Antenati JPEG filename '{args.name}' -> '{normalized_name}'",
            file=sys.stderr,
        )

    data = load_manifest(args.ark_id, use_cache=not args.no_cache)
    by_page = {p["page"]: p for p in data["pages"]}
    entry = by_page.get(args.page)
    if not entry or not entry["iiif_base"]:
        raise ValueError(f"Page {args.page} not found in {args.ark_id} (1..{data['page_count']})")
    img_url = iiif_image_url(entry["iiif_base"], "max")
    retries = getattr(args, "retries", 3)
    img_bytes = http_get(
        img_url,
        retries=retries,
        min_bytes=MIN_IIIF_IMAGE_BYTES,
        require_jpeg=True,
    )
    if not img_bytes:
        raise EmptyResponseError(f"Refusing to acquire empty IIIF image for {args.ark_id} page {args.page}")
    resolved_publisher = derive_publisher(data, explicit_publisher=getattr(args, "publisher", None))
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        tmp_path.write_bytes(img_bytes)
        record = private_evidence.acquire(
            ROOT,
            args.run_id,
            normalized_name,
            args.reference,
            resolved_publisher,
            url=entry["viewer_url"],
            source_file=tmp_path,
        )
    finally:
        tmp_path.unlink(missing_ok=True)
    if getattr(args, "checkpoint", False):
        try:
            from genealogy_harness.engine import checkpoint as _checkpoint
        except ImportError:
            import checkpoint as _checkpoint
        _checkpoint.checkpoint(ROOT, [args.run_id])
    print(json.dumps(record, indent=2, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser("search", help="Search Antenati registry catalog by town/type/year")
    p_search.add_argument("--town", "--locality", dest="town", required=True)
    p_search.add_argument("--type", dest="typology")
    p_search.add_argument("--year")
    p_search.add_argument("--size", type=int, default=100)
    p_search.add_argument("--compact", action="store_true", help="Token-efficient compact output")
    p_search.add_argument("--max-items", type=int, default=30)
    p_search.set_defaults(func=cmd_search)

    p_man = sub.add_parser("manifest", help="Fetch/cache IIIF manifest and list pages")
    p_man.add_argument("ark_id")
    p_man.add_argument("--tail", type=int, help="Show only the last N pages")
    p_man.add_argument("--compact", action="store_true", help="Token-efficient compact page listing")
    p_man.add_argument("--max-items", type=int, default=30)
    p_man.add_argument("--no-cache", action="store_true")
    p_man.set_defaults(func=cmd_manifest)

    p_fetch = sub.add_parser("fetch", aliases=["screen"], help="Download screening or full-res pages to a local directory")
    p_fetch.add_argument("ark_id")
    p_fetch.add_argument("--pages", help="1-based page spec, e.g. 1,5-8,43")
    p_fetch.add_argument("--tail", type=int, help="Fetch the last N pages")
    p_fetch.add_argument("--width", default="1000", help="Screening pixel width (default 1000 to save vision tokens; use 'max' for final archival copies; note IIIF falls back cleanly via acquire)")
    p_fetch.add_argument("--out", required=True, help="Output directory")
    p_fetch.add_argument("--delay", type=float, default=0.0, help="Optional seconds between requests")
    p_fetch.add_argument("--retries", type=int, default=3, help="Retry attempts on transient HTTP/empty-IIIF failures")
    p_fetch.add_argument("--no-cache", action="store_true")
    p_fetch.set_defaults(func=cmd_fetch)

    p_acq = sub.add_parser("acquire", help="Fetch max-res page and save via private_evidence.py with exact viewer ARK URL")
    p_acq.add_argument("ark_id")
    p_acq.add_argument("--page", type=int, required=True)
    p_acq.add_argument("--run-id", required=True)
    p_acq.add_argument("--name", required=True)
    p_acq.add_argument("--reference", required=True)
    p_acq.add_argument(
        "--publisher",
        default=None,
        help="Override archive publisher (default: auto-derived from Antenati manifest metadata)",
    )
    p_acq.add_argument("--retries", type=int, default=3, help="Retry attempts on transient HTTP/empty-IIIF failures")
    p_acq.add_argument("--no-cache", action="store_true")
    checkpoints = p_acq.add_mutually_exclusive_group()
    checkpoints.add_argument("--checkpoint", action="store_true", help="Commit this run's evidence metadata now")
    checkpoints.add_argument("--no-checkpoint", action="store_true", help="Leave metadata for the task commit (default)")
    p_acq.set_defaults(func=cmd_acquire)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        sys.exit(str(error))
