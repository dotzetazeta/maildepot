"""Guess the email address of each mailbox from its mail.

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
account, such as `ali@acme.com`, is named so when its mail supports it. Other
addresses with real evidence, such as a Gmail account collected into the same
PST, are kept as aliases.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import re
from collections import Counter
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from dataclasses import field
from dataclasses import replace
from email import policy
from email.message import Message
from email.parser import BytesHeaderParser
from email.utils import getaddresses
from pathlib import Path

from crawler.archives import DEFAULT_EXTRACTION_LIMITS
from crawler.archives import ExtractionLimits
from crawler.tools import ProgressMeter
from crawler.tools import atomic_path

from maildepot._folders import FOLDER_DRAFTS
from maildepot._folders import FOLDER_INBOX
from maildepot._folders import FOLDER_JUNK
from maildepot._folders import FOLDER_OUTBOX
from maildepot._folders import FOLDER_SENT
from maildepot._folders import FOLDER_TRASH
from maildepot._folders import canonical_folder
from maildepot._mime import MapiMessage
from maildepot._properties import PR_ADDRTYPE
from maildepot._properties import PR_EMAIL_ADDRESS
from maildepot._properties import PR_RCVD_REPRESENTING_ADDRTYPE
from maildepot._properties import PR_RCVD_REPRESENTING_EMAIL_ADDRESS
from maildepot._properties import PR_RCVD_REPRESENTING_SMTP_ADDRESS
from maildepot._properties import PR_RECEIVED_BY_ADDRTYPE
from maildepot._properties import PR_RECEIVED_BY_EMAIL_ADDRESS
from maildepot._properties import PR_RECEIVED_BY_SMTP_ADDRESS
from maildepot._properties import PR_SENDER_ADDRTYPE
from maildepot._properties import PR_SENDER_EMAIL_ADDRESS
from maildepot._properties import PR_SENDER_SMTP_ADDRESS
from maildepot._properties import PR_SENT_REPRESENTING_ADDRTYPE
from maildepot._properties import PR_SENT_REPRESENTING_EMAIL_ADDRESS
from maildepot._properties import PR_SENT_REPRESENTING_SMTP_ADDRESS
from maildepot._properties import PR_SMTP_ADDRESS
from maildepot._properties import PR_TRANSPORT_MESSAGE_HEADERS
from maildepot._properties import PropertyBag
from maildepot._reading import SourceReader
from maildepot._sources import SOURCE_ERRORS
from maildepot._sources import Mailbox
from maildepot._spool import ArchiveSpool
from maildepot._text import TEXT_ERRORS
from maildepot._text import decode_header_value

__all__ = [
    "BASIS_RECEIVED",
    "BASIS_SENT",
    "BASIS_STORE",
    "DEFAULT_ADDRESS_SAMPLE",
    "DEFAULT_FOLDER_SAMPLE",
    "SKIPPED_FOLDERS",
    "AddressGuess",
    "AddressTally",
    "guess_addresses",
    "is_bulk_mail",
    "is_inbox_folder",
    "is_sent_folder",
    "merge_alias_accounts",
    "name_accounts_by_address",
    "recipient_addresses",
    "sender_address",
    "tally_addresses",
    "write_account_map",
]

logger = logging.getLogger(__name__)

# How many messages per PST file or account, and per folder, are read to guess
# an address.
DEFAULT_ADDRESS_SAMPLE = 3000
DEFAULT_FOLDER_SAMPLE = 200

BASIS_SENT = "sent"
BASIS_RECEIVED = "received"
BASIS_STORE = "store"

# Folders whose mail says nothing about the owner: other people's mail that
# was thrown away, spam, and mail that was never sent.
SKIPPED_FOLDERS = frozenset({FOLDER_TRASH, FOLDER_JUNK, FOLDER_DRAFTS, FOLDER_OUTBOX})

# The kinds of evidence and their weight per message.
_KIND_SENT = "sent"
_KIND_WRITTEN = "written"
_KIND_WRITTEN_PST = "written-pst"
_KIND_RECEIVED_BY = "received-by"
_KIND_ENVELOPE = "envelope"
_KIND_ENVELOPE_EARLIER = "envelope-earlier"
_KIND_TO_ONLY = "to-only"
_KIND_TO_FEW = "to-few"
_WEIGHTS: dict[str, float] = {
    _KIND_SENT: 4.0,
    _KIND_RECEIVED_BY: 4.0,
    _KIND_ENVELOPE: 3.0,
    _KIND_WRITTEN_PST: 2.0,
    _KIND_WRITTEN: 1.0,
    _KIND_ENVELOPE_EARLIER: 1.0,
    _KIND_TO_ONLY: 1.0,
    _KIND_TO_FEW: 0.5,
}
_SENDING_KINDS = frozenset({_KIND_SENT, _KIND_WRITTEN, _KIND_WRITTEN_PST})
# Evidence that an address belongs to the owner, and not only that mail was
# addressed to it; only such addresses become aliases.
_OWNER_KINDS = frozenset(
    {
        _KIND_SENT,
        _KIND_WRITTEN,
        _KIND_WRITTEN_PST,
        _KIND_RECEIVED_BY,
        _KIND_ENVELOPE,
        _KIND_ENVELOPE_EARLIER,
    }
)
# Mail to more recipients than this says nothing about who read it.
_MAX_TO_RECIPIENTS = 3
# An alias needs this many messages and this share of the winner's score.
_ALIAS_MIN_MESSAGES = 2
_ALIAS_MIN_SHARE = 0.03
_MAX_ALIASES = 5
# The store name wins when its own evidence reaches this share of the best.
_STORE_MIN_SHARE = 0.05

_DELIVERY_HEADERS = (
    "Delivered-To",
    "X-Original-To",
    "Envelope-To",
    "X-Envelope-To",
    "X-Delivered-To",
    "X-Rcpt-To",
    "X-Apparently-To",
)
_RECIPIENT_HEADERS = ("To", "Cc")
_LIST_HEADERS = (
    "List-Id",
    "List-Unsubscribe",
    "List-Post",
    "List-Help",
    "Mailing-List",
    "X-Mailing-List",
    "X-List",
    "Feedback-ID",
)
_BULK_PRECEDENCE = frozenset({"bulk", "list", "junk"})
_GMAIL_LABELS = "X-Gmail-Labels"
_GMAIL_SENT_LABEL = "sent"
_GMAIL_SKIPPED_LABELS = frozenset({"trash", "spam", "draft", "drafts"})
# Mailboxes of machines and robots, never of a person.
_ROBOT_LOCAL_PARTS = frozenset(
    {
        "mailer-daemon",
        "postmaster",
        "noreply",
        "no-reply",
        "no_reply",
        "donotreply",
        "do-not-reply",
        "do_not_reply",
        "undisclosed-recipients",
        "undisclosed-recipient",
    }
)
_ROBOT_PREFIXES = ("noreply", "no-reply", "bounce", "mailer-daemon")
_EXCHANGE_PREFIX = "ex:"
_EXCHANGE_TYPE = "EX"

_HEADER_PARSER = BytesHeaderParser(policy=policy.compat32)
_HEADER_END = re.compile(rb"\n\r?\n")
_RECEIVED_FOR = re.compile(
    r"\bfor\s+<?([^\s<>;\"'(),]+@[A-Za-z0-9][A-Za-z0-9.-]*)>?", re.IGNORECASE
)
_ADDRESS_SHAPE = re.compile(r"^[^\s@<>()\[\],;:\"]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


@dataclass(frozen=True)
class AddressGuess:
    """The address guessed for a mailbox.

    `basis` says what decided it: `"sent"` when the mailbox's own mail was sent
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
class _Evidence:
    """The evidence for the addresses of one account."""

    scores: dict[str, float] = field(default_factory=dict)
    kinds: dict[str, Counter[str]] = field(default_factory=dict)
    exchange: dict[str, str] = field(default_factory=dict)
    store_names: Counter[str] = field(default_factory=Counter)
    folders: Counter[tuple[str, ...]] = field(default_factory=Counter)
    messages: int = 0

    def add(self, address: str, kind: str) -> None:
        self.scores[address] = self.scores.get(address, 0.0) + _WEIGHTS[kind]
        self.kinds.setdefault(address, Counter())[kind] += 1


class AddressTally:
    """Collect address evidence per account and decide on each address.

    `add` reads one message. At most `sample` messages per account and
    `folder_sample` per folder are used; `wants` tells whether another
    message of a folder would still count.
    """

    def __init__(
        self,
        *,
        sample: int = DEFAULT_ADDRESS_SAMPLE,
        folder_sample: int = DEFAULT_FOLDER_SAMPLE,
    ) -> None:
        self.sample = sample
        self.folder_sample = folder_sample
        self._accounts: dict[str, _Evidence] = {}

    def wants(self, account: str, folder: Sequence[str] = ()) -> bool:
        """Return whether a message of `folder` of `account` would be counted."""
        evidence = self._accounts.get(account)
        if evidence is None:
            return True
        if evidence.messages >= self.sample:
            return False
        return evidence.folders[tuple(folder)] < self.folder_sample

    def is_full(self, account: str) -> bool:
        """Return whether `account` has its whole sample."""
        return self.count(account) >= self.sample

    def count(self, account: str) -> int:
        """Return how many messages of `account` were counted."""
        evidence = self._accounts.get(account)
        if evidence is None:
            return 0
        return evidence.messages

    def add_store_name(self, account: str, name: str | None) -> None:
        """Note the name Outlook shows for a data file of `account`."""
        address = _address_key(name or "")
        if address is not None:
            self._evidence(account).store_names[address] += 1

    def add(
        self,
        account: str,
        data: bytes,
        *,
        folder: Sequence[str] = (),
        role: str | None = None,
        message: MapiMessage | None = None,
    ) -> bool:
        """Count the evidence of one message of `account`.

        `data` is the email, or only its header block. `folder` and `role`
        place it as `SourceItem` does, and `message` is the Outlook item of a
        PST or OST message. Returns whether the message was counted: messages
        of skipped folders, and those past a sample, are not.
        """
        if not self.wants(account, folder):
            return False
        top = canonical_folder(folder, role=role)[:1]
        if top and top[0] in SKIPPED_FOLDERS:
            return False
        headers = _HEADER_PARSER.parsebytes(_header_bytes(data))
        labels = _gmail_labels(headers)
        if labels & _GMAIL_SKIPPED_LABELS:
            return False
        in_sent = top == (FOLDER_SENT,) or _GMAIL_SENT_LABEL in labels
        in_inbox = top == (FOLDER_INBOX,)
        evidence = self._evidence(account)
        if message is not None:
            _learn_exchange_addresses(message, evidence.exchange)
        found = _message_evidence(headers, message, in_sent=in_sent, in_inbox=in_inbox)
        for address, kind in found.items():
            evidence.add(address, kind)
        evidence.messages += 1
        evidence.folders[tuple(folder)] += 1
        return True

    def guesses(self) -> dict[str, AddressGuess]:
        """Return the address of every account that has one."""
        decided: dict[str, AddressGuess] = {}
        for account, evidence in self._accounts.items():
            guess = _decide(evidence)
            if guess is not None:
                decided[account] = guess
        return decided

    def addresses(self) -> dict[str, str]:
        """Return each account's address."""
        found: dict[str, str] = {}
        for account, guess in self.guesses().items():
            found[account] = guess.address
        return found

    def bases(self) -> dict[str, str]:
        """Return what decided each account's address: a `BASIS_*` value."""
        found: dict[str, str] = {}
        for account, guess in self.guesses().items():
            found[account] = guess.basis
        return found

    def _evidence(self, account: str) -> _Evidence:
        evidence = self._accounts.get(account)
        if evidence is None:
            evidence = _Evidence()
            self._accounts[account] = evidence
        return evidence


def sender_address(data: bytes, *, quoted: bool = False) -> str | None:
    """Return the lowercase `From` address of a message, or `None` if it has none.

    Only the headers are read. `quoted` tells whether the message comes from an
    mbox file; the mboxrd quoting of body lines does not change the headers.
    """
    headers = _HEADER_PARSER.parsebytes(_header_bytes(data))
    return _from_address(headers)


def recipient_addresses(data: bytes, *, quoted: bool = False) -> list[str]:
    """Return the lowercase addresses a received message was delivered to.

    The envelope recipients that mail servers add (`Delivered-To`,
    `X-Original-To`, `Envelope-To` and similar, and the `for <...>` of
    `Received` lines, newest first) are used when there are any, and `To` and
    `Cc` otherwise, except for mailing lists and bulk mail. Each address is
    listed once. Only the headers are read, so `quoted` (as in
    `sender_address`) changes nothing.
    """
    headers = _HEADER_PARSER.parsebytes(_header_bytes(data))
    found = _envelope_addresses(headers)
    if not found and not is_bulk_mail(headers):
        found = _header_addresses(headers, _RECIPIENT_HEADERS)
    return found


def is_bulk_mail(headers: Message) -> bool:
    """Return whether a message came from a mailing list or a bulk sender."""
    for name in _LIST_HEADERS:
        if name in headers:
            return True
    precedence = str(headers.get("Precedence", "")).strip().lower()
    if precedence in _BULK_PRECEDENCE:
        return True
    submitted = str(headers.get("Auto-Submitted", "no")).strip().lower()
    return submitted not in ("", "no")


def is_sent_folder(folder: Sequence[str], *, role: str | None = None) -> bool:
    """Return whether `folder` is the sent mail folder or one of its subfolders."""
    return canonical_folder(folder, role=role)[:1] == (FOLDER_SENT,)


def is_inbox_folder(folder: Sequence[str], *, role: str | None = None) -> bool:
    """Return whether `folder` is the inbox or one of its subfolders."""
    return canonical_folder(folder, role=role)[:1] == (FOLDER_INBOX,)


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


def write_account_map(path: str | os.PathLike[str], sources: Sequence[Mailbox]) -> int:
    """Write a JSON account map of every source's location to its account.

    Each source is listed by its exact location, so the file can be edited
    and passed to `AccountMap`. Returns the number of sources written.
    """
    patterns: dict[str, str] = {}
    for source in sources:
        patterns[glob.escape(source.location)] = source.account
    with atomic_path(Path(path)) as temporary:
        temporary.write_text(
            json.dumps(patterns, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return len(patterns)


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


def _message_evidence(
    headers: Message, message: MapiMessage | None, *, in_sent: bool, in_inbox: bool
) -> dict[str, str]:
    """Return the addresses one message names, each with its strongest kind."""
    found: dict[str, str] = {}
    received_by: list[str] = []
    if message is not None:
        received_by = _received_by(message.properties)
    envelope = _envelope_addresses(headers)
    has_received_lines = "Received" in headers
    if message is not None and message.properties.has(PR_TRANSPORT_MESSAGE_HEADERS):
        has_received_lines = True
    was_delivered = has_received_lines or bool(envelope) or bool(received_by)
    own_kind: str | None = None
    if in_sent and not envelope and not received_by:
        own_kind = _KIND_SENT
    elif not was_delivered and not in_inbox:
        # Mail that never passed a mail server was written here; the inbox
        # holds received mail even when its server headers were lost.
        own_kind = _KIND_WRITTEN if message is None else _KIND_WRITTEN_PST
    if own_kind is not None:
        for address in _sender_keys(headers, message):
            _note(found, address, own_kind)
        return found
    for address in received_by:
        _note(found, address, _KIND_RECEIVED_BY)
    is_bulk = is_bulk_mail(headers)
    for position, address in enumerate(envelope):
        if position == 0:
            _note(found, address, _KIND_ENVELOPE)
        elif not is_bulk:
            # Earlier hops name the addresses that forwarded here: aliases.
            _note(found, address, _KIND_ENVELOPE_EARLIER)
    if not found and not is_bulk:
        _note_recipients(found, headers)
    return found


def _note_recipients(found: dict[str, str], headers: Message) -> None:
    """Note the people a message was sent to, unless they are many."""
    sender = _from_address(headers)
    personal: list[str] = []
    for address in _header_addresses(headers, _RECIPIENT_HEADERS):
        if address != sender:
            personal.append(address)
    if len(personal) > _MAX_TO_RECIPIENTS:
        return
    kind = _KIND_TO_ONLY if len(personal) == 1 else _KIND_TO_FEW
    for address in personal:
        _note(found, address, kind)


def _note(found: dict[str, str], address: str, kind: str) -> None:
    """Keep the strongest kind of evidence per address of one message."""
    current = found.get(address)
    if current is None or _WEIGHTS[kind] > _WEIGHTS[current]:
        found[address] = kind


def _decide(evidence: _Evidence) -> AddressGuess | None:
    """Return the address the evidence of one account points to."""
    scores: dict[str, float] = {}
    kinds: dict[str, Counter[str]] = {}
    for key, score in evidence.scores.items():
        address = _resolve(key, evidence.exchange)
        if address is None:
            continue
        scores[address] = scores.get(address, 0.0) + score
        kinds.setdefault(address, Counter()).update(evidence.kinds[key])
    store = None
    if evidence.store_names:
        store = evidence.store_names.most_common(1)[0][0]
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
            total += _WEIGHTS[kind] * count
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
    if not key.startswith(_EXCHANGE_PREFIX):
        return key
    return exchange.get(key[len(_EXCHANGE_PREFIX) :])


def _received_by(properties: PropertyBag) -> list[str]:
    """Return the mailboxes Outlook delivered a PST message to."""
    found: list[str] = []
    for smtp_prop, address_prop, type_prop in (
        (
            PR_RECEIVED_BY_SMTP_ADDRESS,
            PR_RECEIVED_BY_EMAIL_ADDRESS,
            PR_RECEIVED_BY_ADDRTYPE,
        ),
        (
            PR_RCVD_REPRESENTING_SMTP_ADDRESS,
            PR_RCVD_REPRESENTING_EMAIL_ADDRESS,
            PR_RCVD_REPRESENTING_ADDRTYPE,
        ),
    ):
        key = _mapi_key(properties, smtp_prop, address_prop, type_prop)
        if key is not None and key not in found:
            found.append(key)
    return found


def _sender_keys(headers: Message, message: MapiMessage | None) -> list[str]:
    """Return the sender of a message, from its `From` or its PST properties."""
    address = _from_address(headers)
    if address is not None:
        return [address]
    if message is None:
        return []
    found: list[str] = []
    for smtp_prop, address_prop, type_prop in (
        (
            PR_SENT_REPRESENTING_SMTP_ADDRESS,
            PR_SENT_REPRESENTING_EMAIL_ADDRESS,
            PR_SENT_REPRESENTING_ADDRTYPE,
        ),
        (PR_SENDER_SMTP_ADDRESS, PR_SENDER_EMAIL_ADDRESS, PR_SENDER_ADDRTYPE),
    ):
        key = _mapi_key(message.properties, smtp_prop, address_prop, type_prop)
        if key is not None:
            found.append(key)
            break
    return found


def _mapi_key(
    properties: PropertyBag, smtp_prop: int, address_prop: int, type_prop: int
) -> str | None:
    """Return an internet address, or an Exchange address as an `ex:` key."""
    smtp = _address_key(properties.text(smtp_prop) or "")
    if smtp is not None:
        return smtp
    value = (properties.text(address_prop) or "").strip()
    if not value:
        return None
    if (properties.text(type_prop) or "").upper() == _EXCHANGE_TYPE:
        return _EXCHANGE_PREFIX + value.lower()
    return _address_key(value)


def _learn_exchange_addresses(message: MapiMessage, exchange: dict[str, str]) -> None:
    """Note which internet address each Exchange address of a message has."""
    bags = [message.properties, *message.recipients]
    pairs = (
        (PR_SENDER_EMAIL_ADDRESS, PR_SENDER_SMTP_ADDRESS, PR_SENDER_ADDRTYPE),
        (
            PR_SENT_REPRESENTING_EMAIL_ADDRESS,
            PR_SENT_REPRESENTING_SMTP_ADDRESS,
            PR_SENT_REPRESENTING_ADDRTYPE,
        ),
        (
            PR_RECEIVED_BY_EMAIL_ADDRESS,
            PR_RECEIVED_BY_SMTP_ADDRESS,
            PR_RECEIVED_BY_ADDRTYPE,
        ),
        (
            PR_RCVD_REPRESENTING_EMAIL_ADDRESS,
            PR_RCVD_REPRESENTING_SMTP_ADDRESS,
            PR_RCVD_REPRESENTING_ADDRTYPE,
        ),
        (PR_EMAIL_ADDRESS, PR_SMTP_ADDRESS, PR_ADDRTYPE),
    )
    for bag in bags:
        for address_prop, smtp_prop, type_prop in pairs:
            if (bag.text(type_prop) or "").upper() != _EXCHANGE_TYPE:
                continue
            value = (bag.text(address_prop) or "").strip().lower()
            smtp = _address_key(bag.text(smtp_prop) or "")
            if value and smtp is not None:
                exchange[value] = smtp


def _envelope_addresses(headers: Message) -> list[str]:
    """Return the envelope recipients of a message, the final mailbox first.

    Servers add their headers on top, so the first `Delivered-To` and the first
    `Received ... for <...>` name the mailbox the message was delivered to;
    later ones name the addresses it was forwarded from.
    """
    found: list[str] = []
    for name in _DELIVERY_HEADERS:
        for value in headers.get_all(name) or []:
            for _display, raw in getaddresses([str(value)]):
                _append_address(found, raw)
    for value in headers.get_all("Received") or []:
        text = " ".join(str(value).split())
        for match in _RECEIVED_FOR.finditer(text):
            _append_address(found, match.group(1))
    return found


def _from_address(headers: Message) -> str | None:
    for _display, raw in getaddresses([str(headers.get("From", ""))]):
        address = _address_key(raw)
        if address is not None:
            return address
    return None


def _header_addresses(headers: Message, names: Sequence[str]) -> list[str]:
    found: list[str] = []
    for name in names:
        values = headers.get_all(name) or []
        for _display, raw in getaddresses([str(value) for value in values]):
            _append_address(found, raw)
    return found


def _append_address(found: list[str], raw: str) -> None:
    address = _address_key(raw)
    if address is not None and address not in found:
        found.append(address)


def _address_key(raw: str) -> str | None:
    """Return an address in lowercase, without a `+tag`, or `None` if it is none.

    Addresses of robots, such as `noreply@` or `mailer-daemon@`, are not anyone's
    mailbox and give `None` too.
    """
    address = raw.strip().strip("<>").strip().rstrip(".").lower()
    if not _ADDRESS_SHAPE.match(address):
        return None
    local, _at, domain = address.rpartition("@")
    local = local.split("+", 1)[0]
    if not local or local in _ROBOT_LOCAL_PARTS:
        return None
    if local.startswith(_ROBOT_PREFIXES):
        return None
    return f"{local}@{domain}"


def _gmail_labels(headers: Message) -> set[str]:
    value = headers.get(_GMAIL_LABELS)
    if value is None:
        return set()
    labels: set[str] = set()
    for label in decode_header_value(value).split(","):
        labels.add(label.strip().strip('"').lower())
    return labels


def _header_bytes(data: bytes) -> bytes:
    """Return the header block of a message, which is all an address needs.

    Parsing only the headers keeps large attachments out of the parser. mboxrd
    quoting changes only body lines, so it does not matter here.
    """
    end = _HEADER_END.search(data)
    if end is None:
        return data
    return data[: end.start() + 1]
