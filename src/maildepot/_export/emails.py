"""Write found messages out as .eml, mbox, text, Markdown, HTML, PDF or PNG files.

`Exporter` takes `FoundMessage` objects one at a time. Files go below the
export directory in `<account>/<folder>/` (or all in one directory with
`flat`), named by date and subject, such as `2019-03-05 1000 Quarterly
report.eml`, with `-01`, `-02` added when a name is taken. Attachments can be
saved too: next to each message, or once per content in one directory with
a `manifest.csv`.

HTML, PDF and PNG files show the email as it was written, with its images;
images shown inside the body are not listed or saved again as attachments.
PDF and PNG files are made by one of `RENDERERS`: `text` (fpdf2, the body as
text with its images below), `browser` (Edge, Chrome or Chromium through
Playwright, as on screen) or `xhtml2pdf` (no browser, simpler layout).
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import IO
from typing import TYPE_CHECKING
from typing import Literal

from crawler.names import UniqueNames
from crawler.names import safe_filename
from crawler.tools import atomic_path

from maildepot._common.values import full_path
from maildepot._exceptions import ExportError
from maildepot._export.render import RENDERERS
from maildepot._export.render import BrowserRenderer
from maildepot._export.render import MessageBody
from maildepot._export.render import XhtmlRenderer
from maildepot._export.render import message_body
from maildepot._export.render import message_page
from maildepot._export.render import pdf_to_png
from maildepot._messages.duplicates import parse_message
from maildepot._messages.folder_names import folder_file_path
from maildepot._messages.mbox import format_from_line
from maildepot._messages.mbox import quote_from_lines
from maildepot._messages.text import AttachmentInfo
from maildepot._messages.text import body_text
from maildepot._messages.text import iter_attachments
from maildepot._search.message import FoundMessage

if TYPE_CHECKING:
    pass
from maildepot._export.attachments import ATTACHMENT_NAME_LENGTH
from maildepot._export.documents import header_lines
from maildepot._export.documents import markdown_document
from maildepot._export.documents import not_shown
from maildepot._export.documents import text_document
from maildepot._export.pdf import find_pdf_font
from maildepot._export.pdf import require_fpdf
from maildepot._export.pdf import require_pdfium
from maildepot._export.pdf import text_pdf

__all__ = [
    "EXPORT_FORMATS",
    "ExportFormat",
    "Exporter",
    "Renderer",
]

ExportFormat = Literal["eml", "mbox", "txt", "md", "html", "pdf", "png"]
EXPORT_FORMATS: tuple[ExportFormat, ...] = (
    "eml",
    "mbox",
    "txt",
    "md",
    "html",
    "pdf",
    "png",
)
Renderer = Literal["text", "browser", "xhtml2pdf"]
# The formats that show the images of the body, which are then no attachments.
_PAGE_FORMATS = frozenset({"eml", "html", "pdf", "png"})
_NAME_LENGTH = 100
_MAX_OPEN_FILES = 64


class Exporter:
    """Write found messages to `directory` in one of `EXPORT_FORMATS`.

    `eml` files are the messages byte for byte. `mbox` writes one mbox file
    per account and folder, with a number in its name when there is such a file
    already. `txt` and `md` hold the headers, the body as text
    and the list of attachments. `html` is a page that shows the email as it
    was written, its images inside, and needs nothing else to open. `pdf` and
    `png` are made by `renderer`:

    - `text` (default): PDF with fpdf2 (the `pdf` extra), the body as text in
      `pdf_font` (default: `find_pdf_font()`), the images of the body below.
    - `browser`: the HTML page printed by `browser`, a program file or a
      Playwright channel such as `msedge` (default: Edge, then Chrome, then
      Playwright's Chromium); needs the `browser` extra.
    - `xhtml2pdf`: the HTML page laid out by xhtml2pdf in `pdf_font`, without
      a browser; needs the `xhtml2pdf` extra.

    PNG pictures of `text` and `xhtml2pdf` pages need pypdfium2 (in the
    `xhtml2pdf` extra). With `remote_content`, HTML, PDF and PNG files load
    images and styles from the internet; by default they are blocked, as a
    mail program does. With `flat`, every file goes straight into
    `directory`. With `save_attachments`, the attachments of each message are
    saved next to it in a directory of the message's name, linked from HTML
    pages. `dry_run` names the files without writing them.
    """

    def __init__(
        self,
        directory: str | os.PathLike[str],
        export_format: str = "eml",
        *,
        flat: bool = False,
        save_attachments: bool = False,
        pdf_font: str | None = None,
        renderer: str = "text",
        browser: str | None = None,
        remote_content: bool = False,
        fallback_charset: str | None = None,
        dry_run: bool = False,
    ) -> None:
        if export_format not in EXPORT_FORMATS:
            raise ExportError(
                f"unknown export format {export_format!r};"
                f" use one of {', '.join(EXPORT_FORMATS)}"
            )
        if renderer not in RENDERERS:
            raise ExportError(
                f"unknown renderer {renderer!r}; use one of {', '.join(RENDERERS)}"
            )
        self.directory = Path(directory)
        self.format = export_format
        self.flat = flat
        self.save_attachments = save_attachments
        self.renderer = renderer
        self.browser = browser
        self.remote_content = remote_content
        self.fallback = fallback_charset
        self.dry_run = dry_run
        self.files: list[Path] = []
        self._names: dict[Path, UniqueNames] = {}
        self._mbox: dict[Path, IO[bytes]] = {}
        self._mbox_paths: dict[Path, Path] = {}
        self._pdf_font = str(full_path(pdf_font)) if pdf_font else None
        self._browser: BrowserRenderer | None = None
        self._xhtml: XhtmlRenderer | None = None
        if export_format in ("pdf", "png"):
            self._check_renderer()

    def _check_renderer(self) -> None:
        """Fail early when the renderer of PDF or PNG files is missing."""
        if self.renderer == "browser":
            try:
                import playwright  # noqa: F401
            except ImportError as exc:
                raise ExportError(
                    "--renderer browser needs Playwright: pip install"
                    " maildepot[browser]"
                ) from exc
            return
        self._pdf_font = self._pdf_font or find_pdf_font()
        if self._pdf_font is None:
            raise ExportError(
                "no font with Turkish and Cyrillic letters found for PDF;"
                " give one with --pdf-font, such as C:/Windows/Fonts/arial.ttf"
            )
        if self.renderer == "text":
            require_fpdf()
        else:
            self._xhtml = XhtmlRenderer(
                self._pdf_font, remote_content=self.remote_content
            )
        if self.format == "png":
            require_pdfium()

    def add(self, found: FoundMessage) -> Path:
        """Write one message and return the file it went to."""
        if self.format == "mbox":
            return self._add_mbox(found)
        directory = self._directory_of(found)
        name = self._reserve(directory, f"{_base_name(found)}.{self.format}")
        target = directory / name
        self.files.append(target)
        if not self.dry_run:
            directory.mkdir(parents=True, exist_ok=True)
            self._write_document(target, found)
        return target

    def _write_document(self, target: Path, found: FoundMessage) -> None:
        if self.format == "eml" and not self.save_attachments:
            target.write_bytes(found.data)
            return
        message = parse_message(found.data)
        attachments = list(iter_attachments(message, self.fallback))
        body: MessageBody | None = None
        if self.format in _PAGE_FORMATS:
            body = message_body(message, self.fallback)
            attachments = not_shown(attachments, body)
        names: list[str] = []
        if self.save_attachments:
            names = self._save_attachments(target, attachments)
        if self.format == "eml":
            target.write_bytes(found.data)
        elif body is not None:
            self._write_page(target, found, body, attachments, names)
        elif self.format == "md":
            text = body_text(message, self.fallback)
            document = markdown_document(found, text, attachments)
            target.write_text(document, encoding="utf-8")
        else:
            text = body_text(message, self.fallback)
            document = text_document(found, text, attachments)
            target.write_text(document, encoding="utf-8")

    def _write_page(
        self,
        target: Path,
        found: FoundMessage,
        body: MessageBody,
        attachments: Sequence[AttachmentInfo],
        names: Sequence[str],
    ) -> None:
        if self.format in ("pdf", "png") and self.renderer == "text":
            data = text_pdf(found, body, attachments, self._pdf_font or "")
            self._write_pdf_data(target, data)
            return
        links: list[str | None] = []
        if self.format == "html":
            folder = _attachment_folder(target).name
            for name in names:
                links.append(f"{folder}/{name}")
        extra_head = ""
        if self._xhtml is not None:
            extra_head = self._xhtml.extra_head
        page = message_page(
            body,
            header_lines(found),
            found.subject,
            attachments,
            attachment_links=links,
            remote_content=self.remote_content,
            extra_head=extra_head,
        )
        with atomic_path(target) as temporary:
            if self.format == "html":
                temporary.write_text(page, encoding="utf-8")
            elif self._xhtml is not None:
                data = self._xhtml.pdf_bytes(page)
                if self.format == "pdf":
                    temporary.write_bytes(data)
                else:
                    pdf_to_png(data, temporary)
            elif self.format == "pdf":
                self._browser_renderer().pdf(page, temporary)
            else:
                self._browser_renderer().png(page, temporary)

    def _write_pdf_data(self, target: Path, data: bytes) -> None:
        with atomic_path(target) as temporary:
            if self.format == "pdf":
                temporary.write_bytes(data)
            else:
                pdf_to_png(data, temporary)

    def _browser_renderer(self) -> BrowserRenderer:
        if self._browser is None:
            self._browser = BrowserRenderer(
                self.browser, remote_content=self.remote_content
            )
        return self._browser

    def close(self) -> None:
        """Close the open mbox files and the browser."""
        for handle in self._mbox.values():
            handle.close()
        self._mbox.clear()
        if self._browser is not None:
            self._browser.close()
            self._browser = None

    def _add_mbox(self, found: FoundMessage) -> Path:
        if self.flat:
            path = self.directory / safe_filename(found.account)
        else:
            path = folder_file_path(self.directory, found.account, found.folder)
        wanted = path
        path = self._mbox_paths.get(wanted, wanted)
        if wanted not in self._mbox_paths:
            # Never add to the file of an earlier export: it would hold the
            # same emails twice.
            path = wanted.with_name(self._reserve(wanted.parent, wanted.name))
            self._mbox_paths[wanted] = path
            self.files.append(path)
        if self.dry_run:
            return path
        handle = self._mbox.get(path)
        if handle is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            if len(self._mbox) >= _MAX_OPEN_FILES:
                self._mbox.pop(next(iter(self._mbox))).close()
            handle = path.open("ab")
            self._mbox[path] = handle
        timestamp = None
        if found.date is not None:
            timestamp = found.date.timestamp()
        from_line = found.from_line or format_from_line(timestamp)
        data = quote_from_lines(found.data)
        handle.write(from_line + b"\n" + data)
        if not data.endswith(b"\n"):
            handle.write(b"\n")
        handle.write(b"\n")
        return path

    def _directory_of(self, found: FoundMessage) -> Path:
        if self.flat:
            return self.directory
        directory = self.directory / safe_filename(found.account)
        for name in found.folder:
            directory = directory / safe_filename(name)
        return directory

    def _reserve(self, directory: Path, name: str) -> str:
        names = self._names.get(directory)
        if names is None:
            names = UniqueNames(str(directory))
            self._names[directory] = names
        return names.reserve(name)

    def _save_attachments(
        self, target: Path, attachments: Sequence[AttachmentInfo]
    ) -> list[str]:
        """Save attachments next to `target`; return the names saved as."""
        if not attachments:
            return []
        folder = _attachment_folder(target)
        folder.mkdir(parents=True, exist_ok=True)
        names = UniqueNames(str(folder))
        saved: list[str] = []
        for number, attachment in enumerate(attachments, start=1):
            wanted = attachment.filename or f"attachment-{number}"
            name = names.reserve(
                safe_filename(wanted, max_length=ATTACHMENT_NAME_LENGTH)
            )
            (folder / name).write_bytes(attachment.data)
            saved.append(name)
        return saved


def _attachment_folder(target: Path) -> Path:
    return target.with_name(target.stem + " - attachments")


def _base_name(found: FoundMessage) -> str:
    prefix = "undated"
    if found.date is not None:
        prefix = found.date.strftime("%Y-%m-%d %H%M")
    subject = found.subject.strip() or "(no subject)"
    return safe_filename(f"{prefix} {subject}", max_length=_NAME_LENGTH)
