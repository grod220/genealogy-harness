"""OCR-confusion, dialectal surname variant, and spousal/FAN collateral query generator.

Encodes hard-won lessons from archival OCR misses (e.g. Mueller -> Mvller; Kowalski -> Kowalsky; Lindholm -> Lindhohm) so agents systematically expand queries when direct searches return 0 hits.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import unicodedata

from genealogy_harness import config as _gh_cfg
from tree_audit import DEFAULT_TREE, person_places, split_name


def _load_dialectal_map(archive_root: Path | None = None) -> dict[str, list[str]]:
    """Load archive-configured dialectal surname variants from archive.config.json."""
    try:
        root = archive_root or _gh_cfg.resolve_archive_root()
        cfg = _gh_cfg.load_archive_config(root)
        raw = (cfg.get("surnames") or {}).get("dialectal_variants") or {}
        if isinstance(raw, dict):
            return {str(k).lower(): list(v) for k, v in raw.items() if isinstance(v, list)}
    except Exception:
        pass
    return {}


DIALECTAL_MAP: dict[str, list[str]] = _load_dialectal_map()

# Common historical OCR & handwriting substitutions
OCR_SUBS: list[tuple[str, str]] = [
    ("rn", "m"),
    ("m", "rn"),
    ("li", "h"),
    ("cl", "d"),
    ("ck", "k"),
    ("ph", "f"),
    ("tz", "z"),
    ("ze", "z"),
    ("er", "ar"),
    ("e", "c"),
    ("i", "l"),
    ("u", "n"),
    ("B", "D"),
    ("R", "B"),
]

ADDRESS_RE = re.compile(
    r"(?:Via\s+[A-Z][\w.\s°º#-]+?\d+|Calle\s+[A-Z][\w.\s°º#-]+?\d+|\d+\s+[A-Z][\w.]+\s+(?:St|Ave|Rd|Street|Avenue|Lane|Blvd)\.?|Box\s+\d+)",
    re.I,
)


def ocr_variants(surname: str, max_items: int = 8) -> list[str]:
    base = surname.strip()
    if not base:
        return []
    out: list[str] = []
    seen = {base.lower()}
    for old, new in OCR_SUBS:
        if old in base:
            cand = base.replace(old, new, 1)
            if cand.lower() not in seen and len(cand) >= 3:
                seen.add(cand.lower())
                out.append(cand)
        if len(out) >= max_items:
            break
    # Wildcard prefix/suffix for Ancestry/FS search forms
    if len(base) >= 5:
        out.append(f"{base[:4]}*")
        out.append(f"*{base[-4:]}")
    return out[:max_items]


def dialectal_variants(surname: str) -> list[str]:
    key = re.sub(r"[^a-z]", "", surname.lower())
    # strip umlaut/accents simply
    trans = str.maketrans("àáâäèéêëìíîïòóôöùúûüñčćžšÿ", "aaaaeeeeiiiioooouuuuncczsy")
    norm = surname.lower().translate(trans)
    norm_key = re.sub(r"[^a-z]", "", norm)
    for k, vals in DIALECTAL_MAP.items():
        if norm_key == k or key == k or any(re.sub(r"[^a-z]", "", v.lower().translate(trans)) == norm_key for v in vals):
            return list(vals)
    return [surname] if surname else []


# Spelling habits that clerks applied to given names in either direction. Names that merely
# look alike are left out, because those are different people rather than different spellings.
_GIVEN_NAME_SWAPS: tuple[tuple[str, str], ...] = (
    (r"^h(?=[aeiou])", ""),
    (r"^i(?=[^aeiou])", "y"),
    (r"^y(?=[^aeiou])", "i"),
    (r"ph", "f"),
    (r"f", "ph"),
    (r"th", "t"),
    (r"^c(?=[aou])", "k"),
    (r"^k(?=[aou])", "c"),
    (r"z", "s"),
    (r"(?<=[aeiou])s(?=[aeiou]|$)", "z"),
    (r"v", "b"),
    (r"([bcdfglmnprst])\1", r"\1"),
    (r"^(?=[eio])", "h"),
)


def given_name_variants(given: str, max_items: int = 6) -> list[str]:
    """Return accent-free alternative spellings of one given name, likeliest first."""
    parts = given.split()
    folded = unicodedata.normalize("NFKD", parts[0]) if parts else ""
    base = "".join(c for c in folded if c.isalpha()).lower()
    if len(base) < 4:
        return []
    out: list[str] = []
    for pattern, new in _GIVEN_NAME_SWAPS:
        cand = re.sub(pattern, new, base, count=1)
        if cand != base and len(cand) >= 3 and cand.title() not in out:
            out.append(cand.title())
    return out[:max_items]


def extract_collateral_pivots(person_id: str, tree_path: Path = DEFAULT_TREE) -> dict:
    tree = json.loads(Path(tree_path).read_text(encoding="utf-8"))
    people = {p["id"]: p for p in tree.get("people", [])}
    p = people.get(person_id)
    if not p:
        raise ValueError(f"Unknown person ID: {person_id}")

    given, surname = split_name(p.get("name", ""))
    spouses: list[str] = []
    children: list[str] = []
    parents: list[str] = []
    for r in tree.get("relationships", []):
        rt = r.get("type")
        if rt == "spouse":
            if r.get("person1") == person_id and r.get("person2") in people:
                spouses.append(people[r["person2"]]["name"])
            elif r.get("person2") == person_id and r.get("person1") in people:
                spouses.append(people[r["person1"]]["name"])
        elif rt == "parent":
            if r.get("parent") == person_id and r.get("child") in people:
                children.append(people[r["child"]]["name"])
            elif r.get("child") == person_id and r.get("parent") in people:
                parents.append(people[r["parent"]]["name"])

    text_blob = " ".join([
        p.get("summary", ""),
        p.get("notes", ""),
        *(f"{e.get('place','')} {e.get('note','')}" for e in p.get("events", [])),
    ])
    addresses = sorted(set(ADDRESS_RE.findall(text_blob)))
    places = [pl for pl in sorted(person_places(p)) if not pl.isdigit() and len(pl) >= 3]

    pivot_queries: list[str] = []
    if spouses and places:
        pivot_queries.append(f'"{spouses[0]}" + "{places[0]}"')
    if spouses and children:
        pivot_queries.append(f'"{spouses[0]}" + "{children[0]}"')
    if addresses:
        pivot_queries.append(f'"{addresses[0]}"')
    if parents and places:
        pivot_queries.append(f'"{parents[0]}" + "{places[0]}"')

    return {
        "person_id": person_id,
        "name": p.get("name"),
        "surname": surname,
        "given_name_variants": given_name_variants(given),
        "dialectal_variants": dialectal_variants(surname),
        "ocr_variants": ocr_variants(surname),
        "spouses": spouses[:4],
        "children": children[:5],
        "parents": parents[:4],
        "addresses": addresses[:5],
        "places": places[:4],
        "collateral_pivot_queries": pivot_queries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--person", default=None, help="Canonical person ID")
    parser.add_argument("--surname", default=None, help="Standalone surname")
    parser.add_argument("--given", default=None, help="Standalone given name")
    parser.add_argument("--tree", type=Path, default=DEFAULT_TREE)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if not args.person and not args.surname and not args.given:
        sys.exit("Specify --person ID, --surname NAME or --given NAME")

    if args.person:
        res = extract_collateral_pivots(args.person, tree_path=args.tree)
    else:
        res = {
            "surname": args.surname or "",
            "given_name_variants": given_name_variants(args.given or ""),
            "dialectal_variants": dialectal_variants(args.surname or ""),
            "ocr_variants": ocr_variants(args.surname or ""),
            "collateral_pivot_queries": [],
        }

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    print(f"Query Variants for {res.get('name') or ' '.join(filter(None, (args.given, args.surname)))}:")
    if res.get("given_name_variants"):
        print(f"  Given name: {', '.join(res['given_name_variants'])}")
    print(f"  Dialectal: {', '.join(res['dialectal_variants'])}")
    print(f"  OCR/Wildcard: {', '.join(res['ocr_variants'])}")
    if res.get("addresses"):
        print(f"  Addresses: {', '.join(res['addresses'])}")
    if res.get("collateral_pivot_queries"):
        print("  Collateral Pivots (use when direct surname search = 0 hits):")
        for q in res["collateral_pivot_queries"]:
            print(f"    - {q}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as err:
        sys.exit(str(err))
