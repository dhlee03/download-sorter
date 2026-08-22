from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from download_sorter.config import Settings
from download_sorter.naming import RenameRules
from download_sorter.planner import Plan, build_plan
from download_sorter.scanner import scan

from .conftest import JPG, PDF, PNG, MakeFiles, snapshot


def plan_for(root: Path, settings: Settings | None = None) -> Plan:
    settings = settings or Settings()
    return build_plan(root, scan(root, min_age_seconds=0), settings)


def mapping(plan: Plan) -> dict[str, str]:
    return {m.source.name: plan.relative(m.destination) for m in plan.moves}


def test_sorts_and_renames(make_files: MakeFiles) -> None:
    root = make_files({"Report FINAL.pdf": PDF, "IMG_1.JPG": JPG, "song.mp3": b"ID3"})
    assert mapping(plan_for(root)) == {
        "Report FINAL.pdf": "Documents/report-final.pdf",
        "IMG_1.JPG": "Images/img-1.jpg",
        "song.mp3": "Audio/song.mp3",
    }


def test_planning_never_touches_the_disk(make_files: MakeFiles) -> None:
    root = make_files({"a b.pdf": PDF, "c.png": PNG, "c (1).png": PNG})
    before = snapshot(root)
    plan_for(root)
    assert snapshot(root) == before
    assert not (root / ".download-sorter").exists()


def test_name_collision_with_different_content_gets_a_counter(make_files: MakeFiles) -> None:
    root = make_files({"Documents/report.pdf": PDF + b"old", "report.pdf": PDF + b"new"})
    assert mapping(plan_for(root)) == {"report.pdf": "Documents/report-2.pdf"}


def test_collision_inside_one_batch(make_files: MakeFiles) -> None:
    root = make_files({"My Report.pdf": PDF + b"1", "my_report.pdf": PDF + b"2"})
    assert sorted(mapping(plan_for(root)).values()) == [
        "Documents/my-report-2.pdf",
        "Documents/my-report.pdf",
    ]


def test_identical_file_already_sorted_is_a_duplicate(make_files: MakeFiles) -> None:
    root = make_files({"Documents/report.pdf": PDF + b"same", "report (1).pdf": PDF + b"same"})
    plan = plan_for(root)
    (move,) = plan.moves
    assert move.kind == "duplicate"
    assert plan.relative(move.destination) == "_Duplicates/report.pdf"
    assert move.note == "identical to Documents/report.pdf"


def test_identical_files_in_one_batch_keep_the_original(make_files: MakeFiles) -> None:
    # "(1)" sorts before "." but the unmarked file must still win the clean name.
    root = make_files({"report (1).pdf": PDF + b"same", "report.pdf": PDF + b"same"})
    plan = plan_for(root)
    by_source = {m.source.name: m for m in plan.moves}
    assert by_source["report.pdf"].kind == "move"
    assert plan.relative(by_source["report.pdf"].destination) == "Documents/report.pdf"
    assert by_source["report (1).pdf"].kind == "duplicate"


def test_empty_files_are_never_duplicates(make_files: MakeFiles) -> None:
    root = make_files({"a.txt": b"", "b.txt": b""})
    assert all(m.kind == "move" for m in plan_for(root).moves)


def test_duplicates_can_be_left_alone(make_files: MakeFiles) -> None:
    root = make_files({"x.png": PNG, "x (1).png": PNG})
    plan = plan_for(root, Settings(on_duplicate="skip"))
    assert mapping(plan) == {"x.png": "Images/x.png"}
    assert [(s.path.name, s.reason) for s in plan.skipped] == [
        ("x (1).png", "identical to Images/x.png")
    ]


def test_collisions_are_case_insensitive(make_files: MakeFiles) -> None:
    root = make_files({"Images/Photo.png": PNG + b"1", "photo.png": PNG + b"2"})
    assert mapping(plan_for(root)) == {"photo.png": "Images/photo-2.png"}


def test_case_insensitive_duplicate_names_the_real_file(make_files: MakeFiles) -> None:
    root = make_files({"Images/Photo.png": PNG, "photo (1).png": PNG})
    (move,) = plan_for(root).moves
    assert move.kind == "duplicate"
    assert move.note == "identical to Images/Photo.png"


def test_layout_template(make_files: MakeFiles) -> None:
    root = make_files({"a.pdf": PDF})
    plan = plan_for(root, Settings(layout="{category}/{year}-{month}"))
    (dest,) = mapping(plan).values()
    category, period, name = dest.split("/")
    assert (category, name) == ("Documents", "a.pdf")
    assert re.fullmatch(r"\d{4}-\d{2}", period)


def test_rename_in_place(make_files: MakeFiles) -> None:
    root = make_files({"My File.PDF": PDF, "tidy.pdf": PDF + b"x"})
    plan = plan_for(root, Settings(layout=""))
    assert mapping(plan) == {"My File.PDF": "my-file.pdf"}
    assert plan.unchanged == 1


def test_no_rename_only_moves(make_files: MakeFiles) -> None:
    root = make_files({"My File (1).PDF": PDF})
    settings = dataclasses.replace(Settings(), rename=RenameRules(enabled=False))
    assert mapping(plan_for(root, settings)) == {"My File (1).PDF": "Documents/My File (1).PDF"}


def test_missing_extension_is_restored(make_files: MakeFiles) -> None:
    root = make_files({"invoice_83921": PDF})
    plan = plan_for(root)
    assert mapping(plan) == {"invoice_83921": "Documents/invoice-83921.pdf"}
    assert "detected from content" in plan.moves[0].note


def test_custom_category(make_files: MakeFiles) -> None:
    root = make_files({"logo.fig": b"fig"})
    settings = Settings(categories={**Settings().categories, "Design": ("fig",)})
    assert mapping(plan_for(root, settings)) == {"logo.fig": "Design/logo.fig"}


def test_summary_counts(make_files: MakeFiles) -> None:
    root = make_files({"A.pdf": PDF, "b.pdf": PDF + b"b", "b (1).pdf": PDF + b"b"})
    plan = plan_for(root)
    assert (len(plan.moves), plan.renames, plan.duplicates) == (3, 2, 1)
    assert list(plan.folders) == ["_Duplicates", "Documents"]


@pytest.mark.parametrize("layout", ["../{category}", "{category}/../../x"])
def test_layout_escaping_root_is_refused(make_files: MakeFiles, layout: str) -> None:
    root = make_files({"a.pdf": PDF})
    with pytest.raises(ValueError, match="outside"):
        plan_for(root, Settings(layout=layout))
