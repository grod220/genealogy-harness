"""Self-contained visual Research Ops live workbench template.

Served purely in memory by `ops_status.py` on 127.0.0.1 (strictly outside `site/`).
Zero external CDN dependencies: renders a split-pane operational workbench with a
persistent Triage & Capacity rail, slide-over Inspector drawer, native ⌘K Command
Palette, inline SVG telemetry, and archive-agnostic Run Results (`/results`).
"""

from __future__ import annotations

STATUS_PAGE_HTML: str = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="dark light">
<meta name="theme-color" content="#0b0d0f" media="(prefers-color-scheme: dark)">
<meta name="theme-color" content="#F6F4EF" media="(prefers-color-scheme: light)">
<meta name="referrer" content="no-referrer">
<title>Research Ops</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Crect width='16' height='16' rx='3' fill='%230b0d0f'/%3E%3Cpath d='M3.5 11.5L6.5 7.5L9.5 9.5L12.5 4.5' fill='none' stroke='%23d6b277' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
<style>
:root {
  --bg: #F6F4EF;
  --bg-bar: #EFECE5;
  --bg-2: #EDE9E0;
  --surface: #FCFBF8;
  --surface-2: #F2EFE8;
  --surface-hover: #ECE7DC;
  --ink: #1B1916;
  --ink-2: #4B463E;
  --ink-3: #635D52;
  --line: #DCD6C9;
  --line-strong: #B5AD9E;
  --track: #E5DFD2;
  --brass: #8E5F24;
  --brass-bright: #B37C35;
  --brass-bg: rgba(142, 95, 36, .11);
  --on-brass: #FFFDF8;
  --sage: #235737;
  --sage-bg: #E0ECE3;
  --teal: #1D5C54;
  --teal-bg: #DEEEEC;
  --amber: #B24C09;
  --amber-bg: #FBE9D7;
  --red: #992B1D;
  --red-bg: #F7DFDA;
  --red-solid: #992B1D;
  --on-red: #FFFDF8;
  --adoptive: #186272;
  --bar-settled: #3D3932;
  --bar-exhausted: #8A8275;
  --bar-proof: #C97A22;
  --bar-open: #E5DFD2;
  --bar-open-stroke: #B8B0A0;
  --petal-open: #D9A95E;
  --petal-proof: #E3B368;
  --petal-closed: #8BBF97;
  --petal-ink: #181410;
  --shadow-drawer: -12px 0 36px rgba(15, 13, 10, .14);
  --shadow-modal: 0 24px 64px rgba(15, 13, 10, .24);
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif;
  --serif: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif;
  --mono: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace;
  --ease-out: cubic-bezier(.23, 1, .32, 1);
  --r-xs: 5px;
  --r-sm: 7px;
  --r-md: 10px;
  --topbar-h: 48px;
  --rail-w: 344px;
  color-scheme: light dark;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #0b0d0f;
    --bg-bar: #0f1215;
    --bg-2: #13171b;
    --surface: #111519;
    --surface-2: #181d22;
    --surface-hover: #1d2329;
    --ink: #ede7db;
    --ink-2: #beb7aa;
    --ink-3: #8c867a;
    --line: #23292f;
    --line-strong: #374048;
    --track: #1f252b;
    --brass: #d6b277;
    --brass-bright: #ecd3a5;
    --brass-bg: rgba(214, 178, 119, .13);
    --on-brass: #14110b;
    --sage: #8fd1a1;
    --sage-bg: rgba(143, 209, 161, .12);
    --teal: #7cc5ba;
    --teal-bg: rgba(124, 197, 186, .12);
    --amber: #f29d4b;
    --amber-bg: rgba(242, 157, 75, .14);
    --red: #ee8279;
    --red-bg: rgba(238, 130, 121, .15);
    --red-solid: #ee8279;
    --on-red: #1d0c0b;
    --adoptive: #6dc7d6;
    --bar-settled: #8f887c;
    --bar-exhausted: #524e47;
    --bar-proof: #e09b43;
    --bar-open: #1c2228;
    --bar-open-stroke: #343d46;
    --petal-open: #d6b277;
    --petal-proof: #e09b43;
    --petal-closed: #88c196;
    --petal-ink: #12100d;
    --shadow-drawer: -16px 0 48px rgba(0, 0, 0, .55);
    --shadow-modal: 0 28px 80px rgba(0, 0, 0, .7);
  }
}
:root[data-theme="dark"] {
  --bg: #0b0d0f;
  --bg-bar: #0f1215;
  --bg-2: #13171b;
  --surface: #111519;
  --surface-2: #181d22;
  --surface-hover: #1d2329;
  --ink: #ede7db;
  --ink-2: #beb7aa;
  --ink-3: #8c867a;
  --line: #23292f;
  --line-strong: #374048;
  --track: #1f252b;
  --brass: #d6b277;
  --brass-bright: #ecd3a5;
  --brass-bg: rgba(214, 178, 119, .13);
  --on-brass: #14110b;
  --sage: #8fd1a1;
  --sage-bg: rgba(143, 209, 161, .12);
  --teal: #7cc5ba;
  --teal-bg: rgba(124, 197, 186, .12);
  --amber: #f29d4b;
  --amber-bg: rgba(242, 157, 75, .14);
  --red: #ee8279;
  --red-bg: rgba(238, 130, 121, .15);
  --red-solid: #ee8279;
  --on-red: #1d0c0b;
  --adoptive: #6dc7d6;
  --bar-settled: #8f887c;
  --bar-exhausted: #524e47;
  --bar-proof: #e09b43;
  --bar-open: #1c2228;
  --bar-open-stroke: #343d46;
  --petal-open: #d6b277;
  --petal-proof: #e09b43;
  --petal-closed: #88c196;
  --petal-ink: #12100d;
  --shadow-drawer: -16px 0 48px rgba(0, 0, 0, .55);
  --shadow-modal: 0 28px 80px rgba(0, 0, 0, .7);
  color-scheme: dark;
}
:root[data-theme="light"] { color-scheme: light; }

*, *::before, *::after { box-sizing: border-box; }
html {
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  text-size-adjust: 100%;
  scrollbar-color: var(--line-strong) var(--bg);
}
::selection { background: var(--brass-bg); color: var(--ink); }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font: 13.5px/1.48 var(--sans);
  overflow-x: clip;
}
h1, h2, h3, h4, p, ul, ol, dl, dd, figure, figcaption { margin: 0; padding: 0; }
ul, ol { list-style: none; }
h1, h2, h3 { text-wrap: balance; }
p, li { text-wrap: pretty; }
a { color: inherit; text-underline-offset: 3px; text-decoration-thickness: 1px; }
svg.i {
  width: 14px; height: 14px; flex: none;
  fill: none; stroke: currentColor; stroke-width: 1.5;
  stroke-linecap: round; stroke-linejoin: round;
}
[hidden] { display: none !important; }
:focus-visible { outline: 2px solid var(--brass); outline-offset: 2px; border-radius: 4px; }
.skip-link {
  position: absolute; left: -9999px; top: 8px; z-index: 120;
  padding: 8px 14px; border-radius: var(--r-sm);
  background: var(--brass); color: var(--on-brass); font-weight: 600; text-decoration: none;
}
.skip-link:focus { left: 14px; }
.sr {
  position: absolute; width: 1px; height: 1px; overflow: hidden;
  clip-path: inset(50%); white-space: nowrap;
}
.num { font-family: var(--mono); font-variant-numeric: tabular-nums; letter-spacing: -.015em; }
.kpi-num { font-family: var(--sans); font-variant-numeric: tabular-nums; letter-spacing: -.025em; font-weight: 650; }
.quiet { color: var(--ink-2); }
.muted { color: var(--ink-3); }
.small { font-size: 12px; }
.wrap-any { overflow-wrap: anywhere; }
.t-sage { color: var(--sage); }
.t-amber { color: var(--amber); }
.t-red { color: var(--red); }
.t-brass { color: var(--brass); }
.t-adoptive { color: var(--adoptive); }
.scroll-x { overflow-x: auto; max-width: 100%; -webkit-overflow-scrolling: touch; }
.row-actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; align-items: center; }

/* ---------- Full-Bleed Top Command Bar ---------- */
.topbar-wrap {
  background: var(--bg-bar);
  border-bottom: 1px solid var(--line);
}
@media (min-height: 540px) {
  .topbar-wrap {
    position: sticky; top: 0; z-index: 40;
    background: color-mix(in srgb, var(--bg-bar) 94%, transparent);
    backdrop-filter: blur(10px);
    -webkit-backdrop-filter: blur(10px);
  }
}
.topbar {
  min-height: var(--topbar-h);
  padding: 6px max(18px, env(safe-area-inset-right)) 6px max(18px, env(safe-area-inset-left));
  display: flex; align-items: center; justify-content: space-between;
  gap: 10px 18px;
}
.tb-left { display: flex; align-items: center; gap: 16px; min-width: 0; }
.brand { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
.brand-mark {
  width: 20px; height: 20px; border-radius: 5px;
  display: inline-grid; place-items: center; align-self: center;
  background: var(--brass-bg); color: var(--brass); border: 1px solid color-mix(in srgb, var(--brass) 40%, transparent);
}
.brand h1 { font: 600 17px/1.1 var(--serif); letter-spacing: -.012em; white-space: nowrap; }
.brand p {
  font-size: 12px; color: var(--ink-3);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 170px;
}

.tabs {
  display: inline-flex; align-items: center; gap: 2px;
}
.tab, .mode-link {
  position: relative;
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 32px; padding: 0 10px; border-radius: var(--r-xs);
  border: 1px solid transparent; background: transparent; color: var(--ink-2);
  font: 500 13px/1 var(--sans); cursor: pointer; text-decoration: none; white-space: nowrap;
  touch-action: manipulation; -webkit-tap-highlight-color: transparent;
  transition: background-color 120ms var(--ease-out), color 120ms var(--ease-out), border-color 120ms var(--ease-out);
}
.tab kbd {
  font: 500 10px/1 var(--mono); color: var(--ink-3);
  padding: 2px 4px; border-radius: 3px; border: 1px solid var(--line);
}
.tab[aria-selected="true"], .mode-link[aria-current="page"] {
  background: var(--surface-2); color: var(--ink);
  border-color: var(--line-strong);
}
.tab[aria-selected="true"]::after, .mode-link[aria-current="page"]::after {
  content: ""; position: absolute; left: 8px; right: 8px; bottom: -8px; height: 2px;
  background: var(--brass); border-radius: 2px 2px 0 0;
}
.tab[aria-selected="true"] kbd { border-color: color-mix(in srgb, var(--brass) 55%, transparent); color: var(--brass); }
.nav-sep { width: 1px; height: 16px; background: var(--line); margin: 0 4px; flex: none; }
@media (hover: hover) {
  .tab:hover:not([aria-selected="true"]),
  .mode-link:hover:not([aria-current="page"]) { color: var(--ink); background: var(--surface-hover); }
}

.tb-right { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
.cmd-trigger {
  display: inline-flex; align-items: center; justify-content: space-between; gap: 10px;
  min-height: 30px; min-width: 196px; padding: 0 9px; border-radius: var(--r-xs);
  border: 1px solid var(--line); background: var(--bg); color: var(--ink-3);
  font: 400 12px/1 var(--sans); cursor: pointer;
  transition: border-color 120ms var(--ease-out), color 120ms var(--ease-out);
}
.cmd-trigger kbd {
  font: 500 10.5px/1 var(--mono); color: var(--ink-2);
  padding: 2px 5px; border-radius: 4px; border: 1px solid var(--line); background: var(--surface-2);
}
@media (hover: hover) { .cmd-trigger:hover { border-color: var(--line-strong); color: var(--ink-2); } }

.fresh {
  display: inline-flex; align-items: center; gap: 6px;
  min-width: 108px; font-size: 11.5px; color: var(--ink-2); white-space: nowrap;
  padding: 0 4px;
}
.dot { width: 7px; height: 7px; border-radius: 50%; background: var(--sage); flex: none; }
.dot.amber { background: var(--amber); }
.dot.red { background: var(--red); }
.dot.off { background: transparent; box-shadow: inset 0 0 0 1.5px var(--ink-3); }
.dot.pulse { box-shadow: 0 0 0 3px var(--sage-bg); }

button.btn, a.btn, select.sel {
  font: 500 12px/1 var(--sans); color: var(--ink);
  background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--r-xs);
  min-height: 30px; cursor: pointer;
  touch-action: manipulation; -webkit-tap-highlight-color: transparent;
}
button.btn, a.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  padding: 0 9px; text-decoration: none; white-space: nowrap;
  transition: border-color 120ms var(--ease-out), background-color 120ms var(--ease-out);
}
button.btn:disabled { opacity: .6; cursor: wait; }
#theme-btn { min-width: 82px; }
#pause { min-width: 74px; }
@media (hover: hover) {
  button.btn:hover:not(:disabled), a.btn:hover, select.sel:hover { border-color: var(--line-strong); background: var(--surface-hover); }
}
select.sel {
  padding: 0 9px; max-width: min(300px, 64vw);
  background-color: var(--surface-2); color: var(--ink);
}
button.pill-btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  min-height: 26px; padding: 0 9px; border-radius: var(--r-xs);
  border: 1px solid var(--line); background: transparent; color: var(--ink-2);
  font: 500 11.5px/1 var(--sans); cursor: pointer; white-space: nowrap;
  touch-action: manipulation;
  transition: border-color 120ms var(--ease-out), color 120ms var(--ease-out), background-color 120ms var(--ease-out);
}
button.pill-btn[aria-pressed="true"], button.pill-btn.active {
  border-color: color-mix(in srgb, var(--brass) 60%, transparent); background: var(--brass-bg); color: var(--brass); font-weight: 600;
}
@media (hover: hover) { button.pill-btn:hover { border-color: var(--line-strong); color: var(--ink); } }

/* ---------- Full-Bleed Telemetry Status Ribbon ---------- */
.ribbon {
  display: flex; align-items: center; justify-content: space-between; gap: 8px 16px; flex-wrap: wrap;
  padding: 7px max(18px, env(safe-area-inset-right)) 7px max(18px, env(safe-area-inset-left));
  background: var(--surface); border-bottom: 1px solid var(--line);
  font-size: 12.5px;
}
.ribbon.action_needed { background: var(--red-bg); border-bottom-color: color-mix(in srgb, var(--red) 45%, transparent); }
.ribbon.warning { background: var(--amber-bg); border-bottom-color: color-mix(in srgb, var(--amber) 45%, transparent); }
.rib-left, .rib-right { display: flex; align-items: center; gap: 8px 12px; flex-wrap: wrap; min-width: 0; }
.rib-status { display: inline-flex; align-items: center; gap: 7px; font-weight: 600; }
.rib-status.all_clear { color: var(--sage); }
.rib-status.warning { color: var(--amber); }
.rib-status.action_needed { color: var(--red); }
.rib-div { width: 1px; height: 13px; background: var(--line-strong); opacity: .7; }
.rib-chip {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 8px; border-radius: var(--r-xs);
  border: 1px solid var(--line); background: var(--surface-2);
  font-size: 12px; font-weight: 500; white-space: nowrap;
}
.rib-chip.amber { border-color: color-mix(in srgb, var(--amber) 55%, transparent); background: var(--amber-bg); color: var(--amber); font-weight: 600; }
.rib-chip.brass { border-color: color-mix(in srgb, var(--brass) 50%, transparent); background: var(--brass-bg); color: var(--brass); font-weight: 600; }
.rib-chip.sage { border-color: color-mix(in srgb, var(--sage) 40%, transparent); background: var(--sage-bg); color: var(--sage); }

/* ---------- Intervention Banner, Offline & Cross-Filter Strips ---------- */
.chrome-strip { padding: 0 max(18px, env(safe-area-inset-right)) 0 max(18px, env(safe-area-inset-left)); }
.offline {
  display: flex; gap: 10px; align-items: center; justify-content: space-between; flex-wrap: wrap;
  padding: 8px 14px; margin-top: 10px;
  border: 1px solid var(--amber); background: var(--amber-bg); color: var(--ink);
  border-radius: var(--r-sm); font-size: 12.5px;
}
.offline-left { display: inline-flex; align-items: center; gap: 8px; min-width: 0; }
.feed-note {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 7px 12px; margin-top: 10px; border-radius: var(--r-sm);
  border: 1px solid var(--line-strong); background: var(--surface-2); font-size: 12px; color: var(--ink-2);
}
.filter-strip {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 7px 14px; margin-top: 10px; border-radius: var(--r-sm);
  background: var(--brass-bg); border: 1px solid color-mix(in srgb, var(--brass) 45%, transparent);
  font-size: 12.5px;
}
.banner {
  margin-top: 10px; border-radius: var(--r-sm); padding: 12px 16px;
  background: var(--surface); border: 1px solid var(--line);
}
.banner.warning { background: var(--amber-bg); border-color: color-mix(in srgb, var(--amber) 45%, transparent); }
.banner.action_needed { background: var(--red-bg); border-color: color-mix(in srgb, var(--red) 50%, transparent); padding: 14px 16px; }
.banner-top { display: flex; gap: 9px; align-items: flex-start; }
.banner.action_needed .banner-top { color: var(--red); }
.banner.warning .banner-top { color: var(--amber); }
.banner h2 { font: 600 15px/1.3 var(--sans); }
.banner.action_needed h2 { font: 600 18px/1.25 var(--serif); }
.banner .items { margin-top: 8px; }
.banner .items li {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px 16px; align-items: center;
  padding: 9px 0; border-top: 1px solid color-mix(in srgb, currentColor 18%, transparent);
}
.banner .items li:last-child { padding-bottom: 0; }
.banner .items li.info-row { opacity: .88; font-size: 12.5px; }
.go {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 32px; padding: 0 12px; border-radius: var(--r-xs);
  font-size: 12.5px; font-weight: 600; text-decoration: none; white-space: nowrap;
  border: 1px solid currentColor;
}
.action_needed .go { background: var(--red-solid); color: var(--on-red); border-color: transparent; }

.results-callout {
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  margin-top: 10px; padding: 9px 14px; border-radius: var(--r-sm);
  background: var(--brass-bg); border: 1px solid color-mix(in srgb, var(--brass) 45%, transparent);
  font-size: 13px;
}
.results-callout a {
  display: inline-flex; align-items: center; gap: 6px;
  min-height: 30px; padding: 0 11px; border-radius: var(--r-xs); text-decoration: none;
  background: var(--brass); color: var(--on-brass); font-weight: 600; font-size: 12.5px;
}

/* ---------- Split-Pane Workbench Layout (Option 2 + Option 3 Hairline Instrument Grid) ---------- */
.wb-shell {
  display: grid;
  grid-template-columns: minmax(0, 1fr) var(--rail-w);
  min-height: calc(100vh - 92px);
  align-items: start;
}
.wb-shell.full-width {
  grid-template-columns: minmax(0, 1fr);
}
.wb-main {
  min-width: 0;
  border-right: 1px solid var(--line);
}
.wb-shell.full-width .wb-main {
  border-right: 0;
  max-width: 1460px;
  width: 100%;
  margin: 0 auto;
}
.wb-rail {
  min-width: 0;
  background: var(--bg-bar);
}
@media (min-width: 1181px) {
  .wb-rail {
    position: sticky;
    top: var(--topbar-h);
    max-height: calc(100vh - var(--topbar-h));
    overflow-y: auto;
  }
}

/* Hairline Instrument Zones (No Nested Card Soup) */
.zone {
  padding: 14px 18px;
  border-bottom: 1px solid var(--line);
  scroll-margin-top: calc(var(--topbar-h) + 12px);
  min-width: 0;
}
.zone:last-child { border-bottom: 0; }
.zone-head {
  display: flex; align-items: baseline; justify-content: space-between;
  flex-wrap: wrap; gap: 6px 14px; margin-bottom: 10px;
}
.zone-head h2 { font: 600 15.5px/1.2 var(--serif); letter-spacing: -.01em; }
.zone-head .finding { font-size: 12px; color: var(--ink-3); }
.zone-head .right { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }

.zone-split {
  display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr);
  border-bottom: 1px solid var(--line);
}
.zone-split > * { min-width: 0; }
.zone-split > :first-child { border-right: 1px solid var(--line); }
.zone-eq {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  border-bottom: 1px solid var(--line);
}
.zone-eq > * { min-width: 0; }
.zone-eq > :first-child { border-right: 1px solid var(--line); }
.sub-zone { padding: 14px 18px; border-bottom: 1px solid var(--line); min-width: 0; }
.sub-zone:last-child { border-bottom: 0; }

/* Rail Sections (Persistent Right-Hand Triage & Capacity Rail) */
.rail-sec { padding: 13px 15px; border-bottom: 1px solid var(--line); min-width: 0; }
.rail-sec:last-child { border-bottom: 0; }
.rail-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  margin-bottom: 9px;
}
.rail-title {
  font-size: 11px; font-weight: 650; text-transform: uppercase; letter-spacing: .06em;
  color: var(--ink-3);
}

/* Tags & Semantic Badges */
.tag {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 2px 7px; border-radius: 4px;
  font-size: 11.5px; font-weight: 500; line-height: 1.4;
  max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  background: var(--surface-2); color: var(--ink-2);
}
.tag.sage { background: var(--sage-bg); color: var(--sage); }
.tag.amber { background: var(--amber-bg); color: var(--amber); }
.tag.red { background: var(--red-bg); color: var(--red); }
.tag.brass { background: var(--brass-bg); color: var(--brass); }
.tag.line { background: transparent; border: 1px solid var(--line); color: var(--ink-2); }
.tags { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; min-width: 0; }

/* Skeletons */
.skel { padding: 18px; display: grid; gap: 10px; }
.skel-bar { height: 13px; border-radius: 5px; background: var(--surface-2); }
.skel-bar.lg { height: 22px; width: 38%; }
.skel-bar.md { width: 72%; }
.skel-bar.sm { width: 44%; }

/* Active Agent Roster Table (Clickable Rows -> Inspector Drawer) */
.roster-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.roster-table th {
  text-align: left; font-size: 10.5px; font-weight: 600; text-transform: uppercase;
  letter-spacing: .05em; color: var(--ink-3);
  padding: 5px 8px 7px; border-bottom: 1px solid var(--line-strong); white-space: nowrap;
}
.roster-table td {
  padding: 7px 8px; border-bottom: 1px solid var(--line); vertical-align: middle;
}
.roster-table tr:last-child td { border-bottom: 0; }
.roster-row { cursor: pointer; transition: background-color 110ms var(--ease-out), opacity 130ms var(--ease-out); }
@media (hover: hover) { .roster-row:hover { background: var(--surface-hover); } }
.roster-row.selected { background: var(--brass-bg); }
.roster-row.dimmed { opacity: .48; }
.roster-row .r-task { font-weight: 500; color: var(--ink); overflow-wrap: anywhere; }
.roster-row .r-sub { font-size: 11.5px; color: var(--ink-3); margin-top: 1px; }
.r-worker { display: inline-flex; align-items: center; gap: 7px; white-space: nowrap; }
.r-act-btn {
  display: inline-flex; align-items: center; gap: 5px; border: 0; background: transparent;
  color: inherit; font: inherit; padding: 0; text-align: left; cursor: pointer;
}

/* Rail Widgets: OCC Queue, Quotas, 2x2 Portal Budgets, Discovery Ticker */
.q-box {
  padding: 10px 11px; border-radius: var(--r-sm);
  border: 1px solid var(--line); background: var(--surface);
}
.q-box.warn { border-color: color-mix(in srgb, var(--amber) 50%, transparent); background: color-mix(in srgb, var(--amber-bg) 45%, var(--surface)); }
.q-row { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; font-size: 12.5px; }
.b-track { height: 7px; border-radius: 3px; background: var(--track); position: relative; overflow: visible; margin-top: 6px; }
.b-fill { height: 100%; border-radius: 3px; background: var(--teal); }
.b-fill.hot { background: var(--amber); }
.b-fill.over { background: var(--red); }
.b-fill.unmetered {
  width: 100% !important;
  background: repeating-linear-gradient(-45deg, transparent, transparent 4px, var(--line) 4px, var(--line) 7px);
  border: 1px dashed var(--line-strong);
}
.b-tick { position: absolute; top: -3px; bottom: -3px; width: 2px; background: var(--ink-2); border-radius: 1px; }
.b-tick.amber { background: var(--amber); }
.b-tick.red { background: var(--red); }
.b-scale { display: flex; justify-content: space-between; font-size: 10px; color: var(--ink-3); margin-top: 3px; position: relative; height: 13px; }
.b-scale .mk { position: absolute; transform: translateX(-50%); }

.quota-list { display: grid; gap: 10px; }
.quota-item { display: grid; gap: 3px; }
.quota-top { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; font-size: 12px; }
.quota-sub { display: flex; justify-content: space-between; gap: 8px; font-size: 11px; color: var(--ink-3); }

.portal-mini-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; }
.portal-tile {
  display: flex; flex-direction: column; gap: 4px; text-align: left;
  padding: 8px 9px; border-radius: var(--r-sm);
  border: 1px solid var(--line); background: var(--surface); color: var(--ink);
  cursor: pointer; font: inherit; min-width: 0;
  transition: border-color 120ms var(--ease-out), background-color 120ms var(--ease-out);
}
@media (hover: hover) { .portal-tile:hover { border-color: var(--brass); background: var(--surface-hover); } }
.portal-tile.warn { border-color: color-mix(in srgb, var(--amber) 55%, transparent); }
.portal-tile.err { border-color: color-mix(in srgb, var(--red) 60%, transparent); background: var(--red-bg); }
.portal-tile .pt-top { display: flex; align-items: center; justify-content: space-between; gap: 5px; font-size: 12px; font-weight: 600; }
.portal-tile .pt-val { font-size: 11.5px; color: var(--ink-2); }

.ticker-list { display: grid; gap: 7px; }
.ticker-card {
  display: block; width: 100%; text-align: left;
  padding: 9px 10px; border-radius: var(--r-sm);
  border: 1px solid var(--line); background: var(--surface); color: var(--ink);
  cursor: pointer; font: inherit;
  transition: border-color 120ms var(--ease-out), background-color 120ms var(--ease-out);
}
@media (hover: hover) { .ticker-card:hover { border-color: var(--line-strong); background: var(--surface-hover); } }
.ticker-card.major { border-color: color-mix(in srgb, var(--brass) 45%, var(--line)); background: color-mix(in srgb, var(--brass-bg) 35%, var(--surface)); }
.ticker-meta { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 11px; color: var(--ink-3); margin-bottom: 3px; }
.ticker-card p { font-size: 12px; line-height: 1.44; color: var(--ink-2); }
.ticker-card.major p { color: var(--ink); }

/* Run Briefing Inline Strip (Today) */
.delta-strip {
  display: grid; grid-template-columns: repeat(5, minmax(0, 1fr));
  border-top: 1px solid var(--line); border-bottom: 1px solid var(--line);
  background: var(--surface);
}
.delta-cell {
  padding: 9px 14px; border-right: 1px solid var(--line);
  display: flex; flex-direction: column-reverse; min-width: 0;
}
.delta-cell:last-child { border-right: 0; }
.delta-cell dt { font-size: 11px; color: var(--ink-3); }
.delta-cell dd { font-size: 17px; line-height: 1.25; }

/* Archion Runway & Portrait Waffle */
.runway-stat { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; margin-top: 4px; }
.runway-stat .big { font-size: 21px; line-height: 1.15; }
.day-cells-wrap { overflow-x: auto; margin-top: 10px; padding-bottom: 2px; }
.day-cells { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(24px, 1fr); gap: 4px; align-items: end; min-width: 100%; }
.dcell { display: flex; flex-direction: column; align-items: center; gap: 3px; min-width: 0; }
.dcell-track {
  width: 100%; height: 46px; border-radius: 4px;
  background: var(--bg-2); border: 1px solid var(--line);
  display: flex; align-items: flex-end; overflow: hidden;
}
.dcell.today .dcell-track { border-color: var(--brass); }
.dcell.future .dcell-track { background: transparent; border-style: dashed; }
.dcell-fill { width: 100%; background: var(--teal); }
.dcell.today .dcell-fill { background: var(--brass); }
.dcell.full .dcell-fill { background: var(--amber); }
.dcell-lbl { font-size: 10.5px; color: var(--ink-3); }
.dcell.today .dcell-lbl { color: var(--brass); font-weight: 600; }
.dcell-val { font-size: 9.5px; color: var(--ink-2); min-height: 12px; }

.waffle-wrap { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 14px; align-items: start; margin-top: 10px; }
.waffle-grid { display: grid; grid-template-columns: repeat(12, 9px); gap: 3px; }
.wcell { width: 9px; height: 9px; border-radius: 2px; background: var(--bg-2); border: 1px solid var(--line-strong); }
.wcell.filled { background: var(--brass); border-color: var(--brass); }

/* Lineage Frontier Ledger */
.ledger-legend { display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: center; font-size: 11.5px; color: var(--ink-3); margin-bottom: 8px; }
.leg-item { display: inline-flex; align-items: center; gap: 5px; }
.sw { width: 11px; height: 8px; border-radius: 2px; display: inline-block; flex: none; }
.sw.settled { background: var(--bar-settled); }
.sw.exhausted { background: repeating-linear-gradient(-45deg, var(--bar-exhausted), var(--bar-exhausted) 2px, transparent 2px, transparent 4px); border: 1px solid var(--bar-exhausted); }
.sw.proof { background: var(--bar-proof); }
.sw.open { background: var(--bar-open); border: 1px solid var(--bar-open-stroke); }

.kin-group { margin-top: 12px; }
.kin-group:first-of-type { margin-top: 0; }
.kin-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  padding: 5px 0; border-bottom: 1px solid var(--line-strong);
  font-size: 12px; font-weight: 600; color: var(--ink-2);
}
.kin-mark { display: inline-flex; align-items: center; gap: 7px; }
.kin-rule { width: 14px; height: 0; display: inline-block; border-top: 2px solid var(--ink-2); }
.kin-rule.adoptive { border-top: 4px double var(--adoptive); }
.kin-rule.step { border-top: 2px dotted var(--brass); }

.l-cols {
  display: grid; gap: 10px; align-items: center;
  grid-template-columns: minmax(130px, 1.25fr) minmax(135px, 1.9fr) 114px 74px 86px;
}
.l-head { font-size: 11px; color: var(--ink-3); padding: 5px 6px 3px; }
.l-row {
  padding: 6px; border-bottom: 1px solid var(--line); border-radius: var(--r-xs);
  transition: background-color 110ms var(--ease-out), opacity 130ms var(--ease-out);
}
.l-row-btn {
  display: block; width: 100%; text-align: left; background: transparent; border: 0;
  color: inherit; font: inherit; padding: 0; cursor: pointer;
}
@media (hover: hover) { .l-row:hover { background: var(--surface-hover); } }
.l-row.selected { background: var(--brass-bg); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--brass) 55%, transparent); }
.l-row.dimmed { opacity: .48; }
.l-name { min-width: 0; }
.l-name strong { font-size: 13px; font-weight: 600; display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.l-name span { font-size: 11px; color: var(--ink-3); display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.seg-bar { height: 10px; border-radius: 3px; overflow: hidden; display: flex; background: var(--bar-open); border: 1px solid var(--bar-open-stroke); }
.seg-hard { background: var(--bar-settled); height: 100%; }
.seg-soft { background: repeating-linear-gradient(-45deg, var(--bar-exhausted), var(--bar-exhausted) 2.5px, transparent 2.5px, transparent 5px); height: 100%; }
.seg-proof { background: var(--bar-proof); height: 100%; }
.seg-open { background: transparent; height: 100%; }
.anc-cell { display: flex; align-items: center; justify-content: flex-end; gap: 6px; font-size: 12px; white-space: nowrap; }
.spark { width: 40px; height: 16px; flex: none; overflow: visible; }
.counts-cell { text-align: right; font-size: 12px; white-space: nowrap; }
.reach-cell { text-align: right; font-size: 11.5px; color: var(--ink-3); white-space: nowrap; }

details.closed-fold > summary, details.recent-strip > summary, details.heat-fold > summary {
  list-style: none; cursor: pointer; padding: 6px 4px;
  font-size: 12px; color: var(--ink-2); display: inline-flex; align-items: center; gap: 5px;
}
details > summary::-webkit-details-marker { display: none; }
details[open] > summary svg.i { transform: rotate(90deg); }
.adoptive-row { display: flex; flex-wrap: wrap; gap: 6px; padding: 7px 0; }
.adoptive-chip { display: inline-flex; align-items: center; gap: 6px; padding: 4px 8px; border-radius: var(--r-xs); background: var(--surface-2); border: 1px solid var(--line); font-size: 12px; }

/* Swimlane, Harness v2, Portals & Operations */
.chart-legend { display: flex; flex-wrap: wrap; gap: 6px 14px; align-items: center; justify-content: space-between; font-size: 11.5px; color: var(--ink-3); margin-bottom: 6px; }
.chart-readout {
  margin-top: 7px; padding: 6px 10px; border-radius: var(--r-xs);
  background: var(--surface-2); border: 1px solid var(--line);
  font-size: 12px; color: var(--ink-2);
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; min-height: 30px;
}
.chart-svg { width: 100%; height: auto; display: block; overflow: visible; }
.chart-cap { font-size: 11.5px; color: var(--ink-3); margin-top: 7px; }
.swim-mark { cursor: pointer; }
.swim-mobile-list { display: none; }

.planes-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.plane-box {
  padding: 10px 12px; border-radius: var(--r-sm);
  background: var(--surface); border: 1px solid var(--line);
  cursor: pointer; text-align: left; color: inherit; font: inherit;
  transition: border-color 120ms var(--ease-out), background-color 120ms var(--ease-out);
}
.plane-box.warn { border-color: color-mix(in srgb, var(--amber) 55%, transparent); }
@media (hover: hover) { .plane-box:hover { border-color: var(--brass); background: var(--surface-hover); } }
.plane-box .p-top { display: flex; justify-content: space-between; align-items: center; gap: 5px; margin-bottom: 4px; flex-wrap: wrap; }
.plane-box strong { font-size: 12.5px; font-weight: 600; }
.plane-box p { font-size: 11.5px; color: var(--ink-2); }

.v2-kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.v2-kpi { padding: 9px 11px; border-radius: var(--r-sm); background: var(--surface-2); border: 1px solid var(--line); min-width: 0; }
.v2-kpi .k-lbl { font-size: 11px; color: var(--ink-3); }
.v2-kpi .k-val { font-size: 18px; line-height: 1.25; margin-top: 2px; }
.v2-kpi .k-sub { font-size: 11px; color: var(--ink-2); margin-top: 2px; }
.gov-strip { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding-top: 8px; border-top: 1px solid var(--line); }
.gov-chip {
  display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap;
  padding: 3px 8px; border-radius: var(--r-xs);
  background: var(--surface-2); border: 1px solid var(--line); font-size: 11.5px; max-width: 100%; overflow-wrap: anywhere;
}
.gov-chip.ok { border-color: color-mix(in srgb, var(--sage) 35%, var(--line)); }
.gov-chip.warn { border-color: color-mix(in srgb, var(--amber) 50%, var(--line)); }

.data-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.data-table th, .data-table td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--line); vertical-align: middle; }
.data-table th { font-size: 10.5px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; color: var(--ink-3); white-space: nowrap; }
.data-table tr:last-child td { border-bottom: 0; }
.data-table .r { text-align: right; white-space: nowrap; }
.alert-box { padding: 8px 11px; border: 1px solid var(--amber); background: var(--amber-bg); border-radius: var(--r-sm); font-size: 12px; }
.alert-box ul { margin: 4px 0 0 18px; list-style: disc; }

.p-head, .portal {
  display: grid; column-gap: 14px;
  grid-template-columns: minmax(120px, 1fr) minmax(160px, 1.3fr) minmax(120px, .95fr) minmax(125px, 1.05fr) minmax(125px, 1.05fr);
}
.p-head { font-size: 11px; color: var(--ink-3); padding-bottom: 6px; border-bottom: 1px solid var(--line-strong); }
.portal { padding: 10px 0; border-bottom: 1px solid var(--line); align-items: center; row-gap: 5px; }
.portal:last-child { border-bottom: 0; }
.portal .m-lbl { display: none; font-size: 10.5px; color: var(--ink-3); margin-bottom: 2px; }
.portal .session, .portal .heat-fold { grid-column: 1 / -1; }
.portal .session { font-size: 12px; display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; }

.daemon-row {
  display: flex; align-items: baseline; justify-content: space-between; gap: 8px 12px; flex-wrap: wrap;
  font-size: 12px; padding: 5px 8px; border-radius: var(--r-xs); background: var(--surface-2);
}
.contrib-list { display: flex; flex-wrap: wrap; gap: 6px; }
.contrib-chip {
  display: inline-flex; align-items: center; gap: 6px; max-width: 100%;
  padding: 3px 8px; border-radius: var(--r-xs); font-size: 11.5px;
  border: 1px solid var(--line); background: var(--surface-2); color: var(--ink-2);
}
.contrib-chip.verified { background: var(--sage-bg); border-color: color-mix(in srgb, var(--sage) 35%, transparent); color: var(--sage); }
.contrib-chip code { background: transparent; padding: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: min(300px, 65vw); }
.sys-dl > div { display: grid; grid-template-columns: 128px minmax(0, 1fr); gap: 6px 14px; padding: 8px 0; border-top: 1px solid var(--line); }
.sys-dl > div:first-child { border-top: 0; padding-top: 0; }
.sys-dl dt { font-size: 12px; color: var(--ink-3); }
.sys-dl dd { display: flex; flex-wrap: wrap; gap: 5px 10px; align-items: baseline; font-size: 12.5px; min-width: 0; }

/* Explore & Results Full-Width Views */
.fan-wrap { display: flex; flex-direction: column; align-items: center; }
.fan-petal { cursor: pointer; transition: opacity 140ms var(--ease-out); }
@media (hover: hover) { .fan-petal:hover { opacity: .88; } }
.world-btn { display: inline-flex; align-items: center; gap: 7px; padding: 2px 0; border: 0; background: transparent; color: var(--ink); font: 600 12.5px/1.3 var(--sans); cursor: pointer; text-align: left; }
.world-dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; flex: none; }
.map-regions { display: flex; justify-content: space-between; font-size: 11px; color: var(--ink-3); margin-bottom: 6px; }

.verdict { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 16px; align-items: center; }
.grade { min-width: 54px; height: 54px; padding: 0 10px; border-radius: var(--r-sm); display: grid; place-items: center; font: 600 24px/1 var(--serif); background: var(--surface-2); }
.grade.sage { background: var(--sage-bg); color: var(--sage); }
.grade.amber { background: var(--amber-bg); color: var(--amber); }
.metrics-7 { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 8px 12px; margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line); }
.metrics-7 .metric { display: flex; flex-direction: column-reverse; min-width: 0; }
.metrics-7 dt { font-size: 11px; color: var(--ink-3); }
.metrics-7 dd { font-size: 15px; }
.editorial { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); gap: 18px 28px; margin-top: 16px; }
.story { padding: 9px 0; border-top: 1px solid var(--line); max-width: 72ch; font-size: 13px; }
.story .lead { font-size: 11.5px; color: var(--ink-3); margin-bottom: 2px; }
.story .lead b { color: var(--ink); font-weight: 600; }
.strike { font: 400 15px/1.45 var(--serif); padding-top: 8px; border-top: 1px solid var(--line); }
code { font: .88em var(--mono); background: var(--surface-2); padding: 1px 4px; border-radius: 4px; overflow-wrap: anywhere; }
.full { margin-top: 14px; border-top: 1px solid var(--line); }
.full > summary { min-height: 36px; display: flex; align-items: center; gap: 6px; font-weight: 500; cursor: pointer; list-style: none; }
.md { max-width: 88ch; font-size: 13px; padding-bottom: 8px; }
.md > * + * { margin-top: 8px; }
.md h3 { font: 600 16px/1.3 var(--serif); margin-top: 16px; }
.md ul, .md ol { padding-left: 20px; }
.md ul { list-style: disc; }
.md ol { list-style: decimal; }
.md pre { font: 12px/1.45 var(--mono); overflow-x: auto; padding: 10px; background: var(--surface-2); border-radius: var(--r-sm); }
.md .scroll { overflow-x: auto; }
.md table { border-collapse: collapse; font-size: 12px; }
.md th, .md td { text-align: left; vertical-align: top; padding: 5px 12px 5px 0; border-bottom: 1px solid var(--line); }

.impact-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); border-top: 1px solid var(--line); border-left: 1px solid var(--line); }
.impact-card {
  background: var(--surface); border-right: 1px solid var(--line); border-bottom: 1px solid var(--line);
  padding: 12px 15px; display: flex; flex-direction: column; gap: 2px; min-width: 0;
}
.impact-card .lbl { font-size: 11.5px; color: var(--ink-3); }
.impact-card .val { font-size: 23px; line-height: 1.18; }
.impact-card .sub { font-size: 11.5px; color: var(--ink-2); }

.story-cards { display: grid; gap: 8px; }
.story-card {
  display: grid; grid-template-columns: 16px minmax(0, 1fr) auto; gap: 10px; align-items: start;
  padding: 10px 13px; border-radius: var(--r-sm);
  background: var(--surface); border: 1px solid var(--line);
}
.story-card p { font-size: 13px; line-height: 1.48; }
.story-card .meta { display: flex; gap: 7px; flex-wrap: wrap; align-items: center; margin-bottom: 3px; font-size: 11.5px; color: var(--ink-3); }
.people-group { background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-sm); padding: 10px 14px; margin-bottom: 8px; }
.people-group > summary { list-style: none; cursor: pointer; display: flex; align-items: center; justify-content: space-between; gap: 10px; font: 600 14.5px/1.3 var(--serif); }
.people-group > summary .grp-left { display: inline-flex; align-items: center; gap: 7px; min-width: 0; }
.people-list { margin-top: 8px; border-top: 1px solid var(--line); }
.person-row { display: grid; grid-template-columns: minmax(160px, 1.2fr) 105px minmax(150px, 1.2fr) auto; gap: 8px 12px; align-items: baseline; padding: 7px 0; border-bottom: 1px solid var(--line); font-size: 12.5px; }
.person-row:last-child { border-bottom: 0; }
.note-cell { max-width: 46ch; }
.search-in {
  font: 400 12.5px/1.2 var(--sans); color: var(--ink);
  background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--r-xs);
  padding: 6px 10px; min-height: 32px; min-width: min(250px, 100%);
}
.pager-bar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--line); font-size: 12px; color: var(--ink-2); }
.disc-glyph { width: 14px; height: 14px; align-self: center; flex: none; }
.err-box { padding: 11px 14px; border-radius: var(--r-sm); border: 1px solid var(--red); background: var(--red-bg); font-size: 12.5px; }
.empty { padding: 10px 0; color: var(--ink-3); font-size: 13px; }

/* ---------- Slide-Over Inspector Drawer (Option 1 Upgrade) ---------- */
.drawer-backdrop {
  position: fixed; inset: 0; z-index: 60;
  background: rgba(0, 0, 0, .42);
  opacity: 0; pointer-events: none;
  transition: opacity 180ms var(--ease-out);
}
.drawer-backdrop.open { opacity: 1; pointer-events: auto; }
.drawer {
  position: fixed; top: 0; right: 0; bottom: 0; z-index: 70;
  width: min(460px, 94vw);
  background: var(--bg-bar); border-left: 1px solid var(--line-strong);
  box-shadow: var(--shadow-drawer);
  display: flex; flex-direction: column;
  transform: translateX(100%);
  transition: transform 220ms var(--ease-out);
  overscroll-behavior: contain;
}
.drawer.open { transform: translateX(0); }
.drawer-head {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 12px;
  padding: 14px 16px; border-bottom: 1px solid var(--line);
}
.drawer-kicker { font-size: 10.5px; font-weight: 650; text-transform: uppercase; letter-spacing: .06em; color: var(--brass); }
.drawer-head h2 { font: 600 17px/1.25 var(--serif); margin-top: 2px; }
.drawer-body { padding: 14px 16px 28px; overflow-y: auto; flex: 1; display: grid; gap: 14px; align-content: start; }
.insp-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.insp-kv { padding: 9px 10px; border-radius: var(--r-xs); background: var(--surface); border: 1px solid var(--line); }
.insp-kv dt { font-size: 10.5px; color: var(--ink-3); text-transform: uppercase; letter-spacing: .04em; }
.insp-kv dd { font-size: 13px; font-weight: 600; margin-top: 2px; overflow-wrap: anywhere; }
.insp-block { padding: 10px 12px; border-radius: var(--r-xs); background: var(--surface); border: 1px solid var(--line); font-size: 12.5px; line-height: 1.5; }
.insp-block h3 { font-size: 11px; font-weight: 650; text-transform: uppercase; letter-spacing: .05em; color: var(--ink-3); margin-bottom: 6px; }

/* ---------- Native ⌘K Command Palette Dialog (Option 1 Upgrade) ---------- */
dialog.cmdk {
  padding: 0; border: 1px solid var(--line-strong); border-radius: var(--r-md);
  background: var(--bg-bar); color: var(--ink);
  width: min(560px, 92vw); max-height: min(520px, 80vh);
  box-shadow: var(--shadow-modal); overflow: hidden;
}
dialog.cmdk::backdrop { background: rgba(0, 0, 0, .55); backdrop-filter: blur(3px); }
.cmdk-top { display: flex; align-items: center; gap: 10px; padding: 11px 14px; border-bottom: 1px solid var(--line); }
.cmdk-input {
  flex: 1; border: 0; background: transparent; color: var(--ink);
  font: 400 14px/1.3 var(--sans); outline: none; min-width: 0;
}
.cmdk-list { max-height: 390px; overflow-y: auto; padding: 6px; }
.cmdk-item {
  width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 8px 10px; border: 0; border-radius: var(--r-xs);
  background: transparent; color: var(--ink); font: 400 13px/1.3 var(--sans);
  text-align: left; cursor: pointer;
}
.cmdk-item.active, .cmdk-item:hover { background: var(--surface-hover); }
.cmdk-item.active { box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--brass) 50%, transparent); }
.cmdk-foot {
  display: flex; justify-content: space-between; gap: 10px;
  padding: 7px 14px; border-top: 1px solid var(--line);
  font-size: 11px; color: var(--ink-3); background: var(--surface);
}

/* ---------- Responsive Breakpoints ---------- */
@media (max-width: 1180px) {
  .wb-shell { grid-template-columns: minmax(0, 1fr); }
  .wb-main { border-right: 0; }
  .wb-rail { border-top: 1px solid var(--line); }
  .cmd-trigger { min-width: 140px; }
  .v2-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 980px) {
  .zone-split, .zone-eq, .editorial { grid-template-columns: minmax(0, 1fr); }
  .zone-split > :first-child, .zone-eq > :first-child { border-right: 0; border-bottom: 1px solid var(--line); }
  .planes-grid, .impact-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .metrics-7 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .topbar { flex-wrap: wrap; }
  .tb-right { width: 100%; justify-content: space-between; }
}
@media (max-width: 820px) {
  .l-cols { grid-template-columns: minmax(120px, 1.25fr) minmax(110px, 1.7fr) 92px 68px; }
  .l-cols .reach-cell { display: none; }
  .p-head { display: none; }
  .portal { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  .portal .who { grid-column: 1 / -1; }
  .portal .m-lbl { display: block; }
  .person-row { grid-template-columns: minmax(0, 1fr) auto; }
}
@media (max-width: 640px) {
  .topbar-wrap { position: static; }
  .topbar { padding: 8px 12px; gap: 8px; }
  .tb-left { width: 100%; flex-wrap: wrap; gap: 8px; }
  .brand p, .cmd-trigger, .nav-sep { display: none; }
  .tabs { width: 100%; justify-content: space-between; overflow-x: auto; }
  .tab, .mode-link { flex: 1 1 auto; min-width: 0; padding: 0 6px; font-size: 12px; }
  .tab kbd { display: none; }
  .tab[aria-selected="true"]::after, .mode-link[aria-current="page"]::after { display: none; }
  .tb-right { flex-wrap: wrap; gap: 6px; }
  .fresh { min-width: 0; width: 100%; }
  #theme-btn, #pause { min-width: 0; }
  .ribbon { padding: 7px 12px; }
  .zone, .sub-zone, .rail-sec { padding: 12px; }
  .delta-strip { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .delta-cell { border-bottom: 1px solid var(--line); }
  .planes-grid, .v2-kpis, .impact-grid, .portal-mini-grid { grid-template-columns: minmax(0, 1fr); }
  .banner .items li { grid-template-columns: minmax(0, 1fr); }
  .row-actions { justify-content: flex-start; }
  .l-head { display: none; }
  .l-cols { grid-template-columns: minmax(0, 1fr) auto; gap: 5px 10px; }
  .l-row .seg-cell { grid-column: 1 / -1; }
  .l-row .counts-cell, .l-row .reach-cell, .l-row .spark { display: none; }
  .waffle-wrap { grid-template-columns: minmax(0, 1fr); }
  .metrics-7 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .sys-dl > div { grid-template-columns: minmax(0, 1fr); }
  .swim-desktop { display: none; }
  .swim-mobile-list { display: grid; gap: 6px; }
  .roster-table th:nth-child(2), .roster-table td:nth-child(2),
  .roster-table th:nth-child(4), .roster-table td:nth-child(4) { display: none; }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { transition-duration: 0s !important; animation-duration: 0s !important; }
}
</style>
</head>
<body>
<a class="skip-link" href="#main">Skip to main content</a>

<div class="topbar-wrap">
  <header class="topbar">
    <div class="tb-left">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true"><svg class="i" viewBox="0 0 16 16"><path d="M2.5 11.5L6 7l3 2.5L13.5 4"/></svg></span>
        <h1>Research Ops</h1>
        <p id="archive">Family Archive</p>
      </div>
      <nav aria-label="Dashboard navigation">
        <div class="tabs" id="live-tabs" role="tablist" aria-label="Live Ops views">
          <span class="sr">Live Ops</span>
          <button type="button" class="tab" role="tab" id="tab-today" data-view="today" aria-controls="view-today" aria-selected="true" tabindex="0">Today <kbd>1</kbd></button>
          <button type="button" class="tab" role="tab" id="tab-ops" data-view="ops" aria-controls="view-ops" aria-selected="false" tabindex="-1">Operations <kbd>2</kbd></button>
          <button type="button" class="tab" role="tab" id="tab-explore" data-view="explore" aria-controls="view-explore" aria-selected="false" tabindex="-1">Explore <kbd>3</kbd></button>
          <span class="nav-sep" aria-hidden="true"></span>
          <a class="mode-link" id="mode-results" href="/results" aria-current="false">Run Results</a>
        </div>
        <a class="sr" id="mode-live" href="/" aria-current="page">Live Ops</a>
      </nav>
    </div>

    <div class="tb-right">
      <button type="button" class="cmd-trigger" id="cmdk-btn" title="Open command palette (⌘K)">
        <span>Jump to worker, portal, line…</span>
        <kbd>⌘K</kbd>
      </button>
      <span class="fresh" id="fresh-wrap" title="Live polling freshness"><span class="dot off" id="dot" aria-hidden="true"></span><span class="num" id="fresh">Connecting…</span></span>
      <button type="button" class="btn" id="theme-btn" title="Switch color theme">Theme</button>
      <button type="button" class="btn" id="pause"></button>
      <button type="button" class="btn" id="refresh" title="Refresh all feeds (R)">
        <svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 1.8v3h-3"/></svg>Refresh
      </button>
    </div>
  </header>
</div>

<div id="status-ribbon"></div>

<div class="chrome-strip">
  <div class="offline" id="offline" role="status" hidden>
    <span class="offline-left">
      <svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 2l12 12M5 7.6a5 5 0 0 1 1.6-1M9.6 6.7A5 5 0 0 1 11 7.6M2.6 5.2a8.6 8.6 0 0 1 1.7-1.1M7 3.2a8.6 8.6 0 0 1 6.4 2M8 11.5h.01"/></svg>
      <span id="offline-text"></span>
    </span>
    <button type="button" class="btn" id="offline-retry">Retry now</button>
  </div>
  <p class="sr" id="announce" aria-live="polite"></p>
  <div id="feed-notice"></div>
  <div id="filter-bar"></div>
  <div id="banner"></div>
  <div id="results-callout"></div>
</div>

<div class="wb-shell" id="wb-shell">
  <main id="main" class="wb-main" tabindex="-1">
    <div id="view-today" class="view-pane" role="tabpanel" aria-labelledby="tab-today">
      <div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
    </div>
    <div id="view-ops" class="view-pane" role="tabpanel" aria-labelledby="tab-ops" hidden>
      <div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
    </div>
    <div id="view-explore" class="view-pane" role="tabpanel" aria-labelledby="tab-explore" hidden>
      <div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
    </div>
    <div id="view-results" class="view-pane" hidden>
      <div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
    </div>
  </main>

  <aside class="wb-rail" id="wb-rail" aria-label="Triage and capacity rail">
    <div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
  </aside>
</div>

<div class="drawer-backdrop" id="drawer-backdrop" aria-hidden="true"></div>
<aside class="drawer" id="inspector-drawer" aria-label="Contextual inspector" aria-hidden="true"></aside>

<dialog class="cmdk" id="cmdk-dialog" aria-label="Quick jump command palette">
  <div class="cmdk-top">
    <svg class="i muted" viewBox="0 0 16 16" aria-hidden="true"><path d="M7 12a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM14 14l-3.2-3.2"/></svg>
    <input class="cmdk-input" id="cmdk-input" type="search" autocomplete="off" spellcheck="false" placeholder="Jump to view, active worker, portal, branch, or run…">
    <button type="button" class="pill-btn" id="cmdk-close">Esc</button>
  </div>
  <div class="cmdk-list" id="cmdk-list" role="listbox"></div>
  <div class="cmdk-foot">
    <span>↑↓ navigate · Enter select · Esc close</span>
    <span class="num">Shortcuts: 1–4 views · R refresh · ⌘K search</span>
  </div>
</dialog>

<script>
(() => {
'use strict';

const POLL_MS = 10000;
const BG_POLL_MS = 60000;
const TIMEOUT_MS = 9000;
const UPGRADE_PAGE = 15;
const DELTA_PAGE = 25;
const $ = id => document.getElementById(id);

/* ---------- Safe HTML escaping & sanitization ---------- */
const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
function escapeHtml(v) { return String(v == null ? '' : v).replace(/[&<>"']/g, c => ESC[c]); }
class Safe { constructor(s) { this.s = s; } }
function out(v) {
  if (v == null || v === true || v === false) return '';
  if (Array.isArray(v)) return v.map(out).join('');
  return v instanceof Safe ? v.s : escapeHtml(v);
}
function h(parts, ...vals) {
  let s = parts[0];
  for (let i = 0; i < vals.length; i++) s += out(vals[i]) + parts[i + 1];
  return new Safe(s);
}
function safeUrl(u) {
  if (!u) return '';
  try {
    const raw = String(u).trim();
    const url = new URL(/^[a-z][a-z0-9+.-]*:/i.test(raw) ? raw : 'https://' + raw);
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return '';
    url.username = '';
    url.password = '';
    return url.href;
  } catch (e) { return ''; }
}
function safeColor(c, fallback) {
  const s = String(c || '').trim();
  if (/^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(s)) return s;
  if (/^var\(--[a-z0-9-]+\)$/i.test(s)) return s;
  return fallback || 'var(--brass)';
}
function safeSection(label, fn) {
  try { return fn(); }
  catch (err) {
    console.error('render error in ' + label, err);
    return h`<section class="zone"><div class="err-box"><strong>Display error in ${label}:</strong> ${String(err && err.message ? err.message : err)}</div></section>`;
  }
}

/* ---------- Keyed DOM patcher (deletes stale keys first; preserves focus & user disclosures) ---------- */
const keyOf = n => (n.nodeType === 1 ? n.getAttribute('data-key') : null);
const alike = (a, b) => a.nodeType === b.nodeType && a.nodeName === b.nodeName && keyOf(a) === keyOf(b);

function patch(a, b) {
  if (a.nodeType !== 1) {
    if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue;
    return;
  }
  const isDetails = a.nodeName === 'DETAILS';
  const dKey = isDetails ? a.getAttribute('data-key') : null;
  const userToggled = isDetails && dKey && Object.prototype.hasOwnProperty.call(state.detailsOpen, dKey);

  for (const at of [...b.attributes]) {
    if (isDetails && at.name === 'open') continue;
    if (a.nodeName === 'INPUT' && at.name === 'value' && document.activeElement === a) continue;
    if (a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value);
  }
  for (const at of [...a.attributes]) {
    if (isDetails && at.name === 'open') continue;
    if (!b.hasAttribute(at.name)) a.removeAttribute(at.name);
  }
  if (isDetails) {
    const wantOpen = userToggled ? Boolean(state.detailsOpen[dKey]) : b.hasAttribute('open');
    if (wantOpen && !a.hasAttribute('open')) a.setAttribute('open', '');
    else if (!wantOpen && a.hasAttribute('open')) a.removeAttribute('open');
  }
  sync(a, b);
}

function sync(from, to) {
  const want = [...to.childNodes];
  const wantKeys = new Set();
  for (const n of want) {
    const k = keyOf(n);
    if (k !== null) wantKeys.add(k);
  }
  for (const cur of [...from.childNodes]) {
    const k = keyOf(cur);
    if (k !== null && !wantKeys.has(k)) from.removeChild(cur);
  }
  const keyMap = new Map();
  for (const cur of from.childNodes) {
    const k = keyOf(cur);
    if (k !== null) keyMap.set(k, cur);
  }
  want.forEach((n, i) => {
    const cur = from.childNodes[i];
    if (!cur) { from.appendChild(n); return; }
    if (alike(cur, n)) { patch(cur, n); return; }
    const nk = keyOf(n);
    if (nk !== null && keyMap.has(nk)) {
      const m = keyMap.get(nk);
      if (alike(m, n)) {
        if (m !== cur) from.insertBefore(m, cur);
        patch(m, n);
        return;
      }
    }
    if (nk !== null) { from.insertBefore(n, cur); return; }
    from.replaceChild(n, cur);
  });
  while (from.childNodes.length > want.length) from.removeChild(from.lastChild);
}

const lastHtml = {};
function paint(id, safe) {
  const el = $(id);
  if (!el || lastHtml[id] === safe.s) return;
  const t = document.createElement('template');
  t.innerHTML = safe.s;
  sync(el, t.content);
  lastHtml[id] = safe.s;
}

/* ---------- Storage & Formatters ---------- */
function readPref(k, fallback) {
  try { return localStorage.getItem(k) || fallback; } catch (e) { return fallback; }
}
function writePref(k, v) {
  try { localStorage.setItem(k, v); } catch (e) { /* restricted storage */ }
}

const nf = new Intl.NumberFormat('en-US');
const cf = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 });
const fTime = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit' });
const fDay = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' });
const fDayTime = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
const num = v => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));
const list = v => (Array.isArray(v) ? v.filter(x => x !== null && x !== undefined) : []);
const obj = v => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});
const int = v => { const n = num(v); return n === null ? '–' : nf.format(Math.round(n)); };
const compact = v => { const n = num(v); return n === null ? '–' : cf.format(n); };
const pct = v => { const n = num(v); return n === null ? '–' : n.toFixed(1) + '%'; };
const plural = (n, one, many) => nf.format(n) + ' ' + (n === 1 ? one : many || one + 's');
const cap = s => { s = String(s || ''); return s.charAt(0).toUpperCase() + s.slice(1); };
function delta(v) {
  const n = num(v);
  if (n === null) return '–';
  return n > 0 ? '+' + nf.format(n) : n < 0 ? '−' + nf.format(-n) : '0';
}
function toDate(v) {
  if (!v) return null;
  let s = String(v).trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) s += 'T12:00:00';
  else s = s.replace(/^(\d{4}-\d{2}-\d{2}) (?=\d)/, '$1T');
  const d = new Date(s);
  return isNaN(d) ? null : d;
}
function when(v) {
  const d = toDate(v);
  if (!d) return '';
  return d.toDateString() === new Date().toDateString() ? fTime.format(d) : fDayTime.format(d);
}
const day = v => { const d = toDate(v); return d ? fDay.format(d) : ''; };
function dur(mins) {
  const n = num(mins);
  if (n === null) return '–';
  const t = Math.max(0, Math.floor(Math.abs(n)));
  if (t < 1) return '<1m';
  const d = Math.floor(t / 1440), hr = Math.floor((t % 1440) / 60), m = t % 60;
  if (d) return d + 'd ' + hr + 'h';
  return hr ? hr + 'h ' + m + 'm' : m + 'm';
}
function ownerFull(v) {
  const s = String(v || '').trim();
  if (/^(antigravity|agy|antigravity_browser|built-?in)$/i.test(s)) return 'Antigravity browser pane (separate cookies from desktop Chrome)';
  if (/^codex([ _-]?chrome)?$/i.test(s)) return 'Codex Chrome';
  if (/^(desktop([ _-]?chrome)?|chrome)$/i.test(s)) return 'Desktop Chrome';
  return cap(s);
}
function ownerCompact(v, fullLabel) {
  const raw = String(fullLabel || ownerFull(v) || '');
  if (/antigravity/i.test(raw)) return { short: 'Antigravity pane', note: 'Separate cookies' };
  if (/codex/i.test(raw)) return { short: 'Codex Chrome', note: '' };
  if (/desktop/i.test(raw)) return { short: 'Desktop Chrome', note: '' };
  return { short: raw || 'Browser', note: '' };
}
function cleanTaskLabel(raw) {
  const s = String(raw || '').trim();
  if (!s) return { text: 'Active research task', full: '' };
  const cleaned = s.replace(/\/[^\s]+\/research\/contributions\/([A-Za-z0-9._-]+)/g, '$1')
    .replace(/\/Users\/[^\s/]+\/[^\s]+\/([A-Za-z0-9._-]+)/g, '$1');
  return { text: cleaned, full: cleaned !== s ? s : '' };
}
function cleanNoteText(raw, leadLabel) {
  let s = String(raw || '').replace(/\.{3}/g, '…').trim();
  if (leadLabel) {
    const escLead = leadLabel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    s = s.replace(new RegExp('^' + escLead + '\\s*[:\\-–—]?\\s*', 'i'), '');
  }
  return s;
}
function truncWord(s, maxLen) {
  const str = String(s || '');
  if (str.length <= maxLen) return str;
  const cut = str.slice(0, maxLen - 1);
  const sp = cut.lastIndexOf(' ');
  return (sp > maxLen * 0.6 ? cut.slice(0, sp) : cut).replace(/[,;:\s]+$/, '') + '…';
}

const PATHS = {
  check: 'M3 8.5l3.3 3.3L13 4.8',
  alert: 'M8 2.2L14.3 13.3H1.7zM8 6.5v3M8 11.4h.01',
  hand: 'M8 1.8a6.2 6.2 0 1 0 0 12.4A6.2 6.2 0 0 0 8 1.8zM8 4.8v3.8M8 11.2h.01',
  ext: 'M6 3.5H3.5v9h9V10M9 2.5h4.5V7M13.3 2.7L7.5 8.5',
  chev: 'M6 3.5L10.5 8 6 12.5',
  pause: 'M5.5 3.5v9M10.5 3.5v9',
  play: 'M5 3.2l7.5 4.8L5 12.8z',
  x: 'M4 4l8 8M12 4l-8 8'
};
const icon = name => h`<svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="${PATHS[name]}"/></svg>`;
const tag = (text, tone, title) => h`<span class="tag ${tone || ''}" ${title ? h`title="${title}"` : ''}>${text}</span>`;

function inline(t) {
  return new Safe(escapeHtml(t)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, '$1<em>$2</em>'));
}
function markdown(src) {
  const lines = String(src || '').replace(/\r/g, '').split('\n');
  const blocks = [];
  const cells = l => l.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());
  const isBullet = l => /^\s*[-*]\s+/.test(l);
  const isNumber = l => /^\s*\d+[.)]\s+/.test(l);
  const isBlock = l => !l.trim() || isBullet(l) || isNumber(l) || /^#{1,6}\s/.test(l) || /^\s*(\||```)/.test(l) || /^\s*-{3,}\s*$/.test(l);
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (!l.trim()) { i++; continue; }
    if (/^\s*```/.test(l)) {
      const buf = []; i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      blocks.push(h`<pre>${buf.join('\n')}</pre>`);
    } else if (/^\s*-{3,}\s*$/.test(l)) { blocks.push(h`<hr>`); i++; }
    else if (/^#{1,6}\s/.test(l)) { blocks.push(h`<h3>${inline(l.replace(/^#+\s*/, ''))}</h3>`); i++; }
    else if (/^\s*\|/.test(l)) {
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(cells(lines[i++]));
      const body = rows.filter(r => !r.every(c => /^:?-+:?$/.test(c)));
      const head = body.length < rows.length ? body.shift() : null;
      blocks.push(h`<div class="scroll" tabindex="0"><table>${head && h`<thead><tr>${head.map(c => h`<th>${inline(c)}</th>`)}</tr></thead>`}<tbody>${body.map(r => h`<tr>${r.map(c => h`<td>${inline(c)}</td>`)}</tr>`)}</tbody></table></div>`);
    } else if (isBullet(l) || isNumber(l)) {
      const same = isBullet(l) ? isBullet : isNumber;
      const items = [];
      while (i < lines.length && same(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+[.)])\s+/, ''));
      const lis = items.map(t => h`<li>${inline(t)}</li>`);
      blocks.push(same === isBullet ? h`<ul>${lis}</ul>` : h`<ol>${lis}</ol>`);
    } else {
      const buf = [lines[i++]];
      while (i < lines.length && !isBlock(lines[i])) buf.push(lines[i++]);
      blocks.push(h`<p>${inline(buf.join(' '))}</p>`);
    }
  }
  return blocks;
}

/* ---------- App State ---------- */
const state = {
  mode: location.pathname.replace(/\/+$/, '') === '/results' ? 'results' : 'live',
  view: 'today',
  selectedLine: null,
  selectedWorld: null,
  fanSide: null,
  campaignScope: 'runs',
  velCohort: 'all',
  swimHours: 12,
  pinnedRun: null,
  defaultRun: null,
  pinnedSwimTip: '',
  pinnedCampTip: '',
  inspector: null, // { type: 'thread'|'portal'|'line'|'note', id: string }
  cmdkQuery: '',
  cmdkIdx: 0,
  status: null,
  viz: null,
  vizVersion: null,
  resultsData: null,
  resultsRun: null,
  deltaFilter: '',
  upgradeFilter: 'all',
  upgradeLimit: UPGRADE_PAGE,
  deltaLimit: DELTA_PAGE,
  detailsOpen: {},
  ackState: {},
  notice: '',
  feeds: {
    status: { okAt: 0, stamp: '', error: '', seq: 0, ctl: null },
    viz: { okAt: 0, stamp: '', error: '', seq: 0, ctl: null, inflight: null },
    results: { okAt: 0, stamp: '', error: '', seq: 0, ctl: null }
  },
  paused: false,
  said: '',
  theme: readPref('ops_theme', 'auto')
};

function applyTheme() {
  const root = document.documentElement;
  if (state.theme === 'dark' || state.theme === 'light') root.setAttribute('data-theme', state.theme);
  else root.removeAttribute('data-theme');
  const lbl = state.theme === 'auto' ? 'Auto' : state.theme === 'dark' ? 'Dark' : 'Light';
  if ($('theme-btn').textContent !== lbl) $('theme-btn').textContent = lbl;
}
function parseHash() {
  const raw = (location.hash || '').replace(/^#/, '');
  if (!raw) return;
  const parts = raw.split('&');
  if (['today', 'ops', 'explore'].includes(parts[0])) state.view = parts[0];
  let foundLine = null;
  for (const p of parts) {
    if (p.startsWith('line=')) {
      try { foundLine = decodeURIComponent(p.slice(5)) || null; }
      catch (e) { foundLine = null; }
    }
  }
  state.selectedLine = foundLine;
}
function parseResultsQuery() {
  try {
    const sp = new URLSearchParams(location.search || '');
    state.resultsRun = sp.get('run') || null;
    state.deltaFilter = sp.get('q') || '';
  } catch (e) { /* ignore malformed search */ }
}
function liveHash() {
  return '#' + state.view + (state.selectedLine ? '&line=' + encodeURIComponent(state.selectedLine) : '');
}
function writeHash() {
  if (state.mode !== 'live') return;
  const hStr = liveHash();
  if (location.hash !== hStr) history.replaceState(null, '', hStr);
}
function resultsUrl() {
  const sp = new URLSearchParams();
  if (state.resultsRun) sp.set('run', state.resultsRun);
  if ((state.deltaFilter || '').trim()) sp.set('q', state.deltaFilter.trim());
  const qs = sp.toString();
  return '/results' + (qs ? '?' + qs : '');
}
function writeResultsQuery() {
  if (state.mode !== 'results') return;
  const target = resultsUrl();
  if ((location.pathname + location.search) !== target) history.replaceState(null, '', target);
}
function syncNavAria() {
  const isRes = state.mode === 'results';
  const showRail = !isRes && (state.view === 'today' || state.view === 'ops');
  $('wb-shell').classList.toggle('full-width', !showRail);
  $('wb-rail').hidden = !showRail;
  $('mode-live').setAttribute('aria-current', isRes ? 'false' : 'page');
  $('mode-results').setAttribute('aria-current', isRes ? 'page' : 'false');
  for (const name of ['today', 'ops', 'explore']) {
    const active = !isRes && name === state.view;
    const tab = $('tab-' + name);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
    tab.setAttribute('tabindex', active || (isRes && name === 'today') ? '0' : '-1');
    $('view-' + name).hidden = !active;
  }
  $('view-results').hidden = !isRes;
}
function setMode(m, push, scrollTop) {
  state.mode = m === 'results' ? 'results' : 'live';
  const targetUrl = state.mode === 'results' ? resultsUrl() : '/' + (state.view !== 'today' || state.selectedLine ? liveHash() : '');
  if (push && (location.pathname + location.search + location.hash) !== targetUrl) history.pushState(null, '', targetUrl);
  syncNavAria();
  if (state.mode === 'results') loadResults(false);
  if (scrollTop) window.scrollTo({ top: 0, behavior: 'auto' });
  renderAll();
}
function setView(v, opts) {
  if (!['today', 'ops', 'explore'].includes(v)) return;
  const changed = state.view !== v || state.mode !== 'live';
  state.view = v;
  if (state.mode !== 'live') setMode('live', true, false);
  else {
    writeHash();
    syncNavAria();
    renderAll();
  }
  if (opts && opts.targetKey) {
    requestAnimationFrame(() => {
      const target = document.querySelector(`[data-key="${opts.targetKey}"]`);
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  } else if (changed) {
    window.scrollTo({ top: 0, behavior: 'auto' });
  }
}
function toggleLine(lineId) {
  state.selectedLine = state.selectedLine === lineId ? null : lineId;
  writeHash();
  renderAll();
}
function openInspector(type, id) {
  state.inspector = { type, id };
  renderInspector();
  $('drawer-backdrop').classList.add('open');
  $('inspector-drawer').classList.add('open');
  $('inspector-drawer').setAttribute('aria-hidden', 'false');
  const closeBtn = $('inspector-close');
  if (closeBtn) closeBtn.focus();
}
function closeInspector() {
  state.inspector = null;
  $('drawer-backdrop').classList.remove('open');
  $('inspector-drawer').classList.remove('open');
  $('inspector-drawer').setAttribute('aria-hidden', 'true');
  renderAll();
}

/* ---------- Inline SVG Helpers ---------- */
function svgSpark(vals, colorVar) {
  const arr = list(vals).map(Number).filter(Number.isFinite);
  if (arr.length < 2) return h``;
  const lo = Math.min(...arr), hi = Math.max(...arr), span = hi - lo || 1;
  const W = 40, H = 16, pad = 2;
  const pts = arr.map((v, i) => {
    const x = pad + (i / (arr.length - 1)) * (W - pad * 2);
    const y = H - pad - ((v - lo) / span) * (H - pad * 2);
    return x.toFixed(1) + ',' + y.toFixed(1);
  });
  const last = pts[pts.length - 1].split(',');
  return h`<svg class="spark" viewBox="0 0 ${W} ${H}" aria-hidden="true">
    <polyline fill="none" stroke="${colorVar || 'var(--brass)'}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" points="${pts.join(' ')}"/>
    <circle cx="${last[0]}" cy="${last[1]}" r="2" fill="${colorVar || 'var(--brass)'}"/>
  </svg>`;
}
function discGlyph(kind, impact) {
  const k = String(kind || '').toLowerCase();
  const imp = String(impact || '').toLowerCase();
  if (k === 'wall') return h`<svg class="disc-glyph" viewBox="0 0 14 14" aria-hidden="true"><rect x="4" y="2" width="6" height="10" rx="1" fill="var(--ink-3)"/></svg>`;
  if (k === 'portrait' || imp === 'portrait') return h`<svg class="disc-glyph" viewBox="0 0 14 14" aria-hidden="true"><rect x="2.5" y="2.5" width="9" height="9" rx="1.5" fill="var(--adoptive)"/></svg>`;
  if (imp === 'major' || k === 'breakthrough') return h`<svg class="disc-glyph" viewBox="0 0 14 14" aria-hidden="true"><polygon points="7,1.5 12.5,7 7,12.5 1.5,7" fill="var(--brass)"/></svg>`;
  return h`<svg class="disc-glyph" viewBox="0 0 14 14" aria-hidden="true"><circle cx="7" cy="7" r="4" fill="var(--sage)"/></svg>`;
}
const portalTone = s => {
  s = String(s || '').toLowerCase();
  if (/auth_expired|login_expired/.test(s)) return 'red';
  if (/turnstile|bot|cooldown|rate|429|block|recheck|stale/.test(s)) return 'amber';
  return /^(ok|healthy|active)$/.test(s) ? 'sage' : '';
};
function perspLabel(lin, sideId) {
  const found = list(lin && lin.perspectives).find(p => p.id === sideId);
  return found ? found.label : cap(sideId || 'Primary');
}

/* ---------- Full-Bleed Status Ribbon & Intervention Banner ---------- */
function renderStatusRibbon(st, vz) {
  if (!st) return h``;
  const b = obj(st.banner), r = obj(st.run), q = obj(r.queue), fl = obj(st.fleet);
  const bState = ['all_clear', 'warning', 'action_needed'].includes(b.state) ? b.state : 'unknown';
  const wave = num(r.wave);
  const phase = String(r.phase || (r.active ? 'research' : 'idle')).toLowerCase();
  const threads = num(fl.running_count) ?? list(fl.threads).length;
  const actAge = num(r.last_activity_age_minutes);
  const rem = num(r.remaining_minutes);
  const qAct = num(q.unintegrated_actionable), actLim = num(q.actionable_limit) || 20;
  const overBp = q.over_backpressure === true || (qAct !== null && qAct >= actLim);
  const ar = obj(vz && vz.archion_runway);

  const endLabel = r.planned_end_local_label ? String(r.planned_end_local_label) : '';
  const runParts = [
    wave !== null && wave > 0 ? 'Wave ' + int(wave) : cap(phase),
    r.active ? 'Running' : cap(phase),
    r.elapsed_minutes != null ? dur(r.elapsed_minutes) + ' elapsed' : '',
    r.clock_mode === 'timed' && rem !== null
      ? (rem < 0
          ? 'Overdue ' + dur(rem) + (endLabel ? ' (target ' + endLabel + ')' : '')
          : dur(rem) + ' left' + (endLabel ? ' (ends ' + endLabel + ')' : ''))
      : '',
    actAge !== null ? 'activity ' + dur(actAge) + ' ago' : ''
  ].filter(Boolean);

  return h`<div class="ribbon ${bState}">
    <div class="rib-left">
      <span class="rib-status ${bState}">
        <span class="dot ${bState === 'all_clear' ? 'pulse' : bState === 'action_needed' ? 'red' : bState === 'warning' ? 'amber' : 'off'}" aria-hidden="true"></span>
        ${b.headline || 'Status not reported'}
      </span>
      <span class="rib-div" aria-hidden="true"></span>
      <span class="num quiet">${runParts.join(' · ')}</span>
    </div>
    <div class="rib-right">
      <span class="rib-chip num">${plural(threads, 'active thread')}</span>
      ${qAct === null
        ? h`<span class="rib-chip">Queue unavailable</span>`
        : overBp
          ? h`<span class="rib-chip amber num">Backpressure ${int(qAct)}/${actLim}</span>`
          : h`<span class="rib-chip num">Queue ${int(qAct)}/${actLim}</span>`}
      ${ar && ar.days_remaining != null && h`<span class="rib-chip ${ar.days_remaining <= 7 ? 'brass' : ''} num">Archion ${int(ar.days_remaining)}d left</span>`}
    </div>
  </div>`;
}

function viewFeedNotice() {
  const msgs = [];
  if (state.notice) msgs.push(state.notice);
  if (state.feeds.viz.error && state.mode === 'live') msgs.push('Visualizations feed (' + state.feeds.viz.error + ')' + (state.feeds.viz.stamp ? ' — showing reading from ' + state.feeds.viz.stamp : ''));
  if (state.feeds.results.error && state.mode === 'results') msgs.push('Results feed (' + state.feeds.results.error + ')' + (state.feeds.results.stamp ? ' — showing reading from ' + state.feeds.results.stamp : ''));
  if (!msgs.length) return h``;
  return h`<div class="feed-note" role="status">
    <span>${msgs.join(' · ')}</span>
    <button type="button" class="pill-btn" data-dismiss-notice="1">${icon('x')}Dismiss</button>
  </div>`;
}

function viewBanner(b) {
  const st = ['all_clear', 'warning', 'action_needed'].includes(b.state) ? b.state : 'unknown';
  const items = list(b.items);
  // All clear with 0 items is already elevated in the top telemetry ribbon
  if (st === 'all_clear' && items.length === 0) return h``;
  const actionItems = items.filter(it => it.severity !== 'info');
  const infoItems = items.filter(it => it.severity === 'info');
  const showGroups = actionItems.length > 0 && infoItems.length > 0;
  const renderItem = it => {
    const url = safeUrl(it.url);
    const isInfo = it.severity === 'info';
    const signIn = /auth|login|sign/i.test(it.kind || '') && it.kind !== 'signin_reported';
    const who = it.owner_label || (it.owner ? ownerFull(it.owner) : '');
    const meta = [who && !isInfo && 'Browser: ' + who, it.age_label].filter(Boolean).join(' · ');
    const badgeTxt = it.badge || (it.kind === 'signin_reported' ? 'Sign-in reported' : 'No action needed · Auto-retry');
    const ackSt = it.origin ? state.ackState[it.origin] : null;
    const ackLabel = ackSt === 'saving' ? 'Saving…' : ackSt === 'error' ? 'Retry acknowledgement' : 'I signed in — recheck';
    return h`<li class="${isInfo ? 'info-row' : ''}" data-key="${(it.kind || '') + '|' + (it.title || '')}"><div>
      <strong>${it.title || 'Action needed'}</strong>${isInfo && h` `}${isInfo && tag(badgeTxt, it.kind === 'signin_reported' ? 'sage' : 'line')}${it.detail && h`<p class="small">${it.detail}</p>`}${meta && h`<p class="small muted num">${meta}</p>`}
    </div>${!isInfo && (url || (signIn && it.origin)) && h`<div class="row-actions">
      ${signIn && it.origin && h`<button type="button" class="btn" data-ack-signin="${it.origin}" ${ackSt === 'saving' ? h`disabled` : ''}>${ackLabel}</button>`}
      ${url && h`<a class="go" href="${url}" target="_blank" rel="noopener">${signIn ? 'Sign in' : 'Open'} at ${new URL(url).hostname.replace(/^www\./, '')}${icon('ext')}</a>`}
    </div>`}</li>`;
  };
  const dupTitle = items.length === 1 && b.headline && items[0].title === b.headline;
  return h`<div class="banner ${st}">
    <div class="banner-top">${icon({ all_clear: 'check', warning: 'alert' }[st] || 'hand')}
      <div>${!dupTitle && h`<h2>${b.headline || 'Status not reported'}</h2>`}${b.subline && h`<p class="small ${dupTitle ? '' : 'quiet'}">${b.subline}</p>`}</div>
    </div>
    ${showGroups ? h`
      <div class="small muted" style="margin-top:9px;font-weight:600;">Needs your action (${actionItems.length})</div>
      <ul class="items" style="margin-top:3px;">${actionItems.map(renderItem)}</ul>
      <div class="small muted" style="margin-top:9px;font-weight:600;">Recovering automatically (${infoItems.length})</div>
      <ul class="items" style="margin-top:3px;">${infoItems.map(renderItem)}</ul>
    ` : items.length > 0 && h`<ul class="items">${items.map(renderItem)}</ul>`}
  </div>`;
}

function viewResultsCallout(st) {
  if (state.mode === 'results' || !st || !st.run) return h``;
  const r = obj(st.run);
  const portals = list(st.portals);
  const anyPortalActive = portals.some(p => p && p.active_session);
  const activeLeases = list(obj(st.agents).active_leases);
  const sg = obj(obj(st.system).sleep_guard);
  const sgActiveForRun = Boolean(sg.active && (!r.run_id || !sg.run_id || String(sg.run_id).toLowerCase() === String(r.run_id).toLowerCase()));
  const activePhases = new Set(['research', 'preflight', 'verify', 'integrate', 'closeout']);
  const phase = String(r.phase || '').toLowerCase();
  const isFinished = r.finished === true && !r.active && !activePhases.has(phase) && !anyPortalActive && activeLeases.length === 0 && !sgActiveForRun;
  if (!isFinished) return h``;
  const label = r.run_id ? `Run ${r.run_id} is ${phase === 'completed' ? 'complete' : 'idle'}` : 'Latest run results available';
  return h`<div class="results-callout" data-key="results-callout">
    <span><strong>${label}</strong> — view new ancestors, breakthroughs, proof upgrades, and merged deltas.</span>
    <a href="/results" data-nav-results="1">View Run Results →</a>
  </div>`;
}

function viewFilterBar() {
  if (!state.selectedLine || !state.viz) return h``;
  const lin = obj(state.viz.lineage);
  const all = [...list(lin.bio_lines), ...list(lin.priority_lines)];
  const ln = all.find(x => x.id === state.selectedLine);
  if (!ln) return h``;
  const kinLbl = ln.kinship === 'biological' ? (perspLabel(lin, ln.side) + ' · Biological') : cap(String(ln.kinship || 'priority').replace(/_/g, ' '));
  return h`<div class="filter-strip">
    <div>Focusing on <strong>${ln.short_name || ln.name}</strong> <span class="quiet">(${kinLbl} · <span class="num">${int(ln.ancestors)}</span> ancestors · <span class="num">${int(ln.open_leaves)}</span> open)</span></div>
    <button type="button" class="pill-btn" id="clear-line-filter">${icon('x')}Clear filter</button>
  </div>`;
}

/* ---------- Persistent Right-Hand Triage & Capacity Rail ---------- */
function renderRail(st, vz) {
  if (!st) return h`<div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div></div>`;
  const r = obj(st.run), q = obj(r.queue), sys = obj(st.system);
  const qAct = num(q.unintegrated_actionable), qSing = num(q.singletons), qHeld = num(q.held_for_review);
  const actLim = num(q.actionable_limit) || 20, singLim = num(q.singleton_limit) || 8;
  const overBp = q.over_backpressure === true || (qAct !== null && qAct >= actLim);
  const actMax = Math.max(actLim * 1.4, qAct || 0, 24);
  const provs = list(sys.providers);
  const portals = list(st.portals);
  const discNotes = list(vz && vz.discoveries && vz.discoveries.notes);
  const filtNotes = state.selectedLine ? discNotes.filter(n => n.matched_line_id === state.selectedLine) : discNotes;

  const occSec = h`<section class="rail-sec" data-key="rail-occ">
    <div class="rail-head">
      <span class="rail-title">Triage &amp; OCC Queue</span>
      ${qAct === null ? tag('Unavailable', 'line') : overBp ? tag('Drain recommended', 'amber') : tag('Nominal', 'sage')}
    </div>
    <div class="q-box ${overBp ? 'warn' : ''}">
      ${qAct === null ? h`<p class="small muted">Queue telemetry unavailable.</p>` : h`
        <div class="q-row">
          <strong>Actionable staged</strong>
          <span class="num"><strong class="${overBp ? 't-amber' : ''}">${int(qAct)}</strong> <span class="muted">/ ${actLim}</span></span>
        </div>
        <div class="b-track">
          <div class="b-fill ${overBp ? 'hot' : ''}" style="width:${Math.min(100, (qAct / actMax) * 100).toFixed(1)}%"></div>
          <span class="b-tick amber" style="left:${((actLim / actMax) * 100).toFixed(1)}%" title="Backpressure limit: ${actLim}"></span>
        </div>
        <div class="q-row small muted" style="margin-top:8px;">
          <span class="num">${int(qSing)} / ${singLim} singletons</span>
          <span class="num">${int(qHeld)} awaiting review</span>
        </div>
      `}
    </div>
  </section>`;

  const quotaSec = h`<section class="rail-sec" data-key="rail-quotas">
    <div class="rail-head">
      <span class="rail-title">AI Provider Quotas</span>
      <span class="small muted">80% soft · 90% cap</span>
    </div>
    <div class="quota-list">${provs.map(v => {
      const used = num(v.used_pct);
      const metered = v.metered === true && used !== null;
      const fillCls = !metered ? 'unmetered' : used >= 90 ? 'over' : used >= 80 ? 'hot' : '';
      const paceDelta = num(v.pace_delta_pct);
      const winLbl = v.window_label && v.window_label !== 'metered' ? v.window_label : (metered ? 'metered' : 'unmetered');
      const unsplit = num(v.unsplit_tokens_5h) || num(v.tokens_unsplit_5h) || ((num(v.tokens_5h) && !num(v.fresh_in_5h) && !num(v.output_5h)) ? num(v.tokens_5h) : null);
      return h`<div class="quota-item" data-key="rprov-${v.name}">
        <div class="quota-top">
          <span><strong>${cap(v.name)}</strong> <span class="small muted">${winLbl}</span></span>
          <span class="num ${metered && used >= 90 ? 't-red' : metered && used >= 80 ? 't-amber' : ''}">${metered ? Math.round(used) + '%' : 'Best-effort'}</span>
        </div>
        <div class="b-track" style="margin-top:2px;">
          <div class="b-fill ${fillCls}" style="width:${metered ? Math.min(100, used).toFixed(1) : 100}%"></div>
          ${metered && h`<span class="b-tick amber" style="left:80%" title="80% soft"></span><span class="b-tick red" style="left:90%" title="90% hard"></span>`}
        </div>
        <div class="quota-sub num">
          <span>5h: ${int(v.turns_5h)}t · ${compact(v.fresh_in_5h)}/${compact(v.output_5h)}${unsplit ? ' +' + compact(unsplit) : ''}</span>
          <span>${paceDelta !== null ? 'pace ' + delta(Math.round(paceDelta)) + '%' : (v.resets_at ? when(v.resets_at) : '')}</span>
        </div>
      </div>`;
    })}</div>
  </section>`;

  const portalSec = h`<section class="rail-sec" data-key="rail-portals">
    <div class="rail-head">
      <span class="rail-title">Portal Budgets</span>
      <span class="small muted">Click to inspect</span>
    </div>
    <div class="portal-mini-grid">${portals.map(p => {
      const tone = portalTone(p.status);
      const u = num(p.usage_last_hour) || 0, m = num(p.max_queries_per_hour);
      const ratio = m && m > 0 ? Math.min(1, u / m) : 0;
      const aimd = num(p.aimd_scale);
      const throttled = Boolean(aimd && aimd < 0.99);
      const tileCls = tone === 'red' ? 'err' : (tone === 'amber' || ratio >= 0.85 || throttled) ? 'warn' : '';
      return h`<button type="button" class="portal-tile ${tileCls}" data-inspect-type="portal" data-inspect-id="${p.origin}" title="Inspect ${p.label} budget & 7d heat strip">
        <div class="pt-top">
          <span style="display:inline-flex;align-items:center;gap:5px;min-width:0;"><span class="dot ${tone === 'red' ? 'red' : tone === 'amber' ? 'amber' : tone === 'sage' ? '' : 'off'}" aria-hidden="true"></span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${p.label}</span></span>
          ${p.active_session && h`<span class="small t-brass num">LIVE</span>`}
        </div>
        <div class="pt-val num">${m ? `${int(u)}/${int(m)} hr` : `${int(u)} in 1h`}${throttled ? ` · ${Math.round(aimd * 100)}%` : ''}</div>
        ${m > 0 && h`<div class="b-track" style="height:4px;margin-top:2px;"><div class="b-fill ${ratio >= 0.85 ? 'hot' : ''}" style="width:${(ratio * 100).toFixed(1)}%"></div></div>`}
      </button>`;
    })}</div>
  </section>`;

  const discSec = h`<section class="rail-sec" data-key="rail-disc">
    <div class="rail-head">
      <span class="rail-title">Latest Discoveries</span>
      <span class="small t-sage">Live feed</span>
    </div>
    ${state.selectedLine && filtNotes.length === 0 ? h`
      <p class="small muted">No notes recorded for this line yet (${discNotes.length} on other branches).</p>
      <button type="button" class="pill-btn" style="margin-top:6px;" data-clear-filter="1">${icon('x')}Clear filter</button>
    ` : filtNotes.length ? h`<div class="ticker-list">${filtNotes.slice(0, 5).map(n => {
      const lbl = n.line || cap(n.kind || 'find');
      const isMajor = n.impact === 'major' || n.kind === 'breakthrough';
      const txt = truncWord(cleanNoteText(n.text, lbl), 125);
      return h`<button type="button" class="ticker-card ${isMajor ? 'major' : ''}" data-key="rdisc-${n.id}" data-inspect-type="note" data-inspect-id="${n.id}">
        <div class="ticker-meta">
          <span style="display:inline-flex;align-items:center;gap:5px;">${discGlyph(n.kind, n.impact)}<strong class="${isMajor ? 't-brass' : ''}">${lbl}</strong></span>
          <span class="num">${when(n.ts_utc)}</span>
        </div>
        <p>${inline(txt)}</p>
      </button>`;
    })}</div>` : h`<p class="small muted">No discovery notes recorded yet.</p>`}
  </section>`;

  return h`${occSec}${quotaSec}${portalSec}${discSec}`;
}

/* ---------- Shared Components: Swimlane & Fleet Roster ---------- */
function renderSwimlanes(st, vz, opts) {
  const compactMode = Boolean(opts && opts.compact);
  const ot = obj(vz && vz.ops_timeline);
  const rawStart = toDate(ot.window_start_utc), tEnd = toDate(ot.window_end_utc);
  if (!rawStart || !tEnd) return h`<div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div></div>`;
  const hrs = [1, 6, 12].includes(state.swimHours) ? state.swimHours : 12;
  const tStart = new Date(Math.max(rawStart.getTime(), tEnd.getTime() - hrs * 3600000));
  const spanMs = Math.max(1, tEnd - tStart);
  const portals = list(st.portals);
  const pEvents = list(ot.portal_events).filter(e => { const d = toDate(e.ts_utc); return d && d >= tStart; });
  const leases = list(ot.lease_spans).filter(l => { const d = toDate(l.end_utc || l.start_utc); return d && d >= tStart; });

  const lanes = [];
  for (const p of portals) {
    lanes.push({ id: p.origin, label: p.label, plane: 'P1', kind: 'portal', active: p.active_session, events: pEvents.filter(e => e.origin === p.origin) });
  }
  const svcs = ['antigravity', 'claude', 'codex', 'gemini'];
  for (const s of svcs) {
    const items = leases.filter(l => l.service === s);
    const planeLbl = s === 'antigravity' ? 'P1' : 'P2';
    if (items.length > 0 || (!compactMode && s !== 'gemini')) {
      lanes.push({ id: 'svc-' + s, label: cap(s) + (s === 'antigravity' ? ' leases' : ' CLI'), plane: planeLbl, kind: 'cli', spans: items });
    }
  }
  if (!compactMode) lanes.push({ id: 'local-m4', label: 'Local screen', plane: 'P3', kind: 'unobserved' });

  const W = 900, L = 144, R = 18, rowH = compactMode ? 21 : 25, topY = 20;
  const plotW = W - L - R;
  const H = topY + lanes.length * rowH + 10;
  const xOf = dt => {
    const d = dt instanceof Date ? dt : toDate(dt);
    if (!d) return L;
    const f = Math.max(0, Math.min(1, (d - tStart) / spanMs));
    return L + f * plotW;
  };
  const endLbl = when(ot.window_end_utc) || 'Window end';
  const ticks = [0, 0.25, 0.5, 0.75, 1].map(f => {
    const x = L + f * plotW;
    const minsBack = Math.round((1 - f) * hrs * 60);
    const lbl = f === 1 ? endLbl : (minsBack >= 60 && minsBack % 60 === 0 ? '-' + (minsBack / 60) + 'h' : '-' + minsBack + 'm');
    return h`<g><line x1="${x.toFixed(1)}" y1="${topY - 4}" x2="${x.toFixed(1)}" y2="${H - 8}" stroke="var(--line)" stroke-dasharray="${f === 1 ? '' : '2 3'}"/><text x="${x.toFixed(1)}" y="12" text-anchor="${f === 1 ? 'end' : 'middle'}" font-size="10.5" fill="var(--ink-3)" class="num">${lbl}</text></g>`;
  });

  const rows = lanes.map((ln, idx) => {
    const y = topY + idx * rowH;
    const midY = y + rowH / 2;
    const marks = [];
    if (ln.kind === 'portal') {
      for (const ev of ln.events) {
        const x = xOf(ev.ts_utc);
        const maxH = compactMode ? 14 : 17;
        const mh = Math.max(5, Math.min(maxH, 5 + Math.round(Math.sqrt(Math.max(0, num(ev.queries) || 0)) * 1.3)));
        const my = y + (rowH - mh) / 2;
        const fill = ev.status === 'ok' ? 'var(--teal)' : 'var(--amber)';
        const tip = `${ln.label} · ${when(ev.ts_utc)} · ${int(ev.queries)} queries (${ev.status})${ev.note ? ' — ' + ev.note : ''}`;
        marks.push(h`<rect x="${Math.max(L, x - 2).toFixed(1)}" y="${my.toFixed(1)}" width="4" height="${mh}" rx="1.5" fill="${fill}" opacity="0.9" class="swim-mark" data-tip="${tip}"/>`);
      }
      if (ln.active) {
        const x1 = xOf(ln.active.started_utc || tEnd);
        const x2 = L + plotW;
        const tip = `${ln.label} active session: ${ln.active.owner} (${dur(ln.active.age_minutes)} elapsed, expires in ${dur(ln.active.expires_in_minutes)})`;
        marks.push(h`<rect x="${x1.toFixed(1)}" y="${y + 3}" width="${Math.max(6, x2 - x1).toFixed(1)}" height="${rowH - 6}" rx="3" fill="var(--brass)" opacity="0.92" class="swim-mark" data-tip="${tip}"/>`);
      }
    } else if (ln.kind === 'cli') {
      for (const sp of ln.spans) {
        const x1 = xOf(sp.start_utc), x2 = xOf(sp.end_utc);
        const w = Math.max(4, x2 - x1);
        const fill = sp.active ? 'var(--brass)' : sp.released ? 'var(--sage)' : 'var(--ink-3)';
        const op = sp.expired_unreleased ? '0.45' : '0.84';
        const tip = `${ln.label} assigned: ${sp.person_id || sp.archival_id || 'unit'} ${sp.band || ''} · ${when(sp.start_utc)} (${sp.active ? 'active' : sp.released ? 'released' : 'expired without release'})`;
        marks.push(h`<rect x="${x1.toFixed(1)}" y="${y + 5}" width="${w.toFixed(1)}" height="${rowH - 10}" rx="2.5" fill="${fill}" opacity="${op}" class="swim-mark" data-tip="${tip}"/>`);
      }
    } else {
      marks.push(h`<text x="${L + 8}" y="${midY + 4}" font-size="11" fill="var(--ink-3)" font-style="italic">No live telemetry emitted (unobserved)</text>`);
    }
    return h`<g>
      <line x1="0" y1="${y}" x2="${W}" y2="${y}" stroke="var(--line)" opacity="0.55"/>
      <text x="4" y="${midY + 4}" font-size="10.5" fill="var(--ink-3)" class="num">${ln.plane}</text>
      <text x="26" y="${midY + 4}" font-size="11.5" fill="var(--ink-2)">${ln.label}</text>
      ${marks}
    </g>`;
  });

  const mobileRows = lanes.map(ln => {
    let summary = `Quiet in last ${hrs}h`, tone = 'line';
    if (ln.kind === 'unobserved') summary = 'Unobserved';
    else if (ln.kind === 'portal') {
      const last = ln.events[ln.events.length - 1];
      if (ln.active) { summary = `Active (${dur(ln.active.age_minutes)})`; tone = 'brass'; }
      else if (last) { summary = `${ln.events.length} batches · ${when(last.ts_utc)} (${int(last.queries)}q)`; tone = last.status === 'ok' ? 'sage' : 'amber'; }
    } else if (ln.kind === 'cli') {
      const last = ln.spans[ln.spans.length - 1];
      if (last) { summary = `${ln.spans.length} leases · ${when(last.start_utc)}`; tone = last.active ? 'brass' : 'sage'; }
    }
    return h`<div class="daemon-row"><span><span class="num muted">${ln.plane}</span> <strong>${ln.label}</strong></span>${tag(summary, tone)}</div>`;
  });

  return h`<div data-key="swim-${compactMode ? 'today' : 'ops'}">
    <div class="swim-desktop">
      <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="group" aria-label="${hrs}-hour operational swimlane across portals and CLI agents">
        ${ticks}${rows}
      </svg>
      <div class="chart-readout">
        <span id="swim-readout" class="wrap-any">${state.pinnedSwimTip || 'Hover or click any interval to inspect exact session or lease details.'}</span>
        ${state.pinnedSwimTip && h`<button type="button" class="pill-btn" data-clear-swim="1">${icon('x')}Clear</button>`}
      </div>
    </div>
    <div class="swim-mobile-list">${mobileRows}</div>
  </div>`;
}

function renderFleetRoster(fleet, opts) {
  const fl = obj(fleet);
  const threads = list(fl.threads);
  const recent = list(fl.recent_35m);
  const daemons = list(fl.daemons);
  const count = num(fl.running_count) ?? threads.length;
  const byProv = obj(fl.by_provider);
  const showDaemons = Boolean(opts && opts.showDaemons);
  const provTone = p => p === 'antigravity' ? 'brass' : p === 'claude' ? 'sage' : 'line';
  const provPills = Object.entries(byProv).map(([p, n]) => tag(`${n} ${cap(p)}`, provTone(p)));
  const sysDaemons = daemons.filter(d => d.role !== 'orchestrator');
  const orchDaemons = daemons.filter(d => d.role === 'orchestrator');

  return h`<section class="zone" data-key="live-fleet-${showDaemons ? 'ops' : 'today'}">
    <div class="zone-head">
      <h2>Live active agent roster</h2>
      <div class="right">
        <span class="small muted">Click any row to inspect</span>
        ${provPills}
        ${tag(plural(count, 'thread'), count > 0 ? 'sage' : 'line')}
      </div>
    </div>
    ${threads.length > 0 ? h`<div class="scroll-x"><table class="roster-table">
      <thead><tr><th>Worker</th><th>Role / Model</th><th>Currently Doing</th><th>Branch</th><th style="text-align:right">Elapsed</th></tr></thead>
      <tbody>${threads.map(t => {
        const dim = state.selectedLine && t.line_id && t.line_id !== state.selectedLine;
        const sel = state.inspector && state.inspector.type === 'thread' && state.inspector.id === t.worker_id;
        const tk = cleanTaskLabel(t.task);
        const roleTxt = [...new Set([t.model, t.role].filter(Boolean))].join(' · ') || 'worker';
        return h`<tr class="roster-row ${sel ? 'selected' : ''} ${dim ? 'dimmed' : ''}" data-key="thr-${t.worker_id}" data-inspect-type="thread" data-inspect-id="${t.worker_id}">
          <td><button type="button" class="r-act-btn" data-inspect-type="thread" data-inspect-id="${t.worker_id}"><span class="r-worker"><span class="dot ${t.provider === 'antigravity' ? '' : t.provider === 'claude' ? 'pulse' : ''}" aria-hidden="true"></span>${tag(cap(t.provider || 'agent'), provTone(t.provider))}${tag('P' + (t.plane || 2), 'line')}</span></button></td>
          <td class="small muted num">${roleTxt}</td>
          <td>
            <div class="r-task" ${tk.full ? h`title="${tk.full}"` : ''}>${tk.text}</div>
            <div class="r-sub">${t.signal || ''}${t.pid ? ' · PID ' + t.pid : ''}${t.expires_in_minutes != null ? ' · lock ' + dur(t.expires_in_minutes) + ' left' : ''}</div>
          </td>
          <td>${t.line_label ? tag(t.line_label, 'line') : h`<span class="muted">—</span>`}</td>
          <td class="num" style="text-align:right;white-space:nowrap;"><strong>${t.elapsed_minutes != null ? dur(t.elapsed_minutes) : 'live'}</strong></td>
        </tr>`;
      })}</tbody>
    </table></div>` : h`<p class="empty">No active worker threads running right now (between waves or idle).</p>`}

    ${recent.length > 0 && h`<details class="recent-strip" data-key="recent-35m-${showDaemons ? 'ops' : 'today'}">
      <summary>${icon('chev')}<span>Recent thread activity (last 35m · ${recent.length} finished/staged)</span></summary>
      <div class="scroll-x" style="margin-top:6px;"><table class="data-table">
        <tbody>${recent.slice(0, 8).map(r => {
          const rtk = cleanTaskLabel(r.task || r.id);
          return h`<tr data-key="rec-${r.id}">
            <td style="white-space:nowrap;">${tag(cap(r.provider || 'agent'), provTone(r.provider))} ${tag(r.stage || 'done', r.stage === 'integrated' || r.stage === 'verified' ? 'sage' : 'line')}</td>
            <td class="num small wrap-any" ${rtk.full ? h`title="${rtk.full}"` : ''}>${rtk.text}</td>
            <td class="small">${r.line_label ? tag(r.line_label, 'line') : h`<span class="muted">—</span>`}</td>
            <td class="r num small muted">${r.age_minutes != null ? dur(r.age_minutes) + ' ago' : ''}</td>
          </tr>`;
        })}</tbody>
      </table></div>
    </details>`}

    ${showDaemons && daemons.length > 0 && h`<div style="margin-top:10px;padding-top:10px;border-top:1px solid var(--line);display:grid;gap:8px;">
      ${sysDaemons.length > 0 && h`<div style="display:grid;gap:4px;">
        <span class="small muted">Background support daemons (excluded from thread count)</span>
        ${sysDaemons.map(d => h`<div class="daemon-row"><strong>${d.name}</strong><span class="num muted">${dur(d.elapsed_minutes)} · ${d.detail}</span></div>`)}
      </div>`}
      ${orchDaemons.length > 0 && h`<div style="display:grid;gap:4px;">
        <span class="small muted">Active dispatch orchestrators</span>
        ${orchDaemons.map(d => {
          const dn = cleanTaskLabel(d.name);
          return h`<div class="daemon-row"><strong ${dn.full ? h`title="${dn.full}"` : ''}>${dn.text}</strong><span class="num muted">${dur(d.elapsed_minutes)} · ${d.detail}</span></div>`;
        })}
      </div>`}
    </div>`}
  </section>`;
}

/* ---------- TODAY VIEW (Split-Pane Main Workspace) ---------- */
function renderArchionRunway(ar) {
  if (!ar || !ar.expires) return h`<div class="sub-zone"><div class="zone-head"><h2>Archion pass</h2></div><p class="empty">No active pass configured.</p></div>`;
  const days = list(ar.days);
  const low = num(ar.est_loads_low), high = num(ar.est_loads_high);
  return h`<div class="sub-zone" data-key="archion-runway">
    <div class="zone-head">
      <h2>Archion pass runway</h2>
      ${tag(ar.days_remaining <= 10 ? (ar.days_remaining + 'd left · ends ' + day(ar.expires)) : ('Ends ' + day(ar.expires)), ar.days_remaining <= 7 ? 'amber' : 'sage')}
    </div>
    <div class="runway-stat">
      <span class="big kpi-num t-brass">${compact(low)}–${compact(high)}</span>
      <span class="small quiet">usable loads left <span class="muted num">(${int(ar.avg_recent_daily)}–${int(ar.daily_cap)}/day)</span></span>
    </div>
    <p class="small quiet" style="margin-top:3px;">Against <strong class="num">${int(ar.open_bio_leaves)}</strong> open bio leaves${num(ar.open_priority_leaves) > 0 && h` + <span class="num">${int(ar.open_priority_leaves)}</span> priority step/in-law`}.</p>
    <div class="day-cells-wrap">
      <div class="day-cells" role="img" aria-label="Archion daily query usage across ${days.length} days until ${ar.expires}">${days.map(d => {
        const ratio = d.cap > 0 ? Math.min(1, d.used / d.cap) : 0;
        const cls = 'dcell' + (d.is_today ? ' today' : '') + (d.is_future ? ' future' : '') + (ratio >= 0.95 ? ' full' : '');
        const dd = String(d.date || '').slice(8);
        return h`<div class="${cls}" title="${d.date}: ${d.is_future ? 'remaining capacity (' + int(d.cap) + ' max)' : int(d.used) + ' / ' + int(d.cap) + ' loads'}">
          <span class="dcell-val num">${d.is_future ? '' : d.used > 0 ? compact(d.used) : '0'}</span>
          <div class="dcell-track">${!d.is_future && h`<div class="dcell-fill" style="height:${(ratio * 100).toFixed(1)}%"></div>`}</div>
          <span class="dcell-lbl num">${dd}</span>
        </div>`;
      })}</div>
    </div>
    <p class="chart-cap">${ar.expires_tz_note} · <span class="num">${int(ar.hourly_cap)}/hr</span> · <span class="num">${int(ar.daily_cap)}/day</span></p>
  </div>`;
}

function renderPortraitWaffle(p) {
  const po = obj(p);
  const cov = num(po.bio_covered), elig = num(po.bio_eligible);
  const stag = num(po.stagnant_runs);
  if (elig === null || elig <= 0) {
    return h`<div class="sub-zone" data-key="portrait-waffle"><div class="zone-head"><h2>Portrait coverage</h2>${tag('Unavailable', 'line')}</div><p class="empty">No eligible G2–G4 denominator recorded.</p></div>`;
  }
  const covered = Math.max(0, Math.min(elig, cov || 0));
  const scaled = elig > 120;
  const totalCells = scaled ? 100 : elig;
  const filledCells = scaled ? Math.round((covered / elig) * 100) : covered;
  const cells = [];
  for (let i = 0; i < totalCells; i++) cells.push(h`<span class="wcell ${i < filledCells ? 'filled' : ''}" aria-hidden="true"></span>`);
  const statusLine = stag === null ? 'Trend not yet recorded across multiple runs.' : stag >= 3 ? `Flat across last ${int(stag)} closeouts — worth a dedicated portrait wave.` : 'Updated within recent runs.';
  return h`<div class="sub-zone" data-key="portrait-waffle">
    <div class="zone-head">
      <h2>Portrait coverage</h2>
      ${stag !== null && stag >= 3 ? tag(`Flat ${int(stag)} runs`, 'amber') : tag(`${int(covered)}/${int(elig)}`, 'sage')}
    </div>
    <div class="waffle-wrap">
      <div class="waffle-grid" role="img" aria-label="${int(covered)} of ${int(elig)} eligible biological G2 to G4 ancestors have portraits">${cells}</div>
      <div>
        <div class="kpi-num" style="font-size:20px;">${int(covered)} <span class="small quiet" style="font-weight:400">/ ${int(elig)} G2–G4</span></div>
        <p class="small quiet" style="margin-top:4px;">${statusLine}</p>
        <p class="small muted num" style="margin-top:5px;">${int(po.total_inventory)} total (${int(obj(po.by_provenance).primary)} primary · ${int(obj(po.by_provenance).member_uploaded)} member)</p>
      </div>
    </div>
  </div>`;
}

function renderLedgerRow(ln) {
  const sel = state.selectedLine === ln.id;
  const dim = state.selectedLine && !sel;
  const hard = Math.max(0, Math.min(100, num(ln.hard_closed_pct) || 0));
  const soft = Math.max(0, Math.min(100 - hard, num(ln.soft_exhausted_pct) || 0));
  const proof = Math.max(0, Math.min(100 - hard - soft, num(ln.needs_proof_pct) || 0));
  const open = Math.max(0, 100 - hard - soft - proof);
  const startAnc = num(ln.ancestors_start), nowAnc = num(ln.ancestors);
  const grew = startAnc !== null && nowAnc !== null && nowAnc > startAnc;
  const sub = ln.shallow_wall
    ? 'Closed at ' + plural(nowAnc, 'ancestor') + (ln.earliest_year ? ' · ' + ln.earliest_year : '')
    : (ln.grandparent || ln.family_group_label || '');
  const reach = [ln.earliest_year ? String(ln.earliest_year) : 'undated', ln.max_gen ? 'G' + ln.max_gen : ''].filter(Boolean).join(' · ');
  return h`<li class="l-cols l-row ${sel ? 'selected' : ''} ${dim ? 'dimmed' : ''}" data-key="line-${ln.id}">
    <div class="l-name">
      <button type="button" class="l-row-btn" data-inspect-type="line" data-inspect-id="${ln.id}" aria-pressed="${sel ? 'true' : 'false'}">
        <strong>${ln.short_name || ln.name}</strong>
        <span>${sub || '—'}</span>
      </button>
    </div>
    <div class="seg-cell">
      <div class="seg-bar" role="img" aria-label="${ln.short_name}: ${pct(hard)} settled, ${pct(soft)} online exhausted, ${pct(proof)} needs proof, ${pct(open)} open">
        ${hard > 0 && h`<span class="seg-hard" style="width:${hard}%"></span>`}
        ${soft > 0 && h`<span class="seg-soft" style="width:${soft}%"></span>`}
        ${proof > 0 && h`<span class="seg-proof" style="width:${proof}%"></span>`}
        ${open > 0 && h`<span class="seg-open" style="width:${open}%"></span>`}
      </div>
    </div>
    <div class="anc-cell num">${svgSpark(ln.ancestors_spark, grew ? 'var(--sage)' : 'var(--ink-3)')}<span>${grew ? h`<span class="muted">${int(startAnc)}→</span><strong>${int(nowAnc)}</strong>` : int(nowAnc)}</span></div>
    <div class="counts-cell num">${ln.open_leaves > 0 ? h`<strong class="t-brass">${int(ln.open_leaves)}</strong>` : h`<span class="muted">0</span>`}<span class="muted"> / ${int(ln.needs_proof)}</span></div>
    <div class="reach-cell num">${reach}</div>
  </li>`;
}

function renderLineageLedger(lin) {
  const bio = list(lin.bio_lines);
  const prio = list(lin.priority_lines);
  const adopt = list(lin.adoptive_legal_anchors);
  const persps = list(lin.perspectives);
  const sideOrder = persps.length ? persps.map(p => p.id) : [...new Set(bio.map(l => l.side).filter(Boolean))];
  const groupedSides = sideOrder.map(sid => {
    const rows = bio.filter(l => l.side === sid);
    const open = rows.filter(l => l.open_leaves > 0 || l.needs_proof > 0).sort((a, b) => (b.open_leaves - a.open_leaves) || (b.needs_proof - a.needs_proof));
    const done = rows.filter(l => l.open_leaves === 0 && l.needs_proof === 0);
    const openSum = rows.reduce((s, x) => s + (x.open_leaves || 0), 0);
    return { id: sid, label: perspLabel(lin, sid), rows, open, done, openSum };
  }).sort((a, b) => b.openSum - a.openSum);

  const prioSorted = prio.slice().sort((a, b) => (b.open_leaves - a.open_leaves) || (b.ancestors - a.ancestors));
  const totalOpenBio = bio.reduce((s, l) => s + (l.open_leaves || 0), 0);
  const openLineCount = bio.filter(l => l.open_leaves > 0).length;
  const closedBioCount = groupedSides.reduce((s, g) => s + g.done.length, 0);
  const finding = totalOpenBio > 0
    ? `${openLineCount} bio lines hold ${int(totalOpenBio)} open leaves · ${closedBioCount}/${bio.length} closed`
    : `All ${bio.length} bio lines at 0 open leaves`;

  const foldSummary = (arr, label) => arr.length === 0 ? h`` : h`<details class="closed-fold" data-key="fold-${label}">
    <summary>${icon('chev')}<span>${arr.length} closed ${label} (${arr.map(x => `${x.short_name} ${int(x.ancestors)}`).join(' · ')})</span></summary>
    <ul>${arr.map(renderLedgerRow)}</ul>
  </details>`;

  return h`<div class="sub-zone" data-key="lineage-ledger">
    <div class="zone-head">
      <h2>Lineage frontier ledger</h2>
      <span class="finding">${finding} · Click branch to inspect or filter</span>
    </div>
    <div class="ledger-legend">
      <span class="leg-item"><span class="sw settled"></span>Settled</span>
      <span class="leg-item"><span class="sw exhausted"></span>Exhausted</span>
      <span class="leg-item"><span class="sw proof"></span>Needs proof</span>
      <span class="leg-item"><span class="sw open"></span>Open</span>
    </div>
    <div class="l-cols l-head" aria-hidden="true"><span>Branch</span><span>Weighted share</span><span style="text-align:right">Ancestors</span><span class="counts-cell">Open/Proof</span><span class="reach-cell">Earliest</span></div>
    ${groupedSides.map(g => h`<div class="kin-group">
      <div class="kin-head"><span class="kin-mark"><span class="kin-rule"></span>${g.label} · Biological</span><span class="num quiet">${int(g.rows.reduce((s, x) => s + x.ancestors, 0))} anc · ${int(g.openSum)} open</span></div>
      <ul>${g.open.map(renderLedgerRow)}</ul>
      ${foldSummary(g.done, g.label + ' bio')}
    </div>`)}
    ${adopt.length > 0 && h`<div class="kin-group">
      <div class="kin-head"><span class="kin-mark"><span class="kin-rule adoptive"></span>Adoptive &amp; Legal Anchors</span><span class="small quiet">Distinct from biological</span></div>
      <div class="adoptive-row">${adopt.map(a => h`<span class="adoptive-chip"><span class="t-adoptive">═</span><span>${a.anchor}</span></span>`)}</div>
    </div>`}
    ${prioSorted.length > 0 && h`<div class="kin-group">
      <div class="kin-head"><span class="kin-mark"><span class="kin-rule step"></span>Priority Step-Family &amp; In-Law</span><span class="num quiet">${int(prioSorted.reduce((s, x) => s + x.ancestors, 0))} anc · ${int(prioSorted.reduce((s, x) => s + x.open_leaves, 0))} open</span></div>
      <ul>${prioSorted.map(renderLedgerRow)}</ul>
    </div>`}
  </div>`;
}

function renderToday(st, vz) {
  const r = obj(st.run), d = obj(r.deltas), q = obj(r.queue), fl = obj(st.fleet);
  const portals = list(st.portals), activePortals = portals.filter(p => p.active_session);
  const qAct = num(q.unintegrated_actionable), qSing = num(q.singletons), qHeld = num(q.held_for_review);
  const actLim = num(q.actionable_limit) || 20;
  const overBp = q.over_backpressure === true || (qAct !== null && qAct >= actLim);
  const byPlane = obj(fl.by_plane);
  const p1Cnt = num(byPlane['1']) || activePortals.length;
  const p2Cnt = num(byPlane['2']) || 0;
  const p4Cnt = num(byPlane['4']) || 0;
  const p2Provs = list(fl.threads).filter(t => t.plane === 2).map(t => cap(t.provider));
  const p4Provs = list(fl.threads).filter(t => t.plane === 4).map(t => cap(t.provider));

  const pulseSec = h`<section class="zone" data-key="today-swim">
    <div class="zone-head">
      <h2>Operational pulse (${state.swimHours}h)</h2>
      <div class="right">
        ${r.next_step && h`<span class="small quiet" style="max-width:54ch;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${String(r.next_step).replace(/\*\*/g, '')}"><strong>Next:</strong> ${inline(r.next_step)}</span>`}
        <div class="tags">${[1, 6, 12].map(hr => h`<button type="button" class="pill-btn ${state.swimHours === hr ? 'active' : ''}" aria-pressed="${state.swimHours === hr ? 'true' : 'false'}" data-swim-hours="${hr}">${hr}h</button>`)}</div>
      </div>
    </div>
    ${safeSection('swimlane', () => renderSwimlanes(st, vz, { compact: true }))}
  </section>`;

  const deltaBar = h`<dl class="delta-strip" data-key="today-deltas" title="Run-baseline deltas (run start → current archive totals)">
    <div class="delta-cell"><dt>Bio ancestors Δ</dt><dd class="kpi-num ${num(d.bio_ancestors_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.bio_ancestors_delta)}</dd></div>
    <div class="delta-cell"><dt>People Δ</dt><dd class="kpi-num ${num(d.people_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.people_delta)}</dd></div>
    <div class="delta-cell"><dt>Ceilings Δ</dt><dd class="kpi-num ${num(d.ceilings_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.ceilings_delta)}</dd></div>
    <div class="delta-cell"><dt>Originals Δ</dt><dd class="kpi-num ${num(d.originals_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.originals_delta)}</dd></div>
    <div class="delta-cell"><dt>Bio portraits Δ</dt><dd class="kpi-num ${num(d.bio_portraits_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.bio_portraits_delta)}</dd></div>
  </dl>`;

  const fourPlanes = h`<section class="zone" data-key="planes-strip">
    <div class="zone-head">
      <h2>4-Plane live pulse</h2>
      <span class="finding">Jump directly to Operations telemetry</span>
    </div>
    <div class="planes-grid">
      <button type="button" class="plane-box" data-jump="ops" data-jump-target="ops-portals">
        <div class="p-top"><strong>Plane 1 · Portals</strong>${tag(p1Cnt ? p1Cnt + ' active' : 'Idle', p1Cnt ? 'sage' : '')}</div>
        <p>${activePortals.length ? activePortals.map(p => p.label).join(', ') : 'No active locks'}</p>
      </button>
      <button type="button" class="plane-box" data-jump="ops" data-jump-target="live-fleet-ops">
        <div class="p-top"><strong>Plane 2 · CLI workers</strong>${tag(p2Cnt ? p2Cnt + ' running' : 'Quiet', p2Cnt ? 'brass' : '')}</div>
        <p>${p2Cnt ? [...new Set(p2Provs)].join(', ') : 'No active CLI workers'}</p>
      </button>
      <button type="button" class="plane-box" data-jump="ops" data-jump-target="ops-swim-sec">
        <div class="p-top"><strong>Plane 3 · Local screen</strong>${tag('Unobserved', 'line')}</div>
        <p>No live local pre-filter telemetry.</p>
      </button>
      <button type="button" class="plane-box ${overBp ? 'warn' : ''}" data-jump="ops" data-jump-target="ops-rolling-v2">
        <div class="p-top">
          <strong>Plane 4 · Verify &amp; OCC</strong>
          <div class="tags">${overBp && tag('Backpressure', 'amber')}${p4Cnt > 0 ? tag(p4Cnt + ' verifying', 'sage') : (!overBp && tag(qAct === null ? 'Unavailable' : 'Nominal', qAct === null ? 'line' : 'sage'))}</div>
        </div>
        <p class="num">${p4Cnt ? [...new Set(p4Provs)].join(', ') + ' · ' : ''}${qAct === null ? 'Unavailable' : `${int(qAct)}/${actLim} staged · ${int(qSing)} sing · ${int(qHeld)} rev`}</p>
      </button>
    </div>
  </section>`;

  return h`
    ${safeSection('pulse', () => pulseSec)}
    ${safeSection('fleet', () => renderFleetRoster(fl, { showDaemons: false }))}
    ${deltaBar}
    <div class="zone-split" data-key="today-lower">
      ${safeSection('lineage ledger', () => vz ? renderLineageLedger(vz.lineage) : h`<div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div></div>`)}
      <div>
        ${safeSection('Archion runway', () => vz ? renderArchionRunway(vz.archion_runway) : h`<div class="skel"><div class="skel-bar lg"></div></div>`)}
        ${safeSection('portraits', () => vz ? renderPortraitWaffle(vz.portraits) : h`<div class="skel"><div class="skel-bar lg"></div></div>`)}
      </div>
    </div>
    ${safeSection('4-plane pulse', () => fourPlanes)}
  `;
}

/* ---------- OPERATIONS VIEW ---------- */
function renderHeatStrip(hm) {
  if (!hm || !list(hm.grid).length) return h`<p class="small muted">No 7-day usage log retained.</p>`;
  const days = list(hm.days), grid = list(hm.grid);
  const cellW = 20, cellH = 12, gap = 2, L = 48, T = 15;
  const W = L + 24 * (cellW + gap) + 6, H = T + days.length * (cellH + gap) + 4;
  let maxQ = 1;
  for (const row of grid) for (const c of row) if (c[0] > maxQ) maxQ = c[0];
  const hrs = [0, 6, 12, 18, 23].map(hr => h`<text x="${L + hr * (cellW + gap) + cellW / 2}" y="10" text-anchor="middle" font-size="9.5" fill="var(--ink-3)" class="num">${String(hr).padStart(2, '0')}h</text>`);
  const rows = days.map((d, di) => {
    const y = T + di * (cellH + gap);
    const cells = grid[di].map((c, hi) => {
      const x = L + hi * (cellW + gap);
      const q = c[0], sev = c[1];
      const op = q > 0 ? (0.2 + 0.8 * Math.min(1, q / maxQ)).toFixed(2) : '0';
      const fill = sev >= 2 ? 'var(--amber)' : 'var(--teal)';
      return h`<g><rect x="${x}" y="${y}" width="${cellW}" height="${cellH}" rx="2" fill="var(--bg-2)" stroke="var(--line)" stroke-width="0.6"/>${(q > 0 || sev >= 2) && h`<rect x="${x}" y="${y}" width="${cellW}" height="${cellH}" rx="2" fill="${fill}" opacity="${sev >= 2 && q === 0 ? '0.6' : op}"><title>${d} ${String(hi).padStart(2, '0')}:00 UTC · ${q} queries${sev >= 2 ? ' (limit/cooldown)' : ''}</title></rect>`}</g>`;
    });
    return h`<g><text x="2" y="${y + 9}" font-size="10" fill="var(--ink-3)" class="num">${String(d || '').slice(5)}</text>${cells}</g>`;
  });
  return h`<div class="scroll-x"><svg class="chart-svg" style="min-width:460px;max-width:620px;margin-top:6px;" viewBox="0 0 ${W} ${H}" role="img" aria-label="7-day by 24-hour usage rhythm for ${hm.label}">${hrs}${rows}</svg></div>`;
}

function renderOperations(st, vz) {
  const r = obj(st.run), sys = obj(st.system), ag = obj(st.agents);
  const portals = list(st.portals);
  const heatMapByOrig = {};
  for (const hm of list(vz && vz.ops_timeline && vz.ops_timeline.portal_heatmaps)) heatMapByOrig[hm.origin] = hm;

  const portalBullet = (used, max, unit, aimd, mobileLabel) => {
    const u = num(used) || 0, m = num(max);
    if (m === null || m <= 0) {
      return h`<div><span class="m-lbl">${mobileLabel}</span><div class="small num"><strong>${int(u)}</strong> <span class="muted">in ${unit === 'hr' ? '1h' : '24h'} · AIMD</span></div></div>`;
    }
    const ratio = m > 0 ? Math.min(1, u / m) : 0;
    const throttled = Boolean(aimd && aimd < 0.99 && aimd > 0);
    const rawCap = throttled ? Math.round(m / aimd) : m;
    const effPos = rawCap > 0 ? Math.min(100, (m / rawCap) * 100) : 100;
    const fillPos = rawCap > 0 ? Math.min(100, (u / rawCap) * 100) : 0;
    return h`<div>
      <span class="m-lbl">${mobileLabel}</span>
      <div class="small num"><strong>${int(u)}</strong> <span class="muted">/ ${int(m)} ${unit}${throttled ? ` (${Math.round(aimd * 100)}%)` : ''}</span></div>
      <div class="b-track" style="height:6px;margin-top:4px;">
        <div class="b-fill ${ratio >= 0.85 ? 'hot' : ''}" style="width:${fillPos.toFixed(1)}%"></div>
        ${throttled && h`<span class="b-tick amber" style="left:${effPos.toFixed(1)}%" title="AIMD throttled effective cap: ~${int(m)}"></span>`}
      </div>
    </div>`;
  };

  const rv2 = obj(st.rolling_v2);
  const rv2Sec = (() => {
    if (!rv2 || rv2.warming) return h`<section class="zone" data-key="ops-rolling-v2"><div class="zone-head"><h2>Harness v2 · Record-First Dockets &amp; Adaptive Governor</h2><span class="finding">Compiling interval ledger &amp; standing portal dockets…</span></div></section>`;
    if (rv2.error) return h`<section class="zone" data-key="ops-rolling-v2"><div class="zone-head"><h2>Harness v2 · Record-First Dockets</h2><span class="finding t-amber">${rv2.error}</span></div></section>`;
    const ds = obj(rv2.docket_summary), qs = obj(rv2.queues);
    const q1 = obj(qs.acquire), q2 = obj(qs.extract), q3 = obj(qs.verify), q4 = obj(qs.commit);
    const c7 = obj(q1.concurrency_7d), alerts = list(q1.idle_alerts), evL = obj(q2.event_ledger);
    const gov = obj(rv2.capacity_governor), govPortals = list(gov.portals), govLocal = obj(gov.local_capacity);
    const archTop = list(rv2.top_archion_dockets).slice(0, 6), p7 = obj(q4.progress_7d);
    const netBio = p7.closed_pct ?? p7.clement_closed_pct;
    return h`<section class="zone" data-key="ops-rolling-v2">
      <div class="zone-head">
        <h2>Harness v2 · Record-First Dockets &amp; Adaptive Governor</h2>
        <span class="finding">${int(ds.total_dockets || 0)} dockets covering ${int(ds.total_online_leaves || 0)} leaves (${int(ds.multi_leaf_dockets || 0)} shared)</span>
      </div>
      <div style="display:grid;gap:12px;">
        <div class="v2-kpis">
          <div class="v2-kpi"><div class="k-lbl">Ready-to-Close (0 loads)</div><div class="k-val kpi-num ${(q3.ready_to_close_count || 0) > 0 ? 't-sage' : ''}">${int(q3.ready_to_close_count || 0)}</div><div class="k-sub num">${int(q3.pending_claim_clusters || 0)} pending clusters</div></div>
          <div class="v2-kpi"><div class="k-lbl">Event Ledger</div><div class="k-val kpi-num">${evL.events !== undefined ? compact(evL.events) : '–'}</div><div class="k-sub num">${evL.events !== undefined ? int(evL.scan_index ?? evL.scans ?? 0) + ' scans · ' : ''}${int(q2.public_domain_town_dockets || 0)} town-book</div></div>
          <div class="v2-kpi"><div class="k-lbl">7d Net &amp; Concurrency</div><div class="k-val kpi-num">${p7.people_delta !== undefined ? delta(p7.people_delta) + ' ppl' : '–'}</div><div class="k-sub num">${c7.pct_4_portal_concurrency ?? 0}% 4-portal · ${netBio != null ? netBio + '% bio' : ''}</div></div>
          <div class="v2-kpi"><div class="k-lbl">Ceilings &amp; Local Host</div><div class="k-val kpi-num">${int(q4.ceilings_full_read || 0)} <span class="small muted">/ ${int(q4.ceilings_legacy || 0)} leg</span></div><div class="k-sub num">${govLocal.recommended_local_lanes ? `${int(govLocal.recommended_local_lanes)} lanes (${int(govLocal.cpu_count || 0)}c/${govLocal.total_ram_gb || '?'}GB)` : 'full_read'}</div></div>
        </div>
        ${govPortals.length > 0 && h`<div class="gov-strip">
          <span class="small muted">Governor:</span>
          ${govPortals.map(gp => {
            const epCd = Object.entries(obj(gp.endpoints)).filter(([, v]) => v && v.cooling_down).map(([k]) => k);
            return h`<span class="gov-chip ${gp.status === 'ok' ? 'ok' : gp.status === 'rate_limited' ? 'warn' : ''}"><span class="dot ${gp.status === 'ok' ? '' : gp.status === 'rate_limited' ? 'amber' : 'off'}" aria-hidden="true"></span><strong>${gp.origin}</strong><span class="num muted">${gp.mode} ${gp.governor_scale}x${gp.ewma_ms ? ` · ${Math.round(gp.ewma_ms)}ms` : ''}${epCd.length ? ` · cd:${epCd.join(',')}` : ''}</span></span>`;
          })}
        </div>`}
        ${alerts.length > 0 && h`<div class="alert-box"><strong class="t-amber">Idle-Portal Watchdog (${alerts.length}):</strong><ul>${alerts.map(a => h`<li><strong>${a.portal}</strong> idle ${dur(a.idle_minutes)} → ${a.action}</li>`)}</ul></div>`}
        ${archTop.length > 0 && h`<div class="scroll-x"><table class="data-table">
          <thead><tr><th>Top Archion Volume / Town</th><th>Leaves</th><th>Min Gen</th><th class="r">Q / 100L</th><th class="r">Unread Years</th></tr></thead>
          <tbody>${archTop.map(d => h`<tr>
            <td><code>${d.volume_or_town}</code></td>
            <td class="num"><strong>${int(d.leaf_count)}</strong> <span class="muted">(${int(d.bio_leaves)} bio / ${int(d.step_inlaw_leaves)} step)</span></td>
            <td class="num muted">G${int(d.min_gen)}</td>
            <td class="r num"><strong>${d.questions_per_100_loads}</strong></td>
            <td class="r num muted">${list(d.unread_years).slice(0, 2).map(iv => `${iv[0]}–${iv[1]}`).join(', ') || 'check'}</td>
          </tr>`)}</tbody>
        </table></div>`}
      </div>
    </section>`;
  })();

  const portalsSec = h`<section class="zone" data-key="ops-portals">
    <div class="zone-head">
      <h2>Commercial portals</h2>
      <span class="finding">1h &amp; 24h rolling budgets · Amber tick = AIMD cap · Click name to inspect</span>
    </div>
    <div class="p-head" aria-hidden="true"><span>Portal</span><span>Status &amp; cooldown</span><span>Browser</span><span>Past hour</span><span>Past 24 hours</span></div>
    <ul>${portals.map(p => {
      const cd = num(p.cooldown_remaining_min), s = p.active_session, hm = heatMapByOrig[p.origin];
      const bOwn = ownerCompact(p.browser_owner, p.browser_owner_label);
      return h`<li class="portal" data-key="portal-${p.origin}">
        <div><button type="button" class="r-act-btn" style="font-weight:600;" data-inspect-type="portal" data-inspect-id="${p.origin}">${p.label}</button></div>
        <div class="tags">${tag(p.status_label || p.status, portalTone(p.status))}${cd > 0 && h`<span class="small t-amber num">${dur(cd)} left</span>`}${p.keepalive_due && tag('Keepalive', 'line')}${(p.status === 'down' || p.status === 'down_recheck' || p.status === 'rate_limited' || (p.status === 'turnstile' && (num(p.consecutive_turnstile_hits) || 0) <= 1)) && tag(cd > 0 ? 'Auto-retry ' + Math.round(cd) + 'm' : 'Auto-retry ready', 'line')}${p.status === 'auth_recheck' && p.user_signed_in_utc && tag('Sign-in reported', 'sage')}</div>
        <div class="who small" title="${p.browser_owner_label || ownerFull(p.browser_owner)}">
          <div>${bOwn.short}${bOwn.note && h` <span class="muted">· ${bOwn.note}</span>`}</div>
          <div class="muted num">${p.checked_age_label}</div>
        </div>
        ${portalBullet(p.usage_last_hour, p.max_queries_per_hour, 'hr', p.aimd_scale, 'Past hour')}
        ${portalBullet(p.usage_last_24h, p.max_queries_per_day, 'day', 1.0, 'Past 24 hours')}
        ${s && h`<div class="session"><span class="dot" aria-hidden="true"></span><strong>Active session</strong><span class="num">${s.owner} · ${dur(s.age_minutes)} elapsed · expires in ${dur(s.expires_in_minutes)}</span></div>`}
        ${hm && h`<details class="heat-fold" data-key="hm-${p.origin}"><summary>${icon('chev')}7-day × 24h usage rhythm</summary>${renderHeatStrip(hm)}</details>`}
      </li>`;
    })}</ul>
  </section>`;

  const g = obj(sys.sleep_guard), pw = obj(sys.power), dn = obj(sys.downtime_7d), batt = num(pw.battery_pct);
  const leases = list(ag.active_leases), recent = list(ag.recent_contributions).slice(0, 6);

  return h`
    <section class="zone" data-key="ops-swim-sec">
      <div class="zone-head">
        <h2>Live ${state.swimHours}-hour operational pulse</h2>
        <div class="right">
          <span class="finding">Portals + blackboard leases</span>
          <div class="tags">${[1, 6, 12].map(hr => h`<button type="button" class="pill-btn ${state.swimHours === hr ? 'active' : ''}" aria-pressed="${state.swimHours === hr ? 'true' : 'false'}" data-swim-hours="${hr}">${hr}h</button>`)}</div>
        </div>
      </div>
      ${safeSection('swimlanes', () => renderSwimlanes(st, vz, { compact: false }))}
    </section>
    ${safeSection('live fleet ops', () => renderFleetRoster(st.fleet, { showDaemons: true }))}
    ${safeSection('harness v2', () => rv2Sec)}
    ${safeSection('commercial portals', () => portalsSec)}
    <div class="zone-eq" data-key="ops-bottom">
      <div class="sub-zone">
        <div class="zone-head"><h2>Active leases &amp; contributions</h2></div>
        ${leases.length ? h`<ul>${leases.map(l => h`<li style="padding:6px 0;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;gap:8px;font-size:12.5px;flex-wrap:wrap;">
          <div>${tag(cap(l.service), 'brass')} <strong>${l.person_id || l.archival_id || 'Unit'}</strong> <span class="quiet">${l.band || ''}</span></div>
          <span class="num muted">${l.age_minutes !== null ? dur(l.age_minutes) + ' old' : ''} · exp ${dur(l.expires_in_minutes)}</span>
        </li>`)}</ul>` : h`<p class="empty">No active blackboard leases right now.</p>`}
        ${recent.length > 0 && h`<div style="margin-top:12px;">
          <div class="small muted" style="margin-bottom:6px;">Latest contribution folders</div>
          <div class="contrib-list">${recent.map(c => h`<span class="contrib-chip ${c.has_second_reading ? 'verified' : ''}" title="${c.run_id} (${c.updated_age_label})"><code>${c.run_id}</code><span class="num muted">${c.updated_age_label}</span></span>`)}</div>
        </div>`}
      </div>
      <div class="sub-zone">
        <div class="zone-head"><h2>Host &amp; source health</h2></div>
        <dl class="sys-dl">
          <div><dt>Sleep guard</dt><dd>${g.active ? tag(`AWAKE · ${dur(g.remaining_minutes)} cap`, g.battery_risk ? 'amber' : 'sage') : tag('Off', r.active ? 'amber' : '')}<span class="small quiet">${g.battery_risk ? 'On battery — requires AC' : g.note || ''}</span></dd></div>
          <div><dt>Power</dt><dd>${pw.on_ac === true ? tag(`AC Power${batt !== null ? ' · ' + Math.round(batt) + '%' : ''}`, 'sage') : pw.on_ac === false ? tag(`BATTERY${batt !== null ? ' · ' + Math.round(batt) + '%' : ''}`, batt <= 25 || g.battery_risk ? 'amber' : '') : h`<span class="muted">Not reported</span>`}</dd></div>
          ${num(dn.total_minutes) > 0 && h`<div><dt>Downtime (7d)</dt><dd class="num">${dur(dn.total_minutes)} across ${plural(num(dn.total_events) || 0, 'event')}</dd></div>`}
          <div><dt>Source freshness</dt><dd><div class="tags">${list(sys.sources).map(x => tag(`${x.name} ${x.age_label}${x.cached ? ' · cached' : ''}`, x.ok === false ? 'amber' : 'line'))}</div></dd></div>
        </dl>
      </div>
    </div>
  `;
}

/* ---------- EXPLORE VIEW (Full-Width Historical Studio) ---------- */
function svgSegments(items, xFn, yFn, valFn) {
  const segs = []; let cur = [];
  items.forEach((item, i) => {
    const v = valFn(item);
    if (v !== null) cur.push(`${xFn(item, i).toFixed(1)},${yFn(v).toFixed(1)}`);
    else if (cur.length) { segs.push(cur); cur = []; }
  });
  if (cur.length) segs.push(cur);
  return segs;
}

function renderCampaignCharts(vz) {
  const camp = obj(vz && vz.campaign);
  const runs = list(camp.runs), hist = list(camp.progress_history);
  const lblA = camp.label_a || 'Line A', lblB = camp.label_b || 'Line B';
  const useArchive = state.campaignScope === 'archive' && hist.length >= 2;
  const W = 960, L = 56, R = 20, plotW = W - L - R;

  if (useArchive) {
    const H = 258, dates = hist.map(r => r.date);
    const tsList = hist.map((r, i) => { const d = toDate(r.date); return d ? d.getTime() : i * 86400000; });
    const tMin = Math.min(...tsList), tMax = Math.max(...tsList), tSpan = Math.max(1, tMax - tMin);
    const xOf = (r, i) => L + ((tsList[i] - tMin) / tSpan) * plotW;
    const pplVals = hist.map(r => num(r.people)).filter(x => x !== null);
    const pMinRaw = pplVals.length ? Math.min(...pplVals) : 0, pMaxRaw = pplVals.length ? Math.max(...pplVals) : 100;
    const pPad = Math.max(10, Math.round((pMaxRaw - pMinRaw) * 0.12));
    const pLo = Math.max(0, pMinRaw - pPad), pHi = pMaxRaw + pPad;
    const p1T = 20, p1H = 88, y1 = v => p1T + p1H - ((v - pLo) / Math.max(1, pHi - pLo)) * p1H;
    const p2T = 140, p2H = 88, y2 = v => p2T + p2H - (Math.max(0, Math.min(100, v)) / 100) * p2H;
    const drawSegs = (segs, color, width, dash) => segs.map(pts => pts.length > 1 ? h`<polyline fill="none" stroke="${color}" stroke-width="${width}" ${dash ? h`stroke-dasharray="${dash}"` : ''} points="${pts.join(' ')}"/>` : h``);
    const xs = hist.map((r, i) => xOf(r, i));
    const hoverCols = hist.map((r, i) => {
      const left = i === 0 ? L : (xs[i - 1] + xs[i]) / 2;
      const right = i === hist.length - 1 ? W - R : (xs[i] + xs[i + 1]) / 2;
      const tip = `${r.date} · People ${int(r.people)} · ${lblA} ${pct(r.line_a_pct)} · ${lblB} ${pct(r.line_b_pct)} · Priority ${pct(r.priority_pct)}`;
      return h`<rect x="${left.toFixed(1)}" y="10" width="${Math.max(2, right - left).toFixed(1)}" height="${H - 26}" fill="transparent" class="camp-col" data-tip="${tip}"/>`;
    });
    const xTicks = [0, Math.floor(hist.length / 2), hist.length - 1].map(i => h`<text x="${xs[i].toFixed(1)}" y="${H - 4}" text-anchor="${i === 0 ? 'start' : i === hist.length - 1 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${dates[i]}</text>`);
    return h`<div data-key="camp-archive">
      <div class="scroll-x"><svg class="chart-svg" style="min-width:600px;" viewBox="0 0 ${W} ${H}" role="group" aria-label="Full archive trajectory">
        <text x="${L}" y="13" font-size="11.5" fill="var(--ink-2)" font-weight="600">Total people (${int(pplVals[0])} → ${int(pplVals[pplVals.length - 1])})</text>
        <line x1="${L}" y1="${p1T + p1H}" x2="${W - R}" y2="${p1T + p1H}" stroke="var(--line)"/>
        <text x="${L - 6}" y="${p1T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(pHi)}</text>
        <text x="${L - 6}" y="${p1T + p1H}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(pLo)}</text>
        ${drawSegs(svgSegments(hist, xOf, y1, r => num(r.people)), 'var(--brass)', '2.2', '')}
        <text x="${L}" y="${p2T - 7}" font-size="11.5" fill="var(--ink-2)" font-weight="600">Online closure % (${lblA} sage · ${lblB} brass · Priority dotted teal)</text>
        <line x1="${L}" y1="${p2T + p2H}" x2="${W - R}" y2="${p2T + p2H}" stroke="var(--line)"/>
        <line x1="${L}" y1="${p2T}" x2="${W - R}" y2="${p2T}" stroke="var(--line)" stroke-dasharray="2 3"/>
        <text x="${L - 6}" y="${p2T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">100%</text>
        ${drawSegs(svgSegments(hist, xOf, y2, r => num(r.line_a_pct)), 'var(--sage)', '2', '')}
        ${drawSegs(svgSegments(hist, xOf, y2, r => num(r.line_b_pct)), 'var(--brass)', '2', '')}
        ${drawSegs(svgSegments(hist, xOf, y2, r => num(r.priority_pct)), 'var(--teal)', '1.6', '4 3')}
        ${xTicks}${hoverCols}
      </svg></div>
      <div class="chart-readout"><span id="camp-readout" class="wrap-any">${state.pinnedCampTip || `Full archive arc (${dates[0]} → ${dates[dates.length - 1]}, ${hist.length} snapshots). Hover any date.`}</span></div>
    </div>`;
  }

  if (runs.length < 2) return h`<p class="empty">Need at least 2 archived runs to plot campaign trajectory.</p>`;
  const H = 352;
  const tsRuns = runs.map((r, i) => { const d = toDate(r.ts_utc); return d ? d.getTime() : i * 3600000; });
  const tMin = Math.min(...tsRuns), tMax = Math.max(...tsRuns), tSpan = tMax - tMin;
  const xs = runs.map((r, i) => tSpan > 0 ? (L + ((tsRuns[i] - tMin) / tSpan) * plotW) : (L + (i / Math.max(1, runs.length - 1)) * plotW));
  const xOf = (r, i) => xs[i];
  const ancVals = runs.map(r => num(r.direct_ancestors)).filter(x => x !== null);
  const aLo = ancVals.length ? Math.max(0, Math.min(...ancVals) - 20) : 0, aHi = ancVals.length ? Math.max(...ancVals) + 15 : 100;
  const p1T = 20, p1H = 72, y1 = v => p1T + p1H - ((v - aLo) / Math.max(1, aHi - aLo)) * p1H;
  const cMax = Math.max(50, ...runs.map(r => num(r.ceilings_total) || 0));
  const p2T = 116, p2H = 72, y2 = v => p2T + p2H - (Math.max(0, v) / cMax) * p2H;
  const validCeilIdx = runs.map((r, i) => (num(r.ceilings_floor) !== null || num(r.ceilings_offline) !== null) ? i : -1).filter(i => i >= 0);
  const areaFromIdx = (topFn, botFn) => validCeilIdx.length < 2 ? '' : 'M' + validCeilIdx.map(i => `${xs[i].toFixed(1)},${y2(topFn(runs[i])).toFixed(1)}`).join('L') + 'L' + validCeilIdx.map(i => `${xs[i].toFixed(1)},${y2(botFn(runs[i])).toFixed(1)}`).reverse().join('L') + 'Z';
  const floorArea = areaFromIdx(r => num(r.ceilings_floor) || 0, () => 0);
  const offArea = areaFromIdx(r => (num(r.ceilings_floor) || 0) + (num(r.ceilings_offline) || 0), r => num(r.ceilings_floor) || 0);
  const p3T = 212, p3H = 64, y3 = v => p3T + p3H - (Math.max(0, Math.min(100, v)) / 100) * p3H;
  const p4T = 298, p4H = 26, barW = Math.max(3, Math.min(8, plotW / Math.max(runs.length * 1.6, 12)));
  const runBars = runs.map((r, i) => {
    const cx = xs[i], left = i === 0 ? L : Math.max(L, (xs[i - 1] + cx) / 2), right = i === runs.length - 1 ? W - R : Math.min(W - R, (cx + xs[i + 1]) / 2);
    const g = String(r.grade || ''), fill = /^A|^B\+?/i.test(g) ? 'var(--sage)' : /^[CDF]/i.test(g) ? 'var(--amber)' : 'var(--ink-3)';
    const sel = (state.pinnedRun || state.defaultRun) === r.run_id;
    const tip = `${r.run_id} (${day(r.ts_utc)}) · Grade ${g || '–'} · Anc ${int(r.direct_ancestors)} (${delta(r.bio_delta)}) · Ceilings ${int(r.ceilings_total)} (${delta(r.ceilings_delta)}) — click to inspect closeout`;
    return h`<g class="camp-run" data-run-id="${r.run_id}" data-tip="${tip}" style="cursor:pointer">
      <rect x="${left.toFixed(1)}" y="14" width="${Math.max(4, right - left).toFixed(1)}" height="${H - 32}" fill="transparent"/>
      <rect x="${Math.max(L, Math.min(W - R - barW, cx - barW / 2)).toFixed(1)}" y="${p4T}" width="${barW.toFixed(1)}" height="${p4H}" rx="2" fill="${fill}" opacity="${sel ? '1' : '0.74'}" stroke="${sel ? 'var(--brass)' : 'none'}" stroke-width="1.5"/>
    </g>`;
  });
  const drawSegs = (segs, color, width) => segs.map(pts => pts.length > 1 ? h`<polyline fill="none" stroke="${color}" stroke-width="${width}" points="${pts.join(' ')}"/>` : h``);
  const xLbls = [0, Math.floor(runs.length / 2), runs.length - 1].map(i => h`<text x="${xs[i].toFixed(1)}" y="${H - 4}" text-anchor="${i === 0 ? 'start' : i === runs.length - 1 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${day(runs[i].ts_utc)}</text>`);
  return h`<div data-key="camp-runs">
    <div class="scroll-x"><svg class="chart-svg" style="min-width:600px;" viewBox="0 0 ${W} ${H}" role="group" aria-label="Campaign trajectory across ${runs.length} runs">
      <text x="${L}" y="13" font-size="11.5" fill="var(--ink-2)" font-weight="600">Direct biological ancestors (${int(ancVals[0])} → ${int(ancVals[ancVals.length - 1])})</text>
      <line x1="${L}" y1="${p1T + p1H}" x2="${W - R}" y2="${p1T + p1H}" stroke="var(--line)"/>
      <text x="${L - 6}" y="${p1T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(aHi)}</text>
      <text x="${L - 6}" y="${p1T + p1H}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(aLo)}</text>
      ${drawSegs(svgSegments(runs, xOf, y1, r => num(r.direct_ancestors)), 'var(--brass)', '2.2')}
      <text x="${L}" y="${p2T - 7}" font-size="11.5" fill="var(--ink-2)" font-weight="600">Verified ceilings (Floor dark · Offline wall teal · Total line)</text>
      <line x1="${L}" y1="${p2T + p2H}" x2="${W - R}" y2="${p2T + p2H}" stroke="var(--line)"/>
      <text x="${L - 6}" y="${p2T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(cMax)}</text>
      ${floorArea && h`<path d="${floorArea}" fill="var(--bar-settled)" opacity="0.45"/>`}
      ${offArea && h`<path d="${offArea}" fill="var(--teal)" opacity="0.32"/>`}
      ${drawSegs(svgSegments(runs, xOf, y2, r => num(r.ceilings_total)), 'var(--teal)', '1.8')}
      <text x="${L}" y="${p3T - 7}" font-size="11.5" fill="var(--ink-2)" font-weight="600">Online closure % (${lblA} sage · ${lblB} brass — dips reflect frontier expansion)</text>
      <line x1="${L}" y1="${p3T + p3H}" x2="${W - R}" y2="${p3T + p3H}" stroke="var(--line)"/>
      <text x="${L - 6}" y="${p3T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">100%</text>
      ${drawSegs(svgSegments(runs, xOf, y3, r => num(r.line_a_pct)), 'var(--sage)', '1.8')}
      ${drawSegs(svgSegments(runs, xOf, y3, r => num(r.line_b_pct)), 'var(--brass)', '1.8')}
      <text x="${L}" y="${p4T - 6}" font-size="11.5" fill="var(--ink-2)" font-weight="600">Run grades — time-spaced (click any bar to inspect closeout)</text>
      ${runBars}${xLbls}
    </svg></div>
    <div class="chart-readout"><span id="camp-readout" class="wrap-any">${state.pinnedCampTip || `${runs.length} archived runs (${day(runs[0].ts_utc)} → ${day(runs[runs.length - 1].ts_utc)}). Hover to scrub; click any bar to inspect its closeout.`}</span></div>
  </div>`;
}

function renderVelocityDots(vz) {
  const vel = obj(vz && vz.campaign && vz.campaign.velocity), allPts = list(vel.points);
  if (!allPts.length) return h`<p class="empty">No velocity samples recorded.</p>`;
  const cohorts = obj(vel.cohorts);
  const pts = state.velCohort === 'all' ? allPts : allPts.filter(p => p.cohort === state.velCohort);
  const coh = obj(cohorts[state.velCohort]);
  const head = h`<div class="zone-head">
    <h2>Run velocity distribution (zeros included)</h2>
    <div class="tags">${['all', 'frontier_v2', 'legacy'].map(c => h`<button type="button" class="pill-btn ${state.velCohort === c ? 'active' : ''}" aria-pressed="${state.velCohort === c ? 'true' : 'false'}" data-vel-cohort="${c}">${c === 'all' ? 'All (' + allPts.length + ')' : c === 'frontier_v2' ? 'frontier_v2 (' + (obj(cohorts.frontier_v2).count || 0) + ')' : 'Legacy (' + (obj(cohorts.legacy).count || 0) + ')'}</button>`)}</div>
  </div>`;
  if (!pts.length) return h`${head}<p class="empty">No velocity samples in "${state.velCohort}".</p>`;
  const rates = pts.map(p => num(p.rate) || 0), sorted = rates.slice().sort((a, b) => a - b);
  const p95 = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))] || 5;
  const maxAxis = Math.max(4, Math.ceil(Math.min(Math.max(...rates, 4), Math.max(8, p95 * 1.25))));
  const W = 900, H = 102, L = 42, R = 36, plotW = W - L - R;
  const xOf = v => L + (Math.min(v, maxAxis) / maxAxis) * plotW;
  const iqrL = coh.iqr_low != null ? xOf(coh.iqr_low) : null, iqrH = coh.iqr_high != null ? xOf(coh.iqr_high) : null, medX = coh.median != null ? xOf(coh.median) : null;
  const buckets = {}, overflow = {}; let clippedCount = 0; const dots = [];
  for (const p of pts) {
    const r = num(p.rate) || 0, clipped = r > maxAxis; if (clipped) clippedCount++;
    const cx = xOf(r), bx = Math.round(cx / 8);
    buckets[bx] = (buckets[bx] || 0) + 1;
    const rank = buckets[bx] - 1;
    if (rank >= 7) { overflow[bx] = { x: cx, total: buckets[bx] }; continue; }
    const y = 56 - rank * 6.5;
    const fill = r === 0 ? 'var(--ink-3)' : p.cohort === 'frontier_v2' ? 'var(--brass)' : 'var(--teal)';
    dots.push(h`<circle cx="${cx.toFixed(1)}" cy="${y.toFixed(1)}" r="${clipped ? 4.5 : 3.5}" fill="${fill}" opacity="${r === 0 ? '0.68' : '0.9'}" stroke="${clipped ? 'var(--amber)' : 'none'}" stroke-width="1.5"><title>${p.run_id}: ${r.toFixed(2)}/hr (${p.cohort})</title></circle>`);
  }
  const stackBadges = Object.values(overflow).map(b => h`<text x="${b.x.toFixed(1)}" y="11" text-anchor="middle" font-size="10" font-weight="600" fill="var(--ink-2)" class="num">×${b.total}</text>`);
  const ticks = [0, maxAxis * 0.25, maxAxis * 0.5, maxAxis * 0.75, maxAxis].map((v, i) => h`<text x="${xOf(v).toFixed(1)}" y="${H - 4}" text-anchor="${i === 0 ? 'start' : i === 4 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${v.toFixed(v % 1 ? 1 : 0)}${i === 4 ? '+/hr' : ''}</text>`);
  return h`${head}
    <p class="small quiet" style="margin-bottom:8px;">Median <strong class="num">${coh.median != null ? coh.median.toFixed(2) : '–'}/hr</strong> · IQR <span class="num">${coh.iqr_low != null ? coh.iqr_low.toFixed(2) : '–'}–${coh.iqr_high != null ? coh.iqr_high.toFixed(2) : '–'}</span> · <strong class="num">${int(coh.zero_count)}</strong> zero-yield of <span class="num">${int(coh.count)}</span>${clippedCount > 0 ? h` · <span class="t-amber num">${clippedCount} outlier${clippedCount === 1 ? '' : 's'} &gt;${maxAxis}/hr pinned right</span>` : ''}.</p>
    <div class="scroll-x"><svg class="chart-svg" style="min-width:520px;" viewBox="0 0 ${W} ${H}" role="img" aria-label="Velocity dot plot">
      <line x1="${L}" y1="74" x2="${W - R}" y2="74" stroke="var(--line)"/>
      <line x1="${L}" y1="16" x2="${L}" y2="80" stroke="var(--line-strong)" stroke-dasharray="2 2"/>
      ${iqrL !== null && iqrH !== null && h`<rect x="${iqrL.toFixed(1)}" y="66" width="${Math.max(2, iqrH - iqrL).toFixed(1)}" height="14" rx="3" fill="var(--brass-bg)" stroke="var(--brass)" stroke-width="1"/>`}
      ${medX !== null && h`<line x1="${medX.toFixed(1)}" y1="62" x2="${medX.toFixed(1)}" y2="84" stroke="var(--brass)" stroke-width="2.2"/>`}
      ${dots}${stackBadges}${ticks}
    </svg></div>`;
}

function renderPedigreeFan(vz) {
  const lin = obj(vz && vz.lineage), allBio = list(lin.bio_lines), persps = list(lin.perspectives);
  const sideIds = persps.length ? persps.map(p => p.id) : [...new Set(allBio.map(l => l.side).filter(Boolean))];
  if (!state.fanSide || !sideIds.includes(state.fanSide)) {
    const withOpen = sideIds.find(sid => allBio.some(l => l.side === sid && l.open_leaves > 0));
    state.fanSide = withOpen || sideIds[0] || '';
  }
  const bio = allBio.filter(l => l.side === state.fanSide), prio = list(lin.priority_lines);
  const cx = 190, cy = 186;
  const arcPath = (r1, r2, a1, a2) => {
    const rad = d => (d * Math.PI) / 180;
    const x1 = cx + r2 * Math.cos(rad(a1)), y1 = cy + r2 * Math.sin(rad(a1));
    const x2 = cx + r2 * Math.cos(rad(a2)), y2 = cy + r2 * Math.sin(rad(a2));
    const x3 = cx + r1 * Math.cos(rad(a2)), y3 = cy + r1 * Math.sin(rad(a2));
    const x4 = cx + r1 * Math.cos(rad(a1)), y4 = cy + r1 * Math.sin(rad(a1));
    return `M${x1.toFixed(1)},${y1.toFixed(1)} A${r2},${r2} 0 0,1 ${x2.toFixed(1)},${y2.toFixed(1)} L${x3.toFixed(1)},${y3.toFixed(1)} A${r1},${r1} 0 0,0 ${x4.toFixed(1)},${y4.toFixed(1)} Z`;
  };
  const petals = [];
  const n = Math.max(1, bio.length), step = 180 / n;
  petals.push(h`<path d="${arcPath(0, 36, 180, 360)}" fill="var(--surface-2)" stroke="var(--line-strong)"/>`);
  petals.push(h`<text x="${cx}" y="${cy - 10}" text-anchor="middle" font-size="11.5" font-weight="600" fill="var(--ink)">${perspLabel(lin, state.fanSide)}</text>`);
  for (let i = 0; i < 2; i++) petals.push(h`<path d="${arcPath(38, 66, 180 + i * 90, 270 + i * 90)}" fill="var(--bg-2)" stroke="var(--line)"/>`);
  for (let i = 0; i < 4; i++) petals.push(h`<path d="${arcPath(68, 102, 180 + i * 45, 225 + i * 45)}" fill="var(--bg-2)" stroke="var(--line)"/>`);
  bio.forEach((ln, i) => {
    const a1 = 180 + i * step, a2 = a1 + step, mid = (a1 + a2) / 2, rad = (mid * Math.PI) / 180;
    const tx = cx + 138 * Math.cos(rad), ty = cy + 138 * Math.sin(rad);
    const fill = ln.open_leaves > 0 ? 'var(--petal-open)' : ln.needs_proof > 0 ? 'var(--petal-proof)' : 'var(--petal-closed)';
    const sel = state.selectedLine === ln.id, dimmed = Boolean(state.selectedLine && !sel);
    const shortLbl = (ln.short_name || ln.id).split(' ').slice(-1)[0].slice(0, 10);
    petals.push(h`<g class="fan-petal" data-line-id="${ln.id}" tabindex="0" role="button" aria-pressed="${sel ? 'true' : 'false'}" aria-label="${ln.short_name}: ${ln.open_leaves} open, ${ln.ancestors} ancestors">
      <path d="${arcPath(105, 168, a1 + 0.6, a2 - 0.6)}" fill="${dimmed ? 'var(--surface-2)' : fill}" stroke="${sel ? 'var(--ink)' : 'var(--bg)'}" stroke-width="${sel ? '2' : '1.2'}"/>
      <text x="${tx.toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="600" fill="${dimmed ? 'var(--ink-2)' : 'var(--petal-ink)'}" transform="rotate(${(mid + 90).toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)})">${shortLbl}</text>
    </g>`);
  });
  return h`<div class="sub-zone fan-wrap" data-key="pedigree-fan">
    <div class="zone-head" style="width:100%;">
      <h2>Pedigree selector (fixed bio slots)</h2>
      <div class="tags">${sideIds.map(sid => h`<button type="button" class="pill-btn ${state.fanSide === sid ? 'active' : ''}" aria-pressed="${state.fanSide === sid ? 'true' : 'false'}" data-fan-side="${sid}">${perspLabel(lin, sid)}</button>`)}</div>
    </div>
    <svg class="chart-svg" style="max-width:380px;" viewBox="0 0 380 198" role="group" aria-label="4-generation biological pedigree fan">${petals}</svg>
    <p class="chart-cap" style="width:100%;">Select any petal to cross-filter. Step-family &amp; in-law lines stay outside biological rings:</p>
    <div class="tags" style="width:100%;margin-top:8px;">${prio.map(p => h`<button type="button" class="pill-btn ${state.selectedLine === p.id ? 'active' : ''}" aria-pressed="${state.selectedLine === p.id ? 'true' : 'false'}" data-line-id="${p.id}">${p.short_name} (${int(p.open_leaves)} open)</button>`)}</div>
  </div>`;
}

function renderDepthDotPlot(vz) {
  const lin = obj(vz && vz.lineage), all = [...list(lin.bio_lines), ...list(lin.priority_lines)];
  const rows = all.slice().sort((a, b) => (a.earliest_year || 9999) - (b.earliest_year || 9999));
  const minY = 1450, maxY = 1930, W = 520, L = 138, R = 64, rowH = 19, T = 20, plotW = W - L - R, H = T + rows.length * rowH + 10;
  const xOf = yr => L + ((Math.max(minY, Math.min(maxY, yr)) - minY) / (maxY - minY)) * plotW;
  const ticks = [1500, 1600, 1700, 1800, 1900].map(yr => h`<g><line x1="${xOf(yr).toFixed(1)}" y1="${T - 4}" x2="${xOf(yr).toFixed(1)}" y2="${H - 6}" stroke="var(--line)" stroke-dasharray="2 3"/><text x="${xOf(yr).toFixed(1)}" y="12" text-anchor="middle" font-size="10" fill="var(--ink-3)" class="num">${yr}</text></g>`);
  const items = rows.map((ln, idx) => {
    const y = T + idx * rowH + 10, sel = state.selectedLine === ln.id, dim = state.selectedLine && !sel, yr = num(ln.earliest_year);
    const fill = ln.kinship !== 'biological' ? 'var(--teal)' : ln.open_leaves > 0 ? 'var(--brass)' : 'var(--sage)';
    return h`<g data-line-id="${ln.id}" tabindex="0" role="button" aria-pressed="${sel ? 'true' : 'false'}" style="cursor:pointer;opacity:${dim ? '0.45' : '1'}">
      <text x="2" y="${y + 3}" font-size="11" fill="${sel ? 'var(--brass)' : 'var(--ink-2)'}" font-weight="${sel ? '600' : '400'}">${(ln.short_name || ln.id).slice(0, 20)}</text>
      ${yr !== null ? h`<line x1="${xOf(yr).toFixed(1)}" y1="${y}" x2="${xOf(1920).toFixed(1)}" y2="${y}" stroke="${fill}" stroke-width="1.5" opacity="0.45"/><circle cx="${xOf(yr).toFixed(1)}" cy="${y}" r="3.6" fill="${fill}"/><text x="${(xOf(yr) - 6).toFixed(1)}" y="${y + 3}" text-anchor="end" font-size="9.5" fill="var(--ink-3)" class="num">${yr}</text>` : h`<text x="${L + 6}" y="${y + 3}" font-size="10" fill="var(--ink-3)" font-style="italic">undated</text>`}
      <text x="${W - 4}" y="${y + 3}" text-anchor="end" font-size="10" fill="var(--ink-3)" class="num">G${ln.max_gen || '–'}</text>
    </g>`;
  });
  return h`<div class="sub-zone" data-key="depth-dots">
    <div class="zone-head"><h2>Historical depth &amp; generation reach</h2><span class="finding">Earliest year · Max gen</span></div>
    <div class="scroll-x"><svg class="chart-svg" style="min-width:380px;" viewBox="0 0 ${W} ${H}" role="group" aria-label="Historical depth dot plot">${ticks}${items}</svg></div>
    <p class="chart-cap">Brass = open bio · Sage = closed bio · Teal = priority step/in-law.</p>
  </div>`;
}

function renderGeography(vz) {
  const geo = obj(vz && vz.geography), worlds = list(geo.worlds), places = list(geo.places);
  const W = 460, H = 216, lonMin = -132, lonMax = 28, latMin = 12, latMax = 62;
  const px = lon => ((lon - lonMin) / (lonMax - lonMin)) * W, py = lat => H - ((lat - latMin) / (latMax - latMin)) * H;
  const worldColor = {}; for (const w of worlds) worldColor[w.id] = safeColor(w.color, 'var(--brass)');
  let plottedCount = 0, unclassifiedCount = 0; const dots = [];
  for (const pl of places) {
    if (!worldColor[pl.setting]) unclassifiedCount++;
    if (pl.lon < lonMin || pl.lon > lonMax || pl.lat < latMin || pl.lat > latMax) continue;
    plottedCount++;
    const active = !state.selectedWorld || pl.setting === state.selectedWorld;
    dots.push(h`<circle cx="${px(pl.lon).toFixed(1)}" cy="${py(pl.lat).toFixed(1)}" r="${state.selectedWorld && pl.setting === state.selectedWorld ? 4.4 : 3.0}" fill="${worldColor[pl.setting] || 'var(--brass)'}" opacity="${active ? '0.9' : '0.18'}"><title>${pl.name}${pl.modern && pl.modern !== pl.name ? ' → ' + pl.modern : ''} (${pl.region})</title></circle>`);
  }
  const croppedCount = places.length - plottedCount;
  const selPlaces = state.selectedWorld ? places.filter(p => p.setting === state.selectedWorld).slice(0, 10) : [];
  return h`<section data-key="explore-geo">
    <div class="zone" style="padding-bottom:8px;"><div class="zone-head" style="margin-bottom:0;">
      <h2>Geographic &amp; archival horizon</h2>
      <span class="finding">${worlds.length} worlds · ${plottedCount} of ${places.length} geocoded places plotted${croppedCount > 0 ? ` (${croppedCount} outside crop)` : ''}</span>
    </div></div>
    <div class="zone-eq">
      <div class="sub-zone">
        <div class="scroll-x"><table class="data-table">
          <thead><tr><th>World</th><th class="r">Anc</th><th class="r">Open</th><th class="r">Proof</th><th class="r">Earliest</th><th class="r">Places</th></tr></thead>
          <tbody>${worlds.map(w => h`<tr class="${state.selectedWorld === w.id ? 'selected' : ''}">
            <td><button type="button" class="world-btn" data-world-id="${w.id}" aria-pressed="${state.selectedWorld === w.id ? 'true' : 'false'}"><span class="world-dot" style="background:${safeColor(w.color, 'var(--brass)')}"></span>${w.short}</button></td>
            <td class="r num">${int(w.ancestors)}</td>
            <td class="r num ${w.open_leaves > 0 ? 't-brass' : 'muted'}">${int(w.open_leaves)}</td>
            <td class="r num muted">${int(w.needs_proof)}</td>
            <td class="r num muted">${w.earliest_year || '–'}</td>
            <td class="r num muted">${int(w.places_count)}</td>
          </tr>`)}</tbody>
        </table></div>
        <p class="chart-cap">Select a world to highlight its parishes.${unclassifiedCount > 0 ? ` ${int(unclassifiedCount)} places fall outside configured worlds.` : ''}</p>
      </div>
      <div class="sub-zone">
        <div class="map-regions" aria-hidden="true"><span>North America</span><span>Caribbean</span><span>Europe &amp; Mediterranean</span></div>
        <svg class="chart-svg" viewBox="0 0 ${W} ${H}" style="background:var(--surface-2);border-radius:6px;border:1px solid var(--line);" role="img" aria-label="Offline archival locator map">
          ${[20, 35, 50].map(lat => h`<line x1="0" y1="${py(lat).toFixed(1)}" x2="${W}" y2="${py(lat).toFixed(1)}" stroke="var(--line)" stroke-dasharray="2 4"/>`)}
          ${[-120, -80, -40, 0].map(lon => h`<line x1="${px(lon).toFixed(1)}" y1="0" x2="${px(lon).toFixed(1)}" y2="${H}" stroke="var(--line)" stroke-dasharray="2 4"/>`)}
          ${dots}
        </svg>
        ${selPlaces.length > 0 && h`<div class="tags" style="margin-top:8px;">${selPlaces.map(p => tag(p.modern && p.modern !== p.name ? `${p.name} → ${p.modern}` : p.name, 'line'))}</div>`}
      </div>
    </div>
  </section>`;
}

function renderCloseoutInspector(st) {
  const res = obj(st.results), run = obj(st.run);
  const s = res.summary && typeof res.summary === 'object' ? res.summary : null;
  const sel = res.selected_run_id || (s && s.run_id) || run.run_id || '';
  const runs = list(res.available_runs);
  const fromBullet = b => {
    const raw = String(b).replace(/^\s*[-*]\s+/, '');
    const m = raw.match(/^\*\*(.+?)\*\*:?\s*([\s\S]+)$/);
    return m ? { lead: m[1].replace(/:$/, ''), text: m[2] } : { lead: '', text: raw };
  };
  const finds = list(s && s.highlights_bullets).map(fromBullet), walls = list(s && s.wall_bullets).map(fromBullet), asks = list(s && s.needs_input_bullets).map(fromBullet);
  const storyRow = item => h`<li class="story">${item.lead && h`<p class="lead"><b>${item.lead}</b></p>`}<p>${inline(item.text)}</p></li>`;
  let body;
  if (s) {
    const m = obj(s.headline_metrics), g = String(s.verdict_grade || ''), tone = /^A|^B\+?/i.test(g) ? 'sage' : /^[CDF]/i.test(g) ? 'amber' : '';
    const cells = [
      ['Combined', pct(m.combined_pct)], [m.label_a || 'Line A', pct(m.line_a_pct)], [m.label_b || 'Line B', pct(m.line_b_pct)],
      ['Bio ancestors', int(m.direct_bio_ancestors) + ' (' + delta(m.bio_delta) + ')'],
      ['Bio portraits', m.portraits_eligible != null ? `${int(m.portraits_covered)}/${int(m.portraits_eligible)}` : int(m.portraits_covered)],
      ['Ceilings', int(m.ceilings) + ' (' + delta(m.ceilings_delta) + ')'],
      ['Originals', int(m.evidence_files) + ' (' + delta(m.evidence_delta) + ')']
    ];
    body = h`<div class="verdict">
      <div class="grade ${tone}">${g || '–'}</div>
      <div><strong style="font:600 18px/1.2 var(--serif);">${s.verdict_label || 'Run closeout'}</strong>${s.verdict_summary && h`<p class="small">${inline(s.verdict_summary)}</p>`}<p class="small muted num">${[s.waves != null && plural(s.waves, 'wave'), s.active_hours != null && dur(s.active_hours * 60) + ' active', s.stop_reason && 'stop: ' + s.stop_reason].filter(Boolean).join(' · ')}</p></div>
    </div>
    <dl class="metrics-7">${cells.map(([k, v]) => h`<div class="metric"><dt>${k}</dt><dd class="kpi-num">${v}</dd></div>`)}</dl>
    <div class="editorial">
      <div><h3 class="rail-title" style="margin-bottom:8px;">Standout highlights</h3>${finds.length ? h`<ul>${finds.map(storyRow)}</ul>` : h`<p class="empty">No highlights recorded.</p>`}</div>
      <div>
        ${asks.length > 0 && h`<div style="margin-bottom:14px;"><h3 class="rail-title t-red" style="margin-bottom:6px;">Needs your input</h3><ul>${asks.map(storyRow)}</ul></div>`}
        <div style="margin-bottom:14px;"><h3 class="rail-title" style="margin-bottom:6px;">Next best strike</h3><div class="strike">${s.next_best_strike ? inline(s.next_best_strike) : h`<span class="muted">None recorded.</span>`}</div></div>
        <div><h3 class="rail-title" style="margin-bottom:6px;">Walls</h3>${walls.length ? h`<ul>${walls.map(storyRow)}</ul>` : h`<p class="empty">No new walls recorded.</p>`}</div>
      </div>
    </div>
    ${s.markdown && h`<details class="full" data-key="md-${sel}"><summary>${icon('chev')}Full closeout report (${sel})</summary><div class="md">${markdown(s.markdown)}</div></details>`}`;
  } else body = h`<p class="empty">Selected run (${sel || 'none'}) does not have a finalized closeout summary yet.</p>`;

  return h`<section class="zone" data-key="explore-closeout">
    <div class="zone-head">
      <h2>Run closeout inspector</h2>
      <div class="right">
        <span class="small muted">Decoupled from live status</span>
        ${runs.length > 0 && h`<select id="run-select" class="sel" aria-label="Select run">${runs.map(r => h`<option value="${r.run_id}" data-key="${r.run_id}">${r.run_id}${r.grade ? ' · ' + r.grade : ''}${r.run_id === run.run_id && run.active ? ' · live' : ''}</option>`)}</select>`}
      </div>
    </div>
    ${body}
  </section>`;
}

function renderExplore(st, vz) {
  const camp = obj(vz && vz.campaign), runsCnt = list(camp.runs).length, hist = list(camp.progress_history);
  const firstHist = hist.length && hist[0].date ? day(hist[0].date) + '+' : 'Archive';
  return h`
    <section class="zone" data-key="explore-camp">
      <div class="zone-head">
        <h2>Campaign trajectory</h2>
        <div class="right">
          <button type="button" class="pill-btn ${state.campaignScope === 'runs' ? 'active' : ''}" aria-pressed="${state.campaignScope === 'runs' ? 'true' : 'false'}" data-camp-scope="runs">${runsCnt ? `${runsCnt} Run Closeouts` : 'Run Closeouts'}</button>
          <button type="button" class="pill-btn ${state.campaignScope === 'archive' ? 'active' : ''}" aria-pressed="${state.campaignScope === 'archive' ? 'true' : 'false'}" data-camp-scope="archive">Full Archive Arc (${firstHist})</button>
        </div>
      </div>
      ${safeSection('campaign charts', () => vz ? renderCampaignCharts(vz) : h`<div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div></div>`)}
    </section>
    <section class="zone" data-key="explore-vel">${safeSection('velocity', () => vz ? renderVelocityDots(vz) : h`<div class="skel"><div class="skel-bar lg"></div></div>`)}</section>
    <div class="zone-eq" data-key="explore-fan-depth">
      ${safeSection('pedigree fan', () => vz ? renderPedigreeFan(vz) : h`<div class="skel"><div class="skel-bar lg"></div></div>`)}
      ${safeSection('depth dots', () => vz ? renderDepthDotPlot(vz) : h`<div class="skel"><div class="skel-bar lg"></div></div>`)}
    </div>
    ${safeSection('geography', () => vz ? renderGeography(vz) : h``)}
    ${safeSection('closeout inspector', () => renderCloseoutInspector(st))}
  `;
}

/* ---------- RUN RESULTS VIEW (/results) ---------- */
function renderResultsView(rd) {
  if (!rd) return h`<div class="skel"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>`;
  const hl = obj(rd.headline), runKey = rd.run_id || 'latest', avail = list(rd.available_runs);
  const highlights = list(rd.highlights), groups = list(rd.new_people_groups);
  const upgradesAll = list(rd.proof_upgrades), upgradesTotal = num(rd.proof_upgrades_total) ?? num(hl.proof_upgrades_count) ?? upgradesAll.length;
  const ceilings = list(rd.ceilings_advanced), ceilingsTotal = num(rd.ceilings_advanced_total) ?? ceilings.length;
  const plines = list(rd.priority_lines), deltas = list(rd.merged_deltas);

  const q = (state.deltaFilter || '').trim().toLowerCase();
  const filtDeltas = q ? deltas.filter(d => ((d.id || '') + ' ' + (d.reviewer || '') + ' ' + (d.integrated_date || '')).toLowerCase().includes(q)) : deltas;
  const shownDeltas = filtDeltas.slice(0, state.deltaLimit);
  const filtUpgrades = state.upgradeFilter === 'all' ? upgradesAll : upgradesAll.filter(u => String(u.status || '').toLowerCase() === state.upgradeFilter);
  const shownUpgrades = filtUpgrades.slice(0, state.upgradeLimit);

  const pctBefore = hl.combined_closed_pct_before, pctNow = hl.combined_closed_pct_now;
  const pctStr = (pctBefore != null && pctNow != null) ? `${pct(pctBefore)} → ${pct(pctNow)}` : pctNow != null ? pct(pctNow) : '–';
  const bioSplits = list(hl.bio_splits), bioLines = plines.filter(x => x.kind === 'biological'), secLines = plines.filter(x => x.kind !== 'biological');
  const bioSplitText = bioSplits.length ? bioSplits.map(s => `${s.label} ${delta(s.added)}`).join(' · ') : bioLines.length ? bioLines.map(s => `${s.label} ${delta(s.ancestors_delta)}`).join(' · ') : 'Baseline → Now';
  const secSub = secLines.length ? secLines.map(x => x.label).slice(0, 5).join(' · ') : 'Secondary priority lines';
  const prioFinding = plines.length ? plines.map(x => x.label).join(' · ') : 'Configured biological & priority lines';

  const impactCards = [
    ['People added', delta(hl.people_added), `${int(hl.people_before)} → ${int(hl.people_now)} total`],
    ['Bio ancestors added', delta(hl.bio_ancestors_added), bioSplitText],
    ['Priority-line ancestors', delta(hl.priority_ancestors_added), secSub],
    ['Proof upgrades', int(upgradesTotal), 'Documented / verified / strongly supported'],
    ['New primary sources', delta(hl.sources_added), hl.sources_now != null ? `${int(hl.sources_now)} total sources` : 'From merged deltas'],
    ['Portraits added', delta(hl.portraits_added), hl.portraits_now != null ? `${int(hl.portraits_now)} in archive` : 'Archive total'],
    ['Deltas merged', int(hl.deltas_merged), 'Since baseline date'],
    ['Online closure', pctStr, 'Combined primary lines']
  ];
  const verdict = obj(rd.verdict), liveRunId = obj(state.status && state.status.run).run_id;
  const isHistoricalDiff = Boolean(liveRunId && rd.run_id && rd.run_id !== liveRunId);
  const anyGroupClosed = groups.some((g, idx) => {
    const dk = `pgrp-${runKey}-${g.label}`;
    return Object.prototype.hasOwnProperty.call(state.detailsOpen, dk) ? !state.detailsOpen[dk] : idx >= 1;
  });
  const relArrow = t => /spouse|partner|marriage/i.test(String(t || '')) ? ' ↔ ' : ' → ';

  return h`
    <section class="zone" data-key="results-head">
      <div class="zone-head">
        <div>
          <h2 style="font-size:22px;">Run Results</h2>
          <p class="small quiet">${rd.run_id || 'Latest run'}${rd.started_utc ? ' · baseline ' + when(rd.started_utc) : ''}${rd.phase ? ' · ' + cap(rd.phase) : ''}${verdict.grade ? ' · Grade ' + verdict.grade : ''}</p>
        </div>
        <div class="right">
          ${avail.length > 0 && h`<select id="results-run-select" class="sel" aria-label="Select run results">${avail.map(r => h`<option value="${r}" ${r === rd.run_id ? 'selected' : ''}>${r}</option>`)}</select>`}
          <a class="btn" href="/" data-nav-live="1">← Back to Live Ops</a>
        </div>
      </div>
      ${isHistoricalDiff && h`<div class="feed-note" style="margin-bottom:10px;">Showing baseline-to-current archive delta anchored at <strong>${rd.run_id}</strong> (totals reflect live tree state).</div>`}
      <div class="impact-grid">${impactCards.map(([lbl, val, sub]) => h`<div class="impact-card"><span class="lbl">${lbl}</span><span class="val kpi-num">${val}</span><span class="sub">${sub}</span></div>`)}</div>
    </section>

    <section class="zone" data-key="results-highlights">
      <div class="zone-head"><h2>Breakthroughs &amp; story highlights</h2><span class="finding">${plural(highlights.length, 'recorded highlight')}</span></div>
      ${highlights.length ? h`<div class="story-cards">${highlights.map(n => h`<article class="story-card" data-key="rnote-${n.id}">
        ${discGlyph(n.kind, n.impact)}
        <div><div class="meta">${tag(cap(n.kind || 'find'), n.kind === 'breakthrough' ? 'brass' : n.kind === 'wall' ? '' : 'sage')}${n.line && h`<strong>${n.line}</strong>`}${n.anchor && h`<span>${n.anchor}</span>`}</div><p>${inline(cleanNoteText(n.text, n.line))}</p></div>
        <span class="small muted num">${when(n.ts_utc)}</span>
      </article>`)}</div>` : h`<p class="empty">No run-note highlights recorded yet.</p>`}
    </section>

    <section class="zone" data-key="results-people">
      <div class="zone-head">
        <h2>New ancestors &amp; people added this run</h2>
        <div class="right">
          <span class="finding">${int(rd.new_people_count)} people across ${plural(groups.length, 'branch group')}</span>
          ${groups.length > 1 && h`<button type="button" class="pill-btn" data-toggle-groups="${anyGroupClosed ? 'expand' : 'collapse'}">${anyGroupClosed ? 'Expand all' : 'Collapse all'}</button>`}
        </div>
      </div>
      ${groups.length ? groups.map((g, idx) => h`<details class="people-group" data-key="pgrp-${runKey}-${g.label}" ${idx === 0 ? 'open' : ''}>
        <summary><span class="grp-left">${icon('chev')}${g.label}</span>${tag(int(g.count) + ' added', 'brass')}</summary>
        <ul class="people-list">${list(g.people).map(p => h`<li class="person-row">
          <div><strong>${p.name}</strong>${p.branch && h`<div class="small muted">${p.branch}</div>`}</div>
          <div class="num small">${p.lifespan || 'undated'}</div>
          <div class="small quiet">${p.place || '–'}</div>
          <div class="small muted num">${p.sources_count ? plural(p.sources_count, 'src') : ''}</div>
        </li>`)}</ul>
      </details>`) : h`<p class="empty">No new people added since the baseline snapshot.</p>`}
    </section>

    <section class="zone" data-key="results-proof">
      <div class="zone-head">
        <h2>Proof upgrades &amp; mystery bridges</h2>
        <div class="right">
          <span class="finding">${int(upgradesTotal)} total${upgradesAll.length < upgradesTotal ? ` (latest ${upgradesAll.length} returned)` : ''} · ${int(ceilingsTotal)} ceilings</span>
          ${upgradesAll.length > 0 && h`<div class="tags">${['all', 'documented', 'verified', 'strongly_supported'].map(f => h`<button type="button" class="pill-btn ${state.upgradeFilter === f ? 'active' : ''}" aria-pressed="${state.upgradeFilter === f ? 'true' : 'false'}" data-upgrade-filter="${f}">${f === 'all' ? 'All' : cap(f.replace(/_/g, ' '))}</button>`)}</div>`}
        </div>
      </div>
      ${shownUpgrades.length ? h`<div class="scroll-x"><table class="data-table">
        <thead><tr><th>Status</th><th>Relationship</th><th>Type</th><th class="r">Sources</th><th>Note</th></tr></thead>
        <tbody>${shownUpgrades.map(u => {
          const stStr = String(u.status || 'updated');
          return h`<tr>
            <td>${tag(stStr.replace(/_/g, ' '), stStr === 'documented' || stStr === 'verified' ? 'sage' : 'brass')}</td>
            <td><strong>${u.parent_name || u.parent || '?'}</strong>${u.child_name || u.child ? h`${relArrow(u.type)}${u.child_name || u.child}` : ''}${u.contribution_id && h`<div class="small muted num">${u.contribution_id}</div>`}</td>
            <td class="small muted">${u.type || u.action || '–'}</td>
            <td class="r num small">${int(u.sources_count)}</td>
            <td class="small quiet note-cell">${u.note || '–'}</td>
          </tr>`;
        })}</tbody>
      </table></div>
      ${filtUpgrades.length > shownUpgrades.length && h`<div class="pager-bar">
        <span>Showing ${shownUpgrades.length} of ${filtUpgrades.length} matching returned upgrades${upgradesAll.length < upgradesTotal ? ` (${upgradesTotal} total)` : ''}</span>
        <div class="row-actions">
          <button type="button" class="btn" data-more-upgrades="${UPGRADE_PAGE}">Show ${Math.min(UPGRADE_PAGE, filtUpgrades.length - shownUpgrades.length)} more</button>
          <button type="button" class="btn" data-more-upgrades="all">Show all ${filtUpgrades.length} returned</button>
        </div>
      </div>`}` : h`<p class="empty">No matching proof upgrades in returned deltas.</p>`}
      ${ceilings.length > 0 && h`<div style="margin-top:14px;padding-top:10px;border-top:1px solid var(--line);">
        <div class="rail-title" style="margin-bottom:6px;">Ceilings &amp; hypotheses advanced${ceilings.length < ceilingsTotal ? ` (${ceilings.length} of ${ceilingsTotal} returned)` : ''}</div>
        <div class="tags">${ceilings.map(c => tag(`${c.label}${c.state ? ' · ' + c.state : ''}`, 'line'))}</div>
      </div>`}
    </section>

    <section class="zone" data-key="results-priority">
      <div class="zone-head"><h2>Priority line progress</h2><span class="finding">${prioFinding}</span></div>
      <div class="scroll-x">${plines.length ? h`<table class="data-table">
        <thead><tr><th>Line</th><th>Kind</th><th class="r">Closure</th><th class="r">Δ pp</th><th class="r">Ancestors</th><th class="r">Open</th><th class="r">Proof</th></tr></thead>
        <tbody>${plines.map(ln => h`<tr>
          <td><strong>${ln.label}</strong></td>
          <td>${tag(ln.kind === 'biological' ? 'Biological' : 'Priority', ln.kind === 'biological' ? 'sage' : 'line')}</td>
          <td class="r num">${pct(ln.closed_pct_now)}</td>
          <td class="r num ${num(ln.delta_pp) > 0 ? 't-sage' : 'muted'}">${ln.delta_pp != null ? (ln.delta_pp > 0 ? '+' : '') + Number(ln.delta_pp).toFixed(1) : '–'}</td>
          <td class="r num">${int(ln.ancestors_now)}${ln.ancestors_delta ? h` <span class="small t-sage">(${delta(ln.ancestors_delta)})</span>` : ''}</td>
          <td class="r num">${ln.open_leaves != null ? int(ln.open_leaves) : '–'}</td>
          <td class="r num">${ln.needs_proof != null ? int(ln.needs_proof) : '–'}</td>
        </tr>`)}</tbody>
      </table>` : h`<p class="empty">No priority-line snapshot available.</p>`}</div>
    </section>

    <section class="zone" data-key="results-deltas">
      <div class="zone-head">
        <h2>Merged deltas ledger</h2>
        <div class="right">
          <input id="delta-search" class="search-in" type="search" autocomplete="off" spellcheck="false" placeholder="Filter returned deltas by ID or reviewer…" value="${state.deltaFilter || ''}" aria-label="Filter merged deltas">
          <span class="small muted num">${filtDeltas.length} / ${deltas.length} returned</span>
        </div>
      </div>
      ${shownDeltas.length ? h`<div class="scroll-x"><table class="data-table">
        <thead><tr><th>Contribution</th><th>Date</th><th>Reviewer</th><th class="r">People</th><th class="r">Sources</th><th class="r">Coverage</th></tr></thead>
        <tbody>${shownDeltas.map(d => h`<tr>
          <td class="num small"><code>${d.id}</code></td>
          <td class="num small muted">${d.integrated_date || '–'}</td>
          <td class="small">${d.reviewer || h`<span class="muted">—</span>`}</td>
          <td class="r num">${d.added_people_count ? h`<strong class="t-sage">+${int(d.added_people_count)}</strong>` : h`<span class="muted">0</span>`}</td>
          <td class="r num">${d.added_sources_count ? h`+${int(d.added_sources_count)}` : h`<span class="muted">0</span>`}</td>
          <td class="r num">${d.added_coverage_count ? h`+${int(d.added_coverage_count)}` : h`<span class="muted">0</span>`}</td>
        </tr>`)}</tbody>
      </table></div>
      ${filtDeltas.length > shownDeltas.length && h`<div class="pager-bar">
        <span>Showing ${shownDeltas.length} of ${filtDeltas.length} matching returned deltas</span>
        <div class="row-actions">
          <button type="button" class="btn" data-more-deltas="${DELTA_PAGE}">Show ${Math.min(DELTA_PAGE, filtDeltas.length - shownDeltas.length)} more</button>
          <button type="button" class="btn" data-more-deltas="all">Show all ${filtDeltas.length} returned</button>
        </div>
      </div>`}` : h`<p class="empty">No merged deltas match your filter.</p>`}
    </section>
  `;
}

/* ---------- Contextual Slide-Over Inspector Drawer ---------- */
function renderInspector() {
  const ins = state.inspector;
  if (!ins) return;
  const st = state.status, vz = state.viz;
  let kicker = 'Inspector', title = 'Details', body = h`<p class="empty">Item is no longer active.</p>`;

  if (ins.type === 'thread' && st) {
    const t = list(obj(st.fleet).threads).find(x => x.worker_id === ins.id);
    kicker = 'Thread Inspector';
    if (t) {
      const tk = cleanTaskLabel(t.task);
      title = `${cap(t.provider || 'Agent')} · Plane ${t.plane || 2}`;
      body = h`
        <div class="insp-grid">
          <dl class="insp-kv"><dt>Model / Role</dt><dd class="num">${[...new Set([t.model, t.role].filter(Boolean))].join(' · ') || 'worker'}</dd></dl>
          <dl class="insp-kv"><dt>Elapsed</dt><dd class="num">${t.elapsed_minutes != null ? dur(t.elapsed_minutes) : 'live'}</dd></dl>
          <dl class="insp-kv"><dt>Signal / PID</dt><dd class="num">${t.signal || 'active'}${t.pid ? ' · ' + t.pid : ''}</dd></dl>
          <dl class="insp-kv"><dt>Lock / Lease</dt><dd class="num">${t.expires_in_minutes != null ? dur(t.expires_in_minutes) + ' remaining' : 'no lock expiry'}</dd></dl>
        </div>
        <div class="insp-block"><h3>Active Task</h3><div class="wrap-any"><strong>${tk.text}</strong></div>${tk.full && h`<div class="small muted num wrap-any" style="margin-top:6px;">${tk.full}</div>`}</div>
        <div class="insp-block"><h3>Target Family Line</h3>${t.line_label ? h`<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;"><span><strong>${t.line_label}</strong>${t.person_name ? ' · ' + t.person_name : ''}</span><button type="button" class="pill-btn" data-line-id="${t.line_id}">${state.selectedLine === t.line_id ? 'Clear filter' : 'Cross-filter line'}</button></div>` : h`<span class="muted">Unscoped / multi-branch sweep</span>`}</div>
      `;
    }
  } else if (ins.type === 'portal' && st) {
    const p = list(st.portals).find(x => x.origin === ins.id);
    const hm = list(vz && vz.ops_timeline && vz.ops_timeline.portal_heatmaps).find(x => x.origin === ins.id);
    kicker = 'Portal Inspector';
    if (p) {
      title = p.label || p.origin;
      const url = safeUrl(p.login_url);
      body = h`
        <div class="insp-grid">
          <dl class="insp-kv"><dt>Status</dt><dd>${tag(p.status_label || p.status, portalTone(p.status))}</dd></dl>
          <dl class="insp-kv"><dt>Checked</dt><dd class="num">${p.checked_age_label || '–'}</dd></dl>
          <dl class="insp-kv"><dt>Past Hour</dt><dd class="num">${int(p.usage_last_hour)}${p.max_queries_per_hour ? ' / ' + int(p.max_queries_per_hour) : ''}</dd></dl>
          <dl class="insp-kv"><dt>Past 24 Hours</dt><dd class="num">${int(p.usage_last_24h)}${p.max_queries_per_day ? ' / ' + int(p.max_queries_per_day) : ''}</dd></dl>
        </div>
        <div class="insp-block"><h3>Browser Ownership</h3><p>${p.browser_owner_label || ownerFull(p.browser_owner)}</p>${p.aimd_scale && p.aimd_scale < 0.99 && h`<p class="small t-amber" style="margin-top:4px;">AIMD throttled to ${Math.round(p.aimd_scale * 100)}% speed</p>`}</div>
        ${p.active_session && h`<div class="insp-block"><h3>Active Session</h3><p class="num">${p.active_session.owner} · ${dur(p.active_session.age_minutes)} elapsed · expires in ${dur(p.active_session.expires_in_minutes)}</p></div>`}
        ${hm && h`<div class="insp-block"><h3>7-Day × 24h Usage Rhythm</h3>${renderHeatStrip(hm)}</div>`}
        <div class="row-actions" style="justify-content:flex-start;">
          ${url && h`<a class="btn" href="${url}" target="_blank" rel="noopener">Open ${p.label} ${icon('ext')}</a>`}
          ${/auth_expired|login_expired/i.test(String(p.status || '')) && h`<button type="button" class="btn" data-ack-signin="${p.origin}">I signed in — recheck</button>`}
        </div>
      `;
    }
  } else if (ins.type === 'line' && vz) {
    const lin = obj(vz.lineage);
    const all = [...list(lin.bio_lines), ...list(lin.priority_lines)];
    const ln = all.find(x => x.id === ins.id);
    kicker = 'Lineage Inspector';
    if (ln) {
      title = ln.short_name || ln.name;
      const notes = list(vz.discoveries && vz.discoveries.notes).filter(n => n.matched_line_id === ln.id).slice(0, 5);
      body = h`
        <div class="insp-grid">
          <dl class="insp-kv"><dt>Ancestors</dt><dd class="num">${ln.ancestors_start != null && ln.ancestors > ln.ancestors_start ? `${int(ln.ancestors_start)} → ${int(ln.ancestors)}` : int(ln.ancestors)}</dd></dl>
          <dl class="insp-kv"><dt>Open / Proof</dt><dd class="num"><span class="t-brass">${int(ln.open_leaves)}</span> / ${int(ln.needs_proof)}</dd></dl>
          <dl class="insp-kv"><dt>Earliest · Max Gen</dt><dd class="num">${ln.earliest_year || 'undated'} · G${ln.max_gen || '–'}</dd></dl>
          <dl class="insp-kv"><dt>Kinship</dt><dd>${ln.kinship === 'biological' ? perspLabel(lin, ln.side) + ' · Bio' : cap(String(ln.kinship || 'priority').replace(/_/g, ' '))}</dd></dl>
        </div>
        <div class="insp-block">
          <h3>Weighted Frontier Breakdown</h3>
          <div class="small num muted">Settled ${pct(ln.hard_closed_pct)} · Exhausted ${pct(ln.soft_exhausted_pct)} · Proof ${pct(ln.needs_proof_pct)} · Open ${pct(ln.open_pct)}</div>
        </div>
        <div class="row-actions" style="justify-content:flex-start;">
          <button type="button" class="btn" data-line-id="${ln.id}">${state.selectedLine === ln.id ? 'Clear dashboard filter' : 'Cross-filter dashboard by this line'}</button>
        </div>
        <div class="insp-block">
          <h3>Recent Discoveries (${notes.length})</h3>
          ${notes.length ? h`<ul style="display:grid;gap:8px;">${notes.map(n => h`<li class="small"><strong class="num muted">${when(n.ts_utc)}</strong> — ${inline(cleanNoteText(n.text, n.line))}</li>`)}</ul>` : h`<p class="small muted">No discovery notes logged for this line yet.</p>`}
        </div>
      `;
    }
  } else if (ins.type === 'note' && vz) {
    const n = list(vz.discoveries && vz.discoveries.notes).find(x => String(x.id) === String(ins.id));
    kicker = 'Discovery Note';
    if (n) {
      title = n.line || cap(n.kind || 'Highlight');
      body = h`
        <div class="tags">${tag(cap(n.kind || 'find'), n.kind === 'breakthrough' ? 'brass' : 'sage')}${n.anchor && tag(n.anchor, 'line')}${n.ts_utc && tag(when(n.ts_utc), 'line')}</div>
        <div class="insp-block"><p>${inline(cleanNoteText(n.text, n.line))}</p></div>
        ${n.matched_line_id && h`<div class="row-actions" style="justify-content:flex-start;"><button type="button" class="btn" data-line-id="${n.matched_line_id}">${state.selectedLine === n.matched_line_id ? 'Clear line filter' : 'Filter dashboard to this branch'}</button></div>`}
      `;
    }
  }

  paint('inspector-drawer', h`
    <div class="drawer-head">
      <div><div class="drawer-kicker">${kicker}</div><h2>${title}</h2></div>
      <button type="button" class="btn" id="inspector-close" aria-label="Close inspector">${icon('x')}Close</button>
    </div>
    <div class="drawer-body">${body}</div>
  `);
}

/* ---------- ⌘K Command Palette ---------- */
function buildCmdkItems() {
  const items = [
    { group: 'Views', label: 'Today — Live Workbench', meta: '1', act: () => setView('today') },
    { group: 'Views', label: 'Operations — Telemetry & Portals', meta: '2', act: () => setView('ops') },
    { group: 'Views', label: 'Explore — Campaign & History', meta: '3', act: () => setView('explore') },
    { group: 'Views', label: 'Run Results — Impact & Deltas', meta: '4', act: () => setMode('results', true, true) },
    { group: 'Actions', label: state.paused ? 'Resume live polling' : 'Pause live polling', meta: 'Poll', act: () => $('pause').click() },
    { group: 'Actions', label: 'Refresh all feeds now', meta: 'R', act: () => $('refresh').click() },
    { group: 'Actions', label: 'Cycle color theme (Auto / Dark / Light)', meta: state.theme, act: () => $('theme-btn').click() },
    { group: 'Actions', label: 'Swimlane window: 1 hour', meta: '1h', act: () => { state.swimHours = 1; renderAll(); } },
    { group: 'Actions', label: 'Swimlane window: 6 hours', meta: '6h', act: () => { state.swimHours = 6; renderAll(); } },
    { group: 'Actions', label: 'Swimlane window: 12 hours', meta: '12h', act: () => { state.swimHours = 12; renderAll(); } }
  ];
  if (state.selectedLine) items.push({ group: 'Actions', label: 'Clear active lineage filter', meta: 'Esc', act: () => { state.selectedLine = null; writeHash(); renderAll(); } });
  for (const t of list(state.status && state.status.fleet && state.status.fleet.threads)) {
    const tk = cleanTaskLabel(t.task);
    items.push({ group: 'Active Threads', label: `${cap(t.provider)} P${t.plane} · ${truncWord(tk.text, 54)}`, meta: t.elapsed_minutes != null ? dur(t.elapsed_minutes) : 'live', act: () => openInspector('thread', t.worker_id) });
  }
  for (const p of list(state.status && state.status.portals)) {
    items.push({ group: 'Portals', label: `${p.label} (${p.status_label || p.status})`, meta: p.max_queries_per_hour ? `${int(p.usage_last_hour)}/${int(p.max_queries_per_hour)} hr` : '', act: () => openInspector('portal', p.origin) });
  }
  const lin = obj(state.viz && state.viz.lineage);
  for (const ln of [...list(lin.bio_lines), ...list(lin.priority_lines)]) {
    items.push({ group: 'Lineages', label: `${ln.short_name || ln.name} (${int(ln.ancestors)} anc · ${int(ln.open_leaves)} open)`, meta: 'Inspect', act: () => openInspector('line', ln.id) });
  }
  const q = (state.cmdkQuery || '').trim().toLowerCase();
  return q ? items.filter(it => (it.group + ' ' + it.label + ' ' + it.meta).toLowerCase().includes(q)) : items;
}
let cmdkFiltered = [];
function renderCmdk() {
  cmdkFiltered = buildCmdkItems().slice(0, 24);
  if (state.cmdkIdx >= cmdkFiltered.length) state.cmdkIdx = Math.max(0, cmdkFiltered.length - 1);
  paint('cmdk-list', cmdkFiltered.length ? h`${cmdkFiltered.map((it, idx) => h`<button type="button" class="cmdk-item ${idx === state.cmdkIdx ? 'active' : ''}" role="option" aria-selected="${idx === state.cmdkIdx ? 'true' : 'false'}" data-cmdk-idx="${idx}">
    <span><span class="small muted" style="margin-right:8px;">${it.group}</span>${it.label}</span>
    <span class="small muted num">${it.meta}</span>
  </button>`)}` : h`<p class="empty" style="padding:14px;">No matching views, workers, portals, or branches.</p>`);
}
function openCmdk() {
  const dlg = $('cmdk-dialog');
  if (!dlg) return;
  state.cmdkQuery = '';
  state.cmdkIdx = 0;
  $('cmdk-input').value = '';
  renderCmdk();
  if (!dlg.open) dlg.showModal();
  $('cmdk-input').focus();
}
function closeCmdk() {
  const dlg = $('cmdk-dialog');
  if (dlg && dlg.open) dlg.close();
}

/* ---------- Master Render & Polling ---------- */
function syncTitleAndAnnounce() {
  const b = obj(state.status && state.status.banner);
  const actionCount = list(b.items).filter(it => it.severity !== 'info').length;
  const prefix = b.state === 'action_needed'
    ? 'Needs you' + (actionCount ? ' (' + actionCount + ')' : '') + ' · '
    : b.state === 'warning' ? 'Warning · ' : '';
  document.title = prefix + (state.mode === 'results' ? 'Run Results · ' : '') + 'Research Ops';
  const say = b.headline || '';
  if (say && say !== state.said) {
    state.said = say;
    $('announce').textContent = say;
  }
}

function renderAll() {
  try {
    paint('feed-notice', viewFeedNotice());
    paint('status-ribbon', renderStatusRibbon(state.status, state.viz));
    if (state.mode === 'results') {
      if (state.resultsData && state.resultsData.archive_title) $('archive').textContent = state.resultsData.archive_title;
      paint('filter-bar', h``);
      paint('banner', state.status ? viewBanner(obj(state.status.banner)) : h``);
      paint('results-callout', h``);
      paint('view-results', safeSection('run results', () => renderResultsView(state.resultsData)));
      if (state.inspector) renderInspector();
      syncTitleAndAnnounce();
      return;
    }
    if (!state.status) return;
    const st = state.status, vz = state.viz;
    if (st.archive_title) $('archive').textContent = st.archive_title;
    paint('filter-bar', viewFilterBar());
    paint('banner', viewBanner(obj(st.banner)));
    paint('results-callout', viewResultsCallout(st));
    if (state.view === 'today') {
      paint('view-today', renderToday(st, vz));
      paint('wb-rail', safeSection('triage rail', () => renderRail(st, vz)));
    } else if (state.view === 'ops') {
      paint('view-ops', renderOperations(st, vz));
      paint('wb-rail', safeSection('triage rail', () => renderRail(st, vz)));
    } else if (state.view === 'explore') {
      paint('view-explore', renderExplore(st, vz));
    }
    if (state.inspector) renderInspector();

    const sel = $('run-select');
    if (sel && document.activeElement !== sel) {
      const v = state.pinnedRun || obj(st.results).selected_run_id;
      if (v && sel.value !== v) sel.value = v;
    }
    syncTitleAndAnnounce();
  } catch (err) {
    console.error('renderAll error', err);
    state.notice = 'UI render issue: ' + String(err && err.message ? err.message : err);
    paint('feed-notice', viewFeedNotice());
  }
}

function tick() {
  const activeFeed = state.mode === 'results' ? state.feeds.results : state.feeds.status;
  const age = activeFeed.okAt ? Math.max(0, Math.floor((Date.now() - activeFeed.okAt) / 1000)) : null;
  const label = age === null ? '' : age < 60 ? age + 's ago' : dur(age / 60) + ' ago';
  const hasErr = Boolean(state.feeds.status.error || (state.mode === 'results' && state.feeds.results.error));
  const text = age === null ? (hasErr ? 'Offline' : 'Connecting…') : (state.paused ? 'Paused · ' : 'Updated ') + label;
  if ($('fresh').textContent !== text) $('fresh').textContent = text;
  const cls = 'dot' + (hasErr ? ' red' : state.feeds.viz.error ? ' amber' : state.paused || age === null ? ' off' : '');
  if ($('dot').className !== cls) $('dot').className = cls;
  document.body.classList.toggle('stale', hasErr || (age !== null && age > 60));
}

function setStatusError(msg) {
  state.feeds.status.error = msg;
  $('offline').hidden = !msg;
  const full = msg ? msg + (state.feeds.status.stamp ? ' Showing last reading from ' + state.feeds.status.stamp + '.' : '') : '';
  if ($('offline-text').textContent !== full) $('offline-text').textContent = full;
}

async function loadResults(force) {
  const f = state.feeds.results;
  if (f.ctl) { if (!force) return; f.ctl.abort(); }
  const seq = ++f.seq;
  const reqRun = state.resultsRun || '';
  const ctl = new AbortController();
  f.ctl = ctl;
  const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const url = '/api/results.json' + (reqRun ? '?run=' + encodeURIComponent(reqRun) : '');
    const res = await fetch(url, { cache: 'no-store', signal: ctl.signal, headers: { Accept: 'application/json' } });
    if (!res.ok) throw Object.assign(new Error('HTTP ' + res.status), { http: res.status });
    const data = await res.json();
    if (f.seq !== seq) return;
    state.resultsData = obj(data);
    f.okAt = Date.now();
    f.stamp = when(data.generated_utc) || fTime.format(new Date());
    f.error = '';
    renderAll();
  } catch (e) {
    if (f.seq !== seq || (e && e.name === 'AbortError')) return;
    f.error = e && e.http ? 'HTTP ' + e.http : 'not responding';
    renderAll();
  } finally {
    clearTimeout(timer);
    if (f.ctl === ctl) f.ctl = null;
    tick();
  }
}

async function fetchVizIfNeeded(ver, force) {
  const f = state.feeds.viz;
  if (!force && ver && ver === state.vizVersion && state.viz) return;
  if (f.inflight && !force) return f.inflight;
  if (f.ctl && force) f.ctl.abort();
  const seq = ++f.seq;
  const ctl = new AbortController();
  f.ctl = ctl;
  const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS + 3000);
  const p = (async () => {
    try {
      const res = await fetch('/api/viz', { cache: 'no-store', signal: ctl.signal, headers: { Accept: 'application/json' } });
      if (!res.ok) throw Object.assign(new Error('HTTP ' + res.status), { http: res.status });
      const data = await res.json();
      if (f.seq !== seq) return;
      state.viz = obj(data);
      state.vizVersion = data.viz_version || ver;
      f.okAt = Date.now();
      f.stamp = when(data.generated_utc) || fTime.format(new Date());
      f.error = '';
      renderAll();
    } catch (e) {
      if (f.seq !== seq || (e && e.name === 'AbortError')) return;
      f.error = e && e.http ? 'HTTP ' + e.http : 'timeout/unreachable';
      renderAll();
    } finally {
      clearTimeout(timer);
      if (f.ctl === ctl) f.ctl = null;
      if (f.inflight === p) f.inflight = null;
      tick();
    }
  })();
  f.inflight = p;
  return p;
}

async function load(force) {
  const f = state.feeds.status;
  if (f.ctl) { if (!force) return; f.ctl.abort(); }
  const seq = ++f.seq;
  const ctl = new AbortController();
  f.ctl = ctl;
  const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const pinned = state.pinnedRun;
    const url = '/api/status' + (pinned ? '?run=' + encodeURIComponent(pinned) : '');
    const res = await fetch(url, { cache: 'no-store', signal: ctl.signal, headers: { Accept: 'application/json' } });
    if (res.status === 404 && pinned) {
      state.pinnedRun = null;
      state.notice = `Pinned run "${pinned}" is no longer available — switched back to live run.`;
      if (f.ctl === ctl) f.ctl = null;
      clearTimeout(timer);
      return load(true);
    }
    if (!res.ok) throw Object.assign(new Error('HTTP ' + res.status), { http: res.status });
    const data = await res.json();
    if (f.seq !== seq) return;
    state.status = obj(data);
    if (!state.pinnedRun) state.defaultRun = obj(data.results).selected_run_id || null;
    f.okAt = Date.now();
    f.stamp = when(data.generated_utc) || fTime.format(new Date());
    setStatusError('');
    for (const orig of Object.keys(state.ackState)) {
      if (state.ackState[orig] === 'saving') delete state.ackState[orig];
    }
    renderAll();
    fetchVizIfNeeded(data.viz_version, false);
  } catch (e) {
    if (f.seq !== seq || (e && e.name === 'AbortError')) return;
    setStatusError(e && e.http ? 'Status server error (' + e.http + ').' : 'Status server is not responding.');
  } finally {
    clearTimeout(timer);
    if (f.ctl === ctl) f.ctl = null;
    tick();
  }
}

function drawPause() {
  paint('pause', h`${icon(state.paused ? 'play' : 'pause')}${state.paused ? 'Resume' : 'Pause'}`);
}
function activateElement(el) {
  if (!el) return;
  const iType = el.getAttribute('data-inspect-type'), iId = el.getAttribute('data-inspect-id');
  if (iType && iId) { openInspector(iType, iId); return; }
  const lineId = el.getAttribute('data-line-id');
  if (lineId) { toggleLine(lineId); return; }
  const runId = el.getAttribute('data-run-id');
  if (runId) { state.pinnedRun = runId === state.defaultRun ? null : runId; load(true); return; }
  const worldId = el.getAttribute('data-world-id');
  if (worldId) { state.selectedWorld = state.selectedWorld === worldId ? null : worldId; renderAll(); }
}
async function handleAckSignin(orig) {
  if (!orig || state.ackState[orig] === 'saving') return;
  state.ackState[orig] = 'saving';
  renderAll();
  try {
    const res = await fetch('/api/portal/ack-signin', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ origin: orig })
    });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    await load(true);
    if (state.ackState[orig] === 'saving') {
      delete state.ackState[orig];
      state.notice = `Sign-in recorded for ${orig}, waiting for next refresh.`;
      renderAll();
    }
  } catch (err) {
    state.ackState[orig] = 'error';
    renderAll();
    console.error('ack-signin', err);
  }
}

/* ---------- Delegated Event Listeners ---------- */
function isModifiedClick(e) { return e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0; }
$('mode-live').addEventListener('click', e => { if (!isModifiedClick(e)) { e.preventDefault(); setMode('live', true, true); } });
$('mode-results').addEventListener('click', e => { if (!isModifiedClick(e)) { e.preventDefault(); setMode('results', true, true); } });
$('cmdk-btn').addEventListener('click', openCmdk);
$('cmdk-close').addEventListener('click', closeCmdk);
$('cmdk-input').addEventListener('input', e => { state.cmdkQuery = e.target.value; state.cmdkIdx = 0; renderCmdk(); });
$('cmdk-input').addEventListener('keydown', e => {
  if (e.key === 'ArrowDown') { e.preventDefault(); state.cmdkIdx = Math.min(cmdkFiltered.length - 1, state.cmdkIdx + 1); renderCmdk(); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); state.cmdkIdx = Math.max(0, state.cmdkIdx - 1); renderCmdk(); }
  else if (e.key === 'Enter' && cmdkFiltered[state.cmdkIdx]) { e.preventDefault(); const fn = cmdkFiltered[state.cmdkIdx].act; closeCmdk(); fn(); }
});
$('cmdk-list').addEventListener('click', e => {
  const btn = e.target.closest('[data-cmdk-idx]');
  if (!btn) return;
  const idx = Number(btn.getAttribute('data-cmdk-idx'));
  if (cmdkFiltered[idx]) { const fn = cmdkFiltered[idx].act; closeCmdk(); fn(); }
});
$('cmdk-dialog').addEventListener('click', e => { if (e.target === $('cmdk-dialog')) closeCmdk(); });

$('drawer-backdrop').addEventListener('click', closeInspector);
$('inspector-drawer').addEventListener('click', e => {
  if (e.target.closest('#inspector-close')) { closeInspector(); return; }
  const ack = e.target.closest('[data-ack-signin]');
  if (ack) { handleAckSignin(ack.getAttribute('data-ack-signin')); return; }
  const ln = e.target.closest('[data-line-id]');
  if (ln) { toggleLine(ln.getAttribute('data-line-id')); renderInspector(); }
});

$('offline-retry').addEventListener('click', () => { load(true); if (state.mode === 'results') loadResults(true); else fetchVizIfNeeded(null, true); });
$('feed-notice').addEventListener('click', e => {
  if (e.target.closest('[data-dismiss-notice]')) { state.notice = ''; state.feeds.viz.error = ''; state.feeds.results.error = ''; renderAll(); tick(); }
});
$('banner').addEventListener('click', e => {
  const btn = e.target.closest('[data-ack-signin]');
  if (btn) handleAckSignin(btn.getAttribute('data-ack-signin'));
});
$('results-callout').addEventListener('click', e => {
  if (e.target.closest('[data-nav-results]') && !isModifiedClick(e)) { e.preventDefault(); setMode('results', true, true); }
});
window.addEventListener('popstate', () => {
  parseHash(); parseResultsQuery();
  setMode(location.pathname.replace(/\/+$/, '') === '/results' ? 'results' : 'live', false, false);
});
window.addEventListener('hashchange', () => {
  if (state.mode === 'live') { parseHash(); syncNavAria(); renderAll(); }
});
document.addEventListener('toggle', e => {
  const el = e.target;
  if (el && el.nodeName === 'DETAILS') {
    const k = el.getAttribute('data-key');
    if (k) state.detailsOpen[k] = el.open;
  }
}, true);

const tabOrder = ['today', 'ops', 'explore'];
$('live-tabs').addEventListener('click', e => { const btn = e.target.closest('[data-view]'); if (btn) setView(btn.getAttribute('data-view')); });
$('live-tabs').addEventListener('keydown', e => {
  const btn = e.target.closest('[data-view]'); if (!btn) return;
  const idx = tabOrder.indexOf(btn.getAttribute('data-view')); if (idx < 0) return;
  let next = -1;
  if (e.key === 'ArrowRight') next = (idx + 1) % tabOrder.length;
  else if (e.key === 'ArrowLeft') next = (idx - 1 + tabOrder.length) % tabOrder.length;
  else if (e.key === 'Home') next = 0;
  else if (e.key === 'End') next = tabOrder.length - 1;
  if (next >= 0) { e.preventDefault(); setView(tabOrder[next]); $('tab-' + tabOrder[next]).focus(); }
});
$('refresh').addEventListener('click', () => { state.vizVersion = null; load(true); fetchVizIfNeeded(null, true); if (state.mode === 'results') loadResults(true); });
$('pause').addEventListener('click', () => { state.paused = !state.paused; drawPause(); tick(); if (!state.paused) { load(true); if (state.mode === 'results') loadResults(true); } });
$('theme-btn').addEventListener('click', () => { state.theme = state.theme === 'auto' ? 'dark' : state.theme === 'dark' ? 'light' : 'auto'; writePref('ops_theme', state.theme); applyTheme(); });
$('filter-bar').addEventListener('click', e => { if (e.target.closest('#clear-line-filter')) { state.selectedLine = null; writeHash(); renderAll(); } });

$('wb-shell').addEventListener('click', e => {
  if (e.target.closest('[data-clear-filter]')) { state.selectedLine = null; writeHash(); renderAll(); return; }
  if (e.target.closest('[data-clear-swim]')) { state.pinnedSwimTip = ''; renderAll(); return; }
  const swimMark = e.target.closest('.swim-mark');
  if (swimMark) { state.pinnedSwimTip = swimMark.getAttribute('data-tip') || ''; if ($('swim-readout')) $('swim-readout').textContent = state.pinnedSwimTip; renderAll(); return; }
  const jump = e.target.closest('[data-jump]');
  if (jump) { setView(jump.getAttribute('data-jump'), { targetKey: jump.getAttribute('data-jump-target') || '' }); return; }
  if (e.target.closest('[data-nav-live]') && !isModifiedClick(e)) { e.preventDefault(); setMode('live', true, true); return; }
  const fanBtn = e.target.closest('[data-fan-side]');
  if (fanBtn) { state.fanSide = fanBtn.getAttribute('data-fan-side'); renderAll(); return; }
  const swimBtn = e.target.closest('[data-swim-hours]');
  if (swimBtn) { state.swimHours = Number(swimBtn.getAttribute('data-swim-hours')) || 12; state.pinnedSwimTip = ''; renderAll(); return; }
  const scopeBtn = e.target.closest('[data-camp-scope]');
  if (scopeBtn) { state.campaignScope = scopeBtn.getAttribute('data-camp-scope'); state.pinnedCampTip = ''; renderAll(); return; }
  const velBtn = e.target.closest('[data-vel-cohort]');
  if (velBtn) { state.velCohort = velBtn.getAttribute('data-vel-cohort'); renderAll(); return; }
  const toggleGrps = e.target.closest('[data-toggle-groups]');
  if (toggleGrps && state.resultsData) {
    const expand = toggleGrps.getAttribute('data-toggle-groups') === 'expand';
    const rk = state.resultsData.run_id || 'latest';
    for (const g of list(state.resultsData.new_people_groups)) state.detailsOpen[`pgrp-${rk}-${g.label}`] = expand;
    renderAll(); return;
  }
  const upFilt = e.target.closest('[data-upgrade-filter]');
  if (upFilt) { state.upgradeFilter = upFilt.getAttribute('data-upgrade-filter') || 'all'; state.upgradeLimit = UPGRADE_PAGE; renderAll(); return; }
  const moreUp = e.target.closest('[data-more-upgrades]');
  if (moreUp) { const val = moreUp.getAttribute('data-more-upgrades'); state.upgradeLimit = val === 'all' ? 10000 : state.upgradeLimit + UPGRADE_PAGE; renderAll(); return; }
  const moreDel = e.target.closest('[data-more-deltas]');
  if (moreDel) { const val = moreDel.getAttribute('data-more-deltas'); state.deltaLimit = val === 'all' ? 10000 : state.deltaLimit + DELTA_PAGE; renderAll(); return; }

  const insp = e.target.closest('[data-inspect-type]');
  if (insp) { openInspector(insp.getAttribute('data-inspect-type'), insp.getAttribute('data-inspect-id')); return; }
  const worldBtn = e.target.closest('[data-world-id]');
  if (worldBtn) { activateElement(worldBtn); return; }
  const runBar = e.target.closest('[data-run-id]');
  if (runBar) { state.pinnedCampTip = runBar.getAttribute('data-tip') || ''; activateElement(runBar); return; }
  const lineEl = e.target.closest('[data-line-id]');
  if (lineEl) activateElement(lineEl);
});

$('wb-shell').addEventListener('change', e => {
  if (e.target.id === 'run-select') { state.pinnedRun = e.target.value === state.defaultRun ? null : e.target.value; load(true); }
  else if (e.target.id === 'results-run-select') { state.resultsRun = e.target.value || null; state.deltaLimit = DELTA_PAGE; state.upgradeLimit = UPGRADE_PAGE; writeResultsQuery(); loadResults(true); }
});
$('wb-shell').addEventListener('input', e => {
  if (e.target.id === 'delta-search') { state.deltaFilter = e.target.value; state.deltaLimit = DELTA_PAGE; writeResultsQuery(); renderAll(); }
});
$('wb-shell').addEventListener('mouseover', e => {
  const sm = e.target.closest('.swim-mark');
  if (sm && !state.pinnedSwimTip && $('swim-readout')) { $('swim-readout').textContent = sm.getAttribute('data-tip') || ''; return; }
  const cm = e.target.closest('.camp-col, .camp-run');
  if (cm && $('camp-readout')) { const tip = cm.getAttribute('data-tip') || ''; state.pinnedCampTip = tip; $('camp-readout').textContent = tip; }
});
$('wb-shell').addEventListener('keydown', e => {
  if (e.key === 'Enter' || e.key === ' ') {
    const el = e.target.closest('[data-line-id], [data-run-id], [data-world-id], [data-inspect-type]');
    if (el && el.nodeName !== 'BUTTON' && el.nodeName !== 'A') { e.preventDefault(); activateElement(el); }
  }
});
document.addEventListener('keydown', e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openCmdk(); return; }
  if (e.key === 'Escape' && state.inspector) { closeInspector(); return; }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const tagName = (document.activeElement && document.activeElement.tagName) || '';
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tagName)) return;
  if (e.key === '1') setView('today');
  else if (e.key === '2') setView('ops');
  else if (e.key === '3') setView('explore');
  else if (e.key === '4') setMode('results', true, true);
  else if (e.key === 'Escape' && state.selectedLine) { state.selectedLine = null; writeHash(); renderAll(); }
  else if (e.key === 'r' || e.key === 'R') { state.vizVersion = null; load(true); fetchVizIfNeeded(null, true); if (state.mode === 'results') loadResults(true); }
});

let lastBgPoll = Date.now();
document.addEventListener('visibilitychange', () => {
  if (document.hidden || state.paused) return;
  tick();
  if (Date.now() - state.feeds.status.okAt >= POLL_MS) load(false);
  if (state.mode === 'results' && Date.now() - state.feeds.results.okAt >= POLL_MS) loadResults(false);
});

parseHash();
parseResultsQuery();
applyTheme();
drawPause();
syncNavAria();
load(false);
if (state.mode === 'live') fetchVizIfNeeded(null, false);
else loadResults(false);

setInterval(() => {
  if (state.paused) return;
  if (document.hidden) {
    if (Date.now() - lastBgPoll >= BG_POLL_MS) { lastBgPoll = Date.now(); load(false); }
    return;
  }
  load(false);
  if (state.mode === 'results') loadResults(false);
}, POLL_MS);
setInterval(() => { if (!document.hidden) tick(); }, 1000);
})();
</script>
</body>
</html>
"""
