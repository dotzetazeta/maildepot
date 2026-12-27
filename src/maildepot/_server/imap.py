"""The connection to a mail server: login, folder names, sending."""

from __future__ import annotations

import base64
import contextlib
import imaplib
import logging
import re
import ssl
import time
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from maildepot._common.values import check_choice
from maildepot._exceptions import UploadError

__all__ = [
    "IMAP_SPECIAL_USE",
    "ImapSession",
    "ImapSettings",
    "Security",
    "decode_imap_folder",
    "encode_imap_folder",
    "quote_imap",
]

logger = logging.getLogger(__name__)

# Well-known folders and the special-use attribute of RFC 6154 that marks them.
IMAP_SPECIAL_USE = {
    "Sent": "\\Sent",
    "Drafts": "\\Drafts",
    "Trash": "\\Trash",
    "Junk": "\\Junk",
    "Archives": "\\Archive",
}
Security = Literal["ssl", "starttls", "none"]
_SECURITY_CHOICES: tuple[Security, ...] = ("ssl", "starttls", "none")
_LIST_LINE = re.compile(
    rb'^\((?P<flags>[^)]*)\) (?P<delimiter>"[^"]*"|NIL) (?P<name>.+)$'
)
_BARE_LF = re.compile(rb"(?<!\r)\n")
_DEFAULT_TIMEOUT = 60.0
_MICROSOFT_HOSTS = ("office365.com", "outlook.com", "hotmail.com", "live.com")
_GOOGLE_HOSTS = ("gmail.com", "googlemail.com")
_APPLE_HOSTS = ("mail.me.com", "icloud.com")
_THIS_COMPUTER = ("127.0.0.1", "::1", "localhost")
_SSL_PORT = 993
_PLAIN_PORT = 143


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
    `security`. For an upload, `folder_prefix` puts every folder that is not special
    below one folder, such as `Archive 2010`, and `to_folder` puts all emails into one.
    """

    host: str
    user: str
    password: str | None = None
    oauth2_token: str | None = None
    oauth2_token_provider: Callable[[], str] | None = None
    port: int | None = None
    security: Security = "ssl"
    folder_prefix: str = ""
    to_folder: str = ""
    timeout: float = _DEFAULT_TIMEOUT

    def __post_init__(self) -> None:
        """Raise `ConfigError` for a `security` that does not exist."""
        check_choice(self.security, _SECURITY_CHOICES, "security")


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


def decode_imap_folder(name: str) -> str:
    """Return the folder name that `encode_imap_folder` wrote."""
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


class ImapSession:
    """A logged-in IMAP connection."""

    def __init__(self, settings: ImapSettings) -> None:
        self.settings = settings
        self.client = _connect(settings)
        try:
            self._login()
        except BaseException:
            self.client.shutdown()
            raise

    def __enter__(self) -> ImapSession:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        try:
            self.client.logout()
        except (imaplib.IMAP4.error, OSError):
            self.client.shutdown()

    @property
    def is_exchange(self) -> bool:
        """Whether the server is Microsoft Exchange, as its greeting says."""
        return b"microsoft exchange" in bytes(self.client.welcome).lower()

    def list_folders(self) -> Iterator[tuple[list[str], str, str]]:
        """Yield `(flags, delimiter, name)` of every folder of the server."""
        status, lines = self.client.list()
        if status != "OK":
            raise UploadError(f"cannot list the folders: {_text(lines)}")
        for answer in lines:
            # A name with unusual characters comes as a pair: `... {5}` and the name.
            line: object = answer
            if isinstance(answer, tuple):
                name = quote_imap(answer[1].decode("ascii", errors="replace"))
                line = answer[0].rpartition(b"{")[0] + name.encode()
            if not isinstance(line, bytes):
                continue
            parsed = _parse_list_line(line)
            if parsed is not None:
                yield parsed

    def create(self, name: str) -> None:
        """Create a folder and subscribe to it."""
        quoted = quote_imap(encode_imap_folder(name))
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
            quote_imap(encode_imap_folder(folder)),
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
                self.reconnect()
                status, lines = self.client.append(*arguments)
        except imaplib.IMAP4.error as exc:
            raise UploadError(str(exc)) from exc
        if status != "OK":
            raise UploadError(_text(lines))

    def reconnect(self) -> None:
        """Connect and log in again; no folder is open afterwards."""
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
            " (see docs/online.md)"
        )
    if name.endswith(_MICROSOFT_HOSTS):
        return (
            "; the sign-in must be that of this address, with a file of its own for"
            " each person, and IMAP must be allowed for the mailbox (see"
            " docs/online.md)"
        )
    if token is None and name.endswith(_GOOGLE_HOSTS):
        return (
            "; Gmail needs an app password (Google account > Security >"
            " 2-Step Verification > App passwords), not the account password"
        )
    if token is None and name.endswith(_APPLE_HOSTS):
        return (
            "; iCloud needs an app-specific password (account.apple.com > Sign-In and"
            " Security > App-Specific Passwords), not the account password"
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
            client.starttls(ssl_context=_starttls_context(settings.host))
        return client
    except (OSError, imaplib.IMAP4.error) as exc:
        raise UploadError(f"cannot connect to {settings.host}: {exc}") from exc


def _starttls_context(host: str) -> ssl.SSLContext:
    """Return how to check the certificate of a server.

    A server on this computer, such as Proton Mail Bridge, signs its own. Nothing
    leaves the computer on the way to it, so there is no one to check.
    """
    context = ssl.create_default_context()
    if host.lower() in _THIS_COMPUTER:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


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
    return flags, delimiter, decode_imap_folder(raw_name)


def quote_imap(name: str) -> str:
    """Return a name as a quoted text of the IMAP protocol."""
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
