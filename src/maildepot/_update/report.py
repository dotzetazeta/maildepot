"""What an update did."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field

__all__ = ["SourceUpdate", "UpdateReport"]


@dataclass
class SourceUpdate:
    """What an update found in one place.

    `name` is the path, or the login of an online account. `added` counts the new
    emails. `waiting` are emails online that a later run downloads, because the server
    allows only so much in a day. `error` says why the place could not be read, and
    `unreadable` counts single emails that could not.
    """

    name: str
    added: int = 0
    waiting: int = 0
    unreadable: int = 0
    is_online: bool = False
    error: str | None = None


@dataclass
class UpdateReport:
    """The result of an update: one `SourceUpdate` for each place.

    `problems` lists files of the mail home that are not as they were just written.
    """

    destination: str
    dry_run: bool
    sources: list[SourceUpdate] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def added(self) -> int:
        """The new emails, or with `dry_run` how many there would be."""
        total = 0
        for source in self.sources:
            total += source.added
        return total

    @property
    def failures(self) -> dict[str, str]:
        """What could not be read, or is wrong, with the reason."""
        failed: dict[str, str] = {}
        for source in self.sources:
            if source.error is not None:
                failed[source.name] = source.error
            elif source.unreadable:
                failed[source.name] = f"{source.unreadable:,} emails cannot be read"
        for problem in self.problems:
            path, _, detail = problem.partition(": ")
            failed[path] = detail
        return failed
