"""Whose mail is it: guess the address of each mail file, and name accounts by hand.

`MailData` and the `merge` command do this by themselves. Use these functions
to look at the guesses first, or to write them to an account map, edit it and
pass it on.
"""

from __future__ import annotations

from maildepot._owners.decision import BASIS_RECEIVED
from maildepot._owners.decision import BASIS_SENT
from maildepot._owners.decision import BASIS_STORE
from maildepot._owners.decision import AddressGuess
from maildepot._owners.guess import guess_addresses
from maildepot._owners.naming import merge_alias_accounts
from maildepot._owners.naming import name_accounts_by_address
from maildepot._owners.naming import write_account_map
from maildepot._scan.mailbox import AccountMap

__all__ = [
    "BASIS_RECEIVED",
    "BASIS_SENT",
    "BASIS_STORE",
    "AccountMap",
    "AddressGuess",
    "guess_addresses",
    "merge_alias_accounts",
    "name_accounts_by_address",
    "write_account_map",
]
