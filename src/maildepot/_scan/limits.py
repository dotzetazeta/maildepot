"""How much is read from one archive."""

from __future__ import annotations

from crawler.archives import ExtractionLimits

__all__ = ["ARCHIVE_LIMITS"]

# A Gmail export has mail files of 50 GB, and the backup of a phone any number of
# files, so neither is limited. What stops a file made to fill the disk is that it
# must not unpack to more than 200 times its size.
ARCHIVE_LIMITS = ExtractionLimits(max_total_bytes=None, max_members=None)
