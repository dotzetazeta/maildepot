# maildepot

[![Version](https://img.shields.io/pypi/v/maildepot.svg?maxAge=86400)](https://pypi.org/project/maildepot/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/dotzetazeta/maildepot/blob/main/LICENSE)
[![Downloads](https://static.pepy.tech/badge/maildepot/month)](https://pepy.tech/project/maildepot)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/dotzetazeta/maildepot/badge)](https://scorecard.dev/viewer/?uri=github.com/dotzetazeta/maildepot)
[![Codecov](https://codecov.io/gh/dotzetazeta/maildepot/branch/main/graph/badge.svg)](https://codecov.io/gh/dotzetazeta/maildepot)
[![CI](https://github.com/dotzetazeta/maildepot/actions/workflows/ci.yml/badge.svg)](https://github.com/dotzetazeta/maildepot/actions/workflows/ci.yml)

| **Overview** | [Library](docs/library.md) | [Command line](docs/command-line.md) | [Mail](docs/mail.md) | [Upload](docs/upload.md) | [Installation](docs/installation.md) | [API reference](docs/api-reference.md) |
|---|---|---|---|---|---|---|

Bring scattered email backups together, without duplicates, and find things in them again. From
Python or the command line.

- **Read** Outlook files (`.pst`, `.ost`, `.msg`), Thunderbird and other mbox files, Apple Mail,
  `.eml` files and maildir folders, also inside zip and tar.gz archives
- **Merge** them into one tidy tree of mail, one folder per account, each email once
- **Check** that every email of every backup arrived, before you delete one
- **Search** by person, date, text or attachment, and export as PDF, HTML, `.eml` or one zip file
- **Upload** an account to Gmail, Outlook.com or another IMAP server
- **Lose nothing:** backups are only read, never changed

## Install

```bash
pip install maildepot
```

PDF files and `.msg` files need an extra, see [Installation](docs/installation.md).

## Three things to know

| In Python | Stands for | Give it |
|---|---|---|
| `MailData("backups", "old.pst")` | your scattered old mail: PST files, mbox files, archives; only read | one or more paths |
| `MailHome("mail")` | the organized mail that a merge wrote, for Thunderbird | the path of one folder |
| `MailLite("mail.sqlite")` | an index of either of them, for fast searches | the path of one SQLite file |

## Quick start

`backups` stands for the folder with your old mail, and `mail` for its new home.

### 1. See what is there

```python
from maildepot import MailData

for mailbox in MailData("backups"):
    print(mailbox.account, mailbox.folder, mailbox.path)
```

```bash
maildepot scan backups
```

### 2. Merge it

```python
from maildepot import MailData

backups = MailData("backups")
print(backups.merge("mail", dry_run=True).written)  # only counts
report = backups.merge("mail")
print(report.written, "emails,", report.duplicates, "duplicates left out")
```

```bash
maildepot merge backups --to mail --dry-run
maildepot merge backups --to mail
```

Thunderbird can open the files in `mail`. Run the same merge again after an interruption, or to add
new mail: it goes on where it stopped.

### 3. Check it

```python
from maildepot import MailData
from maildepot import MailHome

MailData("backups").merge("mail")
print(MailHome("mail").verify(deep=True).is_ok)
print(MailData("backups").missing_from("mail"))  # an empty list: nothing is missing
```

```bash
maildepot merge backups --to mail
maildepot verify mail --deep
maildepot missing backups --from mail
```

### 4. Find and export

```python
from maildepot import MailData
from maildepot import export
from maildepot import save_attachments

backups = MailData("backups")
for email in backups.find(person="bank", after="2019"):
    print(email.date, email.subject, len(email.attachments))
export(backups.find(person="bank"), "bank.zip")
save_attachments(backups.find(), "invoices", names="*.pdf", subfolder="{year}")
```

```bash
maildepot find backups --person bank --after 2019
maildepot find backups --person bank --export bank.zip
maildepot find backups --attachments-to invoices --save-names "*.pdf" --subfolder "{year}"
```

## What do I need?

| You want to | Use | In a terminal |
|---|---|---|
| list mailboxes | `MailData()` | `maildepot scan` |
| put backups together | `MailData.merge()` | `maildepot merge` |
| check a merged tree | `MailHome.verify()` | `maildepot verify` |
| know whether a backup can go | `MailData.missing_from()` | `maildepot missing` |
| search mail | `MailData.find()`, `MailHome.find()` | `maildepot find` |
| search the same mail often | `MailLite.update()`, `MailLite.find()` | `maildepot index`, `maildepot find` |
| write emails to files | `export()` | `maildepot find` |
| collect attachments | `save_attachments()` | `maildepot find` |
| count mail by sender or year | `MailData.find()` | `maildepot summary` |
| copy an account to a server | `MailHome.upload()` | `maildepot upload` |

## When something goes wrong

- **A mailbox cannot be read:** the others go on. Then `IncompleteError` tells in `.failed` which
  ones failed and why, and in `.done` what worked. On the command line they are listed, and the exit
  status is 1.
- **A single email is damaged:** it is listed in the report, and in `mail/_maildepot/issues.csv`.
- **Somebody changed the tree:** a merge stops before it writes and names the files.
- **Not sure?** `merge`, `export`, `save_attachments` and `upload` take `dry_run=True`.

## Good to know

- Two emails are the same when their Message-ID and attachments are. The first one stays. See
  [Duplicates](docs/mail.md#duplicates).
- Accounts are named by the address of their mail, whatever the files are called. See
  [Accounts](docs/mail.md#accounts).
- Contacts, calendars, tasks and notes of Outlook are left out unless you ask for them with
  `include="all"`.
- `.7z` and `.rar` archives are not opened. They are named, so that you can unpack them.
- A large PST file takes a while. `workers=4` reads it with four processes.
- It needs Python 3.10 or newer and runs on Windows, macOS and Linux.

## Next

- **Use it in your code:** [Library](docs/library.md)
- **Use it in a terminal:** [Command line](docs/command-line.md)
- **See a whole case:** [Examples](examples/README.md)
- **Look up a name:** [API reference](docs/api-reference.md)
- **Come from version 1:** [Changelog](CHANGELOG.md)
- **Work on it:** [Contributing](CONTRIBUTING.md) · [Report a security problem](SECURITY.md)
