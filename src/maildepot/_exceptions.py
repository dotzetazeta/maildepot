"""The exceptions of maildepot.

Every error the package raises on purpose is a `MaildepotError`. Errors that
also fit a built-in category derive from it as well, so that existing
`except FileExistsError` or `except ValueError` blocks keep working.
"""

from __future__ import annotations

__all__ = [
    "ConfigError",
    "DestinationError",
    "ExportError",
    "MaildepotError",
    "SearchIndexError",
    "UploadError",
]


class MaildepotError(Exception):
    """The base class of every maildepot error."""


class ConfigError(MaildepotError, ValueError):
    """A configuration, account map or folder name file is not valid."""


class DestinationError(MaildepotError, FileExistsError):
    """A merge destination is not empty and not a maildepot tree, or differs."""


class ExportError(MaildepotError, ValueError):
    """An export cannot be done, such as a PDF without a usable font."""


class SearchIndexError(MaildepotError):
    """A search index file is missing, damaged or from another program."""


class UploadError(MaildepotError):
    """The IMAP server refused a login, a folder or a message."""
