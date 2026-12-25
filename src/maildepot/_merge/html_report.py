"""Write the HTML report of a mail home.

`report.html` sums up the whole tree, over every run that added to it: the
messages per account, folder and year, the top senders of each account, the
largest messages and every source with what was done with it. It is one file
with no scripts, so it opens in any browser, also offline.
"""

from __future__ import annotations

import html
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from crawler.tools import atomic_path

from maildepot._merge.state import MergeState
from maildepot._version import __version__

if TYPE_CHECKING:
    from maildepot._merge.results import MergeReport

__all__ = ["write_html_report"]

_TOP_SENDERS = 15
_STYLE = """
:root { color-scheme: light dark; --line: #8884; --muted: #888; }
body { font: 14px/1.45 system-ui, sans-serif; margin: 2rem auto; max-width: 70rem;
       padding: 0 1rem; }
h1 { font-size: 1.5rem; } h2 { font-size: 1.2rem; margin-top: 2rem; }
h3 { font-size: 1rem; margin-top: 1.5rem; }
table { border-collapse: collapse; width: 100%; margin: .5rem 0 1rem; }
th, td { border-bottom: 1px solid var(--line); padding: .25rem .5rem;
         text-align: left; vertical-align: top; }
td.number, th.number { text-align: right; font-variant-numeric: tabular-nums; }
.muted { color: var(--muted); }
.cards { display: flex; flex-wrap: wrap; gap: .75rem; }
.card { border: 1px solid var(--line); border-radius: .5rem; padding: .5rem .9rem; }
.card b { display: block; font-size: 1.3rem; }
"""


def write_html_report(path: Path, report: MergeReport, state: MergeState) -> None:
    """Write `report.html` for the mail home that `state` describes."""
    parts: list[str] = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>maildepot report</title>",
        f"<style>{_STYLE}</style></head><body>",
        "<h1>Merged mail</h1>",
        f'<p class="muted">{_text(report.destination)} - maildepot {__version__}</p>',
    ]
    parts.extend(_summary_cards(report))
    folder_rows = list(state.folder_stats())
    parts.extend(_accounts_section(folder_rows, report, state))
    parts.extend(_largest_section(state))
    parts.extend(_sources_section(state))
    parts.append("</body></html>")
    with atomic_path(path) as temporary:
        temporary.write_text("\n".join(parts) + "\n", encoding="utf-8")


def _summary_cards(report: MergeReport) -> list[str]:
    cards = [
        ("Messages read", report.messages),
        ("Written", report.written),
        ("New in this run", report.added),
        ("Duplicates left out", report.duplicates),
        ("Other items kept", sum(report.items.values())),
        ("Errors", report.errors),
        ("With lost content", report.issues),
        ("Archives not opened", len(report.not_opened)),
    ]
    lines = ["<h2>This run</h2>", '<div class="cards">']
    for label, value in cards:
        lines.append(f'<div class="card"><b>{value:,}</b>{_text(label)}</div>')
    lines.append("</div>")
    return lines


def _accounts_section(
    rows: list[tuple[str, str, str, int, int]],
    report: MergeReport,
    state: MergeState,
) -> list[str]:
    accounts: dict[str, list[tuple[str, str, int, int]]] = {}
    for account, folder, year, messages, size in rows:
        accounts.setdefault(account, []).append((folder, year, messages, size))
    lines = ["<h2>Accounts</h2>"]
    if not accounts:
        lines.append('<p class="muted">No mail written yet.</p>')
    for account, folders in accounts.items():
        total = 0
        for _folder, _year, messages, _size in folders:
            total += messages
        lines.append(f"<h3>{_text(account)} ({total:,} messages)</h3>")
        address = report.addresses.get(account)
        if address is not None:
            basis = report.address_bases.get(account, "")
            aliases = ", ".join(report.address_aliases.get(account, []))
            note = f"Address {address} (from {basis} mail)"
            if aliases:
                note += f"; also {aliases}"
            lines.append(f'<p class="muted">{_text(note)}</p>')
        lines.extend(
            _table(
                ["Folder", "Year", "Messages", "Size"],
                _folder_cells(folders),
                numbers={2, 3},
            )
        )
        senders = state.top_senders(account, _TOP_SENDERS)
        if senders:
            sender_rows: list[list[str]] = []
            for sender, messages in senders:
                sender_rows.append([sender, f"{messages:,}"])
            lines.append("<p>Top senders</p>")
            lines.extend(_table(["Sender", "Messages"], sender_rows, numbers={1}))
    return lines


def _folder_cells(folders: Iterable[tuple[str, str, int, int]]) -> list[list[str]]:
    rows: list[list[str]] = []
    for folder, year, messages, size in folders:
        rows.append([folder, year, f"{messages:,}", _size(size)])
    return rows


def _largest_section(state: MergeState) -> list[str]:
    rows: list[list[str]] = []
    for account, folder, subject, sender, year, size in state.largest_messages():
        rows.append([_size(size), account, folder, year, sender, subject])
    if not rows:
        return []
    lines = ["<h2>Largest messages</h2>"]
    lines.extend(
        _table(
            ["Size", "Account", "Folder", "Year", "From", "Subject"],
            rows,
            numbers={0},
        )
    )
    return lines


def _sources_section(state: MergeState) -> list[str]:
    rows: list[list[str]] = []
    for record in state.sources():
        rows.append(
            [
                record.source.location,
                record.source.account,
                record.status,
                f"{record.messages:,}",
                f"{record.written:,}",
                f"{record.duplicates:,}",
                f"{record.items:,}",
                f"{record.errors:,}",
                record.error or "",
            ]
        )
    lines = ["<h2>Sources</h2>"]
    lines.extend(
        _table(
            [
                "Source",
                "Account",
                "Status",
                "Read",
                "Written",
                "Duplicates",
                "Items",
                "Errors",
                "Error",
            ],
            rows,
            numbers={3, 4, 5, 6, 7},
        )
    )
    return lines


def _table(
    headers: list[str], rows: list[list[str]], *, numbers: set[int]
) -> list[str]:
    lines = ["<table><thead><tr>"]
    for index, header in enumerate(headers):
        lines.append(f"<th{_number_class(index, numbers)}>{_text(header)}</th>")
    lines.append("</tr></thead><tbody>")
    for row in rows:
        cells: list[str] = []
        for index, value in enumerate(row):
            cells.append(f"<td{_number_class(index, numbers)}>{_text(value)}</td>")
        lines.append("<tr>" + "".join(cells) + "</tr>")
    lines.append("</tbody></table>")
    return lines


def _number_class(index: int, numbers: set[int]) -> str:
    if index in numbers:
        return ' class="number"'
    return ""


def _text(value: str) -> str:
    return html.escape(value, quote=True)


def _size(size: int) -> str:
    if size >= 1024 * 1024 * 1024:
        return f"{size / (1024 * 1024 * 1024):.1f} GB"
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} B"
