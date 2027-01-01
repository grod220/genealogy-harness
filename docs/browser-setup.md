# Browser & Archive Access: 3-Mode Contract

`genealogy-harness` **never stores archive passwords, replays session cookies, or bypasses CAPTCHAs/WAFs**. Choose the browser mode that matches your AI client and configure it locally in `.ledger/local/portals.json` (gitignored).

## Quick Local Configuration (CLI)

Instead of editing JSON by hand, run `genealogy portals configure` inside your private archive:

```bash
# Choose your browser mode: auto | antigravity | mcp | open
genealogy portals configure --browser-mode mcp

# Record active subscriptions (optional expiry dates trigger reminders in preflight)
genealogy portals configure familysearch.org --plan free
genealogy portals configure ancestry.com --plan all-access
genealogy portals configure archion.de --plan monthly-pass --expires 2030-01-31

# Verify what the engine sees
genealogy portals preflight
```

This writes `.ledger/local/portals.json` with schema:

```json
{
  "schema_version": 1,
  "subscriptions": {
    "archion.de": {
      "active": true,
      "plan": "monthly-pass",
      "expires": "2030-01-31"
    }
  },
  "preferences": {
    "browser_mode": "mcp"
  }
}
```

---

## Mode 1: Built-In Browser Agent (Antigravity)
1. Set `genealogy portals configure --browser-mode antigravity`.
2. Open the target portal in the built-in browser pane and sign in manually to your own accounts (FamilySearch free, Ancestry, Archion, Newspapers.com, etc.).
3. Before starting a sweep, the agent acquires a metered session slot:
   ```bash
   genealogy portals start-session familysearch.org --owner agy-w1 --queries 25
   ```
4. If the portal prompts for login, 2FA, or a CAPTCHA/Turnstile check, the agent pauses and asks you to complete it directly in the visible browser window, then resumes in the same tab.
5. After finishing, record usage so cooldowns and AIMD pacing stay accurate:
   ```bash
   genealogy portals record-usage familysearch.org --owner agy-w1 --queries 18 --status ok
   ```

---

## Mode 2: MCP Browser Attachment (Claude Code / Codex / Cursor)
Attach a local browser MCP server to a dedicated Chrome/Chromium profile where **you** sign in manually.

### Step 1: Launch Chrome with a dedicated local profile (optional remote debugging)
Start a dedicated browser profile (separate from your banking/personal profile) and sign in to your genealogy portals manually.

### Step 2: Register a Browser MCP server

**Claude Code** (in your private archive's gitignored `.mcp.json` or via CLI):
```bash
# Option A: Chrome DevTools MCP (attaches cleanly to a local Chrome session)
claude mcp add chrome-devtools -- npx -y chrome-devtools-mcp@latest

# Option B: Playwright MCP (uses a persistent local profile directory)
claude mcp add playwright -- npx -y @playwright/mcp@latest --user-data-dir ./.ledger/local/browser-profile
```

**Codex CLI** (`~/.codex/config.toml`):
```toml
[mcp_servers.playwright]
command = "npx"
args = ["-y", "@playwright/mcp@latest", "--user-data-dir", ".ledger/local/browser-profile"]
```

### Step 3: Handoff & Resume Protocol
1. Run `genealogy portals configure --browser-mode mcp`.
2. Start your session with `genealogy portals start-session <origin> --owner <agent> --queries <N>`.
3. When a portal requires sign-in or a human verification challenge:
   - Agent stops navigating immediately and tells you which tab/URL needs attention.
   - You sign in manually in the visible browser window and say "continue".
   - Agent resumes in the same tab and finishes with `genealogy portals record-usage`.

---

## Mode 3: Open-Archives + Human-in-the-Loop (No Browser Automation Required)
1. Set `genealogy portals configure --browser-mode open`.
2. Discover free primary digital archives, IIIF/REST endpoints, and known bot/PoW-gated hosts to skip across North/South America, pan-European portals, and 29 European countries:
   ```bash
   genealogy open-archives lookup "Gothenburg Sweden"
   genealogy open-archives check https://sok.riksarkivet.se/digitala-forskarsalen --require-open
   genealogy open-archives ia-fulltext "Tacoma city directory"
   ```
3. Your agent works entirely via open public archives and IIIF/REST APIs (e.g., `genealogy antenati search` / `manifest` / `acquire`, `genealogy open-archives ia-fulltext` / `ia-address`, Library of Congress, Internet Archive, and national/regional open repositories).
4. For gated commercial or login-required portals, the agent compiles exact search queries, film numbers, and direct catalog links for you to open in your own browser.
5. Save downloaded scans locally via `genealogy acquire acquire <run-id> <filename> --file <path> --reference "..." --publisher "..." --url "..." --no-checkpoint` (stored gitignored under `documents/contributions/`), and let the agent transcribe, blind-verify, and patch your tree.

## Sign-in alerts and rechecks

The sign-in check and the status page cover every site you sign in to, including DNA sites, Fold3 and any active subscription in `portals.json`. A signed-out site asks for you only when queued work uses it, and the alert says how many targets are waiting. Other signed-out sites show as a quiet note. The wave planner saves the counts in `.cache/site-needs.json`. When that file is missing or more than 72 hours old, only the four priority sites raise an alert.

Claude, Codex and Gemini each use a separate browser with its own cookies, so sign-in is recorded per browser. Claude uses your regular Chrome, Codex its own Chrome profile, and Gemini the Antigravity pane. The alert names the browser that will work the site next. That is the one with an active or waiting session, then the one that worked the site last within the current run or 12 hours, then the configured owner. Another browser being signed out raises no alert. Rate limits, bot checks, outages and blocks still stop every browser.

After signing in, press "I signed in" on the status page or run `genealogy portals signed-in HOST --browser claude`. Only a live check in that same browser confirms it. Agents should pass `--owner` to `portals set`, `recheck-due`, `preflight` and `auth-preflight` so the result counts for their own browser.

When a pause after a bot check or outage ends, an agent must load that site once before treating it as closed, if queued work uses it. Run `genealogy portals recheck-due` to list what is waiting. It exits with code 2 when a recheck is more than 30 minutes late. Record the result with `genealogy portals set HOST ok`, or run `genealogy portals put-off-recheck HOST --reason "..."` to wait up to 72 hours. A blocked site is never due.
