"""The commands that read and write mail trees: scan, merge, verify and upload."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from crawler import ProgressMeter
from crawler import human_size

from maildepot._addresses import BASIS_RECEIVED
from maildepot._addresses import BASIS_STORE
from maildepot._addresses import AddressGuess
from maildepot._addresses import guess_addresses
from maildepot._addresses import name_accounts_by_address
from maildepot._addresses import write_account_map
from maildepot._cli_common import AppendAction
from maildepot._cli_common import command_parser
from maildepot._cli_common import find_mailboxes
from maildepot._cli_common import parse_size
from maildepot._cli_common import shows_progress
from maildepot._dedup import DEDUP_SCOPES
from maildepot._exceptions import ConfigError
from maildepot._folders import parse_collapse
from maildepot._items import parse_item_kinds
from maildepot._merge import MergeOptions
from maildepot._merge import MergeReport
from maildepot._merge import merge_mailboxes
from maildepot._oauth import MicrosoftLogin
from maildepot._probe import FolderStats
from maildepot._probe import MailboxProbe
from maildepot._probe import probe_sources
from maildepot._sources import MailboxSource
from maildepot._state import STATE_DIR_NAME
from maildepot._upload import ImapSettings
from maildepot._upload import UploadReport
from maildepot._upload import tree_accounts
from maildepot._upload import upload_tree
from maildepot._verify import VerifyReport
from maildepot._verify import verify_tree

__all__ = [
    "add_merge_command",
    "add_scan_command",
    "add_upload_command",
    "add_verify_command",
]

Commands = argparse._SubParsersAction  # type: ignore[type-arg]

_SECURITY_CHOICES = ("ssl", "starttls", "none")

_SCAN_EXAMPLES = """\
examples:
  maildepot scan D:/Backups
  maildepot scan D:/Backups C:/Users/ali/AppData/Roaming/Thunderbird
  maildepot scan D:/Backups --account-map accounts.json
  maildepot scan D:/Backups --no-archives --json > sources.json
  maildepot scan D:/Backups --guess-addresses
  maildepot scan D:/Backups --write-account-map accounts.json
  maildepot scan D:/Backups --no-progress > sources.txt
  maildepot scan D:/Old/outlook.ost --tree
  maildepot scan D:/Old/outlook.ost --stats --guess-addresses
  maildepot scan D:/Backups --stats --json > sources.json
"""

_MERGE_EXAMPLES = """\
examples:
  maildepot merge D:/Backups --to E:/Mail --dry-run
  maildepot merge D:/Backups --to E:/Mail
  maildepot merge D:/Backups E:/Old --to E:/Mail --workers 4
  maildepot merge D:/Old/outlook.pst --to E:/Outlook --no-dedup
  maildepot merge D:/Backups --to E:/Mail --scope account --merge-aliases
  maildepot merge D:/Backups --to E:/Mail --account-map accounts.json
  maildepot merge D:/Backups --to E:/Mail --split-by-year --max-size 2G
  maildepot merge D:/Backups --to E:/Mail --include contacts,calendar
  maildepot merge D:/Backups --to E:/Mail --collapse Inbox,Sent
  maildepot merge D:/Backups --to E:/Mail --keep-folder-names --no-gmail-labels
  maildepot merge D:/Backups --to E:/Mail --keep-account-names --no-archives
  maildepot merge D:/Backups --to E:/Mail --csv-encoding utf-8

Run the same command again after an interruption: the merge goes on from its
last checkpoint. Run it with more sources to add them to the tree.

An account map is a JSON object of pattern to account name, matched against
each source path (archive!/member for archive members), first match wins:
  {"*/outlook*.pst": "ali@acme.com", "*/imap.gmail.com/*": "ali@gmail.com"}
"""

_VERIFY_EXAMPLES = """\
examples:
  maildepot verify E:/Mail
  maildepot verify E:/Mail --deep
  maildepot verify E:/Mail --deep --fallback-charset cp1254
"""

_UPLOAD_EXAMPLES = """\
examples:
  maildepot upload E:/Mail --imap imap.gmail.com --user ali@gmail.com --dry-run
  maildepot upload E:/Mail --account ali@gmail.com --imap imap.gmail.com \\
      --user ali@gmail.com --password-env MAIL_PASSWORD
  maildepot upload E:/Mail --account ali@acme.com --imap outlook.office365.com \\
      --user ali@acme.com --oauth2 microsoft --oauth2-client-id CLIENT_ID \\
      --oauth2-cache D:/Keys/acme-token.json
  maildepot upload E:/Mail --account ali@outlook.com --imap outlook.office365.com \\
      --user ali@outlook.com --oauth2 microsoft --oauth2-client-id CLIENT_ID \\
      --oauth2-tenant consumers
  maildepot upload E:/Mail --imap imap.example.com --user ali \\
      --oauth2-token-env MAIL_TOKEN
  maildepot upload E:/Mail --imap mail.example.com --user ali --folder Inbox \\
      --folder Sent/2019 --folder-prefix "Old mail"
  maildepot upload E:/Mail --imap localhost --port 1143 --security none --user ali

Without --password-env, --oauth2 or --oauth2-token-env the password is asked
for. Gmail needs an app password (2-Step Verification on). Microsoft 365 and
Outlook.com accept no passwords: --oauth2 microsoft prints a code to enter at
microsoft.com/devicelogin, with the client ID of an app registration (see the
README). A message is sent once: run the command again after an interruption.
"""


def add_scan_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `scan` command."""
    command = command_parser(
        commands,
        parents,
        "scan",
        "scan SOURCE... [options]",
        "List the mailboxes found in SOURCE",
        "Files are recognized by content, so Thunderbird mbox files without an"
        " extension are found too; each directory of .eml files and each"
        " maildir folder is one mailbox. Each line shows the kind, size,"
        " account, folder and location; identical files are marked as copies."
        " Writes nothing unless --write-account-map is given.",
        _SCAN_EXAMPLES,
    )
    _add_sources(command)
    command.add_argument(
        "--json",
        action="store_true",
        help="print a JSON list instead of lines (default: lines)",
    )
    command.add_argument(
        "--guess-addresses",
        action="store_true",
        help="guess the address of each mailbox as merge does: read up to 3000"
        " message headers per mailbox (200 per folder, sent mail first) and"
        " weigh who sent the owner's mail and where received mail was"
        " delivered; other addresses of the owner are listed as aliases"
        " (default: off)",
    )
    command.add_argument(
        "--write-account-map",
        metavar="FILE",
        help="guess the addresses and write an account map of every source to"
        " its account to FILE, to edit and pass to --account-map"
        " (default: none)",
    )
    command.add_argument(
        "--tree",
        action="store_true",
        help="also show the folders of each mailbox with their item counts; a"
        " PST or OST file needs only its folder table, other mailboxes are"
        " read to count (default: off)",
    )
    command.add_argument(
        "--stats",
        action="store_true",
        help="show the folder tree with unread emails, size and first and last"
        " date per folder; reads every message header (default: off)",
    )
    command.set_defaults(handler=_run_scan, interrupt_note="nothing was written")
    return command


def add_merge_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `merge` command."""
    command = command_parser(
        commands,
        parents,
        "merge",
        "merge SOURCE... --to DEST [options]",
        "Convert, deduplicate and merge the mailboxes in SOURCE into DEST",
        "Names each account by the address of its mail, so the files of one"
        " person merge into one account whatever they are called. Writes"
        " DEST/<account>/<folder> mbox files (subfolders in <folder>.sbd"
        f" directories), other Outlook items in DEST/_items/<account>, and the"
        f" reports DEST/{STATE_DIR_NAME}/sources.csv, duplicates.csv,"
        " issues.csv, summary.json and report.html. DEST must be new, empty"
        " or a tree an earlier merge wrote: an interrupted merge goes on from"
        " its last checkpoint, and new sources are added.",
        _MERGE_EXAMPLES,
    )
    _add_sources(command)
    command.add_argument(
        "--to",
        metavar="DEST",
        dest="destination",
        help="the mail tree to write (required)",
    )
    command.add_argument(
        "--dry-run",
        action="store_true",
        help="read and count everything, write nothing (default: write)",
    )
    _add_dedup_options(command)
    _add_layout_options(command)
    _add_run_options(command)
    command.set_defaults(
        handler=_run_merge,
        interrupt_note="run the same command again to go on from the last"
        " checkpoint",
    )
    return command


def add_verify_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `verify` command."""
    command = command_parser(
        commands,
        parents,
        "verify",
        "verify TREE [options]",
        "Check that a merged tree is complete and unchanged",
        "Every file the merges wrote must exist with its size, and every mbox"
        " file must hold the number of messages written to it. With --deep,"
        " every source is read again and each of its emails must be in the"
        " tree, as itself or as a duplicate left out. Changes nothing. Exits"
        " with 1 when a problem is found.",
        _VERIFY_EXAMPLES,
    )
    command.add_argument(
        "tree", nargs="?", metavar="TREE", help="the tree a merge wrote"
    )
    command.add_argument(
        "--deep",
        action="store_true",
        help="also read every source again (default: check the tree only)",
    )
    command.set_defaults(handler=_run_verify, interrupt_note="nothing was changed")
    return command


def add_upload_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `upload` command."""
    command = command_parser(
        commands,
        parents,
        "upload",
        "upload TREE --imap HOST --user NAME [options]",
        "Copy the mail of one account of a merged tree to an IMAP server",
        "Each folder of the tree becomes a folder on the server; Sent, Drafts,"
        " Trash, Junk and Archives go to the server's own folders of that"
        " kind. Messages keep their read state and date. What was sent is"
        f" kept in TREE/{STATE_DIR_NAME}/upload-state.sqlite, so a second run"
        " sends only what is new. Contacts and calendars are not uploaded.",
        _UPLOAD_EXAMPLES,
    )
    command.add_argument(
        "tree", nargs="?", metavar="TREE", help="the tree a merge wrote"
    )
    _add_server_options(command)
    command.add_argument(
        "--account",
        metavar="NAME",
        help="the account directory of TREE to upload (default: the only one)",
    )
    command.add_argument(
        "--folder",
        dest="folders",
        action=AppendAction,
        metavar="FOLDER",
        help="upload only this folder and its subfolders, such as Inbox or"
        " Sent/2019; repeat for more (default: every folder)",
    )
    command.add_argument(
        "--dry-run",
        action="store_true",
        help="log in and list the folders that would be used, send nothing"
        " (default: send)",
    )
    command.set_defaults(
        handler=_run_upload,
        interrupt_note="run the same command again to send the rest",
    )
    return command


def _add_sources(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "sources",
        nargs="*",
        metavar="SOURCE",
        help="a directory to search, or a single file",
    )


def _add_dedup_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--scope",
        choices=DEDUP_SCOPES,
        default="folder",
        help="where duplicates are looked for: the same folder of an account,"
        " the whole account, or everywhere (default: folder)",
    )
    command.add_argument(
        "--no-dedup",
        action="store_true",
        help="keep every copy (default: remove duplicates)",
    )
    command.add_argument(
        "--keep-account-names",
        action="store_true",
        help="do not name accounts by the address of their mail; keep the names"
        " from the paths (default: name by address)",
    )
    command.add_argument(
        "--merge-aliases",
        action="store_true",
        help="make one account of addresses the mail shows to belong to one"
        " person (default: one account per address)",
    )


def _add_layout_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--keep-folder-names",
        action="store_true",
        help="do not rename well-known folders such as Sent Items to Sent"
        " (default: rename)",
    )
    command.add_argument(
        "--no-gmail-labels",
        action="store_true",
        help="keep a Gmail Takeout file as one folder (default: place each"
        " message by its labels)",
    )
    command.add_argument(
        "--split-by-year",
        action="store_true",
        help="write each folder as one subfolder per year, such as"
        " Inbox.sbd/2019 (default: one file per folder)",
    )
    command.add_argument(
        "--max-size",
        type=parse_size,
        metavar="SIZE",
        help="start a new file (Inbox-002, Inbox-003, ...) before a file grows"
        " past SIZE, such as 2G or 500M (default: no limit)",
    )
    command.add_argument(
        "--collapse",
        type=_collapse,
        default=frozenset(),
        metavar="FOLDERS",
        help="merge the subfolders of these top-level folders into them, comma"
        " separated, such as Inbox,Sent (Inbox.sbd/A goes to Inbox), or all"
        " (default: keep subfolders)",
    )
    command.add_argument(
        "--include",
        type=_item_kinds,
        default=frozenset(),
        metavar="KINDS",
        help="also keep these Outlook items, comma separated: contacts (.vcf),"
        " calendar and tasks (.ics), notes (.md), other (.jsonl), or all"
        " (default: email only)",
    )


def _add_run_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--workers",
        type=_positive,
        default=1,
        metavar="N",
        help="read PST and OST files with N processes (default: 1)",
    )
    command.add_argument(
        "--checkpoint-every",
        type=_positive,
        default=1000,
        metavar="N",
        help="save the progress every N items, to go on from after an"
        " interruption (default: 1000)",
    )
    command.add_argument(
        "--csv-encoding",
        default="utf-8-sig",
        metavar="NAME",
        help="the encoding of the CSV reports (default: utf-8-sig, UTF-8 that"
        " Excel opens)",
    )


def _add_server_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--imap", metavar="HOST", help="the IMAP server (required)")
    command.add_argument("--user", metavar="NAME", help="the login name (required)")
    command.add_argument(
        "--port",
        type=_positive,
        metavar="N",
        help="the server port (default: 993 for ssl, 143 otherwise)",
    )
    command.add_argument(
        "--security",
        choices=_SECURITY_CHOICES,
        default="ssl",
        help="ssl, starttls, or none for a server on this computer" " (default: ssl)",
    )
    command.add_argument(
        "--password-env",
        metavar="VAR",
        help="read the password from this environment variable (default: ask)",
    )
    command.add_argument(
        "--oauth2-token-env",
        metavar="VAR",
        help="log in with the OAuth 2.0 access token in this environment"
        " variable (default: a password)",
    )
    command.add_argument(
        "--oauth2",
        choices=("microsoft",),
        metavar="PROVIDER",
        help="sign in with OAuth 2.0 in a browser: microsoft, for Microsoft 365"
        " and Outlook.com, which accept no passwords (default: a password)",
    )
    command.add_argument(
        "--oauth2-client-id",
        metavar="ID",
        help="the application (client) ID of your app registration in Microsoft"
        " Entra, for --oauth2 microsoft (required with it; see the README)",
    )
    command.add_argument(
        "--oauth2-tenant",
        default="common",
        metavar="NAME",
        help="common, consumers (Outlook.com), organizations, or your tenant ID"
        " or domain (default: common)",
    )
    command.add_argument(
        "--oauth2-cache",
        metavar="FILE",
        help="keep the sign-in in FILE, so that the next run needs no code; keep"
        " FILE private (default: sign in each run)",
    )
    command.add_argument(
        "--folder-prefix",
        default="",
        metavar="NAME",
        help="put every folder that is not special below this folder, such as"
        ' "Old mail" (default: none)',
    )


def _item_kinds(text: str) -> frozenset[str]:
    try:
        return parse_item_kinds(text)
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _collapse(text: str) -> frozenset[str]:
    try:
        return parse_collapse(text)
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _positive(text: str) -> int:
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"not a whole number above 0: {text!r}")
    return number


def _run_scan(args: argparse.Namespace) -> int:
    found = find_mailboxes(args, map_may_be_missing=True)
    sources = found
    guesses: dict[str, AddressGuess] = {}
    if args.guess_addresses or args.write_account_map:
        meter = ProgressMeter(
            "Guessing addresses", unit="messages", enabled=shows_progress(args)
        )
        with meter:
            guesses = guess_addresses(found, progress=meter)
        sources = name_accounts_by_address(found, guesses)
    probes: list[MailboxProbe] = []
    if args.tree or args.stats:
        probes = _probe(args, sources)
    if args.json:
        _print_scan_json(sources, guesses, probes, with_addresses=args.guess_addresses)
    else:
        for source in sources:
            print(_source_line(source))
        if args.guess_addresses:
            _print_addresses(found, guesses)
        if probes:
            _print_probes(probes)
    if args.write_account_map:
        count = write_account_map(args.write_account_map, sources)
        print(
            f"account map with {count:,} sources written to"
            f" {args.write_account_map}",
            file=sys.stderr,
        )
    copies = 0
    for source in sources:
        if source.copy_of is not None:
            copies += 1
    print(
        f"{len(sources):,} mailboxes found, {copies:,} of them copies", file=sys.stderr
    )
    return 0


def _probe(
    args: argparse.Namespace, sources: Sequence[MailboxSource]
) -> list[MailboxProbe]:
    label = "Reading headers" if args.stats else "Counting"
    meter = ProgressMeter(label, unit="items", enabled=shows_progress(args))
    with tempfile.TemporaryDirectory(prefix="maildepot-") as temporary, meter:
        return probe_sources(
            sources,
            stats=args.stats,
            temporary_dir=Path(temporary),
            progress=meter,
        )


def _print_probes(probes: Sequence[MailboxProbe]) -> None:
    for title, folders, has_stats, error in _probe_groups(probes):
        print()
        print(title)
        if error is not None:
            print(f"  cannot read: {error}")
            continue
        for line in _folder_tree_lines(folders, has_stats=has_stats):
            print(f"  {line}")


def _probe_groups(
    probes: Sequence[MailboxProbe],
) -> list[tuple[str, list[FolderStats], bool, str | None]]:
    """Return one tree per PST or OST file, and one per account for the rest."""
    groups: list[tuple[str, list[FolderStats], bool, str | None]] = []
    by_account: dict[str, list[FolderStats]] = {}
    stats_by_account: dict[str, bool] = {}
    for probe in probes:
        source = probe.source
        if source.is_pst or probe.error is not None:
            title = f"{source.location}  (account {source.account})"
            groups.append((title, probe.folders, probe.has_stats, probe.error))
            continue
        folders = by_account.setdefault(source.account, [])
        folders.extend(probe.folders)
        stats_by_account[source.account] = probe.has_stats
    for account, folders in by_account.items():
        title = f"account {account}"
        groups.append((title, folders, stats_by_account[account], None))
    return groups


def _folder_tree_lines(
    folders: Sequence[FolderStats], *, has_stats: bool = False
) -> list[str]:
    """Return a folder tree, indented by depth, with counts in columns.

    Folders that hold nothing themselves but have subfolders are shown too.
    The last line holds the totals.
    """
    merged: dict[tuple[str, ...], FolderStats] = {}
    for folder in folders:
        existing = merged.get(folder.path)
        if existing is None:
            merged[folder.path] = FolderStats(folder.path)
            existing = merged[folder.path]
        existing.add(folder)
        for depth in range(1, len(folder.path)):
            parent = folder.path[:depth]
            if parent not in merged:
                merged[parent] = FolderStats(parent)
    stored = _stored_order(folders)
    if stored:
        ordered = _tree_order(list(merged), stored)
    else:
        ordered = sorted(merged)
    rows: list[tuple[str, FolderStats]] = []
    total = FolderStats(())
    for path in ordered:
        folder = merged[path]
        name = "  " * (len(path) - 1) + (path[-1] if path else "(top)")
        rows.append((name, folder))
        total.add(folder)
    rows.append(("total", total))
    width = len("folder")
    for name, _folder in rows:
        width = max(width, len(name))
    heading = f"{'folder':<{width}}  {'items':>9}"
    if has_stats:
        heading += f"  {'unread':>7}  {'size':>9}  dates"
    lines = [heading]
    for name, folder in rows:
        line = f"{name:<{width}}  {folder.items:>9,}"
        if has_stats:
            line += _stats_columns(folder)
        lines.append(line.rstrip())
    return lines


def _stored_order(folders: Sequence[FolderStats]) -> list[tuple[str, ...]]:
    """Return the paths in their stored order (a PST tree), else nothing."""
    paths: list[tuple[str, ...]] = []
    for folder in folders:
        paths.append(folder.path)
    if paths == sorted(paths):
        return []
    return paths


def _tree_order(
    paths: list[tuple[str, ...]], stored: list[tuple[str, ...]]
) -> list[tuple[str, ...]]:
    rank: dict[tuple[str, ...], int] = {}
    for index, path in enumerate(stored):
        rank.setdefault(path, index)

    def key(path: tuple[str, ...]) -> list[int]:
        ranks: list[int] = []
        for depth in range(1, len(path) + 1):
            ranks.append(rank.get(path[:depth], len(stored)))
        return ranks

    return sorted(paths, key=key)


def _stats_columns(folder: FolderStats) -> str:
    if not folder.messages and not folder.other and not folder.errors:
        return f"  {'-':>7}  {'-':>9}"
    dates = ""
    if folder.oldest is not None and folder.newest is not None:
        dates = f"{folder.oldest:%Y-%m-%d} .. {folder.newest:%Y-%m-%d}"
    text = f"  {folder.unread:>7,}  {human_size(folder.size):>9}  {dates:<22}"
    extras: list[str] = []
    if folder.other:
        extras.append(f"{folder.other:,} other items")
    if folder.errors:
        extras.append(f"{folder.errors:,} unreadable")
    if extras:
        text += "  " + ", ".join(extras)
    return text


def _folder_rows(probe: MailboxProbe) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for folder in probe.folders:
        row: dict[str, object] = {"folder": list(folder.path), "items": folder.items}
        if probe.has_stats:
            row["emails"] = folder.messages
            row["other_items"] = folder.other
            row["unread"] = folder.unread
            row["size"] = folder.size
            row["oldest"] = folder.oldest.isoformat() if folder.oldest else None
            row["newest"] = folder.newest.isoformat() if folder.newest else None
            row["unreadable"] = folder.errors
        rows.append(row)
    return rows


def _print_scan_json(
    sources: Sequence[MailboxSource],
    guesses: dict[str, AddressGuess],
    probes: Sequence[MailboxProbe],
    *,
    with_addresses: bool,
) -> None:
    by_location: dict[str, MailboxProbe] = {}
    for probe in probes:
        by_location[probe.source.location] = probe
    rows = []
    for source in sources:
        row = _source_row(source)
        found_probe = by_location.get(source.location)
        if found_probe is not None:
            row["folders"] = _folder_rows(found_probe)
            row["error"] = found_probe.error
        if with_addresses:
            guess = guesses.get(source.location)
            row["address"] = None
            row["address_basis"] = None
            row["address_aliases"] = []
            if guess is not None:
                row["address"] = guess.address
                row["address_basis"] = guess.basis
                row["address_aliases"] = list(guess.aliases)
        rows.append(row)
    print(json.dumps(rows, indent=2, ensure_ascii=False))


def _run_merge(args: argparse.Namespace) -> int:
    if not args.destination:
        raise ConfigError("give the tree to write with --to DEST")
    sources = find_mailboxes(args)
    if not sources:
        print("maildepot: no mailboxes found", file=sys.stderr)
        return 1
    options = MergeOptions(
        deduplicate=not args.no_dedup,
        scope=args.scope,
        keep_folder_names=args.keep_folder_names,
        gmail_labels=not args.no_gmail_labels,
        collapse=args.collapse,
        split_by_year=args.split_by_year,
        max_file_size=args.max_size,
        name_by_address=not args.keep_account_names,
        merge_aliases=args.merge_aliases,
        include=args.include,
        workers=args.workers,
        checkpoint_every=args.checkpoint_every,
        csv_encoding=args.csv_encoding,
        fallback_charset=args.fallback_charset,
    )
    report = merge_mailboxes(
        sources,
        args.destination,
        options,
        dry_run=args.dry_run,
        show_progress=shows_progress(args),
    )
    _print_merge_report(report)
    if report.errors:
        return 1
    return 0


def _run_verify(args: argparse.Namespace) -> int:
    if not args.tree:
        raise ConfigError("give the TREE to verify")
    meter = ProgressMeter("Checking", unit="messages", enabled=shows_progress(args))
    with meter:
        report = verify_tree(
            args.tree,
            deep=args.deep,
            fallback_charset=args.fallback_charset,
            progress=meter,
        )
    _print_verify_report(report)
    if report.is_ok:
        return 0
    return 1


def _run_upload(args: argparse.Namespace) -> int:
    if not args.tree:
        raise ConfigError("give the TREE to upload")
    if not args.imap or not args.user:
        raise ConfigError("give the server with --imap HOST and --user NAME")
    account = args.account
    if account is None:
        account = _only_account(args.tree)
    settings = _imap_settings(args)
    meter = ProgressMeter("Uploading", unit="files", enabled=shows_progress(args))
    with meter:
        report = upload_tree(
            args.tree,
            settings,
            account=account,
            folders=args.folders or (),
            dry_run=args.dry_run,
            progress=meter,
        )
    _print_upload_report(report)
    if report.failed:
        return 1
    return 0


def _only_account(tree: str) -> str:
    accounts = tree_accounts(tree)
    if len(accounts) == 1:
        return accounts[0]
    if not accounts:
        raise ConfigError(f"no mail found in {tree}")
    raise ConfigError(
        "the tree has several accounts; choose one with --account: "
        + ", ".join(accounts)
    )


def _imap_settings(args: argparse.Namespace) -> ImapSettings:
    password = None
    token = None
    provider = None
    if args.oauth2 == "microsoft":
        login = MicrosoftLogin(
            args.oauth2_client_id or "",
            tenant=args.oauth2_tenant,
            cache=args.oauth2_cache,
            show=_show_sign_in,
        )
        provider = login.token
    elif args.oauth2_token_env:
        token = _environment_value(args.oauth2_token_env)
    elif args.password_env:
        password = _environment_value(args.password_env)
    else:
        password = getpass.getpass(f"Password for {args.user} at {args.imap}: ")
    return ImapSettings(
        host=args.imap,
        user=args.user,
        password=password,
        oauth2_token=token,
        oauth2_token_provider=provider,
        port=args.port,
        security=args.security,
        folder_prefix=args.folder_prefix,
    )


def _show_sign_in(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _environment_value(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ConfigError(
            f"the environment variable {name} is not set in this window. Set it"
            f" in the same window before the command: in PowerShell"
            f' $env:{name} = "...", in Command Prompt set {name}=..., on'
            f" macOS and Linux export {name}=... (a variable made with setx is"
            f" seen only by windows opened afterwards). Or leave out the option"
            f" to be asked."
        )
    return value


def _print_merge_report(report: MergeReport) -> None:
    for result in report.results:
        source = result.source
        if result.status == "failed":
            print(f"[FAIL] {source.location}: {result.error}", file=sys.stderr)
        elif result.status == "copy":
            print(f"[copy] {source.location} (same as {source.copy_of})")
        elif result.status == "done":
            print(f"[done] {source.location}: merged before, not changed since")
        else:
            print(
                f"[ok]   {source.location}: {result.written:,} written,"
                f" {result.duplicates:,} duplicates, {result.items:,} items,"
                f" {result.skipped:,} not kept, {result.errors:,} unreadable"
            )
    _print_merge_addresses(report)
    verb = "would be written" if report.dry_run else "written"
    print(
        f"{report.messages:,} items read, {report.written:,} emails {verb}"
        f" ({human_size(report.bytes_written)} in {len(report.files):,} files),"
        f" {report.duplicates:,} duplicates, {_items_text(report)},"
        f" {report.skipped:,} not kept, {report.errors:,} errors,"
        f" {report.issues:,} with issues",
        file=sys.stderr,
    )
    if report.resumed:
        print("the run went on from an earlier one", file=sys.stderr)
    if not report.dry_run:
        print(f"reports: {report.destination}/{STATE_DIR_NAME}", file=sys.stderr)


def _print_merge_addresses(report: MergeReport) -> None:
    for account, address in sorted(report.addresses.items()):
        basis = _basis_text(report.address_bases.get(account, ""))
        aliases = _aliases_text(report.address_aliases.get(account, []))
        if account == address:
            print(f"[addr] {account}: {basis}{aliases}")
        else:
            print(f"[addr] {account}: {address}, {basis}{aliases}")


def _items_text(report: MergeReport) -> str:
    if not report.items:
        return "0 other items"
    parts = []
    for kind, count in sorted(report.items.items()):
        parts.append(f"{count:,} {kind}")
    return ", ".join(parts)


def _print_verify_report(report: VerifyReport) -> None:
    for problem in report.problems:
        print(f"[{problem.kind}] {problem.path}: {problem.detail}")
    text = f"{report.files:,} files and {report.messages:,} messages checked"
    if report.sources:
        text += (
            f", {report.sources:,} sources with {report.source_messages:,}"
            " emails read again"
        )
    if report.is_ok:
        text += "; no problems found"
    else:
        text += f"; {len(report.problems):,} problems found"
    print(text, file=sys.stderr)


def _print_upload_report(report: UploadReport) -> None:
    for folder, server_folder in report.folders.items():
        print(f"[folder] {folder} -> {server_folder}")
    for folder, reason in report.failures:
        print(f"[FAIL] {folder}: {reason}", file=sys.stderr)
    verb = "would be uploaded" if report.dry_run else "uploaded"
    print(
        f"{report.account}: {report.uploaded:,} messages {verb}"
        f" ({human_size(report.bytes_uploaded)}), {report.already:,} sent"
        f" before, {report.failed:,} refused",
        file=sys.stderr,
    )


def _print_addresses(
    sources: Sequence[MailboxSource], guesses: dict[str, AddressGuess]
) -> None:
    for source in sources:
        if source.named:
            continue
        guess = guesses.get(source.location)
        if guess is None:
            print(f"[addr] {source.location}: no address found, stays {source.account}")
            continue
        print(
            f"[addr] {source.location}: {guess.address}"
            f" ({_basis_text(guess.basis)}){_aliases_text(list(guess.aliases))}"
        )


def _basis_text(basis: str) -> str:
    if basis == BASIS_RECEIVED:
        return "from received mail"
    if basis == BASIS_STORE:
        return "named by the data file"
    return "from sent mail"


def _aliases_text(aliases: list[str]) -> str:
    if not aliases:
        return ""
    return "; also " + ", ".join(aliases)


def _source_row(source: MailboxSource) -> dict[str, object]:
    return {
        "kind": source.kind.value,
        "location": source.location,
        "size": source.size,
        "account": source.account,
        "folder": list(source.folder),
        "copy_of": source.copy_of,
    }


def _source_line(source: MailboxSource) -> str:
    size = "?" if source.size is None else human_size(source.size)
    folder = "/".join(source.folder) or "-"
    line = f"{source.kind.value:<7}  {size:>9}  {source.account}  {folder}  "
    line += source.location
    if source.copy_of is not None:
        line += f"  (copy of {source.copy_of})"
    return line
