#!/usr/bin/env python3
"""Timestamped per-turn multi-provider token burn telemetry (privacy-safe, stdlib-only).

Reads local session/transcript JSONL logs from supported coding-agent runtimes
(Antigravity/Gemini, Codex, Claude Code), filters strictly to turn events inside
a `[since, until]` UTC window (never summing whole-session lifetime totals), and
reports raw, uncombined token columns (`turns`, `fresh_input`, `cache_read`,
`cache_write`, `output`) grouped by `(provider, model)`.

Privacy guarantee: never reads, prints, or stores prompts, tool payloads, user
identifiers, conversation IDs, or file paths in emitted telemetry reports.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Any, Iterable

DEFAULT_LOG_ROOTS: dict[str, Path] = {
    "gemini": Path.home() / ".gemini" / "antigravity" / "brain",
    "codex": Path.home() / ".codex" / "sessions",
    "claude": Path.home() / ".claude" / "projects",
}


@dataclass
class TurnMetric:
    provider: str
    model: str
    ts_utc: datetime
    fresh_input: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0
    unsplit_total: int = 0


def _parse_iso_utc(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _in_window(ts: datetime | None, since: datetime | None, until: datetime | None) -> bool:
    if ts is None:
        return False
    if since is not None and ts < since:
        return False
    if until is not None and ts > until:
        return False
    return True


def _int_val(val: Any) -> int:
    try:
        iv = int(val)
        return iv if iv > 0 else 0
    except (TypeError, ValueError):
        return 0


def parse_antigravity_transcript(
    path: Path,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[TurnMetric]:
    """Parse per-turn `PLANNER_RESPONSE` token usage from an Antigravity `transcript.jsonl`."""
    out: list[TurnMetric] = []
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or '"PLANNER_RESPONSE"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") != "PLANNER_RESPONSE":
                    continue
                ts = _parse_iso_utc(ev.get("created_at") or ev.get("timestamp"))
                if not _in_window(ts, since, until):
                    continue
                assert ts is not None
                model = str(ev.get("model") or "unknown").strip() or "unknown"
                fresh = _int_val(ev.get("input_tokens"))
                cache_read = _int_val(ev.get("cache_read_tokens"))
                cache_write = _int_val(ev.get("cache_write_tokens"))
                output = _int_val(ev.get("output_tokens"))
                if fresh == 0 and cache_read == 0 and cache_write == 0 and output == 0:
                    continue
                out.append(
                    TurnMetric(
                        provider="gemini",
                        model=model,
                        ts_utc=ts,
                        fresh_input=fresh,
                        cache_read=cache_read,
                        cache_write=cache_write,
                        output=output,
                    )
                )
    except OSError:
        return []
    return out


def parse_codex_session(
    path: Path,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[TurnMetric]:
    """Parse per-turn `token_count` deltas from a Codex rollout JSONL, deduplicating heartbeat repeats."""
    out: list[TurnMetric] = []
    current_model = "unknown"
    last_total_sig: tuple[int, int, int] | None = None
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                if '"turn_context"' not in line and '"token_count"' not in line and '"session_meta"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                etype = ev.get("type")
                raw_payload = ev.get("payload")
                payload = raw_payload if isinstance(raw_payload, dict) else {}
                if etype in ("turn_context", "session_meta"):
                    m = str(payload.get("model") or "").strip()
                    if m:
                        current_model = m
                    continue
                if etype != "event_msg" or payload.get("type") != "token_count":
                    continue
                raw_info = payload.get("info")
                info = raw_info if isinstance(raw_info, dict) else {}
                raw_last = info.get("last_token_usage")
                last_usage = raw_last if isinstance(raw_last, dict) else {}
                raw_total = info.get("total_token_usage")
                total_usage = raw_total if isinstance(raw_total, dict) else {}
                if not last_usage:
                    continue
                # Deduplicate repeated token_count heartbeats that carry identical cumulative totals.
                sig = (
                    _int_val(total_usage.get("input_tokens")),
                    _int_val(total_usage.get("output_tokens")),
                    _int_val(total_usage.get("total_tokens")),
                )
                if sig != (0, 0, 0) and sig == last_total_sig:
                    continue
                last_total_sig = sig

                ts = _parse_iso_utc(ev.get("timestamp"))
                if not _in_window(ts, since, until):
                    continue
                assert ts is not None
                total_in = _int_val(last_usage.get("input_tokens"))
                cached_in = _int_val(last_usage.get("cached_input_tokens"))
                cache_write = _int_val(last_usage.get("cache_write_input_tokens"))
                fresh = max(0, total_in - cached_in - cache_write)
                output = _int_val(last_usage.get("output_tokens"))
                if fresh == 0 and cached_in == 0 and cache_write == 0 and output == 0:
                    continue
                out.append(
                    TurnMetric(
                        provider="codex",
                        model=current_model,
                        ts_utc=ts,
                        fresh_input=fresh,
                        cache_read=cached_in,
                        cache_write=cache_write,
                        output=output,
                    )
                )
    except OSError:
        return []
    return out


def parse_codex_wave_summary(
    path: Path,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    seen_keys: set[tuple[str, str, int]] | None = None,
) -> list[TurnMetric]:
    """Parse completed ephemeral `codex exec` worker usage from `codex-wave-*.json` summaries.

    Ephemeral Codex CLI workers do not write rollout JSONLs to `~/.codex/sessions/`, so their
    reported `unsplit_total_tokens` (or split columns when present) live in wave summary JSONs.
    Never fabricates a split from `unsplit_total_tokens`.
    """
    out: list[TurnMetric] = []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, dict):
        return []
    results = raw.get("results")
    if not isinstance(results, list):
        return []
    for item in results:
        if not isinstance(item, dict):
            continue
        usage = item.get("usage")
        if not isinstance(usage, dict):
            continue
        ts = _parse_iso_utc(item.get("finished_utc") or item.get("started_utc") or raw.get("finished_utc"))
        if not _in_window(ts, since, until):
            continue
        assert ts is not None
        model = str(usage.get("model") or "unknown").strip() or "unknown"
        fresh = _int_val(usage.get("fresh_input_tokens"))
        cache_read = _int_val(usage.get("cache_read_tokens"))
        cache_write = _int_val(usage.get("cache_write_tokens"))
        output = _int_val(usage.get("output_tokens"))
        unsplit = _int_val(usage.get("unsplit_total_tokens"))
        if fresh == 0 and cache_read == 0 and cache_write == 0 and output == 0 and unsplit == 0:
            continue
        dedup_sig = (
            str(usage.get("session_hash") or item.get("id") or ""),
            ts.isoformat(timespec="seconds"),
            unsplit or (fresh + cache_read + cache_write + output),
        )
        if seen_keys is not None:
            if dedup_sig in seen_keys:
                continue
            seen_keys.add(dedup_sig)
        out.append(
            TurnMetric(
                provider="codex",
                model=model,
                ts_utc=ts,
                fresh_input=fresh,
                cache_read=cache_read,
                cache_write=cache_write,
                output=output,
                unsplit_total=0 if (fresh or cache_read or cache_write or output) else unsplit,
            )
        )
    return out


def _default_codex_wave_roots() -> list[Path]:
    roots: list[Path] = [Path("/tmp")]
    timed_logs = Path.cwd() / ".cache" / "timed-runs" / "logs"
    if timed_logs.is_dir():
        roots.append(timed_logs)
    return roots


def parse_claude_session(
    path: Path,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[TurnMetric]:
    """Parse per-message token usage from a Claude Code JSONL, deduplicating streaming updates by message.id."""
    by_msg_id: dict[str, TurnMetric] = {}
    anonymous: list[TurnMetric] = []
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or '"usage"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
                usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
                if not usage:
                    continue
                ts = _parse_iso_utc(ev.get("timestamp"))
                if not _in_window(ts, since, until):
                    continue
                assert ts is not None
                model = str(msg.get("model") or "unknown").strip() or "unknown"
                fresh = _int_val(usage.get("input_tokens"))
                cache_read = _int_val(usage.get("cache_read_input_tokens"))
                cache_write = _int_val(usage.get("cache_creation_input_tokens"))
                output = _int_val(usage.get("output_tokens"))
                if fresh == 0 and cache_read == 0 and cache_write == 0 and output == 0:
                    continue
                metric = TurnMetric(
                    provider="claude",
                    model=model,
                    ts_utc=ts,
                    fresh_input=fresh,
                    cache_read=cache_read,
                    cache_write=cache_write,
                    output=output,
                )
                mid = str(msg.get("id") or ev.get("requestId") or "").strip()
                if mid:
                    prev = by_msg_id.get(mid)
                    if prev is None or metric.output >= prev.output:
                        by_msg_id[mid] = metric
                else:
                    anonymous.append(metric)
    except OSError:
        return []
    return list(by_msg_id.values()) + anonymous


def _iter_recent_files(root: Path, pattern: str, since: datetime | None) -> Iterable[Path]:
    if not root.is_dir():
        return
    since_epoch = since.timestamp() if since is not None else None
    for path in root.glob(pattern):
        if not path.is_file():
            continue
        if since_epoch is not None:
            try:
                if path.stat().st_mtime < since_epoch - 60:
                    continue
            except OSError:
                continue
        yield path


def collect_burn(
    *,
    window_hours: float | None = 5.0,
    since: datetime | None = None,
    until: datetime | None = None,
    providers: Iterable[str] | None = None,
    log_roots: dict[str, Path] | None = None,
    codex_wave_roots: Iterable[Path] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Aggregate timestamped per-turn token usage across providers within `[since, until]`."""
    now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    end_dt = until.astimezone(timezone.utc) if until is not None else now_dt
    if since is not None:
        start_dt = since.astimezone(timezone.utc)
    elif window_hours is not None and window_hours > 0:
        start_dt = end_dt - timedelta(hours=float(window_hours))
    else:
        start_dt = None

    roots = dict(DEFAULT_LOG_ROOTS)
    if log_roots:
        for k, v in log_roots.items():
            roots[k.strip().lower()] = Path(v)

    requested = [p.strip().lower() for p in (providers or ("gemini", "codex", "claude")) if p.strip()]
    if "all" in requested:
        requested = ["gemini", "codex", "claude"]

    metrics: list[TurnMetric] = []
    files_scanned: dict[str, int] = {p: 0 for p in requested}

    for prov in requested:
        rpath = roots.get(prov)
        if prov == "gemini":
            if not rpath or not rpath.is_dir():
                continue
            for fp in _iter_recent_files(rpath, "*/.system_generated/logs/transcript.jsonl", start_dt):
                files_scanned[prov] += 1
                metrics.extend(parse_antigravity_transcript(fp, since=start_dt, until=end_dt))
        elif prov == "codex":
            if rpath and rpath.is_dir():
                for fp in _iter_recent_files(rpath, "**/*.jsonl", start_dt):
                    files_scanned[prov] += 1
                    metrics.extend(parse_codex_session(fp, since=start_dt, until=end_dt))
            wave_dirs = (
                [Path(p) for p in codex_wave_roots]
                if codex_wave_roots is not None
                else (_default_codex_wave_roots() if log_roots is None else [])
            )
            seen_wave_keys: set[tuple[str, str, int]] = set()
            for wdir in wave_dirs:
                if not wdir.is_dir():
                    continue
                pattern = "codex-wave-*.json" if wdir == Path("/tmp") else "**/codex-wave-*.json"
                for fp in _iter_recent_files(wdir, pattern, start_dt):
                    files_scanned[prov] += 1
                    metrics.extend(
                        parse_codex_wave_summary(fp, since=start_dt, until=end_dt, seen_keys=seen_wave_keys)
                    )
        elif prov == "claude":
            if not rpath or not rpath.is_dir():
                continue
            for fp in _iter_recent_files(rpath, "**/*.jsonl", start_dt):
                files_scanned[prov] += 1
                metrics.extend(parse_claude_session(fp, since=start_dt, until=end_dt))

    by_provider_model: dict[tuple[str, str], dict[str, Any]] = {}
    by_provider: dict[str, dict[str, Any]] = {}

    for m in metrics:
        pm_key = (m.provider, m.model)
        row = by_provider_model.setdefault(
            pm_key,
            {
                "provider": m.provider,
                "model": m.model,
                "turns": 0,
                "fresh_input": 0,
                "cache_read": 0,
                "cache_write": 0,
                "output": 0,
                "unsplit_total": 0,
            },
        )
        row["turns"] += 1
        row["fresh_input"] += m.fresh_input
        row["cache_read"] += m.cache_read
        row["cache_write"] += m.cache_write
        row["output"] += m.output
        row["unsplit_total"] += m.unsplit_total

        prow = by_provider.setdefault(
            m.provider,
            {
                "provider": m.provider,
                "turns": 0,
                "fresh_input": 0,
                "cache_read": 0,
                "cache_write": 0,
                "output": 0,
                "unsplit_total": 0,
            },
        )
        prow["turns"] += 1
        prow["fresh_input"] += m.fresh_input
        prow["cache_read"] += m.cache_read
        prow["cache_write"] += m.cache_write
        prow["output"] += m.output
        prow["unsplit_total"] += m.unsplit_total

    rows = sorted(
        by_provider_model.values(),
        key=lambda r: (r["provider"], -(r["fresh_input"] + r["output"] + r["unsplit_total"]), r["model"]),
    )
    provider_totals = sorted(by_provider.values(), key=lambda r: r["provider"])

    return {
        "schema_version": 1,
        "window": {
            "since_utc": start_dt.isoformat(timespec="seconds") if start_dt else None,
            "until_utc": end_dt.isoformat(timespec="seconds"),
            "window_hours": window_hours if since is None else None,
        },
        "files_scanned": files_scanned,
        "provider_totals": provider_totals,
        "by_model": rows,
        "note": "Raw uncombined token columns strictly filtered to turn timestamps inside the window (no fabricated weighting).",
    }


def _fmt_tok(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def format_burn_table(report: dict[str, Any]) -> str:
    win = report["window"]
    since_lbl = win.get("since_utc") or "beginning"
    until_lbl = win.get("until_utc") or "now"
    rows = report.get("by_model") or []
    has_unsplit = any(int(r.get("unsplit_total") or 0) > 0 for r in rows)
    width = 107 if has_unsplit else 94
    header = (
        f"{'Provider':<10} {'Model':<30} {'Turns':>7} {'FreshIn':>10} {'CacheRead':>11} {'CacheWrt':>10} {'Output':>10}"
        + (f" {'UnsplitTot':>12}" if has_unsplit else "")
    )
    lines = [
        f"=== Timestamped Multi-Provider Burn ({since_lbl} -> {until_lbl}) ===",
        header,
        "-" * width,
    ]
    if not rows:
        lines.append("(no turns recorded in window)")
    else:
        for r in rows:
            extra = f" {_fmt_tok(int(r.get('unsplit_total') or 0)):>12}" if has_unsplit else ""
            lines.append(
                f"{r['provider']:<10} {r['model'][:30]:<30} {r['turns']:>7,} "
                f"{_fmt_tok(r['fresh_input']):>10} {_fmt_tok(r['cache_read']):>11} "
                f"{_fmt_tok(r['cache_write']):>10} {_fmt_tok(r['output']):>10}{extra}"
            )
    if report.get("provider_totals"):
        lines.append("-" * width)
        for p in report["provider_totals"]:
            extra = f" {_fmt_tok(int(p.get('unsplit_total') or 0)):>12}" if has_unsplit else ""
            lines.append(
                f"{p['provider']:<10} {'[TOTAL]':<30} {p['turns']:>7,} "
                f"{_fmt_tok(p['fresh_input']):>10} {_fmt_tok(p['cache_read']):>11} "
                f"{_fmt_tok(p['cache_write']):>10} {_fmt_tok(p['output']):>10}{extra}"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Timestamped per-turn multi-provider token burn telemetry (privacy-safe, raw columns)."
    )
    sub = parser.add_subparsers(dest="cmd")

    # Allow invoking either `telemetry_burn.py --window-hours 5` OR `telemetry burn --window-hours 5`
    def _add_burn_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--window-hours", type=float, default=5.0, help="Rolling UTC lookback window in hours (default: 5)")
        p.add_argument("--since", default=None, help="Explicit ISO-8601 UTC start timestamp (overrides --window-hours)")
        p.add_argument("--until", default=None, help="Explicit ISO-8601 UTC end timestamp (default: now)")
        p.add_argument(
            "--provider",
            default="all",
            help="Comma-separated providers: gemini, codex, claude, or all (default: all)",
        )
        p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report")

    _add_burn_args(parser)
    p_burn = sub.add_parser("burn", help="Summarize raw per-turn token burn inside a UTC window")
    _add_burn_args(p_burn)

    args = parser.parse_args(argv)
    since_dt = _parse_iso_utc(args.since) if args.since else None
    until_dt = _parse_iso_utc(args.until) if args.until else None
    if args.since and since_dt is None:
        print(f"Error: invalid --since ISO timestamp: {args.since}", file=sys.stderr)
        return 2
    if args.until and until_dt is None:
        print(f"Error: invalid --until ISO timestamp: {args.until}", file=sys.stderr)
        return 2

    providers = [p.strip() for p in str(args.provider).split(",") if p.strip()]
    rep = collect_burn(
        window_hours=args.window_hours,
        since=since_dt,
        until=until_dt,
        providers=providers,
    )
    if args.as_json:
        print(json.dumps(rep, indent=2))
    else:
        print(format_burn_table(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
