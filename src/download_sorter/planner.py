"""Working out where every file should go, without moving anything.

The planner reads the disk (to look for name clashes and compare file
contents) but never writes to it. Every decision gets made here, which is
why `plan` can show you exactly what `apply` will do.

When two files want the same name:

1. If an earlier file in this run already took the name, try another one.
2. If a file with that name is already on disk, try another one. Unless
   it has the exact same content, in which case the new file is a duplicate.
3. "Try another one" means name-2.ext, name-3.ext, ... until one is free.

Names are always compared ignoring case. Windows and macOS need that, and on
Linux it's just being careful.
"""

from __future__ import annotations

import hashlib
import os
import unicodedata
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Literal

from .classify import HEAD_BYTES, Classifier
from .config import Settings
from .naming import clean_filename, split_suffix, strip_copy_markers, with_counter
from .scanner import FileEntry, ScanResult, Skipped

MoveKind = Literal["move", "duplicate"]

HASH_CHUNK_SIZE = 1024 * 1024
MAX_COUNTER = 10_000


@dataclass(frozen=True)
class Move:
    source: Path
    destination: Path
    category: str
    kind: MoveKind = "move"
    note: str = ""

    @property
    def renamed(self) -> bool:
        return self.source.name != self.destination.name


@dataclass(frozen=True)
class Plan:
    root: Path
    moves: tuple[Move, ...]
    skipped: tuple[Skipped, ...]
    unchanged: int = 0  # files that were already in the right place with the right name

    @cached_property
    def folders(self) -> dict[str, list[Move]]:
        """The moves grouped by the folder they're going to, sorted by name."""
        groups: dict[str, list[Move]] = {}
        for move in sorted(self.moves, key=lambda m: m.source.name.casefold()):
            folder = self.relative(move.destination.parent)
            groups.setdefault(folder, []).append(move)
        return dict(sorted(groups.items(), key=lambda item: item[0].casefold()))

    @property
    def duplicates(self) -> int:
        return sum(m.kind == "duplicate" for m in self.moves)

    @property
    def renames(self) -> int:
        return sum(m.renamed for m in self.moves)

    def relative(self, path: Path) -> str:
        rel = path.relative_to(self.root).as_posix()
        return "" if rel == "." else rel


def normalize_name(name: str) -> str:
    """For comparing names: same Unicode form (macOS likes NFD) and ignoring case."""
    return unicodedata.normalize("NFC", name).casefold()


def path_key(path: Path) -> str:
    return normalize_name(os.path.normcase(str(path)))


def same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


class Planner:
    def __init__(self, root: Path, settings: Settings) -> None:
        self.root = root
        self.settings = settings
        self.classifier = Classifier(settings.categories)
        # Destinations already taken by earlier files in this run
        self.claimed: set[str] = set()
        # Caches, so we don't hash a file or list a folder twice
        self.hashes: dict[Path, str] = {}
        self.folder_listings: dict[Path, dict[str, Path]] = {}
        # (size, hash) -> where the first file with that content is going
        self.seen_content: dict[tuple[int, str], Path] = {}

    def file_hash(self, path: Path) -> str:
        if path not in self.hashes:
            h = hashlib.sha256()
            with path.open("rb") as fh:
                while chunk := fh.read(HASH_CHUNK_SIZE):
                    h.update(chunk)
            self.hashes[path] = h.hexdigest()
        return self.hashes[path]

    def same_content(self, entry: FileEntry, other: Path) -> bool:
        try:
            # Technically all empty files are identical, but calling them
            # duplicates of each other isn't useful to anyone.
            if entry.size == 0 or other.stat().st_size != entry.size:
                return False
            return self.file_hash(entry.path) == self.file_hash(other)
        except OSError:
            return False

    def folder_for(self, category: str, entry: FileEntry, name: str) -> Path:
        modified = datetime.fromtimestamp(entry.mtime)
        ext = split_suffix(name)[1].lstrip(".").lower() or "no-extension"
        relative = self.settings.layout.format(
            category=category,
            year=f"{modified.year:04d}",
            month=f"{modified.month:02d}",
            ext=ext,
        )
        folder = self.root / relative if relative else self.root

        # The config check should already stop this, but double-check that
        # we're not about to put files outside the folder.
        root = os.path.normcase(os.path.normpath(self.root))
        target = os.path.normcase(os.path.normpath(folder))
        if os.path.commonpath([root, target]) != root:
            raise ValueError(f"layout would place files outside {self.root}: {folder}")
        return folder

    def existing_file(self, candidate: Path) -> Path | None:
        """Return the file on disk that `candidate` would clash with, if there is one.

        I look through the folder listing myself instead of calling exists(),
        so the check ignores case on Linux too. That way a folder synced
        between computers never ends up with both Photo.png and photo.png.
        """
        folder = candidate.parent
        if folder not in self.folder_listings:
            try:
                listing = {normalize_name(p.name): p for p in folder.iterdir()}
            except OSError:  # the folder doesn't exist yet
                listing = {}
            self.folder_listings[folder] = listing
        return self.folder_listings[folder].get(normalize_name(candidate.name))

    def candidate_paths(self, folder: Path, name: str) -> Iterator[Path]:
        """name.ext, then name-2.ext, name-3.ext, ..."""
        yield folder / name
        for n in range(2, MAX_COUNTER):
            yield folder / with_counter(name, n, self.settings.rename.style)
        raise RuntimeError(f"could not find a free name for {name!r} in {folder}")

    def pick_destination(
        self, entry: FileEntry, folder: Path, name: str, *, check_duplicates: bool
    ) -> tuple[Path, Path | None]:
        """Find a free spot for the file.

        Returns (destination, duplicate_of). duplicate_of is set when a file
        with the exact same content is already sitting there.
        """
        for candidate in self.candidate_paths(folder, name):
            if path_key(candidate) in self.claimed:
                continue

            existing = self.existing_file(candidate)
            if existing is None:
                return candidate, None
            if same_file(existing, entry.path):
                # It's the file itself, e.g. we're only changing upper/lower case.
                return candidate, None
            if check_duplicates and self.same_content(entry, existing):
                return existing, existing
        # candidate_paths raises before we ever get here
        raise AssertionError("unreachable")  # pragma: no cover

    def plan_file(self, entry: FileEntry, size_counts: Counter[int]) -> Move | Skipped | None:
        """Decide what to do with one file. None means it's fine where it is."""

        def read_head() -> bytes:
            with entry.path.open("rb") as fh:
                return fh.read(HEAD_BYTES)

        result = self.classifier.classify(entry.name, read_head)
        name = clean_filename(
            entry.name,
            self.settings.rename,
            detected_ext=result.detected_ext,
            modified=datetime.fromtimestamp(entry.mtime).date(),
        )
        note = ""
        if result.detected_ext and self.settings.rename.enabled:
            note = f"type detected from content (.{result.detected_ext})"

        # Is this the same as a file we've already planned in this run?
        # Hashing is slow, so only do it when some other file has the exact
        # same size. Most files don't.
        duplicate_of: Path | None = None
        content_key: tuple[int, str] | None = None
        if entry.size > 0 and size_counts[entry.size] > 1:
            try:
                content_key = (entry.size, self.file_hash(entry.path))
            except OSError as exc:
                return Skipped(entry.path, f"could not read file: {exc.strerror}")
            duplicate_of = self.seen_content.get(content_key)

        folder = self.folder_for(result.category, entry, name)
        if duplicate_of is None:
            destination, duplicate_of = self.pick_destination(
                entry, folder, name, check_duplicates=True
            )
            if duplicate_of is None:
                if destination == entry.path:
                    return None  # already tidy
                self.claimed.add(path_key(destination))
                if content_key:
                    self.seen_content[content_key] = destination
                return Move(entry.path, destination, result.category, "move", note)

        # It's a duplicate. We never delete anything, so either move it to the
        # duplicates folder or leave it where it is.
        original = os.path.relpath(duplicate_of, self.root).replace(os.sep, "/")
        if self.settings.on_duplicate == "skip":
            return Skipped(entry.path, f"identical to {original}")

        dup_folder = self.root / self.settings.duplicates_folder
        destination, _ = self.pick_destination(entry, dup_folder, name, check_duplicates=False)
        self.claimed.add(path_key(destination))
        note = f"identical to {original}"
        return Move(entry.path, destination, result.category, "duplicate", note)


def originals_first(entry: FileEntry) -> tuple[bool, float, str]:
    """Sort key for the order we plan files in.

    Whichever file grabs a name first keeps it, and a later identical file
    becomes the duplicate. So we want the likely originals first: names
    without "(1)" or "Copy of", then the oldest.
    """
    stem = split_suffix(entry.name)[0]
    looks_like_a_copy = strip_copy_markers(stem) != stem
    return (looks_like_a_copy, entry.mtime, entry.name.casefold())


def build_plan(root: Path, scan: ScanResult, settings: Settings) -> Plan:
    """Work out where every scanned file should go. Doesn't change anything."""
    planner = Planner(root, settings)
    size_counts = Counter(f.size for f in scan.files)

    moves: list[Move] = []
    skipped = list(scan.skipped)
    unchanged = 0
    for entry in sorted(scan.files, key=originals_first):
        outcome = planner.plan_file(entry, size_counts)
        if outcome is None:
            unchanged += 1
        elif isinstance(outcome, Skipped):
            skipped.append(outcome)
        else:
            moves.append(outcome)

    return Plan(root=root, moves=tuple(moves), skipped=tuple(skipped), unchanged=unchanged)
