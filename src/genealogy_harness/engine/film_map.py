"""CLI & library for project/film-maps.json (persistent unindexed film landmarks)."""

from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import sys
from typing import NoReturn
import unicodedata
from uuid import uuid4

from genealogy_harness.config import resolve_archive_root as _resolve_archive_root
ROOT = _resolve_archive_root()
DEFAULT_PATH = ROOT / "project/film-maps.json"


def _norm(text: str | None) -> str:
    """Fold accents and case for resilient locality/series/query matching."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower().strip()


def load_maps(path: Path = DEFAULT_PATH) -> dict:
    if not path.is_file():
        return {"schema_version": 1, "updated": date.today().isoformat(), "films": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save_maps(data: dict, path: Path = DEFAULT_PATH) -> None:
    data["updated"] = date.today().isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid4().hex}.tmp"
    try:
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def lookup_films(
    locality: str | None = None,
    dgs: str | None = None,
    repository: str | None = None,
    unlocked_only: bool = False,
    path: Path = DEFAULT_PATH,
    query: str | None = None,
) -> list[dict]:
    data = load_maps(path)
    hits: list[dict] = []
    repo_q = _norm(repository)
    dgs_q = _norm(dgs)
    loc_q = _norm(locality)
    free_q = _norm(query)
    for f in data.get("films", []):
        if unlocked_only and f.get("access") != "unlocked":
            continue
        if repo_q and repo_q not in _norm(f.get("repository", "")):
            continue
        if dgs_q:
            hay = _norm(f"{f.get('dgs','')} {f.get('catalog','')} {f.get('id','')}")
            if dgs_q not in hay:
                continue
        if loc_q:
            hay = _norm(f"{f.get('locality','')} {f.get('series','')} {f.get('notes','')}")
            if loc_q not in hay:
                continue
        if free_q:
            lm_text = " ".join(
                f"{lm.get('range', '')} {lm.get('label', '')}" for lm in f.get("landmarks", [])
            )
            hay = _norm(
                f"{f.get('id','')} {f.get('repository','')} {f.get('locality','')} "
                f"{f.get('series','')} {f.get('dgs','')} {f.get('catalog','')} "
                f"{f.get('notes','')} {lm_text}"
            )
            if free_q not in hay:
                continue
        hits.append(f)
    return hits


_MONTH_FRAC: dict[str, float] = {
    "jan": 0.04, "ian": 0.04, "gen": 0.04, "ene": 0.04,
    "feb": 0.12, "fev": 0.12,
    "mar": 0.21, "maz": 0.21, "mrz": 0.21,
    "apr": 0.29, "avr": 0.29, "abr": 0.29,
    "may": 0.37, "mai": 0.37, "mag": 0.37,
    "jun": 0.46, "iun": 0.46, "giu": 0.46,
    "jul": 0.54, "iul": 0.54, "lug": 0.54,
    "aug": 0.62, "ago": 0.62, "aou": 0.62,
    "sep": 0.71, "set": 0.71,
    "oct": 0.79, "okt": 0.79, "ott": 0.79,
    "nov": 0.87,
    "dec": 0.96, "dez": 0.96, "dic": 0.96,
}

_FRAME_TO_YEAR_RE = re.compile(
    r"\b(?:bild|img|image|frame|scan)\s*#?(\d{1,5})\s*(?:=|->|→|:|\(|–|-|\bis\b|\bat\b)\s*"
    r"(?:([A-Za-zÀ-ÿ]{3,9})\.?\s+)?((?:15|16|17|18|19|20)\d{2})(?:-(\d{2}))?\b",
    re.I,
)
_YEAR_TO_FRAME_RE = re.compile(
    r"\b((?:15|16|17|18|19|20)\d{2})(?:-(\d{2}))?\s*(?:=|->|→|:|\(|–|-|\bat\b|\bstarts?\b)\s*"
    r"(?:bild|img|image|frame|scan)\s*#?(\d{1,5})\b",
    re.I,
)
_YEAR_RE = re.compile(r"\b((?:15|16|17|18|19|20)\d{2})\b")
_MONTH_YEAR_RE = re.compile(
    r"\b([A-Za-zÀ-ÿ]{3,9})\.?\s+((?:15|16|17|18|19|20)\d{2})\b",
    re.I,
)
_ISO_YM_RE = re.compile(r"\b((?:15|16|17|18|19|20)\d{2})-(0[1-9]|1[0-2])\b")


def _month_to_frac(month_token: str | None) -> float:
    if not month_token:
        return 0.0
    tok = _norm(month_token)
    if tok.isdigit():
        m = int(tok)
        return round((m - 0.5) / 12.0, 2) if 1 <= m <= 12 else 0.0
    for k, frac in _MONTH_FRAC.items():
        if tok.startswith(k):
            return frac
    return 0.0


def extract_frame_year_anchors(
    landmarks: list[dict] | None = None,
    texts: list[str] | None = None,
) -> list[tuple[int, float, str]]:
    """Extract sorted `(frame_num, year_float, label)` calibration anchors from film landmarks and text (FRIC-429)."""
    anchors: dict[tuple[int, float], str] = {}
    for lm in landmarks or []:
        if not isinstance(lm, dict):
            continue
        raw_range = str(lm.get("range") or "").strip()
        label = str(lm.get("label") or "").strip()
        if not raw_range or not label:
            continue
        nums = [int(m) for m in re.findall(r"\d{1,5}", raw_range)]
        if not nums:
            continue
        frame_span = (nums[-1] - nums[0]) if len(nums) >= 2 else 0
        years = [int(y) for y in _YEAR_RE.findall(label)]
        if not years:
            continue
        year_span = (max(years) - min(years)) if len(years) >= 2 else 0
        # Skip multi-decade summary blocks spanning many frames (e.g., "1-70: Item 1: 1816-1847")
        if frame_span > 6 and year_span > 3:
            continue
        if year_span > 5:
            continue
        frame = nums[0] if frame_span <= 1 else (nums[0] + nums[-1]) // 2
        m_iso = _ISO_YM_RE.search(label)
        m_my = _MONTH_YEAR_RE.search(label)
        if m_iso:
            y_val = round(int(m_iso.group(1)) + _month_to_frac(m_iso.group(2)), 2)
        elif m_my and _month_to_frac(m_my.group(1)) > 0:
            y_val = round(int(m_my.group(2)) + _month_to_frac(m_my.group(1)), 2)
        else:
            y_val = round(sum(years) / len(years), 2)
        anchors[(frame, y_val)] = label[:80]

    for txt in texts or []:
        if not txt:
            continue
        for m in _FRAME_TO_YEAR_RE.finditer(txt):
            frame = int(m.group(1))
            month_tok = m.group(2) or m.group(4)
            y_val = round(int(m.group(3)) + _month_to_frac(month_tok), 2)
            anchors.setdefault((frame, y_val), m.group(0).strip()[:80])
        for m in _YEAR_TO_FRAME_RE.finditer(txt):
            frame = int(m.group(3))
            y_val = round(int(m.group(1)) + _month_to_frac(m.group(2)), 2)
            anchors.setdefault((frame, y_val), m.group(0).strip()[:80])

    return sorted((f, y, lbl) for (f, y), lbl in anchors.items())


def interpolate_frame(
    anchors: list[tuple[int, float, str]],
    target_year: float,
    *,
    total_images: int | None = None,
    max_extrap_years: float = 15.0,
) -> dict | None:
    """Estimate a starting frame for `target_year` from calibrated `(frame, year, label)` anchors (FRIC-429)."""
    if not anchors:
        return None
    # Exact match within 0.15 years
    closest = min(anchors, key=lambda a: abs(a[1] - target_year))
    if abs(closest[1] - target_year) <= 0.15:
        return {
            "estimated_frame": closest[0],
            "method": "exact",
            "bracket": [closest, closest],
            "disclaimer": "anchored — verify visually",
        }
    if len(anchors) < 2:
        return None

    # Find tightest monotonic bracketing pair (y_lo <= target <= y_hi, f_lo <= f_hi)
    lows = [a for a in anchors if a[1] <= target_year]
    highs = [a for a in anchors if a[1] >= target_year]
    best_bracket: tuple[tuple[int, float, str], tuple[int, float, str]] | None = None
    best_span = float("inf")
    for lo in lows:
        for hi in highs:
            if hi[1] > lo[1] and hi[0] >= lo[0]:
                span = hi[1] - lo[1]
                if span < best_span:
                    best_span = span
                    best_bracket = (lo, hi)

    if best_bracket is not None:
        lo, hi = best_bracket
        frac = (target_year - lo[1]) / (hi[1] - lo[1])
        est = max(1, round(lo[0] + frac * (hi[0] - lo[0])))
        if total_images is not None and total_images > 0:
            est = min(int(total_images), est)
        return {
            "estimated_frame": est,
            "method": "interpolated",
            "bracket": [lo, hi],
            "disclaimer": "interpolated — verify visually",
        }

    # Bounded linear extrapolation from nearest monotonic adjacent pair
    by_year = sorted(anchors, key=lambda a: (a[1], a[0]))
    monotonic_pairs = [
        (a, b) for a, b in zip(by_year, by_year[1:])
        if b[1] > a[1] and b[0] > a[0]
    ]
    if not monotonic_pairs:
        return None
    if target_year < by_year[0][1]:
        lo, hi = monotonic_pairs[0]
        dist = lo[1] - target_year
    else:
        lo, hi = monotonic_pairs[-1]
        dist = target_year - hi[1]
    if dist > max_extrap_years:
        return None
    slope = (hi[0] - lo[0]) / (hi[1] - lo[1])
    est = max(1, round(lo[0] + (target_year - lo[1]) * slope))
    if total_images is not None and total_images > 0:
        est = min(int(total_images), est)
    return {
        "estimated_frame": est,
        "method": "extrapolated",
        "bracket": [lo, hi],
        "disclaimer": "extrapolated — verify visually",
    }


def upsert_film(entry: dict, path: Path = DEFAULT_PATH) -> dict:
    for req in ("id", "repository", "locality", "series", "access"):
        if not entry.get(req):
            raise ValueError(f"Film map entry missing required field '{req}'")
    data = load_maps(path)
    films = [f for f in data.get("films", []) if f.get("id") != entry["id"]]
    films.append(entry)
    data["films"] = films
    save_maps(data, path)
    return entry


class _HintArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        sys.stderr.write(
            f"{self.prog}: error: {message}\n"
            "Hint: use `genealogy film-map lookup --locality \"Springfield\"` "
            "or `genealogy film-map lookup \"Springfield\"`.\n"
        )
        self.exit(2)


def main(argv: list[str] | None = None) -> int:
    parser = _HintArgumentParser(
        description=__doc__,
        epilog="Examples: `genealogy film-map lookup --locality Springfield` or `genealogy film-map lookup Springfield`",
    )
    sub = parser.add_subparsers(dest="command", required=True, parser_class=argparse.ArgumentParser)

    lk = sub.add_parser(
        "lookup",
        help="Search mapped films by locality, DGS, repository, or positional query",
    )
    lk.add_argument(
        "query",
        nargs="*",
        help="Optional positional search term (matches locality, DGS, series, ID, or notes; equivalent to --locality/--dgs fallback)",
    )
    lk.add_argument("--locality", default=None)
    lk.add_argument("--dgs", default=None)
    lk.add_argument("--repository", default=None)
    lk.add_argument("--unlocked-only", action="store_true")
    lk.add_argument("--path", type=Path, default=DEFAULT_PATH)
    lk.add_argument("--json", action="store_true")

    ad = sub.add_parser("add-landmark", help="Add a frame landmark to an existing mapped film")
    ad.add_argument("--id", required=True)
    ad.add_argument("--range", required=True)
    ad.add_argument("--label", required=True)
    ad.add_argument("--path", type=Path, default=DEFAULT_PATH)

    est_p = sub.add_parser("estimate", help="Estimate starting frame for a target year using calibrated film landmarks")
    est_p.add_argument("--year", type=float, required=True, help="Target year (e.g. 1705 or 1872.5)")
    est_p.add_argument("--id", default=None, help="Film map ID")
    est_p.add_argument("--dgs", default=None, help="DGS number")
    est_p.add_argument("--locality", default=None, help="Locality substring")
    est_p.add_argument("--path", type=Path, default=DEFAULT_PATH)
    est_p.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "estimate":
        hits = lookup_films(locality=args.locality, dgs=args.dgs, query=args.id, path=args.path)
        if args.id:
            hits = [f for f in hits if f.get("id") == args.id] or hits
        results = []
        for f in hits:
            anc = extract_frame_year_anchors(f.get("landmarks"), texts=[f.get("notes", "")])
            est = interpolate_frame(anc, args.year, total_images=f.get("total_images"))
            if est:
                results.append({
                    "film_id": f["id"],
                    "series": f.get("series", ""),
                    "target_year": args.year,
                    "anchor_count": len(anc),
                    **est,
                })
        if args.json:
            print(json.dumps(results, indent=2, ensure_ascii=False))
            return 0
        if not results:
            print(f"No calibrated frame estimate found for year {args.year}.")
            return 0
        for r in results:
            print(
                f"- `{r['film_id']}` ({r['series']}): ~frame {r['estimated_frame']} for {args.year:g} "
                f"({r['method']}, {r['anchor_count']} anchors; {r['disclaimer']})"
            )
        return 0
    if args.command == "lookup":
        pos_query = " ".join(args.query).strip() or None
        hits = lookup_films(
            locality=args.locality, dgs=args.dgs, repository=args.repository,
            unlocked_only=args.unlocked_only, path=args.path, query=pos_query,
        )
        if args.json:
            print(json.dumps(hits, indent=2, ensure_ascii=False))
            return 0
        print(f"Mapped films matching filter: {len(hits)}")
        for f in hits:
            lm = "; ".join(f"{x['range']}={x['label']}" for x in f.get("landmarks", [])[:4])
            print(f"- `{f['id']}` [{f['access']}] {f['locality']} — {f['series']} | {lm}")
        if not hits and any((args.locality, args.dgs, args.repository, pos_query)):
            print("Hint: try a shorter ASCII/accent-folded term with `--locality <place>` or `--dgs <number>`.")
        return 0

    data = load_maps(args.path)
    for f in data.get("films", []):
        if f.get("id") == args.id:
            f.setdefault("landmarks", []).append({"range": args.range, "label": args.label})
            save_maps(data, args.path)
            print(f"Added landmark {args.range} to {args.id}")
            return 0
    raise ValueError(f"Unknown film map ID: {args.id}")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as err:
        sys.exit(str(err))
