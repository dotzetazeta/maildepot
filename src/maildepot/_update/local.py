"""Look again at the directories and files that a mail home was made from."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from maildepot._common.values import full_path
from maildepot._merge.options import MergeOptions
from maildepot._merge.results import MergeReport
from maildepot._merge.run import merge_mailboxes
from maildepot._scan.search import MailSearch
from maildepot._scan.search import find_mail_files
from maildepot._update.report import SourceUpdate

__all__ = ["update_places"]

NOT_THERE = "not there; connect the disk, or forget the place with --remove-source"


def update_places(
    home: Path,
    searches: Sequence[MailSearch],
    options: MergeOptions,
    *,
    dry_run: bool,
    accept_changes: bool,
    show_progress: bool,
) -> list[SourceUpdate]:
    """Merge what is new in these places; return what each of them gave."""
    updates: dict[str, SourceUpdate] = {}
    reachable: list[MailSearch] = []
    for search in searches:
        paths: list[str] = []
        for path in search.paths:
            updates[path] = SourceUpdate(path)
            if Path(path).exists():
                paths.append(path)
            else:
                updates[path].error = NOT_THERE
        reachable.append(replace(search, paths=tuple(paths)))
    found = find_mail_files(reachable, show_progress=show_progress)
    report = merge_mailboxes(
        found.sources,
        home,
        options,
        dry_run=dry_run,
        accept_changes=accept_changes,
        not_opened=found.not_opened,
        show_progress=show_progress,
    )
    _count(report, updates)
    return list(updates.values())


def _count(report: MergeReport, updates: dict[str, SourceUpdate]) -> None:
    for result in report.results:
        update = _place_of(full_path(result.source.path).as_posix(), updates)
        if update is None:
            continue
        if result.status == "merged":
            update.added += result.written
            update.unreadable += result.errors
        elif result.status == "failed":
            update.error = f"{result.source.location}: {result.error}"


def _place_of(path: str, updates: dict[str, SourceUpdate]) -> SourceUpdate | None:
    """Return the innermost place that a mail file is in."""
    best: SourceUpdate | None = None
    for name, update in updates.items():
        is_inside = path == name or path.startswith(f"{name.rstrip('/')}/")
        if is_inside and (best is None or len(name) > len(best.name)):
            best = update
    return best
