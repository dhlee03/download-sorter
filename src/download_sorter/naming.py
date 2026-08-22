"""Cleaning up filenames.

Nothing in here touches the disk or the clock, it's all plain string work.
That keeps it easy to test, and it means `plan` and `apply` always come up
with the same names.

The one rule I really care about: cleaning a name twice gives the same result
as cleaning it once. Otherwise every run would rename files the last run
already fixed. There's a Hypothesis test for this in tests/test_naming.py.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class Style(StrEnum):
    KEBAB = "kebab"  # quarterly-report-final.pdf
    SNAKE = "snake"  # quarterly_report_final.pdf
    KEEP = "keep"  # Quarterly Report FINAL.pdf (just fix the broken bits)

    @property
    def separator(self) -> str:
        return {Style.KEBAB: "-", Style.SNAKE: "_", Style.KEEP: " "}[self]


@dataclass(frozen=True)
class RenameRules:
    enabled: bool = True
    style: Style = Style.KEBAB
    lowercase: bool = True
    strip_copy_markers: bool = True
    date_prefix: bool = False


# These need to stay together, so check them before the normal "last dot" rule.
COMPOUND_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst")

# If the bit after the last dot is longer than this, it's probably not an
# extension. Think "notes v1.2 final".
MAX_EXT_LEN = 10

# Most filesystems cap a filename at 255 bytes. I stop the stem at 200 so
# there's room for the extension and a "-2" style counter. It's bytes and
# not characters on purpose: a Korean syllable is 3 bytes in UTF-8.
MAX_STEM_BYTES = 200

ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')  # Windows bans these
WHITESPACE = re.compile(r"\s+")
QUOTES = re.compile(r"['\u2018\u2019\u0060\u00b4]")
NOT_WORDISH = re.compile(r"[^\w.\-]")
SEPARATOR_RUN = re.compile(r"[\s_\-]+")
# A date at the start of the name, with any of our separators: 2026-06-12,
# 2026_06_12 or 2026 06 12.
DATE_AT_START = re.compile(r"^(\d{4})[-_ ](\d{2})[-_ ](\d{2})(?!\d)[-_ ]?")

WINDOWS_RESERVED = {"con", "prn", "aux", "nul"}
WINDOWS_RESERVED |= {f"com{i}" for i in range(1, 10)}
WINDOWS_RESERVED |= {f"lpt{i}" for i in range(1, 10)}

# The junk browsers and file managers add to duplicate downloads.
# All of these need a real space or a bracket, and the kebab/snake output never
# has either, so a cleaned name can't match them again.
COPY_SUFFIXES = [
    # "report (1)", "report(2)" from browsers. Max 3 digits, so that
    # "Tax Return (2024)" keeps its year.
    re.compile(r"\s*\(\d{1,3}\)$"),
    # "report - Copy", "report - Copy (3)" from Windows Explorer
    re.compile(r"\s+-\s+copy(?:\s*\(\d{1,3}\))?$", re.IGNORECASE),
]
COPY_PREFIX = re.compile(r"^copy of\s+", re.IGNORECASE)  # Google Drive / Office


def split_suffix(name: str) -> tuple[str, str]:
    """Split a filename into (stem, extension). The extension keeps its dot.

    >>> split_suffix("photo.JPG")
    ('photo', '.JPG')
    >>> split_suffix("backup.tar.gz")
    ('backup', '.tar.gz')
    >>> split_suffix("notes v1.2 final")
    ('notes v1.2 final', '')
    """
    lowered = name.lower()
    for compound in COMPOUND_SUFFIXES:
        if lowered.endswith(compound) and len(name) > len(compound):
            cut = len(name) - len(compound)
            return name[:cut], name[cut:]

    stem, dot, ext = name.rpartition(".")
    looks_like_ext = ext.isascii() and ext.isalnum() and len(ext) <= MAX_EXT_LEN
    if not dot or not stem or not looks_like_ext:
        return name, ""
    return stem, "." + ext


def strip_copy_markers(stem: str) -> str:
    """Drop "(1)", " - Copy" and "Copy of", even when they're stacked up."""
    # Keep going until nothing changes, for things like "Copy of Copy of x (1)".
    while True:
        before = stem
        stem = COPY_PREFIX.sub("", stem)
        for pattern in COPY_SUFFIXES:
            stem = pattern.sub("", stem)
        stem = stem.strip(" .")
        if stem == before:
            return stem


def truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    # errors="ignore" drops a character that got cut in half
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def clean_stem(stem: str, rules: RenameRules, modified: date | None = None) -> str:
    """Clean up the part of the name before the extension."""
    # Heads up: the order of these steps matters. Hypothesis found a bug in
    # each of these, so don't move them around:
    #   - lowercase before filtering characters (lowercasing can add accents)
    #   - pull off the date before truncating, so the length limit counts it
    #   - truncate before stripping "(1)", or a cut could leave a new "(12)"
    #     at the end for the next run to strip
    sep = rules.style.separator

    s = unicodedata.normalize("NFC", stem)
    if rules.lowercase:
        s = unicodedata.normalize("NFC", s.lower())

    s = ILLEGAL_CHARS.sub("", s)
    s = WHITESPACE.sub(" ", s).strip(" .")

    prefix = ""
    if rules.date_prefix and modified is not None:
        match = DATE_AT_START.match(s)
        if match:
            # Already dated, so keep that date. Write it back as YYYY-MM-DD
            # though, because snake style would otherwise turn it into
            # 2026_06_12 and the next run wouldn't recognise it.
            prefix = "-".join(match.groups())
            s = s[match.end() :]
        else:
            prefix = modified.isoformat()
    s = truncate_utf8(s, MAX_STEM_BYTES - len(prefix) - len(sep))

    if rules.strip_copy_markers:
        s = strip_copy_markers(s)

    if rules.style is Style.KEEP:
        s = s.strip(" .")
    else:
        s = QUOTES.sub("", s)  # "Tom's" -> "toms", not "tom-s"
        s = NOT_WORDISH.sub(" ", s)
        s = SEPARATOR_RUN.sub(sep, s)
        # Squash any mix of dots and separators down to one dot, so
        # "v1 . 2" becomes "v1.2" and "a.-.b" becomes "a.b" (not "a..b").
        s = re.sub(rf"(?:{re.escape(sep)}*\.)+{re.escape(sep)}*", ".", s)
        s = s.strip(" .-_")

    if prefix:
        return f"{prefix}{sep}{s}" if s else prefix
    if not s:
        s = "untitled"
    if s.lower() in WINDOWS_RESERVED:
        s = f"{s}{sep}file"  # Windows won't let you name a file "con"
    return s


def clean_filename(
    name: str,
    rules: RenameRules,
    *,
    detected_ext: str | None = None,
    modified: date | None = None,
) -> str:
    """Return the cleaned-up version of a filename.

    detected_ext is the type we guessed from the file's bytes. It's only used
    when the name has no extension, so "invoice" (really a PDF) becomes
    "invoice.pdf". modified is the file's date, used for rules.date_prefix.
    """
    if not rules.enabled:
        return name

    stem, ext = split_suffix(name)
    if not ext and detected_ext:
        ext = "." + detected_ext.lstrip(".")

    stem = clean_stem(stem, rules, modified)
    if rules.lowercase:
        ext = ext.lower()
    return stem + ext


def with_counter(name: str, n: int, style: Style) -> str:
    """Add a number to a name so it doesn't clash: a.pdf -> a-2.pdf"""
    stem, ext = split_suffix(name)
    return f"{stem}{style.separator}{n}{ext}"
