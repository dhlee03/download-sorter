from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from download_sorter import __version__
from download_sorter.cli import main
from download_sorter.render import display_width, fit

from .conftest import PDF, PNG, MakeFiles, snapshot

Capsys = pytest.CaptureFixture[str]


@pytest.fixture(autouse=True)
def _no_color(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("FORCE_COLOR", raising=False)


def run(capsys: Capsys, *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_plan_previews_without_changing_anything(make_files: MakeFiles, capsys: Capsys) -> None:
    root = make_files({"My Report (1).pdf": PDF, "pic.png": PNG})
    before = snapshot(root)

    code, out, _ = run(capsys, "plan", str(root), "--min-age", "0")

    assert code == 0
    assert "Documents/" in out
    assert "my-report.pdf" in out
    assert "2 files into 2 folders" in out
    assert "Nothing has been changed" in out
    assert snapshot(root) == before


def test_plan_json(make_files: MakeFiles, capsys: Capsys) -> None:
    root = make_files({"A B.pdf": PDF, "x.crdownload": b""})
    code, out, _ = run(capsys, "plan", str(root), "--json", "--min-age", "0")
    data = json.loads(out)
    assert code == 0
    assert data["moves"] == [
        {
            "source": "A B.pdf",
            "destination": "Documents/a-b.pdf",
            "category": "Documents",
            "kind": "move",
            "renamed": True,
            "note": "",
        }
    ]
    assert data["skipped"] == [{"path": "x.crdownload", "reason": "download in progress"}]


def test_flags_override_config(make_files: MakeFiles, capsys: Capsys, tmp_path: Path) -> None:
    root = make_files({"My File.pdf": PDF})
    config = tmp_path / "download-sorter.toml"
    config.write_text('[rename]\nstyle = "keep"\n', encoding="utf-8")
    _, out, _ = run(capsys, "plan", str(root), "-c", str(config), "--style", "snake", "--json")
    assert json.loads(out)["moves"][0]["destination"] == "Documents/my_file.pdf"


def test_apply_then_undo_round_trip(make_files: MakeFiles, capsys: Capsys) -> None:
    root = make_files({"My Report.pdf": PDF, "pic (1).png": PNG, "pic.png": PNG})
    before = snapshot(root)

    code, out, _ = run(capsys, "apply", str(root), "--yes")
    assert code == 0
    assert "Moved 3 files" in out
    assert snapshot(root) != before

    code, out, _ = run(capsys, "history", str(root))
    assert "3 files" in out
    assert "can undo" in out

    code, out, _ = run(capsys, "undo", str(root), "--yes")
    assert code == 0
    assert "Restored 3 files" in out
    assert snapshot(root) == before

    code, out, _ = run(capsys, "undo", str(root), "--yes")
    assert "Nothing to undo" in out


def test_apply_needs_confirmation_when_not_interactive(
    make_files: MakeFiles, capsys: Capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    root = make_files({"a.pdf": PDF})
    before = snapshot(root)
    code, _, err = run(capsys, "apply", str(root))
    assert code == 2
    assert "--yes" in err
    assert snapshot(root) == before


def test_apply_can_be_declined(
    make_files: MakeFiles, capsys: Capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    root = make_files({"a.pdf": PDF})
    before = snapshot(root)
    code, out, _ = run(capsys, "apply", str(root))
    assert code == 1
    assert "Nothing was changed" in out
    assert snapshot(root) == before


def test_clean_folder(downloads: Path, capsys: Capsys) -> None:
    code, out, _ = run(capsys, "plan", str(downloads))
    assert code == 0
    assert "Nothing to tidy" in out


def test_only_skipped_files(make_files: MakeFiles, capsys: Capsys) -> None:
    root = make_files({"a.pdf.crdownload": b""})
    _, out, _ = run(capsys, "plan", str(root))
    assert "Nothing to move · 1 left alone" in out
    assert "0 files" not in out


def test_bare_command_is_a_safe_preview(
    make_files: MakeFiles, capsys: Capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_files({"a.pdf": PDF})
    monkeypatch.setattr("download_sorter.cli.default_downloads_dir", lambda: root)
    before = snapshot(root)
    code, out, _ = run(capsys, "--no-color")
    assert code == 0
    assert "Documents/" in out
    assert snapshot(root) == before


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["plan", "{missing}"], "not a folder"),
        (["plan", "{root}", "--layout", "../{{category}}"], "must stay inside"),
        (["plan", "{root}", "--min-age", "-5"], "must not be negative"),
        (["plan", "{root}", "-c", "{root}/nope.toml"], "config file not found"),
    ],
)
def test_usage_errors(downloads: Path, capsys: Capsys, argv: list[str], message: str) -> None:
    args = [a.format(root=downloads, missing=downloads / "missing") for a in argv]
    code, _, err = run(capsys, *args)
    assert code == 2
    assert message in err


def test_config_prints_valid_toml(capsys: Capsys) -> None:
    code, out, _ = run(capsys, "config")
    assert code == 0
    tomllib.loads(out)


def test_config_path(capsys: Capsys) -> None:
    _, out, _ = run(capsys, "config", "--path")
    assert out.strip().endswith("config.toml")


def test_version(capsys: Capsys) -> None:
    with pytest.raises(SystemExit):
        main(["--version"])
    assert __version__ in capsys.readouterr().out


def test_wide_characters_align() -> None:
    assert display_width("회의록") == 6
    assert display_width(fit("회의록", 10)) == 10
    assert fit("abcdefghij", 5) == "abcd…"
    assert display_width(fit("회의록회의록", 5)) == 5
