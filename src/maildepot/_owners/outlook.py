"""Guess the address of one Outlook file, which holds all folders of its owner.

Every email costs some thirty small reads all over the file, and a hard disk does
about a hundred of them per second. So a few emails from all over the file are read
first, then some more, and the whole sample only when these do not settle the address.
"""

from __future__ import annotations

from dataclasses import dataclass

from maildepot._messages.folder_names import FOLDER_SENT
from maildepot._outlook.pst import PstFile
from maildepot._owners.decision import AddressGuess
from maildepot._owners.evidence import SKIPPED_FOLDERS
from maildepot._owners.evidence import AddressTally
from maildepot._reading.item import PstSelection
from maildepot._reading.item import convert_pst_entry
from maildepot._reading.item import iter_pst_file_items
from maildepot._scan.mailbox import Mailbox

__all__ = ["OutlookTask", "guess_outlook_file"]

# How many emails a look counts, of the sent mail and again of all other folders, and
# how far ahead an address must be then. More emails can be trusted with less.
_LOOKS = ((20, 3.0), (100, 1.5))
_CODEPAGE_SAMPLE = 20
# A tally keeps several accounts apart; here is only one.
_OWNER = ""


@dataclass(frozen=True)
class OutlookTask:
    """An Outlook file to guess the address of, at `path` or unpacked there.

    With `find_aliases`, the whole sample is read at once, because a look misses
    addresses that few emails name.
    """

    path: str
    source: Mailbox
    sample: int
    folder_sample: int
    find_aliases: bool = False


def guess_outlook_file(task: OutlookTask) -> AddressGuess | None:
    """Return the address of the file, if its emails name one."""
    tally = AddressTally(sample=task.sample, folder_sample=task.folder_sample)
    with PstFile(task.path, codepage_sample=_CODEPAGE_SAMPLE) as pst_file:
        if not task.find_aliases:
            for count, lead in _LOOKS:
                look, is_all = _look_at(pst_file, task.source, count)
                if is_all or look.is_clear(_OWNER, lead):
                    return look.guesses().get(_OWNER)
        tally.add_store_name(_OWNER, pst_file.display_name)
        _read_sample(pst_file, task, tally)
    return tally.guesses().get(_OWNER)


def _look_at(
    pst_file: PstFile, source: Mailbox, count: int
) -> tuple[AddressTally, bool]:
    """Return what a few emails say, and whether the file has no more than these."""
    tally = AddressTally()
    tally.add_store_name(_OWNER, pst_file.display_name)
    # Contacts and appointments say nothing, so more items than emails may be read.
    most = 2 * count
    sent = pst_file.iter_spread_entries(most, only_folders={FOLDER_SENT})
    others = pst_file.iter_spread_entries(
        most, skip_folders=SKIPPED_FOLDERS | {FOLDER_SENT}
    )
    is_all = True
    for entries in (sent, others):
        read = 0
        counted = 0
        for entry in entries:
            read += 1
            item = convert_pst_entry(entry, source, headers_only=True)
            if tally.add_item(_OWNER, item):
                counted += 1
            if counted >= count:
                break
        is_all = is_all and read < most and counted < count
    return tally, is_all


def _read_sample(pst_file: PstFile, task: OutlookTask, tally: AddressTally) -> None:
    """Count the whole sample, sent mail first, so that it is always in it."""
    sent = PstSelection(
        only_folders={FOLDER_SENT}, per_folder=task.folder_sample, headers_only=True
    )
    others = PstSelection(
        skip_folders=SKIPPED_FOLDERS | {FOLDER_SENT},
        per_folder=task.folder_sample,
        headers_only=True,
    )
    for selection in (sent, others):
        for item in iter_pst_file_items(pst_file, task.source, selection):
            tally.add_item(_OWNER, item)
            if tally.is_full(_OWNER):
                return
