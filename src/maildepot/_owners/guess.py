"""Guess the email address of each mail file from its mail.

Account names from file and directory names, such as `outlook` or
`Local Folders`, rarely say whose mail it is. The mail itself says it, in
several ways, and each message adds weighted evidence for the addresses it
names:

- the `From` address of sent mail (the sent folder as the PST store marks it,
  whatever its language, or by its name, or a Gmail `Sent` label);
- the mailbox Outlook delivered a message to (`PR_RECEIVED_BY_*`), which PST
  and OST files keep for received mail;
- the envelope recipient that mail servers add: `Delivered-To`,
  `X-Original-To`, `Envelope-To` and the `for <...>` of `Received` lines;
- the `From` address of a message that was never delivered (no `Received`
  lines), which is mail the owner wrote, wherever it was filed;
- and, only without any of these, the `To` and `Cc` of personal mail.

Deleted items, junk mail, drafts and the outbox are not read. Mailing lists
and bulk mail (`List-Id`, `Precedence: bulk` and similar) never count by their
`To` header, because that names the list, not the reader. No folder can give
more than a sample of messages, so one large folder cannot outvote the rest.

The address with the most evidence wins. A PST that Outlook named after its
account, such as `emma@example.com`, is named so when its mail supports it. Other
addresses with real evidence, such as a Gmail account collected into the same
PST, are kept as aliases.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from crawler.archives import ExtractionLimits
from crawler.tools import ProgressMeter

from maildepot._messages.folder_names import FOLDER_SENT
from maildepot._messages.folder_names import canonical_folder
from maildepot._owners.addresses import header_bytes
from maildepot._owners.decision import AddressGuess
from maildepot._owners.evidence import DEFAULT_ADDRESS_SAMPLE
from maildepot._owners.evidence import DEFAULT_FOLDER_SAMPLE
from maildepot._owners.evidence import SKIPPED_FOLDERS
from maildepot._owners.evidence import AddressTally
from maildepot._owners.evidence import is_sent_folder
from maildepot._owners.outlook import OutlookTask
from maildepot._owners.outlook import guess_outlook_file
from maildepot._reading.reader import SourceReader
from maildepot._reading.unpacking import ArchiveSpool
from maildepot._scan.limits import ARCHIVE_LIMITS
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind

__all__ = [
    "guess_addresses",
    "tally_addresses",
]

logger = logging.getLogger(__name__)


def guess_addresses(
    sources: Sequence[Mailbox],
    *,
    sample: int = DEFAULT_ADDRESS_SAMPLE,
    folder_sample: int = DEFAULT_FOLDER_SAMPLE,
    find_aliases: bool = False,
    limits: ExtractionLimits | None = None,
    temporary_dir: Path | None = None,
    spool: ArchiveSpool | None = None,
    progress: ProgressMeter | None = None,
) -> dict[str, AddressGuess]:
    """Return the address guessed for each source, by its `location`.

    Every PST and OST file is guessed on its own, whatever its name, and so is
    every mbox file from Gmail. The other mbox, `.eml` and maildir sources of one
    account in one directory are guessed together, because an account's sent mail
    and inbox are separate files there. Sources without evidence of their own
    follow the sources of the same account name, if these agree. A copy
    (`copy_of`) gets the guess of the file it copies.

    About 40 emails from all over a PST file are read, half of them sent mail. Only
    when these do not settle the address, or with `find_aliases`, up to `sample`
    messages are read, and up to `folder_sample` per folder, sent mail first. That
    is also the sample of an account of other mail files.

    Sources with `named` set (named by an account map) are left out, and so
    are sources without any evidence. Sources that cannot be read are skipped
    with a logged warning. Archives are unpacked to `temporary_dir`, or to a
    temporary directory of their own; `spool` shares what is unpacked with a
    later reader. `progress` is advanced by one per source.
    """
    active_limits = limits if limits is not None else ARCHIVE_LIMITS
    unnamed = [source for source in sources if not source.named]
    if progress is not None:
        progress.advance(len(sources) - len(unnamed))
    if spool is None:
        with closing(ArchiveSpool(temporary_dir, active_limits)) as own:
            own.expect(unnamed)
            return guess_addresses(
                unnamed,
                sample=sample,
                folder_sample=folder_sample,
                find_aliases=find_aliases,
                limits=active_limits,
                spool=own,
                progress=progress,
            )
    tasks: list[OutlookTask] = []
    others: list[Mailbox] = []
    for source in unnamed:
        if source.is_pst:
            tasks.append(
                OutlookTask(source.path, source, sample, folder_sample, find_aliases)
            )
        else:
            others.append(replace(source, account=_guess_key(source)))
    reader = SourceReader(limits=active_limits, spool=spool)
    guesses = _guess_outlook_files(tasks, reader, progress)
    tally = tally_addresses(
        others,
        sample=sample,
        folder_sample=folder_sample,
        limits=active_limits,
        spool=spool,
        progress=progress,
    )
    return _guesses_by_location(unnamed, tally, guesses)


def _guess_outlook_files(
    tasks: Sequence[OutlookTask],
    reader: SourceReader,
    progress: ProgressMeter | None,
) -> dict[str, AddressGuess]:
    """Return the guess of each PST and OST file that has one, by its location."""
    guesses: dict[str, AddressGuess] = {}
    for task in tasks:
        source = task.source
        if source.copy_of is None and source.error is None:
            guess = _guess_file(task, reader)
            if guess is not None:
                guesses[source.location] = guess
        if progress is not None:
            progress.advance()
    for task in tasks:
        copied = guesses.get(task.source.copy_of or "")
        if copied is not None:
            guesses[task.source.location] = copied
    return guesses


def _guess_file(task: OutlookTask, reader: SourceReader) -> AddressGuess | None:
    """Guess the address of one file; one in an archive has to be unpacked."""
    try:
        if task.source.member is None:
            return guess_outlook_file(task)
        with reader.member_file(task.source) as path:
            return guess_outlook_file(replace(task, path=str(path)))
    except SOURCE_ERRORS as exc:
        logger.warning("%s: %s", task.source.location, exc)
        return None


def _guesses_by_location(
    sources: Sequence[Mailbox],
    tally: AddressTally,
    outlook_guesses: Mapping[str, AddressGuess],
) -> dict[str, AddressGuess]:
    """Return the guess of each source; without one, that of its neighbors."""
    decided = tally.guesses()
    guesses: dict[str, AddressGuess] = {}
    by_directory: dict[str, list[AddressGuess]] = {}
    by_account: dict[str, list[AddressGuess]] = {}
    without: list[Mailbox] = []
    for source in sources:
        own = _own_key(source)
        if source.is_pst:
            guess = outlook_guesses.get(source.location)
        else:
            guess = decided.get(own if tally.count(own) else _guess_key(source))
        if guess is not None:
            guesses[source.location] = guess
            by_directory.setdefault(_guess_key(source), []).append(guess)
            by_account.setdefault(source.account, []).append(guess)
        elif not source.is_pst:
            without.append(source)
    for source in without:
        near = _common_guess(by_directory.get(_guess_key(source), []))
        # Every Takeout has its mail in a directory `Mail`, whoever it belongs to.
        if near is None and not tally.count(_own_key(source)):
            near = _common_guess(by_account.get(source.account, []))
        if near is not None:
            guesses[source.location] = near
    return guesses


def _common_guess(guesses: Sequence[AddressGuess]) -> AddressGuess | None:
    """Return the first guess, if all of them name the same address."""
    addresses: set[str] = set()
    for guess in guesses:
        addresses.add(guess.address.lower())
    if len(addresses) != 1:
        return None
    return guesses[0]


def tally_addresses(
    sources: Sequence[Mailbox],
    *,
    sample: int = DEFAULT_ADDRESS_SAMPLE,
    folder_sample: int = DEFAULT_FOLDER_SAMPLE,
    limits: ExtractionLimits,
    spool: ArchiveSpool,
    progress: ProgressMeter | None = None,
) -> AddressTally:
    """Collect the address evidence of each account's mail, but of no PST file.

    The sent mail of every source is read first, then the other folders, so
    that the sample always holds the sent mail. Deleted items, junk mail,
    drafts and the outbox are not read.
    """
    tally = AddressTally(sample=sample, folder_sample=folder_sample)
    reader = SourceReader(limits=limits, spool=spool)
    for source in sources:
        if source.copy_of is None and is_sent_folder(source.folder_path):
            _tally_source(reader, source, tally)
    for source in sources:
        if source.copy_of is None and _is_other_folder(source.folder_path):
            _tally_source(reader, source, tally)
        if progress is not None:
            progress.advance()
    return tally


def _guess_key(source: Mailbox) -> str:
    """Return the name a source is guessed under: its file, or its account.

    Accounts of the same name in two directories may belong to two people: every
    Gmail Takeout has its mail in a directory `Mail`.
    """
    parts = (source.copy_of or source.location).split("/")
    directory = parts[:-1]
    for index, part in enumerate(directory):
        if part == source.account:
            directory = parts[:index]
    return "/".join(directory) + "\0" + source.account


def _own_key(source: Mailbox) -> str:
    # No account name contains a NUL character, so these keys stay apart.
    return "\0" + (source.copy_of or source.location)


def _may_be_apart(source: Mailbox) -> bool:
    """Return whether a file may be from Gmail, beside files of another person.

    In an archive, all files of a directory come from one program.
    """
    return source.kind is MailboxKind.MBOX and source.member is None


def _is_from_gmail(source: Mailbox, data: bytes) -> bool:
    """Return whether an mbox file is an export of Gmail, by one of its emails.

    Such a file holds received and sent mail, so it says itself whose it is.
    """
    if source.kind is not MailboxKind.MBOX:
        return False
    headers = header_bytes(data).lower()
    return b"x-gm-thrid:" in headers or b"x-gmail-labels:" in headers


def _is_other_folder(folder: Sequence[str]) -> bool:
    """Return whether a folder is read after the sent mail: not sent, not skipped."""
    top = canonical_folder(folder)[:1]
    if not top:
        return True
    return top[0] != FOLDER_SENT and top[0] not in SKIPPED_FOLDERS


def _tally_source(reader: SourceReader, source: Mailbox, tally: AddressTally) -> None:
    account = source.account
    if source.error is not None:
        return
    if tally.is_full(account) and not _may_be_apart(source):
        return
    is_first = True
    try:
        for item in reader.iter_items(source):
            if is_first and _is_from_gmail(source, item.data):
                account = _own_key(source)
            is_first = False
            # Each source is one folder: stop once it has its sample.
            if not tally.wants(account, item.folder):
                return
            tally.add_item(account, item)
    except SOURCE_ERRORS as exc:
        logger.warning("%s: %s", source.location, exc)
