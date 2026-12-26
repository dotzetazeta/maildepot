"""Recognize mail files that are copies of each other."""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Iterable
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from crawler.tools import HEAD_HASH_BYTES
from crawler.tools import ProgressMeter

from maildepot._common.progress import ByteCounter
from maildepot._common.values import full_path
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "mark_copies",
    "with_known_paths",
    "with_originals",
]

logger = logging.getLogger(__name__)

_HASH_CHUNK_BYTES = 1024 * 1024


def mark_copies(
    sources: Sequence[Mailbox], *, progress: ProgressMeter | None = None
) -> list[Mailbox]:
    """Return `sources` with `copy_of` set on files identical to an earlier one.

    Only files on disk are compared: first by size, then by a hash of their
    first and last 64 KiB, and only then by a hash of all their content. So a
    file is read in full only when another file has the same size, start and
    end. `progress`, counted in megabytes, is advanced as files are read.
    """
    by_size: dict[int, list[int]] = {}
    for index, source in enumerate(sources):
        if (
            source.member is None
            and source.size is not None
            and source.error is None
            and not source.is_directory
        ):
            by_size.setdefault(source.size, []).append(index)
    marked = list(sources)
    counter = ByteCounter(progress)
    for indexes in by_size.values():
        if len(indexes) < 2:
            continue
        for group in _same_ends(sources, indexes, counter):
            _mark_group(sources, group, marked, counter)
    return marked


def with_known_paths(
    sources: Sequence[Mailbox], known_paths: Iterable[str]
) -> list[Mailbox]:
    """Return `sources`, each with the path under which an earlier run knew it.

    A mail home or an index may know a file by a link, by a network drive or in other
    letters. Under its full path it would look new, and be read a second time.
    """
    paths = {source.path for source in sources}
    known = dict.fromkeys(known_paths)
    if paths <= known.keys():
        return list(sources)
    earlier: dict[str, str] = {}
    for path in known:
        full = full_path(path).as_posix()
        if path not in paths and full in paths and full not in known:
            earlier.setdefault(full, path)
    locations: dict[str, str] = {}
    renamed: list[Mailbox] = []
    for source in sources:
        same = replace(source, path=earlier.get(source.path, source.path))
        locations[source.location] = same.location
        renamed.append(same)
    kept: list[Mailbox] = []
    for source in renamed:
        if source.copy_of is not None:
            original = locations.get(source.copy_of, source.copy_of)
            source = replace(source, copy_of=original)
        kept.append(source)
    return kept


def with_originals(sources: Sequence[Mailbox]) -> list[Mailbox]:
    """Return `sources` with every copy pointing at a source that is among them.

    A caller may leave out files after `mark_copies`. When the file a copy
    points at is gone, the first copy left is read in its place, so that its
    mail is not lost.
    """
    present: set[str] = set()
    for source in sources:
        if source.copy_of is None and source.error is None:
            present.add(source.location)
    stand_ins: dict[str, str] = {}
    kept: list[Mailbox] = []
    for source in sources:
        original = source.copy_of
        if original is None or original in present:
            kept.append(source)
        elif original in stand_ins:
            kept.append(replace(source, copy_of=stand_ins[original]))
        else:
            stand_ins[original] = source.location
            kept.append(replace(source, copy_of=None))
    return kept


def _same_ends(
    sources: Sequence[Mailbox], indexes: list[int], counter: ByteCounter
) -> list[list[int]]:
    """Return the groups of two or more files with the same first and last bytes."""
    by_ends: dict[bytes, list[int]] = {}
    for index in indexes:
        path = sources[index].path
        try:
            digest = _ends_digest(path, counter)
        except OSError as exc:
            logger.warning("cannot read %s: %s", path, exc)
            continue
        by_ends.setdefault(digest, []).append(index)
    groups: list[list[int]] = []
    for group in by_ends.values():
        if len(group) >= 2:
            groups.append(group)
    return groups


def _mark_group(
    sources: Sequence[Mailbox],
    group: list[int],
    marked: list[Mailbox],
    counter: ByteCounter,
) -> None:
    first_by_hash: dict[bytes, str] = {}
    for index in group:
        source = sources[index]
        try:
            digest = _file_digest(source.path, counter)
        except OSError as exc:
            logger.warning("cannot read %s: %s", source.path, exc)
            continue
        original = first_by_hash.get(digest)
        if original is None:
            first_by_hash[digest] = source.location
        else:
            marked[index] = replace(source, copy_of=original)


def _ends_digest(path: str, counter: ByteCounter) -> bytes:
    digest = hashlib.blake2b(digest_size=16)
    with Path(path).open("rb") as handle:
        head = handle.read(HEAD_HASH_BYTES)
        digest.update(head)
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        tail_start = max(len(head), size - HEAD_HASH_BYTES)
        handle.seek(tail_start)
        tail = handle.read()
        digest.update(tail)
    counter.add(len(head) + len(tail))
    return digest.digest()


def _file_digest(path: str, counter: ByteCounter) -> bytes:
    digest = hashlib.blake2b()
    buffer = bytearray(_HASH_CHUNK_BYTES)
    view = memoryview(buffer)
    with Path(path).open("rb", buffering=0) as handle:
        while count := handle.readinto(buffer):
            digest.update(view[:count])
            counter.add(count)
    return digest.digest()
