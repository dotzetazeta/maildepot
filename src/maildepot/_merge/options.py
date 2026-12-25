"""The options of a merge, and the check that a tree keeps those it was made with."""

from __future__ import annotations

from dataclasses import dataclass

from crawler.archives import ExtractionLimits

from maildepot._common.values import check_choice
from maildepot._common.values import check_encoding
from maildepot._common.values import parse_size
from maildepot._common.values import to_texts
from maildepot._exceptions import ConfigError
from maildepot._exceptions import DestinationError
from maildepot._merge.items import parse_item_kinds
from maildepot._merge.state import MergeState
from maildepot._messages.duplicates import DEDUP_SCOPES
from maildepot._messages.duplicates import DedupScope
from maildepot._messages.folder_names import COLLAPSE_ALL
from maildepot._scan.limits import ARCHIVE_LIMITS

__all__ = [
    "STRUCTURAL_OPTIONS",
    "MergeOptions",
    "check_options",
]

# Options that decide where a message goes: a tree keeps them for good.
STRUCTURAL_OPTIONS = (
    "deduplicate",
    "scope",
    "keep_folder_names",
    "split_by_year",
    "max_file_size",
    "gmail_labels",
    "collapse",
)


@dataclass(frozen=True)
class MergeOptions:
    """Settings of a merge.

    `deduplicate` turns duplicate removal on, within `scope`: `"folder"` (the
    same account and folder), `"account"` or `"all"`. `keep_folder_names`
    keeps well-known folders under their original names. `gmail_labels`
    puts each message of a Gmail Takeout file in the folder of its labels.
    `split_by_year` writes each folder as one subfolder per year, and
    `max_file_size` starts a new file (`Inbox-002`, ...) when a file would
    grow past that many bytes. `collapse` holds lowercase top-level folder
    names, or `COLLAPSE_ALL`, whose subfolders are merged into them (see
    `parse_collapse`). These seven options are kept with the mail home: a later
    run must use the same ones.

    `limits` bounds what is read from archives. `name_by_address` names each
    account by the address of its mail (see `guess_addresses`), and
    `merge_aliases` also makes one account of addresses that the mail shows
    to belong to one person. `include` lists the kinds of other Outlook
    items to keep (`contacts`, `calendar`, `tasks`, `notes`, `other`).
    `workers` reads PST and OST files with that many processes.
    `checkpoint_every` is the number of items between checkpoints.
    `csv_encoding` is the encoding of the CSV reports: by default UTF-8 with
    a byte order mark, which Excel needs to show characters such as `ğ` or
    `ж`. `fallback_charset` decodes 8-bit text without a charset (default:
    the system's code page).
    """

    deduplicate: bool = True
    scope: DedupScope = "folder"
    keep_folder_names: bool = False
    gmail_labels: bool = True
    collapse: frozenset[str] = frozenset()
    split_by_year: bool = False
    max_file_size: int | None = None
    limits: ExtractionLimits = ARCHIVE_LIMITS
    name_by_address: bool = True
    merge_aliases: bool = False
    include: frozenset[str] = frozenset()
    workers: int = 1
    checkpoint_every: int = 1000
    csv_encoding: str = "utf-8-sig"
    fallback_charset: str | None = None

    def __post_init__(self) -> None:
        """Check the values; raises `ConfigError` for one that is not valid."""
        check_choice(self.scope, DEDUP_SCOPES, "scope")
        check_encoding(self.csv_encoding)
        if self.fallback_charset is not None:
            check_encoding(self.fallback_charset)
        for name in ("workers", "checkpoint_every"):
            if getattr(self, name) < 1:
                raise ConfigError(f"{name} must be 1 or more")
        if self.max_file_size is not None:
            self._set("max_file_size", parse_size(self.max_file_size))
        kinds = parse_item_kinds(",".join(to_texts(self.include, "include")))
        self._set("include", kinds)
        names: set[str] = set()
        for name in to_texts(self.collapse, "collapse"):
            names.add(COLLAPSE_ALL if name.lower() == "all" else name.lower())
        self._set("collapse", frozenset(names))

    def _set(self, name: str, value: object) -> None:
        # The options are frozen for everybody else.
        object.__setattr__(self, name, value)


def check_options(state: MergeState, options: MergeOptions) -> None:
    wanted: dict[str, object] = {}
    for name in STRUCTURAL_OPTIONS:
        value = getattr(options, name)
        if isinstance(value, frozenset):
            value = sorted(value)
        wanted[name] = value
    stored = state.options()
    if stored is None:
        state.set_options(wanted)
        return
    for name in STRUCTURAL_OPTIONS:
        if name in stored and stored[name] != wanted[name]:
            raise DestinationError(
                f"the mail home was merged with {name}={stored[name]!r};"
                f" use the same value, not {wanted[name]!r}"
            )
