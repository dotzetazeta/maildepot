"""What a merge returns: one result per mail file and the report over all of them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field

from maildepot._merge.state import SourceRecord
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "MergeReport",
    "SourceResult",
    "result_of",
]


@dataclass
class SourceResult:
    """What a merge did with one source.

    `status` is `"merged"`, `"done"` (merged by an earlier run and not
    changed since, so not read again), `"copy"` (identical to an earlier
    file, not read again) or `"failed"` (with `error`). `messages` counts the
    items read, `written` the emails written, `duplicates` the copies left
    out, `items` the contacts, appointments and other items written,
    `skipped` the other items that are not email, and `errors` the items that
    could not be read. A resumed source counts what all runs did.
    """

    source: Mailbox
    status: str = "merged"
    messages: int = 0
    written: int = 0
    duplicates: int = 0
    items: int = 0
    skipped: int = 0
    errors: int = 0
    error: str | None = None


@dataclass
class MergeReport:
    """The result of a merge: one `SourceResult` per source, in input order.

    `files` lists the mbox files of the mail home, relative to the destination,
    and `issues` counts the messages written with lost or incomplete content.
    `addresses` maps each account to its address, as `guess_addresses`
    decides it from the account's mail. `address_bases` tells what decided it:
    `"sent"`, `"received"` or `"store"` (see `AddressGuess`), and
    `address_aliases` lists the other addresses of accounts that have some.
    `items` counts the other Outlook items written, by kind, and `resumed`
    tells whether the run added to a tree an earlier run started. `written`
    counts what all runs wrote for the sources, and `added` the emails that
    this run wrote.
    `not_opened` lists archives that were not looked into, such as `.7z` and
    `.rar` files and archives inside archives.
    """

    destination: str
    dry_run: bool
    results: list[SourceResult] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    bytes_written: int = 0
    issues: int = 0
    addresses: dict[str, str] = field(default_factory=dict)
    address_bases: dict[str, str] = field(default_factory=dict)
    address_aliases: dict[str, list[str]] = field(default_factory=dict)
    items: dict[str, int] = field(default_factory=dict)
    resumed: bool = False
    added: int = 0
    not_opened: list[str] = field(default_factory=list)

    @property
    def failures(self) -> dict[str, str]:
        """The mail files that could not be read, with the reason."""
        failed: dict[str, str] = {}
        for result in self.results:
            if result.status == "failed":
                failed[result.source.location] = result.error or "cannot be read"
        return failed

    @property
    def messages(self) -> int:
        """Items read from all sources."""
        return _total(self.results, "messages")

    @property
    def written(self) -> int:
        """Emails written."""
        return _total(self.results, "written")

    @property
    def duplicates(self) -> int:
        """Duplicate copies left out."""
        return _total(self.results, "duplicates")

    @property
    def skipped(self) -> int:
        """Items that are not email and were not kept."""
        return _total(self.results, "skipped")

    @property
    def errors(self) -> int:
        """Items that could not be read, plus sources that failed."""
        count = _total(self.results, "errors")
        for result in self.results:
            if result.status == "failed":
                count += 1
        return count


def result_of(record: SourceRecord) -> SourceResult:
    return SourceResult(
        source=record.source,
        status=record.status,
        messages=record.messages,
        written=record.written,
        duplicates=record.duplicates,
        items=record.items,
        skipped=record.skipped,
        errors=record.errors,
        error=record.error,
    )


def _total(results: Sequence[SourceResult], attribute: str) -> int:
    total = 0
    for result in results:
        total += int(getattr(result, attribute))
    return total
