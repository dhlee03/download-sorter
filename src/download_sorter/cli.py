"""The command line.

    download-sorter plan     [FOLDER]   show what would happen (the default, changes nothing)
    download-sorter apply    [FOLDER]   show the plan, ask, then do it
    download-sorter undo     [FOLDER]   put back what the last apply moved
    download-sorter history  [FOLDER]   list past runs
    download-sorter config              print a config file to start from

Exit codes: 0 = all good, 1 = some files couldn't be moved or you said no,
2 = bad arguments or config, 130 = Ctrl+C.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .config import (
    DEFAULT_CONFIG_TOML,
    ConfigError,
    Settings,
    default_config_path,
    default_downloads_dir,
    load_settings,
    validate_layout,
)
from .executor import apply_plan, undo_journal
from .journal import JournalError, list_journals
from .naming import Style
from .planner import Plan, build_plan
from .render import (
    Console,
    plan_to_json,
    render_apply,
    render_history,
    render_plan,
    render_undo,
)
from .scanner import scan

EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130


class UsageError(Exception):
    pass


def add_folder_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "folder",
        nargs="?",
        type=Path,
        help="folder to tidy (default: your Downloads folder)",
    )


def add_plan_args(parser: argparse.ArgumentParser) -> None:
    """Options shared by `plan` and `apply`."""
    add_folder_arg(parser)
    parser.add_argument("-c", "--config", type=Path, help="read settings from this TOML file")
    parser.add_argument(
        "--layout",
        help='destination template, e.g. "{category}/{year}-{month}"; "" renames in place',
    )
    parser.add_argument(
        "--style", choices=[s.value for s in Style], help="how to join words in new names"
    )
    parser.add_argument("--no-rename", action="store_true", help="move files, keep their names")
    parser.add_argument(
        "--date-prefix", action="store_true", help="prefix names with the modified date"
    )
    parser.add_argument(
        "--min-age",
        type=float,
        metavar="SECONDS",
        help="skip files modified in the last SECONDS (default 120)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="download-sorter",
        description="Sort and sanely rename the chaos in your Downloads folder.",
        epilog=(
            "Nothing is moved until you run `download-sorter apply`, "
            "and `download-sorter undo` reverses it."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--no-color", action="store_true", help="disable coloured output")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    plan = commands.add_parser("plan", help="preview the changes (touches nothing)")
    add_plan_args(plan)
    plan.add_argument("--json", action="store_true", help="print the plan as JSON")

    apply = commands.add_parser("apply", help="organise the folder")
    add_plan_args(apply)
    apply.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")

    undo = commands.add_parser("undo", help="reverse the most recent apply")
    add_folder_arg(undo)
    undo.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")

    history = commands.add_parser("history", help="list previous runs")
    add_folder_arg(history)

    config = commands.add_parser("config", help="print a starter config file")
    config.add_argument(
        "--path", action="store_true", help="print where download-sorter looks for its config"
    )
    return parser


def resolve_folder(folder: Path | None) -> Path:
    path = (folder or default_downloads_dir()).expanduser()
    if not path.is_dir():
        raise UsageError(f"not a folder: {path}")
    return path.resolve()


def settings_from_args(args: argparse.Namespace) -> Settings:
    """Load the config file, then let command-line options override it."""
    settings = load_settings(args.config)

    rename = settings.rename
    if args.style:
        rename = dataclasses.replace(rename, style=Style(args.style))
    if args.no_rename:
        rename = dataclasses.replace(rename, enabled=False)
    if args.date_prefix:
        rename = dataclasses.replace(rename, date_prefix=True)
    settings = dataclasses.replace(settings, rename=rename)

    # `--layout ""` is allowed (rename in place), so check for None, not falsy
    if args.layout is not None:
        validate_layout(args.layout)
        settings = dataclasses.replace(settings, layout=args.layout)
    if args.min_age is not None:
        if args.min_age < 0:
            raise UsageError("--min-age must not be negative")
        settings = dataclasses.replace(settings, min_age_seconds=args.min_age)
    return settings


def make_plan(args: argparse.Namespace) -> Plan:
    root = resolve_folder(args.folder)
    settings = settings_from_args(args)
    result = scan(root, min_age_seconds=settings.min_age_seconds, now=time.time())
    return build_plan(root, result, settings)


def confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    # Don't hang waiting for an answer that will never come (e.g. in a script)
    if not sys.stdin.isatty():
        raise UsageError("refusing to change files without confirmation; pass --yes")
    try:
        answer = input(f"\n  {question} [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def cmd_plan(args: argparse.Namespace, console: Console) -> int:
    plan = make_plan(args)
    if args.json:
        print(plan_to_json(plan))
        return EXIT_OK

    render_plan(plan, console)
    if plan.moves:
        hint = "  Nothing has been changed. Run `download-sorter apply` to do it."
        console.print(console.style(hint, "dim"))
    return EXIT_OK


def cmd_apply(args: argparse.Namespace, console: Console) -> int:
    plan = make_plan(args)
    render_plan(plan, console)
    if not plan.moves:
        return EXIT_OK
    if not confirm(f"Move {len(plan.moves)} files?", args.yes):
        console.print("  Cancelled. Nothing was changed.")
        return EXIT_PARTIAL

    report = apply_plan(plan)
    render_apply(report, console)
    return EXIT_PARTIAL if report.failed else EXIT_OK


def cmd_undo(args: argparse.Namespace, console: Console) -> int:
    root = resolve_folder(args.folder)
    not_undone = [j for j in list_journals(root) if not j.undone]
    if not not_undone:
        console.print("Nothing to undo.")
        return EXIT_OK

    latest = not_undone[0]  # list_journals gives newest first
    when = latest.started.strftime("%Y-%m-%d %H:%M")
    if not confirm(f"Put back the {latest.moves} files moved at {when}?", args.yes):
        console.print("  Cancelled. Nothing was changed.")
        return EXIT_PARTIAL

    report = undo_journal(latest.path)
    render_undo(report, console)
    return EXIT_PARTIAL if report.skipped else EXIT_OK


def cmd_history(args: argparse.Namespace, console: Console) -> int:
    root = resolve_folder(args.folder)
    render_history(list_journals(root), console)
    return EXIT_OK


def cmd_config(args: argparse.Namespace, console: Console) -> int:
    if args.path:
        print(default_config_path())
    else:
        print(DEFAULT_CONFIG_TOML, end="")
    return EXIT_OK


COMMANDS = {
    "plan": cmd_plan,
    "apply": cmd_apply,
    "undo": cmd_undo,
    "history": cmd_history,
    "config": cmd_config,
}


def main(argv: Sequence[str] | None = None) -> int:
    # Some terminals can't show every character in a filename. Print a "?"
    # instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")

    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)
    if args.command is None:
        # Just running `download-sorter` means `plan`, the safe one
        args = parser.parse_args([*argv, "plan"])
    console = Console(color=False if args.no_color else None)

    try:
        return COMMANDS[args.command](args, console)
    except (UsageError, ConfigError, JournalError, NotADirectoryError) as exc:
        print(f"download-sorter: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("\ndownload-sorter: interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED
