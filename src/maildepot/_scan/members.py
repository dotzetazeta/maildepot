"""Which archives are looked into, and what to do about the others."""

from __future__ import annotations

from maildepot._scan.mailbox import MEMBER_SEPARATOR

__all__ = ["SEVEN_ZIP_EXTENSION", "not_opened_text"]

# folder-crawler reads these files with py7zr, which the extra `7z` installs.
SEVEN_ZIP_EXTENSION = ".7z"


def not_opened_text(path: str) -> str:
    """Return why an archive was not looked into, and what to do."""
    is_member = MEMBER_SEPARATOR in path
    if path.lower().endswith(SEVEN_ZIP_EXTENSION) and not is_member:
        return (
            'not opened; pip install "maildepot[7z]" opens .7z files, or unpack it to'
            " look inside"
        )
    return "not opened; unpack it to look inside"
