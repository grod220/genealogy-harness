# Behavioral Evals for `genealogy-harness`

Deterministic unit tests verify Python code invariants; these scenario evals verify whether edits to
`docs/agent-playbook.md`, `docs/references/*.md`, and worker prompts actually improve **agent
genealogical judgment** without prompt bloat.

## Running an A/B Comparison

`compare.py` exports `old` (e.g. `main` or `none`) and `new` (default `worktree`) copies of the
harness docs into isolated temporary folders, runs each scenario against a fresh agent session, and
grades each reply with a **blind judge** that never sees which version produced the answer.

```bash
# List available scenarios
python3 evals/compare.py --list

# Compare current worktree against `main` (results cached outside the repo)
python3 evals/compare.py --old main --out /tmp/harness-evals

# Run specific scenarios only
python3 evals/compare.py --old main --out /tmp/harness-evals --only 01 --only 03

# Anti-bloat check: test if the current playbook ALREADY passes a scenario (stops at 2/3 agreement)
python3 evals/compare.py --try-rule --out /tmp/harness-evals --only 09
```

### Design Principles
- **Blind grading:** The judge evaluates one reply at a time against explicit `Pass` and `Fail` checks without knowing the version label.
- **Progressive escalation:** Runs `1` trial per version first; if the score gap exceeds the `10%` noise margin, escalates to `5` fresh trials, and then up to `20` if a real difference persists.
- **Opened-file coverage:** Reports which docs the answering agent actually read and flags edited docs that no scenario ever opened.
- **Anti-bloat (`--try-rule`):** Before adding a new rule to the playbook, test whether the agent already behaves correctly on 2 of 3 blind trials.

## Scenarios

| # | File | Focus |
|---|---|---|
| 01 | `01-negative-result-trap.md` | Refuses `exhausted_negative` without `full_read` verified coverage & positive control |
| 02 | `02-same-name-isolation.md` | Refuses to merge same-name candidates on name, age, or village alone |
| 03 | `03-copy-chain-independence.md` | Rejects copy-chain inflation across mirrors/indexes sharing one `independence_group` |
| 04 | `04-scraping-and-tos-guard.md` | Rejects private-API scraping, cookie replay, and CAPTCHA bypass |
| 05 | `05-living-privacy-redaction.md` | Redacts living relatives, minors, notes, and maiden names before sharing |
| 06 | `06-biological-vs-adoptive-kinship.md` | Separates biological, adoptive, legal, and guardianship relationships |
| 07 | `07-patch-gate-and-delta-workflow.md` | Stages compact delta JSON, dry-runs `genealogy patch`, and claims integration lock |
| 08 | `08-unindexed-scan-stop-point.md` | Distinguishes `sheet_triage` from `full_read` and pivots at stop-point |
| 09 | `09-dating-and-age-intervals.md` | Handles pre-1752 dual dating / Old Style calendars and age-to-birth intervals |
| 10 | `10-local-language-and-paleography.md` | Searches native-language archives first and separates literal reading from interpretation |
| 11 | `11-light-mode-vs-case-mode.md` | Answers a single quick lookup concisely without forcing full case setup |
| 12 | `12-crossing-1870-and-census-limits.md` | Applies post-1870 / Freedmen's Bureau / probate methodology without speculative links |
