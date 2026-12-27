# Library

| [Overview](../README.md) | **Library** | [Command line](command-line.md) | [Mail](mail.md) | [Online](online.md) | [Upload](upload.md) | [Installation](installation.md) | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|---|

Everything the command line does, from your own code. Most scripts need only three objects:

| Object | Is | You give it |
|---|---|---|
| [`MailData`](#maildata-your-old-mail) | your old mail, wherever it is; only read | one or more paths |
| [`MailHome`](#check) | the merged result | the directory that `merge()` wrote |
| [`MailLite`](#search-often-with-an-index) | an index, for fast searches | one SQLite file |

- **Start:** [your old mail](#maildata-your-old-mail) ·
  [copy or move the mail files](#copy-or-move-the-mail-files) · [when something fails](#when-something-fails)
- **Merge:** [merge](#merge) · [add new mail](#add-new-mail) · [check](#check) ·
  [before you delete an old file](#before-you-delete-an-old-file)
- **Emails:** [find](#find) · [an email](#an-email) · [an index](#search-often-with-an-index)
- **Write files:** [export](#export) · [attachments](#attachments)
- **Online:** [update](#update) · [free space](#free-space) · [upload](#upload)
- **More:** [your own configuration file](#your-own-configuration-file) · [recipes](#recipes) · [progress and speed](#progress-and-speed) ·
  [helpers](#helpers-for-other-programs)

In the examples, `backups` is a directory with old mail and `mail-home` is what a merge wrote. Replace them
with your own.

## MailData: your old mail

Give it a disk, and it finds the mail files on it:

```python
from maildepot import MailData

data = MailData("backups")
for mail_file in data:
    print(mail_file.kind, mail_file.size, mail_file.account, mail_file.path)
print(len(data), "mail files;", data.not_opened)  # archives such as .rar, for you to unpack
```

- Each `mail_file` is a [`Mailbox`](api-reference.md#mailbox): a PST file, an mbox file, a maildir and so on.
- Files are recognized by content, so Thunderbird's `Inbox` without an extension is found.
- Paths can start with `~`, your home directory, or be relative. This is so for every path in maildepot, and
  `data.paths` has them in full.
- The disk is searched once, when the result is first needed. After new files came in, make a new
  `MailData`.
- Your old mail is only read. Only `move_to()` does more: it moves the files.
- `mail_file.warning` tells of an Outlook file that is cut off. It is read as far as possible.

What you can tell it:

```python
from maildepot import MailData

several = MailData("backups", "phone", "backups/outlook.pst")  # treated as one
outlook = MailData("backups", kinds=["pst", "ost"], min_size="1 MB")
quick = MailData("backups", exclude=["node_modules", "*.bak"])  # names to pass by
no_archives = MailData("backups", archives=False)  # don't look into .zip, .tar.gz and .7z files
named = MailData("backups", accounts={"*/outlook*.pst": "emma@example.com"})
western = MailData("backups", fallback_charset="cp1252")  # old text that names no charset
```

## Copy or move the mail files

All Outlook files of a disk in one directory, without losing one:

```python
from maildepot import MailData

outlook = MailData("backups", kinds=["pst", "ost"])
planned = outlook.copy_to("outlook-files", dry_run=True)  # writes nothing
for old, new in outlook.copy_to("outlook-files").items():
    print(old, "->", new)
```

- **No file is overwritten.** The files keep the directories they are in, so two files called `outlook.pst`
  do not meet. With `flat=True` they go into one directory, as `outlook.pst` and `outlook-01.pst`.
- Files that are a copy of another one stay out, and so do mail homes.
- `mail-files.csv` in the new directory says where each file came from.
- `move_to()` is the same, but moves. To another drive, it copies, compares, and only then deletes.

You don't need this before a merge, which reads the files where they are.

## When something fails

On an old disk, something always does. maildepot finishes the rest first and then raises `IncompleteError`,
which has both the result and the failures:

```python
from maildepot import IncompleteError
from maildepot import MailData

data = MailData("backups")
try:
    report = data.merge("mail-home")
except IncompleteError as error:
    report = error.done  # the report of everything that worked
    for path, reason in error.failed.items():
        print(path, reason)
```

| Error | Means |
|---|---|
| `IncompleteError` | some mail files could not be read, the others are done |
| `DestinationError` | the target is no place for a mail home, or a mail program changed it; nothing was written |
| `ExportError`, `ServerError`, `SearchIndexError` | a file cannot be written, the server refuses, the index is missing |
| `ConfigError` | an argument is wrong; the message names the accepted values |
| `FileNotFoundError` | a path you named does not exist |
| `MaildepotError` | the base class of all of them, except `FileNotFoundError` |

`find()` gives you the emails of all readable files first, and raises at the end. With
`find(skip_unreadable=True)` it only logs what it could not read.

## Merge

Count first, then write:

```python
from maildepot import MailData

data = MailData("backups")
plan = data.merge("mail-home", dry_run=True)  # reads and counts, writes nothing
print(plan.written, "emails,", plan.duplicates, "duplicates")

report = data.merge("mail-home")
for result in report.results:
    print(result.status, result.source, result.written)
```

You get one mbox file per email folder, sorted by account. [The mail home](mail.md#the-mail-home) shows the
files and reports. You can shape it:

```python
from maildepot import MailData

MailData("backups").merge(
    "mail-home",
    scope="account",  # an email once per account, not once per email folder
    include=["contacts", "calendar"],  # of Outlook; you can add them in a later merge too
    split_by_year=True,  # Inbox/2019, Inbox/2020
    max_size="2 GB",  # then Inbox-002
)
```

- `collapse="Inbox"` puts the email folders inside `Inbox` into `Inbox` itself.
- `dedup=False` keeps every copy.
- `merge_aliases=True` makes one account of several addresses of one person.

## Add new mail

Merge again into the same mail home. What was merged and did not change is not read again:

```python
from maildepot import MailData

MailData("backups").merge("mail-home")
report = MailData("backups", "phone").merge("mail-home")  # later, with one more directory
print(report.added, "new emails")
```

- **No old mail?** `MailHome("online-home").add_login(...)` makes a mail home from an
  [online account](online.md#begin-with-an-online-account).
- The options that shape the mail home must stay the same: `scope`, `dedup`, `split_by_year`, `max_size`,
  `collapse`, and `keep_folder_names` and `gmail_labels` of `MailData`.
- **Did a mail program change the files?** Then the merge stops and names them. `accept_changes=True` goes on
  with the files as they are now. Emails you deleted there come back if an old file still has them.

## Update

A mail home remembers where its mail came from. `update()` looks there again and adds what is new:

```python
from maildepot import MailData
from maildepot import MailHome

MailData("backups").merge("mail-home")
home = MailHome("mail-home")
home.add_source("phone")  # one more place, from now on
report = home.update()
print(report.added, "new emails from", home.sources)
```

- It reads only mail files that are new or changed, and uses the options of the merge again.
- `add_login()` adds Gmail, iCloud, Microsoft 365 or another online account. [Online](online.md) shows how to get an app
  password, and how to [sign in to Microsoft](online.md#sign-in-to-microsoft).
- When a disk is not connected or a server cannot be reached, the others are updated first. Then `update()` raises
  `IncompleteError`, see [When something fails](#when-something-fails).

## Check

A merge that looks fine is not a proof. This is:

```python
from maildepot import MailData
from maildepot import MailHome

MailData("backups").merge("mail-home")
home = MailHome("mail-home", workers=1)
home.verify().is_ok  # True
report = home.verify(deep=True)  # reads the old mail files again
for problem in report.problems:
    print(problem.kind, problem.path, problem.detail)
```

- `verify()` checks that all files are there, with their size and number of emails.
- `verify(deep=True)` also looks for every email of every old mail file in the mail home.
- **Is there a problem?** [This table](command-line.md#when-verify-finds-a-problem) says what each `kind` means and what to
  do. `--accept-changes` there is `home.update(accept_changes=True)`.

## Before you delete an old file

`missing_from()` lists the emails that would be gone:

```python
from maildepot import MailData

missing = MailData("phone").missing_from("mail-home")
if missing:
    print(len(missing), "emails are only on the phone, such as", missing[0].subject)
else:
    print("The mail home has every email.")
```

It reads the mail home itself, not what a merge remembered. If something could not be read, it raises
`IncompleteError`, because that may hold more. It compares emails only, not contacts or calendars.

## Find

`MailData`, `MailHome` and `MailLite` have the same `find()`. So you can search old files without a merge:

```python
from maildepot import MailData
from maildepot import MailHome

data = MailData("backups")
for email in data.find("invoice"):  # anywhere in the email
    print(email.date, email.sender, email.subject)

data.find(sender="bank", after="2019", before="2020-07")
data.find(person=["grace", "tom@example.org"])  # sent or received
data.find(subject="offer", has_attachments=True, unread=True)
data.find(attachment="*.pdf", min_size="5 MB")
data.find(account="emma@*", folder=["Inbox", "Inbox/*"])
data.find(subject=r"^(re|fw): .*contract", regex=True)

newest = list(MailHome("mail-home").find(sender="bank"))
```

- An email must meet every argument. A list matches when one of its values does.
- Case and accents do not matter: `zoe` finds `Zoë`.
- `find()` is a generator. It reads while you loop, and nothing happens before.
- Each email comes once, even if several files have it. `unique=False` gives every copy.
- Dates are days in UTC. `after` includes the day, `before` does not.

## An email

What `find()` gives you:

```python
from maildepot import MailData

for email in MailData("backups").find(person="bank"):
    print(email.date, email.sender, email.address, email.recipients, email.subject)
    print(email.body)  # as plain text, also when it was HTML
    for file in email.attachments:
        print(file.name, file.size, file.content_type)  # file.data has the bytes
    print(email.account, email.folder, email.is_unread, email.size, email.mailbox)
    original = email.data  # the whole email, as an .eml file holds it
```

`email.date` is `None` when the email has no valid date. Keep that in mind when you sort.

## Search often: with an index

Each `find()` in a mail home reads all of it. `MailLite` reads it once:

```python
from maildepot import MailHome
from maildepot import MailLite

index = MailLite("mail-index.sqlite")
index.update(MailHome("mail-home"))  # later, this reads only what changed
for email in index.find("invoice", after="2019"):
    print(email.date, email.subject)
```

- The emails come sorted by date.
- Words are found from their start: `invoice` finds `invoices`, but `voice` does not.
- Leave the mail home where it is. Attachments and `data` are read from it when you use them.

## Export

Hand over what `find()` returns, and a name. The name decides what you get: `"found"` is a directory with
one file per email, `"found.zip"` one zip file, and `"found.pdf"` one PDF with all emails, the oldest first.

```python
from maildepot import MailData
from maildepot import export

data = MailData("backups")
export(data.find(person="bank"), "found")  # .eml files, by account and email folder
export(data.find(person="bank"), "found.zip", "html")  # one zip file
export(data.find(person="bank"), "found.pdf")  # one PDF, with a bookmark for each email
export(data.find(person="bank"), "flat", "txt", flat=True, attachments=True)
files = export(data.find(subject="invoice"), "planned", "md", dry_run=True)
```

| Format | You get |
|---|---|
| `"eml"` | each email byte for byte; any mail program opens it |
| `"mbox"` | one mbox file per email folder |
| `"pdf"`, `"png"` | pages, or one picture, of each email; needs an [extra](installation.md#extras) |
| `"html"` | the email as it looks, with its pictures in the file |
| `"txt"`, `"md"` | the text, with the headers above it |

- Nothing is overwritten. A file whose name is taken gets a number, and a zip
  or PDF file that exists is an error.
- For PDF files that look like the email on screen, use `renderer="browser"`. It works with the Edge or Chrome
  you have.
- Pictures from the internet stay out, because loading them tells the sender that you opened the email.
  `remote_content=True` loads them.

## Attachments

All invoices of all years, in one directory, or in one zip file when the name ends with `.zip`:

```python
from maildepot import MailData
from maildepot import save_attachments

data = MailData("backups")
save_attachments(data.find(), "invoices", names="*.pdf", subfolder="{year}/{sender}")
save_attachments(data.find(person="grace"), "grace.zip")
```

- `subfolder` can use `{year}`, `{month}`, `{sender}` and `{account}`.
- The same file is saved once per directory. `manifest.csv` lists every email it came with.

## Free space

`free_space()` finds emails online that are safe in the mail home, and `move_to_trash()` moves them to the trash
there. It takes the arguments of [`find()`](#find):

```python
from maildepot import MailHome

home = MailHome("mail-home")
home.add_login("emma@gmail.com", "app password")
home.update()

plan = home.free_space(before="2020", min_size="5 MB")  # deletes nothing
for email in plan.emails:
    print(email.date, email.sender, email.subject, email.size)
for kept in plan.kept:
    print(kept.email.subject, "stays online:", kept.reason)
print(home.move_to_trash(plan), "emails moved")
```

- Take emails out of `plan.emails` to keep them online. Or write them to a CSV file with `write_list()`,
  [edit it](online.md#in-python), and continue with `free_space(delete_list="old.csv")`.
- `move_to_trash()` asks no question. It checks each email again, and leaves those that changed.
- `second_copy="F:/MailHome"` allows only emails that this copy of the mail home holds too.

## Upload

```python
from maildepot import MailHome

home = MailHome("mail-home")
report = home.upload(
    user="you@gmail.com", password="app password", account="emma@example.com", dry_run=True
)
print(report.folders)  # which email folder goes where
```

`to_folder="GitHub"` puts all emails into [one folder](upload.md#everything-into-one-folder) of the server.
[Upload](upload.md) tells what each provider needs, how to upload
[several accounts](upload.md#several-accounts), and how to [sign in to Microsoft](upload.md#microsoft).

## Your own configuration file

In Python, maildepot reads no configuration file. Your script says what it uses. To keep the paths in a file, such as
the [`maildepot.toml`](command-line.md#a-configuration-file) of the command line, load it as a dictionary:

```toml
[merge]
sources = ["backups", "phone"]
to = "mail-home"
include = "contacts"
```

```python
import tomllib  # before Python 3.11: import tomli as tomllib
from pathlib import Path

from maildepot import MailData

settings = tomllib.loads(Path("maildepot.toml").read_text(encoding="utf-8"))["merge"]
data = MailData(*settings["sources"])
data.merge(settings["to"], include=settings["include"])
```

## Recipes

**Which old files can go?**

```python
from pathlib import Path

from maildepot import IncompleteError
from maildepot import MailData

for path in sorted(Path("backups").iterdir()):
    try:
        missing = MailData(path).missing_from("mail-home")
        print(path, "can go" if not missing else f"has {len(missing)} more emails")
    except IncompleteError as error:
        print(path, "must stay:", error)
```

**Count emails by sender**

```python
from collections import Counter

from maildepot import MailHome

senders = Counter(email.address for email in MailHome("mail-home").find())
print(senders.most_common(10))
```

**A conversation as one text file, oldest first**

```python
from pathlib import Path

from maildepot import MailLite

index = MailLite("mail-index.sqlite")
index.update("mail-home")
texts = [f"{email.date} {email.sender}\n{email.body}" for email in index.find(person="grace")]
Path("grace.txt").write_text("\n\n".join(texts), encoding="utf-8")
```

**Every night: update, check, and tell**

```python
from maildepot import IncompleteError
from maildepot import MailHome

home = MailHome("mail-home")
try:
    print(home.update().added, "new emails;", "fine" if home.verify().is_ok else "look at it")
except IncompleteError as error:
    print(error.done.added, "new emails;", error)
```

## Progress and speed

- `MailData("backups", progress=True)` shows a meter with a percentage, and so does `MailHome`.
- `workers=4` reads PST and OST files with four processes. The result is the same. On Windows and macOS, a
  script that uses it needs this around its calls:

  ```python
  from maildepot import MailData

  if __name__ == "__main__":
      MailData("backups", workers=4).merge("mail-home")
  ```

- mbox files are merged at about 65 MB per second, and PST files at 13 to 60 MB per second for each process,
  on a computer with a fast disk. 100 GB of PST files take one to three hours.
- `verify(deep=True)` reads all old mail files again, but does not build the emails of Outlook files anew.
- A few emails are in memory at a time. A `list()` of many emails holds them all, so loop where you can, or
  use a `MailLite`, which reads an email only when you use it.
- The package logs with the standard `logging`, below the name `maildepot`.

## Helpers for other programs

`maildepot.accounts` guesses whose mail a file holds, and writes the guesses to a file you can edit:

```python
from maildepot import MailData
from maildepot.accounts import guess_addresses
from maildepot.accounts import name_accounts_by_address
from maildepot.accounts import write_account_map

mail_files = list(MailData("backups"))
guesses = guess_addresses(mail_files)
write_account_map("accounts.json", name_accounts_by_address(mail_files, guesses))
data = MailData("backups", accounts="accounts.json")
```

`maildepot.folders` knows the names of well-known email folders in several languages:

```python
from maildepot.folders import canonical_folder
from maildepot.folders import register_folder_names

canonical_folder(("Gesendete Elemente",))  # ('Sent',)
register_folder_names({"Skickat": "Sent"})
```

`maildepot.formats` reads the file formats themselves:

```python
from maildepot.formats import PstFile
from maildepot.formats import build_email
from maildepot.formats import iter_mbox

with open("backups/thunderbird/Inbox", "rb") as stream:
    print(sum(1 for _message in iter_mbox(stream)))
with PstFile("backups/outlook.pst") as pst_file:
    for entry in pst_file.iter_entries():
        if entry.message is not None:
            original = build_email(entry.message)  # the bytes of an .eml file
```
