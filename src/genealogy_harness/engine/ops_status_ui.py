"""Self-contained visual Research Ops status page template.

Served purely in memory by `ops_status.py` on 127.0.0.1 (strictly outside `site/`).
Zero external CDN dependencies: renders inline SVG + semantic HTML across Live Ops
(`Today`, `Operations`, `Explore`) and `Run Results` (`/results`), with independent
abortable/sequenced polling for `/api/status`, `/api/viz`, and `/api/results.json`.
"""

from __future__ import annotations

STATUS_PAGE_HTML: str = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="dark light">
<meta name="theme-color" content="#0f1214" media="(prefers-color-scheme: dark)">
<meta name="theme-color" content="#F7F5F0" media="(prefers-color-scheme: light)">
<meta name="referrer" content="no-referrer">
<title>Research Ops</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Crect width='16' height='16' rx='3' fill='%230f1214'/%3E%3Cpath d='M3.5 11.5L6.5 7.5L9.5 9.5L12.5 4.5' fill='none' stroke='%23d6b277' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
<style>
:root {
  --bg: #F7F5F0;
  --bg-2: #EFECE4;
  --surface: #FFFDF8;
  --surface-2: #F2EEE4;
  --ink: #1F1D1A;
  --ink-2: #4D4840;
  --ink-3: #625C51;
  --line: #DCD5C7;
  --line-strong: #9B9384;
  --track: #E5DFD2;
  --brass: #8E5F24;
  --brass-bright: #B37C35;
  --brass-bg: rgba(142, 95, 36, .11);
  --on-brass: #FFFDF8;
  --sage: #265639;
  --sage-bg: #E1ECE3;
  --teal: #1E5A53;
  --teal-bg: #DFEEEC;
  --amber: #B24C09;
  --amber-bg: #FBE9D7;
  --red: #992B1D;
  --red-bg: #F7DFDA;
  --red-solid: #992B1D;
  --on-red: #FFFDF8;
  --adoptive: #186272;
  --violet: #5D4887;
  --bar-settled: #3D3932;
  --bar-exhausted: #8A8275;
  --bar-proof: #C97A22;
  --bar-open: #E5DFD2;
  --bar-open-stroke: #B8B0A0;
  --petal-open: #D9A95E;
  --petal-proof: #E3B368;
  --petal-closed: #8BBF97;
  --petal-ink: #181410;
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif;
  --serif: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif;
  --mono: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace;
  --ease-out: cubic-bezier(.23, 1, .32, 1);
  --r-xs: 6px;
  --r-sm: 8px;
  --r-md: 12px;
  --mast-h: 64px;
  color-scheme: light dark;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #0f1214;
    --bg-2: #15191c;
    --surface: #1b2024;
    --surface-2: #23292e;
    --ink: #ede7db;
    --ink-2: #c2bbae;
    --ink-3: #9d968a;
    --line: #2d343a;
    --line-strong: #465057;
    --track: #272d32;
    --brass: #d6b277;
    --brass-bright: #ecd3a5;
    --brass-bg: rgba(214, 178, 119, .14);
    --on-brass: #14110b;
    --sage: #9fd0a8;
    --sage-bg: #1a2a20;
    --teal: #8ec8be;
    --teal-bg: #182a29;
    --amber: #f29d4b;
    --amber-bg: #322112;
    --red: #eb877f;
    --red-bg: #361d1c;
    --red-solid: #eb877f;
    --on-red: #1f0e0d;
    --adoptive: #6dc7d6;
    --violet: #c9b8ec;
    --bar-settled: #958e82;
    --bar-exhausted: #625d54;
    --bar-proof: #e09f45;
    --bar-open: #242a2f;
    --bar-open-stroke: #465057;
    --petal-open: #d6b277;
    --petal-proof: #e09f45;
    --petal-closed: #8fc39a;
    --petal-ink: #12100d;
  }
}
:root[data-theme="dark"] {
  --bg: #0f1214;
  --bg-2: #15191c;
  --surface: #1b2024;
  --surface-2: #23292e;
  --ink: #ede7db;
  --ink-2: #c2bbae;
  --ink-3: #9d968a;
  --line: #2d343a;
  --line-strong: #465057;
  --track: #272d32;
  --brass: #d6b277;
  --brass-bright: #ecd3a5;
  --brass-bg: rgba(214, 178, 119, .14);
  --on-brass: #14110b;
  --sage: #9fd0a8;
  --sage-bg: #1a2a20;
  --teal: #8ec8be;
  --teal-bg: #182a29;
  --amber: #f29d4b;
  --amber-bg: #322112;
  --red: #eb877f;
  --red-bg: #361d1c;
  --red-solid: #eb877f;
  --on-red: #1f0e0d;
  --adoptive: #6dc7d6;
  --violet: #c9b8ec;
  --bar-settled: #958e82;
  --bar-exhausted: #625d54;
  --bar-proof: #e09f45;
  --bar-open: #242a2f;
  --bar-open-stroke: #465057;
  --petal-open: #d6b277;
  --petal-proof: #e09f45;
  --petal-closed: #8fc39a;
  --petal-ink: #12100d;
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
  font: 14.5px/1.52 var(--sans);
  overflow-x: clip;
}
h1, h2, h3, h4, p, ul, ol, dl, dd, figure, figcaption { margin: 0; padding: 0; }
ul, ol { list-style: none; }
h1, h2, h3 { text-wrap: balance; }
p, li { text-wrap: pretty; }
a { color: inherit; text-underline-offset: 3px; text-decoration-thickness: 1px; }
svg.i {
  width: 15px; height: 15px; flex: none;
  fill: none; stroke: currentColor; stroke-width: 1.5;
  stroke-linecap: round; stroke-linejoin: round;
}
[hidden] { display: none !important; }
:focus-visible { outline: 2px solid var(--brass); outline-offset: 2px; border-radius: 4px; }
.skip-link {
  position: absolute; left: -9999px; top: 8px; z-index: 100;
  padding: 8px 14px; border-radius: var(--r-sm);
  background: var(--brass); color: var(--on-brass); font-weight: 600; text-decoration: none;
}
.skip-link:focus { left: 16px; }
.sr {
  position: absolute; width: 1px; height: 1px; overflow: hidden;
  clip-path: inset(50%); white-space: nowrap;
}
.num { font-family: var(--mono); font-variant-numeric: tabular-nums; letter-spacing: -.015em; }
.kpi-num { font-family: var(--sans); font-variant-numeric: tabular-nums; letter-spacing: -.025em; font-weight: 650; }
.quiet { color: var(--ink-2); }
.muted { color: var(--ink-3); }
.small { font-size: 12.5px; }
.wrap-any { overflow-wrap: anywhere; }
.t-sage { color: var(--sage); }
.t-amber { color: var(--amber); }
.t-red { color: var(--red); }
.t-brass { color: var(--brass); }
.t-adoptive { color: var(--adoptive); }
.scroll-x { overflow-x: auto; max-width: 100%; -webkit-overflow-scrolling: touch; }
.row-actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; align-items: center; }

/* Masthead & Navigation */
.mast-wrap {
  background: var(--bg);
  border-bottom: 1px solid var(--line);
}
@media (min-height: 540px) {
  .mast-wrap {
    position: sticky; top: 0; z-index: 30;
    background: color-mix(in srgb, var(--bg) 94%, transparent);
    backdrop-filter: blur(8px);
    -webkit-backdrop-filter: blur(8px);
  }
}
.mast {
  max-width: 1320px; margin: 0 auto;
  padding: 10px max(20px, env(safe-area-inset-right)) 10px max(20px, env(safe-area-inset-left));
  display: grid;
  grid-template-columns: minmax(0, auto) auto minmax(0, auto);
  align-items: center;
  gap: 10px 16px;
}
.brand { display: flex; align-items: baseline; gap: 10px; min-width: 0; }
.brand h1 { font: 600 22px/1.15 var(--serif); letter-spacing: -.018em; white-space: nowrap; }
.brand p {
  font-size: 13px; color: var(--ink-3);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 200px;
}
.nav-cluster {
  display: inline-flex; align-items: center; gap: 8px; justify-self: center;
  flex-wrap: nowrap; min-width: 0;
}
.tabs {
  display: inline-flex; align-items: center; gap: 2px;
  background: var(--bg-2); border: 1px solid var(--line); border-radius: 10px; padding: 3px;
}
.tab, .mode-link {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 34px; padding: 0 11px; border-radius: 7px;
  border: 0; background: transparent; color: var(--ink-2);
  font: 500 13px/1 var(--sans); cursor: pointer; text-decoration: none; white-space: nowrap;
  touch-action: manipulation; -webkit-tap-highlight-color: transparent;
  transition: background-color 140ms var(--ease-out), color 140ms var(--ease-out);
}
.tab kbd {
  font: 500 10.5px/1 var(--mono); color: var(--ink-3);
  padding: 2px 4px; border-radius: 4px; border: 1px solid var(--line);
}
.tab[aria-selected="true"], .mode-link[aria-current="page"] {
  background: var(--surface); color: var(--ink);
  box-shadow: 0 1px 2px rgba(0, 0, 0, .14);
}
.tab[aria-selected="true"] kbd { border-color: var(--brass); color: var(--brass); }
.nav-sep { width: 1px; height: 20px; background: var(--line); margin: 0 2px; flex: none; }
@media (hover: hover) {
  .tab:hover:not([aria-selected="true"]),
  .mode-link:hover:not([aria-current="page"]) { color: var(--ink); }
}

.controls { display: flex; align-items: center; gap: 6px; justify-self: end; flex-wrap: nowrap; }
.fresh {
  display: inline-flex; align-items: center; gap: 6px;
  min-width: 118px; font-size: 12px; color: var(--ink-2); white-space: nowrap;
}
.dot { width: 7px; height: 7px; border-radius: 50%; background: var(--sage); flex: none; }
.dot.amber { background: var(--amber); }
.dot.red { background: var(--red); }
.dot.off { background: transparent; box-shadow: inset 0 0 0 1.5px var(--ink-3); }

button.btn, a.btn, select.sel {
  font: 500 12.5px/1 var(--sans); color: var(--ink);
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-sm);
  min-height: 36px; cursor: pointer;
  touch-action: manipulation; -webkit-tap-highlight-color: transparent;
}
button.btn, a.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  padding: 0 11px; text-decoration: none; white-space: nowrap;
  transition: border-color 130ms var(--ease-out), background-color 130ms var(--ease-out);
}
button.btn:disabled { opacity: .62; cursor: wait; }
#theme-btn { min-width: 96px; }
#pause { min-width: 82px; }
@media (hover: hover) {
  button.btn:hover:not(:disabled), a.btn:hover, select.sel:hover { border-color: var(--line-strong); }
}
select.sel {
  padding: 0 10px; max-width: min(320px, 68vw);
  background-color: var(--surface); color: var(--ink);
}
button.pill-btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 32px; padding: 0 11px; border-radius: 999px;
  border: 1px solid var(--line); background: var(--surface); color: var(--ink-2);
  font: 500 12.5px/1 var(--sans); cursor: pointer; white-space: nowrap;
  touch-action: manipulation;
  transition: border-color 130ms var(--ease-out), color 130ms var(--ease-out), background-color 130ms var(--ease-out);
}
button.pill-btn[aria-pressed="true"], button.pill-btn.active {
  border-color: var(--brass); background: var(--brass-bg); color: var(--ink); font-weight: 600;
}
@media (hover: hover) { button.pill-btn:hover { border-color: var(--line-strong); color: var(--ink); } }

.page {
  max-width: 1320px;
  margin: 0 auto;
  padding: 16px max(20px, env(safe-area-inset-right)) 64px max(20px, env(safe-area-inset-left));
}

/* Active Cross-Filter, Offline & Feed Notices */
.filter-strip {
  display: flex; align-items: center; justify-content: space-between; gap: 10px 14px; flex-wrap: wrap;
  margin-bottom: 12px; padding: 8px 14px; border-radius: 10px;
  background: var(--brass-bg); border: 1px solid color-mix(in srgb, var(--brass) 45%, transparent);
  font-size: 13px;
}
.filter-strip strong { color: var(--ink); font-weight: 600; }

.offline {
  display: flex; gap: 10px; align-items: center; justify-content: space-between; flex-wrap: wrap;
  padding: 10px 14px; margin-bottom: 12px;
  border: 1px solid var(--amber); background: var(--amber-bg); color: var(--ink);
  border-radius: 10px; font-size: 13px;
}
.offline-left { display: inline-flex; align-items: center; gap: 9px; min-width: 0; }
.feed-note {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 8px 12px; margin-bottom: 12px; border-radius: var(--r-sm);
  border: 1px solid var(--line-strong); background: var(--surface-2); font-size: 12.5px; color: var(--ink-2);
}

#banner { margin-bottom: 14px; }
.banner { border-radius: 10px; padding: 10px 16px; background: var(--bg-2); border: 1px solid var(--line); }
.banner-top { display: flex; gap: 10px; align-items: flex-start; }
.banner-top svg.i { margin-top: 3px; }
.banner-text { display: flex; flex-wrap: wrap; gap: 2px 12px; align-items: baseline; min-width: 0; }
.banner h2 { font-size: 14px; font-weight: 600; line-height: 1.45; }
.banner-text p { font-size: 13px; }
.banner.all_clear { background: var(--sage-bg); border-color: color-mix(in srgb, var(--sage) 28%, transparent); color: var(--sage); }
.banner.warning { background: var(--amber-bg); border-color: color-mix(in srgb, var(--amber) 38%, transparent); color: var(--ink); padding-block: 12px; }
.banner.warning .banner-top { color: var(--amber); }
.banner.warning .banner-text p { color: var(--ink-2); }
.banner.action_needed { background: var(--red-bg); border-color: color-mix(in srgb, var(--red) 45%, transparent); color: var(--ink); padding: 16px 18px; }
.banner.action_needed .banner-top { color: var(--red); }
.banner.action_needed h2 { font: 600 20px/1.25 var(--serif); }
.banner.action_needed .banner-text { display: block; }
.banner.action_needed .banner-text p { color: var(--ink); margin-top: 2px; }
.stale .banner.all_clear { background: var(--bg-2); color: var(--ink-2); border-color: var(--line); }
.items { margin-top: 10px; }
.items li {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px 16px; align-items: center;
  padding: 10px 0; border-top: 1px solid color-mix(in srgb, currentColor 18%, transparent);
}
.items li:last-child { padding-bottom: 0; }
.banner .items li.info-row { opacity: .88; font-size: 13px; }
.banner .items li.info-row strong { font-weight: 500; }
.go {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  min-height: 36px; padding: 0 13px; border-radius: var(--r-sm);
  font-size: 13px; font-weight: 600; text-decoration: none; white-space: nowrap;
  border: 1px solid currentColor;
  transition: opacity 120ms var(--ease-out);
}
.action_needed .go { background: var(--red-solid); color: var(--on-red); border-color: transparent; }
@media (hover: hover) { .go:hover { opacity: .88; } }

.results-callout {
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  margin-bottom: 14px; padding: 10px 16px; border-radius: 10px;
  background: var(--brass-bg); border: 1px solid color-mix(in srgb, var(--brass) 42%, transparent);
  font-size: 13.5px;
}
.results-callout a {
  display: inline-flex; align-items: center; gap: 6px;
  min-height: 34px; padding: 0 12px; border-radius: 7px; text-decoration: none;
  background: var(--brass); color: var(--on-brass); font-weight: 600; font-size: 13px;
}

/* Sections & Editorial Hierarchy */
.view-pane > section {
  margin-top: 26px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  scroll-margin-top: calc(var(--mast-h) + 14px);
}
.view-pane > section:first-child { margin-top: 4px; border-top: 0; padding-top: 0; }
.sec-head {
  display: flex; align-items: baseline; justify-content: space-between;
  flex-wrap: wrap; gap: 6px 16px; margin-bottom: 12px;
}
.sec-head h2 { font: 600 19px/1.2 var(--serif); letter-spacing: -.014em; }
.sec-head .finding { font-size: 13px; color: var(--ink-2); }
.sec-head .right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.tag {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 8px; border-radius: var(--r-xs);
  font-size: 12px; font-weight: 500; line-height: 1.45;
  max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  background: var(--surface-2); color: var(--ink);
}
.tag.sage { background: var(--sage-bg); color: var(--sage); }
.tag.amber { background: var(--amber-bg); color: var(--amber); }
.tag.red { background: var(--red-bg); color: var(--red); }
.tag.brass { background: var(--brass-bg); color: var(--brass); }
.tag.line { background: transparent; border: 1px solid var(--line); color: var(--ink-2); }
.tags { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; min-width: 0; }

/* Panels & Layouts */
.panel {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  padding: 16px 18px;
  min-width: 0;
  max-width: 100%;
}
.panel > *, .split-2 > *, .split-eq > *, .v2-kpis > *, .planes-grid > *, .impact-grid > * { min-width: 0; }
.panel-title { font: 600 16.5px/1.2 var(--serif); margin-bottom: 10px; }
.split-2 { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr); gap: 16px; align-items: start; }
.split-eq { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }

/* Skeletons (reserved layout height during initial async fetch) */
.skel-card {
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-md);
  padding: 18px; display: grid; gap: 12px;
}
.skel-bar {
  height: 14px; border-radius: 6px; background: var(--bg-2);
}
.skel-bar.lg { height: 26px; width: 42%; }
.skel-bar.md { width: 68%; }
.skel-bar.sm { width: 32%; }

/* Operator Status Summary Strip (Today) */
.op-summary {
  display: flex; align-items: center; justify-content: space-between; gap: 10px 16px; flex-wrap: wrap;
  padding: 10px 16px; margin-bottom: 14px; border-radius: 10px;
  background: var(--surface); border: 1px solid var(--line);
  font-size: 13px;
}
.op-summary-main { display: flex; align-items: center; gap: 8px 12px; flex-wrap: wrap; min-width: 0; }
.op-summary-sep { color: var(--line-strong); }

/* Today: Run Briefing + Archion Runway */
.run-title { display: flex; align-items: center; gap: 8px 10px; flex-wrap: wrap; }
.run-title strong { font: 600 23px/1.15 var(--serif); letter-spacing: -.015em; }
.run-meta-grid {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px 14px;
  margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--line);
}
.kv dt { font-size: 12px; color: var(--ink-3); }
.kv dd { font-size: 13.5px; margin-top: 2px; }
.next-line { margin-top: 12px; font-size: 13px; color: var(--ink-2); max-width: 72ch; }
.next-line strong { color: var(--ink); font-weight: 600; }
.delta-strip {
  display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px;
  margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--line);
}
.delta-cell { display: flex; flex-direction: column-reverse; min-width: 0; }
.delta-cell dt { font-size: 11.5px; color: var(--ink-3); }
.delta-cell dd { font-size: 18px; line-height: 1.25; }

/* Archion Runway Day Cells (always single horizontal chronological row) */
.runway-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.runway-head h3 { font: 600 16.5px/1.2 var(--serif); }
.runway-stat { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; margin-top: 6px; }
.runway-stat .big { font-size: 24px; line-height: 1.15; }
.day-cells-wrap { overflow-x: auto; margin-top: 12px; padding-bottom: 2px; }
.day-cells {
  display: grid; grid-auto-flow: column; grid-auto-columns: minmax(28px, 1fr); gap: 5px;
  align-items: end; min-width: 100%;
}
.dcell { display: flex; flex-direction: column; align-items: center; gap: 3px; min-width: 0; }
.dcell-track {
  width: 100%; height: 52px; border-radius: 5px;
  background: var(--bg-2); border: 1px solid var(--line);
  display: flex; align-items: flex-end; overflow: hidden; position: relative;
}
.dcell.today .dcell-track { border-color: var(--brass); }
.dcell.future .dcell-track { background: transparent; border-style: dashed; }
.dcell-fill { width: 100%; background: var(--teal); }
.dcell.today .dcell-fill { background: var(--brass); }
.dcell.full .dcell-fill { background: var(--amber); }
.dcell-lbl { font-size: 11px; color: var(--ink-3); }
.dcell.today .dcell-lbl { color: var(--brass); font-weight: 600; }
.dcell-val { font-size: 10px; color: var(--ink-2); min-height: 13px; }

/* Signature Hero: Lineage Frontier Ledger */
.ledger-legend {
  display: flex; flex-wrap: wrap; gap: 6px 14px; align-items: center;
  font-size: 12px; color: var(--ink-2); margin-bottom: 10px;
}
.leg-item { display: inline-flex; align-items: center; gap: 6px; }
.sw { width: 12px; height: 9px; border-radius: 2px; display: inline-block; flex: none; }
.sw.settled { background: var(--bar-settled); }
.sw.exhausted {
  background: repeating-linear-gradient(-45deg, var(--bar-exhausted), var(--bar-exhausted) 2px, transparent 2px, transparent 4px);
  border: 1px solid var(--bar-exhausted);
}
.sw.proof { background: var(--bar-proof); }
.sw.open { background: var(--bar-open); border: 1px solid var(--bar-open-stroke); }

.kin-group { margin-top: 14px; }
.kin-group:first-of-type { margin-top: 0; }
.kin-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px 12px; flex-wrap: wrap;
  padding: 6px 0; border-bottom: 1px solid var(--line-strong);
  font-size: 12.5px; font-weight: 600; color: var(--ink-2);
}
.kin-mark { display: inline-flex; align-items: center; gap: 8px; }
.kin-rule { width: 16px; height: 0; display: inline-block; border-top: 2px solid var(--ink-2); }
.kin-rule.adoptive { border-top: 4px double var(--adoptive); }
.kin-rule.step { border-top: 2px dotted var(--brass); }

.l-cols {
  display: grid; gap: 12px; align-items: center;
  grid-template-columns: minmax(150px, 1.35fr) minmax(170px, 2.2fr) 122px 86px 96px;
}
.l-head { font-size: 11.5px; color: var(--ink-3); padding: 6px 8px 4px; }
.l-row {
  padding: 7px 8px; border-bottom: 1px solid var(--line);
  border-radius: var(--r-xs);
  transition: background-color 120ms var(--ease-out), opacity 140ms var(--ease-out);
}
.l-row-btn {
  display: block; width: 100%; text-align: left; background: transparent; border: 0;
  color: inherit; font: inherit; padding: 0; cursor: pointer;
}
@media (hover: hover) { .l-row:hover { background: var(--bg-2); } }
.l-row.selected { background: var(--brass-bg); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--brass) 55%, transparent); }
.l-row.dimmed { opacity: .52; }
.l-name { min-width: 0; }
.l-name strong { font-size: 13.5px; font-weight: 600; display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.l-name span { font-size: 11.5px; color: var(--ink-3); display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.seg-bar {
  height: 13px; border-radius: 4px; overflow: hidden;
  display: flex; background: var(--bar-open); border: 1px solid var(--bar-open-stroke);
}
.seg-hard { background: var(--bar-settled); height: 100%; }
.seg-soft {
  background: repeating-linear-gradient(-45deg, var(--bar-exhausted), var(--bar-exhausted) 2.5px, transparent 2.5px, transparent 5px);
  height: 100%;
}
.seg-proof { background: var(--bar-proof); height: 100%; }
.seg-open { background: transparent; height: 100%; }

.anc-cell { display: flex; align-items: center; justify-content: flex-end; gap: 7px; font-size: 12.5px; white-space: nowrap; }
.spark { width: 44px; height: 18px; flex: none; overflow: visible; }
.counts-cell { text-align: right; font-size: 12.5px; white-space: nowrap; }
.reach-cell { text-align: right; font-size: 12px; color: var(--ink-2); white-space: nowrap; }

details.closed-fold { margin-top: 4px; }
details.closed-fold > summary {
  list-style: none; cursor: pointer; padding: 7px 8px;
  font-size: 12.5px; color: var(--ink-2);
  display: flex; align-items: center; gap: 6px;
}
details.closed-fold > summary::-webkit-details-marker { display: none; }
details.closed-fold > summary svg.i { transition: transform 150ms var(--ease-out); }
details.closed-fold[open] > summary svg.i { transform: rotate(90deg); }

.adoptive-row { display: flex; flex-wrap: wrap; gap: 8px; padding: 8px 0; }
.adoptive-chip {
  display: inline-flex; align-items: center; gap: 7px;
  padding: 5px 10px; border-radius: var(--r-sm);
  background: var(--bg-2); border: 1px solid var(--line);
  font-size: 12.5px;
}

/* Portrait Coverage Waffle */
.waffle-wrap { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 16px; align-items: start; margin-top: 12px; }
.waffle-grid { display: grid; grid-template-columns: repeat(12, 11px); gap: 4px; }
.wcell { width: 11px; height: 11px; border-radius: 2.5px; background: var(--bg-2); border: 1px solid var(--line-strong); }
.wcell.filled { background: var(--brass); border-color: var(--brass); }
.waffle-big { font-size: 24px; line-height: 1.15; }
.waffle-big span { font-size: 14.5px; font-weight: 400; }

/* Discovery Rail & Lead Story */
.lead-story {
  padding: 12px 14px; border-radius: 10px;
  background: var(--bg-2); border: 1px solid var(--line);
  margin-bottom: 10px;
}
.lead-story .meta { font-size: 12px; color: var(--ink-3); display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 4px; }
.lead-story p { font-size: 13.5px; line-height: 1.5; }
.disc-rail { display: flex; flex-direction: column; gap: 2px; }
.disc-item {
  display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; gap: 8px; align-items: baseline;
  padding: 7px 6px; border-top: 1px solid var(--line); border-radius: var(--r-xs);
  font-size: 13px;
}
.disc-item.interactive { cursor: pointer; }
@media (hover: hover) { .disc-item.interactive:hover { background: var(--bg-2); } }
.disc-item.dimmed { opacity: .52; }
.disc-glyph { width: 14px; height: 14px; align-self: center; flex: none; }

/* Active Threads / Live Fleet Roster */
.fleet-count { display: inline-flex; align-items: center; gap: 7px; font: 600 15px/1.2 var(--sans); }
.live-pulse {
  width: 8px; height: 8px; border-radius: 50%; background: var(--sage); flex: none;
  box-shadow: 0 0 0 3px var(--sage-bg);
}
.live-pulse.idle { background: var(--ink-3); box-shadow: none; }
.f-cols {
  display: grid; gap: 10px 14px; align-items: center;
  grid-template-columns: minmax(145px, 1fr) minmax(220px, 2fr) minmax(150px, 1.1fr) 86px;
}
.f-head { font-size: 11.5px; color: var(--ink-3); padding: 4px 6px 6px; border-bottom: 1px solid var(--line-strong); }
.f-row {
  padding: 9px 6px; border-bottom: 1px solid var(--line);
  font-size: 13px; border-radius: var(--r-xs);
  transition: opacity 140ms var(--ease-out);
}
.f-row:last-child { border-bottom: 0; }
.f-row.dimmed { opacity: .45; }
.f-agent { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.f-agent-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.f-task { min-width: 0; overflow-wrap: anywhere; }
.f-task strong { font-weight: 600; display: block; }
.f-line { display: flex; flex-direction: column; gap: 3px; min-width: 0; align-items: flex-start; }
.f-line-btn {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 3px 8px; border-radius: var(--r-xs); font-size: 12px; font-weight: 500;
  border: 1px solid var(--line); background: var(--bg-2); color: var(--ink);
  cursor: pointer; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.f-line-btn.bio { border-style: solid; border-color: color-mix(in srgb, var(--sage) 45%, var(--line)); }
.f-line-btn.adoptive { border-style: double; border-width: 3px; border-color: var(--adoptive); }
.f-line-btn.step { border-style: dotted; border-color: var(--brass); }
@media (hover: hover) { .f-line-btn:hover { border-color: var(--brass); background: var(--brass-bg); } }
.f-time { text-align: right; font-size: 12.5px; white-space: nowrap; }

.recent-strip { margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--line); }
.recent-strip > summary {
  list-style: none; cursor: pointer; font-size: 12.5px; color: var(--ink-2);
  display: inline-flex; align-items: center; gap: 6px;
}
.recent-strip > summary::-webkit-details-marker { display: none; }
.recent-strip[open] > summary svg.i { transform: rotate(90deg); }

.daemon-block {
  margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--line);
  display: grid; gap: 6px;
}
.daemon-list { display: grid; gap: 5px; }
.daemon-row {
  display: flex; align-items: baseline; justify-content: space-between; gap: 8px 14px; flex-wrap: wrap;
  font-size: 12.5px; padding: 5px 8px; border-radius: var(--r-xs); background: var(--bg-2);
}
.daemon-name { font-weight: 500; overflow-wrap: anywhere; }

/* 4-Plane Live Pulse */
.planes-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.plane-box {
  padding: 12px 14px; border-radius: 10px;
  background: var(--surface); border: 1px solid var(--line);
  cursor: pointer; text-align: left; color: inherit; font: inherit;
  transition: border-color 130ms var(--ease-out), background-color 130ms var(--ease-out);
}
.plane-box.warn { border-color: color-mix(in srgb, var(--amber) 55%, var(--line)); }
@media (hover: hover) { .plane-box:hover { border-color: var(--brass); background: var(--bg-2); } }
.plane-box .p-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 5px; flex-wrap: wrap; }
.plane-box strong { font-size: 13px; font-weight: 600; }
.plane-box p { font-size: 12.5px; color: var(--ink-2); }

/* Harness v2 Structured Grid */
.v2-kpis {
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px;
}
.v2-kpi {
  padding: 10px 12px; border-radius: var(--r-sm);
  background: var(--bg-2); border: 1px solid var(--line);
  min-width: 0;
}
.v2-kpi .k-lbl { font-size: 11.5px; color: var(--ink-3); }
.v2-kpi .k-val { font-size: 19px; line-height: 1.25; margin-top: 2px; }
.v2-kpi .k-sub { font-size: 11.5px; color: var(--ink-2); margin-top: 2px; }
.gov-strip {
  display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
  padding-top: 10px; border-top: 1px solid var(--line);
}
.gov-chip {
  display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap;
  padding: 4px 9px; border-radius: var(--r-xs);
  background: var(--bg-2); border: 1px solid var(--line);
  font-size: 12px; max-width: 100%; overflow-wrap: anywhere;
}
.gov-chip.ok { border-color: color-mix(in srgb, var(--sage) 35%, var(--line)); }
.gov-chip.warn { border-color: color-mix(in srgb, var(--amber) 50%, var(--line)); }
.docket-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.docket-table th, .docket-table td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--line); vertical-align: middle; }
.docket-table th { font-size: 11px; font-weight: 600; color: var(--ink-3); }
.docket-table tr:last-child td { border-bottom: 0; }
.docket-table .r { text-align: right; white-space: nowrap; }
.alert-box {
  padding: 9px 12px; border: 1px solid var(--amber); background: var(--amber-bg);
  border-radius: var(--r-sm); font-size: 12.5px;
}
.alert-box ul { margin: 4px 0 0 18px; list-style: disc; }

/* Operations: Swimlanes, Portals, Queue, Providers */
.chart-box { position: relative; }
.chart-legend {
  display: flex; flex-wrap: wrap; gap: 6px 14px; align-items: center; justify-content: space-between;
  font-size: 12px; color: var(--ink-3); margin-bottom: 8px;
}
.chart-readout {
  margin-top: 8px; padding: 7px 10px; border-radius: var(--r-xs);
  background: var(--bg-2); border: 1px solid var(--line);
  font-size: 12.5px; color: var(--ink-2);
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  min-height: 34px;
}
.chart-svg { width: 100%; height: auto; display: block; overflow: visible; }
.chart-cap { font-size: 12px; color: var(--ink-3); margin-top: 8px; }
.swim-mark { cursor: pointer; }
.swim-mobile-list { display: none; }

.bullet-row {
  display: grid; grid-template-columns: 158px minmax(0, 1fr) 98px; gap: 12px; align-items: center;
  padding: 9px 0; border-top: 1px solid var(--line);
}
.bullet-row:first-child { border-top: 0; }
.bullet-row.metric-only { grid-template-columns: minmax(0, 1fr) auto; }
.b-track {
  height: 11px; border-radius: 4px; background: var(--track); position: relative; overflow: visible;
}
.b-fill { height: 100%; border-radius: 4px; background: var(--teal); }
.b-fill.hot { background: var(--amber); }
.b-fill.over { background: var(--red); }
.b-fill.unmetered {
  width: 100% !important;
  background: repeating-linear-gradient(-45deg, transparent, transparent 4px, var(--line) 4px, var(--line) 7px);
  border: 1px dashed var(--line-strong);
}
.b-tick { position: absolute; top: -3px; bottom: -3px; width: 2px; background: var(--ink); border-radius: 1px; }
.b-tick.amber { background: var(--amber); }
.b-tick.red { background: var(--red); }
.b-scale {
  display: flex; justify-content: space-between; font-size: 10.5px; color: var(--ink-3);
  margin-top: 3px; position: relative; height: 14px;
}
.b-scale .mk { position: absolute; transform: translateX(-50%); }
.prov-meta { margin-top: 4px; display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 12px; color: var(--ink-3); }

.p-head, .portal {
  display: grid; column-gap: 16px;
  grid-template-columns: minmax(130px, 1fr) minmax(175px, 1.35fr) minmax(125px, .95fr) minmax(135px, 1.1fr) minmax(135px, 1.1fr);
}
.p-head { font-size: 11.5px; color: var(--ink-3); padding-bottom: 6px; }
.portal { padding: 11px 0; border-top: 1px solid var(--line); align-items: center; row-gap: 6px; }
.portal .name a { display: inline-flex; align-items: center; gap: 5px; font-weight: 600; text-decoration: none; }
@media (hover: hover) { .portal .name a:hover { text-decoration: underline; } }
.portal .m-lbl { display: none; font-size: 11px; color: var(--ink-3); margin-bottom: 2px; }
.portal .session { grid-column: 1 / -1; font-size: 12.5px; display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; padding-top: 2px; }
.portal .heat-fold { grid-column: 1 / -1; }
.portal .heat-fold > summary {
  list-style: none; cursor: pointer; font-size: 12px; color: var(--ink-3);
  display: inline-flex; align-items: center; gap: 5px; padding: 2px 0;
}
.portal .heat-fold > summary::-webkit-details-marker { display: none; }
.portal .heat-fold[open] > summary svg.i { transform: rotate(90deg); }

.contrib-list { display: flex; flex-wrap: wrap; gap: 6px; }
.contrib-chip {
  display: inline-flex; align-items: center; gap: 6px; max-width: 100%;
  padding: 3px 8px; border-radius: var(--r-xs); font-size: 12px;
  border: 1px solid var(--line); background: var(--bg-2); color: var(--ink-2);
}
.contrib-chip.verified { background: var(--sage-bg); border-color: color-mix(in srgb, var(--sage) 35%, transparent); color: var(--sage); }
.contrib-chip code { background: transparent; padding: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: min(320px, 68vw); }

.sys-dl > div { display: grid; grid-template-columns: 140px minmax(0, 1fr); gap: 6px 18px; padding: 10px 0; border-top: 1px solid var(--line); }
.sys-dl > div:first-child { border-top: 0; padding-top: 0; }
.sys-dl dt { font-size: 12.5px; color: var(--ink-3); }
.sys-dl dd { display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: baseline; font-size: 13px; min-width: 0; }

/* Explore: Fan Chart, Geo Map, Closeout */
.fan-wrap { display: flex; flex-direction: column; align-items: center; }
.fan-petal { cursor: pointer; transition: opacity 150ms var(--ease-out); }
@media (hover: hover) { .fan-petal:hover { opacity: .88; } }

.geo-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.geo-table th, .geo-table td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--line); }
.geo-table th { font-weight: 500; color: var(--ink-3); font-size: 11.5px; white-space: nowrap; }
.geo-table tr.selected { background: var(--brass-bg); }
.world-btn {
  display: inline-flex; align-items: center; gap: 7px; padding: 2px 0;
  border: 0; background: transparent; color: var(--ink); font: 600 12.5px/1.3 var(--sans);
  cursor: pointer; text-align: left;
}
@media (hover: hover) { .world-btn:hover { color: var(--brass); } }
.world-dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; flex: none; }
.map-regions {
  display: flex; justify-content: space-between; align-items: center; gap: 8px;
  font-size: 11px; color: var(--ink-3); margin-bottom: 6px; padding: 0 2px;
}

/* Closeout Inspector (Explore) */
.verdict { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 16px; align-items: center; }
.grade {
  min-width: 58px; height: 58px; padding: 0 10px; border-radius: 10px;
  display: grid; place-items: center; font: 600 26px/1 var(--serif);
  background: var(--surface-2);
}
.grade.sage { background: var(--sage-bg); color: var(--sage); }
.grade.amber { background: var(--amber-bg); color: var(--amber); }
.verdict strong { font: 600 19px/1.25 var(--serif); }
.metrics-7 { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 10px 12px; margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line); }
.metrics-7 .metric { display: flex; flex-direction: column-reverse; min-width: 0; }
.metrics-7 dt { font-size: 11.5px; color: var(--ink-3); }
.metrics-7 dd { font-size: 16px; }
.editorial { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr); gap: 20px 32px; margin-top: 16px; }
.story { padding: 10px 0; border-top: 1px solid var(--line); max-width: 72ch; font-size: 13.5px; }
.story .lead { font-size: 12px; color: var(--ink-3); margin-bottom: 2px; }
.story .lead b { color: var(--ink); font-weight: 600; }
.strike { font: 400 15.5px/1.45 var(--serif); padding-top: 8px; border-top: 1px solid var(--line); }
code { font: .88em var(--mono); background: var(--surface-2); padding: 1px 4px; border-radius: 4px; overflow-wrap: anywhere; }
.full { margin-top: 16px; border-top: 1px solid var(--line); }
.full > summary { min-height: 40px; display: flex; align-items: center; gap: 7px; font-weight: 500; cursor: pointer; list-style: none; }
.full > summary::-webkit-details-marker { display: none; }
.full[open] > summary svg.i { transform: rotate(90deg); }
.md { max-width: 88ch; font-size: 13.5px; padding-bottom: 8px; }
.md > * + * { margin-top: 9px; }
.md h3 { font: 600 17px/1.3 var(--serif); margin-top: 18px; }
.md ul, .md ol { padding-left: 20px; }
.md ul { list-style: disc; }
.md ol { list-style: decimal; }
.md pre { font: 12.5px/1.45 var(--mono); overflow-x: auto; padding: 10px; background: var(--bg-2); border-radius: var(--r-sm); }
.md .scroll { overflow-x: auto; }
.md table { border-collapse: collapse; font-size: 12.5px; }
.md th, .md td { text-align: left; vertical-align: top; padding: 6px 14px 6px 0; border-bottom: 1px solid var(--line); }

/* Results View (/results) */
.impact-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.impact-card {
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-md);
  padding: 13px 15px; display: flex; flex-direction: column; gap: 3px; min-width: 0;
}
.impact-card .lbl { font-size: 12px; color: var(--ink-3); }
.impact-card .val { font-size: 24px; line-height: 1.18; }
.impact-card .sub { font-size: 12px; color: var(--ink-2); }

.story-cards { display: grid; gap: 10px; }
.story-card {
  display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; gap: 10px; align-items: start;
  padding: 12px 14px; border-radius: 10px;
  background: var(--surface); border: 1px solid var(--line);
}
.story-card p { font-size: 13.5px; line-height: 1.5; }
.story-card .meta { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 3px; font-size: 12px; color: var(--ink-3); }

.people-group {
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-md);
  padding: 11px 16px; margin-bottom: 10px;
}
.people-group > summary {
  list-style: none; cursor: pointer; display: flex; align-items: center; justify-content: space-between;
  gap: 10px; font: 600 15.5px/1.3 var(--serif);
}
.people-group > summary::-webkit-details-marker { display: none; }
.people-group > summary .grp-left { display: inline-flex; align-items: center; gap: 7px; min-width: 0; }
.people-group[open] > summary svg.i { transform: rotate(90deg); }
.people-list { margin-top: 10px; border-top: 1px solid var(--line); }
.person-row {
  display: grid; grid-template-columns: minmax(170px, 1.2fr) 105px minmax(150px, 1.2fr) auto;
  gap: 8px 14px; align-items: baseline;
  padding: 8px 0; border-bottom: 1px solid var(--line); font-size: 13px;
}
.person-row:last-child { border-bottom: 0; }

.res-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.res-table th, .res-table td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
.res-table th { font-size: 11.5px; font-weight: 600; color: var(--ink-3); text-transform: uppercase; letter-spacing: .04em; white-space: nowrap; }
.res-table tr:last-child td { border-bottom: 0; }
.note-cell { max-width: 44ch; }
.search-in {
  font: 400 13px/1.2 var(--sans); color: var(--ink);
  background: var(--bg-2); border: 1px solid var(--line); border-radius: var(--r-sm);
  padding: 7px 11px; min-height: 36px; min-width: min(260px, 100%);
}
.pager-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--line);
  font-size: 12.5px; color: var(--ink-2);
}

.err-box {
  padding: 12px 14px; border-radius: var(--r-sm);
  border: 1px solid var(--red); background: var(--red-bg); color: var(--ink); font-size: 13px;
}
.empty { padding: 12px 0; color: var(--ink-3); font-size: 13.5px; }

/* Responsive Breakpoints */
@media (max-width: 1120px) {
  .mast { grid-template-columns: minmax(0, 1fr) auto; }
  .nav-cluster { grid-column: 1 / -1; justify-self: start; order: 3; }
  .v2-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 1020px) {
  .split-2, .split-eq, .editorial { grid-template-columns: minmax(0, 1fr); }
  .planes-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .metrics-7 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .impact-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 860px) {
  .f-head { display: none; }
  .f-cols { grid-template-columns: minmax(0, 1fr) auto; row-gap: 5px; }
  .f-cols .f-task, .f-cols .f-line { grid-column: 1 / -1; }
  .l-cols { grid-template-columns: minmax(120px, 1.25fr) minmax(120px, 1.8fr) 96px 72px; }
  .l-cols .reach-cell { display: none; }
  .p-head { display: none; }
  .portal { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  .portal .who { grid-column: 1 / -1; }
  .portal .m-lbl { display: block; }
  .person-row { grid-template-columns: minmax(0, 1fr) auto; }
}
@media (max-width: 640px) {
  .mast-wrap { position: static; }
  .mast {
    grid-template-columns: minmax(0, 1fr);
    padding: 10px 12px; gap: 8px;
  }
  .brand h1 { font-size: 20px; }
  .brand p { display: none; }
  .controls {
    grid-column: 1 / -1; justify-self: stretch;
    justify-content: flex-start; flex-wrap: wrap; gap: 6px;
  }
  .fresh { min-width: 0; width: 100%; }
  #theme-btn, #pause { min-width: 0; }
  .nav-cluster { width: 100%; justify-self: stretch; }
  .tabs { width: 100%; justify-content: space-between; overflow-x: auto; }
  .nav-sep { display: none; }
  .tab, .mode-link { flex: 1 1 auto; min-width: 0; padding: 0 6px; font-size: 12px; }
  .tab kbd { display: none; }
  .page { padding: 12px max(12px, env(safe-area-inset-right)) 44px max(12px, env(safe-area-inset-left)); }
  .panel { padding: 14px; }
  .items li { grid-template-columns: minmax(0, 1fr); }
  .row-actions { justify-content: flex-start; }
  .run-meta-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .delta-strip { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .planes-grid, .v2-kpis, .impact-grid { grid-template-columns: minmax(0, 1fr); }
  .l-head { display: none; }
  .l-cols { grid-template-columns: minmax(0, 1fr) auto; gap: 5px 10px; }
  .l-row .seg-cell { grid-column: 1 / -1; }
  .l-row .counts-cell, .l-row .reach-cell { display: none; }
  .l-row .spark { display: none; }
  .bullet-row { grid-template-columns: minmax(0, 1fr); gap: 5px; }
  .waffle-wrap { grid-template-columns: minmax(0, 1fr); }
  .metrics-7 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .sys-dl > div { grid-template-columns: minmax(0, 1fr); }
  .swim-desktop { display: none; }
  .swim-mobile-list { display: grid; gap: 6px; }
}

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { transition-duration: 0s !important; animation-duration: 0s !important; }
}
</style>
</head>
<body>
<a class="skip-link" href="#main">Skip to main content</a>

<div class="mast-wrap">
  <header class="mast">
    <div class="brand">
      <h1>Research Ops</h1>
      <p id="archive">Family Archive</p>
    </div>

    <nav class="nav-cluster" aria-label="Dashboard navigation">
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

    <div class="controls">
      <span class="fresh" id="fresh-wrap" title="Live status polling freshness"><span class="dot off" id="dot" aria-hidden="true"></span><span class="num" id="fresh">Connecting…</span></span>
      <button type="button" class="btn" id="theme-btn" title="Switch color theme">Theme: Auto</button>
      <button type="button" class="btn" id="pause"></button>
      <button type="button" class="btn" id="refresh" title="Refresh all feeds (R)">
        <svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 1.8v3h-3"/></svg>Refresh
      </button>
    </div>
  </header>
</div>

<div class="page">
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

  <main id="main" tabindex="-1">
    <div id="view-today" class="view-pane" role="tabpanel" aria-labelledby="tab-today">
      <div class="split-2">
        <div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
        <div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
      </div>
    </div>
    <div id="view-ops" class="view-pane" role="tabpanel" aria-labelledby="tab-ops" hidden>
      <div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
    </div>
    <div id="view-explore" class="view-pane" role="tabpanel" aria-labelledby="tab-explore" hidden>
      <div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
    </div>
    <div id="view-results" class="view-pane" hidden>
      <div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>
    </div>
  </main>
</div>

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
    return h`<section><div class="err-box"><strong>Display error in ${label}:</strong> ${String(err && err.message ? err.message : err)}</div></section>`;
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
  // Remove stale keyed nodes first so surviving focused rows stay anchored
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
  // Shorten absolute filesystem paths to clean contribution/target slugs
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
  const lbl = state.theme === 'auto' ? 'Theme: Auto' : state.theme === 'dark' ? 'Theme: Dark' : 'Theme: Light';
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
function liveHash() {
  return '#' + state.view + (state.selectedLine ? '&line=' + encodeURIComponent(state.selectedLine) : '');
}
function writeHash() {
  if (state.mode !== 'live') return;
  const hStr = liveHash();
  if (location.hash !== hStr) history.replaceState(null, '', hStr);
}
function syncNavAria() {
  const isRes = state.mode === 'results';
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
function parseResultsQuery() {
  try {
    const sp = new URLSearchParams(location.search || '');
    state.resultsRun = sp.get('run') || null;
    state.deltaFilter = sp.get('q') || '';
  } catch (e) { /* ignore malformed search */ }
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

/* ---------- Inline SVG Helpers ---------- */
function svgSpark(vals, colorVar) {
  const arr = list(vals).map(Number).filter(Number.isFinite);
  if (arr.length < 2) return h``;
  const lo = Math.min(...arr), hi = Math.max(...arr), span = hi - lo || 1;
  const W = 44, H = 18, pad = 2;
  const pts = arr.map((v, i) => {
    const x = pad + (i / (arr.length - 1)) * (W - pad * 2);
    const y = H - pad - ((v - lo) / span) * (H - pad * 2);
    return x.toFixed(1) + ',' + y.toFixed(1);
  });
  const last = pts[pts.length - 1].split(',');
  return h`<svg class="spark" viewBox="0 0 ${W} ${H}" aria-hidden="true">
    <polyline fill="none" stroke="${colorVar || 'var(--brass)'}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" points="${pts.join(' ')}"/>
    <circle cx="${last[0]}" cy="${last[1]}" r="2.2" fill="${colorVar || 'var(--brass)'}"/>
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

/* ---------- Banner, Notices & Cross-Filter Bar ---------- */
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
  return h`<div class="banner ${st}">
    <div class="banner-top">${icon({ all_clear: 'check', warning: 'alert' }[st] || 'hand')}
      <div class="banner-text"><h2>${b.headline || 'Status not reported'}</h2>${b.subline && h`<p>${b.subline}</p>`}</div>
    </div>
    ${showGroups ? h`
      <div class="small muted" style="margin-top:10px;font-weight:600;">Needs your action (${actionItems.length})</div>
      <ul class="items" style="margin-top:4px;">${actionItems.map(renderItem)}</ul>
      <div class="small muted" style="margin-top:10px;font-weight:600;">Recovering automatically (${infoItems.length})</div>
      <ul class="items" style="margin-top:4px;">${infoItems.map(renderItem)}</ul>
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

function perspLabel(lin, sideId) {
  const found = list(lin && lin.perspectives).find(p => p.id === sideId);
  return found ? found.label : cap(sideId || 'Primary');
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

/* ---------- TODAY VIEW ---------- */
function renderOperatorSummary(st) {
  const r = obj(st.run), q = obj(r.queue), fl = obj(st.fleet);
  const phase = String(r.phase || (r.active ? 'research' : 'idle')).toLowerCase();
  const wave = num(r.wave);
  const threads = num(fl.running_count) ?? list(fl.threads).length;
  const actAge = num(r.last_activity_age_minutes);
  const rem = num(r.remaining_minutes);
  const qAct = num(q.unintegrated_actionable);
  const actLim = num(q.actionable_limit) || 20;
  const overBp = q.over_backpressure === true || (qAct !== null && qAct >= actLim);

  let clockChip = h``;
  if (r.clock_mode === 'timed' && rem !== null) {
    clockChip = rem < 0
      ? tag(`Overdue by ${dur(rem)}`, 'amber')
      : tag(`${dur(rem)} remaining`, 'line');
  }

  return h`<div class="op-summary" data-key="op-summary">
    <div class="op-summary-main">
      ${tag(r.active ? 'Running' : cap(phase), r.active ? 'sage' : 'line')}
      ${wave !== null && wave > 0 && h`<strong>Wave ${int(wave)}</strong>`}
      <span class="op-summary-sep" aria-hidden="true">·</span>
      <span class="num">${plural(threads, 'active thread')}</span>
      ${actAge !== null && h`<span class="op-summary-sep" aria-hidden="true">·</span><span>last activity <strong class="num">${dur(actAge)} ago</strong></span>`}
      ${clockChip}
    </div>
    <div class="tags">
      ${qAct === null
        ? tag('Queue unavailable', 'line')
        : overBp
          ? tag(`Backpressure ${int(qAct)}/${actLim}`, 'amber')
          : tag(`Queue ${int(qAct)}/${actLim}`, 'line')}
    </div>
  </div>`;
}

function renderArchionRunway(ar) {
  if (!ar || !ar.expires) return h`<div class="panel"><h3>Archion pass</h3><p class="empty">No active pass configured.</p></div>`;
  const days = list(ar.days);
  const low = num(ar.est_loads_low), high = num(ar.est_loads_high);
  return h`<div class="panel" data-key="archion-runway">
    <div class="runway-head">
      <h3>Archion pass runway</h3>
      ${tag(ar.days_remaining <= 10 ? (ar.days_remaining + 'd left · ends ' + day(ar.expires)) : ('Ends ' + day(ar.expires)), ar.days_remaining <= 7 ? 'amber' : 'sage')}
    </div>
    <div class="runway-stat">
      <span class="big kpi-num t-brass">${compact(low)}–${compact(high)}</span>
      <span class="small quiet">usable loads left <span class="muted num">(${int(ar.avg_recent_daily)}–${int(ar.daily_cap)}/day)</span></span>
    </div>
    <p class="small quiet" style="margin-top:4px;">Against <strong class="num">${int(ar.open_bio_leaves)}</strong> open biological leaves${num(ar.open_priority_leaves) > 0 && h` + <span class="num">${int(ar.open_priority_leaves)}</span> priority step/in-law leaves`}.</p>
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
    <p class="chart-cap">${ar.expires_tz_note}. Cap: <span class="num">${int(ar.hourly_cap)}/hr</span> · <span class="num">${int(ar.daily_cap)}/day</span> (UTC days).</p>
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
      <button type="button" class="l-row-btn" data-line-id="${ln.id}" aria-pressed="${sel ? 'true' : 'false'}">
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
    ? `${openLineCount} biological lines hold ${int(totalOpenBio)} open online leaves · ${closedBioCount} of ${bio.length} bio lines closed`
    : `All ${bio.length} biological lines have 0 open online leaves`;

  const foldSummary = (arr, label) => arr.length === 0 ? h`` : h`<details class="closed-fold" data-key="fold-${label}">
    <summary>${icon('chev')}<span>${arr.length} closed ${label} (${arr.map(x => `${x.short_name} ${int(x.ancestors)}${x.shallow_wall ? '·wall' : ''}`).join(' · ')})</span></summary>
    <ul>${arr.map(renderLedgerRow)}</ul>
  </details>`;

  return h`<section data-key="lineage-ledger">
    <div class="sec-head">
      <h2>Lineage frontier ledger</h2>
      <span class="finding">${finding}</span>
      <span class="small muted num">${lin.as_of_utc ? 'As of ' + when(lin.as_of_utc) : ''} · Select any branch to cross-filter</span>
    </div>
    <div class="panel">
      <div class="ledger-legend">
        <span class="leg-item"><span class="sw settled"></span>Settled wall / floor</span>
        <span class="leg-item"><span class="sw exhausted"></span>Online exhausted</span>
        <span class="leg-item"><span class="sw proof"></span>Needs proof</span>
        <span class="leg-item"><span class="sw open"></span>Open online</span>
        <span class="small muted">Width = weighted pedigree share · Sparkline guards against expanding-frontier drops</span>
      </div>
      <div class="l-cols l-head" aria-hidden="true">
        <span>Branch</span>
        <span>Weighted frontier share</span>
        <span style="text-align:right">Ancestors</span>
        <span class="counts-cell">Open / Proof</span>
        <span class="reach-cell">Earliest · Gen</span>
      </div>

      ${groupedSides.map(g => h`<div class="kin-group">
        <div class="kin-head"><span class="kin-mark"><span class="kin-rule"></span>${g.label} · Biological</span><span class="num quiet">${int(g.rows.reduce((s, x) => s + x.ancestors, 0))} ancestors · ${int(g.openSum)} open · ${int(g.rows.reduce((s, x) => s + x.needs_proof, 0))} proof</span></div>
        <ul>${g.open.map(renderLedgerRow)}</ul>
        ${foldSummary(g.done, g.label + ' bio lines')}
      </div>`)}

      ${adopt.length > 0 && h`<div class="kin-group">
        <div class="kin-head"><span class="kin-mark"><span class="kin-rule adoptive"></span>Adoptive &amp; Legal Anchors</span><span class="quiet small">Kept distinct from biological ancestry</span></div>
        <div class="adoptive-row">${adopt.map(a => h`<span class="adoptive-chip"><span class="t-adoptive">═</span><span>${a.anchor}</span></span>`)}</div>
      </div>`}

      ${prioSorted.length > 0 && h`<div class="kin-group">
        <div class="kin-head"><span class="kin-mark"><span class="kin-rule step"></span>Priority Step-Family &amp; In-Law Lines</span><span class="num quiet">${int(prioSorted.reduce((s, x) => s + x.ancestors, 0))} ancestors · ${int(prioSorted.reduce((s, x) => s + x.open_leaves, 0))} open</span></div>
        <ul>${prioSorted.map(renderLedgerRow)}</ul>
      </div>`}
    </div>
  </section>`;
}

function renderPortraitWaffle(p) {
  const po = obj(p);
  const cov = num(po.bio_covered), elig = num(po.bio_eligible);
  const stag = num(po.stagnant_runs);
  if (elig === null || elig <= 0) {
    return h`<div class="panel" data-key="portrait-waffle">
      <div class="runway-head"><h3>Biological portrait coverage</h3>${tag('Unavailable', 'line')}</div>
      <p class="empty">No eligible G2–G4 biological portrait denominator recorded in recent run summaries.</p>
    </div>`;
  }
  const covered = Math.max(0, Math.min(elig, cov || 0));
  const scaled = elig > 120;
  const totalCells = scaled ? 100 : elig;
  const filledCells = scaled ? Math.round((covered / elig) * 100) : covered;
  const cells = [];
  for (let i = 0; i < totalCells; i++) cells.push(h`<span class="wcell ${i < filledCells ? 'filled' : ''}" aria-hidden="true"></span>`);
  const statusLine = stag === null
    ? 'Historical trend not yet recorded across multiple runs.'
    : stag >= 3
      ? `Unchanged across the last ${int(stag)} run closeouts — worth dedicating an early portrait wave.`
      : 'Updated within recent runs.';
  return h`<div class="panel" data-key="portrait-waffle">
    <div class="runway-head">
      <h3>Biological portrait coverage</h3>
      ${stag !== null && stag >= 3 ? tag(`Flat across ${int(stag)} runs`, 'amber') : tag(`${int(covered)} / ${int(elig)}`, 'sage')}
    </div>
    <div class="waffle-wrap">
      <div class="waffle-grid" role="img" aria-label="${int(covered)} of ${int(elig)} eligible biological G2 to G4 ancestors have portraits">${cells}</div>
      <div>
        <p class="waffle-big kpi-num">${int(covered)} <span class="quiet">/ ${int(elig)} eligible G2–G4</span></p>
        <p class="small quiet" style="margin-top:6px;">${statusLine}${scaled ? ' (100-cell normalized grid.)' : ''}</p>
        <p class="small muted" style="margin-top:8px;">Full archive inventory: <span class="num">${int(po.total_inventory)}</span> portraits across <span class="num">${int(po.unique_people)}</span> people (${int(obj(po.by_provenance).primary)} primary · ${int(obj(po.by_provenance).member_uploaded)} member).</p>
      </div>
    </div>
  </div>`;
}

function renderDiscoveryPanel(disc) {
  const allNotes = list(obj(disc).notes);
  const notes = state.selectedLine
    ? allNotes.filter(n => n.matched_line_id === state.selectedLine)
    : allNotes;

  if (state.selectedLine && notes.length === 0) {
    return h`<div class="panel" data-key="discovery-rail">
      <div class="runway-head" style="margin-bottom:8px;">
        <h3>Latest discoveries &amp; walls</h3>
        <button type="button" class="pill-btn" data-clear-filter="1">${icon('x')}Clear line filter</button>
      </div>
      <p class="empty">No discovery notes recorded for this selected line yet (${allNotes.length} notes exist on other branches).</p>
    </div>`;
  }

  const lead = notes.find(n => n.impact === 'major' || n.kind === 'breakthrough') || notes[0];
  const rest = notes.filter(n => n !== lead).slice(0, 8);
  const leadLbl = lead ? (lead.line || 'Highlight') : '';

  return h`<div class="panel" data-key="discovery-rail">
    <div class="runway-head" style="margin-bottom:10px;">
      <h3>Latest discoveries &amp; walls</h3>
      <span class="small muted">◆ breakthrough · ● find · ◼ portrait · ▮ wall</span>
    </div>
    ${lead ? h`<div class="lead-story">
      <div class="meta">${discGlyph(lead.kind, lead.impact)}<strong>${leadLbl}</strong>${lead.anchor && h`<span>· ${lead.anchor}</span>`}${lead.ts_utc && h`<span class="num">${when(lead.ts_utc)}</span>`}</div>
      <p>${inline(cleanNoteText(lead.text, leadLbl))}</p>
    </div>` : h`<p class="empty">No discovery notes recorded yet.</p>`}
    ${rest.length > 0 && h`<ul class="disc-rail">${rest.map(n => {
      const lbl = n.line || cap(n.kind || 'find');
      const txt = truncWord(cleanNoteText(n.text, lbl), 152);
      const hasLine = Boolean(n.matched_line_id);
      return h`<li class="disc-item ${hasLine ? 'interactive' : ''}" data-key="note-${n.id}" ${hasLine ? h`data-line-id="${n.matched_line_id}" tabindex="0" role="button"` : ''}>
        ${discGlyph(n.kind, n.impact)}
        <div><strong>${lbl}</strong> <span class="quiet">${inline(txt)}</span></div>
        <span class="small muted num">${when(n.ts_utc)}</span>
      </li>`;
    })}</ul>`}
  </div>`;
}

function renderLiveFleet(fleet, opts) {
  const fl = obj(fleet);
  const threads = list(fl.threads);
  const recent = list(fl.recent_35m);
  const daemons = list(fl.daemons);
  const count = num(fl.running_count) ?? threads.length;
  const byProv = obj(fl.by_provider);
  const showDaemons = Boolean(opts && opts.showDaemons);
  const provTone = p => p === 'antigravity' ? 'brass' : p === 'claude' ? 'sage' : 'line';
  const kinClass = k => k === 'biological' ? 'bio' : k === 'adoptive_legal' ? 'adoptive' : 'step';

  const provPills = Object.entries(byProv).map(([p, n]) => tag(`${n} ${cap(p)}`, provTone(p)));
  const renderLineBadge = item => {
    if (!item.line_label && !item.person_name) return h`<div class="f-line"><span class="small muted">—</span></div>`;
    return h`<div class="f-line">
      ${item.person_name && h`<span style="font-weight:500;font-size:12.5px;">${item.person_name}</span>`}
      ${item.line_label ? h`<button type="button" class="f-line-btn ${kinClass(item.kinship)}" data-line-id="${item.line_id || ''}" title="Click to filter page by ${item.line_label}">${item.line_label}${item.side_label ? ' · ' + item.side_label : ''}</button>` : h`<span class="small muted num">${item.person_id}</span>`}
    </div>`;
  };

  const sysDaemons = daemons.filter(d => d.role !== 'orchestrator');
  const orchDaemons = daemons.filter(d => d.role === 'orchestrator');

  return h`<section data-key="live-fleet-${showDaemons ? 'ops' : 'today'}">
    <div class="sec-head">
      <h2>Active threads &amp; running agents</h2>
      <div class="right">
        <span class="fleet-count"><span class="live-pulse ${count > 0 ? '' : 'idle'}" aria-hidden="true"></span><span class="num">${int(count)}</span> ${count === 1 ? 'thread running' : 'threads running'}</span>
        ${provPills}
      </div>
    </div>
    <div class="panel">
      ${threads.length > 0 ? h`
        <div class="f-cols f-head" aria-hidden="true"><span>Agent &amp; model</span><span>Currently doing</span><span>Ancestor &amp; family line</span><span style="text-align:right">Elapsed</span></div>
        <ul>${threads.map(t => {
          const dim = state.selectedLine && t.line_id && t.line_id !== state.selectedLine;
          const tk = cleanTaskLabel(t.task);
          return h`<li class="f-cols f-row ${dim ? 'dimmed' : ''}" data-key="thr-${t.worker_id}">
            <div class="f-agent">
              <div class="f-agent-top">${tag(cap(t.provider || 'agent'), provTone(t.provider))}${tag('P' + (t.plane || 2), 'line')}</div>
              <span class="small muted num">${[...new Set([t.model, t.role].filter(Boolean))].join(' · ')}</span>
            </div>
            <div class="f-task">
              <strong ${tk.full ? h`title="${tk.full}"` : ''}>${tk.text}</strong>
              <div class="small muted">${t.signal || ''}${t.pid ? ' · PID ' + t.pid : ''}${t.expires_in_minutes != null ? ' · lock ' + dur(t.expires_in_minutes) + ' left' : ''}</div>
            </div>
            ${renderLineBadge(t)}
            <div class="f-time num"><strong>${t.elapsed_minutes != null ? dur(t.elapsed_minutes) : 'live'}</strong></div>
          </li>`;
        })}</ul>
      ` : h`<p class="empty">No active worker threads detected right now (between waves or idle). Check recent activity below.</p>`}

      ${recent.length > 0 && h`<details class="recent-strip" data-key="recent-35m-${showDaemons ? 'ops' : 'today'}">
        <summary>${icon('chev')}<span>Recent thread activity (last 35m · ${recent.length} finished/staged)</span></summary>
        <ul style="margin-top:6px;">${recent.slice(0, 8).map(r => {
          const rtk = cleanTaskLabel(r.task || r.id);
          return h`<li class="f-cols f-row" data-key="rec-${r.id}">
            <div class="f-agent"><div class="f-agent-top">${tag(cap(r.provider || 'agent'), provTone(r.provider))}${tag(r.stage || 'done', r.stage === 'integrated' || r.stage === 'verified' ? 'sage' : 'line')}</div></div>
            <div class="f-task small num wrap-any" ${rtk.full ? h`title="${rtk.full}"` : ''}>${rtk.text}</div>
            ${renderLineBadge(r)}
            <div class="f-time small muted num">${r.age_minutes != null ? dur(r.age_minutes) + ' ago' : ''}</div>
          </li>`;
        })}</ul>
      </details>`}

      ${showDaemons && daemons.length > 0 && h`<div class="daemon-block">
        ${sysDaemons.length > 0 && h`<div>
          <div class="small muted" style="margin-bottom:5px;">Background support daemons (excluded from thread count)</div>
          <div class="daemon-list">${sysDaemons.map(d => h`<div class="daemon-row"><span class="daemon-name">${d.name}</span><span class="small muted num">${dur(d.elapsed_minutes)} · ${d.detail}</span></div>`)}</div>
        </div>`}
        ${orchDaemons.length > 0 && h`<div>
          <div class="small muted" style="margin-bottom:5px;">Active dispatch orchestrators</div>
          <div class="daemon-list">${orchDaemons.map(d => {
            const dn = cleanTaskLabel(d.name);
            return h`<div class="daemon-row"><span class="daemon-name" ${dn.full ? h`title="${dn.full}"` : ''}>${dn.text}</span><span class="small muted num">${dur(d.elapsed_minutes)} · ${d.detail}</span></div>`;
          })}</div>
        </div>`}
      </div>`}
    </div>
  </section>`;
}

function renderToday(st, vz) {
  const r = obj(st.run), d = obj(r.deltas), q = obj(r.queue), fl = obj(st.fleet);
  const phase = String(r.phase || (r.active ? 'research' : 'idle')).toLowerCase();
  const wave = num(r.wave);
  const title = wave !== null && wave > 0 ? 'Wave ' + wave : r.active ? 'Run active' : 'No active run';
  const actAge = num(r.last_activity_age_minutes), hbAge = num(r.heartbeat_age_minutes);
  const rem = num(r.remaining_minutes);
  const portals = list(st.portals);
  const activePortals = portals.filter(p => p.active_session);
  const qAct = num(q.unintegrated_actionable), qSing = num(q.singletons), qHeld = num(q.held_for_review);
  const actLim = num(q.actionable_limit) || 20;
  const overBp = q.over_backpressure === true || (qAct !== null && qAct >= actLim);
  const byPlane = obj(fl.by_plane);
  const p1Cnt = num(byPlane['1']) || activePortals.length;
  const p2Cnt = num(byPlane['2']) || 0;
  const p4Cnt = num(byPlane['4']) || 0;
  const p2Provs = list(fl.threads).filter(t => t.plane === 2).map(t => cap(t.provider));
  const p4Provs = list(fl.threads).filter(t => t.plane === 4).map(t => cap(t.provider));

  const briefLeft = h`<div class="panel" data-key="run-brief">
    <div class="run-title">
      <strong>${title}</strong>
      ${tag(cap(phase), r.active ? 'sage' : '')}
      <span class="small muted num">${r.run_id || 'No run recorded'}</span>
    </div>
    <dl class="run-meta-grid">
      <div class="kv">
        <dt>${r.active ? 'Elapsed' : 'Duration'}</dt>
        <dd class="num">${dur(r.elapsed_minutes)} <span class="small muted">${r.started_utc ? 'since ' + when(r.started_utc) : ''}</span>${r.clock_mode === 'timed' && rem !== null ? h`<div class="small ${rem < 0 ? 't-amber' : 'muted'}">${rem < 0 ? 'Overdue ' + dur(rem) : dur(rem) + ' left'}</div>` : ''}</dd>
      </div>
      <div class="kv"><dt>Last activity</dt><dd>${actAge !== null ? h`<span class="num t-sage">${dur(actAge)} ago</span> <span class="small muted">(${r.last_activity_source || 'signal'})</span>` : h`<span class="muted">None</span>`}</dd></div>
      <div class="kv"><dt>Coordinator beat</dt><dd>${hbAge !== null ? h`<span class="num ${r.heartbeat_stale ? 't-amber' : ''}">${dur(hbAge)} ago</span>` : h`<span class="muted">None</span>`}</dd></div>
    </dl>
    ${r.next_step && h`<p class="next-line"><strong>Next:</strong> ${inline(r.next_step)}</p>`}
    <dl class="delta-strip" title="Live run-baseline deltas (run start → current archive totals)">
      <div class="delta-cell"><dt>Bio ancestors</dt><dd class="kpi-num ${num(d.bio_ancestors_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.bio_ancestors_delta)}</dd></div>
      <div class="delta-cell"><dt>People</dt><dd class="kpi-num ${num(d.people_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.people_delta)}</dd></div>
      <div class="delta-cell"><dt>Ceilings</dt><dd class="kpi-num ${num(d.ceilings_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.ceilings_delta)}</dd></div>
      <div class="delta-cell"><dt>Originals</dt><dd class="kpi-num ${num(d.originals_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.originals_delta)}</dd></div>
      <div class="delta-cell"><dt>Bio portraits</dt><dd class="kpi-num ${num(d.bio_portraits_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.bio_portraits_delta)}</dd></div>
    </dl>
  </div>`;

  const fourPlanes = h`<section data-key="planes-strip">
    <div class="sec-head">
      <h2>4-Plane live pulse</h2>
      <span class="finding">Click any plane to jump directly to its Operations telemetry</span>
    </div>
    <div class="planes-grid">
      <button type="button" class="plane-box" data-jump="ops" data-jump-target="ops-portals">
        <div class="p-top"><strong>Plane 1 · Portals</strong>${tag(p1Cnt ? p1Cnt + ' active' : 'Idle', p1Cnt ? 'sage' : '')}</div>
        <p>${activePortals.length ? activePortals.map(p => p.label).join(', ') + ' locked now' : 'No active browser locks right now'}</p>
      </button>
      <button type="button" class="plane-box" data-jump="ops" data-jump-target="live-fleet-ops">
        <div class="p-top"><strong>Plane 2 · CLI workers</strong>${tag(p2Cnt ? p2Cnt + ' running' : 'Quiet', p2Cnt ? 'brass' : '')}</div>
        <p>${p2Cnt ? [...new Set(p2Provs)].join(', ') + ' actively running' : 'No open-archive CLI workers right now'}</p>
      </button>
      <button type="button" class="plane-box" data-jump="ops" data-jump-target="ops-swim-sec">
        <div class="p-top"><strong>Plane 3 · Local screen</strong>${tag('No live signal', 'line')}</div>
        <p>Local pre-filtering does not emit live status telemetry yet.</p>
      </button>
      <button type="button" class="plane-box ${overBp ? 'warn' : ''}" data-jump="ops" data-jump-target="ops-mid">
        <div class="p-top">
          <strong>Plane 4 · Verify &amp; OCC</strong>
          <div class="tags">
            ${overBp && tag('Backpressure', 'amber')}
            ${p4Cnt > 0 ? tag(p4Cnt + ' verifying', 'sage') : (!overBp && tag(qAct === null ? 'Unavailable' : 'Nominal', qAct === null ? 'line' : 'sage'))}
          </div>
        </div>
        <p class="num">${p4Cnt ? [...new Set(p4Provs)].join(', ') + ' verifying · ' : ''}${qAct === null ? 'Queue telemetry unavailable' : `${int(qAct)}/${actLim} staged · ${int(qSing)} conflict-free · ${int(qHeld)} review`}</p>
      </button>
    </div>
  </section>`;

  return h`
    ${safeSection('operator summary', () => renderOperatorSummary(st))}
    <section class="split-2" data-key="today-top">
      ${safeSection('run briefing', () => briefLeft)}
      ${safeSection('Archion runway', () => vz ? renderArchionRunway(vz.archion_runway) : h`<div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>`)}
    </section>
    ${safeSection('live fleet', () => renderLiveFleet(fl, { showDaemons: false }))}
    ${safeSection('lineage ledger', () => vz ? renderLineageLedger(vz.lineage) : h`<section><div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar md"></div></div></section>`)}
    <section class="split-2" data-key="today-mid">
      ${safeSection('portraits', () => vz ? renderPortraitWaffle(vz.portraits) : h`<div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div></div>`)}
      ${safeSection('discoveries', () => vz ? renderDiscoveryPanel(vz.discoveries) : h`<div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div></div>`)}
    </section>
    ${safeSection('4-plane pulse', () => fourPlanes)}
  `;
}

/* ---------- OPERATIONS VIEW ---------- */
function renderSwimlanes(st, vz) {
  const ot = obj(vz && vz.ops_timeline);
  const rawStart = toDate(ot.window_start_utc), tEnd = toDate(ot.window_end_utc);
  if (!rawStart || !tEnd) return h`<div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div></div>`;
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
    if (items.length > 0 || s !== 'gemini') lanes.push({ id: 'svc-' + s, label: cap(s) + (s === 'antigravity' ? ' leases' : ' CLI'), plane: planeLbl, kind: 'cli', spans: items });
  }
  lanes.push({ id: 'local-m4', label: 'Local screen', plane: 'P3', kind: 'unobserved' });

  const W = 900, L = 148, R = 18, rowH = 26, topY = 22;
  const plotW = W - L - R;
  const H = topY + lanes.length * rowH + 14;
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
    return h`<g><line x1="${x.toFixed(1)}" y1="${topY - 4}" x2="${x.toFixed(1)}" y2="${H - 10}" stroke="var(--line)" stroke-dasharray="${f === 1 ? '' : '2 3'}"/><text x="${x.toFixed(1)}" y="13" text-anchor="${f === 1 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${lbl}</text></g>`;
  });

  const rows = lanes.map((ln, idx) => {
    const y = topY + idx * rowH;
    const midY = y + rowH / 2;
    const marks = [];
    if (ln.kind === 'portal') {
      for (const ev of ln.events) {
        const x = xOf(ev.ts_utc);
        // Fixed 4px width on time axis; height encodes query volume cleanly (6px..18px)
        const mh = Math.max(6, Math.min(18, 6 + Math.round(Math.sqrt(Math.max(0, num(ev.queries) || 0)) * 1.4)));
        const my = y + (rowH - mh) / 2;
        const fill = ev.status === 'ok' ? 'var(--teal)' : 'var(--amber)';
        const tip = `${ln.label} · ${when(ev.ts_utc)} · ${int(ev.queries)} queries (${ev.status})${ev.note ? ' — ' + ev.note : ''}`;
        marks.push(h`<rect x="${Math.max(L, x - 2).toFixed(1)}" y="${my.toFixed(1)}" width="4" height="${mh}" rx="1.5" fill="${fill}" opacity="0.9" class="swim-mark" data-tip="${tip}"/>`);
      }
      if (ln.active) {
        const x1 = xOf(ln.active.started_utc || tEnd);
        const x2 = L + plotW;
        const tip = `${ln.label} active session: ${ln.active.owner} (${dur(ln.active.age_minutes)} elapsed, expires in ${dur(ln.active.expires_in_minutes)})`;
        marks.push(h`<rect x="${x1.toFixed(1)}" y="${y + 4}" width="${Math.max(6, x2 - x1).toFixed(1)}" height="18" rx="3" fill="var(--brass)" opacity="0.92" class="swim-mark" data-tip="${tip}"/>`);
      }
    } else if (ln.kind === 'cli') {
      for (const sp of ln.spans) {
        const x1 = xOf(sp.start_utc), x2 = xOf(sp.end_utc);
        const w = Math.max(4, x2 - x1);
        const fill = sp.active ? 'var(--brass)' : sp.released ? 'var(--sage)' : 'var(--ink-3)';
        const op = sp.expired_unreleased ? '0.45' : '0.82';
        const tip = `${ln.label} assigned: ${sp.person_id || sp.archival_id || 'unit'} ${sp.band || ''} · ${when(sp.start_utc)} (${sp.active ? 'active' : sp.released ? 'released' : 'expired without release'})`;
        marks.push(h`<rect x="${x1.toFixed(1)}" y="${y + 7}" width="${w.toFixed(1)}" height="12" rx="2.5" fill="${fill}" opacity="${op}" class="swim-mark" data-tip="${tip}"/>`);
      }
    } else {
      marks.push(h`<text x="${L + 8}" y="${midY + 4}" font-size="11.5" fill="var(--ink-3)" font-style="italic">No live telemetry emitted (unobserved)</text>`);
    }
    return h`<g>
      <line x1="0" y1="${y}" x2="${W}" y2="${y}" stroke="var(--line)" opacity="0.55"/>
      <text x="4" y="${midY + 4}" font-size="11" fill="var(--ink-3)" class="num">${ln.plane}</text>
      <text x="28" y="${midY + 4}" font-size="12" fill="var(--ink-2)">${ln.label}</text>
      ${marks}
    </g>`;
  });

  // Mobile-friendly latest-per-lane summary (replaces unreadable shrunk SVG on phones)
  const mobileRows = lanes.map(ln => {
    let summary = 'Quiet in last 12h';
    let tone = 'line';
    if (ln.kind === 'unobserved') {
      summary = 'No live telemetry emitted';
    } else if (ln.kind === 'portal') {
      const evs = ln.events;
      const last = evs[evs.length - 1];
      if (ln.active) { summary = `Active session (${dur(ln.active.age_minutes)} elapsed)`; tone = 'brass'; }
      else if (last) { summary = `${evs.length} batches · last ${when(last.ts_utc)} (${int(last.queries)}q)`; tone = last.status === 'ok' ? 'sage' : 'amber'; }
    } else if (ln.kind === 'cli') {
      const sps = ln.spans;
      const last = sps[sps.length - 1];
      if (last) { summary = `${sps.length} leases · last ${when(last.start_utc)} (${last.active ? 'active' : last.released ? 'released' : 'expired'})`; tone = last.active ? 'brass' : 'sage'; }
    }
    return h`<div class="daemon-row">
      <span><span class="num muted">${ln.plane}</span> <strong>${ln.label}</strong></span>
      ${tag(summary, tone)}
    </div>`;
  });

  return h`<div class="panel chart-box" data-key="ops-swimlane">
    <div class="chart-legend">
      <span>Portal tick height = query volume · Brass bar = active session · Sage = released lease · Faded = expired</span>
      <span class="num">Window ending ${endLbl}</span>
    </div>
    <div class="swim-desktop">
      <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="group" aria-label="12-hour operational swimlane across portals and CLI agents">
        ${ticks}${rows}
      </svg>
      <div class="chart-readout">
        <span id="swim-readout" class="wrap-any">${state.pinnedSwimTip || 'Hover or click any mark to inspect exact session or lease details.'}</span>
        ${state.pinnedSwimTip && h`<button type="button" class="pill-btn" data-clear-swim="1">${icon('x')}Clear</button>`}
      </div>
    </div>
    <div class="swim-mobile-list">${mobileRows}</div>
  </div>`;
}

function renderHeatStrip(hm) {
  if (!hm || !list(hm.grid).length) return h`<p class="small muted">No 7-day usage log retained.</p>`;
  const days = list(hm.days), grid = list(hm.grid);
  const cellW = 22, cellH = 13, gap = 2, L = 52, T = 16;
  const W = L + 24 * (cellW + gap) + 6;
  const H = T + days.length * (cellH + gap) + 4;
  let maxQ = 1;
  for (const row of grid) for (const c of row) if (c[0] > maxQ) maxQ = c[0];
  const hrs = [0, 6, 12, 18, 23].map(hr => h`<text x="${L + hr * (cellW + gap) + cellW / 2}" y="11" text-anchor="middle" font-size="10" fill="var(--ink-3)" class="num">${String(hr).padStart(2, '0')}h</text>`);
  const rows = days.map((d, di) => {
    const y = T + di * (cellH + gap);
    const cells = grid[di].map((c, hi) => {
      const x = L + hi * (cellW + gap);
      const q = c[0], sev = c[1];
      const op = q > 0 ? (0.2 + 0.8 * Math.min(1, q / maxQ)).toFixed(2) : '0';
      const fill = sev >= 2 ? 'var(--amber)' : 'var(--teal)';
      return h`<g><rect x="${x}" y="${y}" width="${cellW}" height="${cellH}" rx="2.5" fill="var(--bg-2)" stroke="var(--line)" stroke-width="0.6"/>${(q > 0 || sev >= 2) && h`<rect x="${x}" y="${y}" width="${cellW}" height="${cellH}" rx="2.5" fill="${fill}" opacity="${sev >= 2 && q === 0 ? '0.6' : op}"><title>${d} ${String(hi).padStart(2, '0')}:00 UTC · ${q} queries${sev >= 2 ? ' (limit/cooldown)' : ''}</title></rect>`}</g>`;
    });
    return h`<g><text x="2" y="${y + 10}" font-size="10.5" fill="var(--ink-3)" class="num">${String(d || '').slice(5)}</text>${cells}</g>`;
  });
  return h`<div class="scroll-x"><svg class="chart-svg" style="min-width:520px;max-width:660px;margin-top:6px;" viewBox="0 0 ${W} ${H}" role="img" aria-label="7-day by 24-hour usage rhythm for ${hm.label}">${hrs}${rows}</svg></div>`;
}

function renderOperations(st, vz) {
  const r = obj(st.run), q = obj(r.queue), sys = obj(st.system), ag = obj(st.agents);
  const portals = list(st.portals);
  const heatMapByOrig = {};
  for (const hm of list(vz && vz.ops_timeline && vz.ops_timeline.portal_heatmaps)) heatMapByOrig[hm.origin] = hm;

  const qAct = num(q.unintegrated_actionable), qSing = num(q.singletons), qHeld = num(q.held_for_review);
  const actLim = num(q.actionable_limit) || 20, singLim = num(q.singleton_limit) || 8;
  const overBp = q.over_backpressure === true || (qAct !== null && qAct >= actLim);
  const actMax = Math.max(actLim * 1.4, qAct || 0, 24);
  const singMax = Math.max(singLim * 1.5, qSing || 0, 12);

  const queuePanel = h`<div class="panel" data-key="ops-queue">
    <div class="runway-head" style="margin-bottom:10px;">
      <h3>OCC queue &amp; backpressure</h3>
      ${qAct === null ? tag('Unavailable', 'line') : overBp ? tag('Drain recommended', 'amber') : tag('Within limits', 'sage')}
    </div>
    ${qAct === null ? h`<p class="empty">Live queue counts are currently unavailable.</p>` : h`
      <div class="bullet-row">
        <div><strong>Actionable staged</strong><div class="small muted">Backpressure at ${actLim}</div></div>
        <div>
          <div class="b-track">
            <div class="b-fill ${overBp ? 'hot' : ''}" style="width:${Math.min(100, (qAct / actMax) * 100).toFixed(1)}%"></div>
            <span class="b-tick amber" style="left:${((actLim / actMax) * 100).toFixed(1)}%" title="Backpressure threshold: ${actLim}"></span>
          </div>
          <div class="b-scale num"><span>0</span><span class="mk t-amber" style="left:${((actLim / actMax) * 100).toFixed(1)}%">limit ${actLim}</span><span>${int(actMax)}</span></div>
        </div>
        <div class="num" style="text-align:right"><strong class="${overBp ? 't-amber' : ''}">${int(qAct)}</strong> <span class="muted">/ ${actLim}</span></div>
      </div>
      <div class="bullet-row">
        <div><strong>Conflict-free singletons</strong><div class="small muted">Fast-merge batch at ${singLim}</div></div>
        <div>
          <div class="b-track">
            <div class="b-fill ${qSing !== null && qSing >= singLim ? 'hot' : ''}" style="width:${Math.min(100, ((qSing || 0) / singMax) * 100).toFixed(1)}%"></div>
            <span class="b-tick" style="left:${((singLim / singMax) * 100).toFixed(1)}%" title="Drain trigger: ${singLim}"></span>
          </div>
          <div class="b-scale num"><span>0</span><span class="mk" style="left:${((singLim / singMax) * 100).toFixed(1)}%">batch ${singLim}</span><span>${int(singMax)}</span></div>
        </div>
        <div class="num" style="text-align:right"><strong>${int(qSing)}</strong> <span class="muted">/ ${singLim}</span></div>
      </div>
      <div class="bullet-row metric-only">
        <div><strong>Held for blind review</strong><div class="small muted">Awaiting independent cross-model verifier (no fixed cap)</div></div>
        <div class="num"><strong>${int(qHeld)}</strong></div>
      </div>
    `}
    <p class="chart-cap">${qAct > 0 && qSing === 0 ? 'Zero conflict-free singletons right now — remaining staged items need conflict resolution or blind verification before fast-merge.' : 'Queue counters represent live actionable WIP.'} Historical archived/held total (<span class="num">${int(q.held_total)}</span>) stays outside live backpressure.</p>
  </div>`;

  const provs = list(sys.providers);
  const provPanel = h`<div class="panel" data-key="ops-providers">
    <div class="runway-head" style="margin-bottom:10px;">
      <h3>AI provider quotas &amp; 5-hour burn</h3>
      <span class="small muted">80% soft · 90% hard cap</span>
    </div>
    ${provs.map(v => {
      const used = num(v.used_pct);
      const metered = v.metered === true && used !== null;
      const fillCls = !metered ? 'unmetered' : used >= 90 ? 'over' : used >= 80 ? 'hot' : '';
      const paceDelta = num(v.pace_delta_pct);
      const winLbl = v.window_label && v.window_label !== 'metered' ? v.window_label : (metered ? 'metered window' : 'Unmetered');
      const unsplit = num(v.unsplit_tokens_5h) || num(v.tokens_unsplit_5h) || ((num(v.tokens_5h) && !num(v.fresh_in_5h) && !num(v.output_5h)) ? num(v.tokens_5h) : null);
      return h`<div class="bullet-row" data-key="prov-${v.name}">
        <div>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;"><strong>${cap(v.name)}</strong>${tag(winLbl, 'line')}</div>
          <div class="small muted" style="margin-top:2px;">${metered ? (v.resets_at ? 'resets ' + when(v.resets_at) : 'live quota feed') : 'No live quota feed'}</div>
        </div>
        <div>
          <div class="b-track" title="${metered ? Math.round(used) + '% used' : 'Unmetered (best-effort) — never plotted as 0%'}">
            <div class="b-fill ${fillCls}" style="width:${metered ? Math.min(100, used).toFixed(1) : 100}%"></div>
            ${metered && h`<span class="b-tick amber" style="left:80%" title="80% soft throttle"></span><span class="b-tick red" style="left:90%" title="90% hard stop"></span>`}
          </div>
          ${metered && h`<div class="b-scale num"><span>0%</span><span class="mk t-amber" style="left:80%;transform:translateX(-100%)">80%</span><span class="mk t-red" style="left:90%;transform:translateX(-8%)">90%</span></div>`}
          <div class="prov-meta num">
            <span>5h: ${int(v.turns_5h)} turns</span>
            ${(num(v.fresh_in_5h) !== null || num(v.output_5h) !== null) && h`<span>in ${compact(v.fresh_in_5h)} · out ${compact(v.output_5h)}</span>`}
            ${unsplit !== null && unsplit > 0 && h`<span>unsplit ${compact(unsplit)}</span>`}
            ${paceDelta !== null && h`<span class="${paceDelta > 12 ? 't-amber' : 'muted'}">pace ${delta(Math.round(paceDelta))}%</span>`}
          </div>
        </div>
        <div class="num" style="text-align:right">${metered ? h`<strong class="${used >= 90 ? 't-red' : used >= 80 ? 't-amber' : ''}">${Math.round(used)}%</strong>` : tag('Best-effort', 'line')}</div>
      </div>`;
    })}
    <p class="chart-cap">Hatched tracks indicate unmetered providers (no live API quota feed); 5-hour token counts are tracked independently from subscription windows.</p>
  </div>`;

  const portalTone = s => {
    s = String(s || '').toLowerCase();
    if (/auth_expired|login_expired/.test(s)) return 'red';
    if (/turnstile|bot|cooldown|rate|429|block|recheck|stale/.test(s)) return 'amber';
    return /^(ok|healthy|active)$/.test(s) ? 'sage' : '';
  };
  const portalBullet = (used, max, unit, aimd, mobileLabel) => {
    const u = num(used) || 0, m = num(max);
    if (m === null || m <= 0) {
      return h`<div>
        <span class="m-lbl">${mobileLabel}</span>
        <div class="small num"><strong>${int(u)}</strong> <span class="muted">in ${unit === 'hr' ? '1h' : '24h'} · AIMD</span></div>
      </div>`;
    }
    const ratio = m > 0 ? Math.min(1, u / m) : 0;
    const throttled = Boolean(aimd && aimd < 0.99 && aimd > 0);
    const rawCap = throttled ? Math.round(m / aimd) : m;
    const effPos = rawCap > 0 ? Math.min(100, (m / rawCap) * 100) : 100;
    const fillPos = rawCap > 0 ? Math.min(100, (u / rawCap) * 100) : 0;
    return h`<div>
      <span class="m-lbl">${mobileLabel}</span>
      <div class="small num"><strong>${int(u)}</strong> <span class="muted">/ ${int(m)} ${unit}${throttled ? ` (${Math.round(aimd * 100)}% AIMD)` : ''}</span></div>
      <div class="b-track" style="height:8px;margin-top:4px;">
        <div class="b-fill ${ratio >= 0.85 ? 'hot' : ''}" style="width:${fillPos.toFixed(1)}%"></div>
        ${throttled && h`<span class="b-tick amber" style="left:${effPos.toFixed(1)}%" title="AIMD throttled effective cap: ~${int(m)} of ~${int(rawCap)} nominal"></span>`}
      </div>
    </div>`;
  };

  const portalsPanel = h`<section data-key="ops-portals">
    <div class="sec-head">
      <h2>Commercial portals</h2>
      <span class="finding">1-hour &amp; 24-hour rolling budgets · Amber tick marks AIMD throttled cap</span>
    </div>
    <div class="panel">
      <div class="p-head" aria-hidden="true"><span>Portal</span><span>Status &amp; cooldown</span><span>Browser</span><span>Past hour</span><span>Past 24 hours</span></div>
      <ul>${portals.map(p => {
        const url = safeUrl(p.login_url);
        const cd = num(p.cooldown_remaining_min);
        const s = p.active_session;
        const hm = heatMapByOrig[p.origin];
        const bOwn = ownerCompact(p.browser_owner, p.browser_owner_label);
        return h`<li class="portal" data-key="portal-${p.origin}">
          <div class="name">${url ? h`<a href="${url}" target="_blank" rel="noopener">${p.label}${icon('ext')}</a>` : p.label}</div>
          <div class="tags">${tag(p.status_label || p.status, portalTone(p.status))}${cd > 0 && h`<span class="small t-amber num">${dur(cd)} left</span>`}${p.keepalive_due && tag('Keepalive', 'line')}${(p.status === 'down' || p.status === 'down_recheck' || p.status === 'rate_limited' || (p.status === 'turnstile' && (num(p.consecutive_turnstile_hits) || 0) <= 1)) && tag(cd > 0 ? 'Auto-retry in ' + Math.round(cd) + 'm' : 'Auto-retry ready', 'line')}${p.status === 'auth_recheck' && p.user_signed_in_utc && tag('Sign-in reported', 'sage')}</div>
          <div class="who small" title="${p.browser_owner_label || ownerFull(p.browser_owner)}">
            <div>${bOwn.short}${bOwn.note && h` <span class="muted">· ${bOwn.note}</span>`}</div>
            <div class="muted num">${p.checked_age_label}</div>
          </div>
          ${portalBullet(p.usage_last_hour, p.max_queries_per_hour, 'hr', p.aimd_scale, 'Past hour')}
          ${portalBullet(p.usage_last_24h, p.max_queries_per_day, 'day', 1.0, 'Past 24 hours')}
          ${s && h`<div class="session"><span class="dot" aria-hidden="true"></span><strong>Active session</strong><span class="num">${s.owner} · ${dur(s.age_minutes)} elapsed · lock expires in ${dur(s.expires_in_minutes)}</span></div>`}
          ${hm && h`<details class="heat-fold" data-key="hm-${p.origin}"><summary>${icon('chev')}7-day × 24h usage rhythm</summary>${renderHeatStrip(hm)}</details>`}
        </li>`;
      })}</ul>
    </div>
  </section>`;

  const g = obj(sys.sleep_guard), pw = obj(sys.power), dn = obj(sys.downtime_7d);
  const batt = num(pw.battery_pct);
  const leases = list(ag.active_leases);
  const recent = list(ag.recent_contributions).slice(0, 6);

  const rv2 = obj(st.rolling_v2);
  const rv2Panel = (() => {
    if (!rv2 || rv2.warming) {
      return h`<section data-key="ops-rolling-v2">
        <div class="sec-head"><h2>Harness v2 · Record-First Dockets &amp; Adaptive Governor</h2><span class="finding">Compiling interval ledger &amp; standing portal dockets…</span></div>
      </section>`;
    }
    if (rv2.error) {
      return h`<section data-key="ops-rolling-v2">
        <div class="sec-head"><h2>Harness v2 · Record-First Dockets</h2><span class="finding t-amber">${rv2.error}</span></div>
      </section>`;
    }
    const ds = obj(rv2.docket_summary);
    const qs = obj(rv2.queues);
    const q1 = obj(qs.acquire), q2 = obj(qs.extract), q3 = obj(qs.verify), q4 = obj(qs.commit);
    const c7 = obj(q1.concurrency_7d);
    const alerts = list(q1.idle_alerts);
    const evL = obj(q2.event_ledger);
    const gov = obj(rv2.capacity_governor);
    const govPortals = list(gov.portals);
    const govLocal = obj(gov.local_capacity);
    const archTop = list(rv2.top_archion_dockets).slice(0, 6);
    const p7 = obj(q4.progress_7d);
    const netBio = p7.closed_pct ?? p7.clement_closed_pct;
    return h`<section data-key="ops-rolling-v2">
      <div class="sec-head">
        <h2>Harness v2 · Record-First Dockets &amp; Adaptive Governor</h2>
        <span class="finding">${int(ds.total_dockets || 0)} dockets covering ${int(ds.total_online_leaves || 0)} open/proof leaves (${int(ds.multi_leaf_dockets || 0)} shared)</span>
      </div>
      <div class="panel" style="display:grid;gap:14px;">
        <div class="v2-kpis">
          <div class="v2-kpi">
            <div class="k-lbl">Ready-to-Close (0 loads)</div>
            <div class="k-val kpi-num ${(q3.ready_to_close_count || 0) > 0 ? 't-sage' : ''}">${int(q3.ready_to_close_count || 0)}</div>
            <div class="k-sub num">${int(q3.pending_claim_clusters || 0)} pending claim clusters</div>
          </div>
          <div class="v2-kpi">
            <div class="k-lbl">Event Ledger</div>
            <div class="k-val kpi-num">${evL.events !== undefined ? compact(evL.events) : '–'}</div>
            <div class="k-sub num">${evL.events !== undefined ? int(evL.scan_index ?? evL.scans ?? 0) + ' scans · ' : ''}${int(q2.public_domain_town_dockets || 0)} town-book dockets</div>
          </div>
          <div class="v2-kpi">
            <div class="k-lbl">7d Net &amp; Concurrency</div>
            <div class="k-val kpi-num">${p7.people_delta !== undefined ? delta(p7.people_delta) + ' ppl' : '–'}</div>
            <div class="k-sub num">${c7.pct_4_portal_concurrency ?? 0}% 4-portal · ${netBio != null ? netBio + '% bio' : ''}</div>
          </div>
          <div class="v2-kpi">
            <div class="k-lbl">Ceilings &amp; Local Host</div>
            <div class="k-val kpi-num">${int(q4.ceilings_full_read || 0)} <span class="small muted">/ ${int(q4.ceilings_legacy || 0)} leg</span></div>
            <div class="k-sub num">${govLocal.recommended_local_lanes ? `${int(govLocal.recommended_local_lanes)} local lanes (${int(govLocal.cpu_count || 0)}c/${govLocal.total_ram_gb || '?'}GB)` : 'full_read verified'}</div>
          </div>
        </div>

        ${govPortals.length > 0 && h`<div class="gov-strip">
          <span class="small muted">Adaptive Governor:</span>
          ${govPortals.map(gp => {
            const epCd = Object.entries(obj(gp.endpoints)).filter(([, v]) => v && v.cooling_down).map(([k]) => k);
            const cls = gp.status === 'ok' ? 'ok' : gp.status === 'rate_limited' ? 'warn' : '';
            return h`<span class="gov-chip ${cls}"><span class="dot ${gp.status === 'ok' ? '' : gp.status === 'rate_limited' ? 'amber' : 'off'}" aria-hidden="true"></span><strong>${gp.origin}</strong><span class="num muted">${gp.mode} ${gp.governor_scale}x${gp.ewma_ms ? ` · ${Math.round(gp.ewma_ms)}ms` : ''}${epCd.length ? ` · cd:${epCd.join(',')}` : ''}</span></span>`;
          })}
        </div>`}

        ${alerts.length > 0 && h`<div class="alert-box">
          <strong class="t-amber">Idle-Portal Watchdog (${alerts.length}):</strong>
          <ul>${alerts.map(a => h`<li><strong>${a.portal}</strong> idle ${dur(a.idle_minutes)} → ${a.action}</li>`)}</ul>
        </div>`}

        ${archTop.length > 0 && h`<div>
          <div class="small muted" style="margin-bottom:6px;">Top Archion Volume Dockets (ranked by questions / 100 loads)</div>
          <div class="scroll-x"><table class="docket-table">
            <thead><tr><th>Volume / Town</th><th>Leaves</th><th>Min Gen</th><th class="r">Q / 100L</th><th class="r">Unread Years</th></tr></thead>
            <tbody>${archTop.map(d => h`<tr>
              <td><code>${d.volume_or_town}</code></td>
              <td class="num"><strong>${int(d.leaf_count)}</strong> <span class="muted">(${int(d.bio_leaves)} bio / ${int(d.step_inlaw_leaves)} step)</span></td>
              <td class="num muted">G${int(d.min_gen)}</td>
              <td class="r num"><strong>${d.questions_per_100_loads}</strong></td>
              <td class="r num muted">${list(d.unread_years).slice(0, 2).map(iv => `${iv[0]}–${iv[1]}`).join(', ') || 'check'}</td>
            </tr>`)}</tbody>
          </table></div>
        </div>`}
      </div>
    </section>`;
  })();

  return h`
    ${safeSection('live fleet ops', () => renderLiveFleet(st.fleet, { showDaemons: true }))}
    ${safeSection('harness v2', () => rv2Panel)}
    <section data-key="ops-swim-sec">
      <div class="sec-head">
        <h2>Live ${state.swimHours}-hour operational pulse</h2>
        <div class="right">
          <span class="finding">Merged across browser portals and both blackboard logs</span>
          <div class="tags">${[1, 6, 12].map(hr => h`<button type="button" class="pill-btn ${state.swimHours === hr ? 'active' : ''}" aria-pressed="${state.swimHours === hr ? 'true' : 'false'}" data-swim-hours="${hr}">${hr}h</button>`)}</div>
        </div>
      </div>
      ${safeSection('swimlanes', () => renderSwimlanes(st, vz))}
    </section>
    <section class="split-2" data-key="ops-mid">
      ${safeSection('OCC queue', () => queuePanel)}
      ${safeSection('AI providers', () => provPanel)}
    </section>
    ${safeSection('commercial portals', () => portalsPanel)}
    <section class="split-2" data-key="ops-bottom">
      <div class="panel">
        <h3 class="panel-title">Active assignments &amp; recent contributions</h3>
        ${leases.length ? h`<ul>${leases.map(l => h`<li style="padding:7px 0;border-top:1px solid var(--line);display:flex;justify-content:space-between;gap:10px;font-size:13px;flex-wrap:wrap;">
          <div>${tag(cap(l.service), 'brass')} <strong>${l.person_id || l.archival_id || 'Unit'}</strong> <span class="quiet">${l.band || ''}</span></div>
          <span class="num muted">${l.age_minutes !== null ? dur(l.age_minutes) + ' old' : ''} · exp ${dur(l.expires_in_minutes)}</span>
        </li>`)}</ul>` : h`<p class="empty">No active blackboard leases right now.</p>`}
        ${recent.length > 0 && h`<div style="margin-top:14px;padding-top:10px;border-top:1px solid var(--line);">
          <div class="small muted" style="margin-bottom:6px;">Latest contribution folders</div>
          <div class="contrib-list">${recent.map(c => h`<span class="contrib-chip ${c.has_second_reading ? 'verified' : ''}" title="${c.run_id} (${c.updated_age_label})"><code>${c.run_id}</code><span class="num muted">${c.updated_age_label}</span></span>`)}</div>
        </div>`}
      </div>
      <div class="panel">
        <h3 class="panel-title">Host &amp; source health</h3>
        <dl class="sys-dl">
          <div><dt>Sleep guard</dt><dd>${g.active ? tag(`AWAKE · ${dur(g.remaining_minutes)} cap`, g.battery_risk ? 'amber' : 'sage') : tag('Off', r.active ? 'amber' : '')}<span class="small quiet">${g.battery_risk ? 'On battery — caffeinate requires AC power' : g.note || ''}</span></dd></div>
          <div><dt>Power</dt><dd>${pw.on_ac === true ? tag(`AC Power${batt !== null ? ' · ' + Math.round(batt) + '%' : ''}`, 'sage') : pw.on_ac === false ? tag(`BATTERY${batt !== null ? ' · ' + Math.round(batt) + '%' : ''}`, batt <= 25 || g.battery_risk ? 'amber' : '') : h`<span class="muted">Not reported</span>`}</dd></div>
          ${num(dn.total_minutes) > 0 && h`<div><dt>Downtime (7d)</dt><dd class="num">${dur(dn.total_minutes)} across ${plural(num(dn.total_events) || 0, 'event')}</dd></div>`}
          <div><dt>Source freshness</dt><dd><div class="tags">${list(sys.sources).map(x => tag(`${x.name} ${x.age_label}${x.cached ? ' · cached' : ''}`, x.ok === false ? 'amber' : 'line'))}</div></dd></div>
        </dl>
      </div>
    </section>
  `;
}

/* ---------- EXPLORE VIEW ---------- */
function svgSegments(items, xFn, yFn, valFn) {
  // Break polylines across null gaps instead of interpolating across missing data
  const segs = [];
  let cur = [];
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
  const runs = list(camp.runs);
  const hist = list(camp.progress_history);
  const lblA = camp.label_a || 'Line A', lblB = camp.label_b || 'Line B';
  const useArchive = state.campaignScope === 'archive' && hist.length >= 2;

  const W = 900, L = 58, R = 20;
  const plotW = W - L - R;

  if (useArchive) {
    const H = 266;
    const dates = hist.map(r => r.date);
    const tsList = hist.map((r, i) => { const d = toDate(r.date); return d ? d.getTime() : i * 86400000; });
    const tMin = Math.min(...tsList), tMax = Math.max(...tsList), tSpan = Math.max(1, tMax - tMin);
    const xOf = (r, i) => L + ((tsList[i] - tMin) / tSpan) * plotW;

    const pplVals = hist.map(r => num(r.people)).filter(x => x !== null);
    const pMinRaw = pplVals.length ? Math.min(...pplVals) : 0;
    const pMaxRaw = pplVals.length ? Math.max(...pplVals) : 100;
    const pPad = Math.max(10, Math.round((pMaxRaw - pMinRaw) * 0.12));
    const pLo = Math.max(0, pMinRaw - pPad), pHi = pMaxRaw + pPad;
    const p1T = 20, p1H = 92;
    const y1 = v => p1T + p1H - ((v - pLo) / Math.max(1, pHi - pLo)) * p1H;
    const pplSegs = svgSegments(hist, xOf, y1, r => num(r.people));

    const p2T = 144, p2H = 90;
    const y2 = v => p2T + p2H - (Math.max(0, Math.min(100, v)) / 100) * p2H;
    const drawSegs = (segs, color, width, dash) => segs.map(pts =>
      pts.length > 1 ? h`<polyline fill="none" stroke="${color}" stroke-width="${width}" ${dash ? h`stroke-dasharray="${dash}"` : ''} points="${pts.join(' ')}"/>` : h``
    );

    const xs = hist.map((r, i) => xOf(r, i));
    const hoverCols = hist.map((r, i) => {
      const left = i === 0 ? L : (xs[i - 1] + xs[i]) / 2;
      const right = i === hist.length - 1 ? W - R : (xs[i] + xs[i + 1]) / 2;
      const tip = `${r.date} · People ${int(r.people)} · ${lblA} ${pct(r.line_a_pct)} · ${lblB} ${pct(r.line_b_pct)} · Priority ${pct(r.priority_pct)}`;
      return h`<rect x="${left.toFixed(1)}" y="10" width="${Math.max(2, right - left).toFixed(1)}" height="${H - 28}" fill="transparent" class="camp-col" data-tip="${tip}"/>`;
    });
    const xTicks = [0, Math.floor(hist.length / 2), hist.length - 1].map(i => h`<text x="${xs[i].toFixed(1)}" y="${H - 4}" text-anchor="${i === 0 ? 'start' : i === hist.length - 1 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${dates[i]}</text>`);

    return h`<div class="panel chart-box" data-key="camp-archive">
      <div class="scroll-x"><svg class="chart-svg" style="min-width:600px;" viewBox="0 0 ${W} ${H}" role="group" aria-label="Full archive trajectory from ${dates[0]} to ${dates[dates.length - 1]}">
        <text x="${L}" y="13" font-size="11.5" fill="var(--ink-2)" font-weight="600">Total people in archive (${int(pplVals[0])} → ${int(pplVals[pplVals.length - 1])})</text>
        <line x1="${L}" y1="${p1T + p1H}" x2="${W - R}" y2="${p1T + p1H}" stroke="var(--line)"/>
        <text x="${L - 6}" y="${p1T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(pHi)}</text>
        <text x="${L - 6}" y="${p1T + p1H}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(pLo)}</text>
        ${drawSegs(pplSegs, 'var(--brass)', '2.2', '')}

        <text x="${L}" y="${p2T - 7}" font-size="11.5" fill="var(--ink-2)" font-weight="600">Online closure % (${lblA} sage · ${lblB} brass · Priority dotted teal)</text>
        <line x1="${L}" y1="${p2T + p2H}" x2="${W - R}" y2="${p2T + p2H}" stroke="var(--line)"/>
        <line x1="${L}" y1="${p2T}" x2="${W - R}" y2="${p2T}" stroke="var(--line)" stroke-dasharray="2 3"/>
        <text x="${L - 6}" y="${p2T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">100%</text>
        <text x="${L - 6}" y="${p2T + p2H}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">0%</text>
        ${drawSegs(svgSegments(hist, xOf, y2, r => num(r.line_a_pct)), 'var(--sage)', '2', '')}
        ${drawSegs(svgSegments(hist, xOf, y2, r => num(r.line_b_pct)), 'var(--brass)', '2', '')}
        ${drawSegs(svgSegments(hist, xOf, y2, r => num(r.priority_pct)), 'var(--teal)', '1.6', '4 3')}
        ${xTicks}${hoverCols}
      </svg></div>
      <div class="chart-readout">
        <span id="camp-readout" class="wrap-any">${state.pinnedCampTip || `Full archive arc (${dates[0]} → ${dates[dates.length - 1]}, ${hist.length} dated snapshots). Hover any date.`}</span>
      </div>
    </div>`;
  }

  if (runs.length < 2) return h`<div class="panel"><p class="empty">Need at least 2 archived runs to plot campaign trajectory.</p></div>`;

  const H = 362;
  // Time-scaled x-axis (falls back cleanly to index if timestamps collapse)
  const tsRuns = runs.map((r, i) => { const d = toDate(r.ts_utc); return d ? d.getTime() : i * 3600000; });
  const tMin = Math.min(...tsRuns), tMax = Math.max(...tsRuns), tSpan = tMax - tMin;
  const xs = runs.map((r, i) => tSpan > 0 ? (L + ((tsRuns[i] - tMin) / tSpan) * plotW) : (L + (i / Math.max(1, runs.length - 1)) * plotW));
  const xOf = (r, i) => xs[i];

  const ancVals = runs.map(r => num(r.direct_ancestors)).filter(x => x !== null);
  const aLo = ancVals.length ? Math.max(0, Math.min(...ancVals) - 20) : 0;
  const aHi = ancVals.length ? Math.max(...ancVals) + 15 : 100;
  const p1T = 20, p1H = 74;
  const y1 = v => p1T + p1H - ((v - aLo) / Math.max(1, aHi - aLo)) * p1H;

  const cMax = Math.max(50, ...runs.map(r => num(r.ceilings_total) || 0));
  const p2T = 118, p2H = 74;
  const y2 = v => p2T + p2H - (Math.max(0, v) / cMax) * p2H;
  const validCeilIdx = runs.map((r, i) => (num(r.ceilings_floor) !== null || num(r.ceilings_offline) !== null) ? i : -1).filter(i => i >= 0);
  const areaFromIdx = (topFn, botFn) => {
    if (validCeilIdx.length < 2) return '';
    const top = validCeilIdx.map(i => `${xs[i].toFixed(1)},${y2(topFn(runs[i])).toFixed(1)}`);
    const bot = validCeilIdx.map(i => `${xs[i].toFixed(1)},${y2(botFn(runs[i])).toFixed(1)}`).reverse();
    return 'M' + top.join('L') + 'L' + bot.join('L') + 'Z';
  };
  const floorArea = areaFromIdx(r => num(r.ceilings_floor) || 0, () => 0);
  const offArea = areaFromIdx(r => (num(r.ceilings_floor) || 0) + (num(r.ceilings_offline) || 0), r => num(r.ceilings_floor) || 0);

  const p3T = 216, p3H = 66;
  const y3 = v => p3T + p3H - (Math.max(0, Math.min(100, v)) / 100) * p3H;

  const p4T = 306, p4H = 26;
  const barW = Math.max(3, Math.min(8, plotW / Math.max(runs.length * 1.6, 12)));
  const runBars = runs.map((r, i) => {
    const cx = xs[i];
    const left = i === 0 ? L : Math.max(L, (xs[i - 1] + cx) / 2);
    const right = i === runs.length - 1 ? W - R : Math.min(W - R, (cx + xs[i + 1]) / 2);
    const g = String(r.grade || '');
    const fill = /^A|^B\+?/i.test(g) ? 'var(--sage)' : /^[CDF]/i.test(g) ? 'var(--amber)' : 'var(--ink-3)';
    const sel = (state.pinnedRun || state.defaultRun) === r.run_id;
    const tip = `${r.run_id} (${day(r.ts_utc)}) · Grade ${g || '–'} · Anc ${int(r.direct_ancestors)} (${delta(r.bio_delta)}) · Ceilings ${int(r.ceilings_total)} (${delta(r.ceilings_delta)}) · Originals ${int(r.evidence_files)} — click to open closeout`;
    return h`<g class="camp-run" data-run-id="${r.run_id}" data-tip="${tip}" style="cursor:pointer">
      <rect x="${left.toFixed(1)}" y="14" width="${Math.max(4, right - left).toFixed(1)}" height="${H - 32}" fill="transparent"/>
      <rect x="${Math.max(L, Math.min(W - R - barW, cx - barW / 2)).toFixed(1)}" y="${p4T}" width="${barW.toFixed(1)}" height="${p4H}" rx="2" fill="${fill}" opacity="${sel ? '1' : '0.74'}" stroke="${sel ? 'var(--brass)' : 'none'}" stroke-width="1.5"/>
    </g>`;
  });

  const drawSegs = (segs, color, width) => segs.map(pts =>
    pts.length > 1 ? h`<polyline fill="none" stroke="${color}" stroke-width="${width}" points="${pts.join(' ')}"/>` : h``
  );
  const xLbls = [0, Math.floor(runs.length / 2), runs.length - 1].map(i =>
    h`<text x="${xs[i].toFixed(1)}" y="${H - 4}" text-anchor="${i === 0 ? 'start' : i === runs.length - 1 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${day(runs[i].ts_utc)}</text>`
  );

  return h`<div class="panel chart-box" data-key="camp-runs">
    <div class="scroll-x"><svg class="chart-svg" style="min-width:600px;" viewBox="0 0 ${W} ${H}" role="group" aria-label="Synchronized campaign trajectory across ${runs.length} runs">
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
    <div class="chart-readout">
      <span id="camp-readout" class="wrap-any">${state.pinnedCampTip || `${runs.length} archived runs (${day(runs[0].ts_utc)} → ${day(runs[runs.length - 1].ts_utc)}). Hover to scrub; click any bar to inspect its closeout.`}</span>
    </div>
  </div>`;
}

function renderVelocityDots(vz) {
  const vel = obj(vz && vz.campaign && vz.campaign.velocity);
  const allPts = list(vel.points);
  if (!allPts.length) return h`<div class="panel"><p class="empty">No velocity samples recorded.</p></div>`;
  const cohorts = obj(vel.cohorts);
  const pts = state.velCohort === 'all' ? allPts : allPts.filter(p => p.cohort === state.velCohort);
  const coh = obj(cohorts[state.velCohort]);

  const header = h`<div class="runway-head" style="margin-bottom:8px;">
    <h3>Run velocity distribution (zeros included)</h3>
    <div class="tags">
      ${['all', 'frontier_v2', 'legacy'].map(c => h`<button type="button" class="pill-btn ${state.velCohort === c ? 'active' : ''}" aria-pressed="${state.velCohort === c ? 'true' : 'false'}" data-vel-cohort="${c}">${c === 'all' ? 'All (' + allPts.length + ')' : c === 'frontier_v2' ? 'frontier_v2 (' + (obj(cohorts.frontier_v2).count || 0) + ')' : 'Legacy (' + (obj(cohorts.legacy).count || 0) + ')'}</button>`)}
    </div>
  </div>`;

  if (!pts.length) {
    return h`<div class="panel" data-key="vel-dots">${header}<p class="empty">No velocity samples recorded in the "${state.velCohort}" cohort.</p></div>`;
  }

  const rates = pts.map(p => num(p.rate) || 0);
  const sorted = rates.slice().sort((a, b) => a - b);
  const p95 = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))] || 5;
  const maxAxis = Math.max(4, Math.ceil(Math.min(Math.max(...rates, 4), Math.max(8, p95 * 1.25))));

  const W = 860, H = 104, L = 42, R = 36;
  const plotW = W - L - R;
  const xOf = v => L + (Math.min(v, maxAxis) / maxAxis) * plotW;
  const iqrL = coh.iqr_low != null ? xOf(coh.iqr_low) : null;
  const iqrH = coh.iqr_high != null ? xOf(coh.iqr_high) : null;
  const medX = coh.median != null ? xOf(coh.median) : null;

  const buckets = {};
  const overflowBuckets = {};
  let clippedCount = 0;
  const dots = [];
  for (const p of pts) {
    const r = num(p.rate) || 0;
    const clipped = r > maxAxis;
    if (clipped) clippedCount++;
    const cx = xOf(r);
    const bx = Math.round(cx / 8);
    buckets[bx] = (buckets[bx] || 0) + 1;
    const rank = buckets[bx] - 1;
    if (rank >= 7) {
      overflowBuckets[bx] = { x: cx, total: buckets[bx] };
      continue;
    }
    const y = 56 - rank * 6.5;
    const fill = r === 0 ? 'var(--ink-3)' : p.cohort === 'frontier_v2' ? 'var(--brass)' : 'var(--teal)';
    dots.push(h`<circle cx="${cx.toFixed(1)}" cy="${y.toFixed(1)}" r="${clipped ? 4.6 : 3.6}" fill="${fill}" opacity="${r === 0 ? '0.68' : '0.9'}" stroke="${clipped ? 'var(--amber)' : 'none'}" stroke-width="1.5"><title>${p.run_id}: ${r.toFixed(2)} /hr (${p.cohort}${p.active_hours ? ', ' + p.active_hours + 'h active' : ''})</title></circle>`);
  }
  const stackBadges = Object.values(overflowBuckets).map(b =>
    h`<text x="${b.x.toFixed(1)}" y="11" text-anchor="middle" font-size="10" font-weight="600" fill="var(--ink-2)" class="num">×${b.total}</text>`
  );
  const ticks = [0, maxAxis * 0.25, maxAxis * 0.5, maxAxis * 0.75, maxAxis].map((v, i) =>
    h`<text x="${xOf(v).toFixed(1)}" y="${H - 4}" text-anchor="${i === 0 ? 'start' : i === 4 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${v.toFixed(v % 1 ? 1 : 0)}${i === 4 ? '+/hr' : ''}</text>`
  );

  return h`<div class="panel" data-key="vel-dots">
    ${header}
    <p class="small quiet" style="margin-bottom:8px;">Median <strong class="num">${coh.median != null ? coh.median.toFixed(2) : '–'}/hr</strong> · IQR <span class="num">${coh.iqr_low != null ? coh.iqr_low.toFixed(2) : '–'}–${coh.iqr_high != null ? coh.iqr_high.toFixed(2) : '–'}</span> · <strong class="num">${int(coh.zero_count)}</strong> zero-yield runs of <span class="num">${int(coh.count)}</span> total${clippedCount > 0 ? h` · <span class="t-amber num">${clippedCount} outlier${clippedCount === 1 ? '' : 's'} &gt;${maxAxis}/hr pinned right</span>` : ''}.</p>
    <div class="scroll-x"><svg class="chart-svg" style="min-width:520px;" viewBox="0 0 ${W} ${H}" role="img" aria-label="Velocity dot plot including zero-yield runs">
      <line x1="${L}" y1="74" x2="${W - R}" y2="74" stroke="var(--line)"/>
      <line x1="${L}" y1="16" x2="${L}" y2="80" stroke="var(--line-strong)" stroke-dasharray="2 2"/>
      ${iqrL !== null && iqrH !== null && h`<rect x="${iqrL.toFixed(1)}" y="66" width="${Math.max(2, iqrH - iqrL).toFixed(1)}" height="14" rx="3" fill="var(--brass-bg)" stroke="var(--brass)" stroke-width="1"/>`}
      ${medX !== null && h`<line x1="${medX.toFixed(1)}" y1="62" x2="${medX.toFixed(1)}" y2="84" stroke="var(--brass)" stroke-width="2.2"/>`}
      ${dots}${stackBadges}${ticks}
    </svg></div>
  </div>`;
}

function renderPedigreeFan(vz) {
  const lin = obj(vz && vz.lineage);
  const allBio = list(lin.bio_lines);
  const persps = list(lin.perspectives);
  const sideIds = persps.length ? persps.map(p => p.id) : [...new Set(allBio.map(l => l.side).filter(Boolean))];
  if (!state.fanSide || !sideIds.includes(state.fanSide)) {
    const withOpen = sideIds.find(sid => allBio.some(l => l.side === sid && l.open_leaves > 0));
    state.fanSide = withOpen || sideIds[0] || '';
  }
  const bio = allBio.filter(l => l.side === state.fanSide);
  const prio = list(lin.priority_lines);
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
  const n = Math.max(1, bio.length);
  const step = 180 / n;
  petals.push(h`<path d="${arcPath(0, 36, 180, 360)}" fill="var(--surface-2)" stroke="var(--line-strong)"/>`);
  petals.push(h`<text x="${cx}" y="${cy - 10}" text-anchor="middle" font-size="11.5" font-weight="600" fill="var(--ink)">${perspLabel(lin, state.fanSide)}</text>`);
  for (let i = 0; i < 2; i++) petals.push(h`<path d="${arcPath(38, 66, 180 + i * 90, 270 + i * 90)}" fill="var(--bg-2)" stroke="var(--line)"/>`);
  for (let i = 0; i < 4; i++) petals.push(h`<path d="${arcPath(68, 102, 180 + i * 45, 225 + i * 45)}" fill="var(--bg-2)" stroke="var(--line)"/>`);
  bio.forEach((ln, i) => {
    const a1 = 180 + i * step, a2 = a1 + step;
    const mid = (a1 + a2) / 2;
    const rad = (mid * Math.PI) / 180;
    const tx = cx + 138 * Math.cos(rad), ty = cy + 138 * Math.sin(rad);
    const fill = ln.open_leaves > 0 ? 'var(--petal-open)' : ln.needs_proof > 0 ? 'var(--petal-proof)' : 'var(--petal-closed)';
    const sel = state.selectedLine === ln.id;
    const dimmed = Boolean(state.selectedLine && !sel);
    const shortLbl = (ln.short_name || ln.id).split(' ').slice(-1)[0].slice(0, 10);
    petals.push(h`<g class="fan-petal" data-line-id="${ln.id}" tabindex="0" role="button" aria-pressed="${sel ? 'true' : 'false'}" aria-label="${ln.short_name}: ${ln.open_leaves} open, ${ln.ancestors} ancestors">
      <path d="${arcPath(105, 168, a1 + 0.6, a2 - 0.6)}" fill="${dimmed ? 'var(--surface-2)' : fill}" stroke="${sel ? 'var(--ink)' : 'var(--bg)'}" stroke-width="${sel ? '2' : '1.2'}"/>
      <text x="${tx.toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="600" fill="${dimmed ? 'var(--ink-2)' : 'var(--petal-ink)'}" transform="rotate(${(mid + 90).toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)})">${shortLbl}</text>
    </g>`);
  });

  return h`<div class="panel fan-wrap" data-key="pedigree-fan">
    <div class="runway-head" style="width:100%;margin-bottom:8px;">
      <h3>Pedigree selector (fixed biological slots)</h3>
      <div class="tags">
        ${sideIds.map(sid => h`<button type="button" class="pill-btn ${state.fanSide === sid ? 'active' : ''}" aria-pressed="${state.fanSide === sid ? 'true' : 'false'}" data-fan-side="${sid}">${perspLabel(lin, sid)}</button>`)}
      </div>
    </div>
    <svg class="chart-svg" style="max-width:380px;" viewBox="0 0 380 198" role="group" aria-label="4-generation biological pedigree fan selector">${petals}</svg>
    <p class="chart-cap" style="width:100%;">Select any petal to cross-filter the dashboard. Fixed pedigree slots prevent pedigree-collapse distortion; step-family &amp; in-law lines stay outside biological rings:</p>
    <div class="tags" style="width:100%;margin-top:8px;">
      ${prio.map(p => h`<button type="button" class="pill-btn ${state.selectedLine === p.id ? 'active' : ''}" aria-pressed="${state.selectedLine === p.id ? 'true' : 'false'}" data-line-id="${p.id}">${p.short_name} (${int(p.open_leaves)} open)</button>`)}
    </div>
  </div>`;
}

function renderDepthDotPlot(vz) {
  const lin = obj(vz && vz.lineage);
  const all = [...list(lin.bio_lines), ...list(lin.priority_lines)];
  const rows = all.slice().sort((a, b) => (a.earliest_year || 9999) - (b.earliest_year || 9999));
  const minY = 1450, maxY = 1930;
  const W = 520, L = 138, R = 64, rowH = 20, T = 20;
  const plotW = W - L - R;
  const H = T + rows.length * rowH + 10;
  const xOf = yr => L + ((Math.max(minY, Math.min(maxY, yr)) - minY) / (maxY - minY)) * plotW;

  const ticks = [1500, 1600, 1700, 1800, 1900].map(yr => h`<g>
    <line x1="${xOf(yr).toFixed(1)}" y1="${T - 4}" x2="${xOf(yr).toFixed(1)}" y2="${H - 6}" stroke="var(--line)" stroke-dasharray="2 3"/>
    <text x="${xOf(yr).toFixed(1)}" y="12" text-anchor="middle" font-size="10" fill="var(--ink-3)" class="num">${yr}</text>
  </g>`);

  const items = rows.map((ln, idx) => {
    const y = T + idx * rowH + 10;
    const sel = state.selectedLine === ln.id;
    const dim = state.selectedLine && !sel;
    const yr = num(ln.earliest_year);
    const fill = ln.kinship !== 'biological' ? 'var(--teal)' : ln.open_leaves > 0 ? 'var(--brass)' : 'var(--sage)';
    return h`<g data-line-id="${ln.id}" tabindex="0" role="button" aria-pressed="${sel ? 'true' : 'false'}" aria-label="${ln.short_name || ln.id}: earliest ${yr || 'undated'}, max G${ln.max_gen || 'unknown'}" style="cursor:pointer;opacity:${dim ? '0.45' : '1'}">
      <text x="2" y="${y + 3}" font-size="11" fill="${sel ? 'var(--brass)' : 'var(--ink-2)'}" font-weight="${sel ? '600' : '400'}">${(ln.short_name || ln.id).slice(0, 20)}</text>
      ${yr !== null
        ? h`<line x1="${xOf(yr).toFixed(1)}" y1="${y}" x2="${xOf(1920).toFixed(1)}" y2="${y}" stroke="${fill}" stroke-width="1.5" opacity="0.45"/><circle cx="${xOf(yr).toFixed(1)}" cy="${y}" r="3.8" fill="${fill}"/><text x="${(xOf(yr) - 6).toFixed(1)}" y="${y + 3}" text-anchor="end" font-size="9.5" fill="var(--ink-3)" class="num">${yr}</text>`
        : h`<text x="${L + 6}" y="${y + 3}" font-size="10" fill="var(--ink-3)" font-style="italic">undated</text>`}
      <text x="${W - 4}" y="${y + 3}" text-anchor="end" font-size="10" fill="var(--ink-3)" class="num">G${ln.max_gen || '–'}</text>
    </g>`;
  });

  return h`<div class="panel" data-key="depth-dots">
    <div class="runway-head" style="margin-bottom:6px;">
      <h3>Historical depth &amp; generation reach</h3>
      <span class="small muted">Earliest recorded year · Max generation</span>
    </div>
    <div class="scroll-x"><svg class="chart-svg" style="min-width:380px;" viewBox="0 0 ${W} ${H}" role="group" aria-label="Earliest recorded year and maximum generation per family line">${ticks}${items}</svg></div>
    <p class="chart-cap">Brass = open bio · Sage = closed bio · Teal = priority step/in-law. Undated lines stay explicitly labeled.</p>
  </div>`;
}

function renderGeography(vz) {
  const geo = obj(vz && vz.geography);
  const worlds = list(geo.worlds), places = list(geo.places);
  const W = 460, H = 220;
  const lonMin = -132, lonMax = 28, latMin = 12, latMax = 62;
  const px = lon => ((lon - lonMin) / (lonMax - lonMin)) * W;
  const py = lat => H - ((lat - latMin) / (latMax - latMin)) * H;

  const worldColor = {};
  for (const w of worlds) worldColor[w.id] = safeColor(w.color, 'var(--brass)');
  let plottedCount = 0;
  let unclassifiedCount = 0;
  const dots = [];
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
    <div class="sec-head">
      <h2>Geographic &amp; archival horizon</h2>
      <span class="finding">${worlds.length} configured archive worlds · ${plottedCount} of ${places.length} geocoded places plotted${croppedCount > 0 ? ` (${croppedCount} outside transatlantic crop)` : ''}</span>
    </div>
    <div class="split-2">
      <div class="panel">
        <div class="scroll-x"><table class="geo-table">
          <thead><tr><th>World</th><th>Ancestors</th><th>Open</th><th>Proof</th><th>Earliest</th><th>Places</th></tr></thead>
          <tbody>${worlds.map(w => h`<tr class="${state.selectedWorld === w.id ? 'selected' : ''}">
            <td><button type="button" class="world-btn" data-world-id="${w.id}" aria-pressed="${state.selectedWorld === w.id ? 'true' : 'false'}"><span class="world-dot" style="background:${safeColor(w.color, 'var(--brass)')}"></span>${w.short}</button></td>
            <td class="num">${int(w.ancestors)}</td>
            <td class="num ${w.open_leaves > 0 ? 't-brass' : 'muted'}">${int(w.open_leaves)}</td>
            <td class="num muted">${int(w.needs_proof)}</td>
            <td class="num muted">${w.earliest_year || '–'}</td>
            <td class="num muted">${int(w.places_count)}</td>
          </tr>`)}</tbody>
        </table></div>
        <p class="chart-cap">Select a world to highlight its historical parishes on the offline locator map.${unclassifiedCount > 0 ? ` ${int(unclassifiedCount)} geocoded places fall outside configured worlds.` : ''}</p>
      </div>
      <div class="panel">
        <div class="map-regions" aria-hidden="true"><span>North America</span><span>Caribbean</span><span>Europe &amp; Mediterranean</span></div>
        <svg class="chart-svg" viewBox="0 0 ${W} ${H}" style="background:var(--bg-2);border-radius:8px;border:1px solid var(--line);" role="img" aria-label="Offline archival locator map plotting ${plottedCount} of ${places.length} geocoded places">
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
  const finds = list(s && s.highlights_bullets).map(fromBullet);
  const walls = list(s && s.wall_bullets).map(fromBullet);
  const asks = list(s && s.needs_input_bullets).map(fromBullet);
  const storyRow = item => h`<li class="story">${item.lead && h`<p class="lead"><b>${item.lead}</b></p>`}<p>${inline(item.text)}</p></li>`;

  let body;
  if (s) {
    const m = obj(s.headline_metrics);
    const g = String(s.verdict_grade || '');
    const tone = /^A|^B\+?/i.test(g) ? 'sage' : /^[CDF]/i.test(g) ? 'amber' : '';
    const cells = [
      ['Combined', pct(m.combined_pct)], [m.label_a || 'Line A', pct(m.line_a_pct)], [m.label_b || 'Line B', pct(m.line_b_pct)],
      ['Bio ancestors', int(m.direct_bio_ancestors) + ' (' + delta(m.bio_delta) + ')'],
      ['Bio portraits', m.portraits_eligible != null ? `${int(m.portraits_covered)}/${int(m.portraits_eligible)}` : int(m.portraits_covered)],
      ['Ceilings', int(m.ceilings) + ' (' + delta(m.ceilings_delta) + ')'],
      ['Originals', int(m.evidence_files) + ' (' + delta(m.evidence_delta) + ')']
    ];
    body = h`<div class="verdict">
      <div class="grade ${tone}">${g || '–'}</div>
      <div>
        <strong>${s.verdict_label || 'Run closeout'}</strong>
        ${s.verdict_summary && h`<p class="small">${inline(s.verdict_summary)}</p>`}
        <p class="small muted num">${[s.waves != null && plural(s.waves, 'wave'), s.active_hours != null && dur(s.active_hours * 60) + ' active', s.stop_reason && 'stop: ' + s.stop_reason].filter(Boolean).join(' · ')}</p>
      </div>
    </div>
    <dl class="metrics-7">${cells.map(([k, v]) => h`<div class="metric"><dt>${k}</dt><dd class="kpi-num">${v}</dd></div>`)}</dl>
    <div class="editorial">
      <div><h3 class="panel-title">Standout highlights</h3>${finds.length ? h`<ul>${finds.map(storyRow)}</ul>` : h`<p class="empty">No highlights recorded.</p>`}</div>
      <div>
        ${asks.length > 0 && h`<div style="margin-bottom:16px;"><h3 class="panel-title t-red">Needs your input</h3><ul>${asks.map(storyRow)}</ul></div>`}
        <div style="margin-bottom:16px;"><h3 class="panel-title">Next best strike</h3><div class="strike">${s.next_best_strike ? inline(s.next_best_strike) : h`<span class="muted">None recorded.</span>`}</div></div>
        <div><h3 class="panel-title">Walls</h3>${walls.length ? h`<ul>${walls.map(storyRow)}</ul>` : h`<p class="empty">No new walls recorded.</p>`}</div>
      </div>
    </div>
    ${s.markdown && h`<details class="full" data-key="md-${sel}"><summary>${icon('chev')}Full closeout report (${sel})</summary><div class="md">${markdown(s.markdown)}</div></details>`}`;
  } else {
    body = h`<p class="empty">Selected run (${sel || 'none'}) does not have a finalized closeout summary yet.</p>`;
  }

  return h`<section data-key="explore-closeout">
    <div class="sec-head">
      <h2>Run closeout inspector</h2>
      <div class="right">
        <span class="small muted">Decoupled from live banner</span>
        ${runs.length > 0 && h`<select id="run-select" class="sel" aria-label="Select run">${runs.map(r =>
          h`<option value="${r.run_id}" data-key="${r.run_id}">${r.run_id}${r.grade ? ' · ' + r.grade : ''}${r.run_id === run.run_id && run.active ? ' · live' : ''}</option>`
        )}</select>`}
      </div>
    </div>
    <div class="panel">${body}</div>
  </section>`;
}

function renderExplore(st, vz) {
  const camp = obj(vz && vz.campaign);
  const runsCnt = list(camp.runs).length;
  const hist = list(camp.progress_history);
  const firstHist = hist.length && hist[0].date ? day(hist[0].date) + '+' : 'Archive';
  return h`
    <section data-key="explore-camp">
      <div class="sec-head">
        <h2>Campaign trajectory</h2>
        <div class="right">
          <button type="button" class="pill-btn ${state.campaignScope === 'runs' ? 'active' : ''}" aria-pressed="${state.campaignScope === 'runs' ? 'true' : 'false'}" data-camp-scope="runs">${runsCnt ? `${runsCnt} Run Closeouts` : 'Run Closeouts'}</button>
          <button type="button" class="pill-btn ${state.campaignScope === 'archive' ? 'active' : ''}" aria-pressed="${state.campaignScope === 'archive' ? 'true' : 'false'}" data-camp-scope="archive">Full Archive Arc (${firstHist})</button>
        </div>
      </div>
      ${safeSection('campaign charts', () => vz ? renderCampaignCharts(vz) : h`<div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div></div>`)}
    </section>
    <section data-key="explore-vel">${safeSection('velocity', () => vz ? renderVelocityDots(vz) : h`<div class="skel-card"><div class="skel-bar lg"></div></div>`)}</section>
    <section class="split-2" data-key="explore-fan-depth">
      ${safeSection('pedigree fan', () => vz ? renderPedigreeFan(vz) : h`<div class="skel-card"><div class="skel-bar lg"></div></div>`)}
      ${safeSection('depth dots', () => vz ? renderDepthDotPlot(vz) : h`<div class="skel-card"><div class="skel-bar lg"></div></div>`)}
    </section>
    ${safeSection('geography', () => vz ? renderGeography(vz) : h``)}
    ${safeSection('closeout inspector', () => renderCloseoutInspector(st))}
  `;
}

/* ---------- RUN RESULTS VIEW (/results) ---------- */
function renderResultsView(rd) {
  if (!rd) {
    return h`<div class="skel-card"><div class="skel-bar lg"></div><div class="skel-bar md"></div><div class="skel-bar sm"></div></div>`;
  }
  const hl = obj(rd.headline);
  const runKey = rd.run_id || 'latest';
  const avail = list(rd.available_runs);
  const highlights = list(rd.highlights);
  const groups = list(rd.new_people_groups);
  const upgradesAll = list(rd.proof_upgrades);
  const upgradesTotal = num(rd.proof_upgrades_total) ?? num(hl.proof_upgrades_count) ?? upgradesAll.length;
  const ceilings = list(rd.ceilings_advanced);
  const ceilingsTotal = num(rd.ceilings_advanced_total) ?? ceilings.length;
  const plines = list(rd.priority_lines);
  const deltas = list(rd.merged_deltas);

  const q = (state.deltaFilter || '').trim().toLowerCase();
  const filtDeltas = q ? deltas.filter(d => ((d.id || '') + ' ' + (d.reviewer || '') + ' ' + (d.integrated_date || '')).toLowerCase().includes(q)) : deltas;
  const shownDeltas = filtDeltas.slice(0, state.deltaLimit);

  const filtUpgrades = state.upgradeFilter === 'all'
    ? upgradesAll
    : upgradesAll.filter(u => String(u.status || '').toLowerCase() === state.upgradeFilter);
  const shownUpgrades = filtUpgrades.slice(0, state.upgradeLimit);

  const pctBefore = hl.combined_closed_pct_before, pctNow = hl.combined_closed_pct_now;
  const pctStr = (pctBefore != null && pctNow != null)
    ? `${pct(pctBefore)} → ${pct(pctNow)}`
    : pctNow != null ? pct(pctNow) : '–';

  // Archive-agnostic perspective split and priority-line labels
  const bioSplits = list(hl.bio_splits);
  const bioLines = plines.filter(x => x.kind === 'biological');
  const secLines = plines.filter(x => x.kind !== 'biological');
  const bioSplitText = bioSplits.length
    ? bioSplits.map(s => `${s.label} ${delta(s.added)}`).join(' · ')
    : bioLines.length
      ? bioLines.map(s => `${s.label} ${delta(s.ancestors_delta)}`).join(' · ')
      : 'Baseline → Now';
  const secSub = secLines.length
    ? secLines.map(x => x.label).slice(0, 5).join(' · ')
    : 'Secondary priority lines';
  const prioFinding = plines.length
    ? plines.map(x => x.label).join(' · ')
    : 'Configured biological & priority lines';

  const impactCards = [
    ['People added', delta(hl.people_added), `${int(hl.people_before)} → ${int(hl.people_now)} total`],
    ['Bio ancestors added', delta(hl.bio_ancestors_added), bioSplitText],
    ['Priority-line ancestors', delta(hl.priority_ancestors_added), secSub],
    ['Proof upgrades', int(upgradesTotal), 'Documented / verified / strongly supported'],
    ['New primary sources', delta(hl.sources_added), hl.sources_now != null ? `${int(hl.sources_now)} total sources` : 'From merged deltas'],
    ['Portraits added', delta(hl.portraits_added), hl.portraits_now != null ? `${int(hl.portraits_now)} in archive` : 'Archive total'],
    ['Deltas merged', int(hl.deltas_merged), 'Since baseline date'],
    ['Online closure', pctStr, 'Combined primary lines'],
  ];

  const verdict = obj(rd.verdict);
  const liveRunId = obj(state.status && state.status.run).run_id;
  const isHistoricalDiff = Boolean(liveRunId && rd.run_id && rd.run_id !== liveRunId);
  const anyGroupClosed = groups.some((g, idx) => {
    const dk = `pgrp-${runKey}-${g.label}`;
    return Object.prototype.hasOwnProperty.call(state.detailsOpen, dk) ? !state.detailsOpen[dk] : idx >= 1;
  });

  const header = h`<section data-key="results-head">
    <div class="sec-head">
      <div>
        <h2 style="font-size:25px;">Run Results</h2>
        <p class="small quiet">${rd.run_id || 'Latest run'}${rd.started_utc ? ' · baseline ' + when(rd.started_utc) : ''}${rd.phase ? ' · ' + cap(rd.phase) : ''}${verdict.grade ? ' · Grade ' + verdict.grade : ''}</p>
      </div>
      <div class="right">
        ${avail.length > 0 && h`<select id="results-run-select" class="sel" aria-label="Select run results">${avail.map(r =>
          h`<option value="${r}" ${r === rd.run_id ? 'selected' : ''}>${r}</option>`
        )}</select>`}
        <a class="btn" href="/" data-nav-live="1">← Back to Live Ops</a>
      </div>
    </div>
    ${isHistoricalDiff && h`<div class="feed-note" style="margin-bottom:12px;">Showing baseline-to-current archive delta anchored at <strong>${rd.run_id}</strong> (archive totals reflect live tree state, not a frozen historical snapshot).</div>`}
    <div class="impact-grid">${impactCards.map(([lbl, val, sub]) => h`<div class="impact-card">
      <span class="lbl">${lbl}</span>
      <span class="val kpi-num">${val}</span>
      <span class="sub">${sub}</span>
    </div>`)}</div>
  </section>`;

  const highlightsSec = h`<section data-key="results-highlights">
    <div class="sec-head">
      <h2>Breakthroughs &amp; story highlights</h2>
      <span class="finding">${plural(highlights.length, 'recorded highlight')}</span>
    </div>
    ${highlights.length ? h`<div class="story-cards">${highlights.map(n => h`<article class="story-card" data-key="rnote-${n.id}">
      ${discGlyph(n.kind, n.impact)}
      <div>
        <div class="meta">${tag(cap(n.kind || 'find'), n.kind === 'breakthrough' ? 'brass' : n.kind === 'wall' ? '' : 'sage')}${n.line && h`<strong>${n.line}</strong>`}${n.anchor && h`<span>${n.anchor}</span>`}</div>
        <p>${inline(cleanNoteText(n.text, n.line))}</p>
      </div>
      <span class="small muted num">${when(n.ts_utc)}</span>
    </article>`)}</div>` : h`<div class="panel"><p class="empty">No run-note highlights recorded for this run yet.</p></div>`}
  </section>`;

  const newPeopleSec = h`<section data-key="results-people">
    <div class="sec-head">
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
    </details>`) : h`<div class="panel"><p class="empty">No new people added since the baseline snapshot.</p></div>`}
  </section>`;

  const relArrow = t => /spouse|partner|marriage/i.test(String(t || '')) ? ' ↔ ' : ' → ';
  const proofSec = h`<section data-key="results-proof">
    <div class="sec-head">
      <h2>Proof upgrades &amp; mystery bridges</h2>
      <div class="right">
        <span class="finding">${int(upgradesTotal)} total${upgradesAll.length < upgradesTotal ? ` (latest ${upgradesAll.length} returned)` : ''} · ${int(ceilingsTotal)} ceiling/hypothesis updates</span>
        ${upgradesAll.length > 0 && h`<div class="tags">
          ${['all', 'documented', 'verified', 'strongly_supported'].map(f => h`<button type="button" class="pill-btn ${state.upgradeFilter === f ? 'active' : ''}" aria-pressed="${state.upgradeFilter === f ? 'true' : 'false'}" data-upgrade-filter="${f}">${f === 'all' ? 'All' : cap(f.replace(/_/g, ' '))}</button>`)}
        </div>`}
      </div>
    </div>
    <div class="panel">
      ${shownUpgrades.length ? h`<div class="scroll-x"><table class="res-table">
        <thead><tr><th>Status</th><th>Relationship</th><th>Type</th><th>Sources</th><th>Note</th></tr></thead>
        <tbody>${shownUpgrades.map(u => {
          const stStr = String(u.status || 'updated');
          return h`<tr>
            <td>${tag(stStr.replace(/_/g, ' '), stStr === 'documented' || stStr === 'verified' ? 'sage' : 'brass')}</td>
            <td><strong>${u.parent_name || u.parent || '?'}</strong>${u.child_name || u.child ? h`${relArrow(u.type)}${u.child_name || u.child}` : ''}${u.contribution_id && h`<div class="small muted num">${u.contribution_id}</div>`}</td>
            <td class="small muted">${u.type || u.action || '–'}</td>
            <td class="num small">${int(u.sources_count)}</td>
            <td class="small quiet note-cell">${u.note || '–'}</td>
          </tr>`;
        })}</tbody>
      </table></div>
      ${filtUpgrades.length > shownUpgrades.length && h`<div class="pager-bar">
        <span>Showing ${shownUpgrades.length} of ${filtUpgrades.length} matching returned upgrades${upgradesAll.length < upgradesTotal ? ` (${upgradesTotal} total in deltas)` : ''}</span>
        <div class="row-actions">
          <button type="button" class="btn" data-more-upgrades="${UPGRADE_PAGE}">Show ${Math.min(UPGRADE_PAGE, filtUpgrades.length - shownUpgrades.length)} more</button>
          <button type="button" class="btn" data-more-upgrades="all">Show all ${filtUpgrades.length} returned</button>
        </div>
      </div>`}` : h`<p class="empty">No matching proof upgrades found in the returned deltas.</p>`}
      ${ceilings.length > 0 && h`<div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--line);">
        <h3 class="panel-title">Ceilings &amp; hypotheses advanced${ceilings.length < ceilingsTotal ? ` (${ceilings.length} of ${ceilingsTotal} returned)` : ''}</h3>
        <div class="tags">${ceilings.map(c => tag(`${c.label}${c.state ? ' · ' + c.state : ''}`, 'line'))}</div>
      </div>`}
    </div>
  </section>`;

  const prioSec = h`<section data-key="results-priority">
    <div class="sec-head">
      <h2>Priority line progress</h2>
      <span class="finding">${prioFinding}</span>
    </div>
    <div class="panel scroll-x">
      ${plines.length ? h`<table class="res-table">
        <thead><tr><th>Line</th><th>Kind</th><th>Online closure</th><th>Δ pp</th><th>Ancestors</th><th>Open</th><th>Proof</th></tr></thead>
        <tbody>${plines.map(ln => h`<tr>
          <td><strong>${ln.label}</strong></td>
          <td>${tag(ln.kind === 'biological' ? 'Biological' : 'Priority', ln.kind === 'biological' ? 'sage' : 'line')}</td>
          <td class="num">${pct(ln.closed_pct_now)}</td>
          <td class="num ${num(ln.delta_pp) > 0 ? 't-sage' : 'muted'}">${ln.delta_pp != null ? (ln.delta_pp > 0 ? '+' : '') + Number(ln.delta_pp).toFixed(1) : '–'}</td>
          <td class="num">${int(ln.ancestors_now)}${ln.ancestors_delta ? h` <span class="small t-sage">(${delta(ln.ancestors_delta)})</span>` : ''}</td>
          <td class="num">${ln.open_leaves != null ? int(ln.open_leaves) : '–'}</td>
          <td class="num">${ln.needs_proof != null ? int(ln.needs_proof) : '–'}</td>
        </tr>`)}</tbody>
      </table>` : h`<p class="empty">No priority-line snapshot available.</p>`}
    </div>
  </section>`;

  const ledgerSec = h`<section data-key="results-deltas">
    <div class="sec-head">
      <h2>Merged deltas ledger</h2>
      <div class="right">
        <input id="delta-search" class="search-in" type="search" autocomplete="off" spellcheck="false" placeholder="Filter returned deltas by ID or reviewer…" value="${state.deltaFilter || ''}" aria-label="Filter merged deltas">
        <span class="small muted num">${filtDeltas.length} / ${deltas.length} returned</span>
      </div>
    </div>
    <div class="panel">
      ${shownDeltas.length ? h`<div class="scroll-x"><table class="res-table">
        <thead><tr><th>Contribution</th><th>Date</th><th>Reviewer</th><th>People</th><th>Sources</th><th>Coverage</th></tr></thead>
        <tbody>${shownDeltas.map(d => h`<tr>
          <td class="num" style="font-size:12.5px;"><code>${d.id}</code></td>
          <td class="num small muted">${d.integrated_date || '–'}</td>
          <td class="small">${d.reviewer || h`<span class="muted">—</span>`}</td>
          <td class="num">${d.added_people_count ? h`<strong class="t-sage">+${int(d.added_people_count)}</strong>` : h`<span class="muted">0</span>`}</td>
          <td class="num">${d.added_sources_count ? h`+${int(d.added_sources_count)}` : h`<span class="muted">0</span>`}</td>
          <td class="num">${d.added_coverage_count ? h`+${int(d.added_coverage_count)}` : h`<span class="muted">0</span>`}</td>
        </tr>`)}</tbody>
      </table></div>
      ${filtDeltas.length > shownDeltas.length && h`<div class="pager-bar">
        <span>Showing ${shownDeltas.length} of ${filtDeltas.length} matching returned deltas</span>
        <div class="row-actions">
          <button type="button" class="btn" data-more-deltas="${DELTA_PAGE}">Show ${Math.min(DELTA_PAGE, filtDeltas.length - shownDeltas.length)} more</button>
          <button type="button" class="btn" data-more-deltas="all">Show all ${filtDeltas.length} returned</button>
        </div>
      </div>`}` : h`<p class="empty">No merged deltas match your filter.</p>`}
    </div>
  </section>`;

  return h`${header}${highlightsSec}${newPeopleSec}${proofSec}${prioSec}${ledgerSec}`;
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
    if (state.mode === 'results') {
      if (state.resultsData && state.resultsData.archive_title) $('archive').textContent = state.resultsData.archive_title;
      paint('filter-bar', h``);
      paint('banner', state.status ? viewBanner(obj(state.status.banner)) : h``);
      paint('results-callout', h``);
      paint('view-results', safeSection('run results', () => renderResultsView(state.resultsData)));
      syncTitleAndAnnounce();
      return;
    }
    if (!state.status) return;
    const st = state.status, vz = state.viz;
    if (st.archive_title) $('archive').textContent = st.archive_title;
    paint('filter-bar', viewFilterBar());
    paint('banner', viewBanner(obj(st.banner)));
    paint('results-callout', viewResultsCallout(st));
    if (state.view === 'today') paint('view-today', renderToday(st, vz));
    else if (state.view === 'ops') paint('view-ops', renderOperations(st, vz));
    else if (state.view === 'explore') paint('view-explore', renderExplore(st, vz));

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
  const text = age === null
    ? (hasErr ? 'Not connected' : 'Connecting…')
    : (state.paused ? 'Paused · ' : 'Updated ') + label;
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
  if (f.ctl) {
    if (!force) return;
    f.ctl.abort();
  }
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
  if (f.ctl) {
    if (!force) return;
    f.ctl.abort();
  }
  const seq = ++f.seq;
  const ctl = new AbortController();
  f.ctl = ctl;
  const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const pinned = state.pinnedRun;
    const url = '/api/status' + (pinned ? '?run=' + encodeURIComponent(pinned) : '');
    const res = await fetch(url, { cache: 'no-store', signal: ctl.signal, headers: { Accept: 'application/json' } });
    if (res.status === 404 && pinned) {
      // Recover cleanly if a pinned historical run vanished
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
    // Clear saving ackState once fresh status confirms portal state updated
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
  const lineId = el.getAttribute('data-line-id');
  if (lineId) { toggleLine(lineId); return; }
  const runId = el.getAttribute('data-run-id');
  if (runId) {
    state.pinnedRun = runId === state.defaultRun ? null : runId;
    load(true);
    return;
  }
  const worldId = el.getAttribute('data-world-id');
  if (worldId) {
    state.selectedWorld = state.selectedWorld === worldId ? null : worldId;
    renderAll();
  }
}

/* ---------- Delegated Event Listeners ---------- */
// Preserve native Cmd/Ctrl/Shift/middle-click on real links
function isModifiedClick(e) {
  return e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0;
}
$('mode-live').addEventListener('click', e => { if (!isModifiedClick(e)) { e.preventDefault(); setMode('live', true, true); } });
$('mode-results').addEventListener('click', e => { if (!isModifiedClick(e)) { e.preventDefault(); setMode('results', true, true); } });
$('offline-retry').addEventListener('click', () => {
  load(true);
  if (state.mode === 'results') loadResults(true);
  else fetchVizIfNeeded(null, true);
});
$('feed-notice').addEventListener('click', e => {
  if (e.target.closest('[data-dismiss-notice]')) {
    state.notice = '';
    state.feeds.viz.error = '';
    state.feeds.results.error = '';
    renderAll();
    tick();
  }
});
$('banner').addEventListener('click', async e => {
  const btn = e.target.closest('[data-ack-signin]');
  if (!btn) return;
  const orig = btn.getAttribute('data-ack-signin');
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
      state.notice = `Sign-in recorded for ${orig}, waiting for next status refresh.`;
      renderAll();
    }
  } catch (err) {
    state.ackState[orig] = 'error';
    renderAll();
    console.error('ack-signin', err);
  }
});
$('results-callout').addEventListener('click', e => {
  if (e.target.closest('[data-nav-results]') && !isModifiedClick(e)) {
    e.preventDefault();
    setMode('results', true, true);
  }
});
window.addEventListener('popstate', () => {
  parseHash();
  parseResultsQuery();
  setMode(location.pathname.replace(/\/+$/, '') === '/results' ? 'results' : 'live', false, false);
});
window.addEventListener('hashchange', () => {
  if (state.mode === 'live') {
    parseHash();
    syncNavAria();
    renderAll();
  }
});

// Track user disclosure toggles so polls & filters never override them
document.addEventListener('toggle', e => {
  const el = e.target;
  if (el && el.nodeName === 'DETAILS') {
    const k = el.getAttribute('data-key');
    if (k) state.detailsOpen[k] = el.open;
  }
}, true);

// WAI-ARIA Tablist clicks + Arrow/Home/End navigation
const tabOrder = ['today', 'ops', 'explore'];
$('live-tabs').addEventListener('click', e => {
  const btn = e.target.closest('[data-view]');
  if (btn) setView(btn.getAttribute('data-view'));
});
$('live-tabs').addEventListener('keydown', e => {
  const btn = e.target.closest('[data-view]');
  if (!btn) return;
  const idx = tabOrder.indexOf(btn.getAttribute('data-view'));
  if (idx < 0) return;
  let next = -1;
  if (e.key === 'ArrowRight') next = (idx + 1) % tabOrder.length;
  else if (e.key === 'ArrowLeft') next = (idx - 1 + tabOrder.length) % tabOrder.length;
  else if (e.key === 'Home') next = 0;
  else if (e.key === 'End') next = tabOrder.length - 1;
  if (next >= 0) {
    e.preventDefault();
    setView(tabOrder[next]);
    $('tab-' + tabOrder[next]).focus();
  }
});

$('refresh').addEventListener('click', () => {
  state.vizVersion = null;
  load(true);
  fetchVizIfNeeded(null, true);
  if (state.mode === 'results') loadResults(true);
});
$('pause').addEventListener('click', () => {
  state.paused = !state.paused;
  drawPause();
  tick();
  if (!state.paused) {
    load(true);
    if (state.mode === 'results') loadResults(true);
  }
});
$('theme-btn').addEventListener('click', () => {
  state.theme = state.theme === 'auto' ? 'dark' : state.theme === 'dark' ? 'light' : 'auto';
  writePref('ops_theme', state.theme);
  applyTheme();
});
$('filter-bar').addEventListener('click', e => {
  if (e.target.closest('#clear-line-filter')) { state.selectedLine = null; writeHash(); renderAll(); }
});

$('main').addEventListener('click', e => {
  if (e.target.closest('[data-clear-filter]')) { state.selectedLine = null; writeHash(); renderAll(); return; }
  if (e.target.closest('[data-clear-swim]')) { state.pinnedSwimTip = ''; renderAll(); return; }
  const swimMark = e.target.closest('.swim-mark');
  if (swimMark) {
    state.pinnedSwimTip = swimMark.getAttribute('data-tip') || '';
    if ($('swim-readout')) $('swim-readout').textContent = state.pinnedSwimTip;
    renderAll();
    return;
  }
  const jump = e.target.closest('[data-jump]');
  if (jump) {
    setView(jump.getAttribute('data-jump'), { targetKey: jump.getAttribute('data-jump-target') || '' });
    return;
  }
  if (e.target.closest('[data-nav-live]') && !isModifiedClick(e)) {
    e.preventDefault();
    setMode('live', true, true);
    return;
  }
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
    for (const g of list(state.resultsData.new_people_groups)) {
      state.detailsOpen[`pgrp-${rk}-${g.label}`] = expand;
    }
    renderAll();
    return;
  }
  const upFilt = e.target.closest('[data-upgrade-filter]');
  if (upFilt) {
    state.upgradeFilter = upFilt.getAttribute('data-upgrade-filter') || 'all';
    state.upgradeLimit = UPGRADE_PAGE;
    renderAll();
    return;
  }
  const moreUp = e.target.closest('[data-more-upgrades]');
  if (moreUp) {
    const val = moreUp.getAttribute('data-more-upgrades');
    state.upgradeLimit = val === 'all' ? 10000 : state.upgradeLimit + UPGRADE_PAGE;
    renderAll();
    return;
  }
  const moreDel = e.target.closest('[data-more-deltas]');
  if (moreDel) {
    const val = moreDel.getAttribute('data-more-deltas');
    state.deltaLimit = val === 'all' ? 10000 : state.deltaLimit + DELTA_PAGE;
    renderAll();
    return;
  }

  const worldBtn = e.target.closest('[data-world-id]');
  if (worldBtn) { activateElement(worldBtn); return; }
  const runBar = e.target.closest('[data-run-id]');
  if (runBar) {
    state.pinnedCampTip = runBar.getAttribute('data-tip') || '';
    activateElement(runBar);
    return;
  }
  const lineEl = e.target.closest('[data-line-id]');
  if (lineEl) activateElement(lineEl);
});

$('main').addEventListener('change', e => {
  if (e.target.id === 'run-select') {
    state.pinnedRun = e.target.value === state.defaultRun ? null : e.target.value;
    load(true);
  } else if (e.target.id === 'results-run-select') {
    state.resultsRun = e.target.value || null;
    state.deltaLimit = DELTA_PAGE;
    state.upgradeLimit = UPGRADE_PAGE;
    writeResultsQuery();
    loadResults(true);
  }
});
$('main').addEventListener('input', e => {
  if (e.target.id === 'delta-search') {
    state.deltaFilter = e.target.value;
    state.deltaLimit = DELTA_PAGE;
    writeResultsQuery();
    renderAll();
  }
});
$('main').addEventListener('mouseover', e => {
  const sm = e.target.closest('.swim-mark');
  if (sm && !state.pinnedSwimTip && $('swim-readout')) {
    $('swim-readout').textContent = sm.getAttribute('data-tip') || '';
    return;
  }
  const cm = e.target.closest('.camp-col, .camp-run');
  if (cm && $('camp-readout')) {
    const tip = cm.getAttribute('data-tip') || '';
    state.pinnedCampTip = tip;
    $('camp-readout').textContent = tip;
  }
});
$('main').addEventListener('keydown', e => {
  if (e.key === 'Enter' || e.key === ' ') {
    const el = e.target.closest('[data-line-id], [data-run-id], [data-world-id]');
    if (el && el.nodeName !== 'BUTTON' && el.nodeName !== 'A') {
      e.preventDefault();
      activateElement(el);
    }
  }
});
document.addEventListener('keydown', e => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const tagName = (document.activeElement && document.activeElement.tagName) || '';
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tagName)) return;
  if (e.key === '1') setView('today');
  else if (e.key === '2') setView('ops');
  else if (e.key === '3') setView('explore');
  else if (e.key === '4') setMode('results', true, true);
  else if (e.key === 'Escape' && state.selectedLine) { state.selectedLine = null; writeHash(); renderAll(); }
  else if (e.key === 'r' || e.key === 'R') {
    state.vizVersion = null;
    load(true);
    fetchVizIfNeeded(null, true);
    if (state.mode === 'results') loadResults(true);
  }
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
// Start status + viz concurrently without blocking fast status paint behind slow viz
load(false);
if (state.mode === 'live') fetchVizIfNeeded(null, false);
else loadResults(false);

setInterval(() => {
  if (state.paused) return;
  if (document.hidden) {
    // Low-frequency background poll so "Needs you (N)" still alerts the browser tab title
    if (Date.now() - lastBgPoll >= BG_POLL_MS) {
      lastBgPoll = Date.now();
      load(false);
    }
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
