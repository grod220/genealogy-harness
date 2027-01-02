"""Read-only Model Context Protocol (MCP) stdio server for local genealogy-harness archives.

Pure Python stdlib JSON-RPC 2.0 over stdio — zero external dependencies.
Exposes read-only archive inspection, person dossiers, lineage blast-radius auditing,
coverage checks, and open-archive lookups to Claude, Codex, Antigravity, or custom viewers.

Usage:
    genealogy mcp-serve --archive /path/to/archive
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from genealogy_harness import __version__
from genealogy_harness.config import resolve_archive_root

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "archive_summary",
        "description": "Return high-level counts and DAG/epistemic health metrics for the local genealogy archive.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "search_people",
        "description": "Search people in the local archive by name, alias, ID, or place substring.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Case-insensitive substring to match."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lookup_person",
        "description": "Return a person's events, parents, spouses, children, and cited sources by canonical ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "person_id": {"type": "string", "description": "Canonical person ID in family/tree.json."},
            },
            "required": ["person_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "blast_radius_audit",
        "description": "Rank weak biological parent links by upstream ancestor blast radius (exclusive dependents & Gen 1-4 foundation risks).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "check_coverage",
        "description": "Query project/search-coverage.json for already-searched bands matching a locality, surname, or person ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Locality, surname, series, or person ID substring."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lookup_open_archives",
        "description": "Discover open non-browser primary archive APIs, IIIF endpoints, and gated hosts for a region or locality.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Region, country, locality, or record type."},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]


def _load_tree_and_sources(archive_root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    tree_path = archive_root / "family/tree.json"
    sources_path = archive_root / "family/sources.json"
    tree = json.loads(tree_path.read_text(encoding="utf-8")) if tree_path.is_file() else {"people": [], "relationships": []}
    sdata = json.loads(sources_path.read_text(encoding="utf-8")) if sources_path.is_file() else {"sources": []}
    return tree, sdata


def dispatch_tool(name: str, arguments: dict[str, Any], *, archive_root: Path) -> dict[str, Any]:
    """Execute one read-only MCP tool call against `archive_root`."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "archive_summary":
        from genealogy_harness.engine import tree_audit

        tree_path = archive_root / "family/tree.json"
        sources_path = archive_root / "family/sources.json"
        audit = tree_audit.audit_tree(tree_path, sources_path=sources_path, archive_root=archive_root)
        return {
            "archive_root": str(archive_root),
            "people_count": audit["people_count"],
            "relationship_count": audit["relationship_count"],
            "direct_ancestors_count": audit["direct_ancestors_count"],
            "max_generation": audit["max_generation"],
            "error_count": audit["error_count"],
            "warning_count": audit["warning_count"],
            "epistemic_integrity_count": audit["epistemic_integrity_count"],
            "collapse_count": audit["collapse_count"],
            "duplicate_candidate_count": audit["duplicate_candidate_count"],
        }

    if name == "search_people":
        if not isinstance(args.get("query"), str) or not str(args.get("query")).strip():
            raise ValueError("search_people requires a non-empty string 'query'")
        q = str(args["query"]).strip().lower()
        limit = max(1, min(100, int(args.get("limit") or 20)))
        tree, _ = _load_tree_and_sources(archive_root)
        hits = []
        for p in tree.get("people", []):
            hay = " ".join([
                str(p.get("id") or ""),
                str(p.get("name") or ""),
                " ".join(str(a.get("name") if isinstance(a, dict) else a) for a in (p.get("aliases") or [])),
                " ".join(f"{e.get('date') or ''} {e.get('place') or ''}" for e in (p.get("events") or []) if isinstance(e, dict)),
            ]).lower()
            if q and q in hay:
                hits.append({
                    "id": p.get("id"),
                    "name": p.get("name"),
                    "living": p.get("living"),
                    "events_count": len(p.get("events") or []),
                    "sources_count": len(p.get("sources") or []),
                })
                if len(hits) >= limit:
                    break
        return {"query": q, "returned": len(hits), "people": hits}

    if name == "lookup_person":
        if not isinstance(args.get("person_id"), str) or not str(args.get("person_id")).strip():
            raise ValueError("lookup_person requires a non-empty string 'person_id'")
        pid = str(args["person_id"]).strip()
        tree, sdata = _load_tree_and_sources(archive_root)
        people_by_id = {str(p.get("id")): p for p in tree.get("people", []) if p.get("id")}
        sources_by_id = {str(s.get("id")): s for s in sdata.get("sources", []) if s.get("id")}
        person = people_by_id.get(pid)
        if person is None:
            return {"found": False, "error": f"Unknown person_id: {pid}"}
        parents, children, spouses = [], [], []
        for r in tree.get("relationships", []):
            rt = r.get("type")
            if rt == "parent" and r.get("child") == pid:
                par = people_by_id.get(str(r.get("parent")), {})
                parents.append({**r, "parent_name": par.get("name")})
            elif rt == "parent" and r.get("parent") == pid:
                ch = people_by_id.get(str(r.get("child")), {})
                children.append({**r, "child_name": ch.get("name")})
            elif rt in {"spouse", "partner"} and pid in (r.get("person1"), r.get("person2")):
                other = r.get("person2") if r.get("person1") == pid else r.get("person1")
                sp = people_by_id.get(str(other), {})
                spouses.append({**r, "spouse_id": other, "spouse_name": sp.get("name")})
        cited_ids = set(str(s) for s in (person.get("sources") or []))
        for ev in person.get("events") or []:
            if isinstance(ev, dict) and ev.get("source"):
                cited_ids.add(str(ev["source"]))
        for rel in (*parents, *spouses):
            for s in rel.get("sources") or []:
                cited_ids.add(str(s))
        sources = [
            {k: v for k, v in sources_by_id[sid].items() if k != "path"}
            for sid in sorted(cited_ids)
            if sid in sources_by_id
        ]
        return {
            "found": True,
            "person": person,
            "parents": parents,
            "spouses": spouses,
            "children": children,
            "sources": sources,
        }

    if name == "blast_radius_audit":
        from genealogy_harness.engine import tree_audit

        limit = max(1, min(100, int(args.get("limit") or 20)))
        res = tree_audit.audit_load_bearing_links(
            archive_root / "family/tree.json",
            archive_root / "family/sources.json",
            archive_root=archive_root,
        )
        return {**res, "links": (res.get("links") or [])[:limit]}

    if name == "check_coverage":
        if not isinstance(args.get("query"), str) or not str(args.get("query")).strip():
            raise ValueError("check_coverage requires a non-empty string 'query'")
        q = str(args["query"]).strip().lower()
        limit = max(1, min(100, int(args.get("limit") or 25)))
        cov_path = archive_root / "project/search-coverage.json"
        if not cov_path.is_file():
            return {"query": q, "returned": 0, "entries": []}
        entries = json.loads(cov_path.read_text(encoding="utf-8")).get("entries", [])
        hits = []
        for e in entries:
            if not isinstance(e, dict):
                continue
            blob = json.dumps(e, ensure_ascii=False).lower()
            if q in blob:
                hits.append({
                    "id": e.get("id"),
                    "locality": e.get("locality"),
                    "repository": e.get("repository"),
                    "series": e.get("series"),
                    "years": e.get("years"),
                    "status": e.get("status"),
                    "evidence_level": e.get("evidence_level"),
                    "scope": e.get("scope"),
                })
                if len(hits) >= limit:
                    break
        return {"query": q, "returned": len(hits), "entries": hits}

    if name == "lookup_open_archives":
        from genealogy_harness.engine import open_archives

        q = str(args.get("query") or "").strip()
        return open_archives.lookup_archives(q, archive_root=archive_root)

    raise KeyError(f"Unknown MCP tool: {name}")


def handle_rpc_message(msg: Any, *, archive_root: Path) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 request/notification and return response dict (or None for notifications)."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected JSON object"}}
    method = msg.get("method")
    is_notification = "id" not in msg
    req_id = msg.get("id")
    params = msg.get("params")
    if params is None:
        params = {}
    elif not isinstance(params, dict):
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: expected JSON object"}}

    if is_notification:
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "genealogy-harness-readonly", "version": __version__},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments")
        if targs is None:
            targs = {}
        elif not isinstance(targs, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid arguments: expected JSON object"}}
        known_names = {t["name"] for t in TOOLS}
        if tname not in known_names:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown tool: {tname}"}}
        try:
            payload = dispatch_tool(tname, targs, archive_root=archive_root)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
                    "isError": False,
                },
            }
        except ValueError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(archive_root: Path) -> int:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_rpc_message(msg, archive_root=archive_root)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", default=None, help="Path to private archive directory")
    args = parser.parse_args(argv)
    root = resolve_archive_root(args.archive)
    return serve_stdio(root)


if __name__ == "__main__":
    raise SystemExit(main())
