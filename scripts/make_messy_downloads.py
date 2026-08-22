"""Create a realistically messy Downloads folder to try download-sorter on.

    python scripts/make_messy_downloads.py demo-downloads
    download-sorter plan demo-downloads

Files get real magic bytes, so content sniffing works, and back-dated
modification times, so they are not mistaken for in-progress downloads.
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

PDF = b"%PDF-1.7\n% demo\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 24
ZIP = b"PK\x03\x04" + b"\x00" * 24
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16

FILES: dict[str, bytes] = {
    "Quarterly Report FINAL.pdf": PDF + b"q4",
    "Quarterly Report FINAL (1).pdf": PDF + b"q4",  # browser re-download, same bytes
    "Quarterly Report FINAL (2).pdf": PDF + b"q4 v2",  # same name, different content
    "IMG_20260603_141522.JPG": JPG + b"a",
    "Screenshot 2026-06-11 at 09.41.12.png": PNG + b"b",
    "Copy of Copy of Budget 2026.xlsx": ZIP + b"budget",
    "lecture_recording   week 3.mp4": MP4,
    "setup-v2.4.1-x64.exe": b"MZ" + b"\x00" * 30,
    "photos_from_trip.zip": ZIP + b"trip",
    "invoice_83921": PDF + b"invoice",  # no extension: detected as PDF
    "Résumé – Final Draft.docx": ZIP + b"cv",  # noqa: RUF001  (en dash on purpose)
    "회의록 6월 둘째주.hwp": b"\xd0\xcf\x11\xe0" + b"\x00" * 16,
    "notes.txt": b"remember to buy milk",
    "data_export(3).csv": b"id,value\n1,2\n",
    "dataset.tar.gz": b"\x1f\x8b" + b"\x00" * 16,
    "big-movie.mkv.crdownload": b"\x1a\x45\xdf\xa3",
    "mystery-file.xyz": b"???",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()

    args.folder.mkdir(parents=True, exist_ok=True)
    an_hour_ago = time.time() - 3600
    for name, content in FILES.items():
        path = args.folder / name
        path.write_bytes(content)
        os.utime(path, (an_hour_ago, an_hour_ago))
    (args.folder / "Already Sorted Folder").mkdir(exist_ok=True)
    print(f"Created {len(FILES)} files in {args.folder}")


if __name__ == "__main__":
    main()
