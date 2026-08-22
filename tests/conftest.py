from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

PDF = b"%PDF-1.7\n"
PNG = b"\x89PNG\r\n\x1a\n"
JPG = b"\xff\xd8\xff\xe0"
ZIP = b"PK\x03\x04"

MakeFiles = Callable[..., Path]


@pytest.fixture
def downloads(tmp_path: Path) -> Path:
    folder = tmp_path / "Downloads"
    folder.mkdir()
    return folder


@pytest.fixture
def make_files(downloads: Path) -> MakeFiles:
    """Create files under the downloads fixture, back-dated so scans pick them up."""

    def _make(files: Mapping[str, bytes], *, age: float = 3600.0) -> Path:
        stamp = time.time() - age
        for rel, content in files.items():
            path = downloads / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            os.utime(path, (stamp, stamp))
        return downloads

    return _make


def snapshot(root: Path) -> dict[str, bytes]:
    """Every regular file under ``root`` (excluding download-sorter's journal) and its bytes."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".download-sorter" not in p.parts
    }
