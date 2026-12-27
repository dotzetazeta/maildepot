"""A small IMAP server for tests: it keeps emails, and can misbehave on purpose."""

from __future__ import annotations

import base64
import re
import socketserver
import threading
from collections.abc import Callable
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field

_FETCH_ITEMS = re.compile(rb"BODY\.PEEK\[[^\]]*\]|[A-Z0-9.-]+")


@dataclass
class ServerEmail:
    uid: int
    data: bytes
    flags: set[str] = field(default_factory=set)
    labels: tuple[str, ...] = ()


@dataclass
class ServerFolder:
    flags: str = ""
    validity: int = 1
    next_uid: int = 1
    emails: dict[int, ServerEmail] = field(default_factory=dict)

    def add(
        self, data: bytes, *, flags: tuple[str, ...] = (), labels: tuple[str, ...] = ()
    ) -> int:
        """Put an email in the folder and return its UID."""
        uid = self.next_uid
        self.next_uid += 1
        wire = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        self.emails[uid] = ServerEmail(uid, wire, set(flags), labels)
        return uid


class MailServer:
    """What the server holds, what it was asked, and how it misbehaves."""

    def __init__(self) -> None:
        self.folders = {
            "INBOX": ServerFolder(),
            "Sent": ServerFolder("\\Sent"),
            "Trash": ServerFolder("\\Trash"),
            "Spam": ServerFolder("\\Junk"),
        }
        self.capabilities = "IMAP4rev1 MOVE UIDPLUS"
        self.password = "app password"
        self.greeting = "ready"
        self.tokens = {f"access-{number}" for number in range(1, 9)}
        self.commands: list[str] = []
        self.port = 0
        # Close the connection when a command starts like this; each counts once.
        self.drop_at: list[str] = []
        # Do it, but close the connection before saying so.
        self.drop_after: list[str] = []
        self.empty_bodies: set[int] = set()
        self.refuse: set[str] = set()
        # Called before each command, to change something in the middle of a run.
        self.before: Callable[[str], None] | None = None

    @property
    def inbox(self) -> ServerFolder:
        return self.folders["INBOX"]

    def use_gmail(self) -> ServerFolder:
        """Become Gmail, and return All Mail."""
        self.capabilities = "IMAP4rev1 MOVE UIDPLUS X-GM-EXT-1"
        self.folders = {
            "INBOX": ServerFolder(),
            "[Gmail]/All Mail": ServerFolder("\\All"),
            "[Gmail]/Trash": ServerFolder("\\Trash"),
            "[Gmail]/Spam": ServerFolder("\\Junk"),
            "[Gmail]/Starred": ServerFolder("\\Flagged"),
        }
        return self.folders["[Gmail]/All Mail"]

    def asked(self, start: str) -> list[str]:
        """Return the commands that start like this."""
        return [command for command in self.commands if command.startswith(start)]


class _Handler(socketserver.StreamRequestHandler):
    server: _TcpServer
    disable_nagle_algorithm = True

    def handle(self) -> None:
        self.folder: ServerFolder | None = None
        state = self.server.state
        self.send(f"* OK {state.greeting}")
        while True:
            line = self.rfile.readline()
            if not line:
                return
            tag, _, rest = line.decode().rstrip("\r\n").partition(" ")
            state.commands.append(rest)
            if state.before is not None:
                state.before(rest)
            if self.is_listed(state.drop_at, rest):
                return
            drops = self.is_listed(state.drop_after, rest)
            answer = self.answer(rest)
            if drops:
                return
            self.send(f"{tag} {answer}")
            if rest == "LOGOUT":
                return

    def is_listed(self, starts: list[str], command: str) -> bool:
        for start in starts:
            if command.startswith(start):
                starts.remove(start)
                return True
        return False

    def send(self, text: str) -> None:
        self.wfile.write(text.encode() + b"\r\n")

    def answer(self, command: str) -> str:
        state = self.server.state
        name, _, rest = command.partition(" ")
        if name == "UID":
            name, _, rest = rest.partition(" ")
        if name in state.refuse:
            return f"NO {name} refused"
        if name == "CAPABILITY":
            self.send(f"* CAPABILITY {state.capabilities}")
        elif name == "LOGIN" and not rest.endswith(f'"{state.password}"'):
            return "NO [AUTHENTICATIONFAILED] Invalid credentials"
        elif name == "AUTHENTICATE":
            return self.sign_in()
        elif name == "LIST":
            for folder, content in state.folders.items():
                self.send(f'* LIST ({content.flags}) "/" "{folder}"')
        elif name in ("SELECT", "EXAMINE"):
            self.folder = state.folders.get(rest.strip('"'))
            if self.folder is None:
                return "NO no such folder"
            self.send(f"* {len(self.folder.emails)} EXISTS")
            self.send(f"* OK [UIDVALIDITY {self.folder.validity}] valid")
        elif name in ("FETCH", "MOVE", "COPY", "STORE", "EXPUNGE"):
            self.change_or_fetch(name, rest)
        elif name == "LOGOUT":
            self.send("* BYE")
        return "OK done"

    def sign_in(self) -> str:
        """Accept a token of Microsoft as its server does, for one address."""
        self.send("+ ")
        text = base64.b64decode(self.rfile.readline()).decode()
        user, _, token = text.rstrip("\x01").partition("\x01auth=Bearer ")
        if token in self.server.state.tokens and user == "user=emma@company.example":
            return "OK done"
        return "NO AUTHENTICATE failed."

    def change_or_fetch(self, name: str, rest: str) -> None:
        assert self.folder is not None
        numbers, _, arguments = rest.partition(" ")
        chosen = self.chosen(numbers)
        for email in chosen:
            if name == "FETCH":
                self.fetch(email, arguments)
            if name in ("MOVE", "COPY"):
                target = self.server.state.folders[arguments.strip('"')]
                target.add(email.data, flags=tuple(email.flags))
            if name == "STORE":
                email.flags.add("\\Deleted")
            if name == "MOVE" or (name == "EXPUNGE" and "\\Deleted" in email.flags):
                del self.folder.emails[email.uid]
                self.send("* 1 EXPUNGE")

    def chosen(self, numbers: str) -> list[ServerEmail]:
        assert self.folder is not None
        uids = sorted(self.folder.emails)
        found: set[int] = set()
        for part in numbers.split(","):
            first, _, last = part.partition(":")
            start = int(first)
            if last == "*":
                # As the standard says: the range always has the last email.
                end = max(uids, default=0)
                start = min(start, end)
            else:
                end = int(last or first)
            found.update(uid for uid in uids if start <= uid <= end)
        return [self.folder.emails[uid] for uid in sorted(found)]

    def fetch(self, email: ServerEmail, wanted: str) -> None:
        state = self.server.state
        pieces: list[bytes] = []
        for item in _FETCH_ITEMS.findall(wanted.encode()):
            if item == b"UID":
                pieces.append(b"UID %d" % email.uid)
            elif item == b"FLAGS":
                pieces.append(b"FLAGS (%s)" % " ".join(sorted(email.flags)).encode())
            elif item == b"INTERNALDATE":
                pieces.append(b'INTERNALDATE "05-Mar-2019 10:00:00 +0000"')
            elif item == b"RFC822.SIZE":
                pieces.append(b"RFC822.SIZE %d" % len(email.data))
            elif item == b"X-GM-LABELS":
                labels: list[str] = []
                for label in email.labels:
                    labels.append('"' + label.replace("\\", "\\\\") + '"')
                pieces.append(b"X-GM-LABELS (%s)" % " ".join(labels).encode())
            elif item == b"BODY.PEEK[]":
                data = b"" if email.uid in state.empty_bodies else email.data
                pieces.append(b"BODY[] {%d}\r\n%s" % (len(data), data))
            elif item.startswith(b"BODY.PEEK[HEADER"):
                lines = [
                    line
                    for line in email.data.split(b"\r\n\r\n")[0].split(b"\r\n")
                    if line.lower().startswith(b"message-id:")
                ]
                data = b"\r\n".join([*lines, b"", b""])
                name = b"BODY[HEADER.FIELDS (MESSAGE-ID)]"
                pieces.append(b"%s {%d}\r\n%s" % (name, len(data), data))
        self.wfile.write(b"* 1 FETCH (" + b" ".join(pieces) + b")\r\n")


class _TcpServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    state: MailServer


@contextmanager
def running_server() -> Iterator[MailServer]:
    """Run a server at 127.0.0.1 for the duration of the block."""
    server = _TcpServer(("127.0.0.1", 0), _Handler)
    server.state = MailServer()
    server.state.port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield server.state
    finally:
        server.shutdown()
        server.server_close()
