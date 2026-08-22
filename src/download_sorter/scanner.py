"""Finding the files we're allowed to move.

This errs on the side of leaving things alone. It only looks at the top level
of the folder (if you made sub-folders, you've already sorted those), and it
skips anything that might still be downloading.
"""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path

# Temp files that browsers and download tools write while a download is
# still going. Moving one of these breaks the download.
PARTIAL_SUFFIXES = {
    ".crdownload",  # Chrome, Edge, Brave
    ".part",  # Firefox
    ".partial",  # old Edge, IE
    ".download",  # Safari
    ".opdownload",  # Opera
    ".filepart",  # WinSCP
    ".aria2",  # aria2
    ".!ut",  # uTorrent
    ".!qb",  # qBittorrent
    ".tmp",
}

# Files the OS drops everywhere. Never move them, and don't bother reporting them.
IGNORED_NAMES = {"desktop.ini", "thumbs.db", ".ds_store", ".localized"}


@dataclass(frozen=True)
class FileEntry:
    path: Path
    size: int
    mtime: float

    @property
    def name(self) -> str:
        return self.path.name


@dataclass(frozen=True)
class Skipped:
    path: Path
    reason: str


@dataclass(frozen=True)
class ScanResult:
    files: tuple[FileEntry, ...]
    skipped: tuple[Skipped, ...]


def is_hidden(name: str, st: os.stat_result) -> bool:
    if name.startswith("."):
        return True
    # Windows has a separate "hidden" flag. On other systems this is just 0.
    attributes = getattr(st, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0))


def describe_age(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 120:
        return f"{seconds}s"
    return f"{seconds // 60} min"


def scan(root: Path, *, min_age_seconds: float, now: float | None = None) -> ScanResult:
    """List the files directly inside root that are safe to sort.

    Anything changed in the last min_age_seconds is skipped, since a browser
    might still be writing to it. You can pass `now` in tests to fake the time.
    """
    if not root.is_dir():
        raise NotADirectoryError(f"not a folder: {root}")
    if now is None:
        now = time.time()

    with os.scandir(root) as it:
        children = sorted(it, key=lambda e: e.name.casefold())
    all_names = {e.name.casefold() for e in children}

    files: list[FileEntry] = []
    skipped: list[Skipped] = []
    for entry in children:
        path = Path(entry.path)
        if entry.is_symlink():
            skipped.append(Skipped(path, "symbolic link"))
            continue
        if not entry.is_file(follow_symlinks=False):
            continue  # leave folders where they are

        st = entry.stat(follow_symlinks=False)
        if entry.name.casefold() in IGNORED_NAMES or is_hidden(entry.name, st):
            continue

        suffix = os.path.splitext(entry.name)[1].casefold()
        if suffix in PARTIAL_SUFFIXES:
            skipped.append(Skipped(path, "download in progress"))
            continue

        # While Firefox downloads "movie.mkv" it writes to "movie.mkv.part" and
        # also leaves an empty "movie.mkv" to hold the name. If we moved that
        # empty file the download would fail when it finishes.
        if any((entry.name + s).casefold() in all_names for s in PARTIAL_SUFFIXES):
            skipped.append(Skipped(path, "download in progress (placeholder)"))
            continue

        age = now - st.st_mtime
        if age < min_age_seconds:
            reason = f"modified {describe_age(age)} ago, may still be in use"
            skipped.append(Skipped(path, reason))
            continue

        files.append(FileEntry(path=path, size=st.st_size, mtime=st.st_mtime))

    return ScanResult(files=tuple(files), skipped=tuple(skipped))
