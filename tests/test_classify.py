from __future__ import annotations

import pytest

from download_sorter.classify import OTHER, Classification, Classifier, sniff


def _never_read() -> bytes:
    raise AssertionError("a known extension must not open the file")


@pytest.mark.parametrize(
    ("name", "category"),
    [
        ("a.pdf", "Documents"),
        ("a.PDF", "Documents"),
        ("a.heic", "Images"),
        ("a.mkv", "Videos"),
        ("a.flac", "Audio"),
        ("a.xlsx", "Spreadsheets"),
        ("a.pptx", "Presentations"),
        ("a.epub", "Ebooks"),
        ("a.tar.gz", "Archives"),
        ("a.dmg", "Installers"),
        ("a.ipynb", "Code"),
        ("a.woff2", "Fonts"),
        ("a.hwp", "Documents"),
    ],
)
def test_known_extensions_never_read_content(name: str, category: str) -> None:
    assert Classifier().classify(name, _never_read) == Classification(category)


@pytest.mark.parametrize(
    ("head", "ext"),
    [
        (b"%PDF-1.4", "pdf"),
        (b"\x89PNG\r\n\x1a\n....", "png"),
        (b"\xff\xd8\xff\xdb", "jpg"),
        (b"GIF89a", "gif"),
        (b"PK\x03\x04", "zip"),
        (b"Rar!\x1a\x07\x00", "rar"),
        (b"7z\xbc\xaf\x27\x1c", "7z"),
        (b"\x1f\x8b\x08", "gz"),
        (b"ID3\x04", "mp3"),
        (b"fLaC", "flac"),
        (b"OggS", "ogg"),
        (b"MZ\x90\x00", "exe"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "webp"),
        (b"RIFF\x00\x00\x00\x00WAVEfmt ", "wav"),
        (b"\x00\x00\x00\x18ftypmp42", "mp4"),
        (b"\x00\x00\x00\x18ftypqt  ", "mov"),
        (b"\x00\x00\x00\x18ftypheic", "heic"),
        (b"\x00\x00\x00\x18ftypM4A ", "m4a"),
        (b"plain old text", None),
        (b"", None),
    ],
)
def test_sniff(head: bytes, ext: str | None) -> None:
    assert sniff(head) == ext


def test_missing_extension_is_detected_from_content() -> None:
    result = Classifier().classify("invoice_83921", lambda: b"%PDF-1.7")
    assert result == Classification("Documents", detected_ext="pdf")


def test_unknown_extension_uses_content_but_keeps_name() -> None:
    result = Classifier().classify("photo.bin", lambda: b"\x89PNG\r\n\x1a\n")
    assert result == Classification("Images", detected_ext=None)


def test_unrecognised_content_is_other() -> None:
    assert Classifier().classify("mystery", lambda: b"????") == Classification(OTHER)


def test_unreadable_file_is_other() -> None:
    def boom() -> bytes:
        raise PermissionError("locked")

    assert Classifier().classify("locked", boom) == Classification(OTHER)


def test_custom_categories() -> None:
    classifier = Classifier({"Design": ("fig", "sketch")})
    assert classifier.classify("logo.FIG", _never_read).category == "Design"


def test_compound_extension_falls_back_to_last_part() -> None:
    classifier = Classifier({"Compressed": ("gz",)})
    assert classifier.classify("x.tar.gz", _never_read).category == "Compressed"
