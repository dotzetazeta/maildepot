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
from collections.abc import Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from crawler.archives import DEFAULT_EXTRACTION_LIMITS
from crawler.archives import ExtractionLimits
from crawler.tools import ProgressMeter

from maildepot._messages.folder_names import FOLDER_SENT
from maildepot._messages.folder_names import canonical_folder
from maildepot._messages.text import TEXT_ERRORS
from maildepot._owners.decision import AddressGuess
from maildepot._owners.evidence import DEFAULT_ADDRESS_SAMPLE
from maildepot._owners.evidence import DEFAULT_FOLDER_SAMPLE
from maildepot._owners.evidence import SKIPPED_FOLDERS
from maildepot._owners.evidence import AddressTally
from maildepot._owners.evidence import is_sent_folder
from maildepot._reading.reader import SourceReader
from maildepot._reading.unpacking import ArchiveSpool
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox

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
    limits: ExtractionLimits | None = None,
    temporary_dir: Path | None = None,
    spool: ArchiveSpool | None = None,
    progress: ProgressMeter | None = None,
) -> dict[str, AddressGuess]:
    """Return the address guessed for each source, by its `location`.

    Every PST and OST file is guessed on its own, whatever its name. The
    mbox, `.eml` and maildir sources of one account are guessed together,
    because an account's sent mail and inbox are separate files there. Up to
    `sample` messages per PST file or account, and up to `folder_sample` per
    folder, are read, sent mail first. A copy (`copy_of`) gets the guess of the
    file it copies.

    Sources with `named` set (named by an account map) are left out, and so
    are sources without any evidence. Sources that cannot be read are skipped
    with a logged warning. Archives are unpacked to `temporary_dir`, or to a
    temporary directory of their own; `spool` shares what is unpacked with a
    later reader. `progress` is advanced by one per message read.
    """
    keys: dict[str, str] = {}
    keyed: list[Mailbox] = []
    for source in sources:
        if source.named:
            continue
        key = _guess_key(source)
        keys[source.location] = key
        keyed.append(replace(source, account=key))
    tally = tally_addresses(
        keyed,
        sample=sample,
        folder_sample=folder_sample,
        limits=limits,
        temporary_dir=temporary_dir,
        spool=spool,
        progress=progress,
    )
    decided = tally.guesses()
    guesses: dict[str, AddressGuess] = {}
    for location, key in keys.items():
        guess = decided.get(key)
        if guess is not None:
            guesses[location] = guess
    return guesses


def tally_addresses(
    sources: Sequence[Mailbox],
    *,
    sample: int = DEFAULT_ADDRESS_SAMPLE,
    folder_sample: int = DEFAULT_FOLDER_SAMPLE,
    limits: ExtractionLimits | None = None,
    temporary_dir: Path | None = None,
    spool: ArchiveSpool | None = None,
    progress: ProgressMeter | None = None,
) -> AddressTally:
    """Collect the address evidence of each account's mail.

    The sent mail of every source is read first, then the other folders, so
    that the sample always holds the sent mail. Deleted items, junk mail,
    drafts and the outbox are not read.
    """
    active_limits = limits if limits is not None else DEFAULT_EXTRACTION_LIMITS
    if spool is None:
        with closing(ArchiveSpool(temporary_dir, active_limits)) as own:
            own.expect(sources)
            return tally_addresses(
                sources,
                sample=sample,
                folder_sample=folder_sample,
                limits=active_limits,
                spool=own,
                progress=progress,
            )
    tally = AddressTally(sample=sample, folder_sample=folder_sample)
    sent_reader = SourceReader(
        limits=active_limits,
        spool=spool,
        only_folders={FOLDER_SENT},
        per_folder=folder_sample,
        headers_only=True,
    )
    for source in sources:
        if source.copy_of is not None or tally.is_full(source.account):
            continue
        if not source.is_pst and not is_sent_folder(source.folder_path):
            continue
        _tally_source(sent_reader, source, tally, progress)
    other_reader = SourceReader(
        limits=active_limits,
        spool=spool,
        skip_folders=SKIPPED_FOLDERS | {FOLDER_SENT},
        per_folder=folder_sample,
        headers_only=True,
    )
    for source in sources:
        if source.copy_of is not None or tally.is_full(source.account):
            continue
        if not source.is_pst and not _is_other_folder(source.folder_path):
            continue
        _tally_source(other_reader, source, tally, progress)
    return tally


def _guess_key(source: Mailbox) -> str:
    """Return the name a source is guessed under: its file, or its account."""
    if not source.is_pst:
        return source.account
    # No account name contains a NUL character, so these keys stay apart.
    if source.copy_of is not None:
        return "\0" + source.copy_of
    return "\0" + source.location


def _is_other_folder(folder: Sequence[str]) -> bool:
    """Return whether a folder is read after the sent mail: not sent, not skipped."""
    top = canonical_folder(folder)[:1]
    if not top:
        return True
    return top[0] != FOLDER_SENT and top[0] not in SKIPPED_FOLDERS


def _tally_source(
    reader: SourceReader,
    source: Mailbox,
    tally: AddressTally,
    progress: ProgressMeter | None,
) -> None:
    account = source.account
    if source.error is not None:
        return
    try:
        for item in reader.iter_items(source):
            if progress is not None:
                progress.advance()
            if item.store_name is not None:
                tally.add_store_name(account, item.store_name)
            if item.error is not None or not item.is_mail:
                continue
            try:
                tally.add(
                    account,
                    item.data,
                    folder=item.folder,
                    role=item.role,
                    message=item.message,
                )
            except TEXT_ERRORS as exc:
                logger.debug("no address read from item %d: %s", item.number, exc)
            if tally.is_full(account):
                return
            # Other sources are one folder each: stop once it has its sample.
            if not source.is_pst and not tally.wants(account, item.folder):
                return
    except SOURCE_ERRORS as exc:
        logger.warning("%s: %s", source.location, exc)
