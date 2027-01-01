"""Self-contained Research Ops page template.

Served purely in memory by `ops_status.py` on 127.0.0.1 (strictly outside `site/`) with zero external
dependencies. Four views, one question each, and every fact has a single home:

- Now (`/`): does anything need the owner, what is running, what was found, which limits are close.
- Family lines (`/#lines`): how far along each line is, progress over time, portraits, places.
- Runs (`/results`): what each run achieved, picked from a list.
- System (`/#system`): archive sites, AI allowances, activity, checking queue, this machine.

Details open in one native `<dialog>` drawer; search (⌘K) is another. Copy is plain language: worker,
site, open end, end point, second reading. Keep internal terms (leases, planes, OCC, AIMD) out of it.
"""

from __future__ import annotations

STATUS_PAGE_HTML: str = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="dark light">
<meta name="theme-color" content="#11141a" media="(prefers-color-scheme: dark)">
<meta name="theme-color" content="#EFECE5" media="(prefers-color-scheme: light)">
<meta name="referrer" content="no-referrer">
<title>Research Ops</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Crect width='16' height='16' rx='3' fill='%230b0d0f'/%3E%3Cpath d='M3.5 11.5L6.5 7.5L9.5 9.5L12.5 4.5' fill='none' stroke='%23d6b277' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
<style>
/* One token set for both themes: light-dark() follows color-scheme, which data-theme can force. */
:root {
  color-scheme: light dark;
  --bg: light-dark(#F6F4EF, #0c0e10);
  --bar: light-dark(#EFECE5, #11141a);
  --surface: light-dark(#FCFBF8, #13171b);
  --surface-2: light-dark(#ECE8DF, #1b2026);
  --hover: light-dark(#EAE5DA, #1a1f24);
  --ink: light-dark(#1B1916, #ede7db);
  --ink-2: light-dark(#49443C, #c2bbae);
  --ink-3: light-dark(#5E584D, #9b9589);
  --line: light-dark(#DCD6C9, #252b31);
  --line-strong: light-dark(#A79F90, #465057);
  --track: light-dark(#DFD9CC, #262d34);
  --brass: light-dark(#7C511C, #d6b277);
  --brass-bg: light-dark(#EFE4D2, #2a251c);
  --on-brass: light-dark(#FFFDF8, #14110b);
  --sage: light-dark(#235737, #8fd1a1);
  --sage-bg: light-dark(#DFEBE2, #1a2a20);
  --teal: light-dark(#1D5C54, #7cc5ba);
  --amber: light-dark(#97400A, #f29d4b);
  --amber-bg: light-dark(#FAE8D6, #2e2116);
  --red: light-dark(#992B1D, #ee8279);
  --red-bg: light-dark(#F7DFDA, #321b19);
  --on-red: light-dark(#FFFDF8, #1d0c0b);
  --bar-done: light-dark(#4A6B55, #6fa07e);
  --bar-out: light-dark(#8FA596, #3f5a48);
  --bar-proof: light-dark(#C97A22, #e09b43);
  --shadow: light-dark(rgba(15, 13, 10, .18), rgba(0, 0, 0, .6));
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif;
  --serif: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif;
  --mono: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace;
  --ease: cubic-bezier(.23, 1, .32, 1);
  --pad: 28px;
  --topbar: 56px;
}
:root[data-theme="dark"] { color-scheme: dark; }
:root[data-theme="light"] { color-scheme: light; }

*, *::before, *::after { box-sizing: border-box; }
html { -webkit-font-smoothing: antialiased; text-size-adjust: 100%; scrollbar-color: var(--line-strong) transparent; scrollbar-gutter: stable; }
::selection { background: var(--brass); color: var(--on-brass); }
body { margin: 0; background: var(--bg); color: var(--ink); font: 14px/1.5 var(--sans); font-variant-numeric: tabular-nums; }
h1, h2, h3, p, ul, ol, dl, dd, figure { margin: 0; padding: 0; }
ul, ol { list-style: none; }
h1, h2, h3 { text-wrap: balance; }
p { text-wrap: pretty; }
a { color: inherit; text-underline-offset: 3px; text-decoration-thickness: 1px; }
button { font: inherit; color: inherit; }
[hidden] { display: none !important; }
:focus-visible { outline: 2px solid var(--brass); outline-offset: 2px; border-radius: 4px; }
main:focus { outline: none; }
code { font: .92em var(--mono); overflow-wrap: anywhere; }
svg.i { width: 16px; height: 16px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }
.skip-link { position: absolute; left: -9999px; top: 8px; z-index: 50; padding: 8px 14px; border-radius: 6px; background: var(--brass); color: var(--on-brass); font-weight: 600; text-decoration: none; }
.skip-link:focus { left: 14px; }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.q { color: var(--ink-2); }
.m { color: var(--ink-3); }
.s { font-size: 13px; }
.t-sage { color: var(--sage); }
.t-amber { color: var(--amber); }
.t-red { color: var(--red); }
.t-brass { color: var(--brass); }
.r { text-align: right; }
.nowrap { white-space: nowrap; }
.wrap { max-width: 1400px; margin: 0 auto; padding-inline: max(var(--pad), env(safe-area-inset-left)) max(var(--pad), env(safe-area-inset-right)); }

/* Top bar */
.topbar { position: sticky; top: 0; z-index: 20; background: var(--bar); border-bottom: 1px solid var(--line); }
.topbar .wrap { min-height: var(--topbar); display: flex; align-items: center; gap: 8px 28px; }
.brand { font: 600 18px/1 var(--serif); letter-spacing: -.01em; white-space: nowrap; }
.nav { display: flex; gap: 4px; align-self: stretch; }
.nav a { position: relative; display: flex; align-items: center; padding: 0 12px; color: var(--ink-2); font-weight: 500; text-decoration: none; white-space: nowrap; }
.nav a[aria-current="page"] { color: var(--ink); }
.nav a[aria-current="page"]::after { content: ""; position: absolute; inset: auto 12px -1px; height: 2px; background: var(--brass); }
.tools { margin-left: auto; display: flex; align-items: center; gap: 4px; }
.fresh { display: inline-flex; align-items: center; gap: 7px; margin-right: 8px; min-width: 122px; justify-content: flex-end; font-size: 13px; color: var(--ink-3); white-space: nowrap; }
.icon-btn { display: inline-grid; place-items: center; width: 36px; height: 36px; padding: 0; border: 0; border-radius: 8px; background: none; color: var(--ink-2); cursor: pointer; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--sage); flex: none; display: inline-block; }
.dot.amber { background: var(--amber); }
.dot.red { background: var(--red); }
.dot.off { background: none; border: 1.5px solid var(--ink-3); }

/* Controls */
.btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 34px; padding: 0 12px; border-radius: 8px; border: 1px solid var(--line-strong); background: none; color: var(--ink); font-size: 13px; font-weight: 500; text-decoration: none; white-space: nowrap; cursor: pointer; }
.btn.primary { background: var(--red); border-color: transparent; color: var(--on-red); }
.btn:disabled { opacity: .6; cursor: wait; }
.link { border: 0; background: none; padding: 0; color: var(--brass); font-size: 13px; font-weight: 500; cursor: pointer; text-decoration: none; }
.seg { display: inline-flex; border: 1px solid var(--line-strong); border-radius: 8px; overflow: hidden; }
.seg button { border: 0; background: none; min-height: 30px; padding: 0 12px; font-size: 13px; color: var(--ink-2); cursor: pointer; }
.seg button + button { border-left: 1px solid var(--line-strong); }
.seg button[aria-pressed="true"] { background: var(--surface-2); color: var(--ink); font-weight: 600; }
.seg button:focus-visible { outline-offset: -3px; }
.field { min-height: 34px; padding: 0 12px; border-radius: 8px; border: 1px solid var(--line-strong); background: var(--surface); color: var(--ink); font: 400 14px/1.2 var(--sans); width: min(280px, 100%); caret-color: var(--brass); }
.field::placeholder, .cmdk input::placeholder { color: var(--ink-3); opacity: 1; }
@media (hover: hover) {
  .nav a:hover, .icon-btn:hover { color: var(--ink); }
  .icon-btn:hover, .btn:not(.primary):hover, .seg button:hover { background: var(--hover); }
  .link:hover { text-decoration: underline; }
  .row-btn:hover, tr.click:hover { background: var(--hover); }
}

/* Status: large on Now, one line everywhere else */
.status { padding: 26px 0 24px; border-bottom: 1px solid var(--line); }
.status h1 { font: 600 28px/1.15 var(--serif); letter-spacing: -.015em; }
.status .top { display: flex; align-items: baseline; gap: 12px; }
.status .top .dot { width: 11px; height: 11px; transform: translateY(-2px); }
.status .line { margin-top: 6px; color: var(--ink-2); font-size: 15px; }
.status .time { margin-top: 16px; }
.status.slim { padding: 11px 0; font-size: 13px; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.status.slim strong { font-weight: 600; }
.bar { height: 6px; border-radius: 3px; background: var(--track); position: relative; }
.bar > i { display: block; height: 100%; border-radius: 3px; background: var(--teal); }
.bar > i.warn { background: var(--amber); }
.bar > i.bad { background: var(--red); }
.bar > i.run { background: var(--brass); }
.bar > b { position: absolute; top: -3px; bottom: -3px; width: 2px; background: var(--ink-2); }
.asks { margin-top: 18px; border-radius: 12px; background: var(--red-bg); padding: 4px 18px; }
.asks.warning { background: var(--amber-bg); }
.asks li { display: flex; align-items: center; justify-content: space-between; gap: 10px 20px; flex-wrap: wrap; padding: 13px 0; }
.asks li + li { border-top: 1px solid var(--line-strong); }
.asks strong { font-size: 15px; }
.acts { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.note { display: flex; align-items: center; justify-content: space-between; gap: 10px 16px; flex-wrap: wrap; margin-top: 14px; padding: 9px 14px; border-radius: 10px; background: var(--amber-bg); font-size: 13px; }

/* Page grid */
.cols { display: grid; grid-template-columns: minmax(0, 1fr) 340px; column-gap: 48px; align-items: start; }
.cols > .side { grid-column: 2; grid-row: 1 / span 2; }
.cols > .main { grid-column: 1; }
.halves { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 48px; }
.thirds { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 24px 36px; }
.sec { padding: 28px 0; min-width: 0; scroll-margin-top: var(--topbar); }
.sec + .sec, .rule, .halves + .sec { border-top: 1px solid var(--line); }
.halves > .sec + .sec { border-top: 0; }
.head { display: flex; align-items: baseline; justify-content: space-between; gap: 6px 16px; flex-wrap: wrap; margin-bottom: 14px; }
.head h2, .side h2 { font: 600 19px/1.25 var(--serif); letter-spacing: -.01em; }
.head p { flex-basis: 100%; color: var(--ink-2); }
.page-title { padding: 26px 0 0; }
.page-title h1 { font: 600 28px/1.15 var(--serif); letter-spacing: -.015em; }
.page-title p { margin-top: 6px; color: var(--ink-2); font-size: 15px; max-width: 80ch; }
.empty { color: var(--ink-3); }
.err { padding: 12px 14px; border-radius: 10px; background: var(--red-bg); }

/* Rows used for workers, finds, watch items */
.rows > li + li { border-top: 1px solid var(--line); }
.row-btn { display: grid; gap: 2px 16px; width: calc(100% + 20px); margin: 0 -10px; padding: 11px 10px; border: 0; background: none; text-align: left; cursor: pointer; border-radius: 8px; }
.work { grid-template-columns: minmax(0, 1fr) 130px 92px 56px; align-items: baseline; }
.work .t { font-weight: 600; overflow-wrap: anywhere; }
.work .ln { grid-row: 1 / span 2; grid-column: 2; }
.work .d { grid-column: 1; color: var(--ink-3); font-size: 13px; overflow-wrap: anywhere; }
.done-list { margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--line); }
.done-list h3, .sub-h { font-size: 13px; font-weight: 600; color: var(--ink-2); margin-bottom: 6px; }
.done-list li { display: flex; justify-content: space-between; gap: 16px; padding: 4px 0; font-size: 13px; color: var(--ink-2); }
.find p { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; max-width: 74ch; }
.find .meta { display: flex; gap: 10px; color: var(--ink-3); font-size: 13px; }
.find .meta b { color: var(--brass); font-weight: 600; }
.watch li { padding: 12px 0; }
.watch .t { font-weight: 600; display: flex; gap: 9px; align-items: baseline; }
.watch .t .dot { transform: translateY(-1px); }
.watch p { color: var(--ink-2); font-size: 13px; margin: 2px 0 0 17px; }
.watch .bar { margin: 8px 0 2px 17px; }
.facts > div { display: flex; justify-content: space-between; gap: 16px; padding: 7px 0; }
.facts > div + div { border-top: 1px solid var(--line); }
.facts dt { color: var(--ink-2); }
.facts dd { font-weight: 600; text-align: right; }
.side .sec:first-child { padding-top: 28px; }

/* Tables */
.scroll { overflow-x: auto; }
table.tbl { width: 100%; border-collapse: collapse; }
.tbl th { text-align: left; font-size: 13px; font-weight: 500; color: var(--ink-3); padding: 0 16px 8px 0; border-bottom: 1px solid var(--line-strong); white-space: nowrap; }
.tbl td { padding: 11px 16px 11px 0; border-bottom: 1px solid var(--line); vertical-align: top; }
.tbl tr:last-child td { border-bottom: 0; }
.tbl th:last-child, .tbl td:last-child { padding-right: 0; }
.tbl .r { text-align: right; }
.tbl.mid td { vertical-align: middle; }
tr.click { cursor: pointer; }
.name-btn { border: 0; background: none; padding: 0; font-weight: 600; text-align: left; cursor: pointer; }

/* Family lines */
.legend { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 13px; color: var(--ink-2); }
.legend span { display: inline-flex; align-items: center; gap: 7px; }
.sw { width: 14px; height: 10px; border-radius: 3px; flex: none; }
.c-done { background: var(--bar-done); }
.c-out { background: var(--bar-out); }
.c-proof { background: var(--bar-proof); }
.c-open { background: var(--track); }
.group { margin-top: 26px; }
.group > h3 { display: flex; justify-content: space-between; gap: 16px; font-size: 15px; font-weight: 600; padding-bottom: 8px; border-bottom: 1px solid var(--line-strong); }
.group > h3 span { font-weight: 400; font-size: 13px; color: var(--ink-3); }
.lgrid { display: grid; grid-template-columns: minmax(150px, 1.1fr) minmax(140px, 1.5fr) 62px 62px 104px minmax(150px, 1fr); gap: 4px 20px; align-items: center; }
.lhead { font-size: 13px; color: var(--ink-3); padding: 22px 0 0; margin-bottom: -18px; }
.lrow { border-bottom: 1px solid var(--line); border-radius: 0; }
.lrow .n { font-weight: 600; }
.stack { display: flex; gap: 1px; height: 12px; border-radius: 3px; overflow: hidden; background: var(--track); }
.stack i { height: 100%; }
.reach { position: relative; height: 18px; }
.reach i { position: absolute; top: 8px; height: 3px; right: 0; background: var(--line-strong); border-radius: 2px; }
.reach b { position: absolute; top: 0; font-weight: 500; font-size: 13px; line-height: 18px; padding-right: 6px; background: var(--bg); }
.row-btn:hover .reach b { background: transparent; }
details > summary { cursor: pointer; list-style: none; display: inline-flex; align-items: center; gap: 6px; padding: 10px 0; font-size: 13px; color: var(--ink-2); }
details > summary::-webkit-details-marker { display: none; }
details > summary svg.i { width: 14px; height: 14px; }
details[open] > summary svg.i { transform: rotate(90deg); }
.waffle { display: grid; grid-template-columns: repeat(16, 1fr); gap: 4px; margin: 14px 0; max-width: 320px; }
.waffle i { aspect-ratio: 1; border-radius: 3px; background: var(--track); }
.waffle i.on { background: var(--brass); }
.big { font-size: 24px; line-height: 1.2; font-weight: 600; letter-spacing: -.02em; }
.chart { display: block; width: 100%; overflow: visible; }
.chart text { font-family: var(--sans); font-size: 12px; fill: var(--ink-3); }
.chart .lbl { fill: var(--ink-2); }
.hit { cursor: pointer; }
.hit:focus-visible { outline: none; stroke: var(--brass); stroke-width: 2; }
.readout { min-height: 21px; margin-top: 10px; font-size: 13px; color: var(--ink-2); overflow-wrap: anywhere; }
.days { display: flex; gap: 5px; align-items: flex-end; margin-top: 16px; }
.days div { flex: 1; min-width: 0; text-align: center; font-size: 12px; color: var(--ink-3); }
.days u { display: flex; align-items: flex-end; height: 56px; margin-bottom: 4px; border-radius: 4px; background: var(--track); overflow: hidden; text-decoration: none; }
.days .future u { background: none; border: 1px dashed var(--line-strong); }
.days u i { width: 100%; background: var(--teal); }
.days .full u i { background: var(--amber); }
.days .today { color: var(--ink); font-weight: 600; }

/* Runs */
.runs { display: grid; grid-template-columns: 260px minmax(0, 1fr); column-gap: 48px; align-items: start; }
.run-list { position: sticky; top: var(--topbar); max-height: calc(100vh - var(--topbar)); overflow-y: auto; padding: 28px 10px 28px 0; }
.run-list h2 { font: 600 19px/1.25 var(--serif); margin-bottom: 10px; }
.run-item { display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: 0 12px; align-items: center; width: 100%; padding: 9px 10px; border: 0; border-radius: 8px; background: none; text-align: left; cursor: pointer; }
.run-item[aria-current="true"] { background: var(--surface-2); }
.run-item .g { font: 600 17px/1 var(--serif); text-align: center; color: var(--ink-3); }
.run-item .id { font-size: 13px; color: var(--ink-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.g.sage { color: var(--sage) !important; }
.g.amber { color: var(--amber) !important; }
.tally { display: grid; grid-template-columns: repeat(auto-fit, minmax(128px, 1fr)); gap: 18px 24px; }
.tally div { display: flex; flex-direction: column-reverse; justify-content: flex-end; }
.tally dt { font-size: 13px; color: var(--ink-2); }
.story { padding: 12px 0; max-width: 86ch; }
.story + .story { border-top: 1px solid var(--line); }
.people li { display: grid; grid-template-columns: minmax(0, 1.4fr) 110px minmax(0, 1.4fr); gap: 2px 16px; padding: 8px 0; border-top: 1px solid var(--line); }
.md { max-width: 86ch; }
.md > * + * { margin-top: 10px; }
.md h3 { font: 600 17px/1.3 var(--serif); margin-top: 20px; }
.md ul, .md ol { padding-left: 20px; }
.md ul { list-style: disc; }
.md ol { list-style: decimal; }
.md hr { border: 0; border-top: 1px solid var(--line); }
.md pre { font: 13px/1.45 var(--mono); overflow-x: auto; padding: 12px; background: var(--surface-2); border-radius: 8px; }
.md table { border-collapse: collapse; font-size: 13px; }
.md th, .md td { text-align: left; vertical-align: top; padding: 6px 14px 6px 0; border-bottom: 1px solid var(--line); }
.more { display: flex; align-items: center; gap: 16px; padding-top: 14px; font-size: 13px; color: var(--ink-3); }

/* Detail drawer and search are native dialogs: focus trap, Escape and focus return come free */
dialog { color: var(--ink); background: var(--surface); border: 1px solid var(--line-strong); padding: 0; }
dialog::backdrop { background: rgba(0, 0, 0, .5); }
dialog.drawer { position: fixed; inset: 0 0 0 auto; margin: 0; width: min(480px, 100vw); height: 100dvh; max-height: none; max-width: none; border-width: 0 0 0 1px; box-shadow: -14px 0 40px var(--shadow); overscroll-behavior: contain; }
dialog.drawer[open] { transition: transform 200ms var(--ease); }
@starting-style { dialog.drawer[open] { transform: translateX(28px); } }
.d-head { position: sticky; top: 0; display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; padding: 18px 22px 14px; background: var(--surface); border-bottom: 1px solid var(--line); }
.d-head h2 { font: 600 20px/1.25 var(--serif); overflow-wrap: anywhere; }
.d-body { padding: 18px 22px 32px; display: grid; gap: 22px; }
.d-body .facts dd { overflow-wrap: anywhere; }
dialog.cmdk { width: min(580px, 94vw); border-radius: 14px; box-shadow: 0 24px 64px var(--shadow); margin-top: 12vh; overflow: hidden; }
.cmdk-top { display: flex; align-items: center; gap: 10px; padding: 6px 16px; border-bottom: 1px solid var(--line); }
.cmdk input { flex: 1; min-width: 0; min-height: 44px; border: 0; background: none; color: var(--ink); font: 400 16px/1.3 var(--sans); outline: none; caret-color: var(--brass); }
.cmdk-list { max-height: 50vh; overflow-y: auto; padding: 8px; }
.cmdk-item { display: flex; justify-content: space-between; gap: 16px; width: 100%; padding: 9px 10px; border: 0; border-radius: 8px; background: none; text-align: left; cursor: pointer; }
.cmdk-item[aria-selected="true"] { background: var(--surface-2); }
.cmdk-foot { padding: 9px 16px; border-top: 1px solid var(--line); font-size: 13px; color: var(--ink-3); }

.skel { padding: 28px 0; display: grid; gap: 12px; }
.skel i { height: 14px; border-radius: 6px; background: var(--surface-2); width: 70%; }
.skel i:first-child { height: 26px; width: 36%; }
.skel i:last-child { width: 48%; }

@media (max-width: 1080px) {
  :root { --pad: 22px; }
  .cols { grid-template-columns: minmax(0, 1fr); }
  .cols > .side, .cols > .main { grid-column: 1; grid-row: auto; }
  .cols > .main ~ .main, .cols > .side { border-top: 1px solid var(--line); }
  .cols > .side { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 40px; }
  .cols > .side .sec { border-top: 0; }
  .thirds { grid-template-columns: minmax(0, 1fr); }
  .runs { grid-template-columns: 210px minmax(0, 1fr); column-gap: 28px; }
  .lgrid { grid-template-columns: minmax(130px, 1.1fr) minmax(110px, 1.4fr) 50px 50px 90px minmax(120px, 1fr); column-gap: 14px; }
}
@media (max-width: 760px) {
  :root { --pad: 16px; }
  .topbar { position: static; }
  .topbar .wrap { flex-wrap: wrap; padding-top: 6px; gap: 0 10px; }
  .tools { flex: 1; min-width: 0; justify-content: flex-end; gap: 0; }
  #pause { display: none; }
  .nav { order: 3; width: 100%; justify-content: space-between; gap: 0; height: 44px; }
  .nav a { padding: 0 8px; }
  .nav a:first-child { padding-left: 0; }
  .nav a[aria-current="page"]::after { inset-inline: 8px; }
  .nav a:first-child[aria-current="page"]::after { left: 0; }
  .fresh { min-width: 0; margin-right: 2px; overflow: hidden; }
  .icon-btn { width: 40px; height: 40px; }
  .status h1, .page-title h1 { font-size: 24px; }
  .status .line, .page-title p { font-size: 14px; }
  .halves, .cols > .side { grid-template-columns: minmax(0, 1fr); }
  .halves > .sec + .sec, .cols > .side .sec + .sec { border-top: 1px solid var(--line); }
  .sec, .side .sec:first-child { padding: 22px 0; }
  .work { grid-template-columns: minmax(0, 1fr) auto; }
  .work .d { grid-column: 1 / -1; }
  .work .ln, .work .by { display: none; }
  .lhead { display: none; }
  .lgrid { grid-template-columns: minmax(0, 1fr) auto auto; gap: 6px 14px; }
  .lgrid .barcell { grid-column: 1 / -1; grid-row: 2; }
  .lgrid .anc, .lgrid .reach { display: none; }
  .lgrid [data-l]::after { content: " " attr(data-l); color: var(--ink-3); font-weight: 400; font-size: 13px; }
  .runs { grid-template-columns: minmax(0, 1fr); }
  .run-list { position: static; max-height: 236px; padding: 22px 0 14px; border-bottom: 1px solid var(--line); }
  .people li { grid-template-columns: minmax(0, 1fr) auto; }
  .people li > :nth-child(3) { grid-column: 1 / -1; }
  .stackable thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .stackable tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 16px; padding: 14px 0; border-bottom: 1px solid var(--line); }
  .stackable tr:last-child { border-bottom: 0; }
  .stackable td, .stackable td.r { padding: 0; border: 0; text-align: left; }
  .stackable td:first-child { grid-column: 1 / -1; }
  .stackable td[data-l]::before { content: attr(data-l); display: block; font-size: 12px; color: var(--ink-3); }
}
@media (prefers-reduced-motion: reduce) { dialog.drawer[open] { transition: none; } }
.stackable td.years { padding-left: 40px; }
@media (max-width: 760px) { .stackable td.years { padding-left: 0; } .stackable td.wide { grid-column: 1 / -1; } }
</style>
</head>
<body>
<a class="skip-link" href="#main">Skip to main content</a>
<header class="topbar"><div class="wrap">
  <span class="brand">Research Ops</span>
  <nav class="nav" id="nav" aria-label="Main">
    <a href="/#now" data-view="now" aria-current="page">Now</a>
    <a href="/#lines" data-view="lines">Family lines</a>
    <a href="/results" data-view="runs">Runs</a>
    <a href="/#system" data-view="system">System</a>
  </nav>
  <div class="tools">
    <span class="fresh"><span class="dot off" id="dot" aria-hidden="true"></span><span id="fresh">Connecting…</span></span>
    <button type="button" class="icon-btn" id="cmdk-btn" title="Search (⌘K)" aria-label="Search"><svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="M7 12a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM14 14l-3.2-3.2"/></svg></button>
    <button type="button" class="icon-btn" id="refresh" title="Refresh now (R)" aria-label="Refresh now"><svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 1.8v3h-3"/></svg></button>
    <button type="button" class="icon-btn" id="pause"></button>
    <button type="button" class="icon-btn" id="theme-btn"></button>
  </div>
</div></header>

<div class="wrap">
  <div id="offline" class="note" role="status" hidden><span id="offline-text"></span><button type="button" class="btn" id="offline-retry">Try again</button></div>
  <p class="sr" id="announce" aria-live="polite"></p>
  <div id="feed-notice"></div>
  <div id="status-head"></div>
  <main id="main" tabindex="-1">
    <div id="view-now"><div class="skel"><i></i><i></i><i></i></div></div>
    <div id="view-lines" hidden><div class="skel"><i></i><i></i><i></i></div></div>
    <div id="view-runs" hidden><div class="skel"><i></i><i></i><i></i></div></div>
    <div id="view-system" hidden><div class="skel"><i></i><i></i><i></i></div></div>
  </main>
</div>

<dialog class="drawer" id="drawer" aria-labelledby="drawer-title"></dialog>

<dialog class="cmdk" id="cmdk-dialog" aria-label="Search">
  <div class="cmdk-top">
    <svg class="i m" viewBox="0 0 16 16" aria-hidden="true"><path d="M7 12a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM14 14l-3.2-3.2"/></svg>
    <input id="cmdk-input" type="search" role="combobox" aria-expanded="true" aria-controls="cmdk-list" aria-label="Search" autocomplete="off" spellcheck="false" placeholder="Find a line, site, worker or run">
  </div>
  <div class="cmdk-list" id="cmdk-list" role="listbox" aria-label="Results"></div>
  <p class="cmdk-foot">↑ ↓ to move, Enter to open, Esc to close. Keys 1 to 4 switch tabs.</p>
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
  if (/^(antigravity|agy|antigravity_browser|built-?in)$/i.test(s)) return 'the Antigravity browser pane (Gemini)';
  if (/^codex([ _-]?chrome)?$/i.test(s)) return 'the Codex Chrome profile';
  if (/^(claude|desktop([ _-]?chrome)?|chrome|mcp)$/i.test(s)) return 'your regular Chrome (used by Claude)';
  return cap(s);
}
function ownerCompact(v, fullLabel) {
  const raw = String(fullLabel || ownerFull(v) || '');
  if (/antigravity/i.test(raw)) return { short: 'Antigravity pane', note: 'Gemini' };
  if (/codex/i.test(raw)) return { short: 'Codex Chrome', note: '' };
  if (/regular chrome/i.test(raw)) return { short: 'Your Chrome', note: 'Claude' };
  return { short: cap(raw) || 'Browser', note: '' };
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

/* ---------- State & routing: Now (/), Family lines (#lines), Runs (/results), System (#system) ---------- */
const VIEWS = ['now', 'lines', 'runs', 'system'];
const OLD_HASH = { today: 'now', ops: 'system', explore: 'lines' };
const feed = () => ({ okAt: 0, stamp: '', error: '', seq: 0, ctl: null, inflight: null });
const state = {
  view: 'now',
  run: null, // run picked on the Runs page; null follows the current run
  drawer: null, // { type: 'worker' | 'site' | 'line' | 'note', id }
  swimHours: 12,
  trendScope: 'runs',
  velCohort: 'all',
  world: null,
  chartTip: '',
  swimTip: '',
  status: null, viz: null, vizVersion: null,
  results: null, resultsFor: null,
  deltaFilter: '', upgradeLimit: UPGRADE_PAGE, deltaLimit: DELTA_PAGE, storyAll: false,
  detailsOpen: {}, ackState: {}, notice: '',
  feeds: { status: feed(), viz: feed(), results: feed() },
  query: '', queryIdx: 0,
  paused: false, said: '',
  theme: readPref('ops_theme', 'auto')
};
const skel = h`<div class="skel"><i></i><i></i><i></i></div>`;

function parseHash() {
  const parts = (location.hash || '').replace(/^#/, '').split('&');
  const v = OLD_HASH[parts[0]] || parts[0];
  state.view = location.pathname.replace(/\/+$/, '') === '/results' ? 'runs' : ['now', 'lines', 'system'].includes(v) ? v : 'now';
  const line = parts.find(p => p.startsWith('line='));
  if (line) { try { state.drawer = { type: 'line', id: decodeURIComponent(line.slice(5)) }; } catch (e) { /* malformed link */ } }
}
function parseResultsQuery() {
  const sp = new URLSearchParams(location.search || '');
  state.run = sp.get('run') || null;
  state.deltaFilter = sp.get('q') || '';
}
function currentUrl() {
  if (state.view === 'runs') {
    const sp = new URLSearchParams();
    if (state.run) sp.set('run', state.run);
    if (state.deltaFilter.trim()) sp.set('q', state.deltaFilter.trim());
    return '/results' + (sp.toString() ? '?' + sp : '');
  }
  const line = state.drawer && state.drawer.type === 'line' ? '&line=' + encodeURIComponent(state.drawer.id) : '';
  return '/' + (state.view === 'now' && !line ? '' : '#' + state.view + line);
}
function syncUrl(push) {
  const url = currentUrl();
  if (location.pathname + location.search + location.hash !== url) history[push ? 'pushState' : 'replaceState'](null, '', url);
}
function syncNav() {
  for (const a of $('nav').querySelectorAll('a')) {
    if (a.dataset.view === state.view) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  for (const v of VIEWS) $('view-' + v).hidden = v !== state.view;
}
function go(view, opts) {
  const o = opts || {};
  state.view = view;
  if ('run' in o) { state.run = o.run; state.upgradeLimit = UPGRADE_PAGE; state.deltaLimit = DELTA_PAGE; state.storyAll = false; state.deltaFilter = ''; }
  syncUrl(true);
  syncNav();
  renderAll();
  if (view === 'runs') { load(true); loadResults(true); }
  const target = o.section && document.querySelector(`[data-key="${o.section}"]`);
  if (target) target.scrollIntoView({ block: 'start' }); else if (!o.stay) window.scrollTo(0, 0);
}

/* ---------- Plain-language labels ---------- */
const SITE_WORDS = { ancestry: 'Ancestry', anc: 'Ancestry', archion: 'Archion', matricula: 'Matricula', mat: 'Matricula', familysearch: 'FamilySearch', fs: 'FamilySearch', newspapers: 'Newspapers.com', news: 'Newspapers.com', antenati: 'Antenati', szwa: 'Szukaj w Archiwach' };
const siteOf = unit => SITE_WORDS[String(unit || '').split(/[:/.-]/)[0].toLowerCase()] || '';
function prettySlug(raw) {
  let s = String(raw || '').trim();
  const runId = String(obj(state.status && state.status.run).run_id || '');
  s = s.replace(/^((claude|codex|gemini|antigravity|agy|verify)-)+/i, '');
  if (runId && s.startsWith(runId)) s = s.slice(runId.length);
  const toks = s.split(/[-_:\s]+/).filter(t => t && !/^(w?\d+|w\d+\w*|cl|cx|gem|agy|ceil\d*)$/i.test(t));
  const site = toks.length && SITE_WORDS[toks[0].toLowerCase()];
  const rest = (site ? toks.slice(1) : toks).join(' ');
  const nice = rest.split(' ').map(w => (/^[a-z]{3,}$/.test(w) ? cap(w) : w)).join(' ');
  return [site, nice].filter(Boolean).join(': ') || String(raw || '');
}
function describe(t) {
  const who = t.person_name || '', task = cleanTaskLabel(t.task).text;
  if (t.role === 'verifier' || t.plane === 4) {
    return { title: 'Second reading: ' + (who || prettySlug(task.replace(/^blind verifying\s+/i, ''))), detail: 'Checking finished work independently' };
  }
  if (t.role === 'browser') {
    const site = t.portal || siteOf(t.unit || task) || 'Browser';
    const unit = String(t.unit || '').replace(/^[a-z.]+:/i, '').replace(/[:_-]+/g, ' ').trim();
    return { title: site + ': ' + (who || (unit && cap(unit)) || prettySlug(t.run_id) || 'browsing'), detail: ['Searching in the browser', t.planned_queries && 'up to ' + int(t.planned_queries) + ' lookups'].filter(Boolean).join(', ') };
  }
  if (/CLI research worker$/.test(task)) return { title: 'Open-archive research', detail: 'Free archives, no browser' };
  return { title: who ? 'Researching ' + who : /[-_:]/.test(task) && !/\s/.test(task) ? prettySlug(task) : task, detail: 'Free archives, no browser' };
}
const STAGES = { integrated: 'Added to the tree', verified: 'Checked', qualified: 'Checked', staged: 'Ready to check', writing: 'Being written up', done: 'Finished', failed: 'Failed' };
const siteTone = s => {
  s = String(s || '').toLowerCase();
  if (/auth_expired|login_expired/.test(s)) return 'red';
  if (/turnstile|bot|cooldown|rate|429|block|recheck|down/.test(s)) return 'amber';
  return /^(ok|healthy|active)$/.test(s) ? 'sage' : 'off';
};
const siteLabel = p => (siteTone(p.status) === 'sage' ? 'Working' : p.status_label || p.status || 'Unknown');
const gradeTone = g => (/^A|^B\+?$/i.test(g) ? 'sage' : /^(B-|[CDF])/i.test(g) ? 'amber' : '');
const dot = tone => h`<span class="dot ${tone === 'sage' ? '' : tone}" aria-hidden="true"></span>`;
const bar = (value, tone, ticks) => h`<div class="bar"><i class="${tone || ''}" style="width:${Math.max(0, Math.min(100, value)).toFixed(1)}%"></i>${(ticks || []).map(t => h`<b style="left:${t}%"></b>`)}</div>`;
const facts = rows => h`<dl class="facts">${rows.filter(Boolean).map(([k, v]) => h`<div><dt>${k}</dt><dd>${v}</dd></div>`)}</dl>`;
const allLines = () => { const l = obj(state.viz && state.viz.lineage); return [...list(l.bio_lines), ...list(l.priority_lines)]; };
const lineName = id => { const l = allLines().find(x => x.id === id); return l ? l.short_name || l.name : ''; };
const seg = (attr, current, opts) => h`<div class="seg">${opts.map(([v, label]) => h`<button type="button" ${new Safe(attr)}="${v}" aria-pressed="${String(current) === String(v) ? 'true' : 'false'}">${label}</button>`)}</div>`;

/* ---------- Status header ---------- */
function runSentence(r) {
  if (!r.active) return r.run_id ? `Last run, ${r.run_id}, ${r.finished ? 'has finished' : 'is idle'}.` : 'No run has been recorded yet.';
  const rem = num(r.remaining_minutes), age = num(r.last_activity_age_minutes);
  return [
    num(r.wave) > 0 ? `Running wave ${int(r.wave)}` : 'Running',
    r.elapsed_minutes != null && `${dur(r.elapsed_minutes)} in`,
    r.clock_mode === 'timed' && rem !== null && (rem < 0 ? `${dur(rem)} past its planned end` : `${dur(rem)} left`) + (r.planned_end_local_label ? ` (${rem < 0 ? 'planned for' : 'ends'} ${r.planned_end_local_label})` : ''),
    age !== null && `last activity ${dur(age)} ago`
  ].filter(Boolean).join(', ') + '.';
}
function renderAsk(it) {
  const url = safeUrl(it.url), signIn = /auth|login|sign/i.test(it.kind || '');
  const ackKey = `${it.origin}|${it.owner || ''}`, ack = it.origin ? state.ackState[ackKey] : null;
  return h`<li data-key="ask-${it.kind}-${it.title}-${it.owner || ''}"><div><strong>${it.title || 'Needs a look'}</strong>${it.detail && h`<p class="s q">${it.detail}</p>`}${it.owner_label && h`<p class="s m">Use ${it.owner_label}</p>`}</div>
    <div class="acts">${signIn && it.origin && h`<button type="button" class="btn" data-ack-signin="${ackKey}" ${ack === 'saving' ? h`disabled` : ''}>${ack === 'saving' ? 'Saving…' : ack === 'error' ? 'Could not save, try again' : 'I signed in'}</button>`}${url && h`<a class="btn ${it.severity === 'action' ? 'primary' : ''}" href="${url}" target="_blank" rel="noopener">${signIn ? 'Sign in at ' : 'Open '}${new URL(url).hostname.replace(/^www\./, '')}${icon('ext')}</a>`}</div></li>`;
}
function renderStatusHead(st) {
  if (!st) return h``;
  const b = obj(st.banner), r = obj(st.run);
  const items = list(b.items).filter(i => i.severity !== 'info');
  const asks = items.filter(i => i.severity === 'action'), warns = items.filter(i => i.severity !== 'action');
  const tone = asks.length ? 'red' : warns.length ? 'amber' : b.state === 'all_clear' ? 'sage' : 'off';
  const title = asks.length ? (asks.length === 1 ? 'One thing needs you' : `${asks.length} things need you`)
    : warns.length ? (warns.length === 1 ? 'One warning, nothing blocked' : `${warns.length} warnings, nothing blocked`)
    : b.state === 'all_clear' ? 'Nothing needs you' : 'Status not reported';
  const box = items.length > 0 && h`<ul class="asks ${asks.length ? '' : 'warning'}">${[...asks, ...warns].map(renderAsk)}</ul>`;
  if (state.view !== 'now') {
    return h`<div class="status slim">${dot(tone)}<strong>${title}</strong><span class="q">${runSentence(r)}</span>${items.length > 0 && h`<button type="button" class="link" data-go="now">See what</button>`}</div>`;
  }
  const el = num(r.elapsed_minutes), rem = num(r.remaining_minutes);
  const timed = r.active && r.clock_mode === 'timed' && el !== null && rem !== null;
  return h`<section class="status">
    <div class="top">${dot(tone)}<h1>${title}</h1></div>
    <p class="line">${runSentence(r)}${r.next_step && h` Next: ${inline(r.next_step)}`}</p>
    ${timed && h`<div class="time" role="img" aria-label="${dur(el)} of ${dur(el + Math.max(0, rem))} elapsed">${bar((el / Math.max(1, el + Math.max(0, rem))) * 100, 'run')}</div>`}
    ${box}
  </section>`;
}
function viewFeedNotice() {
  const msgs = [state.notice];
  if (state.feeds.viz.error) msgs.push(`Charts and family lines could not refresh (${state.feeds.viz.error}).${state.feeds.viz.stamp ? ' Showing the reading from ' + state.feeds.viz.stamp + '.' : ''}`);
  if (state.view === 'runs' && state.feeds.results.error) msgs.push(`Run results could not refresh (${state.feeds.results.error}).${state.feeds.results.stamp ? ' Showing the reading from ' + state.feeds.results.stamp + '.' : ''}`);
  const text = msgs.filter(Boolean).join(' ');
  return text ? h`<div class="note" role="status"><span>${text}</span><button type="button" class="btn" data-dismiss-notice="1">Dismiss</button></div>` : h``;
}

/* ---------- NOW ---------- */
function watchItems(st, vz) {
  const out = [], q = obj(obj(st.run).queue), waiting = num(q.unintegrated_actionable), limit = num(q.actionable_limit) || 20;
  if (q.over_backpressure === true || (waiting !== null && waiting >= limit)) {
    out.push({ key: 'queue', go: 'sys-queue', title: `${int(waiting)} findings waiting to be checked`, text: `The limit is ${int(limit)}. Workers should clear these before starting new searches.` });
  }
  const run = obj(vz && vz.archion_runway);
  for (const s of list(st.subscriptions)) {
    if (!s.active || !(num(s.days_remaining) <= 10)) continue;
    const mine = /archion/i.test(s.origin || '') && num(run.today_used) !== null;
    out.push({ key: 'sub-' + s.origin, go: mine ? 'sys-pass' : 'sys-sites', title: `${s.label} ends ${day(s.expires)}`, text: `${plural(num(s.days_remaining), 'day')} left.${mine ? ` ${int(run.today_used)} page views today.` : ''}` });
  }
  for (const p of list(st.portals)) {
    const tone = siteTone(p.status), cd = num(p.cooldown_remaining_min), pace = num(p.aimd_scale);
    if (tone === 'red' || (p.status === 'auth_recheck' && !p.user_signed_in_utc)) continue; // already listed as something the owner must do
    if (tone === 'amber') out.push({ key: 'site-' + p.origin, site: p.origin, title: `${p.label}: ${siteLabel(p).toLowerCase()}`, text: cd > 0 ? `Can be checked again in ${dur(cd)}.` : 'The next wave checks it before other browser work.' });
    else if (pace && pace < 0.99) out.push({ key: 'site-' + p.origin, site: p.origin, quiet: true, title: `${p.label} slowed to ${Math.round(pace * 100)}%`, text: 'Speeds back up after clean sessions.' });
  }
  const tabled = new Set(list(st.portals).map(p => p.origin));
  for (const i of list(obj(st.banner).items)) {
    if (i.severity !== 'info' || !i.origin || (i.kind !== 'signed_out_idle' && tabled.has(i.origin))) continue;
    out.push({ key: 'note-' + i.origin, go: 'sys-sites', quiet: true, title: i.title, text: i.detail || '' });
  }
  for (const v of list(obj(st.system).providers)) {
    const u = num(v.used_pct), soft = num(v.soft_cap_pct) || 80, hard = num(v.hard_cap_pct) || 90;
    if (v.metered && u !== null && u >= soft - 10) out.push({ key: 'ai-' + v.name, go: 'sys-ai', quiet: u < soft, title: `${cap(v.name)} at ${Math.round(u)}% of its allowance`, text: `Slows at ${soft}%, stops at ${hard}%.${v.resets_at ? ' Resets ' + when(v.resets_at) + '.' : ''}` });
  }
  for (const a of list(obj(obj(obj(st.rolling_v2).queues).acquire).idle_alerts)) out.push({ key: 'idle-' + a.portal, go: 'sys-sites', quiet: true, title: `${a.portal} has been idle for ${dur(a.idle_minutes)}`, text: a.action || '' });
  return out.sort((a, b) => Number(Boolean(a.quiet)) - Number(Boolean(b.quiet)));
}
function renderWorkers(fl) {
  const threads = list(fl.threads), recent = list(fl.recent_35m);
  return h`<section class="sec main" data-key="now-work">
    <div class="head"><h2>Working now</h2><span class="s m">${threads.length ? plural(threads.length, 'worker') : ''}</span></div>
    ${threads.length ? h`<ul class="rows">${threads.map(t => {
      const d = describe(t);
      return h`<li data-key="w-${t.worker_id}"><button type="button" class="row-btn work" data-open="worker" data-id="${t.worker_id}">
        <span class="t">${d.title}</span><span class="ln s q">${t.line_label || ''}</span><span class="by s m">${cap(t.provider || 'agent')}</span><span class="r s q nowrap">${t.elapsed_minutes != null ? dur(t.elapsed_minutes) : ''}</span>
        <span class="d">${d.detail}</span></button></li>`;
    })}</ul>` : h`<p class="empty">No workers are running. ${obj(state.status.run).active ? 'The run is between waves.' : 'They appear here when a run starts.'}</p>`}
    ${recent.length > 0 && h`<div class="done-list"><h3>Finished in the last 35 minutes</h3><ul>${recent.slice(0, 6).map(r => {
      const second = /verif/i.test(r.id || '') && /^blind/i.test(r.task || '');
      return h`<li data-key="d-${r.id}" title="${r.id}"><span>${second ? 'Second reading: ' : ''}${r.person_name || prettySlug(String(r.task || r.id).replace(/^blind verifying\s+/i, ''))}</span><span class="m nowrap">${STAGES[r.stage] || cap(r.stage)}${r.age_minutes != null ? ', ' + dur(r.age_minutes) + ' ago' : ''}</span></li>`;
    })}</ul></div>`}
  </section>`;
}
function renderFinds(st, vz) {
  const notes = list(vz && vz.discoveries && vz.discoveries.notes), runId = obj(st.run).run_id;
  const mine = notes.filter(n => n.run_id === runId), shown = (mine.length ? mine : notes).slice(0, 7);
  return h`<section class="sec main" data-key="now-finds">
    <div class="head"><h2>Latest finds</h2>${shown.length > 0 && h`<a class="link" href="/results" data-go="runs" data-run="${mine.length ? '' : shown[0].run_id || ''}">${mine.length ? 'All from this run' : 'All from that run'}</a>`}
      ${!mine.length && shown.length > 0 && h`<p class="s">Nothing recorded in this run yet. These are from the run before it.</p>`}</div>
    ${!vz ? skel : shown.length ? h`<ul class="rows">${shown.map(n => {
      const lbl = n.line || lineName(n.matched_line_id);
      return h`<li data-key="n-${n.id}"><button type="button" class="row-btn find" data-open="note" data-id="${n.id}"><span class="meta">${lbl && h`<b>${lbl}</b>`}<span>${when(n.ts_utc)}</span></span><p>${inline(cleanNoteText(n.text, n.line))}</p></button></li>`;
    })}</ul>` : h`<p class="empty">Finds appear here as workers record them.</p>`}
  </section>`;
}
function renderNow(st, vz) {
  const d = obj(obj(st.run).deltas), items = watchItems(st, vz);
  const rows = [['People added', d.people_delta], ['Direct ancestors added', d.bio_ancestors_delta], ['End points confirmed', d.ceilings_delta], ['Records saved', d.originals_delta], ['Sources added', d.sources_delta], ['Portraits added', d.portraits_delta ?? d.total_portraits_delta]].filter(([, v]) => num(v) !== null);
  return h`<div class="cols">
    ${safeSection('workers', () => renderWorkers(obj(st.fleet)))}
    <aside class="side" aria-label="Limits and progress">
      <section class="sec" data-key="now-watch"><div class="head"><h2>Worth watching</h2></div>
        ${items.length ? h`<ul class="rows watch">${items.map(i => h`<li data-key="${i.key}"><div class="t">${dot(i.quiet ? 'off' : 'amber')}<button type="button" class="name-btn" ${i.site ? h`data-open="site" data-id="${i.site}"` : h`data-go="system" data-section="${i.go}"`}>${i.title}</button></div><p>${i.text}</p></li>`)}</ul>` : h`<p class="empty">Nothing is close to a limit.</p>`}
      </section>
      <section class="sec" data-key="now-deltas"><div class="head"><h2>This run so far</h2><a class="link" href="/results" data-go="runs" data-run="">Details</a></div>
        ${rows.length ? facts(rows.map(([k, v]) => [k, delta(v)])) : h`<p class="empty">No starting snapshot, so changes cannot be counted.</p>`}
      </section>
    </aside>
    ${safeSection('finds', () => renderFinds(st, vz))}
  </div>`;
}

/* ---------- FAMILY LINES ---------- */
function lineParts(ln) {
  const clamp = (v, max) => Math.max(0, Math.min(max, num(v) || 0));
  const done = clamp(ln.hard_closed_pct, 100), outp = clamp(ln.soft_exhausted_pct, 100 - done), proof = clamp(ln.needs_proof_pct, 100 - done - outp);
  return { done, out: outp, proof, open: 100 - done - outp - proof };
}
const lineBar = ln => {
  const p = lineParts(ln);
  return h`<div class="stack" role="img" aria-label="${pct(p.done)} finished, ${pct(p.out)} searched out online, ${pct(p.proof)} needs proof, ${pct(p.open)} still open">${[['c-done', p.done], ['c-out', p.out], ['c-proof', p.proof]].map(([c, v]) => v > 0 && h`<i class="${c}" style="width:${v.toFixed(2)}%"></i>`)}</div>`;
};
function renderLineRow(ln, y0) {
  const start = num(ln.ancestors_start), now = num(ln.ancestors), yr = num(ln.earliest_year), end = 1950;
  const x = yr === null ? 0 : Math.max(0, Math.min(94, ((yr - y0) / (end - y0)) * 100));
  return h`<li class="lrow" data-key="line-${ln.id}"><button type="button" class="row-btn lgrid" data-open="line" data-id="${ln.id}">
    <span><span class="n">${ln.short_name || ln.name}</span>${(ln.grandparent || ln.family_group_label) && h`<br><span class="s m">${ln.grandparent ? 'through ' + ln.grandparent : ln.family_group_label}</span>`}</span>
    <span class="barcell">${ln.unmeasured ? h`<span class="s m">New line, share measured after the next run</span>` : lineBar(ln)}</span>
    <span class="r" data-l="open">${ln.open_leaves > 0 ? h`<strong>${int(ln.open_leaves)}</strong>` : h`<span class="m">0</span>`}</span>
    <span class="r" data-l="to prove">${ln.needs_proof > 0 ? int(ln.needs_proof) : h`<span class="m">0</span>`}</span>
    <span class="r anc">${int(now)}${start !== null && now > start ? h` <span class="s t-sage">+${int(now - start)}</span>` : ''}</span>
    <span class="reach">${yr === null ? h`<span class="s m">undated</span>` : h`<i style="left:${x.toFixed(1)}%"></i><b style="${x > 55 ? `right:${(100 - x).toFixed(1)}%` : `left:${x.toFixed(1)}%`}">${yr}</b>`}</span>
  </button></li>`;
}
function renderLines(vz) {
  if (!vz) return skel;
  const lin = obj(vz.lineage), bio = list(lin.bio_lines), prio = list(lin.priority_lines), adopt = list(lin.adoptive_legal_anchors);
  const sum = (rows, k) => rows.reduce((s, x) => s + (num(x[k]) || 0), 0);
  const isDone = l => !(l.open_leaves > 0) && !(l.needs_proof > 0);
  const work = (a, b) => (b.open_leaves - a.open_leaves) || (b.needs_proof - a.needs_proof) || (b.ancestors - a.ancestors);
  const years = [...bio, ...prio].map(l => num(l.earliest_year)).filter(y => y !== null);
  const y0 = years.length ? Math.floor(Math.min(...years) / 50) * 50 : 1500;
  const persps = list(lin.perspectives).length ? list(lin.perspectives) : [...new Set(bio.map(l => l.side))].map(id => ({ id, label: cap(id) }));
  const group = (key, title, rows) => {
    const open = rows.filter(l => !isDone(l)).sort(work), done = rows.filter(isDone).sort((a, b) => b.ancestors - a.ancestors);
    if (!rows.length) return '';
    return h`<section class="group" data-key="g-${key}"><h3>${title}<span>${int(sum(rows, 'ancestors'))} ancestors, ${int(sum(rows, 'open_leaves'))} open</span></h3>
      <ul>${open.map(l => renderLineRow(l, y0))}</ul>
      ${done.length > 0 && h`<details data-key="fold-${key}" ${open.length ? '' : h`open`}><summary>${icon('chev')}${plural(done.length, 'finished line')}: ${done.map(l => l.short_name).join(', ')}</summary><ul>${done.map(l => renderLineRow(l, y0))}</ul></details>`}</section>`;
  };
  const left = bio.filter(l => !isDone(l)), po = obj(vz.portraits), elig = num(po.bio_eligible), cov = num(po.bio_covered) || 0, flat = num(po.stagnant_runs);
  const cells = elig > 160 ? 100 : elig;
  return h`<div class="page-title"><h1>Family lines</h1><p>${left.length ? `${left.length} of ${bio.length} biological lines still have work to do: ${int(sum(bio, 'open_leaves'))} open ends to search and ${int(sum(bio, 'needs_proof'))} links to prove.` : `All ${bio.length} biological lines are finished as far as online records go.`}${prio.length ? ` Step-family and in-law lines have ${int(sum(prio, 'open_leaves'))} open ends.` : ''}</p></div>
    <section class="sec" data-key="lines-ledger">
      <div class="legend"><span><i class="sw c-done"></i>Finished</span><span><i class="sw c-out"></i>Searched out online</span><span><i class="sw c-proof"></i>Needs proof</span><span><i class="sw c-open"></i>Still open</span></div>
      <div class="lgrid lhead" aria-hidden="true"><span></span><span>Share of the line</span><span class="r">Open</span><span class="r">To prove</span><span class="r">Ancestors</span><span>Reaches back to</span></div>
      ${persps.map(p => ({ p, rows: bio.filter(l => l.side === p.id) })).sort((a, b) => sum(b.rows, 'open_leaves') - sum(a.rows, 'open_leaves')).map(({ p, rows }) => group(p.id, `${p.label}’s biological lines`, rows))}
      ${group('priority', 'Step-family and in-laws', prio)}
    </section>
    ${safeSection('progress', () => renderTrends(vz))}
    <div class="halves rule">
      <section class="sec" data-key="lines-portraits"><div class="head"><h2>Portraits</h2></div>
        ${elig > 0 ? h`<p><span class="big">${int(cov)}</span> <span class="q">of ${int(elig)} close biological ancestors have a portrait</span></p>
          <div class="waffle" aria-hidden="true">${Array.from({ length: cells }, (_, i) => h`<i class="${i < Math.round((cov / elig) * cells) ? 'on' : ''}"></i>`)}</div>
          <p class="s q">${flat >= 3 ? `No new ones in the last ${int(flat)} runs.` : ''} ${int(po.total_inventory)} portraits are in the archive overall.</p>` : h`<p class="empty">No portrait count recorded.</p>`}
      </section>
      <section class="sec" data-key="lines-adoptive"><div class="head"><h2>Adoptive and legal parents</h2><p class="s">Kept apart from the biological lines above.</p></div>
        ${adopt.length ? h`<ul class="rows">${adopt.map(a => h`<li style="padding:9px 0"><strong>${a.name || a.anchor}</strong>${a.name && h`<br><span class="s q">${a.anchor}</span>`}</li>`)}</ul>` : h`<p class="empty">None recorded.</p>`}
      </section>
    </div>
    ${safeSection('places', () => renderPlaces(vz))}`;
}
const contentW = () => Math.max(280, $('main').clientWidth);

function trend(o) {
  const W = Math.round(o.w), H = 168, L = 46, R = 58, T = 12, B = 26, n = o.ts.length;
  const vals = o.series.flatMap(s => s.vals).filter(v => v !== null);
  if (vals.length < 2) return h`<p class="empty">Not enough runs yet.</p>`;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.08 || 1;
  lo = Math.max(0, lo - pad); hi = o.max ? Math.min(o.max, hi + pad) : hi + pad;
  const t0 = Math.min(...o.ts), t1 = Math.max(...o.ts), X = i => L + ((o.ts[i] - t0) / Math.max(1, t1 - t0)) * (W - L - R), Y = v => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const ends = o.series.map(s => { let i = n - 1; while (i >= 0 && s.vals[i] === null) i--; return i < 0 ? null : { s, x: X(i), y: Y(s.vals[i]), ly: Y(s.vals[i]), v: s.vals[i] }; }).filter(Boolean).sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].ly - ends[i - 1].ly < 15) ends[i].ly = ends[i - 1].ly + 15;
  return h`<svg class="chart" height="${H}" viewBox="0 0 ${W} ${H}" role="group" aria-label="${o.label}">
    ${[hi, lo].map(v => h`<line x1="${L}" x2="${W - R}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}" stroke="var(--line)"/><text x="${L - 8}" y="${(Y(v) + 4).toFixed(1)}" text-anchor="end">${o.fmt(v)}</text>`)}
    ${o.series.map(s => svgSegments(s.vals.map((v, i) => ({ v, i })), p => X(p.i), Y, p => p.v).map(pts => h`<polyline fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" points="${pts.join(' ')}"/>`))}
    ${ends.map(e => h`<circle cx="${e.x.toFixed(1)}" cy="${e.y.toFixed(1)}" r="3.5" fill="${e.s.color}"/><text class="lbl" x="${(e.x + 8).toFixed(1)}" y="${(e.ly + 4).toFixed(1)}">${o.fmt(e.v)}</text>`)}
    <text x="${L}" y="${H - 6}">${fDay.format(new Date(t0))}</text><text x="${W - R}" y="${H - 6}" text-anchor="end">${fDay.format(new Date(t1))}</text>
    ${o.ts.map((t, i) => { const a = i ? (X(i - 1) + X(i)) / 2 : L, b = i < n - 1 ? (X(i) + X(i + 1)) / 2 : W - R; return h`<rect class="${o.ids ? 'hit' : ''} tip" x="${a.toFixed(1)}" y="0" width="${Math.max(1, b - a).toFixed(1)}" height="${H - B}" fill="transparent" data-tip="${o.tips[i]}" ${o.ids ? h`data-go="runs" data-run="${o.ids[i]}"` : ''}/>`; })}
  </svg>`;
}
function svgSegments(items, xFn, yFn, valFn) {
  const segs = []; let cur = [];
  for (const it of items) {
    const v = valFn(it);
    if (v !== null) cur.push(`${xFn(it).toFixed(1)},${yFn(v).toFixed(1)}`);
    else if (cur.length) { segs.push(cur); cur = []; }
  }
  if (cur.length) segs.push(cur);
  return segs.filter(s => s.length > 1);
}
function renderTrends(vz) {
  const camp = obj(vz.campaign), arch = state.trendScope === 'archive', rows = arch ? list(camp.progress_history) : list(camp.runs);
  const A = camp.label_a || 'Line A', B = camp.label_b || 'Line B', w = contentW(), cw = w > 1028 ? (w - 72) / 3 : w;
  const head = h`<div class="head"><h2>Progress over time</h2>${seg('data-trend', state.trendScope, [['runs', 'By run'], ['archive', 'Since the start']])}</div>`;
  if (rows.length < 2) return h`<section class="sec" data-key="lines-trends">${head}<p class="empty">Charts appear after two runs have finished.</p></section>`;
  const col = k => rows.map(r => num(r[k])), ts = rows.map((r, i) => { const d = toDate(arch ? r.date : r.ts_utc); return d ? d.getTime() : i; });
  const ids = arch ? null : rows.map(r => r.run_id);
  const tips = rows.map(r => arch
    ? `${day(r.date)}: ${int(r.people)} people, ${A} ${pct(r.line_a_pct)}, ${B} ${pct(r.line_b_pct)}`
    : `${day(r.ts_utc)}, ${r.run_id}${r.grade ? ', graded ' + r.grade : ''}: ${int(r.direct_ancestors)} ancestors (${delta(r.bio_delta)}), ${int(r.ceilings_total)} end points (${delta(r.ceilings_delta)})`);
  const base = { ts, ids, tips, w: cw }, ceil = obj(obj(vz.lineage).ceilings_by_state);
  const key = (c, t) => h`<span><i class="sw" style="background:${c};height:3px"></i>${t}</span>`;
  return h`<section class="sec" data-key="lines-trends">${head}<div class="thirds">
    <div><h3 class="sub-h">${arch ? 'People in the tree' : 'Direct biological ancestors'}</h3>${trend({ ...base, label: 'People over time', fmt: int, series: [{ vals: col(arch ? 'people' : 'direct_ancestors'), color: 'var(--brass)' }] })}</div>
    ${!arch && h`<div><h3 class="sub-h">End points confirmed</h3>${trend({ ...base, label: 'Confirmed end points over time', fmt: int, series: [{ vals: col('ceilings_total'), color: 'var(--teal)' }] })}<p class="s m">${int(ceil.offline_wall)} need an offline archive, ${int(ceil.historical_floor)} reach the earliest records, ${int(ceil.online_exhausted)} are searched out online.</p></div>`}
    <div><h3 class="sub-h">Share finished online</h3>${trend({ ...base, label: 'Share finished online over time', max: 100, fmt: v => Math.round(v) + '%', series: [{ vals: col('line_a_pct'), color: 'var(--sage)' }, { vals: col('line_b_pct'), color: 'var(--brass)' }, ...(arch && col('priority_pct').some(v => v !== null) ? [{ vals: col('priority_pct'), color: 'var(--teal)' }] : [])] })}<div class="legend">${key('var(--sage)', A)}${key('var(--brass)', B)}${arch && col('priority_pct').some(v => v !== null) && key('var(--teal)', 'Step-family and in-laws')}</div></div>
  </div><p class="readout" id="trend-readout">${state.chartTip || (arch ? 'Point at a chart to read any day.' : 'Point at a chart to read any run. Click to open it.')}</p></section>`;
}
function renderPlaces(vz) {
  const geo = obj(vz.geography), worlds = list(geo.worlds), places = list(geo.places), w = contentW();
  const W = Math.round(w > 712 ? (w - 48) / 2 : w), lonA = -128, lonB = 26, latA = 14, latB = 60, H = Math.round(W * 0.5);
  const X = lon => ((lon - lonA) / (lonB - lonA)) * W, Y = lat => H - ((lat - latA) / (latB - latA)) * H, colour = {};
  for (const x of worlds) colour[x.id] = safeColor(x.color, 'var(--brass)');
  const inside = places.filter(p => p.lon >= lonA && p.lon <= lonB && p.lat >= latA && p.lat <= latB);
  const picked = state.world ? places.filter(p => p.setting === state.world) : [];
  return h`<section class="sec rule" data-key="lines-places"><div class="head"><h2>Where they lived</h2><p class="s">${plural(places.length, 'place')} located so far. Pick a region to find it on the map.</p></div>
    <div class="halves"><div class="scroll"><table class="tbl mid"><thead><tr><th>Region</th><th class="r">Ancestors</th><th class="r">Open</th><th class="r">Earliest</th></tr></thead><tbody>
      ${worlds.filter(x => x.ancestors > 0 || x.places_count > 0).map(x => h`<tr><td><button type="button" class="name-btn" data-world="${x.id}" aria-pressed="${state.world === x.id ? 'true' : 'false'}"><span class="dot" style="background:${colour[x.id]};margin-right:10px"></span>${x.short || x.name}</button></td><td class="r">${int(x.ancestors)}</td><td class="r">${x.open_leaves > 0 ? h`<strong>${int(x.open_leaves)}</strong>` : h`<span class="m">0</span>`}</td><td class="r">${x.earliest_year || h`<span class="m">undated</span>`}</td></tr>`)}
    </tbody></table></div>
    <div><svg class="chart" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Map of ${inside.length} family places" style="background:var(--surface);border-radius:10px">
      ${[-120, -90, -60, -30, 0].map(l => h`<line x1="${X(l).toFixed(1)}" x2="${X(l).toFixed(1)}" y1="0" y2="${H}" stroke="var(--line)"/>`)}${[20, 30, 40, 50].map(l => h`<line y1="${Y(l).toFixed(1)}" y2="${Y(l).toFixed(1)}" x1="0" x2="${W}" stroke="var(--line)"/>`)}
      <text x="12" y="20">North America</text><text x="${W - 12}" y="20" text-anchor="end">Europe</text><text x="${X(-66).toFixed(1)}" y="${(Y(18) + 22).toFixed(1)}" text-anchor="middle">Caribbean</text>
      ${inside.map(p => { const on = !state.world || p.setting === state.world; return h`<circle class="tip-title" cx="${X(p.lon).toFixed(1)}" cy="${Y(p.lat).toFixed(1)}" r="${state.world && on ? 5 : 3.5}" fill="${colour[p.setting] || 'var(--ink-3)'}" opacity="${on ? 0.9 : 0.15}"><title>${p.name}${p.modern && p.modern !== p.name ? ', now ' + p.modern : ''} (${p.region})</title></circle>`; })}
    </svg><p class="readout">${picked.length ? picked.slice(0, 14).map(p => p.name).join(', ') + (picked.length > 14 ? ` and ${picked.length - 14} more` : '') : 'Grey dots are places outside the named regions.'}</p></div></div></section>`;
}

/* ---------- RUNS ---------- */
function renderRuns(st, vz) {
  const res = obj(st && st.results), run = obj(st && st.run), runs = list(res.available_runs);
  const sel = state.run || run.run_id || (runs[0] && runs[0].run_id) || '';
  const rd = state.resultsFor === (state.run || '') ? state.results : null;
  const s = obj(res.summary).run_id && String(res.summary.run_id).toLowerCase() === String(sel).toLowerCase() ? res.summary : null;
  const items = runs.some(r => r.run_id === sel) || !sel ? runs : [{ run_id: sel }, ...runs];
  return h`<div class="runs"><nav class="run-list" aria-label="Runs"><h2>Recent runs</h2>${items.map(r => {
    const live = r.run_id === run.run_id && run.active;
    return h`<button type="button" class="run-item" data-key="run-${r.run_id}" data-go="runs" data-run="${r.run_id}" ${r.run_id === sel ? h`aria-current="true"` : ''}><span class="g ${gradeTone(r.grade || '')}">${live ? dot('sage') : r.grade || '–'}</span><span style="min-width:0"><span>${live ? 'Running now' : r.ts_utc ? fDayTime.format(toDate(r.ts_utc)) : r.run_id}</span><br><span class="id" style="display:block" title="${r.run_id}">${r.run_id}</span></span></button>`;
  })}</nav><div>${rd ? renderRunDetail(rd, s, sel, sel === run.run_id && run.active) : skel}${safeSection('pace', () => renderPace(vz))}</div></div>`;
}
function bullets(rows) {
  return list(rows).map(b => String(b).replace(/^\s*[-*]\s+/, '')).map(t => h`<li class="story">${inline(t)}</li>`);
}
function renderRunDetail(rd, s, sel, live) {
  const hl = obj(rd.headline), v = obj(rd.verdict), notes = list(rd.highlights), groups = list(rd.new_people_groups);
  const ups = list(rd.proof_upgrades), upTotal = num(rd.proof_upgrades_total) ?? ups.length, deltas = list(rd.merged_deltas), ceil = list(rd.ceilings_advanced);
  const q = state.deltaFilter.trim().toLowerCase(), found = q ? deltas.filter(d => `${d.id} ${d.reviewer || ''} ${d.integrated_date || ''}`.toLowerCase().includes(q)) : deltas;
  const lines = list(rd.priority_lines), moved = lines.filter(l => num(l.ancestors_delta) || Math.abs(num(l.delta_pp) || 0) >= 0.05);
  const a = num(hl.combined_closed_pct_before), b = num(hl.combined_closed_pct_now);
  const tally = [['People added', delta(hl.people_added)], ['Direct ancestors', delta(hl.bio_ancestors_added)], ['Step-family and in-laws', delta(hl.priority_ancestors_added)], ['Links proved', int(upTotal)], ['Sources added', delta(hl.sources_added)], ['Portraits', delta(hl.portraits_added)]];
  const shown = state.storyAll ? notes : notes.slice(0, 5), cited = ups.some(u => num(u.sources_count) > 0);
  const sub = [v.summary, s && s.waves != null && plural(s.waves, 'wave') + '.', s && s.active_hours != null && dur(s.active_hours * 60) + ' of active work.'].filter(Boolean).join(' ');
  return h`<div data-key="rd-${sel}">
    <div class="page-title"><h1>${live ? 'This run so far' : v.tier ? `${cap(v.tier.toLowerCase())} run, graded ${v.grade}` : 'Run results'}</h1><p>${sub ? inline(sub) : h`Started ${when(rd.started_utc)}.`}</p></div>
    <section class="sec" data-key="run-tally"><dl class="tally">${tally.map(([k, x]) => h`<div><dt>${k}</dt><dd class="big">${x}</dd></div>`)}</dl>
      <p class="s q" style="margin-top:16px">${a !== null && b !== null ? (Math.abs(a - b) < 0.05 ? `Biological lines stayed at ${pct(b)} finished online.` : `Biological lines went from ${pct(a)} to ${pct(b)} finished online.`) : ''} ${plural(num(hl.deltas_merged) || 0, 'contribution')} merged.</p></section>
    ${s && list(s.needs_input_bullets).length > 0 && h`<section class="sec"><div class="head"><h2>Asked for your input at the time</h2></div><ul>${bullets(s.needs_input_bullets)}</ul></section>`}
    <section class="sec" data-key="run-finds"><div class="head"><h2>Finds and stories</h2></div>
      ${shown.length ? h`<ul>${shown.map(n => h`<li class="story" data-key="rn-${n.id}"><p>${inline(cleanNoteText(String(n.text || '').replace(/^\s*[-*]\s+/, ''), n.line))}</p><p class="s m">${[n.line, when(n.ts_utc)].filter(Boolean).join(', ')}</p></li>`)}</ul>${notes.length > shown.length && h`<div class="more"><button type="button" class="btn" data-stories="1">Show all ${notes.length}</button></div>`}` : h`<p class="empty">${live ? 'Nothing recorded yet.' : 'This run recorded no finds.'}</p>`}</section>
    ${s && (s.next_best_strike || list(s.wall_bullets).length > 0) && h`<div class="halves rule">${s.next_best_strike && h`<section class="sec"><div class="head"><h2>Suggested next</h2></div><p>${inline(s.next_best_strike)}</p></section>`}${list(s.wall_bullets).length > 0 && h`<section class="sec"><div class="head"><h2>New dead ends</h2></div><ul>${bullets(s.wall_bullets)}</ul></section>`}</div>`}
    ${!groups.length && !moved.length && !ups.length && h`<section class="sec" data-key="run-quiet"><p class="q">No new people, no line moved and no links were proved${live ? ' yet' : ''}.</p></section>`}
    ${groups.length > 0 && h`<section class="sec" data-key="run-people"><div class="head"><h2>New people</h2>${groups.length > 0 && h`<span class="s m">${int(rd.new_people_count)} listed</span>`}</div>
      ${groups.map((g, i) => h`<details data-key="pg-${sel}-${g.label}" ${i === 0 && g.count <= 12 ? h`open` : ''}><summary>${icon('chev')}<strong>${g.label}</strong> ${int(g.count)}</summary><ul class="people">${list(g.people).map(p => h`<li><strong>${p.name}</strong><span class="s q">${p.lifespan || 'undated'}</span><span class="s q">${p.place || ''}</span></li>`)}</ul></details>`)}</section>`}
    ${moved.length > 0 && h`<section class="sec" data-key="run-lines"><div class="head"><h2>Lines that moved</h2></div>
      <div class="scroll"><table class="tbl"><thead><tr><th>Line</th><th class="r">Ancestors</th><th class="r">Change</th><th class="r">Finished online</th><th class="r">Change</th></tr></thead><tbody>${moved.map(l => h`<tr><td><strong>${l.label}</strong></td><td class="r">${int(l.ancestors_now)}</td><td class="r">${delta(l.ancestors_delta)}</td><td class="r">${pct(l.closed_pct_now)}</td><td class="r">${num(l.delta_pp) ? (l.delta_pp > 0 ? '+' : '−') + Math.abs(l.delta_pp).toFixed(1) + ' pts' : '0'}</td></tr>`)}</tbody></table></div></section>`}
    ${ups.length > 0 && h`<section class="sec" data-key="run-proof"><div class="head"><h2>Links proved</h2></div>
      <div class="scroll"><table class="tbl stackable"><thead><tr><th>Relationship</th><th>Standing</th>${cited && h`<th class="r">Sources</th>`}<th>Why</th></tr></thead><tbody>${ups.slice(0, state.upgradeLimit).map(u => h`<tr><td><strong>${u.parent_name || u.parent || 'Unnamed'}</strong>${(u.child_name || u.child) && h`<br><span class="q">${/spouse|partner|marriage/i.test(u.type || '') ? 'married to' : 'parent of'} ${u.child_name || u.child}</span>`}</td><td data-l="Standing">${cap(String(u.status || '').replace(/_/g, ' '))}</td>${cited && h`<td class="r" data-l="Sources">${int(u.sources_count)}</td>`}<td class="s q wide" data-l="Why" style="max-width:64ch">${/[.!?)\]"']$/.test(u.note || '') ? u.note : u.note ? u.note.replace(/\s+\S*$/, '…') : ''}</td></tr>`)}</tbody></table></div>
        ${ups.length > state.upgradeLimit && h`<div class="more"><button type="button" class="btn" data-more="upgrades">Show more</button><span>${state.upgradeLimit} of ${ups.length}</span></div>`}</section>`}
    <section class="sec" data-key="run-files">
      <details data-key="files-${sel}" ${q ? h`open` : ''}><summary>${icon('chev')}${plural(deltas.length, 'merged contribution')}</summary>
        <p style="margin:4px 0 14px"><input id="delta-search" class="field" type="search" autocomplete="off" spellcheck="false" placeholder="Filter by name or reviewer" value="${state.deltaFilter}" aria-label="Filter merged contributions"></p>
        ${found.length ? h`<div class="scroll"><table class="tbl"><thead><tr><th>Contribution</th><th>Merged</th><th class="r">People</th><th class="r">Sources</th></tr></thead><tbody>${found.slice(0, state.deltaLimit).map(d => h`<tr><td><code>${d.id}</code>${d.reviewer && h`<br><span class="s m">Reviewed by ${inline(d.reviewer)}</span>`}</td><td class="nowrap s q">${when(d.ts_utc) || d.integrated_date}</td><td class="r">${int(d.added_people_count)}</td><td class="r">${int(d.added_sources_count)}</td></tr>`)}</tbody></table></div>${found.length > state.deltaLimit && h`<div class="more"><button type="button" class="btn" data-more="deltas">Show more</button><span>${state.deltaLimit} of ${found.length}</span></div>`}` : h`<p class="empty">Nothing matches that filter.</p>`}</details>
      ${ceil.length > 0 && h`<details data-key="ceil-${sel}"><summary>${icon('chev')}${plural(num(rd.ceilings_advanced_total) || ceil.length, 'end point or theory', 'end points and theories')} updated</summary><ul class="s q">${ceil.map(c => h`<li>${c.label}${c.state ? ': ' + c.state.replace(/_/g, ' ') : ''}</li>`)}</ul></details>`}
      ${s && s.markdown && h`<details data-key="md-${sel}"><summary>${icon('chev')}Full closing report</summary><div class="md">${markdown(s.markdown)}</div></details>`}</section>
  </div>`;
}
function renderPace(vz) {
  const vel = obj(vz && vz.campaign && vz.campaign.velocity), all = list(vel.points), coh = obj(vel.cohorts);
  if (!all.length) return h``;
  const pts = state.velCohort === 'all' ? all : all.filter(p => p.cohort === state.velCohort), rates = pts.map(p => num(p.rate) || 0), med = num(obj(coh[state.velCohort]).median);
  const bins = [['None', r => r <= 0], ['Under 0.5', r => r > 0 && r < 0.5], ['0.5 to 1', r => r >= 0.5 && r < 1], ['1 to 3', r => r >= 1 && r < 3], ['3 to 10', r => r >= 3 && r < 10], ['10 or more', r => r >= 10]].map(([k, f]) => [k, rates.filter(f).length]);
  const top = Math.max(1, ...bins.map(x => x[1]));
  const opts = [['all', 'All runs'], ['frontier_v2', 'Current method'], ['legacy', 'Earlier']].filter(([k]) => k === 'all' || num(obj(coh[k]).count) > 0);
  return h`<section class="sec rule" data-key="runs-pace"><div class="head"><h2>How productive runs have been</h2>${seg('data-vel-cohort', state.velCohort, opts)}<p class="s">Open ends closed per hour of active work, across ${plural(pts.length, 'run')}.${med !== null ? ` The middle run closed ${med.toFixed(2)} an hour.` : ''}</p></div>
    <dl style="display:grid;grid-template-columns:96px minmax(0,1fr) 60px;gap:8px 14px;align-items:center;max-width:640px">${bins.map(([k, n]) => h`<dt class="s q">${k}</dt><dd>${bar((n / top) * 100, k === 'None' ? 'warn' : '')}</dd><dd class="s r">${plural(n, 'run')}</dd>`)}</dl></section>`;
}

/* ---------- SYSTEM ---------- */
function usageCell(p) {
  const u = num(p.usage_last_hour) || 0, m = num(p.max_queries_per_hour), pace = num(p.aimd_scale);
  return h`<span>${int(u)}${m ? h` <span class="m">of ${int(m)}</span>` : ''}</span>${m > 0 && h`<div style="max-width:170px;margin-top:6px">${bar((u / m) * 100, u / m >= 0.85 ? 'warn' : '')}</div>`}${pace && pace < 0.99 ? h`<span class="s t-amber">Slowed to ${Math.round(pace * 100)}%</span>` : ''}`;
}
function renderPass(ar) {
  if (!ar.expires) return h`<section class="sec" data-key="sys-pass"><div class="head"><h2>Archion pass</h2></div><p class="empty">No active pass.</p></section>`;
  const days = list(ar.days), top = Math.max(1, ...days.map(d => num(d.used) || 0));
  return h`<section class="sec" data-key="sys-pass"><div class="head"><h2>Archion pass</h2><span class="s ${ar.days_remaining <= 7 ? 't-amber' : 'm'}">${plural(num(ar.days_remaining) || 0, 'day')} left, ends ${day(ar.expires)}</span></div>
    ${ar.est_loads_at_pace > 0 && h`<p><span class="big">${compact(ar.est_loads_at_pace)}</span> <span class="q">more page views before it ends, at the recent pace</span></p>`}
    <div class="days" role="img" aria-label="Page views per day">${days.map(d => { const f = Math.min(1, d.used / top); return h`<div class="${d.is_today ? 'today' : ''} ${d.is_future ? 'future' : ''}" title="${day(d.date)}: ${d.is_future ? 'still to come' : int(d.used) + ' page views'}"><u><i style="height:${(d.is_future ? 0 : f * 100).toFixed(0)}%"></i></u>${Number(String(d.date).slice(8))}</div>`; })}</div>
    <p class="s m" style="margin-top:10px">${int(ar.today_used)} today, ${int(ar.avg_recent_daily)} on a typical day. The limit is ${int(ar.hourly_cap)} an hour${ar.daily_cap ? ` and ${int(ar.daily_cap)} a day` : ', with no daily limit'}.</p></section>`;
}
function renderActivity(st, vz) {
  const ot = obj(vz && vz.ops_timeline), t1 = toDate(ot.window_end_utc);
  const hrs = state.swimHours, head = h`<div class="head"><h2>Activity</h2>${seg('data-swim-hours', hrs, [[1, '1 hour'], [6, '6 hours'], [12, '12 hours']])}</div>`;
  if (!t1) return h`<section class="sec" data-key="sys-activity">${head}${skel}</section>`;
  const t0 = new Date(t1.getTime() - hrs * 3600000), W = contentW(), L = W < 600 ? 104 : 150, rowH = 30, T = 24;
  const X = d => L + Math.max(0, Math.min(1, (toDate(d) - t0) / (t1 - t0))) * (W - L - 2);
  const lanes = list(st.portals).map(p => ({ name: p.label, marks: [
    ...list(ot.portal_events).filter(e => e.origin === p.origin && toDate(e.ts_utc) >= t0).map(e => { const hh = Math.max(6, Math.min(20, 6 + Math.sqrt(num(e.queries) || 0) * 1.4)); return { x: X(e.ts_utc) - 2, w: 4, hh, c: e.status === 'ok' ? 'var(--teal)' : 'var(--amber)', tip: `${p.label}, ${when(e.ts_utc)}: ${int(e.queries)} lookups${e.status === 'ok' ? '' : ', ' + String(e.status).replace(/_/g, ' ')}` }; }),
    ...(p.active_session ? [{ x: X(p.active_session.started_utc), w: null, hh: 18, c: 'var(--brass)', tip: `${p.label}: in use now, ${dur(p.active_session.age_minutes)} so far` }] : [])] }));
  for (const s of ['antigravity', 'claude', 'codex', 'gemini']) {
    const spans = list(ot.lease_spans).filter(l => l.service === s && toDate(l.end_utc || l.start_utc) >= t0);
    if (spans.length) lanes.push({ name: cap(s), marks: spans.map(l => ({ x: X(l.start_utc), w: X(l.end_utc) - X(l.start_utc), hh: 14, c: l.active ? 'var(--brass)' : 'var(--sage)', o: l.expired_unreleased ? 0.45 : 0.85, tip: `${cap(s)}, ${when(l.start_utc)}: ${prettySlug(l.archival_id || l.person_id || 'a record')}, ${l.active ? 'working now' : l.released ? 'finished' : 'timed out'}` })) });
  }
  const H = T + lanes.length * rowH + 4, ticks = W < 600 ? 2 : 4;
  return h`<section class="sec" data-key="sys-activity">${head}
    <svg class="chart" height="${H}" viewBox="0 0 ${W} ${H}" role="group" aria-label="Activity by site and assistant over ${hrs} hours">
      ${Array.from({ length: ticks + 1 }, (_, i) => { const x = L + (i / ticks) * (W - L - 2); return h`<line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${T - 4}" y2="${H}" stroke="var(--line)"/><text x="${x.toFixed(1)}" y="12" text-anchor="${i === ticks ? 'end' : i ? 'middle' : 'start'}">${i === ticks ? 'Now' : fTime.format(new Date(t0.getTime() + (i / ticks) * (t1 - t0)))}</text>`; })}
      ${lanes.map((ln, i) => h`<text class="lbl" x="0" y="${T + i * rowH + 19}" style="font-size:13px">${ln.name}</text>${ln.marks.map(m => { const w = Math.max(4, m.w === null ? W - 2 - m.x : m.w); return h`<rect class="tip" x="${Math.min(m.x, W - 6).toFixed(1)}" y="${(T + i * rowH + 15 - m.hh / 2).toFixed(1)}" width="${w.toFixed(1)}" height="${m.hh.toFixed(1)}" rx="2" fill="${m.c}" opacity="${m.o || 0.9}" data-tip="${m.tip}"/>`; })}`)}
    </svg>
    <p class="readout" id="swim-readout">${state.swimTip || 'Point at a mark to read it.'}</p>
    <div class="legend"><span><i class="sw" style="background:var(--teal)"></i>Lookups on a site</span><span><i class="sw" style="background:var(--amber)"></i>Limited or blocked</span><span><i class="sw" style="background:var(--sage)"></i>Finished piece of work</span><span><i class="sw" style="background:var(--brass)"></i>In progress</span></div></section>`;
}
function renderSystem(st, vz) {
  const sys = obj(st.system), q = obj(obj(st.run).queue), g = obj(sys.sleep_guard), pw = obj(sys.power), dn = obj(sys.downtime_7d), rv = obj(st.rolling_v2), qs = obj(rv.queues), ver = obj(qs.verify), ds = obj(rv.docket_summary);
  const waiting = num(q.unintegrated_actionable), limit = num(q.actionable_limit) || 20, known = new Set(list(st.portals).map(p => p.origin));
  const others = list(obj(rv.capacity_governor).portals).filter(p => !known.has(p.origin)), books = list(rv.top_archion_dockets).slice(0, 6);
  const bookName = v => { const s = String(v || ''), m = s.match(/^archion-(\d+)$/i); return m ? 'Book ' + m[1] : cap(s.replace(/^[a-z.]+:/i, '').replace(/[_-]+/g, ' ')); };
  return h`<div class="page-title"><h1>System</h1><p>Sites, allowances and this Mac. Research limits pause and recover on their own.</p></div>
  <section class="sec" data-key="sys-sites"><div class="head"><h2>Archive sites</h2></div>
    <table class="tbl stackable"><thead><tr><th>Site</th><th>Status</th><th>Lookups this hour</th><th>Last 24 hours</th><th>Browser</th></tr></thead><tbody>${list(st.portals).map(p => {
      const cd = num(p.cooldown_remaining_min), s = p.active_session;
      return h`<tr class="click" data-key="p-${p.origin}" data-open="site" data-id="${p.origin}"><td><button type="button" class="name-btn">${p.label}</button><br><span class="s ${s ? 't-brass' : 'm'}">${s ? `In use, ${dur(s.age_minutes)}` : 'Not in use'}</span></td>
        <td data-l="Status">${dot(siteTone(p.status))} ${siteLabel(p)}<br><span class="s m">${cd > 0 ? `Tries again in ${dur(cd)}` : `Checked ${p.checked_age_label || 'at an unknown time'}`}</span></td>
        <td data-l="Lookups this hour">${usageCell(p)}</td><td data-l="Last 24 hours">${int(p.usage_last_24h)}${p.max_queries_per_day ? h` <span class="m">of ${int(p.max_queries_per_day)}</span>` : ''}</td><td class="q" data-l="Browser">${ownerCompact(p.browser_owner, p.browser_owner_label).short}</td></tr>`;
    })}</tbody></table>
    ${others.length > 0 && h`<p class="s m" style="margin-top:12px">Also in use: ${others.map(o => o.origin + (o.status === 'ok' ? '' : ' (' + String(o.status).replace(/_/g, ' ') + ')')).join(', ')}.</p>`}</section>
  <div class="halves rule">
    <section class="sec" data-key="sys-ai"><div class="head"><h2>AI allowances</h2><p class="s">Each one slows at 80% and stops at 90%, shown by the two marks.</p></div>
      <div style="display:grid;gap:18px">${list(sys.providers).map(v => { const u = num(v.used_pct), ok = v.metered === true && u !== null, soft = num(v.soft_cap_pct) || 80, hard = num(v.hard_cap_pct) || 90; return h`<div data-key="ai-${v.name}"><div style="display:flex;justify-content:space-between;margin-bottom:7px"><strong>${cap(v.name)}</strong><span>${ok ? Math.round(u) + '% used' : h`<span class="m">No usage reading</span>`}</span></div>${ok && bar(u, u >= hard ? 'bad' : u >= soft ? 'warn' : '', [soft, hard])}<p class="s m" style="margin-top:6px">${[num(v.turns_5h) !== null && int(v.turns_5h) + ' turns in the last 5 hours', v.resets_at && 'resets ' + when(v.resets_at)].filter(Boolean).join(', ')}</p></div>`; })}</div></section>
    ${safeSection('pass', () => renderPass(obj(vz && vz.archion_runway)))}
  </div>
  ${safeSection('activity', () => renderActivity(st, vz))}
  <div class="halves rule">
    <section class="sec" data-key="sys-queue"><div class="head"><h2>Checking queue</h2></div>
      ${facts([['Findings waiting to be checked', waiting === null ? 'No reading' : h`<span class="${waiting >= limit ? 't-amber' : ''}">${int(waiting)}</span> <span class="m">limit ${int(limit)}</span>`], ['Checked and ready to add', h`${int(q.singletons)} <span class="m">limit ${int(num(q.singleton_limit) || 8)}</span>`], num(q.held_for_review) !== null && ['Held for a person to review', int(q.held_for_review)], num(ver.pending_claim_clusters) !== null && ['Claims needing a second reading', int(ver.pending_claim_clusters)], num(ver.ready_to_close_count) !== null && ['Open ends ready to close now', int(ver.ready_to_close_count)]])}</section>
    <section class="sec" data-key="sys-mac"><div class="head"><h2>This Mac</h2></div>
      ${facts([['Staying awake', g.active ? `Yes, up to ${dur(g.remaining_minutes)} more` : obj(st.run).active ? h`<span class="t-amber">No</span>` : 'Off'], ['Power', pw.on_ac === true ? 'Plugged in' : pw.on_ac === false ? h`<span class="t-amber">Battery${num(pw.battery_pct) !== null ? ', ' + Math.round(pw.battery_pct) + '%' : ''}</span>` : 'Not reported'], ['Downtime this week', num(dn.total_minutes) > 0 ? `${dur(dn.total_minutes)} in ${plural(num(dn.total_events) || 0, 'break')}` : 'None'], ['Background helpers', list(obj(st.fleet).daemons).filter(d => d.role !== 'orchestrator').map(d => d.name).join(', ') || 'None'], ...list(sys.sources).filter(x => x.ok === false).map(x => [x.name, h`<span class="t-amber">Could not be read</span>`])])}</section>
  </div>
  ${books.length > 0 && h`<section class="sec rule" data-key="sys-books"><div class="head"><h2>Best Archion books to open next</h2><p class="s">Ranked by how many open ends each could settle for the pages it takes. ${num(ds.total_dockets) ? `${int(ds.total_dockets)} search batches cover ${int(ds.total_online_leaves)} open ends in all.` : ''}</p></div>
    <table class="tbl stackable"><thead><tr><th>Book or town</th><th class="r">Open ends</th><th style="padding-left:40px">Unread years</th><th class="r">Pages to read</th><th class="r">Answers per 100 pages</th></tr></thead><tbody>${books.map(b => h`<tr><td><strong>${bookName(b.volume_or_town)}</strong></td><td class="r" data-l="Open ends">${int(b.leaf_count)}${b.step_inlaw_leaves > 0 && b.bio_leaves === 0 ? h`<br><span class="s m">in-laws</span>` : ''}</td><td class="years" data-l="Unread years">${list(b.unread_years).slice(0, 3).map(r => r[0] === r[1] ? r[0] : `${r[0]} to ${r[1]}`).join(', ') || h`<span class="m">Not known</span>`}</td><td class="r" data-l="Pages to read">${int(b.estimated_loads)}</td><td class="r" data-l="Answers per 100 pages">${num(b.questions_per_100_loads) !== null ? Number(b.questions_per_100_loads).toFixed(1) : '–'}</td></tr>`)}</tbody></table></section>`}
  ${rv.error && h`<p class="note">Search planning could not be read: ${rv.error}</p>`}`;
}

/* ---------- Detail drawer ---------- */
function renderHeatStrip(hm) {
  const days = list(hm.days), grid = list(hm.grid), c = 14, g = 2, L = 46, T = 18, W = L + 24 * (c + g), H = T + days.length * (c + g);
  const max = Math.max(1, ...grid.flat().map(x => x[0]));
  return h`<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Lookups by hour over 7 days">${[0, 6, 12, 18].map(i => h`<text x="${L + i * (c + g)}" y="11">${String(i).padStart(2, '0')}:00</text>`)}${days.map((d, y) => h`<text x="0" y="${T + y * (c + g) + 11}">${day(d)}</text>${list(grid[y]).map((x, i) => h`<rect x="${L + i * (c + g)}" y="${T + y * (c + g)}" width="${c}" height="${c}" rx="3" fill="${x[1] >= 2 ? 'var(--amber)' : x[0] > 0 ? 'var(--teal)' : 'var(--track)'}" opacity="${x[1] >= 2 || !x[0] ? 1 : (0.3 + 0.7 * (x[0] / max)).toFixed(2)}"><title>${day(d)} ${String(i).padStart(2, '0')}:00 UTC, ${x[0]} lookups${x[1] >= 2 ? ', limited' : ''}</title></rect>`)}`)}</svg>`;
}
function drawerContent(d) {
  const st = state.status || {}, vz = state.viz || {}, block = (t, b) => h`<section><h3 class="sub-h">${t}</h3>${b}</section>`;
  const notesFor = id => list(obj(vz.discoveries).notes).filter(n => n.matched_line_id === id).slice(0, 6);
  if (d.type === 'worker') {
    const t = list(obj(st.fleet).threads).find(x => x.worker_id === d.id);
    if (!t) return ['Worker', h`<p class="empty">This worker has finished.</p>`];
    const x = describe(t);
    return [x.title, h`<p class="q">${x.detail}.</p>${facts([['Run by', cap(t.provider) + (t.model && t.model !== 'browser' ? ', ' + t.model : '')], t.elapsed_minutes != null && ['Running for', dur(t.elapsed_minutes)], t.expires_in_minutes != null && ['Must finish within', dur(t.expires_in_minutes)], t.person_name && ['Person', t.person_name], t.line_label && ['Family line', allLines().some(l => l.id === t.line_id) ? h`<button type="button" class="link" data-open="line" data-id="${t.line_id}">${t.line_label}</button>` : t.line_label], t.unit && ['Record', h`<code>${t.unit}</code>`], t.run_id && ['Work id', h`<code>${t.run_id}</code>`], t.pid && ['Process', t.pid]])}`];
  }
  if (d.type === 'site') {
    const p = list(st.portals).find(x => x.origin === d.id), hm = list(obj(vz.ops_timeline).portal_heatmaps).find(x => x.origin === d.id), s = p && p.active_session, gov = list(obj(obj(st.rolling_v2).capacity_governor).portals).find(x => x.origin === d.id);
    if (!p) return ['Site', h`<p class="empty">No reading for this site.</p>`];
    const url = safeUrl(p.login_url), cd = num(p.cooldown_remaining_min);
    return [p.label, h`${facts([['Status', siteLabel(p)], cd > 0 && ['Tries again in', dur(cd)], ['Last checked', p.checked_age_label], ['Lookups this hour', int(p.usage_last_hour) + (p.max_queries_per_hour ? ' of ' + int(p.max_queries_per_hour) : '')], ['Last 24 hours', int(p.usage_last_24h)], num(p.aimd_scale) < 0.99 && ['Current pace', Math.round(p.aimd_scale * 100) + '%'], gov && num(gov.governor_scale) !== null && num(gov.governor_scale) < 0.99 && ['Suggested pace', Math.round(gov.governor_scale * 100) + '%'], ['Browser', cap(p.browser_owner_label || ownerFull(p.browser_owner))], list(p.browsers).length > 1 && ['Sign-in by browser', list(p.browsers).map(b => cap(`${b.label}: ${b.status_label.toLowerCase()}`)).join('; ')], s && ['In use by', h`<code>${s.owner}</code>`], s && ['Session', `${dur(s.age_minutes)} so far, ${dur(s.expires_in_minutes)} left`]])}
      ${hm && block('Lookups by hour, last 7 days (UTC)', renderHeatStrip(hm))}<div class="acts">${url && h`<a class="btn" href="${url}" target="_blank" rel="noopener">Open ${p.label}${icon('ext')}</a>`}${/auth_expired|login_expired|auth_recheck/.test(p.status || '') && h`<button type="button" class="btn" data-ack-signin="${p.origin}|${p.browser_owner || ''}">I signed in</button>`}</div>`];
  }
  if (d.type === 'line') {
    const ln = allLines().find(x => x.id === d.id);
    if (!ln) return ['Family line', state.viz ? h`<p class="empty">This line is not in the archive.</p>` : skel];
    const p = lineParts(ln), notes = notesFor(ln.id), workers = list(obj(st.fleet).threads).filter(t => t.line_id === ln.id);
    return [ln.short_name || ln.name, h`<div>${!ln.unmeasured && lineBar(ln)}<p class="s q" style="margin-top:8px">${ln.unmeasured ? 'New line, share measured after the next run' : [[p.done, 'finished'], [p.out, 'searched out online'], [p.proof, 'needs proof'], [p.open, 'still open']].filter(x => x[0] >= 0.05).map(x => pct(x[0]) + ' ' + x[1]).join(', ')}</p></div>
      ${facts([['Relationship', ln.kinship === 'biological' ? 'Biological' : cap(String(ln.kinship || '').replace(/_/g, ' '))], ln.grandparent && ['Through', ln.grandparent], ['Ancestors found', int(ln.ancestors) + (ln.ancestors > ln.ancestors_start ? `, up from ${int(ln.ancestors_start)}` : '')], ['Open ends to search', int(ln.open_leaves)], ['Links to prove', int(ln.needs_proof)], ['Earliest year', ln.earliest_year || 'Undated'], ln.max_gen && ['Generations back', int(ln.max_gen)]])}
      ${workers.length > 0 && block('Being worked on now', h`<ul>${workers.map(t => h`<li>${describe(t).title}</li>`)}</ul>`)}
      ${block('Recent finds', notes.length ? h`<ul>${notes.map(n => h`<li class="story"><p>${inline(cleanNoteText(n.text, n.line))}</p><p class="s m">${when(n.ts_utc)}</p></li>`)}</ul>` : h`<p class="empty">None in the last few runs.</p>`)}`];
  }
  const n = list(obj(vz.discoveries).notes).find(x => String(x.id) === String(d.id));
  if (!n) return ['Find', h`<p class="empty">This note is no longer available.</p>`];
  const lbl = n.line || lineName(n.matched_line_id);
  return [lbl || 'Find', h`<p style="font-size:15px;line-height:1.6">${inline(cleanNoteText(n.text, n.line))}</p>${facts([['Recorded', when(n.ts_utc)], n.anchor && ['Connection', n.anchor], n.run_id && ['Run', h`<button type="button" class="link" data-go="runs" data-run="${n.run_id}">${n.run_id}</button>`], n.matched_line_id && lineName(n.matched_line_id) && ['Family line', h`<button type="button" class="link" data-open="line" data-id="${n.matched_line_id}">${lineName(n.matched_line_id)}</button>`]])}`];
}
function renderDrawer() {
  const dlg = $('drawer');
  if (!state.drawer) { if (dlg.open) dlg.close(); return; }
  const [title, body] = safeSection('details', () => drawerContent(state.drawer)) || [];
  paint('drawer', h`<div class="d-head"><h2 id="drawer-title">${title || 'Details'}</h2><button type="button" class="icon-btn" data-close="1" aria-label="Close">${icon('x')}</button></div><div class="d-body">${body || ''}</div>`);
  if (!dlg.open) dlg.showModal();
}
function openDrawer(type, id) { state.drawer = { type, id }; syncUrl(false); renderDrawer(); $('drawer').scrollTop = 0; }

/* ---------- Search ---------- */
function searchItems() {
  const st = state.status || {};
  const items = [['Now', 'now'], ['Family lines', 'lines'], ['Runs', 'runs'], ['System', 'system']].map(([label, v], i) => ({ label, meta: 'Tab ' + (i + 1), act: () => go(v) }));
  for (const l of allLines()) items.push({ label: l.short_name || l.name, meta: `Family line, ${int(l.open_leaves)} open`, act: () => openDrawer('line', l.id) });
  for (const p of list(st.portals)) items.push({ label: p.label, meta: 'Site, ' + siteLabel(p).toLowerCase(), act: () => openDrawer('site', p.origin) });
  for (const t of list(obj(st.fleet).threads)) items.push({ label: describe(t).title, meta: 'Worker, ' + cap(t.provider), act: () => openDrawer('worker', t.worker_id) });
  for (const r of list(obj(st.results).available_runs)) items.push({ label: r.run_id, meta: 'Run' + (r.grade ? ', graded ' + r.grade : ''), act: () => go('runs', { run: r.run_id }) });
  const q = state.query.trim().toLowerCase();
  return (q ? items.filter(i => (i.label + ' ' + i.meta).toLowerCase().includes(q)) : items).slice(0, 40);
}
let found = [];
function renderSearch() {
  found = searchItems();
  state.queryIdx = Math.max(0, Math.min(state.queryIdx, found.length - 1));
  paint('cmdk-list', found.length ? h`${found.map((it, i) => h`<button type="button" tabindex="-1" class="cmdk-item" role="option" id="opt-${i}" aria-selected="${i === state.queryIdx ? 'true' : 'false'}" data-idx="${i}"><span>${it.label}</span><span class="s m nowrap">${it.meta}</span></button>`)}` : h`<p class="empty" style="padding:10px">Nothing matches “${state.query}”.</p>`);
  $('cmdk-input').setAttribute('aria-activedescendant', found.length ? 'opt-' + state.queryIdx : '');
  const on = $('opt-' + state.queryIdx);
  if (on) on.scrollIntoView({ block: 'nearest' });
}
function openSearch() { state.query = ''; state.queryIdx = 0; $('cmdk-input').value = ''; renderSearch(); if (!$('cmdk-dialog').open) $('cmdk-dialog').showModal(); }
function pick(i) { const it = found[i]; $('cmdk-dialog').close(); state.drawer = null; $('drawer').close(); if (it) it.act(); }

/* ---------- Rendering ---------- */
function renderAll() {
  const st = state.status, vz = state.viz;
  try {
    paint('feed-notice', viewFeedNotice());
    if (st) {
      paint('status-head', safeSection('status', () => renderStatusHead(st)));
      if (state.view === 'now') paint('view-now', renderNow(st, vz));
      else if (state.view === 'system') paint('view-system', renderSystem(st, vz));
    }
    if (state.view === 'lines') paint('view-lines', safeSection('family lines', () => renderLines(vz)));
    else if (state.view === 'runs') paint('view-runs', safeSection('runs', () => renderRuns(st, vz)));
    if (state.drawer) renderDrawer();
    const b = obj(st && st.banner), asks = list(b.items).filter(i => i.severity === 'action').length;
    document.title = (asks ? `Needs you (${asks}) · ` : '') + { now: '', lines: 'Family lines · ', runs: 'Runs · ', system: 'System · ' }[state.view] + 'Research Ops';
    const say = asks ? `${plural(asks, 'thing')} need you` : b.state === 'all_clear' ? 'Nothing needs you' : b.headline || '';
    if (say && say !== state.said) { state.said = say; $('announce').textContent = say; }
  } catch (err) {
    console.error('render error', err);
    state.notice = 'This page hit a display error: ' + String(err && err.message ? err.message : err);
    paint('feed-notice', viewFeedNotice());
  }
}
function tick() {
  const f = state.view === 'runs' ? state.feeds.results : state.feeds.status;
  const age = f.okAt ? Math.max(0, Math.floor((Date.now() - f.okAt) / 1000)) : null, bad = Boolean(state.feeds.status.error);
  const text = age === null ? (bad ? 'Offline' : 'Connecting…') : state.paused ? 'Paused' : bad || age > 60 ? 'Last update ' + dur(age / 60) + ' ago' : age < 15 ? 'Live' : `Updated ${age}s ago`;
  if ($('fresh').textContent !== text) $('fresh').textContent = text;
  const cls = 'dot' + (bad ? ' red' : state.paused || age === null ? ' off' : state.feeds.viz.error || age > 60 ? ' amber' : '');
  if ($('dot').className !== cls) $('dot').className = cls;
}
function setStatusError(msg) {
  state.feeds.status.error = msg;
  $('offline').hidden = !msg;
  $('offline-text').textContent = msg ? msg + (state.feeds.status.stamp ? ' Showing the last reading, from ' + state.feeds.status.stamp + '.' : '') : '';
}

/* ---------- Polling ---------- */
async function fetchJson(url, ctl) {
  const res = await fetch(url, { cache: 'no-store', signal: ctl.signal, headers: { Accept: 'application/json' } });
  if (!res.ok) throw Object.assign(new Error('HTTP ' + res.status), { http: res.status });
  return res.json();
}
async function withFeed(f, ms, force, work) {
  if (f.ctl) { if (!force) return; f.ctl.abort(); }
  const seq = ++f.seq, ctl = new AbortController(), timer = setTimeout(() => ctl.abort(new Error('timeout')), ms);
  f.ctl = ctl;
  try {
    const done = await work(ctl);
    if (f.seq !== seq) return;
    done();
  } catch (e) {
    if (f.seq !== seq) return;
    return e;
  } finally {
    clearTimeout(timer);
    if (f.ctl === ctl) f.ctl = null;
    tick();
  }
}
const markOk = (f, data) => { f.okAt = Date.now(); f.stamp = when(data.generated_utc) || fTime.format(new Date()); f.error = ''; };
const reason = e => (e && e.http ? 'error ' + e.http : 'no response');

async function loadResults(force) {
  const f = state.feeds.results, want = state.run || '';
  const err = await withFeed(f, TIMEOUT_MS, force, async ctl => {
    const data = await fetchJson('/api/results.json' + (want ? '?run=' + encodeURIComponent(want) : ''), ctl);
    return () => { state.results = obj(data); state.resultsFor = want; markOk(f, data); renderAll(); };
  });
  if (err) { f.error = reason(err); renderAll(); }
}
async function loadViz(ver, force) {
  const f = state.feeds.viz;
  if (!force && ver && ver === state.vizVersion && state.viz) return;
  const err = await withFeed(f, TIMEOUT_MS + 3000, force, async ctl => {
    const data = await fetchJson('/api/viz', ctl);
    return () => { state.viz = obj(data); state.vizVersion = data.viz_version || ver; markOk(f, data); renderAll(); };
  });
  if (err) { f.error = reason(err); renderAll(); }
}
async function load(force) {
  const f = state.feeds.status, run = state.view === 'runs' ? state.run : null;
  const err = await withFeed(f, TIMEOUT_MS, force, async ctl => {
    let data;
    try { data = await fetchJson('/api/status' + (run ? '?run=' + encodeURIComponent(run) : ''), ctl); }
    catch (e) { if (e.http !== 404 || !run) throw e; data = await fetchJson('/api/status', ctl); } // older runs keep results but no closing report
    return () => {
      state.status = obj(data); markOk(f, data); setStatusError('');
      for (const k of Object.keys(state.ackState)) if (state.ackState[k] === 'saving') delete state.ackState[k];
      renderAll(); loadViz(data.viz_version, false);
    };
  });
  if (err) setStatusError(err.http ? `The status server reported an error (${err.http}).` : 'The status server is not responding.');
}
function refreshAll() { state.vizVersion = null; load(true); if (state.view === 'runs') loadResults(true); }
async function handleAckSignin(key) {
  const [origin, browser] = key.split('|');
  if (!origin || state.ackState[key] === 'saving') return;
  state.ackState[key] = 'saving';
  renderAll();
  try {
    const res = await fetch('/api/portal/ack-signin', { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify({ origin, browser }) });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    await load(true);
    delete state.ackState[key];
    state.notice = `Sign-in noted for ${origin}${browser ? ` in ${ownerFull(browser)}` : ''}. The next worker there will confirm it.`;
  } catch (err) { state.ackState[key] = 'error'; }
  renderAll();
}

/* ---------- Controls ---------- */
const THEMES = { auto: ['Match system', 'M8 2a6 6 0 1 0 0 12zM8 2a6 6 0 0 1 0 12'], dark: ['Dark', 'M13 9.6A5.6 5.6 0 0 1 6.4 3 5.6 5.6 0 1 0 13 9.6z'], light: ['Light', 'M8 5.2a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6zM8 1.4v1.4M8 13.2v1.4M1.4 8h1.4M13.2 8h1.4M3.3 3.3l1 1M11.7 11.7l1 1M12.7 3.3l-1 1M4.3 11.7l-1 1'] };
function drawTools() {
  if (state.theme === 'auto') document.documentElement.removeAttribute('data-theme'); else document.documentElement.setAttribute('data-theme', state.theme);
  const [name, path] = THEMES[state.theme] || THEMES.auto, t = $('theme-btn'), p = $('pause');
  paint('theme-btn', h`<svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="${path}"/></svg>`);
  t.title = 'Theme: ' + name; t.setAttribute('aria-label', 'Theme: ' + name + '. Change theme');
  paint('pause', icon(state.paused ? 'play' : 'pause'));
  p.title = state.paused ? 'Resume live updates' : 'Pause live updates'; p.setAttribute('aria-label', p.title);
}
const modified = e => e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0;

document.addEventListener('click', e => {
  const at = name => { const el = e.target.closest(`[${name}]`); return el ? el.getAttribute(name) : null; };
  const nav = e.target.closest('#nav a');
  if (nav) { if (!modified(e)) { e.preventDefault(); go(nav.dataset.view, nav.dataset.view === 'runs' ? { run: null } : {}); } return; }
  const jump = e.target.closest('[data-go]');
  if (jump) {
    if (modified(e) && jump.nodeName === 'A') return;
    e.preventDefault();
    if (state.drawer) { state.drawer = null; $('drawer').close(); }
    const run = jump.getAttribute('data-run'), live = obj(state.status && state.status.run).run_id;
    go(jump.getAttribute('data-go'), { section: jump.getAttribute('data-section'), ...(run !== null ? { run: run && run !== live ? run : null } : {}) });
    return;
  }
  const open = e.target.closest('[data-open]');
  if (open) { openDrawer(open.getAttribute('data-open'), open.getAttribute('data-id')); return; }
  let v;
  if ((v = at('data-ack-signin'))) handleAckSignin(v);
  else if (at('data-close')) { state.drawer = null; $('drawer').close(); }
  else if (at('data-dismiss-notice')) { state.notice = ''; state.feeds.viz.error = ''; state.feeds.results.error = ''; renderAll(); }
  else if ((v = at('data-swim-hours'))) { state.swimHours = Number(v); state.swimTip = ''; renderAll(); }
  else if ((v = at('data-trend'))) { state.trendScope = v; state.chartTip = ''; renderAll(); }
  else if ((v = at('data-vel-cohort'))) { state.velCohort = v; renderAll(); }
  else if ((v = at('data-world'))) { state.world = state.world === v ? null : v; renderAll(); }
  else if (at('data-stories')) { state.storyAll = true; renderAll(); }
  else if ((v = at('data-more'))) { if (v === 'upgrades') state.upgradeLimit += UPGRADE_PAGE; else state.deltaLimit += DELTA_PAGE; renderAll(); }
  else if ((v = at('data-idx'))) pick(Number(v));
});
document.addEventListener('mouseover', e => {
  const el = e.target.closest('.tip');
  if (!el) return;
  const tip = el.getAttribute('data-tip') || '', swim = Boolean(el.closest('[data-key="sys-activity"]'));
  state[swim ? 'swimTip' : 'chartTip'] = tip;
  const outEl = $(swim ? 'swim-readout' : 'trend-readout');
  if (outEl) outEl.textContent = tip;
});
document.addEventListener('input', e => {
  if (e.target.id === 'delta-search') { state.deltaFilter = e.target.value; state.deltaLimit = DELTA_PAGE; syncUrl(false); renderAll(); }
  else if (e.target.id === 'cmdk-input') { state.query = e.target.value; state.queryIdx = 0; renderSearch(); }
});
document.addEventListener('toggle', e => { const k = e.target.nodeName === 'DETAILS' && e.target.getAttribute('data-key'); if (k) state.detailsOpen[k] = e.target.open; }, true);
document.addEventListener('keydown', e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openSearch(); return; }
  if (e.target.id === 'cmdk-input') {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); state.queryIdx += e.key === 'ArrowDown' ? 1 : -1; renderSearch(); }
    else if (e.key === 'Enter') { e.preventDefault(); pick(state.queryIdx); }
    return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey || ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName) || document.querySelector('dialog[open]')) return;
  const v = VIEWS[Number(e.key) - 1];
  if (v) go(v, v === 'runs' ? { run: null } : {});
  else if (e.key.toLowerCase() === 'r') refreshAll();
});
$('drawer').addEventListener('close', () => { state.drawer = null; syncUrl(false); });
for (const id of ['drawer', 'cmdk-dialog']) $(id).addEventListener('mousedown', e => {
  if (e.target !== $(id)) return;
  const r = $(id).getBoundingClientRect();
  if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) $(id).close();
});
$('cmdk-btn').addEventListener('click', openSearch);
$('offline-retry').addEventListener('click', refreshAll);
$('refresh').addEventListener('click', refreshAll);
$('pause').addEventListener('click', () => { state.paused = !state.paused; drawTools(); tick(); if (!state.paused) refreshAll(); });
$('theme-btn').addEventListener('click', () => { state.theme = { auto: 'dark', dark: 'light', light: 'auto' }[state.theme] || 'auto'; writePref('ops_theme', state.theme); drawTools(); });
window.addEventListener('popstate', () => {
  state.drawer = null; parseHash(); parseResultsQuery(); syncNav();
  if (!state.drawer && $('drawer').open) $('drawer').close();
  renderAll();
  if (state.view === 'runs') { load(true); loadResults(true); }
});
let resizeTimer = 0;
window.addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(renderAll, 120); });

let lastBgPoll = Date.now();
function poll() { load(false); if (state.view === 'runs') loadResults(false); }
document.addEventListener('visibilitychange', () => { if (!document.hidden && !state.paused) { tick(); poll(); } });
parseHash();
parseResultsQuery();
drawTools();
syncNav();
load(false);
if (state.view === 'runs') loadResults(false);
setInterval(() => {
  if (state.paused) return;
  if (document.hidden) { if (Date.now() - lastBgPoll >= BG_POLL_MS) { lastBgPoll = Date.now(); load(false); } return; }
  poll();
}, POLL_MS);
setInterval(() => { if (!document.hidden) tick(); }, 1000);
})();
</script>
</body>
</html>
"""
