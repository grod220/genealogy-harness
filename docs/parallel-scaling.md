# Optional Power-User Pack: Multi-Agent Parallel Scaling

Out of the box, `genealogy-harness` works cleanly with **one AI agent** on any laptop. If you want to run long autonomous multi-hour research waves across multiple AI clients simultaneously, enable the 4-Plane pattern:

1. **Plane 1 — Browser Portals (`<= 1` agent per distinct commercial portal):** Acquire a slot via `genealogy portals start-session` and lease the archival unit via `genealogy blackboard lease` so sibling agents never duplicate a film sweep.
2. **Plane 2 — Open-Archive CLI Fan-Out (Capacity-Balanced):** Run disjoint open-archive workers (different host buckets, `<= 1` worker per archive host) writing only into owned `research/contributions/<run-id>/` folders. Always route slots via `genealogy subscriptions recommend --slots 6` so load shifts automatically to whichever AI provider has the highest healthy headroom.
3. **Plane 3 — Local Pre-Filtering:** Screen downloaded register spreads locally with OCR/vision before spending LLM tokens.
4. **Plane 4 — OCC Serialized Integration:** Partition staged deltas via `genealogy check-contrib --occ-plan`, apply conflict-free singletons atomically via `genealogy patch --auto-ids --mark-integrated`, and rebuild your local Family Ledger site at wave close.

## AI Subscription Headroom & Load-Balancing Policy

Long autonomous runs must never drain an AI subscription window to `0%` remaining or silently spill into paid overage credits:

- **Hard 90% utilization ceiling (`>= 10%` interactive reserve):** Autonomous background waves stop dispatching to any provider once any active rolling window reaches `90%` (`genealogy subscriptions check <provider>` exits `2`).
- **Zero paid credit spillover:** If a provider reports ordinary subscription allowance exhausted (`ordinaryUsageAllowed=false`) or paid credit balance consumption, autonomous waves hard-block that provider until window reset unless explicitly overridden by the user.
- **Soft-throttle & automatic provider load balancing:** Between `80%` and `89.9%`, background fan-out clamps to `<= 2` workers and spills remaining slots to the highest-headroom provider (for example, shifting primary Plane 2 focus to **Gemini** when **Codex** is capped or throttled, or shifting to **Codex**/**Claude** if **Gemini** hits a recorded cooldown via `genealogy subscriptions record-limit gemini --cooldown-minutes 60`).
- **Background worker efficiency defaults:** Automated Codex CLI waves should override interactive priority/high-reasoning profiles with `-c service_tier="default"` and `-c model_reasoning_effort="medium"` and check live read-only `rate_limits` before and after each wave.
- **Machine-local configuration:** Override per-provider caps, weights, or pause flags in gitignored `<LOCAL_STATE_ROOT>/sub-budget.json` via `genealogy subscriptions configure <provider> ...` (no account IDs or credentials are stored).

## Three-Axis Model Selection, Thinking Effort & Cross-Model Independence

Treat model selection, independent second looks, and subscription capacity as **three separate axes** rather than hard-coding arbitrary provider exclusions:

1. **Axis 1 — Task-to-Model Fit & Thinking Effort:**
   - *High-step browser UI navigation (Plane 1):* fast multimodal models (low latency for DOM inspection and viewer paging).
   - *Mechanical local indexing, OCR screening, and deterministic staging (Plane 3):* deterministic Python tools first, or lightweight/low-effort tiers (`flash_lite`, `haiku`, scout-tier models at `low` effort).
   - *Open-archive research, synthesis, forensic audits, and ceiling closures (Plane 2):* balanced workhorse models at `medium` thinking effort across all healthy primary providers (Codex, Claude, Gemini).
   - *Hard paleography, degraded scans, and blind visual second readings (Plane 4):* vision-capable, high-precision models at `medium`–`high` effort (such as a vision-specialist Codex verifier or Claude Opus), reserving flagship tiers / `xhigh` effort strictly for genuinely disputed readings or complex multi-source identity proofs.
2. **Axis 2 — Cross-Model Independence (Second Looks):**
   - Never run a blind second reading with the same model family that produced the primary reading. Browser readings from one family should be blind-verified by a different family; primary CLI sweeps from one family should be audited by another.
   - Escalate to a third model family only when a specific paleographic or identity reading remains `disputed` after the second look.
3. **Axis 3 — Live Subscription Capacity (`genealogy subscriptions recommend`):**
   - Within the model tier eligible for a task (Axis 1) and independent of the primary reader (Axis 2), dispatch strictly by live remaining subscription headroom against the 90% hard cap and rolling-window pace guard so no provider sits idle while another approaches throttling.
