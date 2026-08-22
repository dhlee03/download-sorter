"""Settings: the defaults, the optional TOML config file, and checking it.

If something in the config is wrong, the error names the exact key, like
"rename.style: expected one of kebab, snake, keep, got 'camel'". I'd rather
fail loudly than quietly ignore a typo and do something you didn't ask for.
"""

from __future__ import annotations

import os
import string
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Any, Literal, TypeVar, cast

from .classify import DEFAULT_CATEGORIES
from .naming import RenameRules, Style

DuplicatePolicy = Literal["move", "skip"]
LAYOUT_FIELDS = {"category", "year", "month", "ext"}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    rename: RenameRules = field(default_factory=RenameRules)
    layout: str = "{category}"
    on_duplicate: DuplicatePolicy = "move"
    duplicates_folder: str = "_Duplicates"
    min_age_seconds: float = 120.0
    categories: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: dict(DEFAULT_CATEGORIES)
    )


DEFAULT_CONFIG_TOML = """\
# download-sorter configuration
# Save as the path printed by `download-sorter config --path`, or pass --config FILE.
# Every key is optional; anything you leave out keeps its default.

[rename]
enabled = true              # set false to only move files, never rename them
style = "kebab"             # kebab: my-file.pdf | snake: my_file.pdf | keep: My File.pdf
lowercase = true
strip_copy_markers = true   # "report (1).pdf", "report - Copy.pdf", "Copy of report.pdf"
date_prefix = false         # true: 2026-06-12-report.pdf (date the file was last modified)

[organize]
# Where each file goes, relative to the folder being tidied.
# Placeholders: {category} {year} {month} {ext}.  Use "" to rename in place.
layout = "{category}"
on_duplicate = "move"       # move: into duplicates_folder | skip: leave it where it is
duplicates_folder = "_Duplicates"
min_age_seconds = 120       # ignore files changed more recently than this

# Add categories, or replace the extension list of a built-in one.
# An extension listed here is removed from whichever category had it before.
# [categories]
# Screenshots = ["png"]
# Design = ["fig", "sketch", "xd", "psd"]
"""

T = TypeVar("T")


def get_value(table: Mapping[str, Any], key: str, kind: type[T], where: str, default: T) -> T:
    """Read table[key], making sure it's the right type. Missing keys get the default."""
    if key not in table:
        return default
    value = table[key]

    # Careful: in Python, True is an int too. Don't let `min_age_seconds = true` through.
    if isinstance(value, bool) and kind is not bool:
        raise ConfigError(f"{where}.{key}: expected {kind.__name__}, got {value!r}")
    # Writing `min_age_seconds = 60` in TOML gives an int, which is fine for a float.
    if kind is float and isinstance(value, int):
        return cast(T, float(value))
    if not isinstance(value, kind):
        raise ConfigError(f"{where}.{key}: expected {kind.__name__}, got {value!r}")
    return value


def reject_unknown_keys(table: Mapping[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        label = f"[{where}]" if where else "top level"
        raise ConfigError(f"unknown key(s) in {label}: {', '.join(unknown)}")


def check_folder_name(name: str, what: str) -> None:
    """Make sure name is one plain folder name, not a path."""
    pure = PurePath(name)
    if not name or name in {".", ".."} or len(pure.parts) != 1 or pure.is_absolute():
        raise ConfigError(f"{what} must be a single folder name, got {name!r}")
    if any(c in name for c in '<>:"/\\|?*'):
        raise ConfigError(f"{what} contains a character that is not allowed: {name!r}")


def validate_layout(layout: str) -> None:
    """Reject unknown placeholders, and layouts that would put files outside the folder."""
    try:
        fields = {f for _, f, _, _ in string.Formatter().parse(layout) if f is not None}
    except ValueError as exc:
        raise ConfigError(f"organize.layout: {exc}") from None

    unknown = fields - LAYOUT_FIELDS
    if unknown:
        allowed = ", ".join("{" + f + "}" for f in sorted(LAYOUT_FIELDS))
        raise ConfigError(
            f"organize.layout: unknown placeholder(s) {sorted(unknown)}; use {allowed}"
        )

    # Fill in dummy values and see where the path would end up.
    sample = PurePath(layout.format(category="C", year="2000", month="01", ext="x"))
    if sample.is_absolute() or sample.drive or sample.root or ".." in sample.parts:
        raise ConfigError(f"organize.layout must stay inside the folder, got {layout!r}")


def merge_categories(
    base: Mapping[str, tuple[str, ...]], overrides: Mapping[str, Any]
) -> dict[str, tuple[str, ...]]:
    """Put the user's [categories] on top of the built-in ones.

    A category in the config gets exactly the extensions listed for it, and
    those extensions get taken away from whatever category had them before.
    So `Screenshots = ["png"]` moves .png out of Images.
    """
    merged = {name: tuple(exts) for name, exts in base.items()}
    for name, exts in overrides.items():
        check_folder_name(name, f"category {name!r}")
        if not isinstance(exts, list) or not all(isinstance(e, str) for e in exts):
            raise ConfigError(f"categories.{name}: expected a list of extensions")

        # Normalise ".PNG" -> "png", drop blanks and repeats (keeping the order)
        cleaned = [e.lower().lstrip(".") for e in exts if e.strip(". ")]
        claimed = tuple(dict.fromkeys(cleaned))

        for other in merged:
            merged[other] = tuple(e for e in merged[other] if e not in claimed)
        merged[name] = claimed

    # A built-in category might have had all its extensions taken
    return {name: exts for name, exts in merged.items() if exts}


def settings_from_mapping(data: Mapping[str, Any]) -> Settings:
    reject_unknown_keys(data, {"rename", "organize", "categories"}, "")
    defaults = Settings()

    # [rename]
    section = data.get("rename", {})
    reject_unknown_keys(
        section, {"enabled", "style", "lowercase", "strip_copy_markers", "date_prefix"}, "rename"
    )
    d = defaults.rename
    style_name = get_value(section, "style", str, "rename", d.style.value)
    try:
        style = Style(style_name)
    except ValueError:
        choices = ", ".join(s.value for s in Style)
        raise ConfigError(f"rename.style: expected one of {choices}, got {style_name!r}") from None
    rename = RenameRules(
        enabled=get_value(section, "enabled", bool, "rename", d.enabled),
        style=style,
        lowercase=get_value(section, "lowercase", bool, "rename", d.lowercase),
        strip_copy_markers=get_value(
            section, "strip_copy_markers", bool, "rename", d.strip_copy_markers
        ),
        date_prefix=get_value(section, "date_prefix", bool, "rename", d.date_prefix),
    )

    # [organize]
    section = data.get("organize", {})
    reject_unknown_keys(
        section, {"layout", "on_duplicate", "duplicates_folder", "min_age_seconds"}, "organize"
    )
    layout = get_value(section, "layout", str, "organize", defaults.layout)
    validate_layout(layout)

    on_duplicate = get_value(section, "on_duplicate", str, "organize", defaults.on_duplicate)
    if on_duplicate not in ("move", "skip"):
        raise ConfigError(f"organize.on_duplicate: expected move or skip, got {on_duplicate!r}")

    dup_folder = get_value(
        section, "duplicates_folder", str, "organize", defaults.duplicates_folder
    )
    check_folder_name(dup_folder, "organize.duplicates_folder")

    min_age = get_value(section, "min_age_seconds", float, "organize", defaults.min_age_seconds)
    if min_age < 0:
        raise ConfigError("organize.min_age_seconds must not be negative")

    # [categories]
    categories = data.get("categories", {})
    if not isinstance(categories, Mapping):
        raise ConfigError("[categories] must be a table")

    return Settings(
        rename=rename,
        layout=layout,
        on_duplicate=cast(DuplicatePolicy, on_duplicate),
        duplicates_folder=dup_folder,
        min_age_seconds=min_age,
        categories=merge_categories(defaults.categories, categories),
    )


def default_config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "download-sorter" / "config.toml"


def load_settings(path: Path | None = None) -> Settings:
    """Load the config file. With no path, use the default one if it's there."""
    if path is None:
        path = default_config_path()
        if not path.exists():
            return Settings()  # no config file is totally fine
    elif not path.exists():
        raise ConfigError(f"config file not found: {path}")

    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None
    try:
        return settings_from_mapping(data)
    except ConfigError as exc:
        raise ConfigError(f"{path}: {exc}") from None


def windows_downloads_dir() -> Path | None:
    # People can move their Downloads folder (e.g. to D:\), and Windows keeps
    # the real location in the registry.
    try:
        import winreg  # only exists on Windows

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        downloads_id = "{374DE290-123F-4565-9164-39C4925E467B}"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:  # type: ignore[attr-defined,unused-ignore]
            value, _ = winreg.QueryValueEx(key, downloads_id)  # type: ignore[attr-defined,unused-ignore]
        return Path(os.path.expandvars(str(value)))
    except (ImportError, OSError):
        return None


def xdg_downloads_dir() -> Path | None:
    # On Linux the Downloads folder is listed in ~/.config/user-dirs.dirs
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    try:
        text = (config_home / "user-dirs.dirs").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("XDG_DOWNLOAD_DIR="):
            raw = line.split("=", 1)[1].strip().strip('"')
            return Path(raw.replace("$HOME", str(Path.home())))
    return None


def default_downloads_dir() -> Path:
    if sys.platform == "win32":
        found = windows_downloads_dir()
    else:
        found = xdg_downloads_dir()
    if found and found.is_dir():
        return found
    return Path.home() / "Downloads"
