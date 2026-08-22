"""The journal: a log of every move, so any run can be undone.

Each `apply` writes one JSON Lines file into <folder>/.download-sorter/.
The trick is that each move gets written (and fsync'd) to the log *before*
the file is actually moved. So if the program crashes or the power goes out
halfway through, the log still lists everything that might have moved, and
`undo` just checks the disk to see which ones really did.

Paths are stored relative to the folder, so the journal still works if you
move or sync the whole folder somewhere else.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self

JOURNAL_DIRNAME = ".download-sorter"
FORMAT_VERSION = 1
UNDONE_SUFFIX = ".undone.jsonl"


class JournalError(Exception):
    pass


@dataclass(frozen=True)
class JournalEntry:
    seq: int
    source: str
    destination: str
    size: int
    created_dirs: tuple[str, ...]


@dataclass(frozen=True)
class JournalInfo:
    path: Path
    started: datetime
    moves: int
    undone: bool


def relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


class JournalWriter:
    """Writes the journal for one `apply` run. Use it as a `with` block."""

    def __init__(self, root: Path) -> None:
        self.root = root
        directory = root / JOURNAL_DIRNAME
        directory.mkdir(exist_ok=True)
        started = datetime.now()

        # The Windows clock only ticks every ~15ms, so two runs in a row can
        # get the same timestamp. Adding -000, -001, ... keeps the names unique
        # and they still sort in the right order.
        for n in range(1000):
            self.path = directory / f"{started:%Y%m%d-%H%M%S}-{n:03d}.jsonl"
            try:
                self._file = self.path.open("x", encoding="utf-8")
                break
            except FileExistsError:
                continue
        else:
            raise JournalError(f"too many journals in {directory} for one second")

        self._write(
            {"download-sorter": FORMAT_VERSION, "started": started.isoformat(timespec="seconds")}
        )

    def _write(self, record: dict[str, Any]) -> None:
        self._file.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._file.flush()
        os.fsync(self._file.fileno())  # make sure it's really on disk before we move anything

    def intend(
        self, seq: int, source: Path, destination: Path, size: int, created_dirs: list[Path]
    ) -> None:
        """Log a move we're about to make."""
        self._write(
            {
                "seq": seq,
                "src": relative(source, self.root),
                "dst": relative(destination, self.root),
                "size": size,
                "dirs": [relative(d, self.root) for d in created_dirs],
            }
        )

    def failed(self, seq: int) -> None:
        """Log that move number seq didn't happen after all."""
        self._write({"failed": seq})

    def close(self) -> None:
        self._file.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def read_journal(path: Path) -> tuple[datetime, list[JournalEntry]]:
    """Read a journal and return when it started and the moves that may have happened."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise JournalError(f"cannot read journal {path}: {exc.strerror}") from None
    if not lines:
        raise JournalError(f"empty journal: {path}")

    records: list[dict[str, Any]] = []
    for i, line in enumerate(lines):
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            is_last_line = i == len(lines) - 1
            if is_last_line:
                # We crashed in the middle of writing this line. Everything
                # before it is fine, so just ignore it.
                break
            raise JournalError(f"corrupt journal {path} at line {i + 1}") from None

    header, moves = records[0], records[1:]
    if header.get("download-sorter") != FORMAT_VERSION:
        raise JournalError(f"unsupported journal format in {path}")
    started = datetime.fromisoformat(header["started"])

    failed = {r["failed"] for r in moves if "failed" in r}
    entries = []
    for r in moves:
        if "seq" not in r or r["seq"] in failed:
            continue
        entries.append(
            JournalEntry(
                seq=r["seq"],
                source=r["src"],
                destination=r["dst"],
                size=r["size"],
                created_dirs=tuple(r.get("dirs", ())),
            )
        )
    return started, entries


def list_journals(root: Path) -> list[JournalInfo]:
    """All the journals for a folder, newest first. Broken ones are skipped."""
    directory = root / JOURNAL_DIRNAME
    if not directory.is_dir():
        return []

    infos = []
    for path in directory.glob("*.jsonl"):
        try:
            started, entries = read_journal(path)
        except JournalError:
            continue
        undone = path.name.endswith(UNDONE_SUFFIX)
        infos.append(JournalInfo(path, started, len(entries), undone))

    # The filenames start with the date, so sorting by name sorts by time.
    infos.sort(key=lambda info: info.path.name, reverse=True)
    return infos


def mark_undone(path: Path) -> Path:
    """Rename the journal to *.undone.jsonl so we don't undo it twice."""
    new_path = path.with_name(path.name.removesuffix(".jsonl") + UNDONE_SUFFIX)
    path.rename(new_path)
    return new_path
