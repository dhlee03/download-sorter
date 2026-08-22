from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from download_sorter.config import Settings
from download_sorter.executor import apply_plan, undo_journal
from download_sorter.journal import JournalError, list_journals, read_journal
from download_sorter.planner import Plan, build_plan
from download_sorter.scanner import scan

from .conftest import JPG, PDF, PNG, MakeFiles, snapshot

MESSY = {
    "Report FINAL.pdf": PDF + b"r",
    "Report FINAL (1).pdf": PDF + b"r",
    "IMG_1.JPG": JPG,
    "Screen Shot.png": PNG,
    "invoice_42": PDF + b"i",
    "notes.txt": b"milk",
    "Old Stuff/keep.txt": b"untouched",
}


def plan_for(root: Path, settings: Settings | None = None) -> Plan:
    return build_plan(root, scan(root, min_age_seconds=0), settings or Settings())


def test_apply_moves_files_and_keeps_every_byte(make_files: MakeFiles) -> None:
    root = make_files(MESSY)
    before = snapshot(root)
    report = apply_plan(plan_for(root))

    after = snapshot(root)
    assert sorted(after.values()) == sorted(before.values())  # nothing lost, nothing changed
    assert set(after) == {
        "_Duplicates/report-final.pdf",
        "Documents/invoice-42.pdf",
        "Documents/notes.txt",
        "Documents/report-final.pdf",
        "Images/img-1.jpg",
        "Images/screen-shot.png",
        "Old Stuff/keep.txt",
    }
    assert len(report.done) == 6
    assert report.failed == ()
    assert report.journal is not None


def test_running_twice_is_a_no_op(make_files: MakeFiles) -> None:
    root = make_files(MESSY)
    apply_plan(plan_for(root))
    assert plan_for(root).moves == ()


def test_undo_restores_the_exact_original_tree(make_files: MakeFiles) -> None:
    root = make_files(MESSY)
    before = snapshot(root)
    report = apply_plan(plan_for(root))
    assert report.journal is not None

    undo = undo_journal(report.journal)

    assert snapshot(root) == before
    assert undo.skipped == ()
    assert len(undo.restored) == 6
    # Folders download-sorter created are gone; the user's own folder is not.
    assert sorted(p.name for p in root.iterdir() if p.is_dir()) == [".download-sorter", "Old Stuff"]


def test_undo_never_clobbers_a_new_file(make_files: MakeFiles) -> None:
    root = make_files({"a.pdf": PDF})
    report = apply_plan(plan_for(root))
    assert report.journal is not None
    (root / "a.pdf").write_bytes(b"a brand new download with the same name")

    undo = undo_journal(report.journal)

    assert undo.restored == ()
    assert "another file is now named a.pdf" in undo.skipped[0][1]
    assert (root / "Documents" / "a.pdf").read_bytes() == PDF
    assert (root / "a.pdf").read_bytes().startswith(b"a brand new")


def test_undo_skips_files_changed_since(make_files: MakeFiles) -> None:
    root = make_files({"a.txt": b"short"})
    report = apply_plan(plan_for(root))
    assert report.journal is not None
    (root / "Documents" / "a.txt").write_bytes(b"edited after tidying")

    undo = undo_journal(report.journal)
    assert "changed since" in undo.skipped[0][1]
    assert not (root / "a.txt").exists()


def test_undo_skips_files_the_user_moved_away(make_files: MakeFiles) -> None:
    root = make_files({"a.txt": b"a"})
    report = apply_plan(plan_for(root))
    assert report.journal is not None
    (root / "Documents" / "a.txt").unlink()
    undo = undo_journal(report.journal)
    assert undo.skipped[0][1] == "no longer where download-sorter put it"


def test_apply_refuses_to_overwrite_a_file_that_appeared(make_files: MakeFiles) -> None:
    root = make_files({"a.txt": b"mine"})
    plan = plan_for(root)
    (root / "Documents").mkdir()
    (root / "Documents" / "a.txt").write_bytes(b"theirs")

    report = apply_plan(plan)

    assert report.done == ()
    assert "not overwriting" in report.failed[0][1]
    assert (root / "Documents" / "a.txt").read_bytes() == b"theirs"
    assert (root / "a.txt").read_bytes() == b"mine"
    assert report.journal is None  # nothing happened, so nothing to undo


def test_one_failure_does_not_stop_the_rest(make_files: MakeFiles) -> None:
    root = make_files({"a.txt": b"a", "b.txt": b"b"})
    plan = plan_for(root)
    (root / "a.txt").unlink()  # vanishes between plan and apply
    report = apply_plan(plan)
    assert [m.source.name for m in report.done] == ["b.txt"]
    assert "gone" in report.failed[0][1]


def test_journal_written_before_move_survives_a_crash(make_files: MakeFiles) -> None:
    """Simulate dying between journalling a move and making it."""
    root = make_files({"a.txt": b"a", "b.txt": b"b"})
    report = apply_plan(plan_for(root))
    assert report.journal is not None
    # Pretend the second move never happened: put b back and keep its journal line.
    shutil.move(root / "Documents" / "b.txt", root / "b.txt")

    undo = undo_journal(report.journal)

    assert {p.name for _, p in undo.restored} == {"a.txt"}
    assert undo.skipped == ()  # the never-made move is silently ignored
    assert snapshot(root) == {"a.txt": b"a", "b.txt": b"b"}


def test_torn_last_journal_line_is_tolerated(make_files: MakeFiles) -> None:
    root = make_files({"a.txt": b"a"})
    report = apply_plan(plan_for(root))
    assert report.journal is not None
    with report.journal.open("a", encoding="utf-8") as fh:
        fh.write('{"seq": 9, "src": "x')  # crash mid-write
    _, entries = read_journal(report.journal)
    assert [e.source for e in entries] == ["a.txt"]


def test_corrupt_journal_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "j.jsonl"
    path.write_text('{"download-sorter": 1, "started": "2026-01-01T00:00:00"}\nnot json\n{}\n')
    with pytest.raises(JournalError, match="line 2"):
        read_journal(path)


def test_journal_is_relative_and_human_readable(make_files: MakeFiles) -> None:
    root = make_files({"My File.pdf": PDF})
    report = apply_plan(plan_for(root))
    assert report.journal is not None
    lines = [json.loads(line) for line in report.journal.read_text("utf-8").splitlines()]
    assert lines[1] == {
        "seq": 0,
        "src": "My File.pdf",
        "dst": "Documents/my-file.pdf",
        "size": len(PDF),
        "dirs": ["Documents"],
    }


def test_history_and_undo_order(make_files: MakeFiles) -> None:
    root = make_files({"a.txt": b"a"})
    first = apply_plan(plan_for(root)).journal
    make_files({"b.png": PNG})
    second = apply_plan(plan_for(root)).journal
    assert first
    assert second

    journals = list_journals(root)
    assert [j.path for j in journals] == [second, first]
    assert not any(j.undone for j in journals)

    undo_journal(second)
    assert [j.undone for j in list_journals(root)] == [True, False]
    assert (root / "b.png").exists()
    assert not (root / "a.txt").exists()
