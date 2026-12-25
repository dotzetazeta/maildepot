"""The exceptions of maildepot.

Every error the package raises on purpose is a `MaildepotError`. Errors that
also fit a built-in category derive from it as well, so that existing
`except FileExistsError` or `except ValueError` blocks keep working.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = [
    "ConfigError",
    "DestinationError",
    "ExportError",
    "IncompleteError",
    "MaildepotError",
    "MissingPackageError",
    "SearchIndexError",
    "ServerError",
    "UploadError",
]

_SHOWN_FAILURES = 5


class MaildepotError(Exception):
    """The base class of every maildepot error."""


class ConfigError(MaildepotError, ValueError):
    """A configuration, account map or folder name file is not valid."""


class DestinationError(MaildepotError, FileExistsError):
    """A merge destination is not empty and not a mail home, or differs."""


class ExportError(MaildepotError, ValueError):
    """An export cannot be done, such as a PDF without a usable font."""


class MissingPackageError(MaildepotError, ImportError):
    """An optional package is not installed; the message says how to add it."""


class SearchIndexError(MaildepotError):
    """A search index file is missing, damaged or from another program."""


class ServerError(MaildepotError):
    """A mail server refused a login or a request, or the connection broke."""


class UploadError(ServerError):
    """The IMAP server refused a login, a folder or a message."""


class IncompleteError(MaildepotError):
    """Everything was done except for the mail files named here.

    `failed` maps each mail file, archive or directory that could not be read to the
    reason, and `done` is what the call would have returned: a report, or a
    list of what was found or written. For a search that yields emails one by
    one, it is the number of emails it yielded.
    """

    def __init__(self, done: Any, failed: Mapping[str, str]) -> None:
        self.done = done
        self.failed = dict(failed)
        super().__init__(done, failed)

    def __str__(self) -> str:
        """Name the first few of them with the reason."""
        count = len(self.failed)
        noun = "mail file" if count == 1 else "mail files"
        lines = [f"{count:,} {noun} could not be read; the rest is done"]
        for path, reason in list(self.failed.items())[:_SHOWN_FAILURES]:
            lines.append(f"  {path}: {reason}")
        if count > _SHOWN_FAILURES:
            lines.append(f"  and {count - _SHOWN_FAILURES:,} more, in `failed`")
        return "\n".join(lines)
