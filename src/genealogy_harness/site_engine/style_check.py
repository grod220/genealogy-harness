"""Guardrails that keep styles.css on its design system.

The site drifted because each addition brought its own font sizes, timings and overrides.
These checks fail the build when a change skips the tokens in :root.
"""

from __future__ import annotations

import re
from pathlib import Path

from genealogy_harness.config import resolve_archive_root


def _default_styles_path() -> Path:
    archive_css = resolve_archive_root() / "site/styles.css"
    if archive_css.is_file():
        return archive_css
    return Path(__file__).resolve().parent / "static/styles.css"


STYLES = _default_styles_path()
# Lower this number when you remove an !important. Never raise it.
MAX_IMPORTANT = 7
LENGTH = re.compile(r"(?<![\w.-])\d*\.?\d+(px|rem|em)\b")
DURATION = re.compile(r"(?<![\w.-])(\d*\.?\d+)(ms|s)\b")


def _drop_blocks(css, opener):
    """Remove every block that starts with `opener` (for example the print stylesheet)."""
    out, i = [], 0
    while (m := re.search(opener, css[i:])):
        start = i + m.start()
        out.append(css[i:start])
        j, depth = i + m.end(), 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        i = j
    out.append(css[i:])
    return "".join(out)


def _drop_calls(value, name):
    """Remove name(...) calls, including nested parentheses."""
    while (m := re.search(rf"\b{name}\(", value)):
        j, depth = m.end(), 1
        while depth and j < len(value):
            depth += {"(": 1, ")": -1}.get(value[j], 0)
            j += 1
        value = value[: m.start()] + value[j:]
    return value


def style_violations(css):
    """Return a list of human-readable problems. An empty list means the stylesheet is on-system."""
    problems = []
    if css.count("!important") > MAX_IMPORTANT:
        problems.append(
            f'{css.count("!important")} !important rules, the limit is {MAX_IMPORTANT}. Fix the specificity instead.'
        )
    screen = _drop_blocks(css, r"@media\s+print\s*\{")
    lines = screen.split("\n")
    for n, line in enumerate(lines, 1):
        if "svg-units" in line:
            continue
        for m in re.finditer(r"\bfont(?:-size)?\s*:([^;}]*)", line):
            value = _drop_calls(_drop_calls(m.group(1), "calc"), "max")
            if LENGTH.search(value):
                problems.append(f'styles.css:{n} raw font size "{m.group(0).strip()}". Use a --fs-* token.')
        for m in re.finditer(r"\btransition(?:-duration)?\s*:([^;}]*)", line):
            for d in DURATION.finditer(m.group(1)):
                ms = float(d.group(1)) * (1000 if d.group(2) == "s" else 1)
                if 0 < ms <= 340:
                    problems.append(
                        f'styles.css:{n} raw duration "{d.group(0)}". Use --dur-state, --dur-base or --dur-enter.'
                    )
    return problems


def check_styles(path=None):
    target = Path(path) if path is not None else _default_styles_path()
    problems = style_violations(target.read_text(encoding="utf-8"))
    assert not problems, "Styles drifted off the design system:\n  " + "\n  ".join(problems)


if __name__ == "__main__":
    check_styles()
    print("PASS: styles.css uses the type scale, timing tokens and stays within the !important budget")
