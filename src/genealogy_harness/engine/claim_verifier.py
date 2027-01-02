"""Claim-Level Verification: dependency clusters, neutral packets and recall canaries (Harness v2, Module D).

- `split`: partition a proposal into dependency clusters that can be reviewed and integrated on their own.
  Rows that share a new or edited record are never separated. The size caps only limit how many
  independent components are packed together, so one component larger than a cap is kept whole and
  flagged `oversized`.
- `packet` / `queue`: neutral blind-reading packets, routed to a provider that did not write the proposal.
- `canary-seed` / `canary-check`: known entries used as a blind recall control for a register sweep.

Read-only on canonical data and on source contributions. Only `split --emit` and `--out` write files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable, Iterator

from genealogy_harness.config import contributions_media_dir, resolve_archive_root
from genealogy_harness.engine import integrity
from genealogy_harness.engine import interval_ledger as il

Delta = dict[str, Any]
RowRef = tuple[str, int]  # (operation key, row index)

CONTRIBUTIONS_REL = Path("research/contributions")
SPLIT_MANIFEST = "split-parent.json"
PACKET_NAME = "verification-packet.json"
KEY_NAME = "verification-key.json"
DEFAULT_MAX_SCANS = 5
DEFAULT_MAX_EDGES = 15

EDGE_KEYS = ("add_relationships", "update_relationships", "remove_relationships")
VISUAL_EXTS = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".pdf", ".webp", ".jp2", ".gif", ".bmp", ".djvu"})
SOURCE_PATH_KEYS = ("path", "local_path", "local_file", "localFile", "file", "second_image", "evidence_file",
                    "local_files", "files")

# Preference order per modality. The first provider that did not author the proposal is used.
VERIFIER_ROUTES: dict[str, tuple[str, ...]] = {
    "visual": ("claude:opus", "codex:gpt-6.1-terra", "gemini:helium-high"),
    "text": ("codex:gpt-6.2-sol", "claude:opus", "gemini:helium-high"),
}
# Worker lane tokens in run names (`<wave>-cl-1-<slug>`) that integrity.detect_provider does not know.
_LANE_TOKENS = {"cl": "claude", "cx": "codex"}


# --- shared helpers ---------------------------------------------------------

def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_rows(root: Path, name: str, key: str) -> list[dict[str, Any]]:
    path = root / "family" / name
    return _load_json(path).get(key, []) if path.is_file() else []


def load_sources(root: Path) -> dict[str, dict[str, Any]]:
    return {s["id"]: s for s in _load_rows(root, "sources.json", "sources") if s.get("id")}


def load_people(root: Path) -> dict[str, dict[str, Any]]:
    return {p["id"]: p for p in _load_rows(root, "tree.json", "people") if p.get("id")}


def resolve_contribution(root: Path, target: str | Path) -> Path:
    """Accept a run ID, a contribution directory or a path to its proposed-delta.json."""
    raw = Path(target).expanduser()
    for cand in (root / CONTRIBUTIONS_REL / raw, raw, root / raw):
        if cand.is_file():
            cand = cand.parent
        if (cand / "proposed-delta.json").is_file():
            return cand.resolve()
    raise ValueError(f"No proposed-delta.json found for {target}")


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _source_paths(source: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in SOURCE_PATH_KEYS:
        out.extend(s.strip() for s in _strings(source.get(key)) if s.strip())
    return list(dict.fromkeys(out))


def is_visual(locator: str) -> bool:
    return Path(re.split(r"[?#]", locator)[0]).suffix.lower() in VISUAL_EXTS


def _norm_ref(value: str) -> str:
    return value.strip().removeprefix("@")


# --- dependency clusters ----------------------------------------------------

@dataclass
class Atom:
    """A minimal set of rows that cannot be integrated apart."""

    refs: list[RowRef]
    digest: str
    locality: str
    edges: int
    scans: set[str]
    anchor: str


@dataclass
class Cluster:
    cluster_id: str
    locality: str
    claim_digest: str
    atom_digests: list[str]
    delta: Delta
    source_paths: list[str]
    edges: int
    scans: int
    oversized: bool
    refs: list[RowRef] = field(repr=False, default_factory=list)

    def to_dict(self, *, include_delta: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "cluster_id": self.cluster_id,
            "locality": self.locality,
            "claim_digest": self.claim_digest,
            "atom_digests": self.atom_digests,
            "edges": self.edges,
            "scans": self.scans,
            "oversized": self.oversized,
            "operation_counts": integrity.counts(self.delta),
            "source_paths": self.source_paths,
        }
        if include_delta:
            out["delta"] = self.delta
        return out


def _defines(key: str, row: dict[str, Any]) -> set[str]:
    """Record IDs this row creates or changes. Every other row naming one of them depends on it."""
    fields = {
        "add_sources": ("id", "alias"),
        "merge_people": ("keep", "drop"),
        "add_ceilings": ("person_id",),
    }.get(key, () if key in EDGE_KEYS else ("id",))
    return {_norm_ref(row[f]) for f in fields if isinstance(row.get(f), str) and row[f].strip() not in ("", "auto")}


def _edge_child(row: dict[str, Any]) -> str | None:
    return row.get("child") if row.get("type", "parent") == "parent" else None


def _edge_sources(row: dict[str, Any]) -> set[str]:
    return {_norm_ref(s) for k in ("sources", "add_sources") for s in _strings(row.get(k))}


def _components(delta: Delta) -> list[list[RowRef]]:
    refs: list[RowRef] = [(k, i) for k in integrity.OPERATIONS for i in range(len(delta.get(k, [])))]
    parent: dict[RowRef, RowRef] = {r: r for r in refs}

    def find(x: RowRef) -> RowRef:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: RowRef, b: RowRef) -> None:
        parent[find(b)] = find(a)

    definer: dict[str, RowRef] = {}
    for ref in refs:
        for token in _defines(ref[0], delta[ref[0]][ref[1]]):
            union(definer.setdefault(token, ref), ref)
    for ref in refs:
        for value in _strings(delta[ref[0]][ref[1]]):
            hit = definer.get(_norm_ref(value))
            if hit is not None:
                union(hit, ref)

    # Two parents read from one act stand together, as does a correction with the edge that replaces it.
    by_pair: dict[Any, list[RowRef]] = defaultdict(list)
    for key in EDGE_KEYS:
        for i, row in enumerate(delta.get(key, [])):
            child = _edge_child(row)
            group = child if child else frozenset(str(row.get(k)) for k in ("person1", "person2"))
            by_pair[group].append((key, i))
    for members in by_pair.values():
        for n, a in enumerate(members):
            for b in members[n + 1:]:
                correction = {a[0], b[0]} != {"add_relationships"}
                if correction or _edge_sources(delta[a[0]][a[1]]) & _edge_sources(delta[b[0]][b[1]]):
                    union(a, b)

    groups: dict[RowRef, list[RowRef]] = defaultdict(list)
    for ref in refs:
        groups[find(ref)].append(ref)
    return list(groups.values())


def _local_sources(delta: Delta, sources: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Canonical sources overlaid with the ones this proposal declares."""
    known = dict(sources)
    for row in delta.get("add_sources", []):
        for token in _defines("add_sources", row):
            known[token] = row
    return known


def _cited(rows: Iterable[tuple[str, dict[str, Any]]], known: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for key, row in rows:
        if key == "add_sources":
            out[id(row)] = row
        for value in _strings(row):
            source = known.get(_norm_ref(value))
            if source is not None:
                out[id(source)] = source
    return list(out.values())


def _paths(cited: Iterable[dict[str, Any]]) -> list[str]:
    return sorted({p for s in cited for p in _source_paths(s)})


def _place_key(place: str) -> str:
    first = re.sub(r"[(\[].*?[)\]]", " ", place).split(",")[0]
    return re.sub(r"\s+", " ", first).strip().casefold()


def _locality(rows: list[tuple[str, dict[str, Any]]], cited: list[dict[str, Any]],
              people: dict[str, dict[str, Any]]) -> str:
    votes: Counter[str] = Counter()

    def vote_events(row: dict[str, Any]) -> None:
        for key in ("events", "add_events"):
            for ev in row.get(key) or []:
                if isinstance(ev, dict) and isinstance(ev.get("place"), str):
                    votes[_place_key(ev["place"])] += 1

    for _, row in rows:
        vote_events(row)
        if isinstance(row.get("locality"), str):
            votes[_place_key(row["locality"])] += 1
    if not votes:
        votes.update(_place_key(s["place"]) for s in cited if isinstance(s.get("place"), str))
    if not votes:
        for _, row in rows:
            for key in ("child", "parent", "person1", "person2", "id", "person_id"):
                vote_events(people.get(str(row.get(key)), {}))
    votes.pop("", None)
    return min(votes, key=lambda k: (-votes[k], k)) if votes else "unspecified"


def _anchor(rows: list[tuple[str, dict[str, Any]]]) -> str:
    """Order atoms by identity, not wording, so an edited note does not reshuffle the packing."""
    ids = []
    for key, row in rows:
        ids.append(f"{key}:" + "|".join(str(row.get(f) or "") for f in
                                        ("id", "alias", "keep", "drop", "person_id", "type", "parent", "child",
                                         "person1", "person2")))
    return min(ids)


def claim_digest(delta: Delta, source_paths: Iterable[str]) -> str:
    """Order-independent sha256 over the operations and the evidence paths. Run metadata is excluded."""
    ops = {k: sorted(integrity.digest(r) for r in delta[k]) for k in integrity.OPERATIONS if delta.get(k)}
    return integrity.digest({"operations": ops, "source_paths": sorted(set(source_paths))})


def _slice(delta: Delta, refs: Iterable[RowRef]) -> Delta:
    chosen = set(refs)
    out: Delta = {}
    for key in integrity.OPERATIONS:
        rows = [r for i, r in enumerate(delta.get(key, [])) if (key, i) in chosen]
        if rows:
            out[key] = rows
    return out


def split_delta(
    delta: Delta,
    *,
    sources: dict[str, dict[str, Any]] | None = None,
    people: dict[str, dict[str, Any]] | None = None,
    max_scans: int = DEFAULT_MAX_SCANS,
    max_edges: int = DEFAULT_MAX_EDGES,
    prior_clusters: Iterable[Iterable[str]] = (),
) -> list[Cluster]:
    """Partition `delta` into self-contained clusters.

    `prior_clusters` holds the atom digests of clusters emitted earlier. Any whose atoms are all
    unchanged is reproduced exactly, so a correction elsewhere leaves its digest and review valid.
    """
    if max_scans < 1 or max_edges < 1:
        raise ValueError("max_scans and max_edges must be at least 1")
    integrity.validate_shape(delta)
    known = _local_sources(delta, sources or {})

    atoms: list[Atom] = []
    for refs in _components(delta):
        rows = [(k, delta[k][i]) for k, i in refs]
        cited = _cited(rows, known)
        paths = _paths(cited)
        atoms.append(Atom(
            refs=refs,
            digest=claim_digest(_slice(delta, refs), paths),
            locality=_locality(rows, cited, people or {}),
            edges=sum(k in EDGE_KEYS for k, _ in refs),
            scans={p for p in paths if is_visual(p)},
            anchor=_anchor(rows),
        ))
    atoms.sort(key=lambda a: (a.locality, a.anchor, a.digest))

    bins: list[list[Atom]] = []
    free = list(atoms)
    for prior in prior_clusters:
        want = Counter(prior)
        picked: list[Atom] = []
        for atom in free:
            if want[atom.digest] > 0:
                want[atom.digest] -= 1
                picked.append(atom)
        if picked and not +want:
            bins.append(picked)
            taken = {id(a) for a in picked}
            free = [a for a in free if id(a) not in taken]

    current: list[Atom] = []
    for atom in free:
        if current and (
            atom.locality != current[0].locality
            or sum(a.edges for a in current) + atom.edges > max_edges
            or len(set().union(atom.scans, *(a.scans for a in current))) > max_scans
        ):
            bins.append(current)
            current = []
        current.append(atom)
    if current:
        bins.append(current)

    clusters: list[Cluster] = []
    for members in bins:
        refs = sorted(r for a in members for r in a.refs)
        part = _slice(delta, refs)
        paths = _paths(_cited([(k, delta[k][i]) for k, i in refs], known))
        digest = claim_digest(part, paths)
        edges, scans = sum(a.edges for a in members), len({p for p in paths if is_visual(p)})
        clusters.append(Cluster(
            cluster_id=f"c-{digest[:12]}", locality=members[0].locality, claim_digest=digest,
            atom_digests=sorted(a.digest for a in members), delta=part, source_paths=paths,
            edges=edges, scans=scans, oversized=edges > max_edges or scans > max_scans, refs=refs,
        ))
    clusters.sort(key=lambda c: (c.locality, c.claim_digest))

    rebuilt: Counter[Any] = Counter()
    for c in clusters:
        rebuilt.update(integrity.mutations(c.delta))
    if rebuilt != integrity.mutations(delta):
        raise RuntimeError("Split lost or duplicated operations")
    return clusters


def _children(root: Path) -> Iterator[tuple[Path, dict[str, Any]]]:
    """Every emitted split child with its parent link."""
    base = root / CONTRIBUTIONS_REL
    for path in base.glob(f"*-split-*/{SPLIT_MANIFEST}"):
        try:
            link = _load_json(path)
        except (OSError, ValueError):
            continue
        if isinstance(link, dict) and link.get("parent_run_id"):
            yield path.parent, link


def split_contribution(
    root: Path,
    target: str | Path,
    *,
    max_scans: int = DEFAULT_MAX_SCANS,
    max_edges: int = DEFAULT_MAX_EDGES,
    emit: bool = False,
) -> dict[str, Any]:
    """Plan a split, and with `emit` write one child contribution per cluster. The source is never changed."""
    root = Path(root).resolve()
    directory = resolve_contribution(root, target)
    delta = _load_json(directory / "proposed-delta.json")
    sources, people = load_sources(root), load_people(root)
    run_id = directory.name
    existing = sorted(((p, link) for p, link in _children(root) if link["parent_run_id"] == run_id),
                      key=lambda item: item[0].name)
    clusters = split_delta(delta, sources=sources, people=people, max_scans=max_scans, max_edges=max_edges,
                           prior_clusters=[link.get("atom_digests") or [] for _, link in existing])

    # A review trigger in the parent's report or flags applies to every child, not just the rows that show it.
    force_review = integrity.consequential({"requires_review": delta.get("requires_review")},
                                           _read_text(directory / "report.md"))
    avoid = author_providers(delta, directory)
    author = str(delta.get("author") or "").strip() or "/".join(sorted(avoid))

    by_digest = {link.get("claim_digest"): p for p, link in existing}
    items = []
    for cluster in clusters:
        prior = by_digest.get(cluster.claim_digest)
        name = prior.name if prior else f"{run_id}-split-{cluster.claim_digest[:12]}"
        items.append({**cluster.to_dict(), "child_run_id": name, "exists": prior is not None})
    result: dict[str, Any] = {
        "run_id": run_id,
        "parent_proposal_sha256": integrity.digest(delta),
        "max_scans": max_scans,
        "max_edges": max_edges,
        "emitted": [],
        "clusters": items,
        "stale_children": sorted(p.name for d, p in by_digest.items() if d not in {c.claim_digest for c in clusters}),
    }
    if not emit:
        return result
    if any((directory / marker).is_file() for marker in (".integrated.json", ".superseded.json")):
        raise ValueError(f"{run_id} is already integrated or superseded")
    if len(clusters) < 2:
        raise ValueError(f"{run_id} is a single dependency cluster, so there is nothing to split")

    base = root / CONTRIBUTIONS_REL
    for cluster, item in zip(clusters, items):
        if item["exists"]:
            continue
        name = item["child_run_id"]
        child: Delta = {"run_id": name, **({"author": author} if author else {}),
                        "description": f"Cluster {cluster.cluster_id} of {run_id}",
                        **({"requires_review": True} if force_review else {}), **cluster.delta}
        packet, key = compile_packet(child, name, sources=sources, avoid=avoid)
        link = {
            "parent_run_id": run_id,
            "parent_proposal_sha256": result["parent_proposal_sha256"],
            "cluster_id": cluster.cluster_id,
            "claim_digest": cluster.claim_digest,
            "atom_digests": cluster.atom_digests,
        }
        report = (f"# {name}\n\nOne dependency cluster split from `{run_id}` for separate review.\n\n"
                  f"It holds {cluster.edges} relationship operations resting on {cluster.scans} scans. "
                  f"The parent report has the full account of the research.\n")
        tmp = Path(tempfile.mkdtemp(prefix=".split-", dir=base))
        try:
            tmp.chmod(0o755)
            for filename, payload in (("proposed-delta.json", child), (PACKET_NAME, packet), (KEY_NAME, key),
                                      (SPLIT_MANIFEST, link)):
                (tmp / filename).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            (tmp / "report.md").write_text(report, encoding="utf-8")
            os.rename(tmp, base / name)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        result["emitted"].append(name)
    return result


# --- neutral packets and queue ----------------------------------------------

def author_providers(delta: Delta, directory: Path | str) -> set[str]:
    """Providers that authored the proposal. Respects explicit author precedence while catching joint authorship.

    If `delta["author"]` names one or more providers (e.g. "Claude Sonnet" or "Claude and Gemini"),
    return all providers named in `delta["author"]` without letting a `codex-*` coordinator folder
    falsely contaminate the set. Otherwise fall back to `detect_author_provider` / hint tokens.
    """
    name = Path(directory).name
    explicit_author = str(delta.get("author") or "").strip().lower()
    if explicit_author:
        toks = set(re.split(r"[^a-z]+", explicit_author))
        explicit_hits = {p for t, p in _LANE_TOKENS.items() if t in toks}
        explicit_hits.update(p for p in ("codex", "claude", "gemini", "opencode") if p in toks)
        p_single = integrity.detect_provider(explicit_author)
        if p_single:
            explicit_hits.add(str(p_single))
        if explicit_hits:
            return {str(p) for p in explicit_hits}
    primary = integrity.detect_author_provider(delta, name)
    if primary:
        return {str(primary)}
    found: set[str] = set()
    hint = integrity.author_provider_hint(delta, name).lower()
    tokens = set(re.split(r"[^a-z]+", hint))
    found.update(p for t, p in _LANE_TOKENS.items() if t in tokens)
    found.update(p for p in ("codex", "claude", "gemini", "opencode") if p in tokens)
    return {str(p) for p in found if p}


def route_verifier(modality: str, avoid: set[str]) -> str:
    for route in VERIFIER_ROUTES[modality]:
        if route.split(":")[0] not in avoid:
            return route
    return "human:unassigned"


_QUESTIONS = {
    "parent": "Which people does the record name, and what parent and child relationships does it state? Quote the words.",
    "relationship": "Which people does the record name, and how does it say they are related? Quote the words.",
    "person": "Transcribe every name, date, age, place and occupation in the entry.",
    "source": "Transcribe the record in full, marking each unclear letter or word.",
    "coverage": "List every entry you can read in this unit, and say which pages or lines you could not read.",
    "ceiling": "What does each unit cover, what does it say about earlier generations, and what remains unread?",
    "other": "What does the record state directly, and what does it leave open?",
}


def _claim_kind(key: str, row: dict[str, Any]) -> str:
    if key in EDGE_KEYS:
        return "parent" if row.get("type", "parent") == "parent" else "relationship"
    return {"add_people": "person", "update_people": "person", "merge_people": "person", "add_sources": "source",
            "update_sources": "source", "add_coverage": "coverage", "add_ceilings": "ceiling"}.get(key, "other")


def compile_packet(
    delta: Delta,
    run_id: str,
    *,
    sources: dict[str, dict[str, Any]] | None = None,
    attached: Iterable[str] = (),
    avoid: set[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return `(packet, key)`. The packet carries no names, grades, notes, titles or filenames.

    Those all reveal what the author concluded. The key maps neutral labels to real locators only.
    """
    known = _local_sources(delta, sources or {})
    avoid = author_providers(delta, run_id) if avoid is None else avoid
    labels: dict[str, str] = {}
    evidence: list[dict[str, Any]] = []
    counters: Counter[str] = Counter()

    def label(locator: str, source_class: str) -> str:
        if locator not in labels:
            kind = "scan" if is_visual(locator) else "text"
            counters[kind] += 1
            labels[locator] = f"{kind}_{counters[kind]:02d}"
            evidence.append({"label": labels[locator], "source_class": source_class})
        return labels[locator]

    grouped: dict[tuple[str, tuple[str, ...]], int] = Counter()
    for key in integrity.OPERATIONS:
        for row in delta.get(key, []):
            if key in ("add_leads", "close_leads"):
                continue
            refs: list[str] = []
            for source in _cited([(key, row)], known):
                locators = _source_paths(source) or [u for u in _strings(source.get("url")) if u.strip()]
                refs.extend(label(p, str(source.get("type") or "record")) for p in locators)
            grouped[(_claim_kind(key, row), tuple(sorted(set(refs))))] += 1
    for locator in attached:
        label(locator, "attached file")

    modality = "visual" if any(is_visual(p) for p in labels) else "text"
    claims = [
        {"claim": n, "kind": kind, "count": count, "evidence": list(refs), "question": _QUESTIONS[kind]}
        for n, ((kind, refs), count) in enumerate(sorted(grouped.items()), 1)
    ]
    packet = {
        "schema": "verification-packet/1",
        "packet_id": hashlib.sha256(run_id.encode()).hexdigest()[:12],
        "proposal_sha256": integrity.digest(delta),
        "modality": modality,
        "route": route_verifier(modality, avoid),
        "author_providers": sorted(avoid),
        "instructions": [
            f"Phase 1: read every evidence item before opening the proposal or any report. {KEY_NAME} maps "
            "labels to locators. A filename is not evidence.",
            "Write down the literal reading and mark unclear text. Do not guess what the reading is meant to support.",
            "Phase 2: only then compare your reading with proposed-delta.json and record each disagreement.",
            "Sign second-reading.md with the proposal_sha256 above.",
        ],
        "evidence": evidence,
        "claims": claims,
    }
    return packet, {"packet_id": packet["packet_id"], "locators": {v: k for k, v in labels.items()}}


def _attached_visuals(root: Path, directory: Path, media_rel: str) -> list[str]:
    out: list[str] = []
    for base in (directory, root / media_rel / directory.name):
        if base.is_dir():
            out.extend(str(p.relative_to(root)) for p in base.rglob("*") if is_visual(p.name) and p.is_file())
    return sorted(set(out))


def build_packet(root: Path, target: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compile the neutral packet and its locator key for one contribution."""
    root = Path(root).resolve()
    directory = resolve_contribution(root, target)
    delta = _load_json(directory / "proposed-delta.json")
    integrity.validate_shape(delta)
    return compile_packet(delta, directory.name, sources=load_sources(root),
                          attached=_attached_visuals(root, directory, contributions_media_dir(root)))


def _review_state(delta: Delta, directory: Path) -> tuple[str, str]:
    """Return `(state, reason)`, using the integration gate itself to decide `verified`."""
    if (directory / "HOLD.md").is_file():
        return "quarantined", "HOLD.md present"
    text = _read_text(directory / "second-reading.md")
    if not text:
        return "pending", "no second reading"
    try:
        integrity.require_review(delta, directory)
    except ValueError as exc:
        disposition = re.search(r"(?im)^Integration disposition:[ \t]*(\S.*?)\s*$", text)
        current = re.search(rf"(?im)^Proposal SHA256:[ \t]*{integrity.digest(delta)}\s*$", text)
        settled = disposition and "pending" not in disposition[1].lower() and disposition[1].lower() != "verified"
        return ("quarantined" if current and settled else "pending"), str(exc)
    reviewer = re.search(r"(?im)^(?:Reviewer|Verifier):[ \t]*(.+?)\s*$", text)
    provider = integrity.detect_provider(reviewer[1]) if reviewer else None
    if provider and provider in author_providers(delta, directory):
        return "pending", f"second reading came from the authoring provider ({provider})"
    return "verified", ""


def build_verification_queue(root: Path) -> dict[str, Any]:
    """List unintegrated proposals that need an independent reading.

    `visual` and `text` partition `pending`. `quarantined` means a reader declined the current revision or
    the run is on hold, and `invalid` that the proposal does not fit the current schema. `not_required` counts proposals the integration gate
    accepts without a reading, and `split_parents` those replaced by a current set of split children.
    """
    root = Path(root).resolve()
    base = root / CONTRIBUTIONS_REL
    summary = dict.fromkeys(
        ("pending", "visual", "text", "verified", "quarantined", "invalid", "not_required", "split_parents"), 0)
    items: list[dict[str, Any]] = []
    if not base.is_dir():
        return {"summary": summary, "items": items}
    sources = load_sources(root)
    media_rel = contributions_media_dir(root)
    split_of = {(link["parent_run_id"], link.get("parent_proposal_sha256")) for _, link in _children(root)}

    for entry in sorted(os.scandir(base), key=lambda e: e.name):
        if entry.name.startswith(".") or not os.path.isfile(os.path.join(entry.path, "proposed-delta.json")):
            continue
        if any(os.path.isfile(os.path.join(entry.path, m)) for m in (".integrated.json", ".superseded.json")):
            continue
        directory = Path(entry.path)
        item: dict[str, Any] = {"run_id": entry.name}
        try:
            delta = _load_json(directory / "proposed-delta.json")
            integrity.validate_shape(delta)
        except (OSError, ValueError) as exc:
            summary["invalid"] += 1
            items.append({**item, "state": "invalid", "reason": f"unreadable proposal: {exc}"})
            continue
        digest = integrity.digest(delta)
        if (entry.name, digest) in split_of:
            summary["split_parents"] += 1
            continue
        known = _local_sources(delta, sources)
        rows = [(k, r) for k in integrity.OPERATIONS for r in delta.get(k, [])]
        cited_scans = {p for p in _paths(_cited(rows, known)) if is_visual(p)}
        scan_claims = bool(cited_scans and (delta.get("add_people") or delta.get("add_relationships")))
        if not scan_claims and not integrity.consequential(delta, _read_text(directory / "report.md")):
            summary["not_required"] += 1
            continue
        state, reason = _review_state(delta, directory)
        scans = cited_scans | set(_attached_visuals(root, directory, media_rel))
        modality = "visual" if scans else "text"
        avoid = author_providers(delta, directory)
        edges = sum(len(delta.get(k, [])) for k in EDGE_KEYS)
        summary[state] += 1
        if state == "pending":
            summary[modality] += 1
        items.append({
            **item, "state": state, "reason": reason, "modality": modality,
            "route": route_verifier(modality, avoid), "author_providers": sorted(avoid),
            "proposal_sha256": digest, "edges": edges, "scans": len(scans),
            "split_suggested": edges > DEFAULT_MAX_EDGES or len(cited_scans) > DEFAULT_MAX_SCANS,
        })
    order = {"pending": 0, "quarantined": 1, "verified": 2, "invalid": 3}
    items.sort(key=lambda i: (order[i["state"]], -i.get("edges", 0), i["run_id"]))
    return {"summary": summary, "items": items}


# --- recall canaries --------------------------------------------------------

CANARY_EVENTS = frozenset({"birth", "baptism", "marriage", "death", "burial"})
_EXACT_DATE = re.compile(r"^(\d{4})(?:-(\d{2})-(\d{2}))?$")
_YEAR = re.compile(r"\b(1[4-9]\d{2}|20\d{2})\b")
_ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("ß", "ss")).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"([aou])e", r"\1", text)


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]{2,}", _fold(text))


def _volume_match(source: dict[str, Any], volume: str) -> bool:
    blob = " ".join(str(source.get(k) or "") for k in ("title", "reference", "citation", "url"))
    vid = il.canonical_volume_id("", repo=str(source.get("repository") or ""), series=blob)
    wanted = il.canonical_volume_id(volume)
    if ":" not in wanted and vid == wanted:
        return True
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(volume.strip())}(?![A-Za-z0-9])", blob, re.I))


def seed_canaries(
    root: Path,
    *,
    volume: str = "",
    locality: str = "",
    year_start: int,
    year_end: int,
    count: int = 2,
    seed: str = "",
) -> dict[str, Any]:
    """Pick 1 to 3 documented entries the sweep must find. The result is an answer key, not a worker brief."""
    if not (volume.strip() or locality.strip()):
        raise ValueError("Give a volume, a locality or both")
    if not 1 <= count <= 3:
        raise ValueError("count must be between 1 and 3")
    lo, hi = sorted((year_start, year_end))
    root = Path(root).resolve()
    sources = load_sources(root)
    in_volume = {sid for sid, s in sources.items() if _volume_match(s, volume)} if volume.strip() else set()
    pool: dict[tuple[str, str, str], dict[str, Any]] = {}
    for person in load_people(root).values():
        name = re.sub(r"[(\[].*?[)\]]", " ", str(person.get("name") or "")).strip()
        if person.get("living") or len(_words(name)) < 2:
            continue
        for ev in person.get("events") or []:
            date = _EXACT_DATE.match(str(ev.get("date") or ""))
            sid = str(ev.get("source") or "")
            if (not date or not lo <= int(date[1]) <= hi or ev.get("type") not in CANARY_EVENTS
                    or ev.get("status") not in ("verified", "documented") or sid not in sources):
                continue
            if volume.strip() and sid not in in_volume:
                continue
            if locality.strip() and _fold(locality.strip()) not in _fold(str(ev.get("place") or "")):
                continue
            pool.setdefault((sid, date[0], ev["type"]), {
                "person_id": person["id"], "name": name,
                "aliases": [a for a in person.get("aliases") or [] if isinstance(a, str)],
                "event": ev["type"], "date": date[0], "place": ev.get("place"), "source": sid,
            })
    salt = f"{seed}|{volume}|{locality}|{lo}|{hi}"
    ranked = sorted(pool.values(), key=lambda c: hashlib.sha256(
        f"{salt}|{c['person_id']}|{c['date']}|{c['source']}".encode()).hexdigest())
    controls: list[dict[str, Any]] = []
    for cand in ranked:
        if len(controls) == count:
            break
        if cand["person_id"] not in {c["person_id"] for c in controls}:
            controls.append(cand)
    return {
        "schema": "recall-canary/1",
        "audience": "coordinator only: never show this answer key to the worker being tested",
        "scope": {"volume": volume, "locality": locality, "years": [lo, hi]},
        # A locality match may sit in a different register from the one being read.
        "match": "volume" if volume.strip() else "locality",
        "status": "seeded" if controls else "no_known_entries",
        "candidate_count": len(pool),
        "controls": controls,
    }


def _units(extract: Any) -> list[tuple[str, str | None]]:
    """Flatten page cards or a transcript into `(entry text, year in force)` units."""
    if isinstance(extract, str):
        out: list[tuple[str, str | None]] = []
        year: str | None = None
        for line in extract.splitlines():
            if line.strip():
                found = _YEAR.findall(line)
                year = found[-1] if found else year
                out.append((line, year))
        return out
    if isinstance(extract, dict):
        nested = [v for v in extract.values() if isinstance(v, list) and any(isinstance(x, dict) for x in v)]
        if not nested:
            text = " ".join(str(v) for v in _scalars(extract))
            found = _YEAR.findall(text)
            return [(text, found[-1] if found else None)]
        head = " ".join(str(v) for v in _scalars({k: v for k, v in extract.items()
                                                   if not any(v is n for n in nested)}))
        found = _YEAR.findall(head)
        # A page heading that spans several years does not date any one entry.
        page_year = found[0] if len(set(found)) == 1 else None
        return [(t, y or page_year) for block in nested for t, y in _units(block)]
    if isinstance(extract, list):
        return [u for item in extract for u in _units(item)]
    return [(str(extract), None)]


def _scalars(value: Any) -> Iterator[Any]:
    if isinstance(value, dict):
        for v in value.values():
            yield from _scalars(v)
    elif isinstance(value, list):
        for v in value:
            yield from _scalars(v)
    elif value is not None:
        yield value


def _similar(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.8)


def _recovered(control: dict[str, Any], units: list[tuple[str, str | None]]) -> str | None:
    """Return the matching entry: surname, half the forenames and the date must meet in one unit."""
    names = []
    for raw in (control.get("name"), *(control.get("aliases") or [])):
        words = _words(re.sub(r"[(\[].*?[)\]]", " ", str(raw or "")))
        if len(words) >= 2:
            names.append(words)
    date = str(control.get("date") or "")
    for text, year in units:
        iso = _ISO.findall(text)
        years = _YEAR.findall(text) or ([year] if year else [])
        if (iso and len(date) == 10 and date not in iso) or date[:4] not in years:
            continue
        found = _words(text)
        for *given, surname in names:
            hits = sum(any(_similar(g, w) for w in found) for g in given)
            if hits >= math.ceil(len(given) / 2) and any(_similar(surname, w) for w in found):
                return text.strip()[:200]
    return None


def default_recall_threshold(count: int) -> float:
    return 1.0 if count <= 2 else 0.95


def check_canaries(seed: dict[str, Any], extracts: Iterable[Any], *, threshold: float | None = None) -> dict[str, Any]:
    """Score whether page cards or transcripts recovered the seeded entries.

    With no controls the sweep is `uncontrolled` and does not pass.
    """
    controls = seed.get("controls") or []
    limit = default_recall_threshold(len(controls)) if threshold is None else threshold
    if not 0 < limit <= 1:
        raise ValueError("threshold must be above 0 and at most 1")
    units = [u for e in extracts for u in _units(e)]
    results = []
    for control in controls:
        match = _recovered(control, units)
        results.append({"person_id": control.get("person_id"), "date": control.get("date"),
                        "recovered": match is not None, "matched_text": match})
    hits = sum(r["recovered"] for r in results)
    recall = hits / len(controls) if controls else None
    ok = recall is not None and recall >= limit
    return {
        "ok": ok,
        "status": "uncontrolled" if recall is None else "passed" if ok else "failed",
        "recall": recall, "threshold": limit, "recovered": hits, "seeded": len(controls),
        "results": results,
    }


# --- CLI --------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="claim_verifier.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", default=None, help="Archive root (default: auto-detect)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("split", help="Partition a proposal into dependency clusters")
    p.add_argument("contribution", help="Run ID, contribution directory or proposed-delta.json path")
    p.add_argument("--max-scans", type=int, default=DEFAULT_MAX_SCANS)
    p.add_argument("--max-edges", type=int, default=DEFAULT_MAX_EDGES)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Show the plan only (default)")
    mode.add_argument("--emit", action="store_true", help="Write the child contribution directories")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("packet", help="Compile a neutral blind-reading packet")
    p.add_argument("contribution")
    p.add_argument("--out", type=Path, default=None, help=f"Directory for {PACKET_NAME} and {KEY_NAME}")

    p = sub.add_parser("queue", help="List proposals awaiting an independent reading")
    p.add_argument("--limit", type=int, default=15)
    p.add_argument("--json", action="store_true", help="Print the full queue")

    p = sub.add_parser("canary-seed", help="Pick known entries as a blind recall control")
    p.add_argument("--volume", default="")
    p.add_argument("--locality", default="")
    p.add_argument("--years", required=True, help="Range such as 1700-1720")
    p.add_argument("--count", type=int, choices=(1, 2, 3), default=2)
    p.add_argument("--seed", default="")
    p.add_argument("--out", type=Path, default=None)

    p = sub.add_parser("canary-check", help="Score extracted entries against a seed file")
    p.add_argument("--seed-file", type=Path, required=True)
    p.add_argument("--threshold", type=float, default=None)
    p.add_argument("extracts", nargs="+", type=Path, help="Page-card .json/.jsonl or transcript text files")
    return parser


def _read_extract(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return json.loads(text) if path.suffix == ".json" else text


def _dump(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _run(args: argparse.Namespace) -> int:
    if args.cmd == "canary-check":
        result = check_canaries(_load_json(args.seed_file), [_read_extract(p) for p in args.extracts],
                                threshold=args.threshold)
        print(_dump(result))
        return 0 if result["ok"] else 1

    root = resolve_archive_root(args.root)
    if args.cmd == "split":
        plan = split_contribution(root, args.contribution, max_scans=args.max_scans, max_edges=args.max_edges,
                                  emit=args.emit)
        if args.json:
            print(_dump(plan))
            return 0
        print(f"{plan['run_id']}: {len(plan['clusters'])} cluster(s) [{'emit' if args.emit else 'dry run'}]")
        for c in plan["clusters"]:
            flags = "".join(f" {f.upper()}" for f in ("oversized", "exists") if c[f])
            print(f"  {c['cluster_id']}  edges={c['edges']:3d} scans={c['scans']:3d}  {c['locality'][:40]}{flags}")
        if plan["emitted"]:
            print(f"Wrote {len(plan['emitted'])} child contribution(s)")
        if plan["stale_children"]:
            print("Stale children, left in place: " + ", ".join(plan["stale_children"]))
    elif args.cmd == "packet":
        packet, key = build_packet(root, args.contribution)
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            for filename, payload in ((PACKET_NAME, packet), (KEY_NAME, key)):
                (args.out / filename).write_text(_dump(payload) + "\n", encoding="utf-8")
            print(f"Wrote {args.out / PACKET_NAME} and {KEY_NAME}")
        else:
            print(_dump(packet))
    elif args.cmd == "queue":
        queue = build_verification_queue(root)
        if args.json:
            print(_dump(queue))
            return 0
        print("  ".join(f"{k}={v}" for k, v in queue["summary"].items()))
        for i in queue["items"][: max(0, args.limit)]:
            print(f"  [{i['state']:11s}] {i.get('route', '-'):20s} edges={i.get('edges', 0):3d} "
                  f"scans={i.get('scans', 0):3d}  {i['run_id'][:70]}")
            if i["reason"]:
                print(f"      {i['reason'][:140]}")
    elif args.cmd == "canary-seed":
        match = re.fullmatch(r"\s*(\d{4})\s*(?:[-–]\s*(\d{4})\s*)?", args.years)
        if not match:
            raise ValueError("--years must look like 1700-1720")
        seeded = seed_canaries(root, volume=args.volume, locality=args.locality, year_start=int(match[1]),
                               year_end=int(match[2] or match[1]), count=args.count, seed=args.seed)
        if args.out:
            args.out.write_text(_dump(seeded) + "\n", encoding="utf-8")
            print(f"{seeded['status']}: {len(seeded['controls'])} control(s) written to {args.out}")
        else:
            print(_dump(seeded))
        return 0 if seeded["controls"] else 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
