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

import csv
import hashlib
import io
import logging
import os
from collections.abc import Sequence
from email.message import Message
from pathlib import Path
from string import Formatter
from typing import IO
from typing import TYPE_CHECKING
from typing import Literal

from crawler.names import UniqueNames
from crawler.names import safe_filename
from crawler.tools import atomic_path

from maildepot._dedup import parse_message
from maildepot._exceptions import ConfigError
from maildepot._exceptions import ExportError
from maildepot._find import FoundMessage
from maildepot._find import address_of
from maildepot._find import matches_any
from maildepot._folders import folder_file_path
from maildepot._mbox import format_from_line
from maildepot._mbox import quote_from_lines
from maildepot._render import RENDERERS
from maildepot._render import BrowserRenderer
from maildepot._render import MessageBody
from maildepot._render import XhtmlRenderer
from maildepot._render import message_body
from maildepot._render import message_page
from maildepot._render import pdf_to_png
from maildepot._text import AttachmentInfo
from maildepot._text import body_text
from maildepot._text import html_to_text
from maildepot._text import iter_attachments
from maildepot._values import check_encoding

if TYPE_CHECKING:
    from fpdf import FPDF

__all__ = [
    "EXPORT_FORMATS",
    "MANIFEST_NAME",
    "RENDERERS",
    "SUBFOLDER_FIELDS",
    "AttachmentStore",
    "ExportFormat",
    "Exporter",
    "Renderer",
    "find_pdf_font",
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

logger = logging.getLogger(__name__)

_NAME_LENGTH = 100
# What a subfolder for attachments can be named after.
SUBFOLDER_FIELDS = ("year", "month", "sender", "account")
_MM_PER_PIXEL = 25.4 / 96
# fpdf2: start every cell on a new line at the left margin.
_ATTACHMENT_NAME_LENGTH = 150
_HASH_PREFIX = 12
MANIFEST_NAME = "manifest.csv"
_MANIFEST_COLUMNS = (
    "file",
    "attached_as",
    "size",
    "blake2b",
    "date",
    "from",
    "subject",
    "account",
    "folder",
    "source",
    "number",
)
_MAX_OPEN_FILES = 64
# Fonts with Turkish, Cyrillic and Greek letters, looked for in this order.
_PDF_FONT_CANDIDATES = (
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/calibri.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)


def find_pdf_font() -> str | None:
    """Return a TrueType font that has Turkish and Cyrillic letters, if found."""
    windows = os.environ.get("WINDIR")
    candidates: list[str] = []
    if windows:
        candidates.append(str(Path(windows) / "Fonts" / "arial.ttf"))
    candidates.extend(_PDF_FONT_CANDIDATES)
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


class AttachmentStore:
    """Save attachments once per content, with a `manifest.csv` of where each was.

    Files go to `directory`, named as attached, with `-01`, `-02` added when a
    different file has the same name. The manifest lists every attachment
    found, with the file it was saved as, and is written by `close`. The
    manifest of an earlier run is continued: what it lists is not saved again.
    Another file called `manifest.csv` is left alone, and the manifest gets a
    number. With `dry_run`, the names are chosen but nothing is written.

    `names` are patterns such as `*.pdf`; other attachments are left out.
    `subfolder` sorts the files into folders, such as `{year}/{sender}`; it can
    name the parts in `SUBFOLDER_FIELDS`. A file is then saved once per folder.
    """

    def __init__(
        self,
        directory: Path,
        *,
        names: tuple[str, ...] = (),
        subfolder: str = "",
        csv_encoding: str = "utf-8-sig",
        dry_run: bool = False,
    ) -> None:
        check_encoding(csv_encoding)
        _check_subfolder(subfolder)
        self._patterns = names
        self._subfolder = subfolder
        self.directory = directory
        self.dry_run = dry_run
        if not dry_run:
            self.directory.mkdir(parents=True, exist_ok=True)
        self.csv_encoding = csv_encoding
        self._names: dict[Path, UniqueNames] = {}
        # The file each content was saved as, by folder and digest.
        self._saved: dict[tuple[Path, str], str] = {}
        self.paths: list[Path] = []
        self._rows: list[tuple[str, ...]] = []
        # The rows of the earlier manifest, not to be listed twice.
        self._listed: set[tuple[str, ...]] = set()
        self.files = 0
        self.duplicates = 0
        # Reserved first: an attachment may have this name too.
        self._manifest = directory / MANIFEST_NAME
        reserved = self._reserve(directory, MANIFEST_NAME)
        if not self._read_manifest():
            self._manifest = directory / reserved

    def _read_manifest(self) -> bool:
        """Take over the manifest of an earlier run; return whether there is one."""
        try:
            with self._manifest.open(encoding=self.csv_encoding, newline="") as handle:
                rows = list(csv.reader(handle))
        except (OSError, UnicodeError, csv.Error):
            return False
        if not rows or tuple(rows[0]) != _MANIFEST_COLUMNS:
            return False
        for row in rows[1:]:
            if len(row) != len(_MANIFEST_COLUMNS):
                continue
            self._rows.append(tuple(row))
            self._listed.add(tuple(row))
            name, _attached_as, size, digest = row[:4]
            path = self.directory / name
            if path.is_file() and str(path.stat().st_size) == size:
                self._saved[path.parent, digest] = name
        return True

    def _add(self, found: FoundMessage, attachment: AttachmentInfo) -> str:
        """Save one attachment unless its content was saved before; return its name."""
        digest = hashlib.blake2b(attachment.data, digest_size=16).hexdigest()
        folder = self.directory
        if self._subfolder:
            folder = folder / _subfolder_of(found, self._subfolder)
        name = self._saved.get((folder, digest))
        if name is None:
            wanted = attachment.filename or f"attachment-{digest[:_HASH_PREFIX]}"
            path = folder / self._reserve(
                folder, safe_filename(wanted, max_length=_ATTACHMENT_NAME_LENGTH)
            )
            name = path.relative_to(self.directory).as_posix()
            if not self.dry_run:
                folder.mkdir(parents=True, exist_ok=True)
                path.write_bytes(attachment.data)
            self._saved[folder, digest] = name
            self.paths.append(path)
            self.files += 1
        else:
            self.duplicates += 1
        row = (
            name,
            attachment.filename or "",
            str(len(attachment.data)),
            digest,
            _iso(found),
            found.sender,
            found.subject,
            found.account,
            "/".join(found.folder),
            found.source.location,
            str(found.number),
        )
        if row not in self._listed:
            self._rows.append(row)
        return name

    def add_all(
        self, found: FoundMessage, fallback_charset: str | None = None
    ) -> list[str]:
        """Save the wanted attachments of a message; return the names saved as."""
        names: list[str] = []
        message = parse_message(found.data)
        for attachment in iter_attachments(message, fallback_charset):
            if matches_any(attachment.filename or "", self._patterns):
                names.append(self._add(found, attachment))
        return names

    def _reserve(self, folder: Path, name: str) -> str:
        names = self._names.get(folder)
        if names is None:
            names = UniqueNames(str(folder))
            self._names[folder] = names
        return names.reserve(name)

    def close(self) -> None:
        """Write `manifest.csv`."""
        if self.dry_run:
            return
        with (
            atomic_path(self._manifest) as temporary,
            temporary.open(
                "w", encoding=self.csv_encoding, newline="", errors="replace"
            ) as handle,
        ):
            writer = csv.writer(handle)
            writer.writerow(_MANIFEST_COLUMNS)
            writer.writerows(self._rows)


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
        self._pdf_font = pdf_font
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
            _require_fpdf()
        else:
            self._xhtml = XhtmlRenderer(
                self._pdf_font, remote_content=self.remote_content
            )
        if self.format == "png":
            _require_pdfium()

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
            attachments = _not_shown(attachments, body)
        names: list[str] = []
        if self.save_attachments:
            names = self._save_attachments(target, attachments)
        if self.format == "eml":
            target.write_bytes(found.data)
        elif body is not None:
            self._write_page(target, found, body, attachments, names)
        elif self.format == "md":
            text = body_text(message, self.fallback)
            document = _markdown_document(found, text, attachments)
            target.write_text(document, encoding="utf-8")
        else:
            text = body_text(message, self.fallback)
            document = _text_document(found, text, attachments)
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
            data = _text_pdf(found, body, attachments, self._pdf_font or "")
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
            _header_lines(found),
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
                safe_filename(wanted, max_length=_ATTACHMENT_NAME_LENGTH)
            )
            (folder / name).write_bytes(attachment.data)
            saved.append(name)
        return saved


def _check_subfolder(template: str) -> None:
    """Raise `ConfigError` for a part in braces that does not exist."""
    known = ", ".join("{" + name + "}" for name in SUBFOLDER_FIELDS)
    try:
        parts = list(Formatter().parse(template))
    except ValueError as exc:
        raise ConfigError(f"not a subfolder: {template!r}: {exc}") from None
    for _text, name, _format, _conversion in parts:
        if name is not None and name not in SUBFOLDER_FIELDS:
            raise ConfigError(f"unknown part {{{name}}} in subfolder; use {known}")


def _subfolder_of(found: FoundMessage, template: str) -> Path:
    """Return the folder for the attachments of a message."""
    year = month = "undated"
    if found.date is not None:
        year = f"{found.date.year:04d}"
        month = f"{found.date.year:04d}-{found.date.month:02d}"
    values = {
        "year": year,
        "month": month,
        "sender": address_of(found.sender) or found.sender or "unknown",
        "account": found.account,
    }
    folder = Path()
    for part in template.replace("\\", "/").split("/"):
        name = part.format_map(values).strip()
        if name:
            folder = folder / safe_filename(name)
    return folder


def _attachment_folder(target: Path) -> Path:
    return target.with_name(target.stem + " - attachments")


def _not_shown(
    attachments: Sequence[AttachmentInfo], body: MessageBody
) -> list[AttachmentInfo]:
    """Return the attachments that the body does not show as images."""
    kept: list[AttachmentInfo] = []
    for attachment in attachments:
        if not body.is_shown(attachment):
            kept.append(attachment)
    return kept


def _base_name(found: FoundMessage) -> str:
    prefix = "undated"
    if found.date is not None:
        prefix = found.date.strftime("%Y-%m-%d %H%M")
    subject = found.subject.strip() or "(no subject)"
    return safe_filename(f"{prefix} {subject}", max_length=_NAME_LENGTH)


def _iso(found: FoundMessage) -> str:
    if found.date is None:
        return ""
    return found.date.isoformat()


def _header_lines(found: FoundMessage) -> list[tuple[str, str]]:
    date = ""
    if found.date is not None:
        date = found.date.strftime("%Y-%m-%d %H:%M %z")
    return [
        ("From", found.sender),
        ("To", found.recipients),
        ("Date", date),
        ("Subject", found.subject),
        ("Folder", f"{found.account}/{'/'.join(found.folder)}"),
    ]


def _attachment_line(attachment: AttachmentInfo) -> str:
    name = attachment.filename or "(unnamed)"
    return f"{name} ({_size(len(attachment.data))}, {attachment.content_type})"


def _text_document(
    found: FoundMessage, text: str, attachments: Sequence[AttachmentInfo]
) -> str:
    lines: list[str] = []
    for name, value in _header_lines(found):
        lines.append(f"{name}: {value}")
    if attachments:
        lines.append("Attachments:")
        for attachment in attachments:
            lines.append(f"  - {_attachment_line(attachment)}")
    lines.append("")
    lines.append(text.rstrip("\n"))
    return "\n".join(lines) + "\n"


def _markdown_document(
    found: FoundMessage, text: str, attachments: Sequence[AttachmentInfo]
) -> str:
    title = found.subject.strip() or "(no subject)"
    lines = [f"# {_escape_markdown(title)}", ""]
    lines.append("| | |")
    lines.append("|---|---|")
    for name, value in _header_lines(found):
        lines.append(f"| **{name}** | {_table_cell(value)} |")
    if attachments:
        lines.extend(["", "**Attachments**", ""])
        for attachment in attachments:
            lines.append(f"- {_escape_markdown(_attachment_line(attachment))}")
    lines.extend(["", "---", "", text.rstrip("\n")])
    return "\n".join(lines) + "\n"


def _table_cell(text: str) -> str:
    return _escape_markdown(text).replace("|", "\\|")


def _escape_markdown(text: str) -> str:
    escaped = text
    for character in ("\\", "*", "_", "`", "[", "]", "<", ">", "#"):
        escaped = escaped.replace(character, "\\" + character)
    return escaped


def _text_pdf(
    found: FoundMessage,
    body: MessageBody,
    attachments: Sequence[AttachmentInfo],
    font: str,
) -> bytes:
    """Return a PDF of the headers and the body as text, its images below."""
    from fpdf import FPDF  # The optional `pdf` extra.

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_font("body", "", font)
    pdf.add_page()
    pdf.set_font("body", size=14)
    _pdf_paragraph(pdf, 7, found.subject.strip() or "(no subject)")
    pdf.ln(2)
    pdf.set_font("body", size=9)
    for name, value in _header_lines(found):
        _pdf_paragraph(pdf, 5, f"{name}: {value}")
    if attachments:
        _pdf_paragraph(pdf, 5, "Attachments:")
        for attachment in attachments:
            _pdf_paragraph(pdf, 5, f"  - {_attachment_line(attachment)}")
    pdf.ln(3)
    pdf.set_font("body", size=10)
    text = body.text
    if body.markup is not None:
        text = html_to_text(body.markup)
    _pdf_paragraph(pdf, 5, text)
    for part in body.shown:
        _pdf_image(pdf, part)
    return bytes(pdf.output())


def _pdf_image(pdf: FPDF, part: Message) -> None:
    """Draw an image of the body at its size, at most the width of the page."""
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes) or not payload:
        return
    try:
        from PIL import Image  # Installed with fpdf2.

        with Image.open(io.BytesIO(payload)) as picture:
            width = picture.width * _MM_PER_PIXEL
            pdf.ln(3)
            pdf.image(picture, w=min(pdf.epw, width))
    except Exception as exc:  # Pillow and fpdf2 raise many kinds of errors.
        logger.debug("image not drawn: %s", exc)


def _pdf_paragraph(pdf: FPDF, line_height: float, text: str) -> None:
    """Write wrapped text over the full width and move below it."""
    from fpdf.enums import XPos
    from fpdf.enums import YPos

    pdf.multi_cell(
        0, line_height, _printable(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT
    )


def _printable(text: str) -> str:
    """Return text without characters a PDF font cannot draw, such as emoji."""
    kept: list[str] = []
    for character in text.replace("\t", "    "):
        if character == "\n" or (ord(character) >= 32 and ord(character) < 0x10000):
            kept.append(character)
    return "".join(kept)


def _require_fpdf() -> None:
    try:
        import fpdf  # noqa: F401
    except ImportError as exc:
        raise ExportError(
            "PDF export needs the fpdf2 package: pip install maildepot[pdf]"
        ) from exc


def _require_pdfium() -> None:
    try:
        import pypdfium2  # noqa: F401
    except ImportError as exc:
        raise ExportError(
            "PNG pictures without a browser need pypdfium2: pip install"
            " maildepot[xhtml2pdf], or use --renderer browser"
        ) from exc


def _size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} B"
