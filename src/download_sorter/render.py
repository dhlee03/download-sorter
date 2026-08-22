"""Printing things nicely in the terminal. No libraries needed.

Colour is on when you're in a real terminal, off if NO_COLOR is set, and
forced on with FORCE_COLOR. That's what most CLI tools do.

Lining up columns is a bit tricky: Korean, Japanese and Chinese characters
take up two columns on screen, so I count display width instead of len().
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import unicodedata
from collections.abc import Iterable
from typing import Any, TextIO

from .executor import ApplyReport, UndoReport
from .journal import JournalInfo
from .planner import Plan

ARROW = "→"
ELLIPSIS = "…"

ANSI_CODES = {
    "bold": "1",
    "dim": "2",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "cyan": "36",
}


def display_width(text: str) -> int:
    """How many columns text takes up on screen."""
    width = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue  # accents and such sit on top of the previous character
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def fit(text: str, width: int) -> str:
    """Pad or cut text so it's exactly `width` columns wide."""
    text_width = display_width(text)
    if text_width <= width:
        return text + " " * (width - text_width)

    # Too long: keep as much as fits, leaving one column for the "…"
    out, used = "", 0
    for ch in text:
        w = display_width(ch)
        if used + w > width - 1:
            break
        out += ch
        used += w
    return out + ELLIPSIS + " " * (width - used - 1)


def enable_windows_colors() -> bool:
    """Old Windows terminals need to be told to understand colour codes."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined,unused-ignore]
        stdout = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(stdout, ctypes.byref(mode)):
            return False
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004  # noqa: N806
        return bool(
            kernel32.SetConsoleMode(stdout, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING)
        )
    except (AttributeError, OSError):
        return False


class Console:
    def __init__(self, stream: TextIO | None = None, *, color: bool | None = None) -> None:
        self.stream = stream or sys.stdout
        if color is None:
            if os.environ.get("NO_COLOR"):
                color = False
            elif os.environ.get("FORCE_COLOR"):
                color = True
            else:
                color = self.stream.isatty() and enable_windows_colors()
        self.color = color
        # Use the terminal width, but keep it somewhere between 60 and 140
        columns = shutil.get_terminal_size((100, 24)).columns
        self.width = max(60, min(columns, 140))

    def style(self, text: str, *styles: str) -> str:
        if not self.color or not styles:
            return text
        codes = ";".join(ANSI_CODES[s] for s in styles)
        return f"\033[{codes}m{text}\033[0m"

    def print(self, text: str = "") -> None:
        print(text, file=self.stream)


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def render_plan(plan: Plan, console: Console) -> None:
    c = console
    c.print()
    c.print(f"{c.style('download-sorter', 'bold', 'cyan')} {c.style('·', 'dim')} {plan.root}")

    if not plan.moves and not plan.skipped:
        c.print()
        c.print(c.style("  Nothing to tidy. Enjoy the clean folder.", "green"))
        return

    # Make the left column as wide as the longest name, within reason
    names = [m.source.name for m in plan.moves] + [s.path.name for s in plan.skipped]
    longest = max(map(display_width, names), default=10)
    left = min(longest, max(24, c.width // 2 - 8))

    def heading(label: str, count: int) -> None:
        c.print()
        c.print(f"  {c.style(label, 'bold')}  {c.style(plural(count, 'file'), 'dim')}")

    for folder, moves in plan.folders.items():
        heading(f"{folder}/" if folder else "(renamed in place)", len(moves))
        for move in moves:
            new_name = move.destination.name
            # Highlight the names that actually change
            target = c.style(new_name, "yellow" if move.renamed else "dim")
            note = f"  {c.style(move.note, 'dim')}" if move.note else ""
            c.print(f"    {fit(move.source.name, left)}  {c.style(ARROW, 'dim')}  {target}{note}")

    if plan.skipped:
        heading("Left alone", len(plan.skipped))
        for skip in plan.skipped:
            c.print(f"    {fit(skip.path.name, left)}  {c.style(skip.reason, 'dim')}")

    # The summary line at the bottom
    if plan.moves:
        moved = f"{plural(len(plan.moves), 'file')} into {plural(len(plan.folders), 'folder')}"
        summary = [moved, f"{plan.renames} renamed"]
    else:
        summary = ["Nothing to move"]
    if plan.duplicates:
        summary.append(plural(plan.duplicates, "duplicate"))
    if plan.skipped:
        summary.append(f"{len(plan.skipped)} left alone")
    c.print()
    c.print("  " + c.style(" · ".join(summary), "bold"))


def plan_to_json(plan: Plan) -> str:
    def rel(p: os.PathLike[str]) -> str:
        return os.path.relpath(p, plan.root).replace(os.sep, "/")

    data: dict[str, Any] = {
        "root": str(plan.root),
        "moves": [
            {
                "source": rel(m.source),
                "destination": rel(m.destination),
                "category": m.category,
                "kind": m.kind,
                "renamed": m.renamed,
                "note": m.note,
            }
            for m in plan.moves
        ],
        "skipped": [{"path": rel(s.path), "reason": s.reason} for s in plan.skipped],
        "unchanged": plan.unchanged,
    }
    return json.dumps(data, indent=2, ensure_ascii=False)


def render_apply(report: ApplyReport, console: Console) -> None:
    c = console
    c.print()
    if report.done:
        c.print(c.style(f"  ✓ Moved {plural(len(report.done), 'file')}.", "green", "bold"))
    for move, reason in report.failed:
        c.print(c.style(f"  ✗ {move.source.name}: {reason}", "red"))
    if report.journal:
        hint = "  Changed your mind? Run `download-sorter undo` to put everything back."
        c.print(c.style(hint, "dim"))


def render_undo(report: UndoReport, console: Console) -> None:
    c = console
    c.print()
    c.print(c.style(f"  ✓ Restored {plural(len(report.restored), 'file')}.", "green", "bold"))
    for path, reason in report.skipped:
        c.print(c.style(f"  ! {path.name}: {reason}", "yellow"))


def render_history(journals: Iterable[JournalInfo], console: Console) -> None:
    c = console
    journals = list(journals)
    if not journals:
        c.print("No download-sorter runs recorded for this folder yet.")
        return
    for info in journals:
        status = c.style("undone", "dim") if info.undone else c.style("can undo", "green")
        when = info.started.strftime("%Y-%m-%d %H:%M")
        c.print(f"  {when}  {fit(plural(info.moves, 'file'), 10)}  {status}")
