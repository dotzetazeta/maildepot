"""Search the messages of any mailbox source by sender, text, date and size.

`find_messages` reads every source (PST, OST, mbox, `.eml`, maildir, also
inside archives, or a merged tree) and yields the messages that pass a
`MessageFilter`. Text is matched without regard to case, and Turkish `İ`,
`I`, `ı` and `i` all match each other.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from collections.abc import Sequence
from pathlib import Path

from crawler.archives import DEFAULT_EXTRACTION_LIMITS
from crawler.archives import ExtractionLimits

from maildepot._common.progress import ByteCounter
from maildepot._messages.duplicates import has_more_text
from maildepot._messages.duplicates import summarize
from maildepot._reading.reader import SourceReader
from maildepot._scan.copies import with_originals
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox
from maildepot._search.filters import Matcher
from maildepot._search.filters import MessageFilter
from maildepot._search.message import FoundMessage

__all__ = [
    "find_messages",
]

logger = logging.getLogger(__name__)


def find_messages(
    sources: Sequence[Mailbox],
    message_filter: MessageFilter | None = None,
    *,
    unique: bool = True,
    keep_folder_names: bool = False,
    gmail_labels: bool = True,
    limits: ExtractionLimits | None = None,
    temporary_dir: Path | None = None,
    fallback_charset: str | None = None,
    workers: int = 1,
    failed: dict[str, str] | None = None,
    counter: ByteCounter | None = None,
) -> Iterator[FoundMessage]:
    """Yield the messages of `sources` that match `message_filter`.

    Sources with `copy_of` set are not read again. With `unique`, a message
    found again (in another backup, by the same fingerprint a merge uses) is
    yielded only once, unless the other copy has more text. Folders are named
    as a merge names them, unless `keep_folder_names`; with `gmail_labels`, a
    message from a Gmail Takeout file is placed by its labels. Sources that
    cannot be read are skipped with a logged warning, and added to `failed`
    with the reason, by location. Large PST and OST files are read with
    `workers` processes. `counter` counts the bytes read.
    """
    active = message_filter if message_filter is not None else MessageFilter()
    matcher = Matcher(active, fallback_charset, keep_folder_names, gmail_labels)
    wanted = _wanted_sources(sources, matcher)
    seen: dict[bytes, int] = {}
    active_limits = limits if limits is not None else DEFAULT_EXTRACTION_LIMITS
    bytes_read = counter if counter is not None else ByteCounter(None)
    with SourceReader(
        limits=active_limits,
        temporary_dir=temporary_dir,
        workers=workers,
        fallback_charset=fallback_charset,
    ) as reader:
        reader.expect(wanted)
        for source in wanted:
            try:
                for found in _matching(reader, source, matcher, bytes_read):
                    if unique and _was_seen(found, seen, fallback_charset):
                        continue
                    yield found
            except SOURCE_ERRORS as exc:
                logger.warning("%s: %s", source.location, exc)
                if failed is not None:
                    failed[source.location] = str(exc)
            reader.release(source)
            bytes_read.end_part(source.size)


def _wanted_sources(sources: Sequence[Mailbox], matcher: Matcher) -> list[Mailbox]:
    wanted: list[Mailbox] = []
    for source in with_originals(sources):
        if source.copy_of is not None:
            continue
        # Nobody knows whose mail is in an archive that cannot be read.
        if source.error is not None or matcher.matches_account(source.account):
            wanted.append(source)
    return wanted


def _matching(
    reader: SourceReader, source: Mailbox, matcher: Matcher, counter: ByteCounter
) -> Iterator[FoundMessage]:
    """Yield the emails of one source that match."""
    for item in reader.iter_items(source):
        counter.add(item.size_share)
        if item.error is not None:
            logger.warning("%s: %s", source.location, item.error)
            continue
        if not item.is_mail:
            continue
        found = matcher.match(source, item)
        if found is not None:
            yield found


def _was_seen(
    found: FoundMessage, seen: dict[bytes, int], fallback_charset: str | None
) -> bool:
    """Return whether a copy with as much text was found before; remember this one."""
    summary = summarize(found.data, quoted=False, fallback_charset=fallback_charset)
    known = seen.get(summary.fingerprint)
    if known is not None and not has_more_text(summary.text_length, known):
        return True
    seen[summary.fingerprint] = summary.text_length
    return False
