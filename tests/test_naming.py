from __future__ import annotations

from datetime import date

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from download_sorter.naming import (
    RenameRules,
    Style,
    clean_filename,
    split_suffix,
    strip_copy_markers,
    with_counter,
)

KEBAB = RenameRules()
SNAKE = RenameRules(style=Style.SNAKE)
KEEP = RenameRules(style=Style.KEEP, lowercase=False)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("photo.JPG", ("photo", ".JPG")),
        ("backup.tar.gz", ("backup", ".tar.gz")),
        ("BACKUP.TAR.GZ", ("BACKUP", ".TAR.GZ")),
        ("README", ("README", "")),
        (".bashrc", (".bashrc", "")),
        ("notes v1.2 final", ("notes v1.2 final", "")),
        ("trailing.", ("trailing.", "")),
        ("weird.ext-with-dash", ("weird.ext-with-dash", "")),
        ("archive.verylongextension", ("archive.verylongextension", "")),
        ("파일.한글", ("파일.한글", "")),
    ],
)
def test_split_suffix(name: str, expected: tuple[str, str]) -> None:
    assert split_suffix(name) == expected


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        ("report (1)", "report"),
        ("report(2)", "report"),
        ("report (1) (1)", "report"),
        ("report - Copy", "report"),
        ("report - Copy (3)", "report"),
        ("Copy of report", "report"),
        ("Copy of Copy of report - Copy (2)", "report"),
        ("Tax Return (2024)", "Tax Return (2024)"),  # a year, not a copy counter
        ("photocopy", "photocopy"),
        ("final copy", "final copy"),  # only the exact Windows " - Copy" form
    ],
)
def test_strip_copy_markers(stem: str, expected: str) -> None:
    assert strip_copy_markers(stem) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Quarterly Report FINAL.pdf", "quarterly-report-final.pdf"),
        ("Quarterly Report FINAL (1).pdf", "quarterly-report-final.pdf"),
        ("IMG_2041.JPG", "img-2041.jpg"),
        ("lecture_recording   week 3.mp4", "lecture-recording-week-3.mp4"),
        ("Tom's notes.txt", "toms-notes.txt"),
        ("a  -  b __ c.txt", "a-b-c.txt"),
        ("v1.2.3 release notes.md", "v1.2.3-release-notes.md"),
        ('what?! <draft>: "v2".docx', "what-draft-v2.docx"),
        ("Résumé – Final.docx", "résumé-final.docx"),  # noqa: RUF001  (en dash on purpose)
        ("회의록 6월 둘째주.hwp", "회의록-6월-둘째주.hwp"),
        ("!!!.pdf", "untitled.pdf"),
        ("CON.txt", "con-file.txt"),
        ("dataset.TAR.GZ", "dataset.tar.gz"),
        ("  spaced out  .png", "spaced-out.png"),
    ],
)
def test_kebab(name: str, expected: str) -> None:
    assert clean_filename(name, KEBAB) == expected


def test_snake() -> None:
    assert clean_filename("My Holiday Photo (1).PNG", SNAKE) == "my_holiday_photo.png"


def test_keep_only_fixes_what_is_broken() -> None:
    assert clean_filename("My  Report: Draft (1).PDF", KEEP) == "My Report Draft.PDF"


def test_disabled_rules_leave_name_untouched() -> None:
    assert (
        clean_filename("Weird  Name (1).PDF", RenameRules(enabled=False)) == "Weird  Name (1).PDF"
    )


def test_detected_extension_is_added_only_when_missing() -> None:
    assert clean_filename("invoice_83921", KEBAB, detected_ext="pdf") == "invoice-83921.pdf"
    assert clean_filename("photo.png", KEBAB, detected_ext="jpg") == "photo.png"


def test_date_prefix_is_added_once() -> None:
    rules = RenameRules(date_prefix=True)
    day = date(2026, 6, 12)
    once = clean_filename("Report.pdf", rules, modified=day)
    assert once == "2026-06-12-report.pdf"
    assert clean_filename(once, rules, modified=date(2026, 6, 15)) == once


@pytest.mark.parametrize("style", list(Style))
def test_date_prefix_survives_every_style(style: Style) -> None:
    # Regression: snake style turned "2026-06-12_x" into "2026_06_12_x", which
    # was then not recognised as dated and got a second prefix.
    rules = RenameRules(style=style, date_prefix=True)
    once = clean_filename("x.txt", rules, modified=date(2026, 6, 12))
    assert once.startswith("2026-06-12")
    assert clean_filename(once, rules, modified=date(2030, 1, 1)) == once


def test_long_names_are_cut_on_a_utf8_boundary() -> None:
    name = "가" * 300 + ".txt"  # 900 bytes of stem
    cleaned = clean_filename(name, KEBAB)
    assert cleaned.endswith(".txt")
    assert len(cleaned.encode()) <= 255
    cleaned.encode().decode()  # no broken multi-byte sequence


@pytest.mark.parametrize(
    ("style", "expected"),
    [(Style.KEBAB, "a-2.pdf"), (Style.SNAKE, "a_2.pdf"), (Style.KEEP, "a 2.pdf")],
)
def test_with_counter(style: Style, expected: str) -> None:
    assert with_counter("a.pdf", 2, style) == expected


def test_with_counter_keeps_compound_suffix() -> None:
    assert with_counter("data.tar.gz", 3, Style.KEBAB) == "data-3.tar.gz"


# Property tests: Hypothesis throws random Unicode filenames at the cleaner.

ALL_RULES = st.builds(
    RenameRules,
    style=st.sampled_from(Style),
    lowercase=st.booleans(),
    strip_copy_markers=st.booleans(),
    date_prefix=st.booleans(),
)
FILENAMES = st.text(min_size=1, max_size=300).filter(lambda s: s.strip())
DAY_ONE, DAY_TWO = date(2026, 6, 12), date(2026, 6, 15)


# The @example cases are regressions found by long Hypothesis runs.
@given(name=FILENAMES, rules=ALL_RULES)
@example(name="report (1).pdf", rules=KEBAB)
@example(name="x" * 199 + " (12)", rules=KEEP)
@example(name="İstanbul.txt", rules=KEBAB)
@example(name="0.;.²", rules=KEBAB)  # dots split by a separator: "0..²" then "0.²"
@example(name="0", rules=RenameRules(style=Style.SNAKE, date_prefix=True))  # 2026_06_12_0
@example(name="0" * 200, rules=RenameRules(style=Style.KEEP, date_prefix=True))  # over budget
def test_cleaning_is_idempotent(name: str, rules: RenameRules) -> None:
    once = clean_filename(name, rules, modified=DAY_ONE)
    # A later run sees a different date: an existing prefix must still win.
    assert clean_filename(once, rules, modified=DAY_TWO) == once


@given(name=FILENAMES, rules=ALL_RULES)
def test_output_is_a_valid_filename_everywhere(name: str, rules: RenameRules) -> None:
    out = clean_filename(name, rules)
    assert out
    assert not any(c in out for c in '<>:"/\\|?*')
    assert not any(ord(c) < 32 for c in out)
    assert not out.endswith((" ", "."))
    assert len(out.encode("utf-8")) <= 255
