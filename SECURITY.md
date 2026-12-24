# Security & Privacy Policy

`genealogy-harness` is designed around a strict separation between **public open-source engine code** and **private owner-local family data**.

## Privacy Architecture
- **Never commit personal data to `genealogy-harness`:** All personal trees, DNA files, archival scans, portal credentials, and family-specific surname tables belong in your separate private archive repository (`archive.config.json`, `family/`, gitignored `/documents/`, `/dna/`, `/.ledger/`).
- **Owner-local preview vs. shareable exports:**
  - `genealogy build-site` and `genealogy serve` default to an owner-local reading view bound to `127.0.0.1`.
  - Before sharing a site export or GEDCOM file, always run `genealogy build-site --redact-living` or `genealogy export-gedcom --no-living`.
- **No arbitrary archive script execution by default:** `genealogy build-site` and `genealogy serve` do not execute `<archive>/site/build.py` or `<archive>/site/serve.py` unless explicitly enabled in `archive.config.json` (`site.custom_builder` / `site.custom_server`) or via `--allow-custom-scripts`.
- **Zero credential storage / zero bot bypass:** This tool never stores archive passwords, replays session cookies, scrapes private APIs, or attempts to solve or bypass CAPTCHAs or WAF challenges.

## Reporting a Vulnerability or PII Leak
If you discover a security vulnerability, living-person redaction bug, or accidental PII leak in this repository:
1. **Do not** open a public issue containing sensitive personal data or exploitable details.
2. Report privately via GitHub Security Advisories at `https://github.com/grod220/genealogy-harness/security/advisories/new`.
3. Include reproduction steps and affected version (`genealogy --version`). We aim to acknowledge reports within 72 hours.
