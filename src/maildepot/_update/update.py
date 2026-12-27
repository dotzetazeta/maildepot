"""Bring a mail home up to date with everything it was made from."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._merge.places import home_state
from maildepot._merge.places import make_home
from maildepot._merge.places import options_of
from maildepot._merge.places import searches_of
from maildepot._merge.verify import verify_files
from maildepot._update.local import update_places
from maildepot._update.logins import Passwords
from maildepot._update.online import OnlineOptions
from maildepot._update.online import update_login
from maildepot._update.online_state import OnlineState
from maildepot._update.report import UpdateReport

__all__ = ["UpdateOptions", "update_home"]


@dataclass(frozen=True)
class UpdateOptions:
    """How to update.

    `online` is false to look only at disks. `max_per_day` limits the bytes downloaded
    from one account in 24 hours; without it, only Gmail has a limit.
    """

    dry_run: bool = False
    online: bool = True
    accept_changes: bool = False
    max_per_day: int | None = None
    workers: int = 1
    fallback_charset: str | None = None
    show_progress: bool = False
    passwords: Passwords = field(default_factory=Passwords)


def update_home(home: PathLike, options: UpdateOptions) -> UpdateReport:
    """Add what is new in the places and online accounts of a mail home.

    Nothing is ever removed from the mail home, and nothing is changed online. What one
    source does not give, the others still do: see `failures` of the report. Raises
    `DestinationError` if there is no mail home, or if a mail program changed it since
    the last merge, unless `accept_changes`.
    """
    root = full_path(home)
    report = UpdateReport(root.as_posix(), options.dry_run)
    if OnlineState.exists(root):
        # An account was added before, with 2.2 or into a directory without a merge.
        make_home(root)
    with home_state(root) as state:
        searches = searches_of(state)
        merge_options = options_of(
            state, workers=options.workers, fallback_charset=options.fallback_charset
        )
        before = _sizes(root)
    report.sources = update_places(
        root,
        searches,
        merge_options,
        dry_run=options.dry_run,
        accept_changes=options.accept_changes,
        show_progress=options.show_progress,
    )
    if options.online and OnlineState.exists(root):
        online_options = OnlineOptions(
            merge_options,
            options.passwords,
            max_per_day=options.max_per_day,
            dry_run=options.dry_run,
            show_progress=options.show_progress,
        )
        with OnlineState(root) as online:
            for login in online.logins():
                update = update_login(root, login, online, online_options)
                report.sources.append(update)
    if not options.dry_run:
        report.problems = _check(root, before)
    return report


def _sizes(root: Path) -> dict[str, int]:
    """Return the size of every mail file of the mail home, as the state has it."""
    sizes: dict[str, int] = {}
    with home_state(root) as state:
        for record in state.files():
            if record.key is not None:
                sizes[record.path] = record.size
    return sizes


def _check(root: Path, before: dict[str, int]) -> list[str]:
    """Read again the mail files that were written, and return what is wrong."""
    changed: set[str] = set()
    for path, size in _sizes(root).items():
        if before.get(path) != size:
            changed.add(path)
    problems: list[str] = []
    for problem in verify_files(root, changed).problems:
        problems.append(f"{problem.path}: {problem.detail}")
    return problems
