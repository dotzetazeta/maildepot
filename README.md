# maildepot

[![Version](https://img.shields.io/pypi/v/maildepot.svg?maxAge=86400)](https://pypi.org/project/maildepot/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/dotzetazeta/maildepot/blob/main/LICENSE)
[![Downloads](https://static.pepy.tech/badge/maildepot/month)](https://pepy.tech/project/maildepot)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/dotzetazeta/maildepot/badge)](https://scorecard.dev/viewer/?uri=github.com/dotzetazeta/maildepot)
[![Codecov](https://codecov.io/gh/dotzetazeta/maildepot/branch/main/graph/badge.svg)](https://codecov.io/gh/dotzetazeta/maildepot)
[![CI](https://github.com/dotzetazeta/maildepot/actions/workflows/ci.yml/badge.svg)](https://github.com/dotzetazeta/maildepot/actions/workflows/ci.yml)

| **Overview** | [Library](docs/library.md) | [Command line](docs/command-line.md) | [Mail](docs/mail.md) | [Upload](docs/upload.md) | [Installation](docs/installation.md) | [API reference](docs/api-reference.md) |
|---|---|---|---|---|---|---|

You know the email exists. It is in a PST file from a laptop you gave away, or in a Thunderbird profile
somewhere below `Backup/old/copy2`, or in a Gmail export that is still zipped. maildepot searches the
whole disk for such files, puts their emails together, and leaves the duplicates out.

<table>
<tr><th align="left">Mail files, on a disk</th><th align="left">A mail home, after scan and merge</th></tr>
<tr><td valign="top">

```text
D:/Old PCs/2009 laptop/Outlook 2009.pst
D:/USB copy/misc/backup.pst
D:/USB copy/mail-2016.zip!/Inbox
D:/Old PCs/…/Thunderbird/…/Inbox
```

</td><td valign="top">

```text
E:/MailHome/
  emma@example.com/
    Inbox
    Inbox.sbd/Projects
    Sent
```

</td></tr>
</table>

In the order you would use it, from Python or the command line:

1. **Scan** a disk for mail files. It goes through thousands of nested directories and archives, and
   recognizes files by their content, not their names. On request it copies or moves them into one
   directory, never overwriting a file.
2. **Merge** their emails into one directory, sorted by email address and email folder, each email once.
3. **Check** that every email arrived, before you delete an old file.
4. **Find** emails by person, date, text or attachment.
5. **Export** them as EML, mbox, PDF, PNG, HTML, Markdown or plain text, and save their attachments. The
   result is a directory, one zip file or one PDF.
6. **Upload** accounts to Gmail, Outlook.com, iCloud or another IMAP server.

Your old mail files are only read. Nothing changes or deletes them, and only `scan --move-to` moves them.

## What goes in, what comes out

| It reads | Such as |
|---|---|
| Outlook files | `.pst`, `.ost`, and single emails in `.msg` files |
| mbox files | the mail of Mozilla Thunderbird, Gmail Takeout, exports of Apple Mail |
| directories of single emails | `.eml`, Apple Mail's `.emlx`, the maildir of a mail server |

**A merge writes mbox files**, one for each email folder. mbox is an old, plain format that many programs
read: Mozilla Thunderbird, Apple Mail, GNOME Evolution and KMail among them.
[Open the result in a mail program](docs/mail.md#open-the-result-in-a-mail-program) has the steps. Outlook
does not read mbox; [upload](docs/upload.md) the mail to the account you use in Outlook.

## Five words

| Word | Means here |
|---|---|
| **mail file** | a file, or a directory, that holds many emails: `outlook.pst`, Thunderbird's `Inbox`, a maildir |
| **email** | one message, with its attachments |
| **email folder** | `Inbox`, `Sent` and so on, as you see them in a mail program |
| **mail home** | the directory that a merge writes, with all your mail in it |
| **index** | one SQLite file that makes searching fast |

So `maildepot scan` looks for mail *files* on a disk, and `maildepot find` looks for *emails* inside them.

## Install

```bash
pip install maildepot
```

With all extras, for PDF files, `.msg` and `.7z`:

```bash
pip install "maildepot[pdf,browser,xhtml2pdf,msg,7z]"
pip install "maildepot[all]"  # the same, shorter
```

Python 3.10 or newer, on Windows, macOS or Linux. [Which extra does what](docs/installation.md#extras).

## Quick start

`backups` stands for any directory, or a whole disk such as `"D:/"`; `mail-home` is a new directory.

**1. Which mail files are there?** Nothing is written.

```bash
maildepot scan backups
```

**2. Merge their emails.** Count first, then write.

```bash
maildepot merge backups --to mail-home --dry-run
maildepot merge backups --to mail-home
```

**3. Did every email arrive?**

```bash
maildepot verify mail-home --deep
maildepot missing backups --from mail-home
```

**4. Find emails, and export them.**

```bash
maildepot find mail-home --person bank --after 2019
maildepot find mail-home --person bank --after 2019 --export bank.zip
```

The same in Python:

```python
from maildepot import MailData
from maildepot import MailHome
from maildepot import export

data = MailData("backups")
for mail_file in data:
    print(mail_file.kind, mail_file.size, mail_file.path)

report = data.merge("mail-home")
print(report.written, "emails,", report.duplicates, "duplicates left out")

home = MailHome("mail-home")
print(home.verify(deep=True).is_ok, data.missing_from(home))  # True and an empty list
export(home.find(person="bank", after="2019"), "bank.zip")
```

## Which one do I need?

| You want to | Command | In Python |
|---|---|---|
| find the mail files on a disk | `maildepot scan` | `MailData()` |
| copy or move them into one directory | `maildepot scan --copy-to`, `--move-to` | `MailData.copy_to()`, `move_to()` |
| merge mail files into a mail home | `maildepot merge` | `MailData.merge()` |
| check that a mail home is complete | `maildepot verify` | `MailHome.verify()` |
| know if an old mail file can be deleted | `maildepot missing` | `MailData.missing_from()` |
| find emails, export them, save attachments | `maildepot find` | `MailData.find()`, `MailHome.find()`, `export()`, `save_attachments()` |
| find emails again and again, fast | `maildepot index` | `MailLite.update()`, `MailLite.find()` |
| count emails by sender or year | `maildepot summary` | `MailData.find()` |
| copy accounts to a mail server | `maildepot upload` | `MailHome.upload()` |

`MailData` is your old mail, in one or more places. `MailHome` is the merged result, and `MailLite` an
index.

## Good to know

- **A damaged file does not stop the others.** It is named with the reason, and the exit status is 1. In
  Python, `IncompleteError` has both: what worked and what failed.
- **Interrupted?** Run the same merge again. It goes on where it stopped.
- **Duplicates** are found by Message-ID and attachments, not by file name.
  [More](docs/mail.md#duplicates)
- **Accounts** are named by the address in the emails, not by the file. So `old.pst` and `Outlook 2009.pst`
  of one person end up together. [More](docs/mail.md#accounts)
- **Contacts, calendars, tasks and notes** of Outlook come along with `--include all`.
- **`.rar` files** are not opened, but they are named, so you can unpack them. `.7z` needs an extra.

## Next

- **See it done:** three [worked scenarios](examples/README.md), on Windows, macOS and Linux
- **Type commands:** [Command line](docs/command-line.md) · **Write Python:** [Library](docs/library.md)
- **Know what happens to your mail:** [Mail](docs/mail.md)
- **Coming from version 1:** [Changelog](CHANGELOG.md)
- **Help out:** [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)
