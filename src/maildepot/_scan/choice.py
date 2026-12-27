"""Choose which mail files to look at: by kind, by size, and by name."""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterable
from dataclasses import dataclass

from maildepot._common.values import check_choice
from maildepot._common.values import full_pattern
from maildepot._common.values import parse_size
from maildepot._common.values import to_texts
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind

__all__ = ["KINDS", "SourceChoice", "choose_sources"]

KINDS = tuple(kind.value for kind in MailboxKind if kind is not MailboxKind.UNKNOWN)


@dataclass(frozen=True)
class SourceChoice:
    """Which mail files to keep of those found.

    `kinds` are values of `MailboxKind`; without any, every kind is kept. Smaller
    files than `min_size` are left out. `names` match the name of a file or a
    directory at any depth, and `paths` the whole path; what is in an excluded
    directory is left out with it.
    """

    kinds: frozenset[str] = frozenset()
    min_size: int = 0
    names: re.Pattern[str] | None = None
    paths: re.Pattern[str] | None = None

    def excludes(self, path: str) -> bool:
        """Return whether a pattern matches the name or the whole of `path`."""
        path = path.rstrip("/").lower()
        if self.names is not None and self.names.match(path.rpartition("/")[2]):
            return True
        return self.paths is not None and self.paths.match(path) is not None

    def keeps(self, source: Mailbox) -> bool:
        """Return whether a source is wanted.

        What cannot be opened to see what it is stays, whatever its kind, since
        it may be the mail that is wanted.
        """
        if source.member is not None and self._excludes_member(source):
            return False
        if source.kind is MailboxKind.UNKNOWN:
            return True
        if self.kinds and source.kind.value not in self.kinds:
            return False
        return source.size is None or source.size >= self.min_size

    def _excludes_member(self, source: Mailbox) -> bool:
        path = source.path
        for index, part in enumerate((source.member or "").strip("/").split("/")):
            path += f"{'/' if index else '!/'}{part}"
            if self.excludes(path):
                return True
        return False


def choose_sources(
    kinds: str | Iterable[str] = (),
    min_size: int | str | None = None,
    exclude: str | Iterable[str] = (),
) -> SourceChoice:
    """Return the choice for the values a caller gives.

    A pattern has `*`, `?` and `[...]`, and ignores case. One without a slash
    matches names, such as `node_modules` or `*.bak`, and one with a slash the
    whole path, such as `D:/Windows` or `*/Temp/*`. Raises `ConfigError` for a
    kind that does not exist.
    """
    wanted: set[str] = set()
    for kind in to_texts(kinds, "kinds"):
        for name in kind.lower().split(","):
            check_choice(name.strip(), KINDS, "kind")
            wanted.add(name.strip())
    names: list[str] = []
    paths: list[str] = []
    for pattern in to_texts(exclude, "exclude"):
        # Windows paths are typed with backslashes.
        pattern = pattern.replace("\\", "/").rstrip("/")
        if "/" in pattern:
            paths.append(pattern.lower())
            paths.append(full_pattern(pattern).lower())
        elif pattern:
            names.append(pattern.lower())
    return SourceChoice(
        kinds=frozenset(wanted),
        min_size=0 if min_size is None else parse_size(min_size),
        names=_any_of(names),
        paths=_any_of(paths),
    )


def _any_of(patterns: list[str]) -> re.Pattern[str] | None:
    if not patterns:
        return None
    expressions: list[str] = []
    for pattern in patterns:
        expressions.append(fnmatch.translate(pattern))
    return re.compile("|".join(expressions))
