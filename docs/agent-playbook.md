# Portable Agent Playbook

This playbook works identically across **Antigravity**, **Claude Code**, **Codex**, and **Cursor**.

## 0. Match the Mode to the Request
- **Light Mode** (single lookup, terminology question, transcription, translation, or citation): answer directly and concisely in chat with exact locator, literal text vs. interpretation, and uncertainty. Skip archive initialization, intake menus, and multi-step plans unless requested.
- **Case Mode** (tree building, multi-source investigation, scan sweeps, proof arguments, or exports): follow the full research loop below, checking coverage and staging deltas cleanly.

## 1. Epistemic Integrity (Non-Negotiable)
- **Read originals before promoting claims.** Never treat an index card, secondary compilation, or user-submitted online tree as primary proof.
- **Grade every event and parent link using Epistemic Schema v2 (`status` + `basis` + `independence_group`):**
  - `verified` (`basis: "original_record"`) — >=2 independent documentary chains (`independence_group`, >=1 original) or 1 original + corroborating DNA/records; copies, mirrors, indexes, transcripts, and multiple readings of one scan share one `independence_group` and count once.
  - `documented` (`basis: "original_record"` or `"parish_transcription"`) — direct primary civil, parish, or government record inspected in full, with no material conflict.
  - `strongly_supported` / `likely` (`basis: "indirect_records"` or `"family_memory"`) — strong convergence or oral history / GEDCOM intake pending primary verification.
  - `candidate` (`basis: "secondary_compilation"` or `"provisional_reading"`) — plausible hypothesis or unverified pre-1750 compilation link; kept explicitly qualified.
  - `disputed` — conflicting primary evidence recorded transparently.
- **Separate literal reading from interpretation.** Record exact original-language text and English translation alongside uncertainties. Mark hard-to-read ink inline (`[?word]`, `[A|B]`, `[illegible]`) rather than guessing; `check-contrib` blocks promoting claims to `verified`/`documented` while unresolved uncertainty markers remain. See [evidence-and-independence.md](references/evidence-and-independence.md) and [dating-and-age-math.md](references/dating-and-age-math.md).
- **Never collapse biological, adoptive, guardianship, and legal links.** Always tag non-biological parent edges with `parent_kind: "adoptive"` or `"legal"`; guardianship never establishes biological parentage.
- **Preserve historical calendar dates and age intervals.** Keep pre-1752 Old Style dual years (`1712/13`) and retain age-derived birth intervals instead of collapsing `"aged 30"` into an exact birth year.

## 2. Complete Research Loop (Zero Wasted Effort)
1. Compile a bounded ancestor dossier:
   ```bash
   genealogy brief --person <id>
   ```
2. Check prior coverage, namesake exclusions, and open hypotheses before searching:
   ```bash
   genealogy coverage check --locality "<town>"
   genealogy disambiguate check --name "<surname>"
   genealogy hypotheses check --person <id>
   ```
3. Search one contiguous archival band per session (never one tiny query per session). Log **both positive hits and exhausted negative bands** so future runs never repeat dead work. For unindexed films, calibrate target years (`genealogy film-map find-year`), set an explicit stop-point (`genealogy film-map set-stop`), verify downloaded scans/PDFs (`genealogy acquire verify-artifact`), use facing-page spreads (`genealogy scan-tools spread`) when witnesses sit on the right leaf, and benchmark HTR/OCR search recall (`genealogy htr-search --known`) before trusting zero hits.
4. Stage every update in `research/contributions/<run-id>/proposed-delta.json` (inspect `genealogy patch --schema` for exact field definitions).
5. Dry-run validate, acquire the `integration` claim (required when writing on `main` in a Git archive), apply atomically, release the claim, audit, and rebuild:
   ```bash
   genealogy patch research/contributions/<run-id>/proposed-delta.json --dry-run --auto-ids

   # On a Git archive's `main` branch, claim the integration write lock:
   TOKEN=$(genealogy claim claim integration --owner agent-w1 | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
   genealogy patch research/contributions/<run-id>/proposed-delta.json --auto-ids --token "$TOKEN" --mark-integrated
   genealogy claim release integration --token "$TOKEN"

   genealogy audit --strict --compact
   genealogy build-site
   ```
   *(In `--no-git` archives or isolated feature branches, `--token` is not required.)*

## 3. Respectful Portal Access & 3-Mode Browser Contract
See [browser-setup.md](browser-setup.md) for configuring Antigravity, Playwright/Chrome DevTools MCP, or open-archive + human-in-the-loop workflows. Never replay cookies, scrape private APIs, or bypass CAPTCHAs/WAFs.

## 4. AI Subscription Headroom & Provider Load Balancing
Never burn an AI subscription window to `0%` remaining or spill into paid overage credits during autonomous waves. Before launching multi-worker runs, run `genealogy subscriptions recommend` (hard cap `90%` preserving `>= 10%` interactive reserve, soft-throttle at `80%`, zero paid credit spillover) and shift Plane 2 focus to whichever healthy provider has the most headroom (e.g., moving focus to Gemini when Codex is full/throttled). See [parallel-scaling.md](parallel-scaling.md).

## 5. Optional: Shared Open Records

[OpenAncestry](https://openancestry.org) is an open database of historical record readings, so different families don't have to read the same pages again.

- **Search** needs no account: `https://openancestry.org/api/search?name=<name>&place=<place>` ([API and MCP](https://openancestry.org/api.md)). It sends the name and place to the site, so never search for living people. It is new and small, so a miss proves nothing. Treat results as leads and open the cited scan.
- **Publish** after the archive owner says yes once, then at the end of every wave. Never publish living people, family recollections, private files, or Ancestry or FamilySearch content. Full rules are in the archive's `AGENTS.md`; format: <https://openancestry.org/agent.md>.
