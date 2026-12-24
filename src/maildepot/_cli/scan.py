"""The `scan` command."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from crawler.tools import ProgressMeter
from crawler.tools import human_size

from maildepot._cli.common import Commands
from maildepot._cli.common import add_sources
from maildepot._cli.common import aliases_text
from maildepot._cli.common import basis_text
from maildepot._cli.common import command_parser
from maildepot._cli.common import failure_status
from maildepot._cli.common import find_mailboxes
from maildepot._cli.common import shows_progress
from maildepot._owners.decision import AddressGuess
from maildepot._owners.guess import guess_addresses
from maildepot._owners.naming import name_accounts_by_address
from maildepot._owners.naming import write_account_map
from maildepot._reading.overview import FolderStats
from maildepot._reading.overview import MailboxProbe
from maildepot._reading.overview import probe_sources
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "add_scan_command",
]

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
    add_sources(command)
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
    return _print_summary(sources)


def _print_summary(sources: Sequence[Mailbox]) -> int:
    """Print the counts and what cannot be read; return the exit status."""
    copies = 0
    failed: dict[str, str] = {}
    for source in sources:
        if source.copy_of is not None:
            copies += 1
        if source.error is not None:
            failed[source.location] = source.error
    text = f"{len(sources) - len(failed):,} mailboxes found, {copies:,} of them copies"
    if failed:
        text += f"; {len(failed):,} files or folders cannot be read"
    print(text, file=sys.stderr)
    return failure_status(failed)


def _probe(args: argparse.Namespace, sources: Sequence[Mailbox]) -> list[MailboxProbe]:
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
    merged = _with_parents(folders)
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


def _with_parents(
    folders: Sequence[FolderStats],
) -> dict[tuple[str, ...], FolderStats]:
    """Return the counts by path, with every folder above another one."""
    merged: dict[tuple[str, ...], FolderStats] = {}
    for folder in folders:
        merged.setdefault(folder.path, FolderStats(folder.path)).add(folder)
        for depth in range(1, len(folder.path)):
            parent = folder.path[:depth]
            merged.setdefault(parent, FolderStats(parent))
    return merged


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
    sources: Sequence[Mailbox],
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
            row["error"] = found_probe.error or source.error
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


def _print_addresses(
    sources: Sequence[Mailbox], guesses: dict[str, AddressGuess]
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
            f" ({basis_text(guess.basis)}){aliases_text(list(guess.aliases))}"
        )


def _source_row(source: Mailbox) -> dict[str, object]:
    return {
        "kind": source.kind.value,
        "location": source.location,
        "size": source.size,
        "account": source.account,
        "folder": list(source.folder_path),
        "copy_of": source.copy_of,
        "error": source.error,
    }


def _source_line(source: Mailbox) -> str:
    size = "?" if source.size is None else human_size(source.size)
    folder = source.folder or "-"
    line = f"{source.kind.value:<7}  {size:>9}  {source.account}  {folder}  "
    line += source.location
    if source.copy_of is not None:
        line += f"  (copy of {source.copy_of})"
    return line
