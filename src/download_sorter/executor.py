"""Actually moving files (apply), and putting them back (undo).

This is the only module that changes anything on disk, so the safety rules
live here, no matter what the plan says:

- Never overwrite. If something showed up at the destination since we made
  the plan, that one move fails and we carry on with the rest.
- Never delete. Duplicates get moved to a folder, not thrown away.
- Write to the journal first, then move the file.
"""

from __future__ import annotations

import contextlib
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .journal import JournalWriter, mark_undone, read_journal
from .planner import Move, Plan, same_file


@dataclass(frozen=True)
class ApplyReport:
    done: tuple[Move, ...]
    failed: tuple[tuple[Move, str], ...]  # (move, why it failed)
    journal: Path | None


@dataclass(frozen=True)
class UndoReport:
    restored: tuple[tuple[Path, Path], ...]  # (where it was, where we put it back)
    skipped: tuple[tuple[Path, str], ...]  # (path, why we left it)
    journal: Path


def folders_to_create(folder: Path) -> list[Path]:
    """The folders we'd need to make for `folder` to exist, top-most first."""
    missing = []
    while not folder.exists():
        missing.append(folder)
        folder = folder.parent
    missing.reverse()
    return missing


def error_message(exc: OSError) -> str:
    return exc.strerror or str(exc)


def apply_plan(plan: Plan, on_move: Callable[[Move], None] | None = None) -> ApplyReport:
    """Do every move in the plan. If one fails, keep going with the others."""
    done: list[Move] = []
    failed: list[tuple[Move, str]] = []

    with JournalWriter(plan.root) as journal:
        for seq, move in enumerate(plan.moves):
            src, dst = move.source, move.destination

            # Things might have changed since the plan was made, so check again.
            try:
                size = src.stat().st_size
            except OSError:
                failed.append((move, "file is gone or unreadable since planning"))
                continue
            if (dst.exists() or dst.is_symlink()) and not same_file(src, dst):
                failed.append((move, f"{dst.name} appeared since planning; not overwriting"))
                continue

            new_folders = folders_to_create(dst.parent)
            journal.intend(seq, src, dst, size, new_folders)
            try:
                for folder in new_folders:
                    folder.mkdir(exist_ok=True)
                shutil.move(src, dst)
            except OSError as exc:
                journal.failed(seq)
                failed.append((move, error_message(exc)))
                continue

            done.append(move)
            if on_move:
                on_move(move)

    # If nothing moved there's nothing to undo, so don't leave an empty journal around.
    journal_path: Path | None = journal.path
    if not done:
        journal.path.unlink()
        journal_path = None
    return ApplyReport(tuple(done), tuple(failed), journal_path)


def undo_journal(path: Path) -> UndoReport:
    """Undo the moves in a journal, last one first.

    A file only gets moved back if that's safe: it's still where we put it,
    it's the same size as before, and nothing new has taken its old name.
    """
    _, entries = read_journal(path)
    # The journal lives in <folder>/.download-sorter/, so the folder is two levels up.
    root = path.parent.parent

    restored: list[tuple[Path, Path]] = []
    skipped: list[tuple[Path, str]] = []
    for entry in reversed(entries):
        src, dst = root / entry.source, root / entry.destination

        if not dst.exists():
            # Either we crashed before this move happened (then src is still
            # there and all is well), or the user moved the file since.
            if not src.exists():
                skipped.append((dst, "no longer where download-sorter put it"))
            continue
        if dst.stat().st_size != entry.size:
            skipped.append((dst, "changed since it was moved; left in place"))
            continue
        if src.exists() and not same_file(src, dst):
            skipped.append((dst, f"another file is now named {src.name}; left in place"))
            continue

        try:
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(dst, src)
        except OSError as exc:
            skipped.append((dst, error_message(exc)))
            continue
        restored.append((dst, src))

    # Clean up the folders we created, deepest first, but only if they're empty now.
    created = {root / d for entry in entries for d in entry.created_dirs}
    for folder in sorted(created, key=lambda p: len(p.parts), reverse=True):
        # rmdir fails if the folder isn't empty (you put something in it) or
        # is already gone. Either way, leave it.
        with contextlib.suppress(OSError):
            folder.rmdir()

    return UndoReport(tuple(restored), tuple(skipped), mark_undone(path))
