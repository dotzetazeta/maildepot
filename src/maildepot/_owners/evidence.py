"""Collect what the emails of an account say about its owner."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from email.message import Message

from maildepot._messages.folder_names import FOLDER_DRAFTS
from maildepot._messages.folder_names import FOLDER_INBOX
from maildepot._messages.folder_names import FOLDER_JUNK
from maildepot._messages.folder_names import FOLDER_OUTBOX
from maildepot._messages.folder_names import FOLDER_SENT
from maildepot._messages.folder_names import FOLDER_TRASH
from maildepot._messages.folder_names import canonical_folder
from maildepot._messages.text import TEXT_ERRORS
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.properties import PR_TRANSPORT_MESSAGE_HEADERS
from maildepot._owners.addresses import HEADER_PARSER
from maildepot._owners.addresses import RECIPIENT_HEADERS
from maildepot._owners.addresses import address_key
from maildepot._owners.addresses import envelope_addresses
from maildepot._owners.addresses import from_address
from maildepot._owners.addresses import gmail_labels
from maildepot._owners.addresses import header_addresses
from maildepot._owners.addresses import header_bytes
from maildepot._owners.addresses import is_bulk_mail
from maildepot._owners.addresses import learn_exchange_addresses
from maildepot._owners.addresses import received_by
from maildepot._owners.addresses import sender_keys
from maildepot._owners.decision import KIND_ENVELOPE
from maildepot._owners.decision import KIND_ENVELOPE_EARLIER
from maildepot._owners.decision import KIND_RECEIVED_BY
from maildepot._owners.decision import KIND_SENT
from maildepot._owners.decision import KIND_TO_FEW
from maildepot._owners.decision import KIND_TO_ONLY
from maildepot._owners.decision import KIND_WRITTEN
from maildepot._owners.decision import KIND_WRITTEN_PST
from maildepot._owners.decision import WEIGHTS
from maildepot._owners.decision import AddressGuess
from maildepot._owners.decision import Evidence
from maildepot._owners.decision import decide
from maildepot._owners.decision import is_clear
from maildepot._reading.item import SourceItem

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_ADDRESS_SAMPLE",
    "DEFAULT_FOLDER_SAMPLE",
    "SKIPPED_FOLDERS",
    "AddressTally",
    "is_sent_folder",
]

# How many messages per PST file or account, and per folder, are read to guess
# an address.
DEFAULT_ADDRESS_SAMPLE = 3000
DEFAULT_FOLDER_SAMPLE = 200
# Folders whose mail says nothing about the owner: other people's mail that
# was thrown away, spam, and mail that was never sent.
SKIPPED_FOLDERS = frozenset({FOLDER_TRASH, FOLDER_JUNK, FOLDER_DRAFTS, FOLDER_OUTBOX})
# Mail to more recipients than this says nothing about who read it.
_MAX_TO_RECIPIENTS = 3
_GMAIL_SENT_LABEL = "sent"
_GMAIL_SKIPPED_LABELS = frozenset({"trash", "spam", "draft", "drafts"})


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
        self._accounts: dict[str, Evidence] = {}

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
        address = address_key(name or "")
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
        headers = HEADER_PARSER.parsebytes(header_bytes(data))
        labels = gmail_labels(headers)
        if labels & _GMAIL_SKIPPED_LABELS:
            return False
        in_sent = top == (FOLDER_SENT,) or _GMAIL_SENT_LABEL in labels
        in_inbox = top == (FOLDER_INBOX,)
        evidence = self._evidence(account)
        if message is not None:
            learn_exchange_addresses(message, evidence.exchange)
        found = _message_evidence(headers, message, in_sent=in_sent, in_inbox=in_inbox)
        for address, kind in found.items():
            evidence.add(address, kind)
        evidence.messages += 1
        evidence.folders[tuple(folder)] += 1
        return True

    def add_item(self, account: str, item: SourceItem) -> bool:
        """Count the evidence of an item, if it is an email that can be read."""
        if item.error is not None or not item.is_mail:
            return False
        try:
            return self.add(
                account,
                item.data,
                folder=item.folder,
                role=item.role,
                message=item.message,
            )
        except TEXT_ERRORS as exc:
            logger.debug("no address read from item %d: %s", item.number, exc)
            return False

    def is_clear(self, account: str, lead: float) -> bool:
        """Return whether more emails would hardly change the address.

        Its evidence must be `lead` times as strong as that of any other one.
        """
        evidence = self._accounts.get(account)
        return evidence is not None and is_clear(evidence, lead)

    def guesses(self) -> dict[str, AddressGuess]:
        """Return the address of every account that has one."""
        decided: dict[str, AddressGuess] = {}
        for account, evidence in self._accounts.items():
            guess = decide(evidence)
            if guess is not None:
                decided[account] = guess
        return decided

    def _evidence(self, account: str) -> Evidence:
        evidence = self._accounts.get(account)
        if evidence is None:
            evidence = Evidence()
            self._accounts[account] = evidence
        return evidence


def is_sent_folder(folder: Sequence[str], *, role: str | None = None) -> bool:
    """Return whether `folder` is the sent email folder or one of its subfolders."""
    return canonical_folder(folder, role=role)[:1] == (FOLDER_SENT,)


def _message_evidence(
    headers: Message, message: MapiMessage | None, *, in_sent: bool, in_inbox: bool
) -> dict[str, str]:
    """Return the addresses one message names, each with its strongest kind."""
    found: dict[str, str] = {}
    receivers: list[str] = []
    if message is not None:
        receivers = received_by(message.properties)
    envelope = envelope_addresses(headers)
    has_received_lines = "Received" in headers
    if message is not None and message.properties.has(PR_TRANSPORT_MESSAGE_HEADERS):
        has_received_lines = True
    was_delivered = has_received_lines or bool(envelope) or bool(receivers)
    own_kind: str | None = None
    if in_sent and not envelope and not receivers:
        own_kind = KIND_SENT
    elif not was_delivered and not in_inbox:
        # Mail that never passed a mail server was written here; the inbox
        # holds received mail even when its server headers were lost.
        own_kind = KIND_WRITTEN if message is None else KIND_WRITTEN_PST
    if own_kind is not None:
        for address in sender_keys(headers, message):
            _note(found, address, own_kind)
        return found
    for address in receivers:
        _note(found, address, KIND_RECEIVED_BY)
    is_bulk = is_bulk_mail(headers)
    for position, address in enumerate(envelope):
        if position == 0:
            _note(found, address, KIND_ENVELOPE)
        elif not is_bulk:
            # Earlier hops name the addresses that forwarded here: aliases.
            _note(found, address, KIND_ENVELOPE_EARLIER)
    if not found and not is_bulk:
        _note_recipients(found, headers)
    return found


def _note_recipients(found: dict[str, str], headers: Message) -> None:
    """Note the people a message was sent to, unless they are many."""
    sender = from_address(headers)
    personal: list[str] = []
    for address in header_addresses(headers, RECIPIENT_HEADERS):
        if address != sender:
            personal.append(address)
    if len(personal) > _MAX_TO_RECIPIENTS:
        return
    kind = KIND_TO_ONLY if len(personal) == 1 else KIND_TO_FEW
    for address in personal:
        _note(found, address, kind)


def _note(found: dict[str, str], address: str, kind: str) -> None:
    """Keep the strongest kind of evidence per address of one message."""
    current = found.get(address)
    if current is None or WEIGHTS[kind] > WEIGHTS[current]:
        found[address] = kind
