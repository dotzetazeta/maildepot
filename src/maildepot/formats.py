"""Read the mail formats themselves: Outlook files, mbox files and single emails."""

from __future__ import annotations

from maildepot._messages.duplicates import fingerprint
from maildepot._messages.mbox import MboxMessage
from maildepot._messages.mbox import iter_mbox
from maildepot._outlook.email import MapiAttachment
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.email import build_email
from maildepot._outlook.properties import PropertyBag
from maildepot._outlook.pst import PstEntry
from maildepot._outlook.pst import PstFile

__all__ = [
    "MapiAttachment",
    "MapiMessage",
    "MboxMessage",
    "PropertyBag",
    "PstEntry",
    "PstFile",
    "build_email",
    "fingerprint",
    "iter_mbox",
]
