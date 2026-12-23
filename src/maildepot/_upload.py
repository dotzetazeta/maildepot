"""Upload a merged mail tree to an IMAP account.

`upload_tree` copies every message of one account of a tree, as `merge`
writes it, to an IMAP server, folder by folder. Well-known folders go to the
folders the server marks as special (RFC 6154), so `Sent` lands in Gmail's
`[Gmail]/Sent Mail` or Outlook.com's `Sent Items`, and the other folders are
created as needed. Each message keeps its date and its read state.

An upload can be stopped and run again: the messages already uploaded are
remembered in a small SQLite file beside the tree and skipped.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import imaplib
import logging
import os
import re
import sqlite3
import ssl
import time
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Iterator
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from dataclasses import replace
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Literal

from crawler.tools import ProgressMeter

from maildepot._exceptions import UploadError
from maildepot._find import is_unread
from maildepot._find import parse_headers
from maildepot._mbox import unquote_from_lines
from maildepot._reading import SourceReader
from maildepot._sources import Mailbox
from maildepot._sources import find_sources
from maildepot._values import check_choice

__all__ = [
    "IMAP_SPECIAL_USE",
    "ImapSettings",
    "Security",
    "UploadReport",
    "encode_imap_folder",
    "mail_files",
    "tree_accounts",
    "upload_tree",
    "with_whole_folders",
]

logger = logging.getLogger(__name__)

PathLike = str | os.PathLike[str]

# Well-known folders and the special-use attribute of RFC 6154 that marks them.
IMAP_SPECIAL_USE = {
    "Sent": "\\Sent",
    "Drafts": "\\Drafts",
    "Trash": "\\Trash",
    "Junk": "\\Junk",
    "Archives": "\\Archive",
}
STATE_FILE_NAME = "upload-state.sqlite"

_REPORT_DIR_NAME = "_maildepot"
# What a merge writes beside the accounts; every other folder is mail.
_OTHER_DIR_NAMES = frozenset({_REPORT_DIR_NAME, "_items"})
Security = Literal["ssl", "starttls", "none"]
_SECURITY_CHOICES: tuple[Security, ...] = ("ssl", "starttls", "none")
_LIST_LINE = re.compile(
    rb'^\((?P<flags>[^)]*)\) (?P<delimiter>"[^"]*"|NIL) (?P<name>.+)$'
)
_PART_SUFFIX = re.compile(r"^(?P<base>.+)-\d{3}$")
_HEADER_END = re.compile(rb"\r?\n\r?\n")
_BARE_LF = re.compile(rb"(?<!\r)\n")
_DEFAULT_TIMEOUT = 60.0
_MICROSOFT_HOSTS = ("office365.com", "outlook.com", "hotmail.com", "live.com")
_GOOGLE_HOSTS = ("gmail.com", "googlemail.com")
_SSL_PORT = 993
_PLAIN_PORT = 143
_STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS uploaded (
    target TEXT NOT NULL,
    folder TEXT NOT NULL,
    digest BLOB NOT NULL,
    PRIMARY KEY (target, folder, digest)
);
"""


@dataclass(frozen=True)
class ImapSettings:
    """How to reach and log in to an IMAP server.

    Give `password`, or an OAuth 2.0 access token in `oauth2_token` for
    servers that accept no password, such as Outlook.com and Microsoft 365.
    `oauth2_token_provider`, such as `MicrosoftLogin(...).token`, is called
    for a fresh token at each login instead, so that a connection the server
    closes during a long upload is opened again with a token still valid. `security` is
    `"ssl"` (port 993), `"starttls"` (port 143, then TLS) or `"none"`
    (only for a server on the same computer). `port` defaults to the port of
    `security`. `folder_prefix` puts every folder that is not special below
    one folder, such as `Archive 2010`.
    """

    host: str
    user: str
    password: str | None = None
    oauth2_token: str | None = None
    oauth2_token_provider: Callable[[], str] | None = None
    port: int | None = None
    security: Security = "ssl"
    folder_prefix: str = ""
    timeout: float = _DEFAULT_TIMEOUT

    def __post_init__(self) -> None:
        """Raise `ConfigError` for a `security` that does not exist."""
        check_choice(self.security, _SECURITY_CHOICES, "security")


@dataclass
class UploadReport:
    """What `upload_tree` did.

    `uploaded` counts the messages sent, `already` those skipped because an
    earlier run sent them, and `failed` those the server refused, which are
    listed in `failures` as `(folder, reason)`. `folders` maps each folder of
    the tree to the server folder it went to.
    """

    account: str
    dry_run: bool
    uploaded: int = 0
    already: int = 0
    failed: int = 0
    bytes_uploaded: int = 0
    folders: dict[str, str] = field(default_factory=dict)
    failures: list[tuple[str, str]] = field(default_factory=list)


def tree_accounts(tree: PathLike) -> list[str]:
    """Return the accounts of a merged tree: its directories of mail."""
    accounts: set[str] = set()
    for source in mail_files(Path(tree).expanduser().resolve()):
        accounts.add(source.account)
    return sorted(accounts, key=str.lower)


def upload_tree(
    tree: PathLike,
    settings: ImapSettings,
    *,
    account: str | None = None,
    folders: Sequence[str] = (),
    dry_run: bool = False,
    progress: ProgressMeter | None = None,
) -> UploadReport:
    """Upload the messages of one account of `tree` to an IMAP server.

    `account` names the account directory, and may be left out when the tree
    has only one. `folders` limits the upload to folders such as `Inbox` or
    `Sent/2019` (with subfolders); one that the account does not have raises
    `UploadError`. With `dry_run`, the server is asked for its
    folders, but nothing is created or uploaded. Raises `UploadError` when the
    login fails or a folder cannot be created; a message the server refuses
    is counted and the upload goes on. `progress` advances by one per message.
    """
    root = Path(tree).expanduser().resolve()
    sources = with_whole_folders(_account_sources(root, account))
    chosen = sources[0].account if sources else (account or "")
    if isinstance(folders, str):
        folders = (folders,)
    _check_folders(folders, sources)
    report = UploadReport(account=chosen, dry_run=dry_run)
    target = f"{settings.user}@{settings.host}"
    with _ImapSession(settings) as session, _UploadState(root, dry_run) as state:
        folder_names = _FolderNames(session, settings.folder_prefix)
        for source in sources:
            folder = source.folder_path
            if not _is_selected(folder, folders):
                continue
            server_folder = folder_names.server_name(folder)
            report.folders["/".join(folder)] = server_folder
            if not dry_run:
                folder_names.create(server_folder)
            if source.error is not None:
                report.failed += 1
                report.failures.append(("/".join(folder), source.error))
                continue
            _upload_source(session, state, source, server_folder, target, report)
            if progress is not None:
                progress.advance()
    return report


def encode_imap_folder(name: str) -> str:
    """Return a folder name in the modified UTF-7 of IMAP (RFC 3501 5.1.3).

    `Gönderilmiş` becomes `G&APY-nderilmi&AV8-`, and `&` becomes `&-`.
    """
    encoded: list[str] = []
    pending: list[str] = []
    for character in name:
        if 0x20 <= ord(character) <= 0x7E:
            if pending:
                encoded.append(_utf7_chunk("".join(pending)))
                pending = []
            encoded.append("&-" if character == "&" else character)
        else:
            pending.append(character)
    if pending:
        encoded.append(_utf7_chunk("".join(pending)))
    return "".join(encoded)


def _utf7_chunk(text: str) -> str:
    data = base64.b64encode(text.encode("utf-16-be")).decode("ascii")
    return "&" + data.rstrip("=").replace("/", ",") + "-"


def _decode_imap_folder(name: str) -> str:
    decoded: list[str] = []
    position = 0
    while position < len(name):
        start = name.find("&", position)
        if start == -1:
            decoded.append(name[position:])
            break
        decoded.append(name[position:start])
        end = name.find("-", start)
        if end == -1:
            decoded.append(name[start:])
            break
        chunk = name[start + 1 : end]
        if chunk:
            padded = chunk.replace(",", "/") + "=" * (-len(chunk) % 4)
            decoded.append(base64.b64decode(padded).decode("utf-16-be"))
        else:
            decoded.append("&")
        position = end + 1
    return "".join(decoded)


def mail_files(root: Path) -> Iterator[Mailbox]:
    """Yield the mail of a tree, without its reports and other items."""
    for source in find_sources([root], include_archives=False):
        parts = Path(source.path).relative_to(root).parts
        if not parts or parts[0] not in _OTHER_DIR_NAMES:
            yield source


def _account_sources(root: Path, account: str | None) -> list[Mailbox]:
    by_account: dict[str, list[Mailbox]] = {}
    for source in mail_files(root):
        by_account.setdefault(source.account.lower(), []).append(source)
    if account is None:
        if len(by_account) > 1:
            names = ", ".join(sorted(by_account))
            raise UploadError(f"the tree has several accounts; choose one: {names}")
        for only in by_account.values():
            return only
        return []
    chosen = by_account.get(account.lower())
    if chosen is None:
        raise UploadError(f"no account {account!r} in {root}")
    return chosen


def with_whole_folders(files: Sequence[Mailbox]) -> list[Mailbox]:
    """Return the files of a tree with the folder each belongs to.

    A folder that was split by size is in `Inbox`, `Inbox-002` and so on; all
    of them are `Inbox`.
    """
    folders: set[tuple[str, tuple[str, ...]]] = set()
    for source in files:
        folders.add((source.account, source.folder_path))
    whole: list[Mailbox] = []
    for source in files:
        folder = source.folder_path
        match = _PART_SUFFIX.match(folder[-1]) if folder else None
        if match is not None:
            base = (*folder[:-1], match.group("base"))
            if (source.account, base) in folders:
                source = replace(source, folder_path=base)
        whole.append(source)
    return whole


def _check_folders(wanted: Sequence[str], sources: Sequence[Mailbox]) -> None:
    """Raise `UploadError` for a folder that selects nothing, such as a typo."""
    names: set[str] = set()
    for source in sources:
        names.add("/".join(source.folder_path))
    for name in wanted:
        is_known = False
        for known in names:
            if _is_selected(tuple(known.split("/")), [name]):
                is_known = True
                break
        if not is_known:
            raise UploadError(
                f"no folder {name!r} in this account; it has: "
                + ", ".join(sorted(names, key=str.lower))
            )


def _is_selected(folder: tuple[str, ...], wanted: Sequence[str]) -> bool:
    if not wanted:
        return True
    path = "/".join(folder).lower()
    for name in wanted:
        prefix = name.strip("/").lower()
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def _upload_source(
    session: _ImapSession,
    state: _UploadState,
    source: Mailbox,
    server_folder: str,
    target: str,
    report: UploadReport,
) -> None:
    reader = SourceReader()
    for item in reader.iter_items(source):
        if item.error is not None:
            report.failed += 1
            report.failures.append((source.folder, item.error))
            continue
        data = unquote_from_lines(item.data) if item.is_quoted else item.data
        digest = hashlib.blake2b(data, digest_size=16).digest()
        if state.has(target, server_folder, digest):
            report.already += 1
            continue
        if report.dry_run:
            report.uploaded += 1
            report.bytes_uploaded += len(data)
            continue
        flags, moment = _flags_and_date(data)
        try:
            session.append(server_folder, flags, moment, data)
        except UploadError as exc:
            report.failed += 1
            report.failures.append((source.folder, str(exc)))
            continue
        state.add(target, server_folder, digest)
        report.uploaded += 1
        report.bytes_uploaded += len(data)


def _flags_and_date(data: bytes) -> tuple[str, float | None]:
    headers = parse_headers(data)
    flags = "" if is_unread(headers) else "\\Seen"
    value = headers.get("Date")
    if not value:
        return flags, None
    try:
        return flags, parsedate_to_datetime(str(value)).timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        return flags, None


class _FolderNames:
    """The folders of the server and the server name of each tree folder."""

    def __init__(self, session: _ImapSession, prefix: str) -> None:
        self.session = session
        self.prefix = prefix.strip()
        self.delimiter = "/"
        self.existing: dict[str, str] = {}
        self.special: dict[str, str] = {}
        for flags, delimiter, name in session.list_folders():
            if delimiter:
                self.delimiter = delimiter
            self.existing[name.lower()] = name
            for flag in flags:
                self.special.setdefault(flag.lower(), name)

    def server_name(self, folder: tuple[str, ...]) -> str:
        """Return the server folder for a folder of the tree."""
        if not folder:
            return "INBOX"
        top = folder[0]
        rest = [_clean_name(name, self.delimiter) for name in folder[1:]]
        if top.lower() == "inbox":
            return self.delimiter.join(["INBOX", *rest])
        special = IMAP_SPECIAL_USE.get(top)
        if special is not None and special.lower() in self.special:
            return self.delimiter.join([self.special[special.lower()], *rest])
        parts = [_clean_name(top, self.delimiter), *rest]
        if self.prefix:
            parts.insert(0, _clean_name(self.prefix, self.delimiter))
        return self.delimiter.join(parts)

    def create(self, server_folder: str) -> None:
        """Create `server_folder` and its parents unless they exist."""
        parts = server_folder.split(self.delimiter)
        for end in range(1, len(parts) + 1):
            name = self.delimiter.join(parts[:end])
            if name.lower() in self.existing or name.upper() == "INBOX":
                continue
            self.session.create(name)
            self.existing[name.lower()] = name


def _clean_name(name: str, delimiter: str) -> str:
    return name.replace(delimiter, "-")


class _ImapSession:
    """A logged-in IMAP connection."""

    def __init__(self, settings: ImapSettings) -> None:
        self.settings = settings
        self.client = _connect(settings)
        try:
            self._login()
        except BaseException:
            self.client.shutdown()
            raise

    def __enter__(self) -> _ImapSession:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        try:
            self.client.logout()
        except (imaplib.IMAP4.error, OSError):
            self.client.shutdown()

    def list_folders(self) -> Iterator[tuple[list[str], str, str]]:
        """Yield `(flags, delimiter, name)` of every folder of the server."""
        status, lines = self.client.list()
        if status != "OK":
            raise UploadError(f"cannot list the folders: {_text(lines)}")
        for line in lines:
            if not isinstance(line, bytes):
                continue
            parsed = _parse_list_line(line)
            if parsed is not None:
                yield parsed

    def create(self, name: str) -> None:
        """Create a folder and subscribe to it."""
        quoted = _quote(encode_imap_folder(name))
        status, lines = self.client.create(quoted)
        if status != "OK":
            raise UploadError(f"cannot create folder {name!r}: {_text(lines)}")
        self.client.subscribe(quoted)

    def append(
        self, folder: str, flags: str, moment: float | None, data: bytes
    ) -> None:
        """Add one message to `folder`."""
        when = imaplib.Time2Internaldate(moment if moment is not None else time.time())
        message = _BARE_LF.sub(b"\r\n", data)
        arguments = (
            _quote(encode_imap_folder(folder)),
            f"({flags})" if flags else None,
            when,
            message,
        )
        try:
            try:
                status, lines = self.client.append(*arguments)
            except (imaplib.IMAP4.abort, OSError) as exc:
                # The server closed the connection, as Microsoft does when a
                # token runs out: connect and log in again, then retry once.
                logger.info(
                    "connection to %s lost (%s); reconnecting", self.settings.host, exc
                )
                self._reconnect()
                status, lines = self.client.append(*arguments)
        except imaplib.IMAP4.error as exc:
            raise UploadError(str(exc)) from exc
        if status != "OK":
            raise UploadError(_text(lines))

    def _reconnect(self) -> None:
        with contextlib.suppress(OSError):
            self.client.shutdown()
        self.client = _connect(self.settings)
        self._login()

    def _login(self) -> None:
        settings = self.settings
        token = settings.oauth2_token
        if settings.oauth2_token_provider is not None:
            token = settings.oauth2_token_provider()
        try:
            if token is not None:
                payload = f"user={settings.user}\x01auth=Bearer {token}\x01\x01"
                self.client.authenticate("XOAUTH2", lambda _: payload.encode())
            elif settings.password is not None:
                self.client.login(settings.user, settings.password)
            else:
                raise UploadError("give a password or an OAuth 2.0 token")
        except imaplib.IMAP4.error as exc:
            message = f"login to {settings.host} failed: {exc}"
            raise UploadError(message + _login_hint(settings.host, token)) from exc


def _login_hint(host: str, token: str | None) -> str:
    """Return advice for a failed login to a well-known provider, or nothing."""
    name = host.lower()
    if token is None and name.endswith(_MICROSOFT_HOSTS):
        return (
            "; Microsoft 365 and Outlook.com accept no passwords or app passwords"
            " for IMAP: sign in with --oauth2 microsoft --oauth2-client-id ID"
            " (see docs/upload.md)"
        )
    if token is None and name.endswith(_GOOGLE_HOSTS):
        return (
            "; Gmail needs an app password (Google account > Security >"
            " 2-Step Verification > App passwords), not the account password"
        )
    return ""


def _connect(settings: ImapSettings) -> imaplib.IMAP4:
    security = settings.security
    try:
        if security == "ssl":
            port = settings.port or _SSL_PORT
            return imaplib.IMAP4_SSL(
                settings.host,
                port,
                ssl_context=ssl.create_default_context(),
                timeout=settings.timeout,
            )
        port = settings.port or _PLAIN_PORT
        client = imaplib.IMAP4(settings.host, port, timeout=settings.timeout)
        if security == "starttls":
            client.starttls(ssl_context=ssl.create_default_context())
        elif security != "none":
            client.shutdown()
            raise UploadError(f"unknown security {security!r}; use ssl or starttls")
        return client
    except (OSError, imaplib.IMAP4.error) as exc:
        raise UploadError(f"cannot connect to {settings.host}: {exc}") from exc


def _parse_list_line(line: bytes) -> tuple[list[str], str, str] | None:
    match = _LIST_LINE.match(line)
    if match is None:
        return None
    flags = match.group("flags").decode("ascii", errors="replace").split()
    delimiter = match.group("delimiter").decode("ascii", errors="replace")
    delimiter = "" if delimiter == "NIL" else delimiter.strip('"')
    raw_name = match.group("name").decode("ascii", errors="replace")
    if raw_name.startswith('"') and raw_name.endswith('"'):
        raw_name = raw_name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return flags, delimiter, _decode_imap_folder(raw_name)


def _quote(name: str) -> str:
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _text(lines: Iterable[object]) -> str:
    parts: list[str] = []
    for line in lines:
        if isinstance(line, bytes):
            parts.append(line.decode("utf-8", errors="replace"))
        elif line is not None:
            parts.append(str(line))
    return " ".join(parts)


class _UploadState:
    """The messages uploaded so far, kept in `_maildepot/upload-state.sqlite`."""

    def __init__(self, root: Path, dry_run: bool) -> None:
        path = root / _REPORT_DIR_NAME / STATE_FILE_NAME
        if dry_run and not path.exists():
            self.connection = sqlite3.connect(":memory:")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.connection = sqlite3.connect(path)
        self.connection.executescript(_STATE_SCHEMA)

    def __enter__(self) -> _UploadState:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.connection.commit()
        self.connection.close()

    def has(self, target: str, folder: str, digest: bytes) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM uploaded WHERE target = ? AND folder = ? AND digest = ?",
            (target, folder, digest),
        ).fetchone()
        return row is not None

    def add(self, target: str, folder: str, digest: bytes) -> None:
        self.connection.execute(
            "INSERT OR IGNORE INTO uploaded (target, folder, digest) VALUES (?, ?, ?)",
            (target, folder, digest),
        )
        # Commit at once: the server has the message, whatever happens next.
        self.connection.commit()
