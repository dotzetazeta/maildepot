"""Find the emails of some mail files that others do not hold."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from maildepot._common.progress import ByteCounter
from maildepot._common.progress import reading_meter
from maildepot._messages.duplicates import has_more_text
from maildepot._messages.duplicates import summarize
from maildepot._reading.reader import SourceItem
from maildepot._reading.reader import SourceReader
from maildepot._reading.settings import ReadingSettings
from maildepot._scan.copies import with_originals
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox
from maildepot._search.message import FoundMessage
from maildepot._search.message import describe_message

__all__ = ["find_missing"]

logger = logging.getLogger(__name__)


def find_missing(
    sources: Sequence[Mailbox],
    others: Sequence[Mailbox],
    settings: ReadingSettings,
    failed: dict[str, str],
) -> list[FoundMessage]:
    """Return the emails of `sources` that none of `others` holds, each once.

    An email counts as held when a copy with as much text is there. The emails
    come without `data`. Whatever cannot be read, down to a single item of
    `sources`, is added to `failed`, because it may be missing too.
    """
    search = _Search(settings, failed)
    search.remember(_to_read(others))
    return search.missing(_to_read(sources))


def _to_read(sources: Sequence[Mailbox]) -> list[Mailbox]:
    wanted: list[Mailbox] = []
    for source in with_originals(sources):
        if source.copy_of is None:
            wanted.append(source)
    return wanted


def _sizes(sources: Sequence[Mailbox]) -> list[int | None]:
    sizes: list[int | None] = []
    for source in sources:
        sizes.append(source.size)
    return sizes


class _Search:
    """The emails held so far, by fingerprint, with the length of their text."""

    def __init__(self, settings: ReadingSettings, failed: dict[str, str]) -> None:
        self.settings = settings
        self.failed = failed
        self._held: dict[bytes, int] = {}

    def remember(self, sources: Sequence[Mailbox]) -> None:
        """Read the mail files that should hold everything."""
        enabled = self.settings.progress
        with (
            self.settings.reader() as reader,
            reading_meter("Reading", _sizes(sources), enabled=enabled) as counter,
        ):
            reader.expect(sources)
            for source in sources:
                try:
                    self._remember_source(reader, source, counter)
                except SOURCE_ERRORS as exc:
                    self._fail(source, str(exc))
                reader.release(source)
                counter.end_part(source.size)

    def missing(self, sources: Sequence[Mailbox]) -> list[FoundMessage]:
        """Read the mail files whose mail should be held; return what is not."""
        found: list[FoundMessage] = []
        enabled = self.settings.progress
        with (
            self.settings.reader() as reader,
            reading_meter("Comparing", _sizes(sources), enabled=enabled) as counter,
        ):
            reader.expect(sources)
            for source in sources:
                try:
                    self._compare_source(reader, source, counter, found)
                except SOURCE_ERRORS as exc:
                    self._fail(source, str(exc))
                reader.release(source)
                counter.end_part(source.size)
        return found

    def _remember_source(
        self, reader: SourceReader, source: Mailbox, counter: ByteCounter
    ) -> None:
        checks = reader.iter_checks(
            source, _nothing_known, fallback_charset=self.settings.fallback_charset
        )
        for check in checks:
            counter.add(check.size_share)
            if check.error is not None:
                logger.warning("%s: %s", source.location, check.error)
            elif check.fingerprint is not None:
                self._hold(check.fingerprint, check.text_length)

    def _compare_source(
        self,
        reader: SourceReader,
        source: Mailbox,
        counter: ByteCounter,
        found: list[FoundMessage],
    ) -> None:
        errors: list[str] = []
        for item in reader.iter_items(source):
            counter.add(item.size_share)
            if item.error is not None:
                errors.append(item.error)
            elif item.is_mail and not self._is_held(item):
                found.append(self._describe(source, item))
        if errors:
            self._fail(source, f"{len(errors):,} items cannot be read: {errors[0]}")

    def _is_held(self, item: SourceItem) -> bool:
        """Return whether an email is held; hold it from now on."""
        summary = summarize(
            item.data,
            quoted=item.is_quoted,
            fallback_charset=self.settings.fallback_charset,
        )
        held = self._held.get(summary.fingerprint)
        self._hold(summary.fingerprint, summary.text_length)
        return held is not None and not has_more_text(summary.text_length, held)

    def _hold(self, fingerprint: bytes, text_length: int) -> None:
        self._held[fingerprint] = max(text_length, self._held.get(fingerprint, 0))

    def _describe(self, source: Mailbox, item: SourceItem) -> FoundMessage:
        found = describe_message(
            source,
            item,
            keep_folder_names=self.settings.keep_folder_names,
            gmail_labels=self.settings.gmail_labels,
            fallback_charset=self.settings.fallback_charset,
        )
        # It is read again when it is needed; there may be very many.
        found.data = b""
        found.from_line = None
        return found

    def _fail(self, source: Mailbox, reason: str) -> None:
        logger.warning("%s: %s", source.location, reason)
        self.failed[source.location] = reason


def _nothing_known(_fingerprint: bytes) -> bool:
    # So that every item is read in full, with the length of its text.
    return False
