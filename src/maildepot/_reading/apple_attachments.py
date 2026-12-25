"""Find the attachments that Apple Mail keeps in files beside an email.

An email in `Data/Messages/123.partial.emlx` has its second part, a file called
`report.pdf`, in `Data/Attachments/123/2/report.pdf`. Older versions of Apple Mail
keep the part as it was sent, in `Data/Messages/123.2.emlxpart`.
"""

from __future__ import annotations

import logging
import unicodedata
from pathlib import Path

from maildepot._messages.apple_parts import StoredPart
from maildepot._scan.directories import APPLE_ATTACHMENTS_NAME

__all__ = ["AppleAttachments"]

logger = logging.getLogger(__name__)


class AppleAttachments:
    """The files beside the email in `message`."""

    def __init__(self, message: Path) -> None:
        self._messages = message.parent
        self._id = message.name.partition(".")[0]

    def find(self, number: str, name: str | None) -> StoredPart | None:
        """Return the part with this number, or `None` if it is not there."""
        directory = self._messages.parent / APPLE_ATTACHMENTS_NAME / self._id / number
        try:
            path = _file_in(directory, name)
            if path is not None:
                return StoredPart(path.read_bytes())
            path = self._messages / f"{self._id}.{number}.emlxpart"
            if path.is_file():
                return StoredPart(path.read_bytes(), is_encoded=True)
        except OSError as exc:
            logger.warning("%s: part %s: %s", self._messages, number, exc)
        return None


def _file_in(directory: Path, name: str | None) -> Path | None:
    """Return the only file in a directory, or the one called `name`.

    Apple Mail makes up a name for a part that has none, in the language of the
    system, so the only file is right whatever it is called.
    """
    if not directory.is_dir():
        return None
    files: list[Path] = []
    for path in sorted(directory.iterdir()):
        if path.is_file() and not path.name.startswith("."):
            files.append(path)
    if len(files) == 1:
        return files[0]
    for path in files:
        if name is not None and _plain(path.name) == _plain(name):
            return path
    return None


def _plain(name: str) -> str:
    # macOS stores an accent as a character of its own.
    return unicodedata.normalize("NFC", name)
