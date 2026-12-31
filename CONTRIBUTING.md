# Contributing to genealogy-harness

Contributions that make evidence-first genealogy research more reliable, cross-platform, and respectful of archive ecosystems are very welcome.

## Development Setup

```bash
git clone https://github.com/grod220/genealogy-harness.git
cd genealogy-harness
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m unittest discover -s tests -v
```

## Non-Negotiable Contribution Rules
1. **Zero Real PII:** Never include real living people's names, private family surnames, personal file paths (`/Users/...`, `/home/...`, `C:\Users\...`), personal email addresses, archive session cookies, or API tokens in code, comments, tests, or fixtures. Use clearly synthetic names (like the `vance_morales` test fixture).
2. **Pass the PII Gate Before Pushing:**
   ```bash
   genealogy pii-check .
   genealogy pii-check . --staged
   ```
   If you also maintain a private archive locally, generate a denylist outside this repo and scan against it before every push. CI cannot run this check because it never sees your denylist. The export covers names of living and deceased people, person IDs and record numbers, so regenerate it as your archive grows:
   ```bash
   genealogy pii-check ~/my-family-archive --export-denylist ~/.config/genealogy-harness/private-denylist.txt
   genealogy pii-check . --denylist ~/.config/genealogy-harness/private-denylist.txt
   genealogy pii-check . --history --denylist ~/.config/genealogy-harness/private-denylist.txt
   ```
3. **Cross-Platform Portability:** Keep mandatory dependencies at zero (Python 3.11+ stdlib). Use `genealogy_harness.filelock` instead of importing `fcntl` directly so Windows, macOS, and Linux all stay green.
4. **Epistemic & Access Ethics:** Never add cookie-replay, private API scraping, or CAPTCHA/WAF bypass features.
5. **Tests Required:** Every bug fix or CLI addition should include a deterministic unit or E2E test under `tests/`.

## Local checks and CI

On a Mac, install GitHub CLI, jq, uv and Python 3.13. Append the following line **after** the existing privacy checks in the executable Git pre-push hook. Preserve the hook's input stream for this step.

```bash
bash scripts/pre-push-checks.sh
```

The hook tests each outgoing branch commit in a temporary environment with a fresh package install. A failed test stops the push. To push a reviewed commit from main and wait for its exact CI result, use this command.

```bash
git push origin main && scripts/check-ci.sh main
```

Every push and pull request runs Linux on Python 3.11 and 3.13. The 3.13 Linux job also checks the imaging extra and scans the source, Git history, wheel and source distribution for private data and secrets. Both jobs must pass. Inspect failed steps before retrying. Retry a hosted runner outage once and report any remaining failure.

## Release checks

Monday's scheduled run adds Windows on both Python versions and macOS on Python 3.13. A scheduled failure needs investigation but does not block ordinary development.

Before creating a release tag, push the candidate and run the full workflow on its branch. For main, use these commands.

```bash
gh workflow run ci.yml --ref main
scripts/check-ci.sh --release main
```

Allow a few seconds for the dispatch to appear. The pre-push hook checks the tagged commit against the latest manual run for that exact SHA. All five jobs must pass before pushing the tag. A new commit needs a new dispatch. Tag pushes also run the full matrix. Wait for success before publishing. CI does not publish packages or create releases.
