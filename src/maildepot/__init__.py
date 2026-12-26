"""Find, merge, search and move email backups.

Three objects stand for what you work with:

- `MailData`: your scattered old mail, in one or more paths: Outlook PST and OST files,
  Thunderbird and other mbox files, directories of `.eml` files and maildirs,
  also inside zip and tar.gz archives. It is only read, never changed.
- `MailHome`: the organized mail in one directory that `MailData.merge` wrote: a tree of
  mbox files that Thunderbird opens, with each email once.
- `MailLite`: an index in one SQLite file that makes searching either of them fast.

For example::

    from maildepot import MailData, export

    backups = MailData("D:/Backups")
    backups.merge("E:/Mail")
    export(backups.find(sender="bank", after="2019"), "D:/Found", "pdf")

Parts for other programs are in `maildepot.accounts`, `maildepot.folders` and
`maildepot.formats`.

On the command line, `maildepot -h` lists the commands. All three objects take the
options of a `maildepot.toml` with `config=`; `_config` does that.

To read the code, start with `_mail_data`. Its methods lead to one folder per task:
`_scan`, `_merge`, `_search`, `_export`, `_update`, `_free_space` and `_upload`, and
`_cli` for the commands. They are built on `_server`, `_reading`, `_owners`,
`_outlook`, `_messages` and `_common`. Each folder says in its `__init__.py` what its
files do.
"""

from __future__ import annotations

import logging
import warnings

from maildepot._exceptions import ConfigError
from maildepot._exceptions import DestinationError
from maildepot._exceptions import ExportError
from maildepot._exceptions import IncompleteError
from maildepot._exceptions import MaildepotError
from maildepot._exceptions import SearchIndexError
from maildepot._exceptions import ServerError
from maildepot._exceptions import UploadError
from maildepot._export.export import export
from maildepot._export.export import save_attachments
from maildepot._free_space.report import FreeSpaceReport
from maildepot._mail_data import MailData
from maildepot._mail_home import MailHome
from maildepot._mail_lite import MailLite
from maildepot._merge.results import MergeReport
from maildepot._merge.verify import VerifyReport
from maildepot._scan.mailbox import Mailbox
from maildepot._search.email import Attachment
from maildepot._search.email import Email
from maildepot._search.index import IndexReport
from maildepot._update.report import UpdateReport
from maildepot._upload.microsoft import MicrosoftLogin
from maildepot._upload.upload import UploadReport
from maildepot._version import __version__

# A library stays silent unless the application configures logging.
logging.getLogger(__name__).addHandler(logging.NullHandler())

__all__ = [
    "Attachment",
    "ConfigError",
    "DestinationError",
    "Email",
    "ExportError",
    "FreeSpaceReport",
    "IncompleteError",
    "IndexReport",
    "MailData",
    "MailHome",
    "MailLite",
    "Mailbox",
    "MaildepotError",
    "MergeReport",
    "MicrosoftLogin",
    "SearchIndexError",
    "ServerError",
    "UpdateReport",
    "UploadError",
    "UploadReport",
    "VerifyReport",
    "__version__",
    "export",
    "save_attachments",
]

# The names of 2.0.0, which work until 3.0.
_OLD_NAMES: dict[str, type[MailData | MailHome | MailLite]] = {
    "Mailboxes": MailData,
    "MailTree": MailHome,
    "MailIndex": MailLite,
}


def __getattr__(name: str) -> type[MailData | MailHome | MailLite]:
    """Return an object by its name of 2.0.0, with a warning."""
    renamed = _OLD_NAMES.get(name)
    if renamed is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    warnings.warn(
        f"maildepot.{name} is now maildepot.{renamed.__name__}; the old name goes"
        " away in 3.0",
        DeprecationWarning,
        stacklevel=2,
    )
    return renamed
