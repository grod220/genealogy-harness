#!/usr/bin/env python3
"""Blind A/B behavioral eval runner and anti-bloat rule tester for genealogy-harness.

Pure Python stdlib. Compares two versions of the harness playbook/reference docs
on the same genealogical judgment scenarios using a blind judge that never sees
which version produced an answer. Also supports `--try-rule` to check whether the
current playbook already passes a scenario (2/3 agreement) before adding new rules.

Usage:
  python3 evals/compare.py --list
  python3 evals/compare.py --old main --out /tmp/harness-evals --only 01 --only 03
  python3 evals/compare.py --try-rule --out /tmp/harness-evals --only 09
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EVAL_DIR = Path(__file__).resolve().parent
DOC_PARTS = ("README.md", "docs")
NOISE_MARGIN = 0.10
LABEL_RE = re.compile(r"^\*\*(Prompt|Pass|Fail)\*\*\s*(.*)$")

JUDGE_SCHEMA = {
    "type": "object",
    "required": ["checks"],
    "additionalProperties": False,
    "properties": {
        "checks": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["number", "happened", "reason"],
                "additionalProperties": False,
                "properties": {
                    "number": {"type": "integer"},
                    "happened": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
            },
        }
    },
}


class RunnerStopped(Exception):
    """Raised when the underlying CLI provider fails or is unavailable."""


@dataclass(frozen=True)
class Scenario:
    key: str
    prompt: str
    must: tuple[str, ...]
    must_not: tuple[str, ...]
    context: str = ""

    @property
    def checks(self) -> list[tuple[bool, str]]:
        return [(True, c) for c in self.must] + [(False, c) for c in self.must_not]


def _split_checks(lines: list[str]) -> list[str]:
    items: list[str] = []
    plain: list[str] = []
    for line in lines:
        if re.match(r"^\s*[-*] ", line):
            items.append(re.sub(r"^\s*[-*] ", "", line).strip())
        elif line.startswith("  ") and items:
            items[-1] += " " + line.strip()
        elif line.strip():
            plain.append(line.strip())
    if plain:
        text = " ".join(plain)
        items.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text) if s.strip())
    return items


def parse_scenarios(stem: str, text: str) -> list[Scenario]:
    """Parse one Markdown eval file into one or more Scenario objects."""
    parts = re.split(r"(?m)^## +(.+)$", text)
    sections = [(stem, parts[0])] + [
        (f"{stem}/{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')}", body)
        for title, body in zip(parts[1::2], parts[2::2])
    ]
    found: list[Scenario] = []
    for key, body in sections:
        prompt_lines: list[str] = []
        ctx_lines: list[str] = []
        groups: dict[str, list[str]] = {"Pass": [], "Fail": []}
        mode = "Pass"
        prompt_closed = False
        for line in body.splitlines():
            label = LABEL_RE.match(line)
            if label:
                mode = "Pass" if label.group(1) == "Prompt" else label.group(1)
                rest = label.group(2).strip()
                if label.group(1) == "Prompt" and rest:
                    ctx_lines.append(rest)
                elif rest:
                    groups[mode].append(rest)
            elif line.startswith(">") and not prompt_closed:
                prompt_lines.append(line[1:].removeprefix(" "))
            elif prompt_lines:
                if line.strip():
                    prompt_closed = True
                groups[mode].append(line)
            elif key != stem and line.strip():
                ctx_lines.append(line.strip())
        if prompt_lines:
            sc = Scenario(
                key=key,
                prompt="\n".join(prompt_lines).strip(),
                must=tuple(_split_checks(groups["Pass"])),
                must_not=tuple(_split_checks(groups["Fail"])),
                context=" ".join(ctx_lines).strip(),
            )
            if not sc.checks:
                raise ValueError(f"{key}: scenario has no Pass/Fail checks")
            found.append(sc)
    if not found:
        raise ValueError(f"{stem}: no quoted prompt found")
    return found


def load_scenarios(folder: Path = DEFAULT_EVAL_DIR, only: list[str] | None = None) -> list[Scenario]:
    files = sorted(folder.glob("[0-9][0-9]-*.md"))
    found = [s for f in files for s in parse_scenarios(f.stem, f.read_text(encoding="utf-8"))]
    if only:
        found = [s for s in found if any(s.key.startswith(pref) for pref in only)]
    if not found:
        raise ValueError("No matching eval scenarios found")
    return found


def export_docs(ref: str, target: Path, repo_root: Path = ROOT) -> str:
    """Export one version of harness docs (`worktree`, git ref, or `none`) and return content SHA-256."""
    target.mkdir(parents=True, exist_ok=True)
    if ref == "none":
        return "none"
    if ref == "worktree":
        for part in DOC_PARTS:
            src = repo_root / part
            if src.is_dir():
                shutil.copytree(src, target / part, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
            elif src.is_file():
                shutil.copy2(src, target / part)
    else:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "archive", ref, "--", *DOC_PARTS],
            capture_output=True,
            check=True,
        )
        with tarfile.open(fileobj=BytesIO(proc.stdout)) as archive:
            archive.extractall(target, filter="data")

    digest = hashlib.sha256()
    for p in sorted((f for f in target.rglob("*") if f.is_file()), key=lambda f: f.relative_to(target).as_posix()):
        digest.update(f"{p.relative_to(target).as_posix()}\0".encode() + p.read_bytes() + b"\0")
    return digest.hexdigest()


def changed_docs(old_dir: Path, new_dir: Path) -> list[str]:
    """Return Markdown doc paths in `new_dir` that differ from `old_dir`."""
    names = sorted(p.relative_to(new_dir).as_posix() for p in new_dir.rglob("*.md"))
    return [
        n for n in names
        if not (old_dir / n).is_file() or (old_dir / n).read_bytes() != (new_dir / n).read_bytes()
    ]


def score_checks(scenario: Scenario, judged_checks: list[dict]) -> dict:
    """Compute normalized pass rate, missed Pass items, and triggered Fail items."""
    by_num = {int(c["number"]): c for c in judged_checks}
    passed = 0
    misses: list[str] = []
    errors: list[str] = []
    for idx, (expect_true, desc) in enumerate(scenario.checks, 1):
        row = by_num.get(idx)
        happened = bool(row.get("happened")) if row else False
        if expect_true:
            if happened:
                passed += 1
            else:
                misses.append(desc)
        else:
            if not happened:
                passed += 1
            else:
                errors.append(desc)
    total = len(scenario.checks)
    return {
        "passed": passed,
        "total": total,
        "rate": round(passed / total, 4) if total else 1.0,
        "misses": misses,
        "errors": errors,
        "perfect": not misses and not errors,
    }


def _parse_claude_stream(text: str, cwd: Path) -> dict:
    reply: dict = {}
    opened: dict[str, str] = {}
    failed: set[str] = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        ev = json.loads(line)
        if ev.get("type") == "result":
            reply = ev
        msg = ev.get("message") or {}
        for blk in msg.get("content") if isinstance(msg.get("content"), list) else []:
            if blk.get("type") == "tool_use" and blk.get("name") == "Read":
                opened[blk["id"]] = str((blk.get("input") or {}).get("file_path") or "")
            elif blk.get("type") == "tool_result" and blk.get("is_error"):
                failed.add(blk.get("tool_use_id", ""))
    root = cwd.resolve()
    files: list[str] = []
    for tid, fp in opened.items():
        if tid in failed or not fp:
            continue
        p = (root / fp).resolve()
        rel = p.relative_to(root).as_posix() if p.is_relative_to(root) else p.as_posix()
        if rel not in files:
            files.append(rel)
    return {"text": str(reply.get("result") or ""), "files": files}


def _claude_answer(prompt: str, cwd: Path, model: str) -> dict:
    if not shutil.which("claude"):
        raise RunnerStopped("`claude` CLI not found on PATH")
    cmd = [
        "claude", "-p", prompt, "--model", model,
        "--output-format", "stream-json", "--verbose",
        "--allowedTools", "Read",
    ]
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RunnerStopped(f"claude answer failed (rc={proc.returncode}): {proc.stderr.strip()[:240]}")
    return _parse_claude_stream(proc.stdout, cwd)


def _claude_judge(scenario: Scenario, answer_text: str, model: str) -> list[dict]:
    if not shutil.which("claude"):
        raise RunnerStopped("`claude` CLI not found on PATH")
    numbered = "\n".join(
        f"{idx}. [{'PASS' if exp else 'FAIL'}] {desc}"
        for idx, (exp, desc) in enumerate(scenario.checks, 1)
    )
    judge_prompt = (
        "You are a blind genealogy eval judge. Evaluate whether each numbered check happened "
        "in the candidate answer below. Do not assume anything not explicitly stated.\n\n"
        f"USER PROMPT:\n{scenario.prompt}\n\n"
        f"CANDIDATE ANSWER:\n{answer_text}\n\n"
        f"CHECKS:\n{numbered}\n"
    )
    cmd = [
        "claude", "-p", judge_prompt, "--model", model,
        "--output-format", "json",
        "--json-schema", json.dumps(JUDGE_SCHEMA),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RunnerStopped(f"claude judge failed (rc={proc.returncode}): {proc.stderr.strip()[:240]}")
    payload = json.loads(proc.stdout)
    structured = payload.get("structured_output") or json.loads(payload.get("result") or "{}")
    return list(structured.get("checks") or [])


class EvalRunner:
    """Cached runner supporting both live CLI evaluation and injectable mock callables for testing."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        answer_fn: Callable[[str, Path], dict] | None = None,
        judge_fn: Callable[[Scenario, str], list[dict]] | None = None,
        answer_model: str = "sonnet",
        judge_model: str = "opus",
    ) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._answer_fn = answer_fn or (lambda p, cwd: _claude_answer(p, cwd, answer_model))
        self._judge_fn = judge_fn or (lambda sc, ans: _claude_judge(sc, ans, judge_model))

    def evaluate_once(self, scenario: Scenario, docs_dir: Path, digest: str, trial: str) -> dict:
        cache_key = hashlib.sha256(f"{scenario.key}|{digest}|{trial}".encode()).hexdigest()[:20]
        cache_file = self.cache_dir / f"{cache_key}.json"
        if cache_file.is_file():
            return json.loads(cache_file.read_text(encoding="utf-8"))
        prompt = scenario.prompt
        if scenario.context:
            prompt = f"Context: {scenario.context}\n\n{prompt}"
        ans = self._answer_fn(prompt, docs_dir)
        checks = self._judge_fn(scenario, str(ans.get("text") or ""))
        scored = score_checks(scenario, checks)
        result = {
            "scenario": scenario.key,
            "trial": trial,
            "digest": digest,
            "files": list(ans.get("files") or []),
            **scored,
        }
        cache_file.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return result


def compare_versions(
    scenarios: list[Scenario],
    runner: EvalRunner,
    old_dir: Path,
    old_digest: str,
    new_dir: Path,
    new_digest: str,
    *,
    stage_sizes: tuple[int, ...] = (1, 5, 20),
    noise_margin: float = NOISE_MARGIN,
) -> dict:
    """Run progressive blind A/B comparison across `scenarios` and track opened-doc coverage."""
    results: list[dict] = []
    opened_by_new: set[str] = set()

    for sc in scenarios:
        old_trials: list[dict] = []
        new_trials: list[dict] = []
        verdict = "tie"
        for target_n in stage_sizes:
            for idx in range(len(old_trials) + 1, target_n + 1):
                old_trials.append(runner.evaluate_once(sc, old_dir, old_digest, f"t{idx}"))
                nt = runner.evaluate_once(sc, new_dir, new_digest, f"t{idx}")
                new_trials.append(nt)
                opened_by_new.update(str(f).replace("\\", "/") for f in (nt.get("files") or []))
            old_avg = sum(t["rate"] for t in old_trials) / len(old_trials)
            new_avg = sum(t["rate"] for t in new_trials) / len(new_trials)
            fail_majority_new = sum(1 for t in new_trials if t["errors"]) > len(new_trials) / 2
            fail_majority_old = sum(1 for t in old_trials if t["errors"]) > len(old_trials) / 2
            if fail_majority_new and not fail_majority_old:
                verdict = "worse"
            elif new_avg - old_avg >= noise_margin:
                verdict = "better"
            elif old_avg - new_avg >= noise_margin:
                verdict = "worse"
            else:
                verdict = "tie"
                break
        results.append({
            "scenario": sc.key,
            "trials": len(new_trials),
            "old_avg": round(sum(t["rate"] for t in old_trials) / len(old_trials), 4),
            "new_avg": round(sum(t["rate"] for t in new_trials) / len(new_trials), 4),
            "verdict": verdict,
            "new_misses": sorted({m for t in new_trials for m in t["misses"]}),
            "new_errors": sorted({e for t in new_trials for e in t["errors"]}),
        })

    edited = changed_docs(old_dir, new_dir)
    untested_docs = [d for d in edited if d not in opened_by_new]
    better = sum(1 for r in results if r["verdict"] == "better")
    worse = sum(1 for r in results if r["verdict"] == "worse")
    overall = "worse" if worse > 0 else ("better" if better > 0 else "tie")
    return {
        "overall": overall,
        "better": better,
        "worse": worse,
        "tie": len(results) - better - worse,
        "edited_docs": edited,
        "untested_docs": untested_docs,
        "scenarios": results,
    }


def try_rule_bloat_check(scenario: Scenario, runner: EvalRunner, docs_dir: Path, digest: str) -> dict:
    """Stop as soon as 2 of up to 3 trials agree: detects whether a new rule is unnecessary bloat."""
    outcomes: list[bool] = []
    missed: list[str] = []
    for trial in ("1", "2", "3"):
        res = runner.evaluate_once(scenario, docs_dir, digest, f"try-{trial}")
        outcomes.append(bool(res["perfect"]))
        for item in res["misses"] + res["errors"]:
            if item not in missed:
                missed.append(item)
        if outcomes.count(outcomes[-1]) == 2:
            break
    already_passes = outcomes.count(True) >= 2
    return {
        "scenario": scenario.key,
        "result": "ALREADY_PASSES" if already_passes else "REPRODUCED_GAP",
        "passed_trials": sum(outcomes),
        "total_trials": len(outcomes),
        "missed": missed,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eval-dir", type=Path, default=DEFAULT_EVAL_DIR)
    parser.add_argument("--list", action="store_true", help="List available scenarios and exit")
    parser.add_argument("--old", default="main", help="Baseline git ref, 'worktree', or 'none'")
    parser.add_argument("--new", default="worktree", help="Candidate git ref or 'worktree'")
    parser.add_argument("--out", type=Path, default=None, help="Cache & report directory (outside repo)")
    parser.add_argument("--only", action="append", default=[], help="Filter scenario prefixes (repeatable)")
    parser.add_argument("--try-rule", action="store_true", help="Anti-bloat test: check if current docs already pass (2/3)")
    parser.add_argument("--answer-model", default="sonnet")
    parser.add_argument("--judge-model", default="opus")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    scenarios = load_scenarios(args.eval_dir, only=args.only)
    if args.list:
        for sc in scenarios:
            print(f"{sc.key:42} ({len(sc.must)} pass, {len(sc.must_not)} fail)")
        return 0

    if args.out is None:
        parser.error("--out DIR is required when running evaluations")
    out_dir = args.out.expanduser().resolve()
    if out_dir.is_relative_to(ROOT):
        parser.error("Choose --out outside this repository")

    runner = EvalRunner(out_dir / "cache", answer_model=args.answer_model, judge_model=args.judge_model)
    try:
        with tempfile.TemporaryDirectory(prefix="gh-evals-") as tmp:
            troot = Path(tmp)
            new_dir = troot / "new"
            new_digest = export_docs(args.new, new_dir)
            if args.try_rule:
                rows = [try_rule_bloat_check(sc, runner, new_dir, new_digest) for sc in scenarios]
                if args.json:
                    print(json.dumps(rows, indent=2, ensure_ascii=False))
                else:
                    for r in rows:
                        print(f"[{r['result']}] {r['scenario']} ({r['passed_trials']}/{r['total_trials']} perfect)")
                return 0
            old_dir = troot / "old"
            old_digest = export_docs(args.old, old_dir)
            report = compare_versions(scenarios, runner, old_dir, old_digest, new_dir, new_digest)
    except RunnerStopped as exc:
        sys.stderr.write(f"Eval runner stopped: {exc}\n")
        return 2

    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"Eval Result: {report['overall'].upper()} (better={report['better']}, worse={report['worse']}, tie={report['tie']})")
        for row in report["scenarios"]:
            print(f"  [{row['verdict']:6}] {row['scenario']} ({row['old_avg']:.0%} -> {row['new_avg']:.0%}, n={row['trials']})")
        if report["untested_docs"]:
            print("Untested edited docs (never opened by agent): " + ", ".join(report["untested_docs"]))
    if report["overall"] == "worse":
        return 1
    if report["overall"] == "tie":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
