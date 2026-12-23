"""`export` and `save_attachments`: write found emails, or their files, to disk."""

from __future__ import annotations

import datetime
import os
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from crawler.tools import atomic_path

from maildepot._email import Email
from maildepot._email import found_message
from maildepot._exceptions import ConfigError
from maildepot._exceptions import ExportError
from maildepot._exceptions import IncompleteError
from maildepot._export import MANIFEST_NAME
from maildepot._export import AttachmentStore
from maildepot._export import Exporter
from maildepot._export import ExportFormat
from maildepot._export import Renderer
from maildepot._find import FoundMessage
from maildepot._searching import Texts
from maildepot._values import to_texts

__all__ = ["ZipTarget", "export", "is_zip_name", "output_folder", "save_attachments"]

PathLike = str | os.PathLike[str]

# The date of files in a zip whose email has none, and the oldest one possible.
_ZIP_EPOCH = datetime.datetime(1980, 1, 1)
_LAST_ZIP_YEAR = 2107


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


class ZipTarget:
    """A folder to write to, whose files may go into a zip file afterwards."""

    def __init__(self, folder: Path, zip_path: Path | None) -> None:
        self.folder = folder
        self.zip_path = zip_path
        self._dates: dict[Path, datetime.datetime] = {}

    def date_files(self, path: Path, found: FoundMessage) -> None:
        """Remember when the email of a file was sent, as the date in the zip."""
        if self.zip_path is not None and found.date is not None:
            self._dates.setdefault(path, found.date)

    def places(self, files: list[Path]) -> list[Path]:
        """Return where files are, or will be in the zip file."""
        if self.zip_path is None:
            return list(files)
        places: list[Path] = []
        for path in files:
            places.append(self.zip_path / path.relative_to(self.folder))
        return places

    def pack(self) -> None:
        """Write the zip file, unless there is nothing to put in it."""
        assert self.zip_path is not None
        files = [path for path in sorted(self.folder.rglob("*")) if path.is_file()]
        if not files or files == [self.folder / MANIFEST_NAME]:
            return
        with (
            atomic_path(self.zip_path) as temporary,
            zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive,
        ):
            for path in files:
                self._pack_file(archive, path)

    def _pack_file(self, archive: zipfile.ZipFile, path: Path) -> None:
        # Attachments beside an email have no date of their own.
        moment = self._dates.get(path, _ZIP_EPOCH).replace(tzinfo=None)
        if not _ZIP_EPOCH.year <= moment.year <= _LAST_ZIP_YEAR:
            moment = _ZIP_EPOCH
        name = path.relative_to(self.folder).as_posix()
        info = zipfile.ZipInfo(name, moment.timetuple()[:6])
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        with path.open("rb") as source, archive.open(info, "w") as target:
            shutil.copyfileobj(source, target)


def is_zip_name(path: PathLike) -> bool:
    """Return whether output to `path` goes into one zip file."""
    return Path(path).suffix.lower() == ".zip"


@contextmanager
def output_folder(to: PathLike, *, dry_run: bool) -> Iterator[ZipTarget]:
    """Give the folder to write to; with a `.zip` name, pack it at the end."""
    path = Path(to)
    if not is_zip_name(path):
        yield ZipTarget(path, None)
        return
    if path.exists():
        raise ExportError(f"{path} exists; choose another name or delete it first")
    if dry_run:
        yield ZipTarget(path.with_suffix(""), path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # Beside the zip file, where there is room for it.
    with tempfile.TemporaryDirectory(
        prefix=".maildepot-", dir=path.parent
    ) as temporary:
        target = ZipTarget(Path(temporary), path)
        yield target
        target.pack()
