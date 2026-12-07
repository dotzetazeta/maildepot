"""Find, merge, search and move email backups.

Outlook keeps mail in PST and OST files, Thunderbird in mbox files, and other
programs in `.eml` files or maildir folders. maildepot finds them all in
directory trees and inside zip and tar.gz archives, converts Outlook mail to
mbox with every body and attachment, removes duplicate emails and writes one
Thunderbird-style mbox tree per account, with Outlook contacts and calendars
as .vcf and .ics files. The tree can be verified, searched, exported and
uploaded to an IMAP server. Sources are only read, never changed.

Library use::

    from maildepot import find_sources, mark_copies, merge_mailboxes

    sources = mark_copies(find_sources(["D:/Backups"]))
    report = merge_mailboxes(sources, "E:/Mail", dry_run=True)

Command line use::

    maildepot scan D:/Backups
    maildepot merge D:/Backups --to E:/Mail --dry-run
"""

from __future__ import annotations

from maildepot._addresses import BASIS_RECEIVED
from maildepot._addresses import BASIS_SENT
from maildepot._addresses import BASIS_STORE
from maildepot._addresses import DEFAULT_ADDRESS_SAMPLE
from maildepot._addresses import DEFAULT_FOLDER_SAMPLE
from maildepot._addresses import SKIPPED_FOLDERS
from maildepot._addresses import AddressGuess
from maildepot._addresses import AddressTally
from maildepot._addresses import guess_addresses
from maildepot._addresses import merge_alias_accounts
from maildepot._addresses import name_accounts_by_address
from maildepot._addresses import write_account_map
from maildepot._config import COMMON_SECTION
from maildepot._config import CONFIG_FILE_NAME
from maildepot._config import find_config
from maildepot._config import load_config
from maildepot._dedup import DEDUP_SCOPES
from maildepot._dedup import fingerprint
from maildepot._exceptions import ConfigError
from maildepot._exceptions import DestinationError
from maildepot._exceptions import ExportError
from maildepot._exceptions import MaildepotError
from maildepot._exceptions import SearchIndexError
from maildepot._exceptions import UploadError
from maildepot._export import EXPORT_FORMATS
from maildepot._export import AttachmentStore
from maildepot._export import Exporter
from maildepot._export import find_pdf_font
from maildepot._find import FoundMessage
from maildepot._find import MessageFilter
from maildepot._find import find_messages
from maildepot._find import fold_text
from maildepot._folders import COLLAPSE_ALL
from maildepot._folders import WELL_KNOWN_FOLDER_NAMES
from maildepot._folders import canonical_folder
from maildepot._folders import collapse_folder
from maildepot._folders import load_folder_names
from maildepot._folders import parse_collapse
from maildepot._folders import register_folder_names
from maildepot._index import INDEX_FILE_NAME
from maildepot._index import IndexReport
from maildepot._index import build_index
from maildepot._index import load_messages
from maildepot._index import search_index
from maildepot._items import ITEM_KINDS
from maildepot._items import ITEMS_DIR_NAME
from maildepot._items import parse_item_kinds
from maildepot._mbox import MboxMessage
from maildepot._mbox import iter_mbox
from maildepot._merge import MergeOptions
from maildepot._merge import MergeReport
from maildepot._merge import SourceResult
from maildepot._merge import merge_mailboxes
from maildepot._mime import MapiAttachment
from maildepot._mime import MapiMessage
from maildepot._mime import build_email
from maildepot._oauth import MicrosoftLogin
from maildepot._probe import FolderStats
from maildepot._probe import MailboxProbe
from maildepot._probe import probe_sources
from maildepot._properties import PropertyBag
from maildepot._pst import PstEntry
from maildepot._pst import PstFile
from maildepot._render import RENDERERS
from maildepot._sources import AccountMap
from maildepot._sources import MailboxKind
from maildepot._sources import MailboxSource
from maildepot._sources import detect_kind
from maildepot._sources import find_sources
from maildepot._sources import mark_copies
from maildepot._state import STATE_DIR_NAME
from maildepot._upload import IMAP_SPECIAL_USE
from maildepot._upload import ImapSettings
from maildepot._upload import UploadReport
from maildepot._upload import encode_imap_folder
from maildepot._upload import tree_accounts
from maildepot._upload import upload_tree
from maildepot._verify import VerifyProblem
from maildepot._verify import VerifyReport
from maildepot._verify import verify_tree
from maildepot._version import __version__

__all__ = [
    "BASIS_RECEIVED",
    "BASIS_SENT",
    "BASIS_STORE",
    "COLLAPSE_ALL",
    "COMMON_SECTION",
    "CONFIG_FILE_NAME",
    "DEDUP_SCOPES",
    "DEFAULT_ADDRESS_SAMPLE",
    "DEFAULT_FOLDER_SAMPLE",
    "EXPORT_FORMATS",
    "IMAP_SPECIAL_USE",
    "INDEX_FILE_NAME",
    "ITEMS_DIR_NAME",
    "ITEM_KINDS",
    "RENDERERS",
    "SKIPPED_FOLDERS",
    "STATE_DIR_NAME",
    "WELL_KNOWN_FOLDER_NAMES",
    "AccountMap",
    "AddressGuess",
    "AddressTally",
    "AttachmentStore",
    "ConfigError",
    "DestinationError",
    "ExportError",
    "Exporter",
    "FolderStats",
    "FoundMessage",
    "ImapSettings",
    "IndexReport",
    "MailboxKind",
    "MailboxProbe",
    "MailboxSource",
    "MaildepotError",
    "MapiAttachment",
    "MapiMessage",
    "MboxMessage",
    "MergeOptions",
    "MergeReport",
    "MessageFilter",
    "MicrosoftLogin",
    "PropertyBag",
    "PstEntry",
    "PstFile",
    "SearchIndexError",
    "SourceResult",
    "UploadError",
    "UploadReport",
    "VerifyProblem",
    "VerifyReport",
    "__version__",
    "build_email",
    "build_index",
    "canonical_folder",
    "collapse_folder",
    "detect_kind",
    "encode_imap_folder",
    "find_config",
    "find_messages",
    "find_pdf_font",
    "find_sources",
    "fingerprint",
    "fold_text",
    "guess_addresses",
    "iter_mbox",
    "load_config",
    "load_folder_names",
    "load_messages",
    "mark_copies",
    "merge_alias_accounts",
    "merge_mailboxes",
    "name_accounts_by_address",
    "parse_collapse",
    "parse_item_kinds",
    "probe_sources",
    "register_folder_names",
    "search_index",
    "tree_accounts",
    "upload_tree",
    "verify_tree",
    "write_account_map",
]
