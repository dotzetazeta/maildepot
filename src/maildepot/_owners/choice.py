"""Choose mail files by account, whether named by their path or by their mail."""

from __future__ import annotations

from collections.abc import Sequence

from crawler.archives import ExtractionLimits

from maildepot._common.matching import matches_any
from maildepot._owners.guess import guess_addresses
from maildepot._owners.naming import name_accounts_by_address
from maildepot._scan.mailbox import Mailbox

__all__ = ["choose_accounts"]


def choose_accounts(
    sources: Sequence[Mailbox],
    patterns: tuple[str, ...],
    *,
    limits: ExtractionLimits | None = None,
) -> list[Mailbox]:
    """Return the sources of the accounts that are like one of `patterns`.

    A merge names accounts by the address of their mail, while a file on disk
    may be called `outlook.pst`. A source therefore matches by either name. The
    addresses are looked up, in a sample of the mail, only for sources that do
    not match by their path. A source that cannot be read stays, because
    nobody knows whose mail it holds.
    """
    if not patterns:
        return list(sources)
    unknown: list[Mailbox] = []
    for source in sources:
        if not _is_certain(source) and not matches_any(source.account, patterns):
            unknown.append(source)
    by_address: dict[str, Mailbox] = {}
    if unknown:
        guesses = guess_addresses(unknown, limits=limits)
        for source in name_accounts_by_address(unknown, guesses):
            by_address[source.location] = source
    chosen: list[Mailbox] = []
    for source in sources:
        source = by_address.get(source.location, source)
        if source.error is not None or matches_any(source.account, patterns):
            chosen.append(source)
    return chosen


def _is_certain(source: Mailbox) -> bool:
    if source.named or source.error is not None:
        return True
    return "@" in source.account
