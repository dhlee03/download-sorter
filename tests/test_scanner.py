from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from download_sorter.scanner import scan

from .conftest import MakeFiles


def names(paths: object) -> list[str]:
    return [p.name for p in paths]  # type: ignore[attr-defined]


def test_lists_top_level_files_only(make_files: MakeFiles) -> None:
    root = make_files({"a.pdf": b"a", "B.png": b"b", "sorted/inner.txt": b"c"})
    result = scan(root, min_age_seconds=60)
    assert names(f.path for f in result.files) == ["a.pdf", "B.png"]
    assert result.skipped == ()


def test_skips_in_progress_downloads(make_files: MakeFiles) -> None:
    root = make_files(
        {"movie.mkv.crdownload": b"", "song.mp3.part": b"", "song.mp3": b"", "ok.txt": b"x"}
    )
    result = scan(root, min_age_seconds=60)
    assert names(f.path for f in result.files) == ["ok.txt"]
    reasons = {s.path.name: s.reason for s in result.skipped}
    assert reasons["movie.mkv.crdownload"] == "download in progress"
    # Firefox's placeholder for the file it is still writing
    assert reasons["song.mp3"] == "download in progress (placeholder)"


def test_skips_recently_modified_files(make_files: MakeFiles) -> None:
    root = make_files({"old.pdf": b"o"})
    make_files({"fresh.pdf": b"f"}, age=5)
    result = scan(root, min_age_seconds=120)
    assert names(f.path for f in result.files) == ["old.pdf"]
    assert "may still be in use" in result.skipped[0].reason


def test_now_is_injectable(make_files: MakeFiles) -> None:
    root = make_files({"a.pdf": b"a"}, age=0)
    assert scan(root, min_age_seconds=60).files == ()
    assert len(scan(root, min_age_seconds=60, now=time.time() + 3600).files) == 1


def test_ignores_hidden_and_system_files(make_files: MakeFiles) -> None:
    root = make_files({".hidden": b"h", "desktop.ini": b"d", "Thumbs.db": b"t", "a.txt": b"a"})
    result = scan(root, min_age_seconds=0)
    assert names(f.path for f in result.files) == ["a.txt"]
    assert result.skipped == ()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need admin rights on Windows")
def test_reports_symlinks(make_files: MakeFiles) -> None:
    root = make_files({"real.txt": b"r"})
    (root / "link.txt").symlink_to(root / "real.txt")
    result = scan(root, min_age_seconds=0)
    assert names(f.path for f in result.files) == ["real.txt"]
    assert result.skipped[0].reason == "symbolic link"


def test_missing_folder(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        scan(tmp_path / "nope", min_age_seconds=0)
