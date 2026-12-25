"""How mail files are read: what the public objects hand to every call."""

from __future__ import annotations

from dataclasses import dataclass

from crawler.archives import DEFAULT_EXTRACTION_LIMITS
from crawler.archives import ExtractionLimits

from maildepot._common.values import check_encoding
from maildepot._exceptions import ConfigError
from maildepot._reading.reader import SourceReader

__all__ = ["ReadingSettings"]


@dataclass(frozen=True)
class ReadingSettings:
    """The options that the three objects share (see `MailData`)."""

    keep_folder_names: bool = False
    gmail_labels: bool = True
    fallback_charset: str | None = None
    workers: int = 1
    progress: bool = False
    limits: ExtractionLimits = DEFAULT_EXTRACTION_LIMITS

    def __post_init__(self) -> None:
        """Check the values; raises `ConfigError` for one that is not valid."""
        if self.fallback_charset is not None:
            check_encoding(self.fallback_charset)
        if self.workers < 1:
            raise ConfigError("workers must be 1 or more")

    def reader(self, *, workers: int | None = None) -> SourceReader:
        """Return a reader with these settings, or another number of workers."""
        return SourceReader(
            limits=self.limits,
            workers=workers or self.workers,
            fallback_charset=self.fallback_charset,
        )
