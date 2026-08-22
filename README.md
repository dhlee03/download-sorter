# download-sorter

**Sort and sanely rename the chaos in your Downloads folder, safely.**

[![CI](https://github.com/dhlee03/download-sorter/actions/workflows/ci.yml/badge.svg)](https://github.com/dhlee03/download-sorter/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)
![mypy: strict](https://img.shields.io/badge/mypy-strict-informational)
![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)

My Downloads folder was full of `syllabus.pdf`, `syllabus (1).pdf` and
`syllabus (2).pdf` (two of them were the same file), plus a file called
`invoice` with no extension that turned out to be a PDF. Every organiser I
tried either needed a GUI, wanted to run in the background all the time, or
would happily overwrite a file without asking. So I wrote my own:

- **It shows you first.** By default it just prints what it *would* do.
- **It never overwrites or deletes anything.** Duplicates get moved to a folder, not removed.
- **You can undo it.** Every run is logged, and `download-sorter undo` puts everything back.
- **No dependencies.** Plain Python 3.11+ is all you need.

## Demo

```console
$ download-sorter plan ~/Downloads

download-sorter · /home/me/Downloads

  _Duplicates/  1 file
    Quarterly Report FINAL (1).pdf         →  quarterly-report-final.pdf  identical to Documents/quarterly-report-final.pdf

  Archives/  2 files
    dataset.tar.gz                         →  dataset.tar.gz
    photos_from_trip.zip                   →  photos-from-trip.zip

  Documents/  6 files
    invoice_83921                          →  invoice-83921.pdf  type detected from content (.pdf)
    notes.txt                              →  notes.txt
    Quarterly Report FINAL (2).pdf         →  quarterly-report-final-2.pdf
    Quarterly Report FINAL.pdf             →  quarterly-report-final.pdf
    Résumé – Final Draft.docx              →  résumé-final-draft.docx
    회의록 6월 둘째주.hwp                  →  회의록-6월-둘째주.hwp

  Images/  2 files
    IMG_20260603_141522.JPG                →  img-20260603-141522.jpg
    Screenshot 2026-06-11 at 09.41.12.png  →  screenshot-2026-06-11-at-09.41.12.png

  Spreadsheets/  2 files
    Copy of Copy of Budget 2026.xlsx       →  budget-2026.xlsx
    data_export(3).csv                     →  data-export.csv

  Videos/  1 file
    lecture_recording   week 3.mp4         →  lecture-recording-week-3.mp4

  Left alone  1 file
    big-movie.mkv.crdownload               download in progress

  16 files into 8 folders · 12 renamed · 1 duplicate · 1 left alone
  Nothing has been changed. Run `download-sorter apply` to do it.
```

(I trimmed the output a bit. In a real terminal the renamed files are
highlighted.) A few of those were more interesting to get right than they look:

- **`Quarterly Report FINAL (1).pdf`** is byte-for-byte the same as the
  original, so it goes to `_Duplicates/`. To find that out without hashing
  every file, it only compares files that have exactly the same size.
- **`Quarterly Report FINAL (2).pdf`** cleans up to the same name but has
  different content, so it becomes `-2` instead of overwriting.
- **`invoice_83921`** has no extension. Its first few bytes say it's a PDF,
  so it gets `.pdf` back.
- **`회의록 6월 둘째주.hwp`** keeps its Korean name, and the columns still line
  up even though Korean characters are twice as wide in a terminal.
- **`big-movie.mkv.crdownload`** is still downloading, so it's left alone.

Want to try it without touching your real Downloads folder?

```bash
python scripts/make_messy_downloads.py demo-downloads
download-sorter plan demo-downloads
```

## Install

```bash
pipx install git+https://github.com/dhlee03/download-sorter
# or, from a clone:
pip install .
```

## Usage

```bash
download-sorter                      # same as `plan`: preview your Downloads folder
download-sorter plan  ~/Desktop      # works on any folder
download-sorter apply                # show the plan, ask, then do it
download-sorter apply --yes          # don't ask (handy for scripts and scheduled tasks)
download-sorter undo                 # undo the last apply
download-sorter history              # list past runs and whether they can be undone
download-sorter plan --json          # the plan as JSON
```

| Option | What it does |
|---|---|
| `--layout "{category}/{year}-{month}"` | Where files go. You can use `{category}` `{year}` `{month}` `{ext}`. `""` renames files where they are. |
| `--style kebab\|snake\|keep` | `my-file.pdf`, `my_file.pdf`, or `My File.pdf` (only fixes what's broken) |
| `--no-rename` | Sort into folders but keep the names as they are |
| `--date-prefix` | `2026-06-12-report.pdf`, using the date the file was last modified |
| `--min-age SECONDS` | Skip files changed more recently than this (default 120) |
| `-c, --config FILE` | Use a specific config file |

If you've moved your Downloads folder somewhere else, it still finds it. It
reads the location from the registry on Windows, or from `XDG_DOWNLOAD_DIR` on
Linux.

Exit codes: `0` all good, `1` some files failed or you said no, `2` bad
arguments or config, `130` Ctrl+C.

## Configuration

`download-sorter config` prints a starter config file with comments.
`download-sorter config --path` tells you where to save it
(`%APPDATA%\download-sorter\config.toml` on Windows,
`~/.config/download-sorter/config.toml` elsewhere).

```toml
[rename]
style = "kebab"
date_prefix = false

[organize]
layout = "{category}"
on_duplicate = "move"        # or "skip" to leave duplicates where they are

[categories]
Screenshots = ["png"]        # this takes .png away from Images
Design = ["fig", "sketch", "psd"]
```

If you make a typo in the config, you get an error that points at it instead
of the setting being quietly ignored:
`rename.style: expected one of kebab, snake, keep, got 'camel'`.

## How it works

```mermaid
flowchart LR
    A[scan] -->|files, skipped| B[classify]
    B -->|category| C[clean name]
    C --> D[plan]
    D -->|preview| P([download-sorter plan])
    D --> E[apply]
    E -->|write-ahead| J[(journal)]
    J --> U([download-sorter undo])
```

Only one module actually moves files. Everything else just reads:

| File | What it does | Changes files? |
|---|---|---|
| [`naming.py`](src/download_sorter/naming.py) | Cleans up filenames | No, it's just string work |
| [`classify.py`](src/download_sorter/classify.py) | Picks a category from the extension, or from the first bytes | No (reads 64 bytes when it has to) |
| [`scanner.py`](src/download_sorter/scanner.py) | Finds files that are safe to move | No |
| [`planner.py`](src/download_sorter/planner.py) | Decides where everything goes, handles clashes and duplicates | No |
| [`executor.py`](src/download_sorter/executor.py) | Does the moves, and undoes them | **Yes, the only one** |
| [`journal.py`](src/download_sorter/journal.py) | The log that makes undo possible | Writes the log |
| [`cli.py`](src/download_sorter/cli.py), [`render.py`](src/download_sorter/render.py) | Command-line options and output | No |

`plan` and `apply` run exactly the same planning code. `apply` just goes on to
carry it out, so the preview is always what you actually get.

## Design notes

**All the safety checks happen in one place.** Right before each move, the
executor checks again that the destination is free. If a file showed up or
disappeared since the plan was made, that one move fails and the rest go ahead.

**Log first, then move.** Each move is written to the journal and flushed to
disk *before* it happens. If the program gets killed halfway, the journal
lists every move that *might* have happened, and `undo` checks the disk to
see which ones really did. A half-written last line from a crash is fine.
Undo is careful too: it won't move back a file you've edited since (the size
changed), and it won't overwrite a new download that took the old name.

**The original keeps the name.** When two files are identical, the one
without `(1)` or `Copy of` in its name wins, then the oldest. The copy goes
to `_Duplicates/` so you can look at it. Nothing ever gets deleted.

**Only hash when needed.** Hashing a 4 GB video on every run would be slow,
so a file only gets hashed when another file is *exactly* the same size,
which almost never happens by chance. Empty files are never counted as
duplicates.

**Upper and lower case count as the same name, everywhere.** Windows and macOS
treat `Photo.png` and `photo.png` as one file, Linux doesn't. download-sorter
plans the same way on all three, so a folder synced between computers never
ends up with both.

**Leave in-progress downloads alone.** It skips `.crdownload`, `.part`,
`.download` and similar files, anything changed in the last two minutes, and
the empty placeholder file Firefox puts next to a `.part` file.

**Cleaning a name twice gives the same result as cleaning it once.** Otherwise
a second run would rename files the first run already fixed. I test this with
[Hypothesis](https://hypothesis.readthedocs.io/), which throws random Unicode
filenames at the cleaner. A long run of it found three real bugs:

1. `0.;.²` turned into `0..²` the first time and `0.²` the second time. Fixed
   by squashing any mix of dots and separators down to a single dot.
2. With `--style snake --date-prefix`, `2026-06-12_x` got read back as
   `2026_06_12_x` and picked up a *second* date. Fixed by recognising dates
   with any separator and always writing them as `YYYY-MM-DD`.
3. Adding a date to a name that was already at the length limit pushed it
   over, so the next run cut it shorter again. Fixed by counting the date in
   the length limit.

Each of these is now a fixed `@example` in
[`tests/test_naming.py`](tests/test_naming.py).

**Name length is counted in bytes, not characters.** One Korean character is
three bytes in UTF-8, so a 200-character Korean filename would go over the
255-byte limit on Linux. Names are cut without splitting a character in half.

### Known limitations

- It only sorts the top level of a folder. Sub-folders are assumed to be yours.
- `(1)`-style markers are only stripped for 1 to 3 digits. That way
  `Tax Return (2024)` keeps its year, but `Chapter (12)` would lose its number.
- On Linux and macOS there's a tiny gap between checking that the destination
  is free and doing the move. Closing it completely needs
  `renameat2(RENAME_NOREPLACE)`, which Python doesn't offer on every platform.

## Development

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

pytest --cov
ruff check . && ruff format --check .
mypy
```

CI runs the tests on Linux, macOS and Windows with Python 3.11 to 3.13. Those
three are different in exactly the ways that matter here: case sensitivity,
how Unicode filenames are stored, and which names are reserved.

```
src/download_sorter/
├── cli.py         command-line options and commands
├── config.py      defaults, loading and checking the TOML config
├── scanner.py     what's safe to move
├── classify.py    extension lookup and file signatures
├── naming.py      filename cleaning
├── planner.py     destinations, clashes, duplicates
├── executor.py    apply and undo
├── journal.py     the undo log
└── render.py      terminal output
tests/             a test file per module, plus end-to-end CLI tests
scripts/           makes a messy demo folder
```

## Ideas for later

- `download-sorter watch`: sort new downloads as soon as they finish
- Rules based on the filename (`*bank*.pdf` → `Finance/`)
- Send duplicates to the system trash instead of a folder

## License

MIT
