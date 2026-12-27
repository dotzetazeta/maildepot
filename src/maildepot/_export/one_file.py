"""Write to a directory, or to one that becomes a zip file or a PDF."""

from __future__ import annotations

import datetime
import shutil
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from crawler.tools import atomic_path

from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError
from maildepot._exceptions import ExportError
from maildepot._export.attachments import MANIFEST_NAME
from maildepot._export.pdf import join_pdfs
from maildepot._export.pdf import require_pypdf
from maildepot._search.message import FoundMessage

__all__ = [
    "OutputTarget",
    "export_format_for",
    "output_target",
]

# The date of files in a zip whose email has none, and the oldest one possible.
_ZIP_EPOCH = datetime.datetime(1980, 1, 1)
_LAST_ZIP_YEAR = 2107
_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)


class OutputTarget:
    """A directory to write to; the files stay in it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def note_email(self, path: Path, found: FoundMessage) -> None:
        """Remember the email that a file was made from."""

    def places(self, files: list[Path]) -> list[Path]:
        """Return where files are, or will be when this is packed."""
        return list(files)

    def pack(self) -> None:
        """Make the one file, unless there is nothing to put in it."""


class _ZipTarget(OutputTarget):
    """A directory whose files go into a zip file."""

    def __init__(self, folder: Path, zip_path: Path) -> None:
        super().__init__(folder)
        self.zip_path = zip_path
        self._dates: dict[Path, datetime.datetime] = {}

    def note_email(self, path: Path, found: FoundMessage) -> None:
        """Remember when the email was sent, as the date in the zip."""
        if found.date is not None:
            self._dates.setdefault(path, found.date)

    def places(self, files: list[Path]) -> list[Path]:
        places: list[Path] = []
        for path in files:
            places.append(self.zip_path / path.relative_to(self.folder))
        return places

    def pack(self) -> None:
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


class _PdfTarget(OutputTarget):
    """A directory whose PDF files are joined to one, oldest email first."""

    def __init__(self, folder: Path, pdf_path: Path) -> None:
        super().__init__(folder)
        self.pdf_path = pdf_path
        self._parts: list[tuple[bool, float, int, str, Path]] = []

    def note_email(self, path: Path, found: FoundMessage) -> None:
        """Remember the place and the bookmark of the email."""
        subject = " ".join(found.subject.split()) or "(no subject)"
        moment = 0.0
        title = f"undated {subject}"
        if found.date is not None:
            moment = (found.date - _EPOCH).total_seconds()
            title = f"{found.date:%Y-%m-%d} {subject}"
        number = len(self._parts)
        self._parts.append((found.date is None, moment, number, title, path))

    def places(self, files: list[Path]) -> list[Path]:
        return [self.pdf_path] if files else []

    def pack(self) -> None:
        if not self._parts:
            return
        parts: list[tuple[str, Path]] = []
        for _is_undated, _moment, _number, title, path in sorted(self._parts):
            parts.append((title, path))
        with atomic_path(self.pdf_path) as temporary:
            join_pdfs(parts, temporary)


def _suffix(to: PathLike) -> str:
    return Path(to).suffix.lower()


def export_format_for(to: PathLike, export_format: str, *, attachments: bool) -> str:
    """Return the format of an export to `to`: PDF when it is one PDF file.

    Raises `ConfigError` for another format, and for attachments, which have no
    place in one PDF file.
    """
    if _suffix(to) != ".pdf":
        return export_format
    # "eml" is what is used when no format is given.
    if export_format not in ("eml", "pdf"):
        raise ConfigError(
            f"{to} is one PDF file and cannot hold {export_format} files; give a"
            " directory or a .zip name for them"
        )
    if attachments:
        raise ConfigError(
            f"{to} is one PDF file and cannot hold attachments; save them with"
            " save_attachments() or --attachments-to, or give a directory or a"
            " .zip name"
        )
    return "pdf"


@contextmanager
def output_target(
    to: PathLike, *, dry_run: bool, one_pdf: bool = False
) -> Iterator[OutputTarget]:
    """Give the directory to write to.

    With a `.zip` name, and with `one_pdf` also a `.pdf` name, it is a temporary
    one that becomes that file at the end. Raises `ExportError` when the file
    exists.
    """
    path = full_path(to)
    kinds: dict[str, type[_ZipTarget | _PdfTarget]] = {".zip": _ZipTarget}
    if one_pdf:
        kinds[".pdf"] = _PdfTarget
    kind = kinds.get(_suffix(path))
    if kind is None:
        yield OutputTarget(path)
        return
    if path.exists():
        raise ExportError(f"{path} exists; choose another name or delete it first")
    if kind is _PdfTarget:
        require_pypdf()
    if dry_run:
        yield kind(path.with_suffix(""), path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # Beside the file, where there is room for it.
    with tempfile.TemporaryDirectory(
        prefix=".maildepot-", dir=path.parent
    ) as temporary:
        target = kind(Path(temporary), path)
        yield target
        target.pack()
