"""Take apart what an IMAP server answers to `FETCH`.

`imaplib` returns the answers as it reads them: lines, and pairs of a line and the
bytes that the line announced with `{size}`. This module makes one dictionary of
each email from them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from collections.abc import Iterator

__all__ = ["Value", "parse_fetch"]

# A text, a list of values, or `None` for NIL.
Value = bytes | list["Value"] | None

_START = re.compile(rb"^\d+ (?:FETCH )?\(")
_SIZE_AT_END = re.compile(rb"\{\d+\}$")
_ATOM = re.compile(rb"(?:[^\s()\"\[\]]|\[[^\]]*\]|\])+")
_ESCAPED = re.compile(rb"\\(.)")


def parse_fetch(lines: Iterable[object]) -> Iterator[dict[str, Value]]:
    """Yield the items of each email, such as `{"UID": b"5", "FLAGS": [...]}`.

    The names are in capitals. An answer that cannot be understood is left out.
    """
    for tokens in _answers(lines):
        values = _nested(tokens)
        if not values or not isinstance(values[0], list):
            continue
        items: dict[str, Value] = {}
        pairs = values[0]
        for name, value in zip(pairs[::2], pairs[1::2], strict=False):
            if isinstance(name, bytes):
                items[name.decode("ascii", errors="replace").upper()] = value
        yield items


def _answers(lines: Iterable[object]) -> Iterator[list[tuple[str, bytes]]]:
    """Yield the tokens of each answer, which may go on over several lines."""
    tokens: list[tuple[str, bytes]] = []
    depth = 0
    for line in lines:
        if isinstance(line, tuple):
            head, literal = bytes(line[0]), bytes(line[1])
        elif isinstance(line, bytes):
            head, literal = line, None
        else:
            continue
        if depth == 0:
            start = _START.match(head)
            if start is None:
                continue
            tokens = []
            head = head[start.end() - 1 :]
        if literal is not None:
            head = _SIZE_AT_END.sub(b"", head)
        for token in _tokens(head):
            tokens.append(token)
            depth += {"(": 1, ")": -1}.get(token[0], 0)
        if literal is not None:
            tokens.append(("text", literal))
        if depth <= 0:
            depth = 0
            yield tokens


def _tokens(line: bytes) -> Iterator[tuple[str, bytes]]:
    """Yield `(kind, value)`: a parenthesis, an atom, or a quoted text."""
    position = 0
    while position < len(line):
        character = line[position : position + 1]
        if character in (b"(", b")"):
            yield character.decode(), b""
            position += 1
        elif character == b'"':
            end = position + 1
            while end < len(line) and line[end : end + 1] != b'"':
                end += 2 if line[end : end + 1] == b"\\" else 1
            yield "text", _ESCAPED.sub(rb"\1", line[position + 1 : end])
            position = end + 1
        else:
            atom = _ATOM.match(line, position)
            if atom is None:
                position += 1
                continue
            yield "atom", atom.group()
            position = atom.end()


def _nested(tokens: list[tuple[str, bytes]]) -> list[Value]:
    """Return the values with a list for each pair of parentheses."""
    top: list[Value] = []
    open_lists: list[list[Value]] = [top]
    for kind, value in tokens:
        if kind == "(":
            inner: list[Value] = []
            open_lists[-1].append(inner)
            open_lists.append(inner)
        elif kind == ")":
            if len(open_lists) > 1:
                open_lists.pop()
        elif kind == "atom" and value.upper() == b"NIL":
            open_lists[-1].append(None)
        else:
            open_lists[-1].append(value)
    return top
