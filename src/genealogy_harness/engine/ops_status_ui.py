"""Self-contained visual Research Ops status page template.

Served purely in memory by `ops_status.py` on 127.0.0.1 (strictly outside `site/`).
Zero external CDN dependencies: renders inline SVG + semantic HTML across three views
(`Today`, `Operations`, `Explore`) with live `/api/status` polling and version-gated `/api/viz`.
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
  --ink-2: #555047;
  --ink-3: #767064;
  --line: #DCD5C7;
  --line-strong: #9B9384;
  --track: #E5DFD2;
  --brass: #956528;
  --brass-bright: #B37C35;
  --brass-bg: rgba(149, 101, 40, .11);
  --sage: #2D5E40;
  --sage-bg: #E1ECE3;
  --teal: #23615A;
  --teal-bg: #DFEEEC;
  --amber: #875408;
  --amber-bg: #F6E9CB;
  --red: #992B1D;
  --red-bg: #F7DFDA;
  --red-solid: #992B1D;
  --on-red: #FFFDF8;
  --adoptive: #1B6878;
  --violet: #5D4887;
  --bar-settled: #3D3932;
  --bar-exhausted: #8A8275;
  --bar-proof: #C98A2C;
  --bar-open: #E5DFD2;
  --bar-open-stroke: #B8B0A0;
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif;
  --serif: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif;
  --mono: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace;
  --ease-out: cubic-bezier(.23, 1, .32, 1);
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
    --ink-3: #928b7f;
    --line: #2d343a;
    --line-strong: #465057;
    --track: #272d32;
    --brass: #d6b277;
    --brass-bright: #ecd3a5;
    --brass-bg: rgba(214, 178, 119, .14);
    --sage: #9fd0a8;
    --sage-bg: #1a2a20;
    --teal: #8ec8be;
    --teal-bg: #182a29;
    --amber: #e6c27a;
    --amber-bg: #2e2514;
    --red: #eb877f;
    --red-bg: #361d1c;
    --red-solid: #eb877f;
    --on-red: #1f0e0d;
    --adoptive: #6dc7d6;
    --violet: #c9b8ec;
    --bar-settled: #958e82;
    --bar-exhausted: #625d54;
    --bar-proof: #d9a854;
    --bar-open: #242a2f;
    --bar-open-stroke: #465057;
  }
}
:root[data-theme="dark"] {
  --bg: #0f1214;
  --bg-2: #15191c;
  --surface: #1b2024;
  --surface-2: #23292e;
  --ink: #ede7db;
  --ink-2: #c2bbae;
  --ink-3: #928b7f;
  --line: #2d343a;
  --line-strong: #465057;
  --track: #272d32;
  --brass: #d6b277;
  --brass-bright: #ecd3a5;
  --brass-bg: rgba(214, 178, 119, .14);
  --sage: #9fd0a8;
  --sage-bg: #1a2a20;
  --teal: #8ec8be;
  --teal-bg: #182a29;
  --amber: #e6c27a;
  --amber-bg: #2e2514;
  --red: #eb877f;
  --red-bg: #361d1c;
  --red-solid: #eb877f;
  --on-red: #1f0e0d;
  --adoptive: #6dc7d6;
  --violet: #c9b8ec;
  --bar-settled: #958e82;
  --bar-exhausted: #625d54;
  --bar-proof: #d9a854;
  --bar-open: #242a2f;
  --bar-open-stroke: #465057;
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
.sr {
  position: absolute; width: 1px; height: 1px; overflow: hidden;
  clip-path: inset(50%); white-space: nowrap;
}
.num { font-family: var(--mono); font-variant-numeric: tabular-nums; letter-spacing: -.015em; }
.quiet { color: var(--ink-2); }
.muted { color: var(--ink-3); }
.small { font-size: 12.5px; }
.wrap-any { overflow-wrap: anywhere; }
.t-sage { color: var(--sage); }
.t-amber { color: var(--amber); }
.t-red { color: var(--red); }
.t-brass { color: var(--brass); }
.t-adoptive { color: var(--adoptive); }

.page {
  max-width: 1280px;
  margin: 0 auto;
  padding: 20px max(24px, env(safe-area-inset-right)) 64px max(24px, env(safe-area-inset-left));
}

/* Masthead & Navigation */
.mast {
  display: flex; align-items: center; justify-content: space-between;
  gap: 14px 20px; flex-wrap: wrap;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}
.brand { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
.brand h1 { font: 600 28px/1.1 var(--serif); letter-spacing: -.018em; }
.brand p { font-size: 13.5px; color: var(--ink-3); }
.tabs {
  display: inline-flex; align-items: center; gap: 2px;
  background: var(--bg-2); border: 1px solid var(--line); border-radius: 10px; padding: 3px;
}
.tab {
  display: inline-flex; align-items: center; gap: 7px;
  min-height: 34px; padding: 0 13px; border-radius: 7px;
  border: 0; background: transparent; color: var(--ink-2);
  font: 500 13.5px/1 var(--sans); cursor: pointer;
  transition: background-color 140ms var(--ease-out), color 140ms var(--ease-out), transform 120ms var(--ease-out);
}
.tab kbd {
  font: 500 11px/1 var(--mono); color: var(--ink-3);
  padding: 2px 4px; border-radius: 4px; border: 1px solid var(--line);
}
.tab[aria-selected="true"] {
  background: var(--surface); color: var(--ink);
  box-shadow: 0 1px 2px rgba(0, 0, 0, .14);
}
.tab[aria-selected="true"] kbd { border-color: var(--brass); color: var(--brass); }
.tab:active { transform: scale(.97); }
@media (hover: hover) { .tab:hover:not([aria-selected="true"]) { color: var(--ink); } }

.controls { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.fresh {
  display: inline-flex; align-items: center; gap: 7px;
  min-width: 136px; font-size: 12.5px; color: var(--ink-2);
}
.dot { width: 7px; height: 7px; border-radius: 50%; background: var(--sage); flex: none; }
.dot.amber { background: var(--amber); }
.dot.off { background: transparent; box-shadow: inset 0 0 0 1.5px var(--ink-3); }
button.btn, select.sel {
  font: 500 13px/1 var(--sans); color: var(--ink);
  background: var(--surface); border: 1px solid var(--line); border-radius: 8px;
  min-height: 36px; cursor: pointer;
  touch-action: manipulation; -webkit-tap-highlight-color: transparent;
}
button.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  padding: 0 11px;
  transition: border-color 130ms var(--ease-out), transform 120ms var(--ease-out), background-color 130ms var(--ease-out);
}
button.btn:active { transform: scale(.97); }
@media (hover: hover) { button.btn:hover, select.sel:hover { border-color: var(--line-strong); } }
select.sel { padding: 0 10px; max-width: min(320px, 65vw); }
button.pill-btn {
  display: inline-flex; align-items: center; gap: 6px;
  min-height: 28px; padding: 0 10px; border-radius: 999px;
  border: 1px solid var(--line); background: var(--surface); color: var(--ink-2);
  font: 500 12.5px/1 var(--sans); cursor: pointer;
  transition: border-color 130ms var(--ease-out), color 130ms var(--ease-out), background-color 130ms var(--ease-out);
}
button.pill-btn[aria-pressed="true"], button.pill-btn.active {
  border-color: var(--brass); background: var(--brass-bg); color: var(--ink);
}
@media (hover: hover) { button.pill-btn:hover { border-color: var(--line-strong); color: var(--ink); } }

/* Active Cross-Filter Strip */
.filter-strip {
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  margin-top: 12px; padding: 8px 14px; border-radius: 10px;
  background: var(--brass-bg); border: 1px solid color-mix(in srgb, var(--brass) 45%, transparent);
  font-size: 13px;
}
.filter-strip strong { color: var(--ink); font-weight: 600; }

/* Offline & Banner */
.offline {
  display: flex; gap: 10px; align-items: center;
  padding: 10px 14px; margin-top: 12px;
  border: 1px solid var(--line-strong); border-radius: 10px; font-size: 13.5px;
}
#banner { margin-top: 14px; }
.banner { border-radius: 10px; padding: 10px 16px; background: var(--bg-2); border: 1px solid var(--line); }
.banner-top { display: flex; gap: 10px; align-items: flex-start; }
.banner-top svg.i { margin-top: 3px; }
.banner-text { display: flex; flex-wrap: wrap; gap: 2px 12px; align-items: baseline; min-width: 0; }
.banner h2 { font-size: 14.5px; font-weight: 600; line-height: 1.45; }
.banner-text p { font-size: 13.5px; }
.banner.all_clear { background: var(--sage-bg); border-color: color-mix(in srgb, var(--sage) 28%, transparent); color: var(--sage); }
.banner.warning { background: var(--amber-bg); border-color: color-mix(in srgb, var(--amber) 35%, transparent); color: var(--amber); padding-block: 12px; }
.banner.action_needed { background: var(--red-bg); border-color: color-mix(in srgb, var(--red) 45%, transparent); color: var(--ink); padding: 18px; }
.banner.action_needed .banner-top { color: var(--red); }
.banner.action_needed h2 { font: 600 21px/1.25 var(--serif); }
.banner.action_needed .banner-text { display: block; }
.banner.action_needed .banner-text p { color: var(--ink); margin-top: 2px; }
.stale .banner.all_clear { background: var(--bg-2); color: var(--ink-2); border-color: var(--line); }
.items { margin-top: 10px; }
.items li {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px 18px; align-items: center;
  padding: 10px 0; border-top: 1px solid color-mix(in srgb, currentColor 20%, transparent);
}
.items li:last-child { padding-bottom: 0; }
.go {
  display: inline-flex; align-items: center; justify-content: center; gap: 7px;
  min-height: 38px; padding: 0 14px; border-radius: 8px;
  font-size: 13.5px; font-weight: 600; text-decoration: none;
  border: 1px solid currentColor;
  transition: transform 120ms var(--ease-out), opacity 120ms var(--ease-out);
}
.action_needed .go { background: var(--red-solid); color: var(--on-red); border-color: transparent; }
.go:active { transform: scale(.97); }
@media (hover: hover) { .go:hover { opacity: .88; } }

/* Sections & Editorial Hierarchy (No Eyebrows/Kickers) */
.view-pane > section {
  margin-top: 28px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}
.view-pane > section:first-child { margin-top: 20px; border-top: 0; padding-top: 0; }
.sec-head {
  display: flex; align-items: baseline; justify-content: space-between;
  flex-wrap: wrap; gap: 6px 18px; margin-bottom: 12px;
}
.sec-head h2 { font: 600 20px/1.2 var(--serif); letter-spacing: -.015em; }
.sec-head .finding { font-size: 13.5px; color: var(--ink-2); }
.sec-head .right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

.tag {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 8px; border-radius: 6px;
  font-size: 12px; font-weight: 500; line-height: 1.45; white-space: nowrap;
  background: var(--surface-2); color: var(--ink);
}
.tag.sage { background: var(--sage-bg); color: var(--sage); }
.tag.amber { background: var(--amber-bg); color: var(--amber); }
.tag.red { background: var(--red-bg); color: var(--red); }
.tag.brass { background: var(--brass-bg); color: var(--brass); }
.tag.line { background: transparent; border: 1px solid var(--line); color: var(--ink-2); }
.tags { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }

/* Panels (single elevation declaration: 1px border + tonal step) */
.panel {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 16px 18px;
}
.split-2 { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr); gap: 18px; align-items: start; }
.split-wide { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr); gap: 20px; }
.split-eq { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }

/* Today: Run Briefing + Archion Runway */
.run-title { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.run-title strong { font: 600 24px/1.15 var(--serif); letter-spacing: -.015em; }
.run-meta-grid {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px 16px;
  margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line);
}
.kv dt { font-size: 12px; color: var(--ink-3); }
.kv dd { font-size: 14px; margin-top: 1px; }
.next-line { margin-top: 12px; font-size: 13.5px; color: var(--ink-2); max-width: 68ch; }
.next-line strong { color: var(--ink); font-weight: 600; }
.delta-strip {
  display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px;
  margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line);
}
.delta-cell { display: flex; flex-direction: column-reverse; min-width: 0; }
.delta-cell dt { font-size: 11.5px; color: var(--ink-3); }
.delta-cell dd { font-size: 17px; font-weight: 600; line-height: 1.25; }

/* Archion Runway Day Cells */
.runway-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.runway-head h3 { font: 600 17px/1.2 var(--serif); }
.runway-stat { display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; margin-top: 8px; }
.runway-stat .big { font-size: 24px; font-weight: 600; letter-spacing: -.025em; }
.day-cells {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(38px, 1fr)); gap: 6px;
  margin-top: 14px; align-items: end;
}
.dcell { display: flex; flex-direction: column; align-items: center; gap: 4px; }
.dcell-track {
  width: 100%; height: 54px; border-radius: 5px;
  background: var(--bg-2); border: 1px solid var(--line);
  display: flex; align-items: flex-end; overflow: hidden; position: relative;
}
.dcell.today .dcell-track { border-color: var(--brass); }
.dcell.future .dcell-track { background: transparent; border-style: dashed; }
.dcell-fill {
  width: 100%; background: var(--teal);
  transition: transform 240ms var(--ease-out); transform-origin: bottom;
}
.dcell.today .dcell-fill { background: var(--brass); }
.dcell.full .dcell-fill { background: var(--amber); }
.dcell-lbl { font-size: 11px; color: var(--ink-3); }
.dcell.today .dcell-lbl { color: var(--brass); font-weight: 600; }
.dcell-val { font-size: 10.5px; color: var(--ink-2); }

/* Signature Hero: Lineage Frontier Ledger */
.ledger-legend {
  display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center;
  font-size: 12px; color: var(--ink-2); margin-bottom: 10px;
}
.leg-item { display: inline-flex; align-items: center; gap: 6px; }
.sw {
  width: 12px; height: 9px; border-radius: 2px; display: inline-block; flex: none;
}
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
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 6px 0; border-bottom: 1px solid var(--line-strong);
  font-size: 12.5px; font-weight: 600; color: var(--ink-2);
}
.kin-mark {
  display: inline-flex; align-items: center; gap: 8px;
}
.kin-rule { width: 16px; height: 0; display: inline-block; border-top: 2px solid var(--ink-2); }
.kin-rule.adoptive { border-top: 4px double var(--adoptive); }
.kin-rule.step { border-top: 2px dotted var(--brass); }

.l-cols {
  display: grid; gap: 12px; align-items: center;
  grid-template-columns: minmax(150px, 1.35fr) minmax(180px, 2.2fr) 118px 82px 96px;
}
.l-head { font-size: 11.5px; color: var(--ink-3); padding: 6px 8px 4px; }
.l-row {
  padding: 7px 8px; border-bottom: 1px solid var(--line);
  border-radius: 6px; cursor: pointer;
  transition: background-color 120ms var(--ease-out), opacity 160ms var(--ease-out);
}
@media (hover: hover) { .l-row:hover { background: var(--bg-2); } }
.l-row.selected { background: var(--brass-bg); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--brass) 55%, transparent); }
.l-row.dimmed { opacity: .36; }
.l-name { min-width: 0; }
.l-name strong { font-size: 13.5px; font-weight: 600; display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.l-name span { font-size: 11.5px; color: var(--ink-3); display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.seg-bar {
  height: 14px; border-radius: 4px; overflow: hidden;
  display: flex; background: var(--bar-open); border: 1px solid var(--bar-open-stroke);
}
.seg-hard { background: var(--bar-settled); height: 100%; }
.seg-soft {
  background: repeating-linear-gradient(-45deg, var(--bar-exhausted), var(--bar-exhausted) 2.5px, transparent 2.5px, transparent 5px);
  height: 100%;
}
.seg-proof { background: var(--bar-proof); height: 100%; }
.seg-open { background: transparent; height: 100%; }

.anc-cell { display: flex; align-items: center; justify-content: flex-end; gap: 7px; font-size: 12.5px; }
.spark { width: 46px; height: 18px; flex: none; overflow: visible; }
.counts-cell { text-align: right; font-size: 12.5px; }
.reach-cell { text-align: right; font-size: 12px; color: var(--ink-2); }

details.closed-fold { margin-top: 4px; }
details.closed-fold > summary {
  list-style: none; cursor: pointer; padding: 6px 8px;
  font-size: 12.5px; color: var(--ink-2);
  display: flex; align-items: center; gap: 6px;
}
details.closed-fold > summary::-webkit-details-marker { display: none; }
details.closed-fold > summary svg.i { transition: transform 150ms var(--ease-out); }
details.closed-fold[open] > summary svg.i { transform: rotate(90deg); }

.adoptive-row {
  display: flex; flex-wrap: wrap; gap: 8px; padding: 8px 0;
}
.adoptive-chip {
  display: inline-flex; align-items: center; gap: 8px;
  padding: 6px 10px; border-radius: 8px;
  background: var(--surface); border: 1px solid var(--line);
  font-size: 12.5px;
}

/* Portrait Coverage Waffle */
.waffle-wrap { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 16px; align-items: start; margin-top: 12px; }
.waffle-grid {
  display: grid; grid-template-columns: repeat(12, 11px); gap: 4px;
}
.wcell {
  width: 11px; height: 11px; border-radius: 2.5px;
  background: var(--bg-2); border: 1px solid var(--line-strong);
}
.wcell.filled { background: var(--brass); border-color: var(--brass); }

/* Discovery Rail & Lead Story */
.lead-story {
  padding: 12px 14px; border-radius: 10px;
  background: var(--bg-2); border: 1px solid var(--line);
  margin-bottom: 12px;
}
.lead-story .meta { font-size: 12px; color: var(--ink-3); display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 4px; }
.lead-story p { font-size: 13.5px; line-height: 1.5; }
.disc-rail { display: flex; flex-direction: column; gap: 2px; }
.disc-item {
  display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; gap: 8px; align-items: baseline;
  padding: 7px 6px; border-top: 1px solid var(--line); border-radius: 6px;
  font-size: 13px; cursor: pointer;
}
@media (hover: hover) { .disc-item:hover { background: var(--bg-2); } }
.disc-item.dimmed { opacity: .32; }
.disc-glyph { width: 14px; height: 14px; align-self: center; }

/* 4-Plane Compact Strip & Live Fleet Roster */
.fleet-head {
  display: flex; align-items: center; justify-content: space-between;
  flex-wrap: wrap; gap: 8px 16px; margin-bottom: 10px;
}
.fleet-count {
  display: inline-flex; align-items: center; gap: 8px;
  font: 600 18px/1.2 var(--serif);
}
.live-pulse {
  width: 8px; height: 8px; border-radius: 50%; background: var(--sage); flex: none;
  box-shadow: 0 0 0 3px var(--sage-bg);
}
.live-pulse.idle { background: var(--ink-3); box-shadow: none; }
.f-cols {
  display: grid; gap: 12px; align-items: center;
  grid-template-columns: minmax(150px, 1.05fr) minmax(200px, 1.9fr) minmax(170px, 1.25fr) 110px;
}
.f-head { font-size: 11.5px; color: var(--ink-3); padding: 4px 6px 6px; border-bottom: 1px solid var(--line-strong); }
.f-row {
  padding: 9px 6px; border-bottom: 1px solid var(--line);
  font-size: 13px; border-radius: 6px;
}
.f-row:last-child { border-bottom: 0; }
.f-agent { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.f-agent-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.f-task { min-width: 0; overflow-wrap: anywhere; }
.f-line { display: flex; flex-direction: column; gap: 2px; min-width: 0; align-items: flex-start; }
.f-line-btn {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 8px; border-radius: 6px; font-size: 12px; font-weight: 500;
  border: 1px solid var(--line); background: var(--bg-2); color: var(--ink);
  cursor: pointer; max-width: 100%;
}
.f-line-btn.bio { border-style: solid; border-color: color-mix(in srgb, var(--sage) 45%, var(--line)); }
.f-line-btn.adoptive { border-style: double; border-width: 3px; border-color: var(--adoptive); }
.f-line-btn.step { border-style: dotted; border-color: var(--brass); }
@media (hover: hover) { .f-line-btn:hover { border-color: var(--brass); background: var(--brass-bg); } }
.f-time { text-align: right; font-size: 12.5px; }
.recent-strip {
  margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--line);
}
.recent-strip > summary {
  list-style: none; cursor: pointer; font-size: 12.5px; color: var(--ink-2);
  display: inline-flex; align-items: center; gap: 6px;
}
.recent-strip > summary::-webkit-details-marker { display: none; }
.recent-strip[open] > summary svg.i { transform: rotate(90deg); }
.planes-grid {
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px;
}
.plane-box {
  padding: 12px 14px; border-radius: 10px;
  background: var(--surface); border: 1px solid var(--line);
  cursor: pointer; text-align: left; color: inherit; font: inherit;
  transition: border-color 130ms var(--ease-out);
}
@media (hover: hover) { .plane-box:hover { border-color: var(--brass); } }
.plane-box .p-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 5px; }
.plane-box strong { font-size: 13px; font-weight: 600; }
.plane-box p { font-size: 12.5px; color: var(--ink-2); }

/* Operations: Swimlanes, Portals, Queue, Providers */
.chart-box { position: relative; }
.chart-readout {
  min-height: 24px; font-size: 12.5px; color: var(--ink-2);
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  margin-bottom: 6px;
}
.chart-svg { width: 100%; height: auto; display: block; overflow: visible; }
.chart-cap { font-size: 12px; color: var(--ink-3); margin-top: 8px; }

.bullet-row { display: grid; grid-template-columns: 156px minmax(0, 1fr) 104px; gap: 12px; align-items: center; padding: 8px 0; border-top: 1px solid var(--line); }
.bullet-row:first-child { border-top: 0; }
.b-track {
  height: 12px; border-radius: 4px; background: var(--track); position: relative; overflow: visible;
}
.b-fill { height: 100%; border-radius: 4px; background: var(--teal); transition: width 220ms var(--ease-out); }
.b-fill.hot { background: var(--amber); }
.b-fill.over { background: var(--red); }
.b-fill.unmetered {
  width: 100% !important;
  background: repeating-linear-gradient(-45deg, transparent, transparent 4px, var(--line) 4px, var(--line) 7px);
  border: 1px dashed var(--line-strong);
}
.b-tick {
  position: absolute; top: -3px; bottom: -3px; width: 2px; background: var(--ink);
  border-radius: 1px;
}
.b-tick.amber { background: var(--amber); }
.b-tick.red { background: var(--red); }

.p-head, .portal {
  display: grid; column-gap: 18px;
  grid-template-columns: minmax(135px, 1fr) minmax(170px, 1.3fr) minmax(115px, .9fr) minmax(135px, 1.1fr) minmax(135px, 1.1fr);
}
.p-head { font-size: 12px; color: var(--ink-3); padding-bottom: 6px; }
.portal { padding: 11px 0; border-top: 1px solid var(--line); align-items: center; row-gap: 6px; }
.portal .name a { display: inline-flex; align-items: center; gap: 5px; font-weight: 600; text-decoration: none; }
@media (hover: hover) { .portal .name a:hover { text-decoration: underline; } }
.portal .session { grid-column: 1 / -1; font-size: 12.5px; display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; padding-top: 2px; }
.portal .heat-fold { grid-column: 1 / -1; }
.portal .heat-fold > summary {
  list-style: none; cursor: pointer; font-size: 12px; color: var(--ink-3);
  display: inline-flex; align-items: center; gap: 5px; padding: 2px 0;
}
.portal .heat-fold > summary::-webkit-details-marker { display: none; }
.portal .heat-fold[open] > summary svg.i { transform: rotate(90deg); }

.sys-dl > div { display: grid; grid-template-columns: 146px minmax(0, 1fr); gap: 6px 20px; padding: 10px 0; border-top: 1px solid var(--line); }
.sys-dl > div:first-child { border-top: 0; padding-top: 0; }
.sys-dl dt { font-size: 12.5px; color: var(--ink-3); }
.sys-dl dd { display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: baseline; font-size: 13.5px; }

/* Explore: Fan Chart, Geo Map, Closeout */
.fan-wrap { display: flex; flex-direction: column; align-items: center; }
.fan-petal { cursor: pointer; transition: opacity 150ms var(--ease-out); }
@media (hover: hover) { .fan-petal:hover { opacity: .82; } }

.geo-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.geo-table th, .geo-table td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--line); }
.geo-table th { font-weight: 500; color: var(--ink-3); font-size: 11.5px; }
.geo-table tr.world-row { cursor: pointer; }
@media (hover: hover) { .geo-table tr.world-row:hover { background: var(--bg-2); } }
.geo-table tr.world-row.selected { background: var(--brass-bg); }
.world-dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; margin-right: 7px; }

/* Closeout Inspector (Explore) */
.verdict { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 18px; align-items: center; }
.grade {
  min-width: 60px; height: 60px; padding: 0 10px; border-radius: 10px;
  display: grid; place-items: center; font: 600 28px/1 var(--serif);
  background: var(--surface-2);
}
.grade.sage { background: var(--sage-bg); color: var(--sage); }
.grade.amber { background: var(--amber-bg); color: var(--amber); }
.verdict strong { font: 600 20px/1.25 var(--serif); }
.metrics-7 { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 10px 14px; margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line); }
.metrics-7 .metric { display: flex; flex-direction: column-reverse; }
.metrics-7 dt { font-size: 11.5px; color: var(--ink-3); }
.metrics-7 dd { font-size: 16px; font-weight: 600; }
.editorial { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr); gap: 20px 36px; margin-top: 18px; }
.story { padding: 10px 0; border-top: 1px solid var(--line); max-width: 72ch; font-size: 13.5px; }
.story .lead { font-size: 12px; color: var(--ink-3); margin-bottom: 2px; }
.story .lead b { color: var(--ink); font-weight: 600; }
.strike { font: 400 16px/1.45 var(--serif); padding-top: 8px; border-top: 1px solid var(--line); }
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
.md pre { font: 12.5px/1.45 var(--mono); overflow-x: auto; padding: 10px; background: var(--bg-2); border-radius: 8px; }
.md .scroll { overflow-x: auto; }
.md table { border-collapse: collapse; font-size: 12.5px; }
.md th, .md td { text-align: left; vertical-align: top; padding: 6px 14px 6px 0; border-bottom: 1px solid var(--line); }

.empty { padding: 12px 0; color: var(--ink-3); font-size: 13.5px; }

@media (max-width: 1020px) {
  .split-2, .split-wide, .split-eq, .editorial { grid-template-columns: minmax(0, 1fr); }
  .planes-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .metrics-7 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
@media (max-width: 860px) {
  .f-cols { grid-template-columns: minmax(130px, 1fr) minmax(150px, 1.6fr) 90px; }
  .f-cols .f-line { grid-column: 1 / -1; }
  .l-cols { grid-template-columns: minmax(130px, 1.2fr) minmax(130px, 1.8fr) 92px 68px; }
  .l-cols .reach-cell { display: none; }
  .p-head { display: none; }
  .portal { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  .portal .who { grid-column: 1 / -1; }
}
@media (max-width: 600px) {
  .f-head { display: none; }
  .f-cols { grid-template-columns: minmax(0, 1fr) auto; row-gap: 4px; }
  .f-cols .f-task { grid-column: 1 / -1; }
  .page { padding: 14px max(14px, env(safe-area-inset-right)) 44px max(14px, env(safe-area-inset-left)); }
  .brand h1 { font-size: 24px; }
  .tabs { width: 100%; justify-content: space-between; }
  .tab { flex: 1; justify-content: center; padding: 0 8px; }
  .tab kbd { display: none; }
  .run-meta-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .delta-strip { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .planes-grid { grid-template-columns: minmax(0, 1fr); }
  .l-cols { grid-template-columns: minmax(110px, 1.1fr) minmax(110px, 1.5fr) 74px; }
  .l-cols .counts-cell, .l-cols .reach-cell { display: none; }
  .bullet-row { grid-template-columns: minmax(0, 1fr); gap: 4px; }
  .waffle-wrap { grid-template-columns: minmax(0, 1fr); }
  .metrics-7 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .sys-dl > div { grid-template-columns: minmax(0, 1fr); }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { transition-duration: 0s !important; }
}
</style>
</head>
<body>
<div class="page">
  <header class="mast">
    <div class="brand">
      <h1>Research Ops</h1>
      <p id="archive">Family Archive</p>
    </div>
    <nav class="tabs" role="tablist" aria-label="Status views">
      <button type="button" class="tab" role="tab" id="tab-today" data-view="today" aria-selected="true">Today <kbd>1</kbd></button>
      <button type="button" class="tab" role="tab" id="tab-ops" data-view="ops" aria-selected="false">Operations <kbd>2</kbd></button>
      <button type="button" class="tab" role="tab" id="tab-explore" data-view="explore" aria-selected="false">Explore <kbd>3</kbd></button>
    </nav>
    <div class="controls">
      <span class="fresh"><span class="dot off" id="dot" aria-hidden="true"></span><span class="num" id="fresh">Connecting</span></span>
      <button type="button" class="btn" id="theme-btn" title="Switch theme">Theme</button>
      <button type="button" class="btn" id="pause"></button>
      <button type="button" class="btn" id="refresh">
        <svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 1.8v3h-3"/></svg>Refresh
      </button>
    </div>
  </header>

  <div class="offline" id="offline" role="status" hidden>
    <svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 2l12 12M5 7.6a5 5 0 0 1 1.6-1M9.6 6.7A5 5 0 0 1 11 7.6M2.6 5.2a8.6 8.6 0 0 1 1.7-1.1M7 3.2a8.6 8.6 0 0 1 6.4 2M8 11.5h.01"/></svg>
    <span id="offline-text"></span>
  </div>
  <p class="sr" id="announce" aria-live="polite"></p>
  <div id="filter-bar"></div>
  <div id="banner"></div>

  <main id="main">
    <div id="view-today" class="view-pane" role="tabpanel" aria-labelledby="tab-today">
      <p class="empty">Loading live research brief…</p>
    </div>
    <div id="view-ops" class="view-pane" role="tabpanel" aria-labelledby="tab-ops" hidden>
      <p class="empty">Loading operations telemetry…</p>
    </div>
    <div id="view-explore" class="view-pane" role="tabpanel" aria-labelledby="tab-explore" hidden>
      <p class="empty">Loading historical archive studio…</p>
    </div>
  </main>
</div>

<script>
(() => {
'use strict';

const POLL_MS = 10000;
const TIMEOUT_MS = 9000;
const $ = id => document.getElementById(id);

/* ---------- Safe HTML escaping ---------- */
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
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : '';
  } catch (e) { return ''; }
}

/* ---------- Keyed DOM patcher (preserves focus, scroll & open disclosures) ---------- */
const keyOf = n => (n.nodeType === 1 ? n.getAttribute('data-key') : null);
const alike = (a, b) => a.nodeType === b.nodeType && a.nodeName === b.nodeName && keyOf(a) === keyOf(b);
function patch(a, b) {
  if (a.nodeType !== 1) { if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue; return; }
  for (const at of [...b.attributes]) if (a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value);
  for (const at of [...a.attributes]) {
    if (!b.hasAttribute(at.name) && !(a.nodeName === 'DETAILS' && at.name === 'open')) a.removeAttribute(at.name);
  }
  sync(a, b);
}
function sync(from, to) {
  const want = [...to.childNodes];
  want.forEach((n, i) => {
    const cur = from.childNodes[i];
    if (!cur) { from.appendChild(n); return; }
    if (alike(cur, n)) { patch(cur, n); return; }
    if (keyOf(n) !== null) {
      let m = cur.nextSibling;
      while (m && !alike(m, n)) m = m.nextSibling;
      if (m) { from.insertBefore(m, cur); patch(m, n); } else from.insertBefore(n, cur);
      return;
    }
    from.replaceChild(n, cur);
  });
  while (from.childNodes.length > want.length) from.removeChild(from.lastChild);
}
const lastHtml = {};
function paint(id, safe) {
  if (lastHtml[id] === safe.s) return;
  const t = document.createElement('template');
  t.innerHTML = safe.s;
  sync($(id), t.content);
  lastHtml[id] = safe.s;
}

/* ---------- Formatters ---------- */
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
  const t = Math.max(0, Math.floor(n));
  if (t < 1) return '<1m';
  const d = Math.floor(t / 1440), hr = Math.floor((t % 1440) / 60), m = t % 60;
  if (d) return d + 'd ' + hr + 'h';
  return hr ? hr + 'h ' + m + 'm' : m + 'm';
}
function ageSec(v) {
  const n = num(v);
  if (n === null) return '';
  return n < 60 ? Math.max(0, Math.round(n)) + 's' : dur(n / 60);
}
function owner(v) {
  const s = String(v || '').trim();
  if (/^(antigravity|agy)$/i.test(s)) return 'Antigravity';
  if (/^codex([ _-]?chrome)?$/i.test(s)) return 'Codex Chrome';
  return cap(s);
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
const tag = (text, tone) => h`<span class="tag ${tone || ''}">${text}</span>`;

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
  view: 'today',
  selectedLine: null,
  selectedWorld: null,
  fanSide: null,
  campaignScope: 'runs', // 'runs' | 'archive'
  velCohort: 'all',      // 'all' | 'frontier_v2' | 'legacy'
  pinnedRun: null,
  defaultRun: null,
  status: null,
  viz: null,
  vizVersion: null,
  okAt: 0,
  stamp: '',
  paused: false,
  error: '',
  req: null,
  said: '',
  theme: localStorage.getItem('ops_theme') || 'auto'
};

function applyTheme() {
  const root = document.documentElement;
  if (state.theme === 'dark' || state.theme === 'light') root.setAttribute('data-theme', state.theme);
  else root.removeAttribute('data-theme');
  $('theme-btn').textContent = state.theme === 'auto' ? 'Theme: Auto' : state.theme === 'dark' ? 'Theme: Dark' : 'Theme: Light';
}
function parseHash() {
  const raw = (location.hash || '').replace(/^#/, '');
  if (!raw) return;
  const parts = raw.split('&');
  if (['today', 'ops', 'explore'].includes(parts[0])) state.view = parts[0];
  for (const p of parts) {
    if (p.startsWith('line=')) state.selectedLine = decodeURIComponent(p.slice(5)) || null;
  }
}
function writeHash() {
  const hStr = state.view + (state.selectedLine ? '&line=' + encodeURIComponent(state.selectedLine) : '');
  if (location.hash !== '#' + hStr) history.replaceState(null, '', '#' + hStr);
}
function setView(v) {
  if (!['today', 'ops', 'explore'].includes(v)) return;
  state.view = v;
  writeHash();
  for (const name of ['today', 'ops', 'explore']) {
    const active = name === v;
    $('tab-' + name).setAttribute('aria-selected', String(active));
    $('view-' + name).hidden = !active;
  }
  renderAll();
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
  const W = 46, H = 18, pad = 2;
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

/* ---------- Banner & Cross-Filter Bar ---------- */
function viewBanner(b) {
  const st = ['all_clear', 'warning', 'action_needed'].includes(b.state) ? b.state : 'unknown';
  const items = list(b.items);
  return h`<div class="banner ${st}">
    <div class="banner-top">${icon({ all_clear: 'check', warning: 'alert' }[st] || 'hand')}
      <div class="banner-text"><h2>${b.headline || 'Status not reported'}</h2>${b.subline && h`<p>${b.subline}</p>`}</div>
    </div>
    ${items.length > 0 && h`<ul class="items">${items.map(it => {
      const url = safeUrl(it.url);
      const signIn = /auth|login|sign/i.test(it.kind || '');
      const meta = [it.owner && 'Browser: ' + owner(it.owner), it.age_label].filter(Boolean).join(' · ');
      return h`<li data-key="${(it.kind || '') + '|' + (it.title || '')}"><div>
        <strong>${it.title || 'Action needed'}</strong>${it.detail && h`<p class="small">${it.detail}</p>`}${meta && h`<p class="small muted num">${meta}</p>`}
      </div>${url && h`<a class="go" href="${url}" target="_blank" rel="noopener">${signIn ? 'Sign in' : 'Open'} at ${new URL(url).hostname.replace(/^www\./, '')}${icon('ext')}</a>`}</li>`;
    })}</ul>`}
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
      <span class="big num t-brass">${compact(low)}–${compact(high)}</span>
      <span class="small quiet">usable loads left <span class="muted">(at ${int(ar.avg_recent_daily)}–${int(ar.daily_cap)}/day)</span></span>
    </div>
    <p class="small quiet" style="margin-top:4px;">Against <strong class="num">${int(ar.open_bio_leaves)}</strong> open biological leaves${num(ar.open_priority_leaves) > 0 && h` + <span class="num">${int(ar.open_priority_leaves)}</span> priority step/in-law leaves`}.</p>
    <div class="day-cells" role="img" aria-label="Archion daily query usage and remaining days until ${ar.expires}">${days.map(d => {
      const ratio = d.cap > 0 ? Math.min(1, d.used / d.cap) : 0;
      const cls = 'dcell' + (d.is_today ? ' today' : '') + (d.is_future ? ' future' : '') + (ratio >= 0.95 ? ' full' : '');
      const dd = d.date.slice(8);
      return h`<div class="${cls}" title="${d.date}: ${d.is_future ? 'remaining capacity (' + int(d.cap) + ' max)' : int(d.used) + ' / ' + int(d.cap) + ' loads'}">
        <span class="dcell-val num">${d.is_future ? '' : d.used > 0 ? compact(d.used) : '0'}</span>
        <div class="dcell-track">${!d.is_future && h`<div class="dcell-fill" style="height:${(ratio * 100).toFixed(1)}%"></div>`}</div>
        <span class="dcell-lbl num">${dd}</span>
      </div>`;
    })}</div>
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
  return h`<li class="l-cols l-row ${sel ? 'selected' : ''} ${dim ? 'dimmed' : ''}" data-key="line-${ln.id}" data-line-id="${ln.id}" tabindex="0" role="button" aria-pressed="${sel}">
    <div class="l-name"><strong>${ln.short_name || ln.name}</strong><span>${sub}</span></div>
    <div>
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
  // Order perspectives with open biological leaves first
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
      <span class="small muted num">${lin.as_of_utc ? 'As of ' + when(lin.as_of_utc) : ''} · Click a line to cross-filter</span>
    </div>
    <div class="panel">
      <div class="ledger-legend">
        <span class="leg-item"><span class="sw settled"></span>Settled wall / floor</span>
        <span class="leg-item"><span class="sw exhausted"></span>Online exhausted</span>
        <span class="leg-item"><span class="sw proof"></span>Needs proof</span>
        <span class="leg-item"><span class="sw open"></span>Open online</span>
        <span class="small muted">Width = weighted pedigree share · Ancestor sparkline guards against the expanding-frontier drop</span>
      </div>
      <div class="l-cols l-head" aria-hidden="true"><span>Branch</span><span>Weighted frontier share</span><span style="text-align:right">Ancestors</span><span style="text-align:right">Open / Proof</span><span style="text-align:right">Earliest · Gen</span></div>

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
  const cov = num(p.bio_covered) || 0, elig = num(p.bio_eligible) || 96;
  const cells = [];
  for (let i = 0; i < Math.min(120, elig); i++) cells.push(h`<span class="wcell ${i < cov ? 'filled' : ''}" aria-hidden="true"></span>`);
  const stag = num(p.stagnant_runs) || 0;
  return h`<div class="panel" data-key="portrait-waffle">
    <div class="runway-head">
      <h3>Biological portrait coverage</h3>
      ${stag >= 3 ? tag(`Flat across ${stag} runs`, 'amber') : tag(`${cov} / ${elig}`, 'sage')}
    </div>
    <div class="waffle-wrap">
      <div class="waffle-grid" role="img" aria-label="${cov} of ${elig} eligible biological G2 to G4 ancestors have portraits">${cells}</div>
      <div>
        <p style="font-size:22px;font-weight:600;" class="num">${cov} <span class="quiet" style="font-size:15px;font-weight:400">/ ${elig} eligible G2–G4</span></p>
        <p class="small quiet" style="margin-top:6px;">${stag >= 3 ? `Unchanged across the last ${stag} run closeouts while originals and ceilings surged — worth dedicating an early portrait wave.` : 'Progressing across recent runs.'}</p>
        <p class="small muted" style="margin-top:8px;">Full archive inventory: <span class="num">${int(p.total_inventory)}</span> portraits across <span class="num">${int(p.unique_people)}</span> people (${int(obj(p.by_provenance).primary)} primary · ${int(obj(p.by_provenance).member_uploaded)} member).</p>
      </div>
    </div>
  </div>`;
}

function renderDiscoveryPanel(disc) {
  let notes = list(disc.notes);
  if (state.selectedLine) {
    const matched = notes.filter(n => n.matched_line_id === state.selectedLine);
    if (matched.length) notes = matched;
  }
  const lead = notes.find(n => n.impact === 'major' || n.kind === 'breakthrough') || notes[0];
  const rest = notes.filter(n => n !== lead).slice(0, 8);
  return h`<div class="panel" data-key="discovery-rail">
    <div class="runway-head" style="margin-bottom:10px;">
      <h3>Latest discoveries &amp; walls</h3>
      <span class="small muted">◆ breakthrough · ● find · ◼ portrait · ▮ wall</span>
    </div>
    ${lead ? h`<div class="lead-story">
      <div class="meta">${discGlyph(lead.kind, lead.impact)}<strong>${lead.line || 'Highlight'}</strong>${lead.anchor && h`<span>· ${lead.anchor}</span>`}${lead.ts_utc && h`<span class="num">${when(lead.ts_utc)}</span>`}</div>
      <p>${inline(lead.text)}</p>
    </div>` : h`<p class="empty">No discovery notes recorded yet.</p>`}
    ${rest.length > 0 && h`<ul class="disc-rail">${rest.map(n => {
      const dim = state.selectedLine && n.matched_line_id && n.matched_line_id !== state.selectedLine;
      return h`<li class="disc-item ${dim ? 'dimmed' : ''}" data-key="note-${n.id}" data-line-id="${n.matched_line_id || ''}">
        ${discGlyph(n.kind, n.impact)}
        <div><strong>${n.line || cap(n.kind)}</strong> <span class="quiet">${inline(n.text.length > 155 ? n.text.slice(0, 152) + '…' : n.text)}</span></div>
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
  const count = num(fl.running_count) || threads.length;
  const byProv = obj(fl.by_provider);
  const showDaemons = Boolean(opts && opts.showDaemons);
  const provTone = p => p === 'antigravity' ? 'brass' : p === 'claude' ? 'sage' : p === 'codex' ? 'line' : 'line';
  const kinClass = k => k === 'biological' ? 'bio' : k === 'adoptive_legal' ? 'adoptive' : 'step';

  const provPills = Object.entries(byProv).map(([p, n]) => tag(`${n} ${cap(p)}`, provTone(p)));
  const renderLineBadge = item => {
    if (!item.line_label && !item.person_name) return h`<span class="small muted">Cross-line / unscoped</span>`;
    return h`<div class="f-line">
      ${item.person_name && h`<span style="font-weight:500;font-size:12.5px;">${item.person_name}</span>`}
      ${item.line_label ? h`<button type="button" class="f-line-btn ${kinClass(item.kinship)}" data-line-id="${item.line_id || ''}" title="Click to filter page by ${item.line_label}">${item.line_label}${item.side_label ? ' · ' + item.side_label : ''}</button>` : h`<span class="small muted num">${item.person_id}</span>`}
    </div>`;
  };

  return h`<section data-key="live-fleet-${showDaemons ? 'ops' : 'today'}">
    <div class="sec-head">
      <h2>Active threads &amp; running agents</h2>
      <div class="right">
        <span class="fleet-count"><span class="live-pulse ${count > 0 ? '' : 'idle'}" aria-hidden="true"></span><span class="num">${count}</span> ${count === 1 ? 'thread running' : 'threads running'}</span>
        ${provPills}
      </div>
    </div>
    <div class="panel">
      ${threads.length > 0 ? h`
        <div class="f-cols f-head" aria-hidden="true"><span>Agent &amp; model</span><span>Currently doing</span><span>Ancestor &amp; family line</span><span style="text-align:right">Elapsed</span></div>
        <ul>${threads.map(t => {
          const dim = state.selectedLine && t.line_id && t.line_id !== state.selectedLine;
          return h`<li class="f-cols f-row ${dim ? 'dimmed' : ''}" data-key="thr-${t.worker_id}">
            <div class="f-agent">
              <div class="f-agent-top">${tag(cap(t.provider || 'agent'), provTone(t.provider))}${tag('P' + (t.plane || 2), 'line')}</div>
              <span class="small muted num">${[...new Set([t.model, t.role].filter(Boolean))].join(' · ')}</span>
            </div>
            <div class="f-task">
              <strong>${t.task || 'Active research task'}</strong>
              <div class="small muted">${t.signal || ''}${t.pid ? ' · PID ' + t.pid : ''}${t.expires_in_minutes != null ? ' · lock ' + dur(t.expires_in_minutes) + ' left' : ''}</div>
            </div>
            ${renderLineBadge(t)}
            <div class="f-time num"><strong>${t.elapsed_minutes != null ? dur(t.elapsed_minutes) : 'live'}</strong></div>
          </li>`;
        })}</ul>
      ` : h`<p class="empty">No active worker threads detected right now (between waves or idle). Check recent activity below.</p>`}

      ${recent.length > 0 && h`<details class="recent-strip" data-key="recent-35m-${showDaemons ? 'ops' : 'today'}">
        <summary>${icon('chev')}<span>Recent thread activity (last 35m · ${recent.length} finished/staged)</span></summary>
        <ul style="margin-top:6px;">${recent.slice(0, 8).map(r => h`<li class="f-cols f-row" data-key="rec-${r.id}">
          <div class="f-agent"><div class="f-agent-top">${tag(cap(r.provider || 'agent'), provTone(r.provider))}${tag(r.stage || 'done', r.stage === 'integrated' || r.stage === 'verified' ? 'sage' : 'line')}</div></div>
          <div class="f-task small num wrap-any">${r.task || r.id}</div>
          ${renderLineBadge(r)}
          <div class="f-time small muted num">${r.age_minutes != null ? dur(r.age_minutes) + ' ago' : ''}</div>
        </li>`)}</ul>
      </details>`}

      ${showDaemons && daemons.length > 0 && h`<div style="margin-top:10px;padding-top:10px;border-top:1px solid var(--line);display:flex;flex-wrap:wrap;gap:8px;align-items:center;">
        <span class="small muted">Background support daemons (excluded from thread count):</span>
        ${daemons.map(d => tag(`${d.name} · ${dur(d.elapsed_minutes)} (${d.detail})`, 'line'))}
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
  const portals = list(st.portals);
  const activePortals = portals.filter(p => p.active_session);
  const qAct = num(q.unintegrated_actionable), qSing = num(q.singletons), qHeld = num(q.held_for_review);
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
      <div class="kv"><dt>${r.active ? 'Elapsed' : 'Duration'}</dt><dd class="num">${dur(r.elapsed_minutes)} <span class="small muted">${r.started_utc ? 'since ' + when(r.started_utc) : ''}</span></dd></div>
      <div class="kv"><dt>Last activity</dt><dd>${actAge !== null ? h`<span class="num t-sage">${dur(actAge)} ago</span> <span class="small muted">(${r.last_activity_source || 'signal'})</span>` : h`<span class="muted">None</span>`}</dd></div>
      <div class="kv"><dt>Coordinator beat</dt><dd>${hbAge !== null ? h`<span class="num ${r.heartbeat_stale ? 't-amber' : ''}">${dur(hbAge)} ago</span>` : h`<span class="muted">None</span>`}</dd></div>
    </dl>
    ${r.next_step && h`<p class="next-line"><strong>Next:</strong> ${inline(r.next_step)}</p>`}
    <dl class="delta-strip">
      <div class="delta-cell"><dt>Bio anc.</dt><dd class="num ${num(d.bio_ancestors_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.bio_ancestors_delta)}</dd></div>
      <div class="delta-cell"><dt>People</dt><dd class="num ${num(d.people_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.people_delta)}</dd></div>
      <div class="delta-cell"><dt>Ceilings</dt><dd class="num ${num(d.ceilings_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.ceilings_delta)}</dd></div>
      <div class="delta-cell"><dt>Originals</dt><dd class="num ${num(d.originals_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.originals_delta)}</dd></div>
      <div class="delta-cell"><dt>Bio portraits</dt><dd class="num ${num(d.bio_portraits_delta) > 0 ? 't-sage' : 'muted'}">${delta(d.bio_portraits_delta)}</dd></div>
    </dl>
  </div>`;

  const fourPlanes = h`<section data-key="planes-strip">
    <div class="sec-head">
      <h2>4-Plane live pulse</h2>
      <span class="finding">Activity is shown separately from genealogical outcomes</span>
    </div>
    <div class="planes-grid">
      <button type="button" class="plane-box" data-jump="ops">
        <div class="p-top"><strong>Plane 1 · Portals</strong>${tag(p1Cnt ? p1Cnt + ' active' : 'Idle', p1Cnt ? 'sage' : '')}</div>
        <p>${activePortals.length ? activePortals.map(p => p.label).join(', ') + ' locked now' : 'No active browser locks right now'}</p>
      </button>
      <button type="button" class="plane-box" data-jump="ops">
        <div class="p-top"><strong>Plane 2 · CLI workers</strong>${tag(p2Cnt ? p2Cnt + ' running' : 'Quiet', p2Cnt ? 'brass' : '')}</div>
        <p>${p2Cnt ? [...new Set(p2Provs)].join(', ') + ' actively running' : 'No open-archive CLI workers right now'}</p>
      </button>
      <button type="button" class="plane-box" data-jump="ops">
        <div class="p-top"><strong>Plane 3 · Local screen</strong>${tag('No live signal', 'line')}</div>
        <p>Local M4 pre-filtering does not emit live status telemetry yet.</p>
      </button>
      <button type="button" class="plane-box" data-jump="ops">
        <div class="p-top"><strong>Plane 4 · Verify &amp; OCC</strong>${tag(p4Cnt ? p4Cnt + ' verifying' : (qAct !== null && qAct >= 20 ? 'Backpressure' : 'Nominal'), p4Cnt ? 'sage' : (qAct !== null && qAct >= 20 ? 'amber' : 'sage'))}</div>
        <p class="num">${p4Cnt ? [...new Set(p4Provs)].join(', ') + ' verifying · ' : ''}${int(qAct)} staged / 20 · ${int(qSing)} conflict-free · ${int(qHeld)} review</p>
      </button>
    </div>
  </section>`;

  return h`
    <section class="split-2" data-key="today-top">
      ${briefLeft}
      ${vz ? renderArchionRunway(vz.archion_runway) : h`<div class="panel"><p class="empty">Loading Archion runway…</p></div>`}
    </section>
    ${renderLiveFleet(fl, { showDaemons: false })}
    ${vz ? renderLineageLedger(vz.lineage) : h`<section><p class="empty">Loading lineage frontier…</p></section>`}
    <section class="split-2" data-key="today-mid">
      ${vz ? renderPortraitWaffle(vz.portraits) : h`<div class="panel"><p class="empty">Loading portraits…</p></div>`}
      ${vz ? renderDiscoveryPanel(vz.discoveries) : h`<div class="panel"><p class="empty">Loading discoveries…</p></div>`}
    </section>
    ${fourPlanes}
  `;
}

/* ---------- OPERATIONS VIEW ---------- */
function renderSwimlanes(st, vz) {
  const ot = obj(vz && vz.ops_timeline);
  const tStart = toDate(ot.window_start_utc), tEnd = toDate(ot.window_end_utc);
  if (!tStart || !tEnd) return h`<p class="empty">Loading 12-hour swimlane…</p>`;
  const spanMs = Math.max(1, tEnd - tStart);
  const portals = list(st.portals);
  const pEvents = list(ot.portal_events);
  const leases = list(ot.lease_spans);

  const lanes = [];
  for (const p of portals) {
    lanes.push({ id: p.origin, label: p.label, plane: 'P1', kind: 'portal', active: p.active_session, events: pEvents.filter(e => e.origin === p.origin) });
  }
  const svcs = ['antigravity', 'claude', 'codex', 'gemini'];
  for (const s of svcs) {
    const items = leases.filter(l => l.service === s);
    if (items.length > 0 || s !== 'gemini') lanes.push({ id: 'svc-' + s, label: cap(s) + ' CLI', plane: 'P2', kind: 'cli', spans: items });
  }
  lanes.push({ id: 'local-m4', label: 'Local M4 screen', plane: 'P3', kind: 'unobserved' });

  const W = 900, L = 136, R = 16, rowH = 26, topY = 22;
  const plotW = W - L - R;
  const H = topY + lanes.length * rowH + 14;
  const xOf = dt => {
    const d = dt instanceof Date ? dt : toDate(dt);
    if (!d) return L;
    const f = Math.max(0, Math.min(1, (d - tStart) / spanMs));
    return L + f * plotW;
  };
  const ticks = [0, 0.25, 0.5, 0.75, 1].map(f => {
    const x = L + f * plotW;
    const lbl = f === 1 ? 'Now' : '-' + Math.round((1 - f) * 12) + 'h';
    return h`<g><line x1="${x.toFixed(1)}" y1="${topY - 4}" x2="${x.toFixed(1)}" y2="${H - 10}" stroke="var(--line)" stroke-dasharray="${f === 1 ? '' : '2 3'}"/><text x="${x.toFixed(1)}" y="13" text-anchor="${f === 1 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${lbl}</text></g>`;
  });

  const rows = lanes.map((ln, idx) => {
    const y = topY + idx * rowH;
    const midY = y + rowH / 2;
    let marks = [];
    if (ln.kind === 'portal') {
      for (const ev of ln.events) {
        const x = xOf(ev.ts_utc);
        const w = Math.max(4, Math.min(24, (ev.queries || 10) * 0.25));
        const fill = ev.status === 'ok' ? 'var(--teal)' : 'var(--amber)';
        const tip = `${ln.label} · ${when(ev.ts_utc)} · ${ev.queries} queries (${ev.status})${ev.note ? ' — ' + ev.note : ''}`;
        marks.push(h`<rect x="${Math.max(L, x - w).toFixed(1)}" y="${y + 6}" width="${w.toFixed(1)}" height="14" rx="2.5" fill="${fill}" opacity="0.88" class="swim-mark" data-tip="${tip}" tabindex="0"/>`);
      }
      if (ln.active) {
        const x1 = xOf(ln.active.started_utc || tEnd);
        const x2 = L + plotW;
        const tip = `${ln.label} active session: ${ln.active.owner} (${dur(ln.active.age_minutes)} elapsed, expires in ${dur(ln.active.expires_in_minutes)})`;
        marks.push(h`<rect x="${x1.toFixed(1)}" y="${y + 4}" width="${Math.max(6, x2 - x1).toFixed(1)}" height="18" rx="3" fill="var(--brass)" opacity="0.92" class="swim-mark" data-tip="${tip}" tabindex="0"/>`);
      }
    } else if (ln.kind === 'cli') {
      for (const sp of ln.spans) {
        const x1 = xOf(sp.start_utc), x2 = xOf(sp.end_utc);
        const w = Math.max(4, x2 - x1);
        const fill = sp.active ? 'var(--brass)' : sp.released ? 'var(--sage)' : 'var(--ink-3)';
        const op = sp.expired_unreleased ? '0.45' : '0.82';
        const tip = `${ln.label} assigned: ${sp.person_id || sp.archival_id || 'unit'} ${sp.band || ''} · ${when(sp.start_utc)} (${sp.active ? 'active' : sp.released ? 'released' : 'expired without release'})`;
        marks.push(h`<rect x="${x1.toFixed(1)}" y="${y + 7}" width="${w.toFixed(1)}" height="12" rx="2.5" fill="${fill}" opacity="${op}" class="swim-mark" data-tip="${tip}" tabindex="0"/>`);
      }
    } else {
      marks.push(h`<text x="${L + 8}" y="${midY + 4}" font-size="11.5" fill="var(--ink-3)" font-style="italic">No live telemetry emitted (honestly unobserved)</text>`);
    }
    return h`<g>
      <line x1="0" y1="${y}" x2="${W}" y2="${y}" stroke="var(--line)" opacity="0.55"/>
      <text x="4" y="${midY + 4}" font-size="11" fill="var(--ink-3)" class="num">${ln.plane}</text>
      <text x="28" y="${midY + 4}" font-size="12" fill="var(--ink-2)">${ln.label}</text>
      ${marks}
    </g>`;
  });

  return h`<div class="panel chart-box" data-key="ops-swimlane">
    <div class="chart-readout">
      <span id="swim-readout">Hover or focus any interval to inspect exact session or assigned lease details.</span>
      <span class="small muted">Solid brass = active · Teal = portal batch · Sage = released lease · Faded = expired without release</span>
    </div>
    <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="12-hour operational swimlane across portals and CLI agents">
      ${ticks}${rows}
    </svg>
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
    return h`<g><text x="2" y="${y + 10}" font-size="10.5" fill="var(--ink-3)" class="num">${d.slice(5)}</text>${cells}</g>`;
  });
  return h`<svg class="chart-svg" style="max-width:660px;margin-top:6px;" viewBox="0 0 ${W} ${H}" role="img" aria-label="7-day by 24-hour usage rhythm for ${hm.label}">${hrs}${rows}</svg>`;
}

function renderOperations(st, vz) {
  const r = obj(st.run), q = obj(r.queue), sys = obj(st.system), ag = obj(st.agents);
  const portals = list(st.portals);
  const heatMapByOrig = {};
  for (const hm of list(vz && vz.ops_timeline && vz.ops_timeline.portal_heatmaps)) heatMapByOrig[hm.origin] = hm;

  const qAct = num(q.unintegrated_actionable) || 0, qSing = num(q.singletons) || 0, qHeld = num(q.held_for_review) || 0;
  const actLim = num(q.actionable_limit) || 20, singLim = num(q.singleton_limit) || 8;
  const actMax = Math.max(actLim * 1.4, qAct, 24);
  const singMax = Math.max(singLim * 1.5, qSing, 12);

  const queuePanel = h`<div class="panel" data-key="ops-queue">
    <div class="runway-head" style="margin-bottom:10px;">
      <h3>OCC queue &amp; backpressure</h3>
      ${tag(qAct >= actLim ? 'Drain recommended' : 'Within limits', qAct >= actLim ? 'amber' : 'sage')}
    </div>
    <div class="bullet-row">
      <div><strong>Actionable staged</strong><div class="small muted">Limit ${actLim}</div></div>
      <div class="b-track"><div class="b-fill ${qAct >= actLim ? 'hot' : ''}" style="width:${Math.min(100, (qAct / actMax) * 100).toFixed(1)}%"></div><span class="b-tick amber" style="left:${((actLim / actMax) * 100).toFixed(1)}%" title="Backpressure threshold: ${actLim}"></span></div>
      <div class="num" style="text-align:right"><strong>${int(qAct)}</strong> <span class="muted">/ ${actLim}</span></div>
    </div>
    <div class="bullet-row">
      <div><strong>Conflict-free singletons</strong><div class="small muted">Batch at ${singLim}</div></div>
      <div class="b-track"><div class="b-fill ${qSing >= singLim ? 'hot' : ''}" style="width:${Math.min(100, (qSing / singMax) * 100).toFixed(1)}%"></div><span class="b-tick" style="left:${((singLim / singMax) * 100).toFixed(1)}%" title="Drain trigger: ${singLim}"></span></div>
      <div class="num" style="text-align:right"><strong>${int(qSing)}</strong> <span class="muted">/ ${singLim}</span></div>
    </div>
    <div class="bullet-row">
      <div><strong>Held for blind review</strong><div class="small muted">Awaiting verifier</div></div>
      <div class="b-track"><div class="b-fill" style="width:${Math.min(100, (qHeld / Math.max(10, qHeld)) * 100).toFixed(1)}%"></div></div>
      <div class="num" style="text-align:right"><strong>${int(qHeld)}</strong></div>
    </div>
    <p class="chart-cap">${qAct > 0 && qSing === 0 ? 'Zero conflict-free singletons right now — remaining staged items need conflict resolution or blind verification before fast-merge.' : 'Queue counters represent live actionable WIP.'} Historical archived/held total (<span class="num">${int(q.held_total)}</span>) is kept outside live backpressure.</p>
  </div>`;

  const provs = list(sys.providers);
  const maxIn = Math.max(1, ...provs.map(p => num(p.fresh_in_5h) || 0));
  const maxOut = Math.max(1, ...provs.map(p => num(p.output_5h) || 0));
  const provPanel = h`<div class="panel" data-key="ops-providers">
    <div class="runway-head" style="margin-bottom:10px;">
      <h3>AI provider quotas &amp; 5-hour burn</h3>
      <span class="small muted">80% soft · 90% hard cap</span>
    </div>
    ${provs.map(v => {
      const used = num(v.used_pct);
      const metered = v.metered === true && used !== null;
      const fillCls = !metered ? 'unmetered' : used >= 90 ? 'over' : used >= 80 ? 'hot' : '';
      return h`<div class="bullet-row" data-key="prov-${v.name}">
        <div><strong>${cap(v.name)}</strong><div class="small muted">${metered ? `${v.window_label || 'window'} · ${v.resets_at ? 'resets ' + when(v.resets_at) : ''}` : 'No live quota feed'}</div></div>
        <div>
          <div class="b-track" title="${metered ? Math.round(used) + '% used' : 'Unmetered (best-effort) — never plotted as 0%'}">
            <div class="b-fill ${fillCls}" style="width:${metered ? Math.min(100, used).toFixed(1) : 100}%"></div>
            ${metered && h`<span class="b-tick amber" style="left:80%"></span><span class="b-tick red" style="left:90%"></span>`}
          </div>
          <div class="small muted num" style="margin-top:4px;display:flex;gap:12px;">
            <span>5h: ${int(v.turns_5h)} turns</span>
            <span>in ${compact(v.fresh_in_5h)}</span>
            <span>out ${compact(v.output_5h)}</span>
          </div>
        </div>
        <div class="num" style="text-align:right">${metered ? h`<strong class="${used >= 80 ? 't-amber' : ''}">${Math.round(used)}%</strong>` : tag('Best-effort', 'line')}</div>
      </div>`;
    })}
    <p class="chart-cap">Hatched tracks denote unmetered providers (no live API quota feed); 5-hour token counts are shown independently from subscription window utilization.</p>
  </div>`;

  const portalTone = s => {
    s = String(s || '').toLowerCase();
    if (/auth_expired|login_expired/.test(s)) return 'red';
    if (/turnstile|bot|cooldown|rate|429|block|recheck|stale/.test(s)) return 'amber';
    return /^(ok|healthy|active)$/.test(s) ? 'sage' : '';
  };
  const portalBullet = (used, max, unit, aimd) => {
    const u = num(used) || 0, m = num(max);
    if (m === null) return h`<div class="small muted">No ${unit} cap</div>`;
    const ratio = m > 0 ? Math.min(1, u / m) : 0;
    const rawCap = (aimd && aimd < 0.99 && aimd > 0) ? Math.round(m / aimd) : m;
    const effPos = rawCap > 0 ? Math.min(100, (m / rawCap) * 100) : 100;
    const fillPos = rawCap > 0 ? Math.min(100, (u / rawCap) * 100) : 0;
    return h`<div>
      <div class="small num"><strong>${int(u)}</strong> <span class="muted">/ ${int(m)} ${unit}${aimd && aimd < 0.99 ? ` (${Math.round(aimd * 100)}% AIMD)` : ''}</span></div>
      <div class="b-track" style="height:8px;margin-top:4px;">
        <div class="b-fill ${ratio >= 0.85 ? 'hot' : ''}" style="width:${fillPos.toFixed(1)}%"></div>
        ${aimd && aimd < 0.99 && h`<span class="b-tick amber" style="left:${effPos.toFixed(1)}%" title="AIMD throttled cap: ${int(m)}"></span>`}
      </div>
    </div>`;
  };

  const portalsPanel = h`<section data-key="ops-portals">
    <div class="sec-head">
      <h2>Commercial portals</h2>
      <span class="finding">Paired 1-hour and 24-hour rolling budgets with AIMD throttle markers and expandable 7-day heat strips</span>
    </div>
    <div class="panel">
      <div class="p-head" aria-hidden="true"><span>Portal</span><span>Status &amp; cooldown</span><span>Browser</span><span>Past hour</span><span>Past 24 hours</span></div>
      <ul>${portals.map(p => {
        const url = safeUrl(p.login_url);
        const cd = num(p.cooldown_remaining_min);
        const s = p.active_session;
        const hm = heatMapByOrig[p.origin];
        return h`<li class="portal" data-key="portal-${p.origin}">
          <div class="name">${url ? h`<a href="${url}" target="_blank" rel="noopener">${p.label}${icon('ext')}</a>` : p.label}</div>
          <div class="tags">${tag(p.status_label || p.status, portalTone(p.status))}${cd > 0 && h`<span class="small t-amber num">${dur(cd)} left</span>`}${p.keepalive_due && tag('Keepalive', 'line')}</div>
          <div class="who small"><div>${owner(p.browser_owner)}</div><div class="muted num">${p.checked_age_label}</div></div>
          ${portalBullet(p.usage_last_hour, p.max_queries_per_hour, 'hr', p.aimd_scale)}
          ${portalBullet(p.usage_last_24h, p.max_queries_per_day, 'day', 1.0)}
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
        <div class="sec-head"><h2>Harness v2 · Record-First Dockets &amp; 4-Queue Engine</h2><span class="finding">Compiling interval ledger &amp; standing portal dockets…</span></div>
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
    return h`<section data-key="ops-rolling-v2">
      <div class="sec-head">
        <h2>Harness v2 · Record-First Dockets &amp; Adaptive Governor</h2>
        <span class="finding">7d 4-portal concurrency ${c7.pct_4_portal_concurrency ?? 0}% · ${int(ds.total_dockets || 0)} dockets covering ${int(ds.total_online_leaves || 0)} open/proof leaves (${int(ds.multi_leaf_dockets || 0)} shared)</span>
      </div>
      <div class="panel" style="display:grid;gap:12px;">
        <div class="tags">
          ${tag(`Ready-to-Close: ${int(q3.ready_to_close_count || 0)} (0 loads)`, (q3.ready_to_close_count || 0) > 0 ? 'sage' : 'line')}
          ${tag(`Pending Claim Clusters: ${int(q3.pending_claim_clusters || 0)}`, (q3.pending_claim_clusters || 0) > 0 ? 'brass' : 'line')}
          ${tag(`Town-Book Dockets: ${int(q2.public_domain_town_dockets || 0)} (${int(q2.public_domain_leaves || 0)}L)`, 'line')}
          ${evL && evL.events !== undefined && tag(`Event Ledger: ${int(evL.events)} events · ${int(evL.scan_index ?? evL.scans ?? 0)} scans`, 'sage')}
          ${govLocal.recommended_local_lanes && tag(`M4 Local Lanes: ${int(govLocal.recommended_local_lanes)} (${int(govLocal.cpu_count || 0)}c/${govLocal.total_ram_gb || '?'}GB)`, 'line')}
          ${tag(`Ceilings: ${int(q4.ceilings_full_read || 0)} full_read / ${int(q4.ceilings_legacy || 0)} legacy`, 'line')}
          ${p7.people_delta !== undefined && tag(`7d Net: ${p7.people_delta >= 0 ? '+' : ''}${int(p7.people_delta)} ppl · ${p7.closed_pct ?? p7.clement_closed_pct ?? '?'}% bio`, 'line')}
        </div>
        ${govPortals.length > 0 && h`<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:12px;">
          <span class="muted">Adaptive Governor:</span>
          ${govPortals.map(gp => {
            const epCd = Object.entries(obj(gp.endpoints)).filter(([, v]) => v && v.cooling_down).map(([k]) => k);
            const label = `${gp.origin} [${gp.mode} ${gp.governor_scale}x${gp.ewma_ms ? ` · ${Math.round(gp.ewma_ms)}ms` : ''}${epCd.length ? ` · cd:${epCd.join(',')}` : ''}]`;
            return tag(label, gp.status === 'ok' ? 'sage' : (gp.status === 'rate_limited' ? 'brass' : 'line'));
          })}
        </div>`}
        ${alerts.length > 0 && h`<div style="padding:8px 10px;border:1px solid var(--amber);border-radius:6px;font-size:13px;">
          <strong class="t-amber">Idle-Portal Watchdog (${alerts.length}):</strong>
          <ul style="margin:4px 0 0 16px;">${alerts.map(a => h`<li><strong>${a.portal}</strong> idle ${dur(a.idle_minutes)} → ${a.action}</li>`)}</ul>
        </div>`}
        ${archTop.length > 0 && h`<div>
          <div class="small muted" style="margin-bottom:6px;">Top Archion Pre-Jan-3 Volume Dockets (ranked by questions / 100 loads)</div>
          <ul style="display:grid;gap:4px;">${archTop.map(d => h`<li style="display:flex;justify-content:space-between;gap:10px;font-size:13px;padding:4px 0;border-top:1px solid var(--line);">
            <span><code>${d.volume_or_town}</code> · <strong>${int(d.leaf_count)}L</strong> (${int(d.bio_leaves)} bio / ${int(d.step_inlaw_leaves)} step) · min G${int(d.min_gen)}</span>
            <span class="num muted">Q/100L ${d.questions_per_100_loads} · unread ${list(d.unread_years).slice(0,2).map(iv => `${iv[0]}-${iv[1]}`).join(', ') || 'check'}</span>
          </li>`)}</ul>
        </div>`}
      </div>
    </section>`;
  })();

  return h`
    ${renderLiveFleet(st.fleet, { showDaemons: true })}
    ${rv2Panel}
    <section data-key="ops-swim-sec">
      <div class="sec-head">
        <h2>Live 12-hour operational pulse</h2>
        <span class="finding">Merged across browser portals and both blackboard logs (.git + .cache)</span>
      </div>
      ${renderSwimlanes(st, vz)}
    </section>
    <section class="split-2" data-key="ops-mid">
      ${queuePanel}
      ${provPanel}
    </section>
    ${portalsPanel}
    <section class="split-2" data-key="ops-bottom">
      <div class="panel">
        <h3 style="font:600 17px/1.2 var(--serif);margin-bottom:10px;">Active assignments &amp; recent contributions</h3>
        ${leases.length ? h`<ul>${leases.map(l => h`<li style="padding:7px 0;border-top:1px solid var(--line);display:flex;justify-content:space-between;gap:10px;font-size:13px;">
          <div>${tag(cap(l.service), 'brass')} <strong>${l.person_id || l.archival_id || 'Unit'}</strong> <span class="quiet">${l.band || ''}</span></div>
          <span class="num muted">${l.age_minutes !== null ? dur(l.age_minutes) + ' old' : ''} · exp ${dur(l.expires_in_minutes)}</span>
        </li>`)}</ul>` : h`<p class="empty">No active blackboard leases right now.</p>`}
        ${recent.length > 0 && h`<div style="margin-top:14px;padding-top:10px;border-top:1px solid var(--line);">
          <div class="small muted" style="margin-bottom:6px;">Latest contribution folders</div>
          <div class="tags">${recent.map(c => tag(h`<span class="num">${c.run_id}</span> · ${c.updated_age_label}`, c.has_second_reading ? 'sage' : 'line'))}</div>
        </div>`}
      </div>
      <div class="panel">
        <h3 style="font:600 17px/1.2 var(--serif);margin-bottom:10px;">Host &amp; source health</h3>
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
function renderCampaignCharts(vz) {
  const camp = obj(vz && vz.campaign);
  const runs = list(camp.runs);
  const hist = list(camp.progress_history);
  const lblA = camp.label_a || 'Line A', lblB = camp.label_b || 'Line B';
  const useArchive = state.campaignScope === 'archive' && hist.length >= 2;

  const W = 900, L = 56, R = 18;
  const plotW = W - L - R;

  if (useArchive) {
    const H = 260;
    const dates = hist.map(r => r.date);
    const xOf = i => L + (i / Math.max(1, hist.length - 1)) * plotW;

    // Panel 1: Total people across the full archive arc (Nov 27 → Today)
    const pplVals = hist.map(r => num(r.people)).filter(x => x !== null);
    const pLo = Math.max(0, Math.min(...pplVals, 1000) - 200), pHi = Math.max(...pplVals, 1000) + 150;
    const p1T = 18, p1H = 96;
    const y1 = v => p1T + p1H - ((v - pLo) / Math.max(1, pHi - pLo)) * p1H;
    const pplPts = hist.map((r, i) => num(r.people) !== null ? `${xOf(i).toFixed(1)},${y1(r.people).toFixed(1)}` : null).filter(Boolean);

    // Panel 2: Closure % (Primary perspectives + Priority)
    const p2T = 142, p2H = 92;
    const y2 = v => p2T + p2H - (Math.max(0, Math.min(100, v)) / 100) * p2H;
    const mkLine = key => hist.map((r, i) => num(r[key]) !== null ? `${xOf(i).toFixed(1)},${y2(r[key]).toFixed(1)}` : null).filter(Boolean).join(' ');

    const xTicks = [0, Math.floor(hist.length / 2), hist.length - 1].map(i => h`<text x="${xOf(i).toFixed(1)}" y="${H - 4}" text-anchor="${i === 0 ? 'start' : i === hist.length - 1 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${dates[i]}</text>`);
    const hoverCols = hist.map((r, i) => {
      const x = xOf(i);
      const tip = `${r.date} · People ${int(r.people)} · ${lblA} ${pct(r.line_a_pct)} · ${lblB} ${pct(r.line_b_pct)} · Priority ${pct(r.priority_pct)}`;
      return h`<rect x="${(x - plotW / Math.max(2, hist.length) / 2).toFixed(1)}" y="10" width="${(plotW / Math.max(1, hist.length)).toFixed(1)}" height="${H - 26}" fill="transparent" class="camp-col" data-tip="${tip}" tabindex="0"/>`;
    });

    return h`<div class="panel chart-box" data-key="camp-archive">
      <div class="chart-readout"><span id="camp-readout">Full archive arc (${dates[0]} → ${dates[dates.length - 1]}, ${hist.length} dated snapshots from progress-history.jsonl). Hover any date.</span></div>
      <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Full archive trajectory from ${dates[0]} to ${dates[dates.length - 1]}">
        <text x="${L}" y="12" font-size="11.5" fill="var(--ink-2)" font-weight="600">Total people in family tree (${int(pplVals[0])} → ${int(pplVals[pplVals.length - 1])})</text>
        <line x1="${L}" y1="${p1T + p1H}" x2="${W - R}" y2="${p1T + p1H}" stroke="var(--line)"/>
        <text x="${L - 6}" y="${p1T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(pHi)}</text>
        <text x="${L - 6}" y="${p1T + p1H}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(pLo)}</text>
        ${pplPts.length > 1 && h`<polyline fill="none" stroke="var(--brass)" stroke-width="2.2" points="${pplPts.join(' ')}"/>`}

        <text x="${L}" y="${p2T - 6}" font-size="11.5" fill="var(--ink-2)" font-weight="600">Online closure % (${lblA} sage · ${lblB} brass · Priority dotted teal)</text>
        <line x1="${L}" y1="${p2T + p2H}" x2="${W - R}" y2="${p2T + p2H}" stroke="var(--line)"/>
        <line x1="${L}" y1="${p2T}" x2="${W - R}" y2="${p2T}" stroke="var(--line)" stroke-dasharray="2 3"/>
        <text x="${L - 6}" y="${p2T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">100%</text>
        <text x="${L - 6}" y="${p2T + p2H}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">0%</text>
        <polyline fill="none" stroke="var(--sage)" stroke-width="2" points="${mkLine('line_a_pct')}"/>
        <polyline fill="none" stroke="var(--brass)" stroke-width="2" points="${mkLine('line_b_pct')}"/>
        <polyline fill="none" stroke="var(--teal)" stroke-width="1.6" stroke-dasharray="4 3" points="${mkLine('priority_pct')}"/>
        ${xTicks}${hoverCols}
      </svg>
    </div>`;
  }

  if (runs.length < 2) return h`<div class="panel"><p class="empty">Need at least 2 archived runs to plot campaign trajectory.</p></div>`;

  // Detailed 4-Panel Synchronized Runs Chart
  const H = 356;
  const xOf = i => L + (i / Math.max(1, runs.length - 1)) * plotW;

  // Panel 1: Direct bio ancestors
  const ancVals = runs.map(r => num(r.direct_ancestors)).filter(x => x !== null);
  const aLo = Math.max(0, Math.min(...ancVals) - 20), aHi = Math.max(...ancVals) + 15;
  const p1T = 20, p1H = 74;
  const y1 = v => p1T + p1H - ((v - aLo) / Math.max(1, aHi - aLo)) * p1H;
  const ancPts = runs.map((r, i) => num(r.direct_ancestors) !== null ? `${xOf(i).toFixed(1)},${y1(r.direct_ancestors).toFixed(1)}` : null).filter(Boolean);

  // Panel 2: Ceilings stacked (floor + offline + exhausted)
  const cMax = Math.max(50, ...runs.map(r => num(r.ceilings_total) || 0));
  const p2T = 118, p2H = 74;
  const y2 = v => p2T + p2H - (Math.max(0, v) / cMax) * p2H;
  const areaPath = (topFn, botFn) => {
    const top = runs.map((r, i) => `${xOf(i).toFixed(1)},${y2(topFn(r)).toFixed(1)}`);
    const bot = runs.map((r, i) => `${xOf(i).toFixed(1)},${y2(botFn(r)).toFixed(1)}`).reverse();
    return 'M' + top.join('L') + 'L' + bot.join('L') + 'Z';
  };
  const floorArea = areaPath(r => num(r.ceilings_floor) || 0, () => 0);
  const offArea = areaPath(r => (num(r.ceilings_floor) || 0) + (num(r.ceilings_offline) || 0), r => num(r.ceilings_floor) || 0);
  const totPts = runs.map((r, i) => num(r.ceilings_total) !== null ? `${xOf(i).toFixed(1)},${y2(r.ceilings_total).toFixed(1)}` : null).filter(Boolean);

  // Panel 3: Closure % (Primary perspectives)
  const p3T = 216, p3H = 66;
  const y3 = v => p3T + p3H - (Math.max(0, Math.min(100, v)) / 100) * p3H;
  const gPts = runs.map((r, i) => num(r.line_a_pct) !== null ? `${xOf(i).toFixed(1)},${y3(r.line_a_pct).toFixed(1)}` : null).filter(Boolean);
  const aPts = runs.map((r, i) => num(r.line_b_pct) !== null ? `${xOf(i).toFixed(1)},${y3(r.line_b_pct).toFixed(1)}` : null).filter(Boolean);

  // Panel 4: Run Cadence & Grade Rug (clickable!)
  const p4T = 304, p4H = 26;
  const barW = Math.max(5, Math.min(14, plotW / runs.length - 2));
  const runBars = runs.map((r, i) => {
    const x = xOf(i) - barW / 2;
    const g = String(r.grade || '');
    const fill = /^A|^B\+?/i.test(g) ? 'var(--sage)' : /^[CDF]/i.test(g) ? 'var(--amber)' : 'var(--ink-3)';
    const sel = (state.pinnedRun || state.defaultRun) === r.run_id;
    const tip = `${r.run_id} (${day(r.ts_utc)}) · Grade ${g || '–'} · Anc ${int(r.direct_ancestors)} (${delta(r.bio_delta)}) · Ceilings ${int(r.ceilings_total)} (${delta(r.ceilings_delta)}) · Originals ${int(r.evidence_files)} — click to open closeout`;
    return h`<g class="camp-run" data-run-id="${r.run_id}" data-tip="${tip}" style="cursor:pointer" tabindex="0">
      <rect x="${x.toFixed(1)}" y="14" width="${Math.max(barW, plotW / runs.length).toFixed(1)}" height="${H - 30}" fill="transparent"/>
      <rect x="${x.toFixed(1)}" y="${p4T}" width="${barW.toFixed(1)}" height="${p4H}" rx="2" fill="${fill}" opacity="${sel ? '1' : '0.72'}" stroke="${sel ? 'var(--brass)' : 'none'}" stroke-width="1.5"/>
    </g>`;
  });

  const xLbls = [0, Math.floor(runs.length / 2), runs.length - 1].map(i =>
    h`<text x="${xOf(i).toFixed(1)}" y="${H - 4}" text-anchor="${i === 0 ? 'start' : i === runs.length - 1 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${day(runs[i].ts_utc)}</text>`
  );

  return h`<div class="panel chart-box" data-key="camp-runs">
    <div class="chart-readout"><span id="camp-readout">48 archived runs (${day(runs[0].ts_utc)} → ${day(runs[runs.length - 1].ts_utc)}). Hover to scrub all 4 panels; click any run bar to open its closeout below.</span></div>
    <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="4-panel synchronized campaign trajectory across ${runs.length} runs">
      <text x="${L}" y="13" font-size="11.5" fill="var(--ink-2)" font-weight="600">1. Direct biological ancestors (${int(ancVals[0])} → ${int(ancVals[ancVals.length - 1])})</text>
      <line x1="${L}" y1="${p1T + p1H}" x2="${W - R}" y2="${p1T + p1H}" stroke="var(--line)"/>
      <text x="${L - 6}" y="${p1T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(aHi)}</text>
      <text x="${L - 6}" y="${p1T + p1H}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(aLo)}</text>
      <polyline fill="none" stroke="var(--brass)" stroke-width="2.2" points="${ancPts.join(' ')}"/>

      <text x="${L}" y="${p2T - 7}" font-size="11.5" fill="var(--ink-2)" font-weight="600">2. Verified ceilings (Floor dark · Offline wall teal · Total line)</text>
      <line x1="${L}" y1="${p2T + p2H}" x2="${W - R}" y2="${p2T + p2H}" stroke="var(--line)"/>
      <text x="${L - 6}" y="${p2T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">${int(cMax)}</text>
      <path d="${floorArea}" fill="var(--bar-settled)" opacity="0.45"/>
      <path d="${offArea}" fill="var(--teal)" opacity="0.32"/>
      <polyline fill="none" stroke="var(--teal)" stroke-width="1.8" points="${totPts.join(' ')}"/>

      <text x="${L}" y="${p3T - 7}" font-size="11.5" fill="var(--ink-2)" font-weight="600">3. Online closure % (${lblA} sage · ${lblB} brass — dips occur when discoveries expand the frontier)</text>
      <line x1="${L}" y1="${p3T + p3H}" x2="${W - R}" y2="${p3T + p3H}" stroke="var(--line)"/>
      <text x="${L - 6}" y="${p3T + 8}" text-anchor="end" font-size="10.5" fill="var(--ink-3)" class="num">100%</text>
      <polyline fill="none" stroke="var(--sage)" stroke-width="1.8" points="${gPts.join(' ')}"/>
      <polyline fill="none" stroke="var(--brass)" stroke-width="1.8" points="${aPts.join(' ')}"/>

      <text x="${L}" y="${p4T - 6}" font-size="11.5" fill="var(--ink-2)" font-weight="600">4. Run grades (click any bar to inspect closeout)</text>
      ${runBars}${xLbls}
    </svg>
  </div>`;
}

function renderVelocityDots(vz) {
  const vel = obj(vz && vz.campaign && vz.campaign.velocity);
  const allPts = list(vel.points);
  if (!allPts.length) return h`<div class="panel"><p class="empty">No velocity samples recorded.</p></div>`;
  const pts = state.velCohort === 'all' ? allPts : allPts.filter(p => p.cohort === state.velCohort);
  const coh = obj(obj(vel.cohorts)[state.velCohort]);
  const rates = pts.map(p => p.rate);
  // Cap axis at p95 or 10 so one 100/hr outlier doesn't crush the entire strip
  const sorted = rates.slice().sort((a, b) => a - b);
  const p95 = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.92))] || 5;
  const maxAxis = Math.max(4, Math.ceil(Math.min(Math.max(...rates, 4), Math.max(8, p95 * 1.4))));

  const W = 860, H = 96, L = 42, R = 28;
  const plotW = W - L - R;
  const xOf = v => L + (Math.min(v, maxAxis) / maxAxis) * plotW;
  const iqrL = coh.iqr_low != null ? xOf(coh.iqr_low) : L;
  const iqrH = coh.iqr_high != null ? xOf(coh.iqr_high) : L;
  const medX = coh.median != null ? xOf(coh.median) : L;

  // Simple deterministic vertical jitter for stacked zeros / close dots
  const buckets = {};
  const dots = pts.map((p, idx) => {
    const bx = Math.round(xOf(p.rate) / 8);
    buckets[bx] = (buckets[bx] || 0) + 1;
    const rank = buckets[bx] - 1;
    const y = 52 - Math.min(34, (rank % 6) * 6.5) + (rank >= 6 ? 3 : 0);
    const clipped = p.rate > maxAxis;
    const fill = p.rate === 0 ? 'var(--ink-3)' : p.cohort === 'frontier_v2' ? 'var(--brass)' : 'var(--teal)';
    return h`<circle cx="${xOf(p.rate).toFixed(1)}" cy="${y.toFixed(1)}" r="${clipped ? 4.8 : 3.8}" fill="${fill}" opacity="${p.rate === 0 ? '0.6' : '0.88'}" stroke="${clipped ? 'var(--amber)' : 'none'}" stroke-width="1.5"><title>${p.run_id}: ${p.rate.toFixed(2)} /hr (${p.cohort}${p.active_hours ? ', ' + p.active_hours + 'h active' : ''})</title></circle>`;
  });

  const ticks = [0, maxAxis * 0.25, maxAxis * 0.5, maxAxis * 0.75, maxAxis].map((v, i) =>
    h`<text x="${xOf(v).toFixed(1)}" y="${H - 4}" text-anchor="${i === 0 ? 'start' : i === 4 ? 'end' : 'middle'}" font-size="11" fill="var(--ink-3)" class="num">${v.toFixed(v % 1 ? 1 : 0)}${i === 4 ? '+/hr' : ''}</text>`
  );

  return h`<div class="panel" data-key="vel-dots">
    <div class="runway-head" style="margin-bottom:8px;">
      <h3>Run velocity distribution (zeros included)</h3>
      <div class="tags">
        ${['all', 'frontier_v2', 'legacy'].map(c => h`<button type="button" class="pill-btn ${state.velCohort === c ? 'active' : ''}" data-vel-cohort="${c}">${c === 'all' ? 'All (' + allPts.length + ')' : c === 'frontier_v2' ? 'frontier_v2 (' + (obj(vel.cohorts.frontier_v2).count || 0) + ')' : 'Legacy (' + (obj(vel.cohorts.legacy).count || 0) + ')'}</button>`)}
      </div>
    </div>
    <p class="small quiet" style="margin-bottom:8px;">Median <strong class="num">${coh.median != null ? coh.median.toFixed(2) : '–'}/hr</strong> · IQR <span class="num">${coh.iqr_low != null ? coh.iqr_low.toFixed(2) : '–'}–${coh.iqr_high != null ? coh.iqr_high.toFixed(2) : '–'}</span> · <strong class="num">${int(coh.zero_count)}</strong> zero-yield runs of <span class="num">${int(coh.count)}</span> total.</p>
    <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Velocity dot plot including zero-yield runs">
      <line x1="${L}" y1="68" x2="${W - R}" y2="68" stroke="var(--line)"/>
      <line x1="${L}" y1="14" x2="${L}" y2="74" stroke="var(--line-strong)" stroke-dasharray="2 2"/>
      <rect x="${iqrL.toFixed(1)}" y="60" width="${Math.max(2, iqrH - iqrL).toFixed(1)}" height="14" rx="3" fill="var(--brass-bg)" stroke="var(--brass)" stroke-width="1"/>
      <line x1="${medX.toFixed(1)}" y1="56" x2="${medX.toFixed(1)}" y2="78" stroke="var(--brass)" stroke-width="2.2"/>
      ${dots}${ticks}
    </svg>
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
    const fill = ln.open_leaves > 0 ? 'var(--brass)' : ln.needs_proof > 0 ? 'var(--bar-proof)' : 'var(--sage)';
    const sel = state.selectedLine === ln.id;
    const op = state.selectedLine && !sel ? '0.32' : ln.open_leaves > 0 ? '0.88' : '0.58';
    const shortLbl = (ln.short_name || ln.id).split(' ').slice(-1)[0].slice(0, 10);
    petals.push(h`<g class="fan-petal" data-line-id="${ln.id}" tabindex="0" role="button" aria-label="${ln.short_name}: ${ln.open_leaves} open, ${ln.ancestors} ancestors">
      <path d="${arcPath(105, 168, a1 + 0.6, a2 - 0.6)}" fill="${fill}" opacity="${op}" stroke="${sel ? 'var(--ink)' : 'var(--bg)'}" stroke-width="${sel ? '2' : '1.2'}"/>
      <text x="${tx.toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#14110b" transform="rotate(${(mid + 90).toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)})">${shortLbl}</text>
    </g>`);
  });

  return h`<div class="panel fan-wrap" data-key="pedigree-fan">
    <div class="runway-head" style="width:100%;margin-bottom:8px;">
      <h3>Pedigree selector (fixed biological slots)</h3>
      <div class="tags">
        ${sideIds.map(sid => h`<button type="button" class="pill-btn ${state.fanSide === sid ? 'active' : ''}" data-fan-side="${sid}">${perspLabel(lin, sid)}</button>`)}
      </div>
    </div>
    <svg class="chart-svg" style="max-width:380px;" viewBox="0 0 380 198" role="img" aria-label="4-generation biological pedigree fan selector">${petals}</svg>
    <p class="chart-cap" style="width:100%;">Click any petal to cross-filter the page. Fixed pedigree slots prevent pedigree collapse distortion; step-family &amp; in-law lines stay outside biological rings:</p>
    <div class="tags" style="width:100%;margin-top:8px;">
      ${prio.map(p => h`<button type="button" class="pill-btn ${state.selectedLine === p.id ? 'active' : ''}" data-line-id="${p.id}">${p.short_name} (${int(p.open_leaves)} open)</button>`)}
    </div>
  </div>`;
}

function renderDepthDotPlot(vz) {
  const lin = obj(vz && vz.lineage);
  const all = [...list(lin.bio_lines), ...list(lin.priority_lines)];
  const rows = all.slice().sort((a, b) => (a.earliest_year || 9999) - (b.earliest_year || 9999));
  const minY = 1450, maxY = 1930;
  const W = 520, L = 138, R = 64, rowH = 19, T = 20;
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
    return h`<g data-line-id="${ln.id}" style="cursor:pointer;opacity:${dim ? '0.3' : '1'}">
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
    <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Earliest recorded year and maximum generation per family line">${ticks}${items}</svg>
    <p class="chart-cap">Brass = open bio · Sage = closed bio · Teal = priority step/in-law. Undated lines stay explicitly labeled.</p>
  </div>`;
}

function renderGeography(vz) {
  const geo = obj(vz && vz.geography);
  const worlds = list(geo.worlds), places = list(geo.places);
  const W = 460, H = 220;
  // Equirectangular transatlantic crop covering Americas & Europe (-130 to +30 lon, 12 to 62 lat)
  const lonMin = -132, lonMax = 28, latMin = 12, latMax = 62;
  const px = lon => ((lon - lonMin) / (lonMax - lonMin)) * W;
  const py = lat => H - ((lat - latMin) / (latMax - latMin)) * H;

  const worldColor = {};
  for (const w of worlds) worldColor[w.id] = w.color || 'var(--brass)';
  const dots = places.map(pl => {
    if (pl.lon < lonMin || pl.lon > lonMax || pl.lat < latMin || pl.lat > latMax) return h``;
    const active = !state.selectedWorld || pl.setting === state.selectedWorld;
    return h`<circle cx="${px(pl.lon).toFixed(1)}" cy="${py(pl.lat).toFixed(1)}" r="${state.selectedWorld && pl.setting === state.selectedWorld ? 4.2 : 2.9}" fill="${worldColor[pl.setting] || 'var(--brass)'}" opacity="${active ? '0.88' : '0.16'}"><title>${pl.name}${pl.modern && pl.modern !== pl.name ? ' → ' + pl.modern : ''} (${pl.region})</title></circle>`;
  });
  const selPlaces = state.selectedWorld ? places.filter(p => p.setting === state.selectedWorld).slice(0, 8) : [];

  return h`<section data-key="explore-geo">
    <div class="sec-head">
      <h2>Geographic &amp; archival horizon</h2>
      <span class="finding">${worlds.length} configured archive worlds · ${places.length} geocoded places from site/places.json</span>
    </div>
    <div class="split-2">
      <div class="panel">
        <table class="geo-table">
          <thead><tr><th>World</th><th>Ancestors</th><th>Open</th><th>Proof</th><th>Earliest</th><th>Places</th></tr></thead>
          <tbody>${worlds.map(w => h`<tr class="world-row ${state.selectedWorld === w.id ? 'selected' : ''}" data-world-id="${w.id}">
            <td><span class="world-dot" style="background:${w.color || 'var(--brass)'}"></span><strong>${w.short}</strong></td>
            <td class="num">${int(w.ancestors)}</td>
            <td class="num ${w.open_leaves > 0 ? 't-brass' : 'muted'}">${int(w.open_leaves)}</td>
            <td class="num muted">${int(w.needs_proof)}</td>
            <td class="num muted">${w.earliest_year || '–'}</td>
            <td class="num muted">${int(w.places_count)}</td>
          </tr>`)}</tbody>
        </table>
        <p class="chart-cap">Click a world row to highlight its historical parishes and municipalities on the offline locator map.</p>
      </div>
      <div class="panel">
        <svg class="chart-svg" viewBox="0 0 ${W} ${H}" style="background:var(--bg-2);border-radius:8px;border:1px solid var(--line);" role="img" aria-label="Offline archival locator map of ${places.length} geocoded places">
          ${[20, 35, 50].map(lat => h`<line x1="0" y1="${py(lat).toFixed(1)}" x2="${W}" y2="${py(lat).toFixed(1)}" stroke="var(--line)" stroke-dasharray="2 4"/>`)}
          ${[-120, -80, -40, 0].map(lon => h`<line x1="${px(lon).toFixed(1)}" y1="0" x2="${px(lon).toFixed(1)}" y2="${H}" stroke="var(--line)" stroke-dasharray="2 4"/>`)}
          <text x="8" y="16" font-size="10" fill="var(--ink-3)">North America</text>
          <text x="${W - 8}" y="16" text-anchor="end" font-size="10" fill="var(--ink-3)">Europe &amp; Mediterranean</text>
          <text x="${px(-66).toFixed(1)}" y="${(py(18) + 14).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="var(--ink-3)">Caribbean</text>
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
    <dl class="metrics-7">${cells.map(([k, v]) => h`<div class="metric"><dt>${k}</dt><dd class="num">${v}</dd></div>`)}</dl>
    <div class="editorial">
      <div><h3 style="font:600 16px/1.2 var(--serif);margin-bottom:8px;">Standout highlights</h3>${finds.length ? h`<ul>${finds.map(storyRow)}</ul>` : h`<p class="empty">No highlights recorded.</p>`}</div>
      <div>
        ${asks.length > 0 && h`<div style="margin-bottom:16px;"><h3 style="font:600 16px/1.2 var(--serif);margin-bottom:8px;" class="t-red">Needs your input</h3><ul>${asks.map(storyRow)}</ul></div>`}
        <div style="margin-bottom:16px;"><h3 style="font:600 16px/1.2 var(--serif);margin-bottom:8px;">Next best strike</h3><div class="strike">${s.next_best_strike ? inline(s.next_best_strike) : h`<span class="muted">None recorded.</span>`}</div></div>
        <div><h3 style="font:600 16px/1.2 var(--serif);margin-bottom:8px;">Walls</h3>${walls.length ? h`<ul>${walls.map(storyRow)}</ul>` : h`<p class="empty">No new walls recorded.</p>`}</div>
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
  return h`
    <section data-key="explore-camp">
      <div class="sec-head">
        <h2>Campaign trajectory</h2>
        <div class="right">
          <button type="button" class="pill-btn ${state.campaignScope === 'runs' ? 'active' : ''}" data-camp-scope="runs">48 Run Closeouts</button>
          <button type="button" class="pill-btn ${state.campaignScope === 'archive' ? 'active' : ''}" data-camp-scope="archive">Full Archive Arc (Nov 27+)</button>
        </div>
      </div>
      ${renderCampaignCharts(vz)}
    </section>
    <section data-key="explore-vel">${renderVelocityDots(vz)}</section>
    <section class="split-2" data-key="explore-fan-depth">
      ${renderPedigreeFan(vz)}
      ${renderDepthDotPlot(vz)}
    </section>
    ${renderGeography(vz)}
    ${renderCloseoutInspector(st)}
  `;
}

/* ---------- Master Render & Polling ---------- */
function renderAll() {
  if (!state.status) return;
  const st = state.status, vz = state.viz;
  if (st.archive_title) $('archive').textContent = st.archive_title;
  paint('filter-bar', viewFilterBar());
  paint('banner', viewBanner(obj(st.banner)));
  if (state.view === 'today') paint('view-today', renderToday(st, vz));
  else if (state.view === 'ops') paint('view-ops', renderOperations(st, vz));
  else if (state.view === 'explore') paint('view-explore', renderExplore(st, vz));

  const sel = $('run-select');
  if (sel && document.activeElement !== sel) {
    const v = state.pinnedRun || obj(st.results).selected_run_id;
    if (v && sel.value !== v) sel.value = v;
  }

  const b = obj(st.banner);
  const n = list(b.items).length;
  document.title = (b.state === 'action_needed' ? 'Needs you' + (n ? ' (' + n + ')' : '') + ' · ' : b.state === 'warning' ? 'Warning · ' : '') + 'Research Ops';
  const say = b.headline || '';
  if (say !== state.said) { state.said = say; $('announce').textContent = say; }
}

function tick() {
  const age = state.okAt ? Math.max(0, Math.floor((Date.now() - state.okAt) / 1000)) : null;
  const label = age === null ? '' : age < 60 ? age + 's ago' : dur(age / 60) + ' ago';
  const text = age === null ? (state.error ? 'Not connected' : 'Connecting') : (state.paused ? 'Paused, ' : 'Updated ') + label;
  if ($('fresh').textContent !== text) $('fresh').textContent = text;
  const cls = 'dot' + (state.error ? ' amber' : state.paused || age === null ? ' off' : '');
  if ($('dot').className !== cls) $('dot').className = cls;
  document.body.classList.toggle('stale', Boolean(state.error) || (age !== null && age > 60));
}

function setError(msg) {
  state.error = msg;
  $('offline').hidden = !msg;
  const full = msg ? msg + (state.stamp ? ' Showing last reading from ' + state.stamp + '.' : '') : '';
  if ($('offline-text').textContent !== full) $('offline-text').textContent = full;
}

async function fetchVizIfNeeded(ver) {
  if (ver && ver === state.vizVersion && state.viz) return;
  try {
    const res = await fetch('/api/viz', { cache: 'no-store', headers: { Accept: 'application/json' } });
    if (!res.ok) return;
    const data = await res.json();
    state.viz = obj(data);
    state.vizVersion = data.viz_version || ver;
    renderAll();
  } catch (e) { console.error('viz fetch', e); }
}

async function load(force) {
  if (state.req) {
    if (!force) return;
    state.req.abort();
  }
  const ctl = new AbortController();
  state.req = ctl;
  const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const url = '/api/status' + (state.pinnedRun ? '?run=' + encodeURIComponent(state.pinnedRun) : '');
    const res = await fetch(url, { cache: 'no-store', signal: ctl.signal, headers: { Accept: 'application/json' } });
    if (!res.ok) throw Object.assign(new Error('HTTP ' + res.status), { http: res.status });
    const data = await res.json();
    if (state.req !== ctl) return;
    state.status = obj(data);
    if (!state.pinnedRun) state.defaultRun = obj(data.results).selected_run_id || null;
    state.okAt = Date.now();
    state.stamp = when(data.generated_utc) || fTime.format(new Date());
    setError('');
    renderAll();
    fetchVizIfNeeded(data.viz_version);
  } catch (e) {
    if (state.req !== ctl) return;
    setError(e.http ? 'Status server error (' + e.http + ').' : 'Status server is not responding.');
  } finally {
    clearTimeout(timer);
    if (state.req === ctl) state.req = null;
    tick();
  }
}

function drawPause() {
  paint('pause', h`${icon(state.paused ? 'play' : 'pause')}${state.paused ? 'Resume' : 'Pause'}`);
}

/* ---------- Delegated Event Listeners ---------- */
document.querySelector('.tabs').addEventListener('click', e => {
  const btn = e.target.closest('[data-view]');
  if (btn) setView(btn.getAttribute('data-view'));
});
$('refresh').addEventListener('click', () => { state.vizVersion = null; load(true); });
$('pause').addEventListener('click', () => {
  state.paused = !state.paused;
  drawPause();
  tick();
  if (!state.paused) load(true);
});
$('theme-btn').addEventListener('click', () => {
  state.theme = state.theme === 'auto' ? 'dark' : state.theme === 'dark' ? 'light' : 'auto';
  localStorage.setItem('ops_theme', state.theme);
  applyTheme();
});
$('filter-bar').addEventListener('click', e => {
  if (e.target.closest('#clear-line-filter')) { state.selectedLine = null; writeHash(); renderAll(); }
});
$('main').addEventListener('click', e => {
  const jump = e.target.closest('[data-jump]');
  if (jump) { setView(jump.getAttribute('data-jump')); return; }
  const fanBtn = e.target.closest('[data-fan-side]');
  if (fanBtn) { state.fanSide = fanBtn.getAttribute('data-fan-side'); renderAll(); return; }
  const scopeBtn = e.target.closest('[data-camp-scope]');
  if (scopeBtn) { state.campaignScope = scopeBtn.getAttribute('data-camp-scope'); renderAll(); return; }
  const velBtn = e.target.closest('[data-vel-cohort]');
  if (velBtn) { state.velCohort = velBtn.getAttribute('data-vel-cohort'); renderAll(); return; }
  const worldRow = e.target.closest('[data-world-id]');
  if (worldRow) {
    const wid = worldRow.getAttribute('data-world-id');
    state.selectedWorld = state.selectedWorld === wid ? null : wid;
    renderAll(); return;
  }
  const runBar = e.target.closest('[data-run-id]');
  if (runBar) {
    const rid = runBar.getAttribute('data-run-id');
    state.pinnedRun = rid === state.defaultRun ? null : rid;
    load(true); return;
  }
  const lineEl = e.target.closest('[data-line-id]');
  if (lineEl) {
    const lid = lineEl.getAttribute('data-line-id');
    if (lid) toggleLine(lid);
  }
});
$('main').addEventListener('change', e => {
  if (e.target.id === 'run-select') {
    state.pinnedRun = e.target.value === state.defaultRun ? null : e.target.value;
    load(true);
  }
});
$('main').addEventListener('mouseover', e => {
  const sm = e.target.closest('.swim-mark');
  if (sm && $('swim-readout')) { $('swim-readout').textContent = sm.getAttribute('data-tip') || ''; return; }
  const cm = e.target.closest('.camp-col, .camp-run');
  if (cm && $('camp-readout')) { $('camp-readout').textContent = cm.getAttribute('data-tip') || ''; }
});
$('main').addEventListener('focusin', e => {
  const sm = e.target.closest('.swim-mark');
  if (sm && $('swim-readout')) { $('swim-readout').textContent = sm.getAttribute('data-tip') || ''; return; }
  const cm = e.target.closest('.camp-col, .camp-run');
  if (cm && $('camp-readout')) { $('camp-readout').textContent = cm.getAttribute('data-tip') || ''; }
});
$('main').addEventListener('keydown', e => {
  if (e.key === 'Enter' || e.key === ' ') {
    const el = e.target.closest('[data-line-id], [data-run-id]');
    if (el) { e.preventDefault(); el.click(); }
  }
});
document.addEventListener('keydown', e => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const tagName = (document.activeElement && document.activeElement.tagName) || '';
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tagName)) return;
  if (e.key === '1') setView('today');
  else if (e.key === '2') setView('ops');
  else if (e.key === '3') setView('explore');
  else if (e.key === 'Escape' && state.selectedLine) { state.selectedLine = null; writeHash(); renderAll(); }
  else if (e.key === 'r' || e.key === 'R') { state.vizVersion = null; load(true); }
});
document.addEventListener('visibilitychange', () => {
  if (document.hidden || state.paused) return;
  tick();
  if (Date.now() - state.okAt >= POLL_MS) load(false);
});

parseHash();
applyTheme();
drawPause();
setView(state.view);
load(false);
setInterval(() => { if (!state.paused && !document.hidden) load(false); }, POLL_MS);
setInterval(() => { if (!document.hidden) tick(); }, 1000);
})();
</script>
</body>
</html>
"""
