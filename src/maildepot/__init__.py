"""Find, merge, search and move email backups.

Everything starts with `Mailboxes`, the mail below some folders: Outlook PST
and OST files, Thunderbird and other mbox files, folders of `.eml` files and
maildir folders, also inside zip and tar.gz archives. They are only read,
never changed::

    from maildepot import Mailboxes, export

    mail = Mailboxes("D:/Backups")
    mail.merge("E:/Mail")
    export(mail.find(sender="bank", after="2019"), "D:/Found", "pdf")

`merge` writes a tree of mbox files that Thunderbird opens, each email once.
`MailTree` checks, searches and uploads such a tree, and `MailIndex` makes
searching fast. Parts for other programs are in `maildepot.accounts`,
`maildepot.folders` and `maildepot.formats`.

On the command line, `maildepot -h` lists the commands.
"""

from __future__ import annotations

import logging

from maildepot._email import Attachment
from maildepot._email import Email
from maildepot._exceptions import ConfigError
from maildepot._exceptions import DestinationError
from maildepot._exceptions import ExportError
from maildepot._exceptions import IncompleteError
from maildepot._exceptions import MaildepotError
from maildepot._exceptions import SearchIndexError
from maildepot._exceptions import UploadError
from maildepot._exporting import export
from maildepot._exporting import save_attachments
from maildepot._index import IndexReport
from maildepot._mail_index import MailIndex
from maildepot._mail_tree import MailTree
from maildepot._mailboxes import Mailboxes
from maildepot._merge.results import MergeReport
from maildepot._oauth import MicrosoftLogin
from maildepot._sources import Mailbox
from maildepot._upload import UploadReport
from maildepot._verify import VerifyReport
from maildepot._version import __version__

# A library stays silent unless the application configures logging.
logging.getLogger(__name__).addHandler(logging.NullHandler())

__all__ = [
    "Attachment",
    "ConfigError",
    "DestinationError",
    "Email",
    "ExportError",
    "IncompleteError",
    "IndexReport",
    "MailIndex",
    "MailTree",
    "Mailbox",
    "Mailboxes",
    "MaildepotError",
    "MergeReport",
    "MicrosoftLogin",
    "SearchIndexError",
    "UploadError",
    "UploadReport",
    "VerifyReport",
    "__version__",
    "export",
    "save_attachments",
]
