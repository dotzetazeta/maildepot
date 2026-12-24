"""`export` and `save_attachments`: write found emails, or their files, to disk."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Iterable
from pathlib import Path

from maildepot._common.values import PathLike
from maildepot._common.values import to_texts
from maildepot._exceptions import ConfigError
from maildepot._exceptions import IncompleteError
from maildepot._export.attachments import AttachmentStore
from maildepot._export.emails import Exporter
from maildepot._export.emails import ExportFormat
from maildepot._export.emails import Renderer
from maildepot._export.zip_target import output_folder
from maildepot._search.email import Email
from maildepot._search.email import found_message
from maildepot._search.message import FoundMessage
from maildepot._search.searchable import Texts

__all__ = [
    "export",
    "save_attachments",
]


def export(
    emails: Email | Iterable[Email],
    to: PathLike,
    format: ExportFormat = "eml",
    *,
    attachments: bool = False,
    flat: bool = False,
    renderer: Renderer = "text",
    browser: str | None = None,
    pdf_font: str | None = None,
    remote_content: bool = False,
    fallback_charset: str | None = None,
    dry_run: bool = False,
) -> list[Path]:
    """Write emails to the folder `to`, or into one zip file such as `mail.zip`.

    ::

        export(mail.find(sender="bank"), "D:/Found", "pdf")

    `format` is `"eml"` (the email byte for byte), `"mbox"` (one file per
    folder), `"txt"`, `"md"`, `"html"` (the email as it looks), `"pdf"` or
    `"png"`. The files are sorted into folders by account and folder, unless
    `flat`. `attachments` saves the attachments of each email next to it.
    Nothing is overwritten: a file whose name is taken gets a number, and a zip
    file that exists raises `ExportError`. Without any email no zip file is
    made.

    `renderer` makes PDF and PNG files: `"text"` (the text, with the images
    below), `"browser"` (as on screen, by Edge or Chrome; `browser` names one)
    or `"xhtml2pdf"`. Each needs an extra, such as `maildepot[pdf]`. `pdf_font`
    is a TrueType font file for the ones without a browser. `remote_content`
    loads images from the internet, which tells the senders that somebody
    opened the email. `dry_run` returns the names and writes nothing.

    Returns the files written; for a zip file, their places in it. When the
    search could not read a mailbox, its `IncompleteError` comes after
    everything else is written, and its `done` is this list.
    """
    with output_folder(to, dry_run=dry_run) as target:
        exporter = Exporter(
            target.folder,
            format,
            flat=flat,
            save_attachments=attachments,
            pdf_font=pdf_font,
            renderer=renderer,
            browser=browser,
            remote_content=remote_content,
            fallback_charset=fallback_charset,
            dry_run=dry_run,
        )

        def add(found: FoundMessage) -> None:
            target.date_files(exporter.add(found), found)

        try:
            failed = _add_all(emails, add)
        finally:
            exporter.close()
        files = target.places(exporter.files)
    if failed:
        raise IncompleteError(files, failed)
    return files


def save_attachments(
    emails: Email | Iterable[Email],
    to: PathLike,
    *,
    names: Texts = (),
    subfolder: str = "",
    csv_encoding: str = "utf-8-sig",
    fallback_charset: str | None = None,
    dry_run: bool = False,
) -> list[Path]:
    """Save the files attached to emails to the folder `to`, or into one zip file.

    ::

        invoices = mail.find(attachment="*.pdf")
        save_attachments(invoices, "D:/Invoices", names="*.pdf", subfolder="{year}")

    `names`, such as `"*.pdf"`, are patterns of the files wanted. `subfolder`
    sorts them, such as `"{year}/{sender}"`; it can name `{year}`, `{month}`,
    `{sender}` and `{account}`. The same file is saved once per folder, however
    many emails have it, and `manifest.csv` lists where each was attached.
    Saving to the same folder again adds what is new.

    Returns the files saved, as `export` does.
    """
    with output_folder(to, dry_run=dry_run) as target:
        store = AttachmentStore(
            target.folder,
            names=to_texts(names, "names"),
            subfolder=subfolder,
            csv_encoding=csv_encoding,
            dry_run=dry_run,
        )

        def add(found: FoundMessage) -> None:
            before = len(store.paths)
            store.add_all(found, fallback_charset)
            for path in store.paths[before:]:
                target.date_files(path, found)

        try:
            failed = _add_all(emails, add)
        finally:
            store.close()
        files = target.places(store.paths)
    if failed:
        raise IncompleteError(files, failed)
    return files


def _add_all(
    emails: Email | Iterable[Email], add: Callable[[FoundMessage], None]
) -> dict[str, str]:
    """Give each email to `add`; return the mailboxes the search could not read."""
    if isinstance(emails, Email):
        emails = [emails]
    failed: dict[str, str] = {}
    waiting: list[Email] = []
    try:
        for email in emails:
            if not isinstance(email, Email):
                raise ConfigError(f"not an email: {email!r}; give what find() returned")
            if email.is_loaded:
                add(found_message(email))
            else:
                waiting.append(email)
    except IncompleteError as exc:
        failed = exc.failed
    # Emails from an index are read in the order their mailboxes hold them.
    waiting.sort(key=_place_of)
    for email in waiting:
        found = found_message(email)
        add(found)
        found.data = b""
    return failed


def _place_of(email: Email) -> tuple[str, int]:
    found = email._found
    return found.source.location, found.number
