"""Zero-dependency GEDCOM 5.5 / 5.5.1 / 7.0 importer -> canonical family/tree.json + family/sources.json.

Preserves epistemic honesty: imported GEDCOM claims are tagged `status: "likely", basis: "family_memory"`
and linked to an explicit GEDCOM intake source rather than inflated to `verified`.
"""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import re
import shutil
from typing import Any
import unicodedata

_LINE_RE = re.compile(r"^(\d+)\s+(?:(@[^@]+@)\s+)?([A-Za-z0-9_]+)(?: (.*))?$")
_YEAR_RE = re.compile(r"\b(1[0-9]{3}|20[0-2]\d)\b")

_PEDI_TO_PARENT_KIND = {
    "birth": "biological",
    "biological": "biological",
    "adopted": "adoptive",
    "adoptive": "adoptive",
    "foster": "foster",
    "sealing": "legal",
    "legal": "legal",
}


def decode_gedcom_bytes(raw: bytes) -> str:
    """Decode GEDCOM files cleanly across UTF-8, UTF-8 BOM, UTF-16 LE/BE, and Windows-1252/Latin-1."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    # Heuristic for BOM-less UTF-16 (many null bytes)
    sample = raw[:200]
    if sample and sample.count(b"\x00") > len(sample) // 4:
        for enc in ("utf-16-le", "utf-16-be"):
            try:
                decoded = raw.decode(enc)
                if "HEAD" in decoded or "INDI" in decoded:
                    return decoded
            except UnicodeDecodeError:
                pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _clean_name(raw: str) -> str:
    return re.sub(r"\s+", " ", (raw or "").replace("/", " ")).strip()


def _fold_ascii(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _slug_person_id(name: str, xref: str, used: set[str]) -> str:
    folded = _fold_ascii(name or "")
    tokens = re.findall(r"[A-Za-z0-9]+", folded)
    if tokens:
        base = tokens[0].lower() + "".join(t.capitalize() for t in tokens[1:3])
    else:
        xref_clean = re.sub(r"[^A-Za-z0-9]+", "", xref).lower()
        base = f"person_{xref_clean}" if xref_clean else "person"
    if not base or not base[0].isalpha():
        base = "p" + base
    cand = base
    n = 2
    while cand in used:
        cand = f"{base}{n}"
        n += 1
    used.add(cand)
    return cand


def _infer_living(events: list[dict[str, Any]], *, cutoff_years: int = 110, private_flag: bool = False) -> bool | None:
    if private_flag:
        return True
    from genealogy_harness.engine.export_gedcom import _event_proves_death

    cur_year = date.today().year
    if any(_event_proves_death(e, cur_year) for e in events):
        return False
    birth_years: list[int] = []
    for e in events:
        if e.get("type") in {"birth", "baptism"}:
            birth_years.extend(int(y) for y in _YEAR_RE.findall(str(e.get("date") or "")))
    if not birth_years:
        return None
    earliest = min(birth_years)
    if earliest <= cur_year - cutoff_years:
        return False
    if earliest >= cur_year - 100:
        return True
    return None


def parse_gedcom(
    text: str,
    *,
    source_id: str = "S001",
    living_cutoff_years: int = 110,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse GEDCOM text into (people, relationships, extra_sources) matching genealogy-harness schema v2."""
    indis: dict[str, dict[str, Any]] = {}
    fams: dict[str, dict[str, Any]] = {}
    ged_sources: dict[str, dict[str, Any]] = {}

    cur_type: str | None = None
    cur_id: str | None = None
    cur_event: dict[str, Any] | None = None
    cur_famc: str | None = None
    cur_note_target: list[str] | None = None
    cur_sour_field: str | None = None

    event_tag_map = {
        "BIRT": "birth",
        "CHR": "baptism",
        "BAPM": "baptism",
        "DEAT": "death",
        "BURI": "burial",
        "MARR": "marriage",
        "DIV": "divorce",
        "RESI": "residence",
        "OCCU": "occupation",
        "CENS": "census",
        "IMMI": "immigration",
        "EMIG": "emigration",
        "NATU": "naturalization",
        "PROB": "probate",
        "WILL": "will",
    }

    for raw_line in text.splitlines():
        cleaned_line = raw_line.rstrip("\r\n").lstrip("\ufeff")
        m = _LINE_RE.match(cleaned_line.lstrip())
        if not m:
            continue
        level = int(m.group(1))
        xref = m.group(2)
        tag = m.group(3).upper()
        raw_val = m.group(4) or ""
        val = raw_val if tag == "CONC" else raw_val.strip()

        if level == 0:
            cur_event = None
            cur_famc = None
            cur_note_target = None
            cur_sour_field = None
            if xref and tag == "INDI":
                cur_type, cur_id = "INDI", xref
                indis[xref] = {
                    "xref": xref,
                    "name": "",
                    "aliases": [],
                    "sex": "",
                    "private": False,
                    "events": [],
                    "notes": [],
                    "famc_pedi": {},
                    "sour_xrefs": [],
                }
            elif xref and tag == "FAM":
                cur_type, cur_id = "FAM", xref
                fams[xref] = {"xref": xref, "husb": None, "wife": None, "children": [], "marr": None, "notes": []}
            elif xref and tag == "SOUR":
                cur_type, cur_id = "SOUR", xref
                ged_sources[xref] = {"xref": xref, "title": "", "auth": "", "publ": "", "notes": []}
            else:
                cur_type, cur_id = None, None
            continue

        if cur_type == "INDI" and cur_id:
            rec = indis[cur_id]
            if level == 1:
                cur_event = None
                cur_famc = None
                cur_note_target = None
                if tag == "NAME":
                    cleaned_nm = _clean_name(val)
                    if not rec["name"]:
                        rec["name"] = cleaned_nm
                    elif cleaned_nm and cleaned_nm != rec["name"] and cleaned_nm not in rec["aliases"]:
                        rec["aliases"].append(cleaned_nm)
                elif tag == "SEX":
                    rec["sex"] = val.upper()
                elif tag in {"_PRIV", "_PRIVATE"} and val.upper() not in {"N", "NO", "0", "FALSE"}:
                    rec["private"] = True
                elif tag == "RESN" and any(tok in val.lower() for tok in ("privacy", "confidential")):
                    rec["private"] = True
                elif tag == "FAMC" and val:
                    cur_famc = val
                elif tag == "SOUR" and val.startswith("@"):
                    rec["sour_xrefs"].append(val)
                elif tag == "NOTE":
                    if val and not val.startswith("@"):
                        rec["notes"].append(val)
                        cur_note_target = rec["notes"]
                elif tag in event_tag_map:
                    cur_event = {
                        "type": event_tag_map[tag],
                        "date": "",
                        "place": "",
                        "source": source_id,
                        "status": "likely",
                        "basis": "family_memory",
                        "_sour_xref": None,
                        "_sour_xrefs": [],
                    }
                    if tag == "OCCU" and val:
                        cur_event["note"] = val
                    elif tag == "DEAT" and val.upper() == "Y":
                        cur_event["note"] = "Deceased (GEDCOM DEAT Y)"
                    rec["events"].append(cur_event)
            elif level == 2:
                if cur_famc is not None and tag == "PEDI" and val:
                    rec["famc_pedi"][cur_famc] = _PEDI_TO_PARENT_KIND.get(val.strip().lower(), "biological")
                elif cur_note_target is not None and tag in {"CONT", "CONC"}:
                    if cur_note_target:
                        cur_note_target[-1] += ("\n" if tag == "CONT" else "") + val
                elif cur_event is not None:
                    if tag == "DATE" and val:
                        cur_event["date"] = val
                    elif tag == "PLAC" and val:
                        cur_event["place"] = val
                    elif tag == "SOUR" and val.startswith("@"):
                        cur_event["_sour_xref"] = cur_event["_sour_xref"] or val
                        if val not in cur_event["_sour_xrefs"]:
                            cur_event["_sour_xrefs"].append(val)
                    elif tag == "NOTE" and val and not val.startswith("@"):
                        cur_event["note"] = (cur_event.get("note", "") + " " + val).strip()

        elif cur_type == "FAM" and cur_id:
            fam = fams[cur_id]
            if level == 1:
                cur_event = None
                cur_note_target = None
                if tag == "HUSB":
                    fam["husb"] = val
                elif tag == "WIFE":
                    fam["wife"] = val
                elif tag == "CHIL":
                    fam["children"].append(val)
                elif tag == "MARR":
                    cur_event = {"date": "", "place": ""}
                    fam["marr"] = cur_event
                elif tag == "NOTE" and val and not val.startswith("@"):
                    fam["notes"].append(val)
                    cur_note_target = fam["notes"]
            elif level == 2:
                if cur_note_target is not None and tag in {"CONT", "CONC"} and cur_note_target:
                    cur_note_target[-1] += ("\n" if tag == "CONT" else "") + val
                elif cur_event is not None:
                    if tag == "DATE" and val:
                        cur_event["date"] = val
                    elif tag == "PLAC" and val:
                        cur_event["place"] = val

        elif cur_type == "SOUR" and cur_id:
            srec = ged_sources[cur_id]
            if level == 1:
                cur_note_target = None
                cur_sour_field = None
                if tag == "TITL":
                    srec["title"] = val
                    cur_sour_field = "title"
                elif tag == "AUTH":
                    srec["auth"] = val
                    cur_sour_field = "auth"
                elif tag == "PUBL":
                    srec["publ"] = val
                    cur_sour_field = "publ"
                elif tag == "NOTE" and val and not val.startswith("@"):
                    srec["notes"].append(val)
                    cur_note_target = srec["notes"]
            elif level == 2 and tag in {"CONT", "CONC"}:
                sep = "\n" if tag == "CONT" else ""
                if cur_note_target is not None and cur_note_target:
                    cur_note_target[-1] += sep + val
                elif cur_sour_field:
                    srec[cur_sour_field] += sep + val

    # Map GEDCOM @S...@ xrefs to sequential canonical source IDs (S002, S003, ...)
    extra_sources: list[dict[str, Any]] = []
    sour_xref_to_id: dict[str, str] = {}
    base_num = int(re.sub(r"\D", "", source_id) or "1")
    for idx, (sxref, srec) in enumerate(ged_sources.items(), base_num + 1):
        sid = f"S{idx:03d}"
        sour_xref_to_id[sxref] = sid
        entry: dict[str, Any] = {
            "id": sid,
            "title": srec["title"] or f"GEDCOM Source {sxref.strip('@')}",
            "type": "secondary compilation / index",
            "review": " ".join(srec["notes"]).strip() or "Imported from GEDCOM SOUR record; verify against original.",
        }
        if srec["auth"]:
            entry["repository"] = srec["auth"]
        if srec["publ"]:
            entry["publisher"] = srec["publ"]
        extra_sources.append(entry)

    used_ids: set[str] = set()
    xref_to_pid: dict[str, str] = {}
    people: list[dict[str, Any]] = []
    for xref, rec in indis.items():
        name = rec["name"] or xref.strip("@")
        pid = _slug_person_id(name, xref, used_ids)
        xref_to_pid[xref] = pid
        evs: list[dict[str, Any]] = []
        p_sources: list[str] = [source_id]
        for sxref in rec["sour_xrefs"]:
            mapped = sour_xref_to_id.get(sxref)
            if mapped and mapped not in p_sources:
                p_sources.append(mapped)
        for ev in rec["events"]:
            sxref = ev.pop("_sour_xref", None)
            sxrefs = ev.pop("_sour_xrefs", None) or ([sxref] if sxref else [])
            ev_sids: list[str] = []
            for sx in sxrefs:
                if sx and sx in sour_xref_to_id:
                    msid = sour_xref_to_id[sx]
                    if msid not in ev_sids:
                        ev_sids.append(msid)
                    if msid not in p_sources:
                        p_sources.append(msid)
            if ev_sids:
                ev["source"] = ev_sids[0]
                if len(ev_sids) > 1:
                    ev["sources"] = ev_sids
            if ev.get("date") or ev.get("place") or ev.get("note"):
                evs.append(ev)
        person: dict[str, Any] = {
            "id": pid,
            "name": name,
            "aliases": list(rec.get("aliases") or []),
            "events": evs,
            "sources": p_sources,
        }
        if rec["sex"] in {"M", "F"}:
            person["sex"] = rec["sex"]
        if rec["notes"]:
            person["summary"] = "\n".join(rec["notes"])
        liv = _infer_living(evs, cutoff_years=living_cutoff_years, private_flag=bool(rec.get("private")))
        if liv is not None:
            person["living"] = liv
        people.append(person)

    relationships: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()
    for fam in fams.values():
        fam_xref = fam["xref"]
        husb = xref_to_pid.get(fam["husb"]) if fam["husb"] else None
        wife = xref_to_pid.get(fam["wife"]) if fam["wife"] else None
        if husb and wife and husb != wife:
            pair = tuple(sorted((husb, wife)))
            ek = ("spouse", pair[0], pair[1])
            if ek not in seen_edges:
                seen_edges.add(ek)
                rel: dict[str, Any] = {
                    "type": "spouse",
                    "person1": husb,
                    "person2": wife,
                    "status": "likely",
                    "basis": "family_memory",
                    "sources": [source_id],
                }
                note_parts = []
                if fam["marr"] and (fam["marr"].get("date") or fam["marr"].get("place")):
                    note_parts.append(" · ".join(x for x in (fam["marr"].get("date"), fam["marr"].get("place")) if x))
                note_parts.extend(fam["notes"])
                if note_parts:
                    rel["note"] = " | ".join(note_parts)
                relationships.append(rel)
        for ch_xref in fam["children"]:
            child = xref_to_pid.get(ch_xref)
            if not child:
                continue
            pedi_kind = indis.get(ch_xref, {}).get("famc_pedi", {}).get(fam_xref, "biological")
            for par in (husb, wife):
                if not par or par == child:
                    continue
                ek = ("parent", par, child)
                if ek not in seen_edges:
                    seen_edges.add(ek)
                    relationships.append(
                        {
                            "type": "parent",
                            "parent": par,
                            "child": child,
                            "parent_kind": pedi_kind,
                            "status": "likely",
                            "basis": "family_memory",
                            "sources": [source_id],
                            "note": "Imported from GEDCOM; verify against primary civil/parish records.",
                        }
                    )
    return people, relationships, extra_sources


def import_gedcom_into_archive(
    gedcom_path: Path,
    archive_root: Path,
    *,
    root_name: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Import a GEDCOM file into archive_root/family/tree.json + sources.json."""
    if not gedcom_path.is_file():
        raise FileNotFoundError(f"GEDCOM file not found: {gedcom_path}")

    tree_out = archive_root / "family/tree.json"
    sources_out = archive_root / "family/sources.json"
    if tree_out.exists() and not force:
        raise FileExistsError(
            f"Refusing to overwrite existing {tree_out} without --force "
            f"(pass --force to back up and replace family/tree.json)."
        )

    text = decode_gedcom_bytes(gedcom_path.read_bytes())
    today = date.today().isoformat()
    src_id = "S001"
    people, relationships, extra_sources = parse_gedcom(text, source_id=src_id)
    if not people:
        raise ValueError(f"No INDI records found in GEDCOM file: {gedcom_path}")

    chosen = people[0]
    root_matched = False
    if root_name:
        needle = _fold_ascii(root_name).strip().lower()
        for p in people:
            pnorm = _fold_ascii(p["name"]).lower()
            if pnorm == needle or needle in pnorm:
                chosen = p
                root_matched = True
                break

    chosen_root = chosen["id"]
    chosen_name = chosen["name"]

    if tree_out.exists() and force:
        shutil.copy2(tree_out, tree_out.with_suffix(".json.bak"))
    if sources_out.exists() and force:
        shutil.copy2(sources_out, sources_out.with_suffix(".json.bak"))

    tree = {
        "schema_version": 2,
        "updated": today,
        "root": chosen_root,
        "description": f"Imported from {gedcom_path.name} on {today}. All imported links start as likely (family_memory) pending primary verification.",
        "people": people,
        "relationships": relationships,
    }
    sources = {
        "updated": today,
        "sources": [
            {
                "id": src_id,
                "title": f"Imported GEDCOM: {gedcom_path.name} ({today})",
                "type": "family recollection",
                "review": f"Initial GEDCOM intake ({len(people)} people, {len(relationships)} links); verify claims against primary records.",
            },
            *extra_sources,
        ],
    }
    (archive_root / "family").mkdir(parents=True, exist_ok=True)
    tree_out.write_text(json.dumps(tree, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sources_out.write_text(json.dumps(sources, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {
        "root": chosen_root,
        "root_name": chosen_name,
        "root_matched": root_matched or not root_name,
        "people": len(people),
        "relationships": len(relationships),
        "sources": len(sources["sources"]),
        "source_id": src_id,
    }
