"""Read the folders and messages of PST and OST files with libpff.

`PstFile` walks the email folders of one file and yields each item as a
`MapiMessage`, independent of the library objects. Items are read one at a
time; an item the library cannot read is reported and skipped, so one damaged
message never stops the rest of the file.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Collection
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from types import TracebackType
from typing import Any

import pypff

from maildepot._common.values import PathLike
from maildepot._messages.folder_names import FOLDER_DRAFTS
from maildepot._messages.folder_names import FOLDER_OUTBOX
from maildepot._messages.folder_names import FOLDER_SENT
from maildepot._messages.folder_names import FOLDER_TRASH
from maildepot._messages.folder_names import canonical_folder
from maildepot._messages.folder_names import is_gmail_view
from maildepot._messages.text import system_fallback_charset
from maildepot._outlook.email import ATTACH_BY_VALUE
from maildepot._outlook.email import ATTACH_EMBEDDED_MSG
from maildepot._outlook.email import ATTACH_OLE
from maildepot._outlook.email import MapiAttachment
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.named_properties import NamedProperties
from maildepot._outlook.properties import PR_ATTACH_METHOD
from maildepot._outlook.properties import PR_COMMON_VIEWS_ENTRYID
from maildepot._outlook.properties import PR_DISPLAY_NAME
from maildepot._outlook.properties import PR_FINDER_ENTRYID
from maildepot._outlook.properties import PR_IPM_DRAFTS_ENTRYID
from maildepot._outlook.properties import PR_IPM_OUTBOX_ENTRYID
from maildepot._outlook.properties import PR_IPM_SENTMAIL_ENTRYID
from maildepot._outlook.properties import PR_IPM_SUBTREE_ENTRYID
from maildepot._outlook.properties import PR_IPM_WASTEBASKET_ENTRYID
from maildepot._outlook.properties import PR_VIEWS_ENTRYID
from maildepot._outlook.properties import PropertyBag
from maildepot._outlook.properties import parse_property_context

__all__ = ["PstEntry", "PstFile"]

logger = logging.getLogger(__name__)

# The first specific error in libpff's chain, such as "unsupported index node
# kind 0x00", skipping the generic "unable to open ..." lines.
_LIBPFF_REASON = re.compile(r"\blibpff_\w+: (?!unable to (?:open|read))([^.]+)")
_LIBPFF_OFFSET = re.compile(r"at offset: (\d+)")
_LIBPFF_DAMAGE = re.compile(
    r"index node|item tree|unsupported|invalid|checksum|signature", re.IGNORECASE
)


# The top of the mailbox, by name, when the store does not point at it.
_TOP_FOLDER_NAMES = frozenset(
    {
        "top of personal folders",
        "top of outlook data file",
        "top of information store",
        "ipm_subtree",
    }
)
_PUBLIC_ROOT_NAME = "root - public"
_ROLE_PROPERTIES = (
    (PR_IPM_SENTMAIL_ENTRYID, FOLDER_SENT),
    (PR_IPM_WASTEBASKET_ENTRYID, FOLDER_TRASH),
    (PR_IPM_OUTBOX_ENTRYID, FOLDER_OUTBOX),
    (PR_IPM_DRAFTS_ENTRYID, FOLDER_DRAFTS),
)
_DEFAULT_CODEPAGE = 1252
_CODEPAGE_SAMPLE = 200
# The file format version at byte 10 of the header: 14 and 15 are ANSI.
_ANSI_VERSIONS = frozenset({14, 15})
_ASIAN_CODEPAGES = frozenset({874, 932, 936, 949, 950})
_ISO_TO_WINDOWS = {
    28591: 1252,
    28605: 1252,
    28592: 1250,
    28594: 1257,
    28595: 1251,
    20866: 1251,
    21866: 1251,
    28596: 1256,
    28597: 1253,
    28598: 1255,
    28599: 1254,
    51932: 932,
    50220: 932,
    52936: 936,
    51949: 949,
}
# The top folder's own items are kept under its name, or this one.
_TOP_FOLDER = "Top folder"
_PUBLIC_FOLDERS = "Public Folders"
# Folders beside the mailbox that hold settings, or views of its items.
_SYSTEM_FOLDER_PROPERTIES = (
    PR_VIEWS_ENTRYID,
    PR_COMMON_VIEWS_ENTRYID,
    PR_FINDER_ENTRYID,
)
_SYSTEM_FOLDER_NAMES = frozenset(
    {
        "search root",
        "finder",
        "views",
        "common views",
        "shortcuts",
        "reminders",
        "schedule",
        "freebusy data",
        "deferred action",
        "spooler queue",
        "itemprocsearch",
        "to-do search",
        "mailboxassociations",
        "drizzle",
        "localfreebusy",
    }
)
# The low five bits of a node id hold its type; 3 is a search folder.
_NODE_TYPE_MASK = 0x1F
_SEARCH_FOLDER_TYPE = 3


@dataclass
class PstEntry:
    """One item of a PST folder.

    `folder` is the folder path below the top of the mailbox and `role` the
    well-known folder the store names it, or its top-level folder, as (`Sent`,
    `Trash`, `Outbox`, `Drafts`), if any. `number` counts the items of the file
    from 1. Either `message` holds the item, or `error` says why it could not be
    read.
    """

    folder: tuple[str, ...]
    role: str | None
    number: int
    message: MapiMessage | None
    error: str | None = None


@dataclass
class _Folder:
    """A folder of the file: the library's object, and what is known of it.

    `position` is its place in the tree, which differs from the reading order.
    """

    item: Any
    path: tuple[str, ...]
    role: str | None
    count: int
    position: int


class PstFile:
    """A PST or OST file opened for reading.

    `problems` lists the folders the library could not read, as
    `(path, reason)`. It is complete once every folder was visited, such as
    after `folder_counts`. An old ANSI file does not name its code page, so up to
    `codepage_sample` messages are asked for theirs.
    """

    def __init__(
        self, path: PathLike, *, codepage_sample: int = _CODEPAGE_SAMPLE
    ) -> None:
        self.path = os.fspath(path)
        self._file: Any = pypff.file()  # The library ships no type information.
        try:
            self._file.open(native_path(self.path))
        except OSError as exc:
            raise OSError(
                f"cannot open {self.path}: {open_error(self.path, exc)}"
            ) from exc
        if _is_ansi_file(self.path):
            # An ANSI file (Outlook 97-2002) keeps 8-bit names and texts
            # without saying their code page; libpff reads them as cp1252.
            codepage = guess_ansi_codepage(self._file, codepage_sample)
            try:
                self._file.set_ascii_codepage(f"cp{codepage}")
            except (OSError, ValueError) as exc:
                logger.debug("%s: code page %s not set: %s", self.path, codepage, exc)
        self.codepage = _file_codepage(self._file)
        self._store = self._store_properties()
        self._named: NamedProperties | None = None
        self.problems: list[tuple[tuple[str, ...], str]] = []
        self._top: Any = None
        self._listed: list[_Folder] | None = None

    def __enter__(self) -> PstFile:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close the file."""
        self._listed = None
        self._top = None
        self._file.close()

    @property
    def named_properties(self) -> NamedProperties:
        """The property ids of the named properties of this file."""
        if self._named is None:
            self._named = _read_named_properties(self._file)
        return self._named

    @property
    def display_name(self) -> str | None:
        """The name Outlook shows for the data file, if it has one."""
        return self._store.text(PR_DISPLAY_NAME)

    def count_entries(
        self,
        *,
        only_folders: Collection[str] | None = None,
        skip_folders: Collection[str] | None = None,
        per_folder: int | None = None,
    ) -> int:
        """Return how many items `iter_entries` would yield, without reading them."""
        total = 0
        for folder in self._folder_list():
            if not _is_wanted(folder.path, folder.role, only_folders, skip_folders):
                continue
            count = folder.count
            if per_folder is not None:
                count = min(count, per_folder)
            total += count
        return total

    def folder_counts(self) -> list[tuple[tuple[str, ...], int]]:
        """Return every email folder with its number of items, in tree order."""
        counts: list[tuple[int, tuple[str, ...], int]] = []
        for folder in self._folder_list():
            counts.append((folder.position, folder.path, folder.count))
        counts.sort(key=_position_of)
        ordered: list[tuple[tuple[str, ...], int]] = []
        for _position, path, count in counts:
            ordered.append((path, count))
        return ordered
        return counts

    def iter_entries(
        self,
        *,
        only_folders: Collection[str] | None = None,
        skip_folders: Collection[str] | None = None,
        per_folder: int | None = None,
        headers_only: bool = False,
        start: int = 0,
        stop: int | None = None,
    ) -> Iterator[PstEntry]:
        """Yield every item of every email folder, folder by folder.

        With `only_folders`, such as `{"Sent"}`, only the items of those
        well-known top-level folders and their subfolders are read, and with
        `skip_folders`, such as `{"Trash"}`, those are left out. Folders are
        matched as `canonical_folder` names them, by the store or by a name such
        as `Sent Items`; a subfolder goes with its top-level folder. With
        `per_folder`, at most that many items of each folder are read. With
        `headers_only`, attachments and the RTF body are not read, which is
        enough for addresses and much faster. `number` still counts every item
        of the file. Only items with `start < number <= stop` are read, so that
        a reader can resume or split the work. Virtual folders such as Gmail's
        `All Mail` come last, after the folders that hold the same messages,
        and then items outside the folders Outlook shows: those of the top
        folder itself and of folders beside it, as repair tools leave them.
        """
        number = 0
        for folder in self._folder_list():
            path, role, count = folder.path, folder.role, folder.count
            if number + count <= start:
                number += count
                continue
            if not _is_wanted(path, role, only_folders, skip_folders):
                number += count
                continue
            reading = count
            if per_folder is not None:
                reading = min(count, per_folder)
            for index in range(reading):
                number += 1
                if number <= start:
                    continue
                if stop is not None and number > stop:
                    return
                yield self._read_entry(
                    folder.item, index, path, role, number, headers_only=headers_only
                )
            number += count - reading

    def iter_spread_entries(
        self,
        most: int,
        *,
        only_folders: Collection[str] | None = None,
        skip_folders: Collection[str] | None = None,
    ) -> Iterator[PstEntry]:
        """Yield up to `most` items from all over the folders, without attachments.

        A large folder gives more of them than a small one, and old and new items
        come alike. Those read first are spread as well, so the caller can stop
        early. The folders are chosen as by `iter_entries`.
        """
        wanted: list[tuple[int, _Folder]] = []
        total = 0
        before = 0
        for folder in self._folder_list():
            if _is_wanted(folder.path, folder.role, only_folders, skip_folders):
                wanted.append((before, folder))
                total += folder.count
            before += folder.count
        for position in _spread(total, most):
            for first, folder in wanted:
                if position < folder.count:
                    number = first + position + 1
                    yield self._read_entry(
                        folder.item,
                        position,
                        folder.path,
                        folder.role,
                        number,
                        headers_only=True,
                    )
                    break
                position -= folder.count

    def _folder_list(self) -> list[_Folder]:
        """Return every folder in reading order.

        Walking the folders of a large file takes a while, and a worker process
        asks for many ranges of items, so the list is kept.
        """
        if self._listed is None:
            positions: dict[tuple[str, ...], int] = {}
            for position, (_folder, path) in enumerate(self._iter_folders()):
                positions.setdefault(path, position)
            listed: list[_Folder] = []
            for folder, path, role in self._iter_roled_folders():
                position = positions.get(path, len(positions))
                count = self._item_count(folder, path)
                listed.append(_Folder(folder, path, role, count, position))
            self._listed = listed
        return self._listed

    def _iter_roled_folders(self) -> Iterator[tuple[Any, tuple[str, ...], str | None]]:
        """Yield each folder with its path and role, virtual folders last.

        A subfolder gets the role of its top-level folder, so that a subfolder
        of Sent Items counts as sent mail whatever the language of its name.
        """
        roles = self._folder_roles()
        top_roles: dict[str, str | None] = {}
        virtual: list[tuple[Any, tuple[str, ...], str | None]] = []
        for folder, path in self._iter_folders():
            identifier = _identifier(folder)
            role = None
            if identifier is not None:
                role = roles.get(identifier)
            if len(path) == 1:
                top_roles[path[0]] = role
            elif role is None:
                role = top_roles.get(path[0])
            if is_gmail_view(path, role=role):
                virtual.append((folder, path, role))
                continue
            yield folder, path, role
        yield from virtual
        for folder, path in self._iter_unfiled():
            yield folder, path, None

    def _read_entry(
        self,
        folder: Any,
        index: int,
        path: tuple[str, ...],
        role: str | None,
        number: int,
        *,
        headers_only: bool = False,
    ) -> PstEntry:
        try:
            item = folder.get_sub_message(index)
            message = self._read_message(item, headers_only=headers_only)
        except (OSError, ValueError) as exc:
            location = "/".join(path)
            logger.warning("%s: item %d in %s: %s", self.path, index + 1, location, exc)
            return PstEntry(path, role, number, message=None, error=str(exc))
        return PstEntry(path, role, number, message=message)

    def _read_message(self, item: Any, *, headers_only: bool = False) -> MapiMessage:
        properties = PropertyBag.from_record_sets(
            item.record_sets, codepage=self.codepage
        )
        message = MapiMessage(properties=properties)
        recipients = getattr(item, "recipients", None)
        if recipients is not None:
            for record_set in recipients.record_sets:
                message.recipients.append(
                    PropertyBag.from_record_sets(
                        [record_set], codepage=properties.codepage
                    )
                )
        if headers_only:
            return message
        for index in range(_count(item, "number_of_attachments")):
            attachment = item.get_attachment(index)
            message.attachments.append(
                self._read_attachment(attachment, properties.codepage)
            )
        message.rtf_body = _rtf_body(item)
        return message

    def _read_attachment(self, attachment: Any, codepage: int) -> MapiAttachment:
        properties = PropertyBag.from_record_sets(
            attachment.record_sets, codepage=codepage
        )
        method = properties.integer(PR_ATTACH_METHOD) or ATTACH_BY_VALUE
        if method not in (ATTACH_BY_VALUE, ATTACH_EMBEDDED_MSG, ATTACH_OLE):
            return MapiAttachment(properties=properties)
        data = _read_attachment_data(attachment)
        if method != ATTACH_EMBEDDED_MSG or data is None:
            return MapiAttachment(properties=properties, data=data)
        try:
            embedded = parse_property_context(data, codepage=codepage)
        except ValueError as exc:
            # The library gives no other access to attached items; keep the raw
            # data so that nothing is dropped silently.
            logger.debug("cannot decode attached item: %s", exc)
            return MapiAttachment(properties=properties, data=data)
        return MapiAttachment(
            properties=properties, embedded=MapiMessage(properties=embedded)
        )

    def _store_properties(self) -> PropertyBag:
        store = self._file.get_message_store()
        if store is None:
            return PropertyBag(codepage=self.codepage)
        return PropertyBag.from_record_sets(store.record_sets, codepage=self.codepage)

    def _folder_roles(self) -> dict[int, str]:
        roles: dict[int, str] = {}
        for prop_id, role in _ROLE_PROPERTIES:
            node_id = self._store.node_id(prop_id)
            if node_id:
                roles[node_id] = role
        return roles

    def _iter_folders(self) -> Iterator[tuple[Any, tuple[str, ...]]]:
        """Yield every folder below the top of the mailbox with its path."""
        yield from self._iter_below(self._top_folder(), (), None)

    def _iter_below(
        self, start: Any, start_path: tuple[str, ...], skipped: int | None
    ) -> Iterator[tuple[Any, tuple[str, ...]]]:
        """Yield the folders below `start`, without the one numbered `skipped`."""
        pending: list[tuple[Any, tuple[str, ...]]] = [(start, start_path)]
        while pending:
            folder, path = pending.pop(0)
            if path != start_path:
                yield folder, path
            children: list[tuple[Any, tuple[str, ...]]] = []
            for index in range(self._subfolder_count(folder, path)):
                try:
                    child = folder.get_sub_folder(index)
                    name = child.name or f"Folder {index + 1}"
                except OSError as exc:
                    self._note(path, f"its subfolder {index + 1} cannot be read", exc)
                    continue
                if skipped is None or _identifier(child) != skipped:
                    children.append((child, (*path, name)))
            pending[0:0] = children

    def _iter_unfiled(self) -> Iterator[tuple[Any, tuple[str, ...]]]:
        """Yield what holds items outside the folders below the top.

        That is the top folder itself, and folders beside it that are neither
        settings nor searches. Empty ones are left out.
        """
        top = self._top_folder()
        if _count(top, "number_of_sub_messages"):
            yield top, (top.name or _TOP_FOLDER,)
        root = self._file.get_root_folder()
        top_id = _identifier(top)
        if top is root or top_id is None or _identifier(root) == top_id:
            return
        system = self._system_folder_ids()
        for child, name in self._iter_beside_top(root):
            if _identifier(child) == top_id or _is_system_folder(child, name, system):
                continue
            if name.lower() == _PUBLIC_ROOT_NAME:
                name = _PUBLIC_FOLDERS
            path = (name,)
            for folder, folder_path in [
                (child, path),
                *self._iter_below(child, path, top_id),
            ]:
                if _is_system_folder(folder, folder_path[-1], system):
                    continue
                if _count(folder, "number_of_sub_messages"):
                    yield folder, folder_path

    def _system_folder_ids(self) -> set[int]:
        system: set[int] = set()
        for prop_id in _SYSTEM_FOLDER_PROPERTIES:
            system.add(self._store.node_id(prop_id) or 0)
        return system

    def _iter_beside_top(self, root: Any) -> Iterator[tuple[Any, str]]:
        """Yield the folders of the root with their names."""
        for index in range(_count(root, "number_of_sub_folders")):
            try:
                child = root.get_sub_folder(index)
                name = child.name or f"Folder {index + 1}"
            except OSError as exc:
                self._note((), f"folder {index + 1} beside the top", exc)
                continue
            yield child, name

    def _item_count(self, folder: Any, path: tuple[str, ...]) -> int:
        try:
            count: int = folder.number_of_sub_messages
        except AttributeError:
            return 0
        except OSError as exc:
            self._note(path, "its items cannot be read", exc)
            return 0
        return count

    def _subfolder_count(self, folder: Any, path: tuple[str, ...]) -> int:
        try:
            count: int = folder.number_of_sub_folders
        except AttributeError:
            return 0
        except OSError as exc:
            self._note(path, "its subfolders cannot be read", exc)
            return 0
        return count

    def _note(self, path: tuple[str, ...], what: str, exc: OSError) -> None:
        """Keep a problem with a folder once, however often it is visited."""
        name = "the top folder"
        if path:
            name = f"folder {'/'.join(path)}"
        problem = (path, f"{name}: {what}: {exc}")
        if problem not in self.problems:
            logger.warning("%s: %s", self.path, problem[1])
            self.problems.append(problem)

    def _top_folder(self) -> Any:
        """Return the top of the mailbox, which holds Inbox, Sent Items and so on."""
        if self._top is None:
            self._top = self._find_top_folder()
        return self._top

    def _find_top_folder(self) -> Any:
        root = self._file.get_root_folder()
        wanted = self._store.node_id(PR_IPM_SUBTREE_ENTRYID)
        named: Any = None
        pending: list[Any] = [root]
        while pending:
            folder = pending.pop(0)
            if wanted is not None and _identifier(folder) == wanted:
                return folder
            name = (folder.name or "").lower()
            if named is None and name in _TOP_FOLDER_NAMES:
                named = folder
            if name == _PUBLIC_ROOT_NAME:
                continue
            pending.extend(_readable_subfolders(folder))
        if named is not None:
            return named
        return root


def _spread(total: int, most: int) -> list[int]:
    """Return up to `most` positions below `total`, every second one first."""
    count = min(total, most)
    positions: list[int] = []
    for index in range(count):
        first = index * total // count
        after = (index + 1) * total // count
        # Not always the middle: every tenth email could be from the same sender.
        positions.append(first + (after - first) * (index * 618 % 1000) // 1000)
    return positions[::2] + positions[1::2]


def _readable_subfolders(folder: Any) -> list[Any]:
    found: list[Any] = []
    for index in range(_count(folder, "number_of_sub_folders")):
        try:
            found.append(folder.get_sub_folder(index))
        except OSError:
            continue
    return found


def _read_named_properties(pst_file: Any) -> NamedProperties:
    try:
        item = pst_file.get_name_to_id_map()
    except OSError as exc:
        logger.warning("cannot read the named property map: %s", exc)
        return NamedProperties()
    if item is None:
        return NamedProperties()
    return NamedProperties.from_record_sets(item.record_sets)


def _read_attachment_data(attachment: Any) -> bytes | None:
    try:
        size = attachment.get_size()
        if not size:
            return b""
        data: bytes = attachment.read_buffer(size)
    except OSError as exc:
        logger.debug("cannot read attachment data: %s", exc)
        return None
    return data


def _rtf_body(item: Any) -> bytes | None:
    try:
        body: bytes | None = item.get_rtf_body()
    except (OSError, AttributeError):
        return None
    return body


def guess_ansi_codepage(pst_file: Any, sample: int = _CODEPAGE_SAMPLE) -> int:
    """Return the Windows code page of the 8-bit texts of an ANSI PST file.

    That is the code page most of the first `sample` messages name, as a
    Windows code page (ISO 8859-9 counts as 1254), or the code page of this
    system when none names one.
    """
    counts: dict[int, int] = {}
    seen = 0
    pending: list[Any] = [pst_file.get_root_folder()]
    while pending and seen < sample:
        folder = pending.pop(0)
        for index in range(min(_count(folder, "number_of_sub_messages"), 20)):
            try:
                item = folder.get_sub_message(index)
                bag = PropertyBag.from_record_sets(item.record_sets, codepage=0)
            except (OSError, ValueError):
                continue
            seen += 1
            codepage = windows_codepage(bag.message_codepage(default=0))
            if codepage is not None:
                counts[codepage] = counts.get(codepage, 0) + 1
        pending.extend(_readable_subfolders(folder))
    if not counts:
        return _system_codepage()
    # The first one named wins a tie.
    return max(counts, key=counts.__getitem__)


def windows_codepage(codepage: int) -> int | None:
    """Return the Windows code page for the script of `codepage`, if it has one."""
    if 1250 <= codepage <= 1258 or codepage in _ASIAN_CODEPAGES:
        return codepage
    return _ISO_TO_WINDOWS.get(codepage)


def _system_codepage() -> int:
    digits = re.sub(r"\D", "", system_fallback_charset())
    if digits:
        return windows_codepage(int(digits)) or _DEFAULT_CODEPAGE
    return _DEFAULT_CODEPAGE


def _is_ansi_file(path: str) -> bool:
    """Return whether a PST or OST file is in the old ANSI format."""
    try:
        with Path(native_path(path)).open("rb") as stream:
            head = stream.read(12)
    except OSError:
        return False
    return len(head) == 12 and head[:4] == b"!BDN" and head[10] in _ANSI_VERSIONS


def _file_codepage(pst_file: Any) -> int:
    try:
        name = pst_file.get_ascii_codepage()
    except OSError:
        return _DEFAULT_CODEPAGE
    if isinstance(name, bytes):
        name = name.decode("ascii", errors="replace")
    digits = re.sub(r"\D", "", str(name))
    if not digits:
        return _DEFAULT_CODEPAGE
    return int(digits)


def _identifier(folder: Any) -> int | None:
    try:
        identifier: int = folder.get_identifier()
    except OSError:
        return None
    return identifier


def open_error(path: str, exc: OSError) -> str:
    """Return why libpff could not open `path`, and what to do about it.

    libpff reports a chain of internal errors; the first specific one is kept,
    with a hint for a file that is cut off or damaged.
    """
    text = " ".join(str(exc).split())
    match = _LIBPFF_REASON.search(text)
    if match is None:
        return text
    reason = match.group(1)
    offset = _LIBPFF_OFFSET.search(text)
    try:
        size = Path(path).stat().st_size
    except OSError:
        size = None
    if offset is not None and size is not None and int(offset.group(1), 0) >= size:
        return (
            f"{reason}. The file is cut off: it has {size:,} bytes, but its index"
            f" points to byte {int(offset.group(1), 0):,}. It was probably copied"
            " or downloaded incompletely; copy it again from its source."
        )
    if _LIBPFF_DAMAGE.search(text):
        return (
            f"{reason}. The file is damaged. Repair a copy with Outlook's Inbox"
            " Repair Tool (scanpst.exe) and merge the repaired copy."
        )
    return reason


def native_path(path: str, pathmodule: ModuleType = os.path) -> str:
    """Return `path` as an absolute path with the system's own separators.

    libpff on Windows misreads forward slashes, as in `D:/temp/a.pst`, and
    cannot open the file, so the path it is given uses backslashes there.
    """
    return pathmodule.normpath(pathmodule.abspath(path))


def _position_of(row: tuple[int, tuple[str, ...], int]) -> int:
    return row[0]


def _is_system_folder(folder: Any, name: str, system: set[int]) -> bool:
    """Return whether a folder beside the mailbox holds settings or a search."""
    if name.lower() in _SYSTEM_FOLDER_NAMES:
        return True
    identifier = _identifier(folder)
    if identifier is None:
        return False
    if identifier & _NODE_TYPE_MASK == _SEARCH_FOLDER_TYPE:
        return True
    return identifier in system


def _is_wanted(
    path: tuple[str, ...],
    role: str | None,
    only_folders: Collection[str] | None,
    skip_folders: Collection[str] | None,
) -> bool:
    top = canonical_folder(path, role=role)[:1]
    if not top:
        return only_folders is None
    if only_folders is not None and top[0] not in only_folders:
        return False
    if skip_folders is not None and top[0] in skip_folders:
        return False
    return True


def _count(item: Any, attribute: str) -> int:
    # Items that are not messages, such as free/busy data, lack some counts.
    try:
        count: int = getattr(item, attribute)
    except (OSError, AttributeError):
        return 0
    return count
