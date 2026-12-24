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
