"""Accounts and folders: well-known folder names and the output layout.

Copies of one mailbox come from different programs, providers and languages,
so the same folder appears as `Sent Items`, `Sent Mail`, `[Gmail]/Sent Mail`,
`Sent Messages`, `Gesendete Elemente`, `Gönderilmiş Öğeler` or
`Отправленные`. Well-known folders get one name, the one Thunderbird uses, so
that their messages land in one folder. The names of Outlook, Outlook.com,
Gmail, Yahoo, Yandex and iCloud are known in English, German, Turkish and
Russian; `register_folder_names` adds more.

Gmail's `[Gmail]/All Mail`, `Starred` and `Important` are views: every message in them
is also in another folder or label. They are *virtual folders*: a merge
writes only the messages that are in no other folder of the account, into
`Archives`.

The output follows the Thunderbird layout: a folder is an mbox file, and its
subfolders live in a directory of the same name with `.sbd` added.
"""

from __future__ import annotations

import json
import os
from collections.abc import Collection
from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from pathlib import Path

from crawler.names import safe_filename

from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError

__all__ = [
    "COLLAPSE_ALL",
    "FOLDER_ALL_MAIL",
    "FOLDER_ARCHIVES",
    "FOLDER_DRAFTS",
    "FOLDER_IMPORTANT",
    "FOLDER_INBOX",
    "FOLDER_JUNK",
    "FOLDER_OUTBOX",
    "FOLDER_SENT",
    "FOLDER_STARRED",
    "FOLDER_TRASH",
    "VIRTUAL_FOLDERS",
    "WELL_KNOWN_FOLDER_NAMES",
    "canonical_folder",
    "collapse_folder",
    "folder_file_path",
    "gmail_label_folder",
    "is_gmail_view",
    "load_folder_names",
    "parse_collapse",
    "register_folder_names",
]

# In `parse_collapse` results: collapse the subfolders of every folder.
COLLAPSE_ALL = "*"
FOLDER_INBOX = "Inbox"
FOLDER_SENT = "Sent"
FOLDER_DRAFTS = "Drafts"
FOLDER_TRASH = "Trash"
FOLDER_JUNK = "Junk"
FOLDER_OUTBOX = "Outbox"
FOLDER_ARCHIVES = "Archives"
FOLDER_ALL_MAIL = "All Mail"
FOLDER_STARRED = "Starred"
FOLDER_IMPORTANT = "Important"

# Views whose messages are also in other folders.
VIRTUAL_FOLDERS = frozenset({FOLDER_ALL_MAIL, FOLDER_STARRED, FOLDER_IMPORTANT})

_NAMES: dict[str, tuple[str, ...]] = {
    FOLDER_INBOX: (
        "inbox",
        "posteingang",
        "gelen kutusu",
        "входящие",
    ),
    FOLDER_SENT: (
        "sent",
        "sent items",
        "sent mail",
        "sent messages",
        "sent-mail",
        "gesendet",
        "gesendete elemente",
        "gesendete objekte",
        "gesendete nachrichten",
        "gönderilmiş öğeler",
        "gönderilen öğeler",
        "gönderilenler",
        "gönderilmiş postalar",
        "gönderilen postalar",
        "gönderilmiş",
        "отправленные",
        "отправленные элементы",
        "отправленные письма",
    ),
    FOLDER_DRAFTS: (
        "drafts",
        "draft",
        "entwürfe",
        "taslaklar",
        "черновики",
    ),
    FOLDER_TRASH: (
        "trash",
        "deleted items",
        "deleted messages",
        "deleted",
        "bin",
        "gelöschte elemente",
        "gelöschte objekte",
        "papierkorb",
        "silinmiş öğeler",
        "silinen öğeler",
        "silinenler",
        "çöp kutusu",
        "çöp",
        "удаленные",
        "удалённые",
        "удаленные элементы",
        "удалённые элементы",
        "корзина",
    ),
    FOLDER_JUNK: (
        "junk",
        "junk e-mail",
        "junk email",
        "junk mail",
        "spam",
        "bulk",
        "bulk mail",
        "junk-e-mail",
        "gereksiz e-posta",
        "gereksiz",
        "istenmeyen e-posta",
        "istenmeyen",
        "нежелательная почта",
        "спам",
    ),
    FOLDER_OUTBOX: (
        "outbox",
        "postausgang",
        "giden kutusu",
        "исходящие",
    ),
    FOLDER_ARCHIVES: (
        "archive",
        "archives",
        "archiv",
        "arşiv",
        "архив",
    ),
}

# Gmail's views, known only inside its `[Gmail]` container.
_GMAIL_VIEW_NAMES: dict[str, tuple[str, ...]] = {
    FOLDER_ALL_MAIL: (
        "all mail",
        "alle nachrichten",
        "tüm postalar",
        "вся почта",
    ),
    FOLDER_STARRED: (
        "starred",
        "markiert",
        "yıldızlı",
        "помеченные",
    ),
    FOLDER_IMPORTANT: (
        "important",
        "wichtig",
        "önemli",
        "важное",
    ),
}

# Folder names, lowercase, mapped to the name they get.
WELL_KNOWN_FOLDER_NAMES: dict[str, str] = {}
for _canonical, _spellings in _NAMES.items():
    for _spelling in _spellings:
        WELL_KNOWN_FOLDER_NAMES[_spelling] = _canonical
_REGISTERED_NAMES: dict[str, str] = {}
_GMAIL_VIEWS: dict[str, str] = {}
for _canonical, _spellings in _GMAIL_VIEW_NAMES.items():
    for _spelling in _spellings:
        _GMAIL_VIEWS[_spelling] = _canonical

# Gmail labels, as in a Takeout `X-Gmail-Labels` header, that are not folders.
# Takeout names them in the language of the account.
_GMAIL_IGNORED_LABELS = frozenset(
    {
        "opened",
        "unread",
        "important",
        "starred",
        "chat",
        "archived",
        "açıldı",
        "okunmamış",
        "önemli",
        "yıldızlı",
        "sohbet",
        "arşivlenenler",
        "geöffnet",
        "ungelesen",
        "wichtig",
        "markiert",
        "archiviert",
        "открыто",
        "непрочитанные",
        "важное",
        "помеченные",
        "чат",
        "архивированные",
    }
)
_GMAIL_CATEGORY_PREFIXES = ("category ", "kategori ", "kategorie ", "категория ")
_GMAIL_LABEL_FOLDERS: dict[str, str] = {
    "inbox": FOLDER_INBOX,
    "sent": FOLDER_SENT,
    "drafts": FOLDER_DRAFTS,
    "draft": FOLDER_DRAFTS,
    "spam": FOLDER_JUNK,
    "trash": FOLDER_TRASH,
}
# Which well-known folder wins when a message has several labels.
_GMAIL_PRIORITY = (FOLDER_TRASH, FOLDER_JUNK, FOLDER_DRAFTS, FOLDER_SENT, FOLDER_INBOX)


def register_folder_names(names: Mapping[str, str]) -> None:
    """Add folder names, as name to well-known name, such as `{"Envoyés": "Sent"}`.

    Names are matched without regard to case. The well-known name may be any
    name; `Inbox`, `Sent`, `Drafts`, `Trash`, `Junk`, `Outbox`, `Archives`
    and the virtual `All Mail`, `Starred` and `Important` have a meaning.
    """
    for name, canonical in names.items():
        if not name.strip() or not canonical.strip():
            raise ConfigError(f"empty folder name in {name!r}: {canonical!r}")
        WELL_KNOWN_FOLDER_NAMES[name.strip().lower()] = canonical.strip()
        _REGISTERED_NAMES[name.strip()] = canonical.strip()


def registered_folder_names() -> dict[str, str]:
    """Return the names that `register_folder_names` added."""
    return dict(_REGISTERED_NAMES)


def load_folder_names(path: str | os.PathLike[str]) -> dict[str, str]:
    """Read a JSON object of folder name to well-known name from `path`."""
    try:
        data = json.loads(full_path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"folder name file not found: {path}") from None
    except ValueError as exc:
        raise ConfigError(f"{path}: not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a JSON object of name to folder")
    names: dict[str, str] = {}
    for name, canonical in data.items():
        if not isinstance(canonical, str):
            raise ConfigError(f"{path}: the folder for {name!r} is not a string")
        names[str(name)] = canonical
    return names


def gmail_label_folder(labels: Iterable[str]) -> tuple[str, ...]:
    """Return the folder of a Gmail Takeout message from its labels.

    Trash, spam, drafts, sent mail and the inbox win, in that order; else the
    first label of the user's own, with `/` making subfolders; else
    `Archives`, where Gmail's archived mail belongs.
    """
    found: set[str] = set()
    own: list[str] = []
    for label in labels:
        cleaned = label.strip().strip('"').strip()
        lowered = cleaned.lower()
        if not cleaned or lowered in _GMAIL_IGNORED_LABELS:
            continue
        if lowered.startswith(_GMAIL_CATEGORY_PREFIXES):
            continue
        folder = _GMAIL_LABEL_FOLDERS.get(lowered)
        if folder is None and WELL_KNOWN_FOLDER_NAMES.get(lowered) in _GMAIL_PRIORITY:
            folder = WELL_KNOWN_FOLDER_NAMES[lowered]
        if folder is not None:
            found.add(folder)
        else:
            own.append(cleaned)
    for folder in _GMAIL_PRIORITY:
        if folder in found:
            return (folder,)
    parts = _label_parts(own[0]) if own else ()
    return parts or (FOLDER_ARCHIVES,)


def _label_parts(label: str) -> tuple[str, ...]:
    parts: list[str] = []
    for part in label.split("/"):
        if part.strip():
            parts.append(part.strip())
    return tuple(parts)


# Containers that providers put their well-known folders in.
_PROVIDER_CONTAINERS = frozenset({"[gmail]", "[google mail]"})
_SUBFOLDER_SUFFIX = ".sbd"


def canonical_folder(
    folder: Sequence[str],
    *,
    role: str | None = None,
    keep_names: bool = False,
) -> tuple[str, ...]:
    """Return `folder` with a well-known top-level folder renamed.

    `role` is the well-known name the source itself gives the folder, such as
    `Sent` for the sent email folder of a PST, and wins over the name. Only the
    top-level folder is renamed; a Gmail folder such as `[Gmail]/Sent Mail`
    moves to the top level as `Sent`, and `[Gmail]/All Mail` becomes the
    virtual `All Mail`. With `keep_names` the path is returned unchanged.
    """
    path = tuple(folder)
    if keep_names or not path:
        return path
    if role is not None:
        return (role, *path[1:])
    if len(path) >= 2 and path[0].strip().lower() in _PROVIDER_CONTAINERS:
        name = path[1].strip().lower()
        renamed = WELL_KNOWN_FOLDER_NAMES.get(name) or _GMAIL_VIEWS.get(name)
        if renamed is not None:
            return (renamed, *path[2:])
    renamed = WELL_KNOWN_FOLDER_NAMES.get(path[0].strip().lower())
    if renamed is None:
        return path
    return (renamed, *path[1:])


def is_gmail_view(folder: Sequence[str], *, role: str | None = None) -> bool:
    """Return whether `folder` is a Gmail view, such as `[Gmail]/All Mail`.

    `folder` is the path as the source names it. A folder of the user's own
    that is called `Important` is no view; a name that `register_folder_names`
    maps to a view is one.
    """
    if role is not None or not folder:
        return False
    name = folder[0].strip().lower()
    if name in _PROVIDER_CONTAINERS and len(folder) >= 2:
        name = folder[1].strip().lower()
        if name in _GMAIL_VIEWS:
            return True
    return WELL_KNOWN_FOLDER_NAMES.get(name) in VIRTUAL_FOLDERS


def folder_file_path(root: Path, account: str, folder: Sequence[str]) -> Path:
    """Return the mbox file of `folder` of `account` below `root`.

    Parent folders become `.sbd` directories, and every name is made valid on
    Windows, macOS and Linux.
    """
    path = root / safe_filename(account)
    names = list(folder) or [FOLDER_INBOX]
    for name in names[:-1]:
        path = path / f"{safe_filename(name)}{_SUBFOLDER_SUFFIX}"
    return path / safe_filename(names[-1])


def strip_subfolder_suffix(name: str) -> str:
    """Return a Thunderbird directory name without its `.sbd` suffix."""
    if name.lower().endswith(_SUBFOLDER_SUFFIX):
        return name[: -len(_SUBFOLDER_SUFFIX)]
    return name


def parse_collapse(text: str) -> frozenset[str]:
    """Return the folders in a list such as `"Inbox,Sent"` or `"all"`, lowercased.

    `"all"` gives `{COLLAPSE_ALL}`. Raises `ConfigError` for an empty list.
    """
    names: set[str] = set()
    for part in text.split(","):
        name = part.strip()
        if not name:
            continue
        if name.lower() == "all":
            return frozenset({COLLAPSE_ALL})
        names.add(name.lower())
    if not names:
        raise ConfigError("give folders to collapse, such as Inbox,Sent, or all")
    return frozenset(names)


def collapse_folder(
    folder: tuple[str, ...], collapse: Collection[str]
) -> tuple[str, ...]:
    """Return `folder` without its subfolders if its top folder is in `collapse`.

    `collapse` holds lowercase top-level folder names, as `parse_collapse`
    returns them, or `COLLAPSE_ALL` for every folder. `("Inbox", "A", "B")`
    becomes `("Inbox",)` when `collapse` holds `"inbox"`.
    """
    if len(folder) < 2 or not collapse:
        return folder
    if COLLAPSE_ALL in collapse or folder[0].lower() in collapse:
        return folder[:1]
    return folder
