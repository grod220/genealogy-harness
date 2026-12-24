"""Archive root resolution, declarative archive.config.json loader, and local portal state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import os
from pathlib import Path
import re
from typing import Any

from . import __version__

ARCHIVE_CONFIG_FILENAME = "archive.config.json"
LOCAL_STATE_REL = Path(".ledger/local")
LOCAL_PORTALS_REL = LOCAL_STATE_REL / "portals.json"
DEFAULT_LIVING_CUTOFF_YEARS = 110
DEFAULT_CONTRIBUTIONS_MEDIA_DIR = "documents/contributions"
DEFAULT_CONTRIBUTIONS_REPORTS_DIR = "research/contributions"

DEFAULT_WORLD_PALETTE: tuple[str, ...] = (
    "#e8a538",
    "#4fa3eb",
    "#eb5e57",
    "#32c9c2",
    "#42c478",
    "#8585f5",
    "#be7af2",
    "#b4c942",
    "#f08546",
    "#5ec6e8",
    "#f26b8c",
    "#a38ef7",
)

_VER_CLAUSE_RE = re.compile(r"^(>=|<=|!=|==|>|<)\s*(\d+(?:\.\d+)*)$")


@dataclass(frozen=True)
class ArchiveRoots:
    """Explicit separation of engine, archive, local machine state, and build output roots."""

    engine_root: Path
    archive_root: Path
    local_state_root: Path
    build_output_root: Path


def engine_root() -> Path:
    """Return the package directory of the installed genealogy_harness engine."""
    return Path(__file__).resolve().parent


def _parse_version_tuple(raw: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", raw or "")]
    return tuple(nums) if nums else (0,)


def _pad_ver(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)), b + (0,) * (n - len(b))


def check_harness_compat(spec: str, current_version: str = __version__) -> tuple[bool, str]:
    """Evaluate a PEP-440-like comma-separated version specifier (e.g. '>=0.2,<1.0')."""
    if not spec or not spec.strip():
        return True, "unspecified"
    cur = _parse_version_tuple(current_version)
    for raw_clause in spec.split(","):
        clause = raw_clause.strip()
        if not clause:
            continue
        m = _VER_CLAUSE_RE.match(clause)
        if not m:
            return False, f"unrecognized harness_compat clause: {clause!r}"
        op, target_s = m.group(1), m.group(2)
        a, b = _pad_ver(cur, _parse_version_tuple(target_s))
        ok = {
            ">=": a >= b,
            "<=": a <= b,
            ">": a > b,
            "<": a < b,
            "==": a == b,
            "!=": a != b,
        }[op]
        if not ok:
            return False, f"installed genealogy-harness {current_version} does not satisfy {spec!r}"
    return True, f"compatible ({current_version} satisfies {spec})"


def resolve_archive_root(explicit: str | Path | None = None, *, cwd: Path | None = None) -> Path:
    """Resolve ARCHIVE_ROOT from explicit arg, GENEALOGY_ARCHIVE_DIR, or nearest ancestor config/tree."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_dir = os.environ.get("GENEALOGY_ARCHIVE_DIR") or os.environ.get("LEDGER_ARCHIVE_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    start = Path(cwd or Path.cwd()).resolve()
    for candidate in (start, *start.parents):
        if (candidate / ARCHIVE_CONFIG_FILENAME).is_file() or (candidate / "family/tree.json").is_file():
            return candidate
    return start


def resolve_roots(explicit_archive: str | Path | None = None, *, cwd: Path | None = None) -> ArchiveRoots:
    """Resolve all four canonical roots cleanly."""
    archive = resolve_archive_root(explicit_archive, cwd=cwd)
    local_state = Path(
        os.environ.get("GENEALOGY_LOCAL_STATE_DIR") or (archive / LOCAL_STATE_REL)
    ).expanduser().resolve()
    build_out = Path(
        os.environ.get("GENEALOGY_BUILD_OUTPUT_DIR") or (archive / "site")
    ).expanduser().resolve()
    return ArchiveRoots(
        engine_root=engine_root(),
        archive_root=archive,
        local_state_root=local_state,
        build_output_root=build_out,
    )


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return slug or "line"


def auto_derive_worlds(tree: dict[str, Any], focal_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """Derive default lineage worlds directly from grandparents of focal person(s) when config omits worlds."""
    people = {str(p["id"]): p for p in tree.get("people", []) if isinstance(p, dict) and p.get("id")}
    rels = tree.get("relationships", []) or []
    parents_of: dict[str, list[tuple[str, str]]] = {}
    for r in rels:
        if r.get("type") == "parent" and r.get("child") and r.get("parent"):
            kind = str(r.get("parent_kind") or "biological").strip().lower()
            parents_of.setdefault(str(r["child"]), []).append((str(r["parent"]), kind))

    seeds = [pid for pid in (focal_ids or []) if pid in people]
    if not seeds and tree.get("root") in people:
        seeds = [str(tree["root"])]
    if not seeds and people:
        seeds = [next(iter(people))]

    worlds: list[dict[str, Any]] = []
    seen_gp: set[str] = set()
    color_idx = 0
    for focal in seeds:
        for par_id, _ in parents_of.get(focal, []):
            gps = parents_of.get(par_id, [])
            targets = gps if gps else [(par_id, "biological")]
            for gp_id, gp_kind in targets:
                if gp_id in seen_gp or gp_id not in people:
                    continue
                seen_gp.add(gp_id)
                gp = people[gp_id]
                name = str(gp.get("name") or gp_id)
                color = DEFAULT_WORLD_PALETTE[color_idx % len(DEFAULT_WORLD_PALETTE)]
                color_idx += 1
                worlds.append(
                    {
                        "id": _slugify(gp_id),
                        "name": name,
                        "short": name,
                        "country": "",
                        "side": focal,
                        "color": color,
                        "anchors": [gp_id],
                        "progress_roots": [
                            {"id": gp_id, "weight": 1.0, "kind": "adoptive_legal" if gp_kind in {"adoptive", "legal"} else "biological"}
                        ],
                        "task_prefixes": [],
                    }
                )
    return worlds


def load_archive_config(
    archive_root: Path | str | None = None,
    *,
    tree: dict[str, Any] | None = None,
    strict_compat: bool = False,
) -> dict[str, Any]:
    """Load declarative archive.config.json, synthesizing sensible defaults for fresh archives."""
    root = resolve_archive_root(archive_root)
    cfg_path = root / ARCHIVE_CONFIG_FILENAME
    raw: dict[str, Any] = {}
    if cfg_path.is_file():
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded

    needs_tree = (
        not str((raw.get("archive") or {}).get("default_root") or "").strip()
        or not raw.get("perspectives")
        or not raw.get("worlds")
    )
    tree_data = tree
    if tree_data is None and needs_tree and (root / "family/tree.json").is_file():
        try:
            tree_data = json.loads((root / "family/tree.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            tree_data = None

    default_root = (
        str((raw.get("archive") or {}).get("default_root") or "").strip()
        or str((tree_data or {}).get("root") or "").strip()
    )
    perspectives = list(raw.get("perspectives") or [])
    if not perspectives and default_root:
        p_name = default_root
        if isinstance(tree_data, dict):
            for p in tree_data.get("people", []):
                if p.get("id") == default_root:
                    p_name = str(p.get("name") or default_root).split()[0]
                    break
        perspectives = [{"id": default_root, "label": p_name, "tier": "primary_bio"}]

    primary_ids = [
        str(p["id"])
        for p in perspectives
        if isinstance(p, dict) and p.get("id") and p.get("tier", "primary_bio") == "primary_bio"
    ]
    if not primary_ids and default_root:
        primary_ids = [default_root]

    worlds = list(raw.get("worlds") or [])
    if not worlds and isinstance(tree_data, dict):
        worlds = auto_derive_worlds(tree_data, focal_ids=primary_ids)

    privacy = dict(raw.get("privacy") or {})
    privacy.setdefault("living_cutoff_years", DEFAULT_LIVING_CUTOFF_YEARS)

    archive_meta = dict(raw.get("archive") or {})
    archive_meta.setdefault("title", "The Family Ledger")
    archive_meta.setdefault("subtitle", "Private Family Archive")
    archive_meta["default_root"] = default_root

    paths_cfg = dict(raw.get("paths") or {})
    if "contributions_media_dir" not in paths_cfg:
        if (root / "documents/family-history/contributions").is_dir():
            paths_cfg["contributions_media_dir"] = "documents/family-history/contributions"
        else:
            paths_cfg["contributions_media_dir"] = (
                os.environ.get("GENEALOGY_DEFAULT_CONTRIBUTIONS_MEDIA_DIR") or DEFAULT_CONTRIBUTIONS_MEDIA_DIR
            )
    paths_cfg.setdefault("contributions_reports_dir", DEFAULT_CONTRIBUTIONS_REPORTS_DIR)

    surnames_raw = raw.get("surnames") or {}
    surnames_cfg = {
        "canonical_map": {
            str(k).strip().lower(): str(v).strip().lower()
            for k, v in (surnames_raw.get("canonical_map") or {}).items()
            if str(k).strip() and str(v).strip()
        },
        "dialectal_variants": {
            str(k).strip().lower(): [str(x) for x in v if str(x).strip()]
            for k, v in (surnames_raw.get("dialectal_variants") or {}).items()
            if str(k).strip() and isinstance(v, list)
        },
        "place_stop_words": [str(x).strip().lower() for x in (surnames_raw.get("place_stop_words") or []) if str(x).strip()],
        "female_given_hints": [str(x).strip().lower() for x in (surnames_raw.get("female_given_hints") or []) if str(x).strip()],
        "male_given_hints": [str(x).strip().lower() for x in (surnames_raw.get("male_given_hints") or []) if str(x).strip()],
    }

    evidence_raw = raw.get("evidence") or {}
    evidence_cfg = {
        "portrait_genre_patterns": [str(x) for x in (evidence_raw.get("portrait_genre_patterns") or []) if str(x).strip()],
    }

    epistemic_raw = raw.get("epistemic") or {}
    epistemic_cfg = {
        "secondary_compilation_patterns": [
            str(x) for x in (epistemic_raw.get("secondary_compilation_patterns") or []) if str(x).strip()
        ],
    }

    site_cfg = dict(raw.get("site") or {})
    site_cfg.setdefault("custom_builder", False)
    site_cfg.setdefault("custom_server", False)

    harness_compat = str(raw.get("harness_compat") or ">=0.2,<1.0")
    compat_ok, compat_msg = check_harness_compat(harness_compat)
    if strict_compat and not compat_ok:
        raise RuntimeError(f"Incompatible archive.config.json: {compat_msg}")

    return {
        "schema_version": int(raw.get("schema_version") or 1),
        "harness_compat": harness_compat,
        "harness_compat_ok": compat_ok,
        "harness_compat_message": compat_msg,
        "archive": archive_meta,
        "perspectives": perspectives,
        "primary_root_ids": primary_ids,
        "secondary_roots": list(raw.get("secondary_roots") or []),
        "thin_bio_anchors": list(raw.get("thin_bio_anchors") or []),
        "worlds": worlds,
        "anchor_labels": dict(raw.get("anchor_labels") or {}),
        "paths": paths_cfg,
        "surnames": surnames_cfg,
        "evidence": evidence_cfg,
        "epistemic": epistemic_cfg,
        "site": site_cfg,
        "privacy": privacy,
        "config_path": str(cfg_path) if cfg_path.is_file() else None,
    }


_CONTRIB_MEDIA_DIR_CACHE: dict[tuple[str, int | None, str], str] = {}


def contributions_media_dir(archive_root: Path | str | None = None) -> str:
    """Return the configured relative media directory for staged contribution evidence."""
    root = resolve_archive_root(archive_root)
    cfg_path = root / ARCHIVE_CONFIG_FILENAME
    try:
        cfg_mtime = cfg_path.stat().st_mtime_ns
    except OSError:
        cfg_mtime = None
    env_default = os.environ.get("GENEALOGY_DEFAULT_CONTRIBUTIONS_MEDIA_DIR") or ""
    cache_key = (str(root), cfg_mtime, env_default)
    cached = _CONTRIB_MEDIA_DIR_CACHE.get(cache_key)
    if cached is not None:
        return cached
    value = ""
    if cfg_mtime is not None:
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                value = str((raw.get("paths") or {}).get("contributions_media_dir") or "").strip("/")
        except (OSError, ValueError):
            value = ""
    if not value:
        if (root / "documents/family-history/contributions").is_dir():
            value = "documents/family-history/contributions"
        else:
            value = (env_default or DEFAULT_CONTRIBUTIONS_MEDIA_DIR).strip("/")
    _CONTRIB_MEDIA_DIR_CACHE[cache_key] = value
    return value


def load_local_portals(archive_root: Path | str | None = None) -> dict[str, Any]:
    """Load per-machine gitignored portal subscriptions & local preferences from local_state_root/portals.json."""
    roots = resolve_roots(archive_root)
    local_path = roots.local_state_root / "portals.json"
    if local_path.is_file():
        try:
            data = json.loads(local_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {"schema_version": 1, "subscriptions": {}, "preferences": {}}


def parse_subscription_expiry(local_portals: dict[str, Any], portal_key: str) -> date | None:
    """Parse an ISO YYYY-MM-DD subscription expiry date from local portal config, if set."""
    sub = (local_portals.get("subscriptions") or {}).get(portal_key)
    if not isinstance(sub, dict):
        return None
    raw = str(sub.get("expires") or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None
