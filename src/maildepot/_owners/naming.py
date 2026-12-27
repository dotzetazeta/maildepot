"""Name accounts by their address, and write the account map."""

from __future__ import annotations

import glob
import json
import os
from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import replace

from crawler.tools import atomic_path

from maildepot._common.values import full_path
from maildepot._owners.decision import AddressGuess
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "merge_alias_accounts",
    "name_accounts_by_address",
    "owners_of",
    "write_account_map",
]


def name_accounts_by_address(
    sources: Sequence[Mailbox], guesses: Mapping[str, AddressGuess]
) -> list[Mailbox]:
    """Return `sources` with each account renamed to its guessed address.

    `guesses` is what `guess_addresses` returned. Renamed sources get `named`
    set. Sources without a guess keep their account.
    """
    named: list[Mailbox] = []
    for source in sources:
        guess = guesses.get(source.location)
        if guess is None:
            named.append(source)
        else:
            named.append(replace(source, account=guess.address, named=True))
    return named


def owners_of(sources: Sequence[Mailbox]) -> dict[str, str]:
    """Return whose mail each source holds, by its `location`.

    Only sources with `named` set are in it: named by their address, or by an
    account map. The other names are only what their paths suggest.
    """
    owners: dict[str, str] = {}
    for source in sources:
        if source.named:
            owners[source.location] = source.account
    return owners


def merge_alias_accounts(
    sources: Sequence[Mailbox], guesses: Mapping[str, AddressGuess]
) -> list[Mailbox]:
    """Return `sources` with accounts that are aliases of each other made one.

    Two accounts are one when the guess of one lists the address of the other
    among its aliases, directly or through a chain of aliases. The account
    with the most sources keeps its name; on a tie, the first by name.
    `sources` must already be named by address (see
    `name_accounts_by_address`).
    """
    parents: dict[str, str] = {}
    for guess in guesses.values():
        for alias in guess.aliases:
            _union(parents, guess.address.lower(), alias.lower())
    counts: dict[str, int] = {}
    for source in sources:
        key = source.account.lower()
        counts[key] = counts.get(key, 0) + 1
    chosen: dict[str, str] = {}
    for source in sources:
        root = _find(parents, source.account.lower())
        current = chosen.get(root)
        if current is None or _is_better_name(source.account, current, counts):
            chosen[root] = source.account
    merged: list[Mailbox] = []
    for source in sources:
        root = _find(parents, source.account.lower())
        name = chosen[root]
        if name == source.account:
            merged.append(source)
        else:
            merged.append(replace(source, account=name, named=True))
    return merged


def _union(parents: dict[str, str], first: str, second: str) -> None:
    first_root = _find(parents, first)
    second_root = _find(parents, second)
    if first_root != second_root:
        parents[max(first_root, second_root)] = min(first_root, second_root)


def _find(parents: dict[str, str], key: str) -> str:
    root = key
    while parents.get(root, root) != root:
        root = parents[root]
    # Point every key on the way at the root, so later lookups are short.
    while parents.get(key, key) != root:
        following = parents[key]
        parents[key] = root
        key = following
    return root


def _is_better_name(candidate: str, current: str, counts: Mapping[str, int]) -> bool:
    candidate_count = counts.get(candidate.lower(), 0)
    current_count = counts.get(current.lower(), 0)
    if candidate_count != current_count:
        return candidate_count > current_count
    return candidate.lower() < current.lower()


def write_account_map(path: str | os.PathLike[str], sources: Sequence[Mailbox]) -> int:
    """Write a JSON account map of every source's location to its account.

    Each source is listed by its exact location, so the file can be edited
    and passed to `AccountMap`. Returns the number of sources written.
    """
    patterns: dict[str, str] = {}
    for source in sources:
        patterns[glob.escape(source.location)] = source.account
    with atomic_path(full_path(path)) as temporary:
        temporary.write_text(
            json.dumps(patterns, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return len(patterns)
