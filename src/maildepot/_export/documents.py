"""Lay out an email as plain text or Markdown."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from maildepot._export.render import MessageBody
from maildepot._messages.text import AttachmentInfo
from maildepot._search.message import FoundMessage

if TYPE_CHECKING:
    pass

__all__ = [
    "attachment_line",
    "header_lines",
    "markdown_document",
    "not_shown",
    "text_document",
]


def not_shown(
    attachments: Sequence[AttachmentInfo], body: MessageBody
) -> list[AttachmentInfo]:
    """Return the attachments that the body does not show as images."""
    kept: list[AttachmentInfo] = []
    for attachment in attachments:
        if not body.is_shown(attachment):
            kept.append(attachment)
    return kept


def header_lines(found: FoundMessage) -> list[tuple[str, str]]:
    date = ""
    if found.date is not None:
        date = found.date.strftime("%Y-%m-%d %H:%M %z")
    return [
        ("From", found.sender),
        ("To", found.recipients),
        ("Date", date),
        ("Subject", found.subject),
        ("Folder", f"{found.account}/{'/'.join(found.folder)}"),
    ]


def attachment_line(attachment: AttachmentInfo) -> str:
    name = attachment.filename or "(unnamed)"
    return f"{name} ({_size(len(attachment.data))}, {attachment.content_type})"


def text_document(
    found: FoundMessage, text: str, attachments: Sequence[AttachmentInfo]
) -> str:
    lines: list[str] = []
    for name, value in header_lines(found):
        lines.append(f"{name}: {value}")
    if attachments:
        lines.append("Attachments:")
        for attachment in attachments:
            lines.append(f"  - {attachment_line(attachment)}")
    lines.append("")
    lines.append(text.rstrip("\n"))
    return "\n".join(lines) + "\n"


def markdown_document(
    found: FoundMessage, text: str, attachments: Sequence[AttachmentInfo]
) -> str:
    title = found.subject.strip() or "(no subject)"
    lines = [f"# {_escape_markdown(title)}", ""]
    lines.append("| | |")
    lines.append("|---|---|")
    for name, value in header_lines(found):
        lines.append(f"| **{name}** | {_table_cell(value)} |")
    if attachments:
        lines.extend(["", "**Attachments**", ""])
        for attachment in attachments:
            lines.append(f"- {_escape_markdown(attachment_line(attachment))}")
    lines.extend(["", "---", "", text.rstrip("\n")])
    return "\n".join(lines) + "\n"


def _table_cell(text: str) -> str:
    return _escape_markdown(text).replace("|", "\\|")


def _escape_markdown(text: str) -> str:
    escaped = text
    for character in ("\\", "*", "_", "`", "[", "]", "<", ">", "#"):
        escaped = escaped.replace(character, "\\" + character)
    return escaped


def _size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} B"
