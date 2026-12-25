"""Read a mail home, and see which emails it really holds.

What the state remembers is not enough before a deletion: a file may be damaged, or a
mail program may have deleted an email since. So the mail files themselves are read.
"""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from maildepot._common.progress import reading_meter
from maildepot._free_space.report import HomeFile
from maildepot._merge.places import home_state
from maildepot._merge.state import FileRecord
from maildepot._messages.duplicates import normalized_message_id
from maildepot._messages.duplicates import summarize
from maildepot._messages.headers import is_deleted
from maildepot._messages.headers import parse_headers
from maildepot._reading.reader import SourceItem
from maildepot._reading.settings import ReadingSettings
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.tree import mail_files
from maildepot._search.message import FoundMessage
from maildepot._search.message import describe_message

__all__ = ["HomeCopy", "read_copies"]


@dataclass(frozen=True)
class HomeCopy:
    """One email in a mail file of the mail home."""

    digest: bytes
    text_length: int
    file: HomeFile
    message: FoundMessage


def read_copies(
    home: Path,
    digests: Collection[bytes],
    settings: ReadingSettings,
    use: Callable[[HomeCopy], None],
    *,
    message_ids: Collection[str] = (),
    label: str = "Reading",
) -> dict[Path, str]:
    """Give every copy of the emails `digests` in a mail home to `use`.

    Only accounts that hold one of them are read. `message_ids` are the Message-IDs of
    these emails: another email that has one is passed by, which is much faster.

    A copy counts only when the whole file could be read and is as the last merge left
    it, which is known at its end: the files where that is not so are returned, with
    the reason. Raises
    `DestinationError` if there is no mail home.
    """
    with home_state(home) as state:
        accounts = state.accounts_with(digests)
        records = {record.path: record for record in state.files()}
    wanted_ids = {normalized_message_id(name) for name in message_ids}
    sources: list[Mailbox] = []
    for source in mail_files(home):
        if source.account.lower() in accounts:
            sources.append(source)
    problems: dict[Path, str] = {}
    sizes = [source.size for source in sources]
    with (
        settings.reader() as reader,
        reading_meter(label, sizes, enabled=settings.progress) as counter,
    ):
        for source in sources:
            path = Path(source.path)
            record = records.get(path.relative_to(home).as_posix())
            try:
                file = _checked_file(path, record)
                count = 0
                for item in reader.iter_items(source):
                    count += 1
                    counter.add(item.size_share)
                    if _is_another(item, wanted_ids):
                        continue
                    copy = _copy_of(source, item, file, digests, settings)
                    if copy is not None:
                        use(copy)
                _check_end(file, record, count)
            except SOURCE_ERRORS as exc:
                problems[path] = str(exc)
            counter.end_part(source.size)
    return problems


def _checked_file(path: Path, record: FileRecord | None) -> HomeFile:
    status = path.stat()
    if record is None or record.size != status.st_size:
        raise ValueError(
            "changed since the last merge; run update with --accept-changes first"
        )
    return HomeFile(path, status.st_size, status.st_mtime_ns)


def _check_end(file: HomeFile, record: FileRecord | None, count: int) -> None:
    if record is None or count != record.messages:
        raise ValueError(f"has {count:,} emails, not as many as the last merge wrote")
    if not file.is_unchanged:
        raise ValueError("changed while it was read")


def _is_another(item: SourceItem, wanted_ids: Collection[str]) -> bool:
    """Return whether the Message-ID alone shows that an email is not looked for."""
    if item.error is not None or not wanted_ids:
        return False
    header = parse_headers(item.data).get("Message-ID", "")
    message_id = normalized_message_id(str(header))
    return bool(message_id) and message_id not in wanted_ids


def _copy_of(
    source: Mailbox,
    item: SourceItem,
    file: HomeFile,
    digests: Collection[bytes],
    settings: ReadingSettings,
) -> HomeCopy | None:
    """Return an email of a mail file if it is one of those looked for, and whole."""
    if item.error is not None:
        raise ValueError(f"email {item.number} cannot be read: {item.error}")
    summary = summarize(
        item.data, quoted=item.is_quoted, fallback_charset=settings.fallback_charset
    )
    if summary.fingerprint not in digests or summary.problem is not None:
        return None
    if is_deleted(parse_headers(item.data)):
        # Thunderbird drops it the next time it compacts the email folder.
        return None
    message = describe_message(source, item, fallback_charset=settings.fallback_charset)
    return HomeCopy(summary.fingerprint, summary.text_length, file, message)
