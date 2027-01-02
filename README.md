# genealogy-harness

**An evidence-first AI genealogy research engine and offline Family Ledger site builder.**

Instead of asking a chatbot to guess about your ancestors (and getting hallucinated parents or copied user-tree junk), `genealogy-harness` gives your AI coding agent (**Antigravity, Claude Code, Codex, or Cursor**) real genealogical machinery while keeping **100% of your family data in your own separate private repository**.

## What You Get Out of the Box
- **Epistemic Integrity:** Every fact, event, and parent edge is source-cited, confidence-graded under Epistemic Schema v2 (`verified`, `documented`, `strongly_supported`, `likely`, `candidate`, `disputed` + orthogonal `basis`), and checked by a deterministic DAG/chronology auditor (`genealogy audit`).
- **Zero-Waste Research Memory:** Structured negative-search coverage (`genealogy coverage`), namesake disambiguation ledgers (`genealogy disambiguate`), discriminating-test hypothesis tracking (`genealogy hypotheses`), microfilm landmark maps (`genealogy film-map`), and bounded ancestor dossiers (`genealogy brief`).
- **Atomic Delta Patching & Claims:** Agents never hand-edit giant JSON monoliths—they acquire an integration lock (`genealogy claim`), stage compact deltas validated and applied atomically with automatic ID allocation and rollback safety (`genealogy patch`), and checkpoint scoped work (`genealogy checkpoint`).
- **Respectful Portal Pacing:** Built-in AIMD rate limiting, cooldowns, local subscription config (`genealogy portals configure`), and a **3-mode browser contract** ([docs/browser-setup.md](docs/browser-setup.md)) that works with Antigravity, Claude Code/Codex MCP, or open-archives-only mode—zero credential storage, zero scraping.
- **Offline Owner-Local Family Ledger:** One command (`genealogy build-site && genealogy serve --open`) builds a dark-gallery local HTML/CSS/JS viewer with auto-colored grandparent lineage worlds, search across people/places/sources, spouse/parent/child navigation, and source citations—zero npm, zero backend. Pass `--redact-living` when preparing a shareable edition.

## 5-Minute Quickstart

Requires **Python 3.11+** (zero mandatory third-party packages; runs on macOS, Linux, and Windows).

```bash
# 1. Install into a virtual environment (or use `pipx install git+https://github.com/grod220/genealogy-harness.git`)
git clone https://github.com/grod220/genealogy-harness.git
cd genealogy-harness
python3 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install .               # Contributors / two-repo local dev: pip install -e .

# 2. Scaffold your own separate PRIVATE family archive
#    Option A — Start from a prompt or oral-history notes/transcript:
genealogy init ~/my-family-archive \
  --title "The Vance Ledger" \
  --root-name "Jordan Vance" \
  --notes ~/Desktop/grandma-interview.md

#    Option B — Seed from an existing GEDCOM export (UTF-8 or UTF-16):
genealogy init ~/my-family-archive \
  --title "The Vance Ledger" \
  --gedcom ~/Downloads/tree.ged

# 3. Preview your local Family Ledger website immediately (owner-local on 127.0.0.1)
cd ~/my-family-archive
genealogy serve --open
```

Then open `~/my-family-archive` in **Antigravity, Claude Code, or Codex**—it reads the generated `AGENTS.md` / `CLAUDE.md` automatically. Share what you know about your parents/grandparents (or drop in oral-history notes using [docs/oral-history-intake.md](docs/oral-history-intake.md)), connect your signed-in browser ([docs/browser-setup.md](docs/browser-setup.md)), and launch Wave 1.

## Clean 4-Root Architecture
1. **`ENGINE_ROOT`** — This open-source package (`genealogy-harness`). Personal archives delegate to it without copying engine code.
2. **`ARCHIVE_ROOT`** — Your separate private Git repo (`archive.config.json`, `family/tree.json`, `family/sources.json`, `project/`). Put personal surname equivalence maps and archive settings in `archive.config.json`—never in engine code.
3. **`LOCAL_STATE_ROOT`** — `<ARCHIVE_ROOT>/.ledger/local/` (gitignored): your personal portal subscriptions, browser mode, and machine-local preferences.
4. **`BUILD_OUTPUT_ROOT`** — Generated site files (`site/data*.js`), kept out of Git.

> **Privacy note:** `genealogy build-site` builds an **owner-local** reading view by default (served only on `127.0.0.1`). Before sharing files with relatives or exporting a tree, pass `genealogy build-site --redact-living` or `genealogy export-gedcom --no-living`.

## CLI Overview
- `genealogy init <dir>` — create a new private archive repo (`--gedcom`, `--notes`, `--title`, `--root-name`)
- `genealogy doctor [--drift]` — inspect roots, version compatibility, local portals, and two-repo delegation drift
- `genealogy audit --strict --compact` — DAG, chronology, and epistemic audit
- `genealogy brief --person <id>` — compile a bounded dossier for one ancestor
- `genealogy claim` — manage task ownership and `integration` write lock tokens on `main`
- `genealogy patch <delta.json> --dry-run --auto-ids` — validate/apply structured deltas atomically
- `genealogy check-contrib --occ-plan` — validate staged contributions & compute conflict-free merge plans
- `genealogy coverage` / `disambiguate` / `hypotheses` / `film-map` / `variants` / `blackboard` / `friction`
- `genealogy portals [preflight|configure|budget|start-session|record-usage]` — portal health, local subscriptions, and pacing
- `genealogy subscriptions [status|check|recommend|configure|record-limit]` — AI subscription headroom caps (`90%` default), zero-credit-spillover guard, and cross-provider load balancing
- `genealogy acquire` / `checkpoint` / `antenati` — register verified local archival scans (`verify-artifact` catches truncated PDF/TIFF/ZIP/images & disguised login HTML) & fetch open Italian Antenati IIIF registers
- `genealogy open-archives [lookup|check|list|ia-fulltext|ia-address|us-census-1940|discover]` — discover free primary archives & IIIF/REST endpoints across 30+ countries (plus Dan Munz's syncable 116-country directory), query the CC-BY-4.0 full-count 1940 U.S. Census + NARA T627 S3 scans, and flag WAF/PoW-gated hosts
- `genealogy check-updates [--file PATH|--url URL|--posts N] [--since-last --save-state]` — cross-reference newly added/updated FamilySearch collections against your open tasks, frontier ceilings, and deceased open leaves (with exact collection-ID matching, homonym guards, and date-range filtering)
- `genealogy htr-search <dir> --term "..." [--known canary.csv]` — fuzzy multilingual HTR/OCR search over PAGE/ALTO XML, JSON & TXT with inline-gap matching (`[illegible]`), Latin/Slavic/German folding, and recall-canary testing
- `genealogy scan-tools [audit-frames|spread|crop]` — audit scan sequences for missing/corrupt frames, stitch facing pages side-by-side, and cut provenance-linked crops with marked full-page context
- `genealogy export-gedcom [--format 7.0|5.5.1] --no-living [--baseline old.ged]` — export & semantically diff GEDCOM 7.0 or 5.5.1 with living-person redaction and leak checks
- `genealogy build-site [--redact-living]` & `genealogy serve [--open]` — build and preview your local Family Ledger
- `genealogy pii-check [target] [--history] [--denylist FILE]` — scan directories, git history, `.whl`, and `.tar.gz` artifacts for PII/secrets

## Documentation
- [docs/agent-playbook.md](docs/agent-playbook.md) — Core epistemic & research workflow for AI agents (Light Mode & Case Mode)
- [docs/references/evidence-and-independence.md](docs/references/evidence-and-independence.md) — `independence_group` copy-chain discipline, namesake matrices, and weakest-link path ceilings
- [docs/references/dating-and-age-math.md](docs/references/dating-and-age-math.md) — Julian/Gregorian conversion, pre-1752 dual dating, age-interval math, and Shared cM 4.0 reference
- [evals/README.md](evals/README.md) — Blind A/B behavioral eval suite (`evals/compare.py`) & anti-bloat rule tester (`--try-rule`)
- [docs/browser-setup.md](docs/browser-setup.md) — 3-mode browser contract & concrete Antigravity / Claude Code / Codex MCP setup
- [docs/oral-history-intake.md](docs/oral-history-intake.md) — Recording consent, interview prompts, and turning family stories into cited deltas
- [docs/parallel-scaling.md](docs/parallel-scaling.md) — Optional 4-Plane multi-agent scaling guide
- [SECURITY.md](SECURITY.md) — Privacy model, living-person protections, and vulnerability reporting
- [CONTRIBUTING.md](CONTRIBUTING.md) — Development workflow, testing, and zero-PII contribution rules

## Acknowledgments
- Evidence copy-chain (`independence_group`), multilingual HTR/OCR search heuristics, forensic artifact/GEDCOM baseline checks, historical dating tables, and blind A/B behavioral eval methodology were informed in part by [sliday/genealogy-research](https://github.com/sliday/genealogy-research) (MIT License).
- Global source discovery (`genealogy open-archives discover`) and archival file-title / military-diary research heuristics integrate [Dan Munz's `genealogy-sources-by-country.json`](https://gist.github.com/danmunz/85b7725536aed8730d5b7f25018d78c2) (preserving per-entry repository and contributor attributions).
- Open 1940 U.S. Census discovery (`genealogy open-archives us-census-1940`) queries [Transcription Collective, *US Census: open readings of the handwritten pages*](https://huggingface.co/datasets/trans-co/us-census) (CC BY 4.0) paired with public-domain U.S. National Archives (RG 29, microfilm T627) scans.

## License
MIT — see [LICENSE](LICENSE).
