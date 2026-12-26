"""Command line: `maildepot` or `python -m maildepot`.

Each command has a module of its own; this one builds the parser, applies the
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

from maildepot._cli.common import AppendAction
from maildepot._cli.common import general_options
from maildepot._cli.common import reading_options
from maildepot._cli.config import COMMON_SECTION
from maildepot._cli.config import MAIL_HOME_KEY
from maildepot._cli.config import MAIL_HOME_OPTIONS
from maildepot._cli.config import SEVERAL_MEANINGS
from maildepot._cli.config import choose_form
from maildepot._cli.config import find_config
from maildepot._cli.config import load_config
from maildepot._cli.config import place_mail_home
from maildepot._cli.find import add_find_command
from maildepot._cli.free_space import add_free_space_command
from maildepot._cli.index import add_index_command
from maildepot._cli.merge import add_merge_command
from maildepot._cli.missing import add_missing_command
from maildepot._cli.scan import add_scan_command
from maildepot._cli.summary import add_summary_command
from maildepot._cli.update import add_update_command
from maildepot._cli.upload import add_upload_command
from maildepot._cli.verify import add_verify_command
from maildepot._common.values import check_encoding
from maildepot._exceptions import ConfigError
from maildepot._exceptions import MaildepotError
from maildepot._messages.folder_names import load_folder_names
from maildepot._messages.folder_names import register_folder_names
from maildepot._version import __version__

__all__ = ["COMMANDS", "build_parser", "configure_output", "main", "option_values"]

EXIT_USAGE = 2
EXIT_INTERRUPTED = 130
# Libraries that log every font table and CSS rule they skip; their messages
# show only with --verbose.
_CHATTY_LIBRARIES = ("fontTools", "fpdf", "PIL", "xhtml2pdf", "reportlab")
COMMANDS = (
    "scan",
    "merge",
    "update",
    "find",
    "free-space",
    "index",
    "missing",
    "summary",
    "upload",
    "verify",
)


_DESCRIPTION = """\
Find, merge, search and move email backups: Outlook (.pst, .ost), mbox
(Thunderbird and others), .eml, .emlx, .msg and maildir, in
any depth of directories and in archives. Sources are only read, never changed.

Work in steps:
  1. scan    list the mail files found and the account each belongs to
  2. merge   write their emails to one mail home, sorted by account, each once;
             try --dry-run first
  3. verify  check the mail home against what the merge wrote
  4. find    search the emails in mail files or a mail home; export what you find
  5. update  add new emails later: from the same places, and from Gmail or iCloud
  6. free-space  find emails online that the mail home holds safely; move them to
             the trash there, after you have seen the list and typed their number

More: upload copies an account to an IMAP server, summary counts mail per sender or
year, index makes find fast, and missing lists what a mail home does not hold of an
old backup.
"""

_EPILOG = """\
examples:
  maildepot scan D:/Backups
  maildepot merge D:/Backups --to E:/Mail --dry-run
  maildepot merge D:/Backups --to E:/Mail --include contacts,calendar
  maildepot verify E:/Mail
  maildepot find E:/Mail --from grace --after 2019-01-01 --export D:/Found
  maildepot update E:/Mail --add-login emma@gmail.com
  maildepot free-space E:/Mail --before 2020-01-01
  maildepot upload E:/Mail --imap imap.gmail.com --user you@gmail.com

A maildepot.toml file in the current directory, or one given with --config,
sets default options per command; see docs/command-line.md.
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
        _check_encodings(args)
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
        "update": add_update_command(commands, general_options()),
        "find": add_find_command(commands, reading_options()),
        "free-space": add_free_space_command(commands, general_options()),
        "index": add_index_command(commands, reading_options()),
        "missing": add_missing_command(commands, reading_options()),
        "summary": add_summary_command(commands, reading_options()),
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
    _check_common(common, built)
    for name, command in built.items():
        _apply_defaults(command, name, common, tables.get(name, {}))
    return parser


def option_values(
    config: Mapping[str, Mapping[str, object]],
    command: str,
    *,
    common_only: bool = False,
) -> dict[str, object]:
    """Return what `config` sets for a command, by the names that its code uses.

    With `common_only`, only the `common` table counts. The values are checked as on
    the command line; raises `ConfigError` for one that is not valid.
    """
    args = build_parser(config).parse_args([command])
    if common_only:
        common = config.get(COMMON_SECTION, {})
        args = build_parser({COMMON_SECTION: common}).parse_args([command])
    values: dict[str, object] = args.config_values
    _check_encodings(argparse.Namespace(**values))
    _load_folder_names(argparse.Namespace(**values))
    return values


def _check_common(
    common: Mapping[str, object], commands: Mapping[str, argparse.ArgumentParser]
) -> None:
    """Raise `ConfigError` for a key of `common` that is not the same for all.

    That is a key which no command has, or one that commands understand differently.
    """
    known = {MAIL_HOME_KEY}
    for command in commands.values():
        known.update(_option_actions(command))
    for key in common:
        if key in SEVERAL_MEANINGS:
            names = [
                name for name in commands if key in _option_actions(commands[name])
            ]
            advice = f"put it into the table of a command: [{'], ['.join(names)}]"
            if key in MAIL_HOME_OPTIONS.values():
                advice = f"for the mail home, use {MAIL_HOME_KEY!r}; otherwise {advice}"
            raise ConfigError(
                f"[{COMMON_SECTION}] cannot have {key.replace('_', '-')!r}, which means"
                f" different things in different commands; {advice}"
            )
        if key not in known:
            raise ConfigError(
                f"[{COMMON_SECTION}] has {key.replace('_', '-')!r}, which is an option"
                f" of no command; the mail home is {MAIL_HOME_KEY!r}"
            )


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
    common, section = place_mail_home(name, common, section)
    common = choose_form(name, common, section)
    values: dict[str, object] = {}
    for key, value in common.items():
        action = actions.get(key)
        if action is not None:
            _add_config_value(values, action, key, value)
    for key, value in section.items():
        action = actions.get(key)
        if action is None:
            keys = [option.replace("_", "-") for option in actions]
            if name in MAIL_HOME_OPTIONS:
                keys.append(MAIL_HOME_KEY)
            options = ", ".join(sorted(keys))
            raise ConfigError(
                f"[{name}] has no option {key.replace('_', '-')!r}; use {options}"
            )
        _add_config_value(values, action, key, value)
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


def _add_config_value(
    values: dict[str, object], action: argparse.Action, key: str, value: object
) -> None:
    """Add a value of the configuration file as the option keeps it.

    The value is checked as one on the command line is, which argparse does
    not do for defaults. Raises `ConfigError` for a value that is not valid.
    """
    name = key.replace("_", "-")
    if action.nargs == 0:
        if not isinstance(value, bool):
            raise ConfigError(f"{name} must be true or false, not {value!r}")
        if value:
            values[action.dest] = action.const
        elif action.dest not in values or values[action.dest] == action.const:
            # It also takes back what [common] says.
            values[action.dest] = action.default
        return
    texts = _config_texts(name, value)
    if isinstance(action, AppendAction) or action.nargs in ("*", "+"):
        values[action.dest] = texts
        return
    text = ",".join(texts)
    if action.choices is not None and text not in action.choices:
        choices = ", ".join(action.choices)
        raise ConfigError(f"{name} must be one of {choices}, not {text!r}")
    if not callable(action.type):
        values[action.dest] = text
        return
    try:
        values[action.dest] = action.type(text)
    except (argparse.ArgumentTypeError, ValueError) as exc:
        raise ConfigError(f"{name}: {exc}") from exc


def _config_texts(name: str, value: object) -> list[str]:
    """Return a value of the file, or the values of a list, as text."""
    items = value if isinstance(value, list) else [value]
    texts: list[str] = []
    for item in items:
        if isinstance(item, (bool, dict, list)):
            raise ConfigError(f"{name} must be text, not {item!r}")
        texts.append(str(item))
    return texts


def _silence_stdout() -> None:
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, sys.stdout.fileno())


def _check_encodings(args: argparse.Namespace) -> None:
    for name in ("fallback_charset", "csv_encoding"):
        encoding = getattr(args, name, None)
        if encoding is not None:
            check_encoding(encoding)


def _load_folder_names(args: argparse.Namespace) -> None:
    path = getattr(args, "folder_names", None)
    if path:
        register_folder_names(load_folder_names(path))
