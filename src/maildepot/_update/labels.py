"""Write what Gmail knows of an email as headers, the way a Takeout does."""

from __future__ import annotations

from collections.abc import Sequence
from email.header import Header

from maildepot._server.reading import OnlineEmail

__all__ = ["with_status_headers"]

_NAMES = {
    "\\inbox": "Inbox",
    "\\sent": "Sent",
    "\\draft": "Drafts",
    "\\drafts": "Drafts",
    "\\important": "Important",
    "\\starred": "Starred",
    "\\trash": "Trash",
    "\\spam": "Spam",
    "\\junk": "Spam",
    "\\muted": "Archived",
}
_READ = 0x0001
_STARRED = 0x0004


def with_status_headers(email: OnlineEmail, data: bytes) -> bytes:
    """Return an email with headers for its labels, and whether it was read.

    The email itself stays byte for byte as it was sent.
    """
    status = 0
    if not email.is_unread:
        status |= _READ
    if email.is_starred:
        status |= _STARRED
    lines = [f"X-Mozilla-Status: {status:04x}"]
    if email.labels is not None:
        lines.append(f"X-Gmail-Labels: {_labels_text(email.labels, email.is_unread)}")
    end = "\r\n" if b"\r\n" in data[:2000] else "\n"
    return "".join(f"{line}{end}" for line in lines).encode("ascii") + data


def _labels_text(labels: Sequence[str], is_unread: bool) -> str:
    names: list[str] = []
    for label in labels:
        name = _NAMES.get(label.lower(), label.lstrip("\\"))
        names.append(f'"{name}"' if "," in name else name)
    if "\\inbox" not in {label.lower() for label in labels}:
        names.append("Archived")
    names.append("Unread" if is_unread else "Opened")
    text = ",".join(names)
    if text.isascii():
        return text
    return Header(text, "utf-8", maxlinelen=10_000).encode()
