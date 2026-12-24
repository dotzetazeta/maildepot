"""Write to a folder, or to a folder that becomes a zip file."""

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
from maildepot._exceptions import ExportError
from maildepot._export.attachments import MANIFEST_NAME
from maildepot._search.message import FoundMessage

__all__ = [
    "ZipTarget",
    "is_zip_name",
    "output_folder",
]

# The date of files in a zip whose email has none, and the oldest one possible.
_ZIP_EPOCH = datetime.datetime(1980, 1, 1)
_LAST_ZIP_YEAR = 2107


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
