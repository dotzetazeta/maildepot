"""Decide which address owns a mail file, from what its mail says."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field

from maildepot._owners.addresses import EXCHANGE_PREFIX

__all__ = [
    "BASIS_RECEIVED",
    "BASIS_SENT",
    "BASIS_STORE",
    "KIND_ENVELOPE",
    "KIND_ENVELOPE_EARLIER",
    "KIND_RECEIVED_BY",
    "KIND_SENT",
    "KIND_TO_FEW",
    "KIND_TO_ONLY",
    "KIND_WRITTEN",
    "KIND_WRITTEN_PST",
    "WEIGHTS",
    "AddressGuess",
    "Evidence",
    "decide",
    "is_clear",
]

BASIS_SENT = "sent"
BASIS_RECEIVED = "received"
BASIS_STORE = "store"
# The kinds of evidence and their weight per message.
KIND_SENT = "sent"
KIND_WRITTEN = "written"
KIND_WRITTEN_PST = "written-pst"
KIND_RECEIVED_BY = "received-by"
KIND_ENVELOPE = "envelope"
KIND_ENVELOPE_EARLIER = "envelope-earlier"
KIND_TO_ONLY = "to-only"
KIND_TO_FEW = "to-few"
WEIGHTS: dict[str, float] = {
    KIND_SENT: 4.0,
    KIND_RECEIVED_BY: 4.0,
    KIND_ENVELOPE: 3.0,
    KIND_WRITTEN_PST: 2.0,
    KIND_WRITTEN: 1.0,
    KIND_ENVELOPE_EARLIER: 1.0,
    KIND_TO_ONLY: 1.0,
    KIND_TO_FEW: 0.5,
}
_SENDING_KINDS = frozenset({KIND_SENT, KIND_WRITTEN, KIND_WRITTEN_PST})
# Evidence that an address belongs to the owner, and not only that mail was
# addressed to it; only such addresses become aliases.
_OWNER_KINDS = frozenset(
    {
        KIND_SENT,
        KIND_WRITTEN,
        KIND_WRITTEN_PST,
        KIND_RECEIVED_BY,
        KIND_ENVELOPE,
        KIND_ENVELOPE_EARLIER,
    }
)
# An alias needs this many messages and this share of the winner's score.
_ALIAS_MIN_MESSAGES = 2
_ALIAS_MIN_SHARE = 0.03
_MAX_ALIASES = 5
# The store name wins when its own evidence reaches this share of the best.
_STORE_MIN_SHARE = 0.05
# An address is clear when this many emails name it.
_CLEAR_MIN_MESSAGES = 10
_CLEAR_MIN_MESSAGES_WITHOUT_STORE = 50
_CLEAR_STORE_LEAD = 3


@dataclass(frozen=True)
class AddressGuess:
    """The address guessed for a mail file.

    `basis` says what decided it: `"sent"` when the mail file's own mail was sent
    from it, `"received"` when only received mail names it, and `"store"`
    when the PST or OST file is named after it and that outweighed the mail.
    `aliases` are other addresses of the same owner found in the mail, such as
    a Gmail address whose mail was collected into the same PST, most supported
    first.
    """

    address: str
    basis: str
    aliases: tuple[str, ...] = ()


@dataclass
class Evidence:
    """The evidence for the addresses of one account."""

    scores: dict[str, float] = field(default_factory=dict)
    kinds: dict[str, Counter[str]] = field(default_factory=dict)
    exchange: dict[str, str] = field(default_factory=dict)
    store_names: Counter[str] = field(default_factory=Counter)
    folders: Counter[tuple[str, ...]] = field(default_factory=Counter)
    messages: int = 0

    def add(self, address: str, kind: str) -> None:
        self.scores[address] = self.scores.get(address, 0.0) + WEIGHTS[kind]
        self.kinds.setdefault(address, Counter())[kind] += 1


def decide(evidence: Evidence) -> AddressGuess | None:
    """Return the address the evidence of one account points to."""
    scores, kinds = _by_address(evidence)
    store = _store_name(evidence)
    if not scores:
        if store is None:
            return None
        return AddressGuess(store, BASIS_STORE)
    ranked = sorted(
        scores,
        key=lambda address: (-scores[address], -_sending(kinds[address]), address),
    )
    best = ranked[0]
    basis = BASIS_RECEIVED
    if _sending(kinds[best]) > 0:
        basis = BASIS_SENT
    # Outlook names a data file after its account: trust that name when the
    # mail supports it at all.
    is_supported = scores.get(store or "", 0.0) >= scores[best] * _STORE_MIN_SHARE
    if store is not None and store != best and is_supported:
        best = store
        basis = BASIS_STORE
    return AddressGuess(best, basis, _aliases_of(best, ranked, scores, kinds))


def is_clear(evidence: Evidence, lead: float) -> bool:
    """Return whether more emails would hardly change the address.

    Enough emails name it, its score is `lead` times that of any other address, and
    no other one sent more mail. An address that is the name of the data file needs
    no lead, only clearly more support than it has to have.
    """
    guess = decide(evidence)
    if guess is None:
        return False
    scores, kinds = _by_address(evidence)
    kinds_of_best = kinds.get(guess.address, Counter())
    messages = sum(kinds_of_best.values())
    if messages < _CLEAR_MIN_MESSAGES:
        return False
    own = scores[guess.address]
    store = _store_name(evidence)
    # A few emails for the name of the file would be enough to choose it.
    may_be_store = store in scores or messages < _CLEAR_MIN_MESSAGES_WITHOUT_STORE
    if store is not None and store != guess.address and may_be_store:
        return False
    if guess.address == store:
        return own >= max(scores.values()) * _STORE_MIN_SHARE * _CLEAR_STORE_LEAD
    for address, score in scores.items():
        if address == guess.address:
            continue
        if score * lead > own or _sending(kinds[address]) > _sending(kinds_of_best):
            return False
    return True


def _by_address(
    evidence: Evidence,
) -> tuple[dict[str, float], dict[str, Counter[str]]]:
    """Return the score and the kinds of evidence of each internet address."""
    scores: dict[str, float] = {}
    kinds: dict[str, Counter[str]] = {}
    for key, score in evidence.scores.items():
        address = _resolve(key, evidence.exchange)
        if address is None:
            continue
        scores[address] = scores.get(address, 0.0) + score
        kinds.setdefault(address, Counter()).update(evidence.kinds[key])
    return scores, kinds


def _store_name(evidence: Evidence) -> str | None:
    if not evidence.store_names:
        return None
    return evidence.store_names.most_common(1)[0][0]


def _aliases_of(
    best: str,
    ranked: Sequence[str],
    scores: Mapping[str, float],
    kinds: dict[str, Counter[str]],
) -> tuple[str, ...]:
    """Return the other addresses of the owner of `best`, best first."""
    aliases: list[str] = []
    for address in ranked:
        if len(aliases) >= _MAX_ALIASES:
            break
        if address != best and _is_alias(scores, kinds, address, scores[best]):
            aliases.append(address)
    return tuple(aliases)


def _sending(kinds: Counter[str]) -> float:
    """Return the score an address got as a sender."""
    total = 0.0
    for kind, count in kinds.items():
        if kind in _SENDING_KINDS:
            total += WEIGHTS[kind] * count
    return total


def _is_alias(
    scores: Mapping[str, float],
    kinds: dict[str, Counter[str]],
    address: str,
    best: float,
) -> bool:
    owner_messages = 0
    for kind, count in kinds[address].items():
        if kind in _OWNER_KINDS:
            owner_messages += count
    if owner_messages < _ALIAS_MIN_MESSAGES:
        return False
    return scores[address] >= best * _ALIAS_MIN_SHARE


def _resolve(key: str, exchange: Mapping[str, str]) -> str | None:
    """Return the internet address of an evidence key, if it has one."""
    if not key.startswith(EXCHANGE_PREFIX):
        return key
    return exchange.get(key[len(EXCHANGE_PREFIX) :])
