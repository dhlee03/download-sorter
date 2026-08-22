from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from download_sorter.config import (
    DEFAULT_CONFIG_TOML,
    ConfigError,
    Settings,
    load_settings,
    merge_categories,
    settings_from_mapping,
    validate_layout,
)
from download_sorter.naming import Style


def test_starter_config_matches_built_in_defaults() -> None:
    assert settings_from_mapping(tomllib.loads(DEFAULT_CONFIG_TOML)) == Settings()


def test_partial_config_keeps_other_defaults() -> None:
    settings = settings_from_mapping({"rename": {"style": "snake"}})
    assert settings.rename.style is Style.SNAKE
    assert settings.rename.lowercase is True
    assert settings.layout == "{category}"


def test_integer_age_is_accepted() -> None:
    assert settings_from_mapping({"organize": {"min_age_seconds": 30}}).min_age_seconds == 30.0


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"rename": {"style": "camel"}}, "rename.style: expected one of kebab, snake, keep"),
        ({"rename": {"lowercase": "yes"}}, "rename.lowercase: expected bool"),
        ({"rename": {"lowercsae": True}}, "unknown key(s) in [rename]: lowercsae"),
        ({"organise": {}}, "unknown key(s) in top level: organise"),
        ({"organize": {"min_age_seconds": True}}, "expected float"),
        ({"organize": {"min_age_seconds": -1}}, "must not be negative"),
        ({"organize": {"on_duplicate": "delete"}}, "expected move or skip"),
        ({"organize": {"duplicates_folder": "../elsewhere"}}, "single folder name"),
        ({"organize": {"layout": "{type}"}}, "unknown placeholder"),
        ({"categories": {"..": ["x"]}}, "single folder name"),
        ({"categories": {"Design": "fig"}}, "expected a list"),
    ],
)
def test_invalid_config_names_the_problem(data: dict[str, object], message: str) -> None:
    with pytest.raises(ConfigError, match=re.escape(message)):
        settings_from_mapping(data)


@pytest.mark.parametrize("layout", ["{category}", "{category}/{year}-{month}", "", "{ext}"])
def test_valid_layouts(layout: str) -> None:
    validate_layout(layout)


@pytest.mark.parametrize(
    "layout", ["../{category}", "a/../../{category}", "/abs/{category}", "{category", "{0}"]
)
def test_layouts_cannot_escape_or_be_malformed(layout: str) -> None:
    with pytest.raises(ConfigError):
        validate_layout(layout)


def test_category_override_moves_extensions() -> None:
    merged = merge_categories({"Images": ("png", "jpg"), "Docs": ("pdf",)}, {"Shots": ["PNG"]})
    assert merged == {"Images": ("jpg",), "Docs": ("pdf",), "Shots": ("png",)}


def test_category_emptied_by_override_disappears() -> None:
    merged = merge_categories({"Fonts": ("ttf",)}, {"Type": [".ttf"]})
    assert merged == {"Type": ("ttf",)}


def test_load_settings_from_file(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    path.write_text('[organize]\nlayout = "{category}/{year}"\n', encoding="utf-8")
    assert load_settings(path).layout == "{category}/{year}"


def test_explicit_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path / "missing.toml")


def test_bad_toml_reports_the_file(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    path.write_text("[rename\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"c\.toml"):
        load_settings(path)
