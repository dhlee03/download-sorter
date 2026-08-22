"""Figuring out what kind of file something is.

Most of the time the extension is enough. When a file has no extension (or
one I don't know), I read the first few bytes and look for a known file
signature. That's how an "invoice" download with no extension still gets
recognised as a PDF, and gets its .pdf back.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from .naming import split_suffix

OTHER = "Other"

# All the signatures below fit in the first 16 bytes. 64 is just some slack.
HEAD_BYTES = 64

DEFAULT_CATEGORIES: Mapping[str, tuple[str, ...]] = {
    "Images": (
        "jpg", "jpeg", "png", "gif", "webp", "heic", "heif", "avif", "bmp", "tif", "tiff",
        "svg", "ico", "raw", "dng", "cr2", "cr3", "nef", "arw", "psd",
    ),
    "Videos": ("mp4", "m4v", "mov", "mkv", "webm", "avi", "wmv", "flv", "mpg", "mpeg", "3gp"),
    "Audio": ("mp3", "m4a", "aac", "wav", "flac", "ogg", "opus", "wma", "aiff", "mid", "midi"),
    "Documents": ("pdf", "doc", "docx", "odt", "rtf", "txt", "md", "pages", "tex", "hwp", "hwpx"),
    "Spreadsheets": ("xls", "xlsx", "xlsm", "ods", "csv", "tsv", "numbers"),
    "Presentations": ("ppt", "pptx", "odp", "key"),
    "Ebooks": ("epub", "mobi", "azw", "azw3", "djvu", "fb2"),
    "Archives": (
        "zip", "rar", "7z", "tar", "gz", "tgz", "bz2", "xz", "zst",
        "tar.gz", "tar.bz2", "tar.xz", "tar.zst",
    ),
    "Installers": (
        "exe", "msi", "msix", "appx", "dmg", "pkg", "deb", "rpm", "apk", "appimage", "iso",
    ),
    "Code": (
        "py", "ipynb", "js", "ts", "jsx", "tsx", "java", "kt", "c", "h", "cpp", "hpp", "cs",
        "go", "rs", "rb", "php", "swift", "sh", "ps1", "bat", "sql", "html", "css",
        "json", "yaml", "yml", "toml", "xml",
    ),
    "Fonts": ("ttf", "otf", "woff", "woff2"),
    "Torrents": ("torrent",),
}  # fmt: skip


@dataclass(frozen=True)
class Classification:
    category: str
    # Only set when we worked out the type from the file's bytes, not its name.
    detected_ext: str | None = None


# Files that simply start with a fixed sequence of bytes.
SIGNATURES = [
    (b"%PDF-", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpg"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
    (b"PK\x03\x04", "zip"),
    (b"Rar!\x1a\x07", "rar"),
    (b"7z\xbc\xaf\x27\x1c", "7z"),
    (b"\x1f\x8b", "gz"),
    (b"\x28\xb5\x2f\xfd", "zst"),
    (b"ID3", "mp3"),
    (b"fLaC", "flac"),
    (b"OggS", "ogg"),
    (b"\x1a\x45\xdf\xa3", "mkv"),
    (b"MZ", "exe"),
    (b"wOF2", "woff2"),
    (b"wOFF", "woff"),
    (b"{\\rtf", "rtf"),
]


def sniff(head: bytes) -> str | None:
    """Guess the extension from the first bytes of a file, or None.

    >>> sniff(b"%PDF-1.7 ...")
    'pdf'
    >>> sniff(b"just some text") is None
    True
    """
    # MP4, MOV, HEIC and friends look like "????ftyp<brand>"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1"):
            return "heic"
        if brand == b"avif":
            return "avif"
        if brand == b"qt  ":
            return "mov"
        if brand in (b"M4A ", b"M4B "):
            return "m4a"
        return "mp4"

    # WebP, WAV and AVI all start with "RIFF", and the real type comes at byte 8
    if head[:4] == b"RIFF":
        riff_type = {b"WEBP": "webp", b"WAVE": "wav", b"AVI ": "avi"}.get(head[8:12])
        if riff_type:
            return riff_type

    for magic, ext in SIGNATURES:
        if head.startswith(magic):
            return ext
    return None


class Classifier:
    def __init__(self, categories: Mapping[str, Iterable[str]] = DEFAULT_CATEGORIES) -> None:
        # Flip {category: [exts]} around into {ext: category} for quick lookups
        self.category_of: dict[str, str] = {}
        for category, extensions in categories.items():
            for ext in extensions:
                self.category_of[ext.lower().lstrip(".")] = category

    def category_for_extension(self, ext: str) -> str | None:
        ext = ext.lower().lstrip(".")
        if ext in self.category_of:
            return self.category_of[ext]
        # Someone might have removed "tar.gz" in their config. Try plain "gz".
        last = ext.rpartition(".")[2]
        if last == ext:
            return None
        return self.category_of.get(last)

    def classify(self, name: str, read_head: Callable[[], bytes]) -> Classification:
        # read_head is a function rather than the bytes themselves so that we
        # don't open the file at all when the extension already tells us.
        _, ext = split_suffix(name)
        if ext:
            category = self.category_for_extension(ext)
            if category:
                return Classification(category)

        try:
            sniffed = sniff(read_head())
        except OSError:
            sniffed = None
        if sniffed is None:
            return Classification(OTHER)

        category = self.category_for_extension(sniffed) or OTHER
        # If the file already has an extension, leave it alone. We only ever
        # add a missing one, never "correct" one the user picked.
        if ext:
            return Classification(category)
        return Classification(category, detected_ext=sniffed)
