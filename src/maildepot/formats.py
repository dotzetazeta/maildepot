"""Read the mail formats themselves: Outlook files, mbox files and single emails."""

from __future__ import annotations

from maildepot._dedup import fingerprint
from maildepot._mbox import MboxMessage
from maildepot._mbox import iter_mbox
from maildepot._mime import MapiAttachment
from maildepot._mime import MapiMessage
from maildepot._mime import build_email
from maildepot._properties import PropertyBag
from maildepot._pst import PstEntry
from maildepot._pst import PstFile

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
