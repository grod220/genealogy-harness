"""Serve only this local reading edition (and /documents/ media with HTTP Range), on loopback."""

from __future__ import annotations

from functools import partial
import argparse
import errno
import gzip
import io
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
import os
from pathlib import Path
import re
import threading
import urllib.parse
import webbrowser

from genealogy_harness.config import resolve_roots

SITE_ROOT = Path(__file__).resolve().parent
REPO_ROOT = SITE_ROOT.parent
DOCS_ROOT = (REPO_ROOT / "documents").resolve()

mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("audio/wav", ".wav")
mimetypes.add_type("audio/ogg", ".ogg")
mimetypes.add_type("audio/webm", ".webm")

RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
GZIP_EXTS = {".js", ".css", ".html", ".json", ".svg", ".txt", ".xml"}
STATIC_FILE_EXTS = {
    ".js", ".css", ".json", ".map", ".png", ".jpg", ".jpeg", ".gif", ".svg",
    ".webp", ".ico", ".mp3", ".m4a", ".wav", ".ogg", ".webm", ".woff", ".woff2",
}
_GZIP_CACHE: dict[tuple[str, int, int], bytes] = {}
_GZIP_LOCK = threading.Lock()


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _etag_for(fs):
    return f'W/"{fs.st_mtime_ns:x}-{fs.st_size:x}"'


def _gzip_bytes(path, fs):
    key = (path, fs.st_mtime_ns, fs.st_size)
    with _GZIP_LOCK:
        cached = _GZIP_CACHE.get(key)
    if cached is not None:
        return cached
    raw = Path(path).read_bytes()
    gz = gzip.compress(raw, compresslevel=5)
    with _GZIP_LOCK:
        for k in [k for k in _GZIP_CACHE if k[0] == path]:
            del _GZIP_CACHE[k]
        if len(_GZIP_CACHE) > 64:
            _GZIP_CACHE.clear()
        _GZIP_CACHE[key] = gz
    return gz


class RevalidatingHandler(SimpleHTTPRequestHandler):
    """Serve site/ and /documents/ with ETag/304, gzip compression, and RFC 7233 HTTP Range support."""

    def __init__(self, *args, site_root: Path | None = None, docs_root: Path | None = None, **kwargs):
        self._site_root = Path(site_root or kwargs.get("directory") or SITE_ROOT).resolve()
        self._docs_root = Path(docs_root or (self._site_root.parent / "documents")).resolve()
        kwargs["directory"] = str(self._site_root)
        super().__init__(*args, **kwargs)

    def translate_path(self, path):
        parsed = urllib.parse.urlsplit(path)
        raw_path = urllib.parse.unquote(parsed.path)
        if raw_path == "/documents" or raw_path.startswith("/documents/"):
            rel = raw_path[len("/documents"):].lstrip("/")
            candidate = (self._docs_root / rel).resolve()
            if candidate == self._docs_root or candidate.is_relative_to(self._docs_root):
                return str(candidate)
            return str(self._docs_root / "__forbidden__")
        return super().translate_path(path)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Accept-Ranges", "bytes")
        super().end_headers()

    def _accepts_gzip(self):
        ae = self.headers.get("Accept-Encoding", "")
        return "gzip" in ae.lower()

    def _matches_etag(self, etag):
        inm = self.headers.get("If-None-Match", "")
        if not inm:
            return False
        if inm.strip() == "*":
            return True
        norm = etag.removeprefix("W/").strip()
        for part in inm.split(","):
            if part.strip().removeprefix("W/").strip() == norm:
                return True
        return False

    def send_head(self):
        raw_path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        first = raw_path.lstrip("/").split("/", 1)[0]
        if first and first != "documents" and not (self._site_root / first).exists():
            if Path(raw_path).suffix.lower() in STATIC_FILE_EXTS:
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return None
            return self.send_shell()
        path = self.translate_path(self.path)
        if not os.path.isfile(path):
            return super().send_head()
        range_header = self.headers.get("Range")
        if not range_header:
            try:
                fs = os.stat(path)
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return None
            etag = _etag_for(fs)
            if self._matches_etag(etag):
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.send_header("Last-Modified", self.date_time_string(fs.st_mtime))
                self.send_header("Vary", "Accept-Encoding")
                self.end_headers()
                return None
            ext = Path(path).suffix.lower()
            if ext in GZIP_EXTS and fs.st_size >= 1024 and self._accepts_gzip():
                gz = _gzip_bytes(path, fs)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-type", self.guess_type(path))
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
                self.send_header("ETag", etag)
                self.send_header("Last-Modified", self.date_time_string(fs.st_mtime))
                self.send_header("Content-Length", str(len(gz)))
                self.end_headers()
                return io.BytesIO(gz)
            try:
                f = open(path, "rb")
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return None
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-type", self.guess_type(path))
            self.send_header("ETag", etag)
            self.send_header("Last-Modified", self.date_time_string(fs.st_mtime))
            self.send_header("Content-Length", str(fs.st_size))
            if ext in GZIP_EXTS:
                self.send_header("Vary", "Accept-Encoding")
            self.end_headers()
            return f
        m = RANGE_RE.match(range_header.strip())
        if not m:
            return super().send_head()
        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None
        try:
            fs = os.fstat(f.fileno())
            size = fs.st_size
            start_s, end_s = m.group(1), m.group(2)
            if not start_s and not end_s:
                f.close()
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, "Invalid Range")
                return None
            if start_s == "":
                suffix = int(end_s)
                if suffix <= 0:
                    f.close()
                    self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, "Invalid suffix range")
                    return None
                start = max(0, size - suffix)
                end = size - 1
            else:
                start = int(start_s)
                end = int(end_s) if end_s else size - 1
            if start >= size or start > end:
                f.close()
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return None
            end = min(end, size - 1)
            length = end - start + 1
            ctype = self.guess_type(path)
            self.send_response(HTTPStatus.PARTIAL_CONTENT)
            self.send_header("Content-type", ctype)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.send_header("Last-Modified", self.date_time_string(fs.st_mtime))
            self.end_headers()
            f.seek(start)
            self._range_remaining = length
            return f
        except Exception:
            f.close()
            raise

    def send_shell(self):
        html = (self._site_root / "index.html").read_text(encoding="utf-8")
        body = re.sub(r'\b(src|href)="(?![a-z]+:|/|#)', r'\1="/', html).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        return io.BytesIO(body)

    def copyfile(self, source, outputfile):
        remaining = getattr(self, "_range_remaining", None)
        if remaining is None:
            return super().copyfile(source, outputfile)
        self._range_remaining = None
        bufsize = 64 * 1024
        while remaining > 0:
            chunk = source.read(min(bufsize, remaining))
            if not chunk:
                break
            outputfile.write(chunk)
            remaining -= len(chunk)


def serve_directory(
    site_root: Path,
    docs_root: Path | None = None,
    *,
    port: int | None = None,
    open_browser: bool = False,
) -> int:
    """Serve `site_root` (and optional `docs_root` at `/documents/`) over loopback HTTP."""
    site_dir = Path(site_root).resolve()
    docs_dir = Path(docs_root).resolve() if docs_root else (site_dir.parent / "documents").resolve()
    handler = partial(RevalidatingHandler, site_root=site_dir, docs_root=docs_dir)
    chosen_port = 8765 if port is None else port
    try:
        server = ReusableThreadingHTTPServer(("127.0.0.1", chosen_port), handler)
    except OSError as exc:
        if open_browser and port is None and exc.errno == errno.EADDRINUSE:
            server = ReusableThreadingHTTPServer(("127.0.0.1", 0), handler)
        else:
            raise OSError(exc.errno, f"Cannot start the local archive on port {chosen_port}: {exc}") from exc
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"Local family history: {url}\nPress Ctrl-C to stop this local server.", flush=True)
    if open_browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nLocal family archive stopped.")
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None, *, site_root: Path | None = None, docs_root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve only the private local reading edition")
    parser.add_argument("--open", action="store_true", help="Open the local edition in your default browser")
    parser.add_argument(
        "--port",
        type=int,
        help="Loopback port (default 8765, or any available port with --open if 8765 is busy)",
    )
    parser.add_argument("--archive", type=Path, default=None, help="Optional path to private archive root")
    args = parser.parse_args(argv)
    if site_root is None:
        roots = resolve_roots(args.archive)
        site_root = roots.build_output_root
        docs_root = docs_root or (roots.archive_root / "documents")
    assert site_root is not None
    try:
        return serve_directory(site_root, docs_root, port=args.port, open_browser=args.open)
    except OSError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
