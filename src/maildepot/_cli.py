"""Command line: `maildepot` or `python -m maildepot`.

The commands live in `_cli_mail.py` (scan, merge, verify, upload) and
`_cli_search.py` (find, index); this module builds the parser, applies the
configuration file and runs the chosen command.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Mapping
from collections.abc import Sequence

from crawler import CrawlerError

from maildepot._cli_common import AppendAction
from maildepot._cli_common import general_options
from maildepot._cli_common import reading_options
from maildepot._cli_mail import add_merge_command
from maildepot._cli_mail import add_scan_command
from maildepot._cli_mail import add_upload_command
from maildepot._cli_mail import add_verify_command
from maildepot._cli_search import add_find_command
from maildepot._cli_search import add_index_command
from maildepot._config import COMMON_SECTION
from maildepot._config import find_config
from maildepot._config import load_config
from maildepot._exceptions import ConfigError
from maildepot._exceptions import MaildepotError
from maildepot._folders import load_folder_names
from maildepot._folders import register_folder_names
from maildepot._version import __version__

__all__ = ["COMMANDS", "build_parser", "configure_output", "main"]

EXIT_USAGE = 2
EXIT_INTERRUPTED = 130
# Libraries that log every font table and CSS rule they skip; their messages
# show only with --verbose.
_CHATTY_LIBRARIES = ("fontTools", "fpdf", "PIL", "xhtml2pdf", "reportlab")
COMMANDS = ("scan", "merge", "find", "index", "upload", "verify")


_DESCRIPTION = """\
Find, merge, search and move email backups: Outlook (.pst, .ost), mbox
(Thunderbird and others), .eml and maildir mailboxes, in directory trees and
in zip and tar.gz archives. Sources are only read, never changed.

Work in steps:
  1. scan    list the mailboxes found and the account each belongs to
  2. merge   convert, deduplicate and write one mbox tree per account;
             try --dry-run first
  3. verify  check the tree against what the merge wrote
  4. find    search any mailbox or the tree; export what you find
  5. upload  copy an account of the tree to an IMAP server
"""

_EPILOG = """\
examples:
  maildepot scan D:/Backups
  maildepot merge D:/Backups --to E:/Mail --dry-run
  maildepot merge D:/Backups --to E:/Mail --include contacts,calendar
  maildepot verify E:/Mail
  maildepot find E:/Mail --from ali --after 2019-01-01 --export D:/Found
  maildepot upload E:/Mail --imap imap.gmail.com --user ali@gmail.com

A maildepot.toml file in the current directory, or one given with --config,
sets default options per command; see the README.
Run "maildepot COMMAND -h" for the options and examples of one command.
"""


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface and return the exit status."""
    configure_output()
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        config = _read_config(arguments)
        args = build_parser(config).parse_args(arguments)
    except ConfigError as exc:
        print(f"maildepot: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="[%(levelname)s] %(message)s",
    )
    if not args.verbose:
        # fpdf2 subsets fonts with fontTools, which logs every table it touches.
        for name in _CHATTY_LIBRARIES:
            logging.getLogger(name).setLevel(logging.ERROR)
    try:
        _load_folder_names(args)
        return int(args.handler(args))
    except BrokenPipeError:
        # The reader of the output, such as `head`, stopped reading.
        _silence_stdout()
        return 1
    except KeyboardInterrupt:
        print(f"maildepot: interrupted; {args.interrupt_note}", file=sys.stderr)
        return EXIT_INTERRUPTED
    except ConfigError as exc:
        print(f"maildepot {args.command}: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (MaildepotError, CrawlerError, OSError, ValueError) as exc:
        print(f"maildepot: error: {exc}", file=sys.stderr)
        return 1


def configure_output() -> None:
    """Make standard output and error safe for every character.

    On a Windows console Python writes any character, but output redirected
    to a file uses the ANSI code page, which has no Cyrillic or other letters
    and would stop the run. Redirected output is written as UTF-8 instead,
    and a character the console cannot show is replaced, never fatal.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            if stream.isatty():
                reconfigure(errors="replace")
            else:
                reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue


def build_parser(
    config: Mapping[str, Mapping[str, object]] | None = None,
) -> argparse.ArgumentParser:
    """Return the argument parser, with defaults from `config` applied.

    `config` maps a command name, or `common`, to option values, as
    `load_config` returns them. Raises `ConfigError` for a section or an
    option that does not exist.
    """
    tables = dict(config or {})
    parser = argparse.ArgumentParser(
        prog="maildepot",
        usage="maildepot COMMAND [options] [arguments]",
        description=_DESCRIPTION,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version", action="version", version=f"maildepot {__version__}"
    )
    commands = parser.add_subparsers(
        dest="command", required=True, metavar="COMMAND", title="commands"
    )
    built = {
        "scan": add_scan_command(commands, reading_options()),
        "merge": add_merge_command(commands, reading_options()),
        "find": add_find_command(commands, reading_options()),
        "index": add_index_command(commands, reading_options()),
        "upload": add_upload_command(commands, general_options()),
        "verify": add_verify_command(commands, general_options()),
    }
    for name in tables:
        if name != COMMON_SECTION and name not in built:
            choices = ", ".join((COMMON_SECTION, *COMMANDS))
            raise ConfigError(
                f"unknown section [{name}] in the configuration; use {choices}"
            )
    common = tables.get(COMMON_SECTION, {})
    for name, command in built.items():
        _apply_defaults(command, name, common, tables.get(name, {}))
    return parser


def _read_config(arguments: list[str]) -> dict[str, dict[str, object]]:
    finder = argparse.ArgumentParser(add_help=False)
    finder.add_argument("--config")
    known, _rest = finder.parse_known_args(arguments)
    path = find_config(known.config)
    if path is None:
        return {}
    return load_config(path)


def _apply_defaults(
    command: argparse.ArgumentParser,
    name: str,
    common: Mapping[str, object],
    section: Mapping[str, object],
) -> None:
    actions = _option_actions(command)
    values: dict[str, object] = {}
    for key, value in common.items():
        action = actions.get(key)
        if action is not None:
            values[action.dest] = _config_value(action, value)
    for key, value in section.items():
        action = actions.get(key)
        if action is None:
            options = ", ".join(sorted(name.replace("_", "-") for name in actions))
            raise ConfigError(
                f"[{name}] has no option {key.replace('_', '-')!r}; use {options}"
            )
        values[action.dest] = _config_value(action, value)
    # Kept so that a command can tell values typed on the command line from
    # those of the file, which they override.
    values["config_values"] = dict(values)
    command.set_defaults(**values)


def _option_actions(command: argparse.ArgumentParser) -> dict[str, argparse.Action]:
    """Return the config keys of a command: long option names and positionals."""
    actions: dict[str, argparse.Action] = {}
    # argparse offers no public list of a parser's arguments.
    for action in command._actions:
        if action.dest in ("help", "config", "handler"):
            continue
        if not action.option_strings:
            actions[action.dest] = action
        for flag in action.option_strings:
            if flag.startswith("--"):
                actions[flag[2:].replace("-", "_")] = action
    return actions


def _config_value(action: argparse.Action, value: object) -> object:
    """Return a configuration value as the option keeps it: one text as a list."""
    takes_list = isinstance(action, AppendAction) or action.nargs in ("*", "+")
    if takes_list and isinstance(value, str):
        return [value]
    return value


def _silence_stdout() -> None:
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, sys.stdout.fileno())


def _load_folder_names(args: argparse.Namespace) -> None:
    path = getattr(args, "folder_names", None)
    if path:
        register_folder_names(load_folder_names(path))
