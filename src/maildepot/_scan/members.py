"""Go through the files in an archive: zip, tar.gz and gz, and .7z with py7zr."""

from __future__ import annotations

import importlib.util
from collections.abc import Collection
from collections.abc import Iterator

from crawler.archives import ArchiveMember
from crawler.archives import ExtractionLimits
from crawler.archives import LimitedReader
from crawler.archives import is_archive_name
from crawler.archives import iter_archive_members

from maildepot._scan.mailbox import MEMBER_SEPARATOR

__all__ = [
    "SEVEN_ZIP_EXTENSION",
    "can_open_archive",
    "has_seven_zip",
    "iter_members",
    "not_opened_text",
]

SEVEN_ZIP_EXTENSION = ".7z"


def has_seven_zip() -> bool:
    """Return whether py7zr is installed, which opens `.7z` files."""
    return importlib.util.find_spec("py7zr") is not None


def can_open_archive(name: str) -> bool:
    """Return whether a file is an archive of a kind that can be opened."""
    if name.lower().endswith(SEVEN_ZIP_EXTENSION):
        return has_seven_zip()
    return is_archive_name(name)


def not_opened_text(path: str) -> str:
    """Return why an archive was not looked into, and what to do."""
    is_member = MEMBER_SEPARATOR in path
    if path.lower().endswith(SEVEN_ZIP_EXTENSION) and not is_member:
        return (
            'not opened; pip install "maildepot[7z]" opens .7z files, or unpack it to'
            " look inside"
        )
    return "not opened; unpack it to look inside"


def iter_members(
    archive: str, *, limits: ExtractionLimits, only: Collection[str] | None = None
) -> Iterator[tuple[ArchiveMember, LimitedReader | None]]:
    """Yield each file of an archive with a stream of its bytes, in stored order.

    A member that cannot be read comes without a stream, and its `reason` says why.
    A stream is valid until the next member is asked for. With `only`, a `.7z` file
    is unpacked no further than these members need; other formats ignore it.
    """
    if not archive.lower().endswith(SEVEN_ZIP_EXTENSION):
        yield from iter_archive_members(archive, limits=limits)
        return
    # py7zr takes a while to import, and only `.7z` files need it.
    from maildepot._scan.seven_zip import iter_seven_zip

    yield from iter_seven_zip(archive, limits=limits, only=only)
