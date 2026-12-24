"""Find the mailboxes inside zip and tar archives."""

from __future__ import annotations

import logging
import zipfile
import zlib

from crawler.archives import ExtractionLimits
from crawler.archives import is_archive_name
from crawler.archives import iter_archive_members

from maildepot._scan.directories import DirectoryGroups
from maildepot._scan.files import failed_source
from maildepot._scan.files import file_source
from maildepot._scan.kinds import HEAD_BYTES
from maildepot._scan.kinds import is_other_archive
from maildepot._scan.kinds import may_be_mail
from maildepot._scan.mailbox import MEMBER_SEPARATOR
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "archive_sources",
]

logger = logging.getLogger(__name__)

_LINK_REASON = "link or special file"


def archive_sources(
    path: str,
    limits: ExtractionLimits,
    directories: DirectoryGroups,
    not_opened: list[str],
) -> list[Mailbox]:
    """Return the mailboxes in an archive, and one failed source if parts fail."""
    sources: list[Mailbox] = []
    problems = _MemberProblems()
    try:
        for member, reader in iter_archive_members(path, limits=limits):
            if reader is None:
                problems.add(member.name, getattr(member, "reason", None))
                continue
            size = member.size or 0
            if directories.add(path, member.name, size):
                continue
            try:
                head = reader.read(HEAD_BYTES)
            except (OSError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
                problems.add(member.name, str(exc) or "damaged")
                continue
            if directories.add(path, member.name, size, head):
                continue
            source = file_source(path, member.name, head, member.size)
            if source is not None:
                sources.append(source)
            elif is_archive_name(member.name) or is_other_archive(member.name):
                not_opened.append(f"{path}{MEMBER_SEPARATOR}{member.name}")
    except SOURCE_ERRORS as exc:
        logger.warning("cannot read archive %s: %s", path, exc)
        sources.append(failed_source(path, f"the archive cannot be read: {exc}"))
        return sources
    reason = problems.text()
    if reason is not None:
        logger.warning("%s: %s", path, reason)
        if problems.may_be_mail:
            sources.append(failed_source(path, reason))
    return sources


class _MemberProblems:
    """The members of one archive that cannot be read, and why."""

    def __init__(self) -> None:
        self.may_be_mail = False
        self._names: list[str] = []
        self._reasons: set[str] = set()

    def add(self, name: str, reason: str | None) -> None:
        """Note a member; links have no content of their own and do not count."""
        if reason is None or reason == _LINK_REASON:
            return
        # Name a member that may be mail, if there is one.
        if may_be_mail(name) and not self.may_be_mail:
            self.may_be_mail = True
            self._names.insert(0, name)
        else:
            self._names.append(name)
        self._reasons.add(reason)

    def text(self) -> str | None:
        """Return what cannot be read in one line, or `None` if nothing."""
        if not self._names:
            return None
        count = len(self._names)
        noun = "file" if count == 1 else "files"
        reasons = "; ".join(sorted(self._reasons))
        return f"{count:,} {noun} cannot be read ({reasons}), such as {self._names[0]}"
