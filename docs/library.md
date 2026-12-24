# Library

| [Overview](../README.md) | **Library** | [Command line](command-line.md) | [Mail](mail.md) | [Upload](upload.md) | [Installation](installation.md) | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|

- **Start:** [your backups](#maildata) · [when something fails](#when-something-fails)
- **Merge:** [merge](#merge) · [add new mail](#add-new-mail) · [check](#check) ·
  [before you delete a backup](#before-you-delete-a-backup)
- **Search:** [find](#find) · [an email](#an-email) · [an index](#search-often-with-an-index)
- **Write files:** [export](#export) · [attachments](#attachments)
- **More:** [upload](#upload) · [recipes](#recipes) · [progress and speed](#progress-and-speed) ·
  [helpers](#helpers-for-other-programs)

The examples use the folders `backups` and `mail`. Replace them with your own.

## MailData

```python
from maildepot import MailData

backups = MailData("backups")
several = MailData("backups", "phone", "backups/outlook.pst")  # folders and files as one
plain = MailData("backups", archives=False)  # not inside zip and tar.gz files
named = MailData("backups", accounts={"*/outlook*.pst": "ali@acme.com"})
turkish = MailData("backups", fallback_charset="cp1254")  # old text that names no charset

for mailbox in backups:
    print(mailbox.kind, mailbox.account, mailbox.folder, mailbox.size)
print(len(backups), "mailboxes;", backups.not_opened)  # archives such as .7z that you must unpack
```

- `MailData` is your scattered old mail, in one or more paths. What `merge` writes is [`MailHome`](#check), and
  [`MailLite`](#search-often-with-an-index) is an index for fast searches, in one SQLite file.
- A mailbox is one source of mail in it: an mbox file, a PST file, a maildir folder.
- Files are recognized by their content, so Thunderbird's `Inbox` without an extension is found.
- The folders are looked through once, when it is first needed. After new files came in, make a new
  `MailData`.
- Everything is only read. No method changes a backup.

## When something fails

```python
from maildepot import IncompleteError
from maildepot import MailData

backups = MailData("backups")
try:
    report = backups.merge("mail")
except IncompleteError as error:
    report = error.done  # the report of everything that worked
    for path, reason in error.failed.items():
        print(path, reason)
```

| Error | Means |
|---|---|
| `IncompleteError` | some mailboxes could not be read, the others are done |
| `DestinationError` | the target is no place for a tree, or the tree was changed; nothing was written |
| `ExportError`, `UploadError`, `SearchIndexError` | a file cannot be written, the server refuses, the index is missing |
| `ConfigError` | an argument is wrong; the message names the accepted values |
| `FileNotFoundError` | a folder you named does not exist |
| `MaildepotError` | the base class of all of them, except `FileNotFoundError` |

`find()` yields the emails of all other mailboxes first and raises at the end. If you do not care,
`find(skip_unreadable=True)` only logs what it could not read.

## Merge

```python
from maildepot import MailData

backups = MailData("backups")
plan = backups.merge("mail", dry_run=True)  # reads and counts, writes nothing
report = backups.merge(
    "mail",
    scope="account",  # an email once per account, not once per folder
    include=["contacts", "calendar"],  # of Outlook
    split_by_year=True,  # Inbox/2019, Inbox/2020
    max_size="2 GB",  # then Inbox-002
)
print(report.written, report.duplicates, report.errors)
for result in report.results:
    print(result.status, result.source, result.written)
```

- You get one mbox file per folder, sorted by account. [Mail](mail.md#the-tree) shows the tree and
  its reports.
- `collapse="Inbox"` puts the mail of the folders below `Inbox` into `Inbox` itself.
- `dedup=False` keeps every copy.
- `merge_aliases=True` makes one account of several addresses of one person.

## Add new mail

```python
from maildepot import MailData

MailData("backups").merge("mail")
report = MailData("backups", "phone").merge("mail")  # later, with one more folder
print(report.added, "new emails")
```

- What was merged and did not change is not read again.
- The options that shape the tree must stay the same: `scope`, `dedup`, `split_by_year`, `max_size`,
  `collapse`, and `keep_folder_names` and `gmail_labels` of `MailData`.
- Did you open the tree with Thunderbird, and did it change files? Then the merge stops and names
  them. `accept_changes=True` goes on with the tree as it is now. Mail you deleted there comes back
  if a backup still has it.

## Check

```python
from maildepot import MailData
from maildepot import MailHome

MailData("backups").merge("mail")
tree = MailHome("mail", workers=1)
tree.verify().is_ok  # True
report = tree.verify(deep=True)  # reads every backup again
for problem in report.problems:
    print(problem.kind, problem.path, problem.detail)
```

`verify()` checks that all files are there with their size and number of emails. With `deep=True` it
also looks for every email of every backup in the tree.

## Before you delete a backup

```python
from maildepot import MailData

MailData("backups").merge("mail")
missing = MailData("phone").missing_from("mail")
if missing:
    print(len(missing), "emails are only on the phone, such as", missing[0].subject)
else:
    print("The tree has everything.")
```

`missing_from()` reads the tree itself and not what a merge remembered. It raises `IncompleteError`
when something could not be read, because that may hold more.

## Find

```python
from maildepot import MailData
from maildepot import MailHome

backups = MailData("backups")
for email in backups.find("invoice"):  # anywhere in the email
    print(email.date, email.sender, email.subject)

backups.find(sender="bank", after="2019", before="2020-07")
backups.find(person=["veli", "ayse@acme.com"])  # sent or received
backups.find(subject="offer", has_attachments=True, unread=True)
backups.find(attachment="*.pdf", min_size="5 MB")
backups.find(account="ali@*", folder=["Inbox", "Inbox/*"])
backups.find(subject=r"^(re|fw): .*contract", regex=True)

backups.merge("mail")
newest = list(MailHome("mail").find(sender="bank"))  # a merged tree is searched the same way
```

- An email must meet every argument. A list matches when one of its values does.
- Upper and lower case and accents do not matter: `cagri` finds `Çağrı`.
- `find()` is a generator: it reads while you loop, and starts again when you call it again.
- Each email comes once, even if several backups have it. `unique=False` gives every copy.
- Dates are days in UTC. `after` includes the day, `before` does not.

## An email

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

```python
from maildepot import MailData
from maildepot import MailLite

index = MailLite("mail.sqlite")
index.update(MailData("backups"))  # reads everything once; later only what changed
for email in index.find("invoice", after="2019"):
    print(email.date, email.subject)
```

- It takes the arguments of `find()` and answers in a moment. The emails come sorted by date.
- Words are found from their start: `invoice` finds `invoices`, but `voice` does not.
- The backups must stay where they are: attachments and `data` are read from them when you use them.

## Export

```python
from maildepot import MailData
from maildepot import export

backups = MailData("backups")
export(backups.find(person="bank"), "found")  # .eml files, sorted by account and folder
export(backups.find(person="bank"), "found.zip", "html")  # one zip file
export(backups.find(person="bank"), "flat", "txt", flat=True, attachments=True)
files = export(backups.find(subject="invoice"), "planned", "md", dry_run=True)
```

| Format | You get |
|---|---|
| `"eml"` | the email byte for byte; any mail program opens it |
| `"mbox"` | one file per folder, for Thunderbird |
| `"txt"`, `"md"` | the text, with the headers above it |
| `"html"` | the email as it looks, with its images inside the file |
| `"pdf"`, `"png"` | pages or one picture; needs an [extra](installation.md#extras) |

- Nothing is overwritten. A file whose name is taken gets a number, and a zip file that exists is an
  error.
- For PDF files that look like the email on screen, use `renderer="browser"`. It works with the Edge
  or Chrome you have.
- Images from the internet stay out, because loading them tells the sender that you opened the email.
  `remote_content=True` loads them.

## Attachments

```python
from maildepot import MailData
from maildepot import save_attachments

backups = MailData("backups")
save_attachments(backups.find(), "invoices", names="*.pdf", subfolder="{year}/{sender}")
save_attachments(backups.find(person="veli"), "veli.zip")
```

- `subfolder` can use `{year}`, `{month}`, `{sender}` and `{account}`.
- The same file is saved once per folder. `manifest.csv` lists every email it came with.

## Upload

```python
from maildepot import MailData
from maildepot import MailHome

MailData("backups").merge("mail")
tree = MailHome("mail")
report = tree.upload(
    "imap.gmail.com", "ali@gmail.com", "app password", account="ali@acme.com", dry_run=True
)
print(report.folders)  # which folder goes where
```

[Upload](upload.md) tells what each provider needs, and how to sign in to Microsoft.

## Recipes

**Count mail by sender**

```python
from collections import Counter

from maildepot import MailData

senders = Counter(email.address for email in MailData("backups").find())
print(senders.most_common(10))
```

**A conversation as one text file, oldest first**

```python
from pathlib import Path

from maildepot import MailLite

index = MailLite("mail.sqlite")
index.update("backups")
texts = [f"{email.date} {email.sender}\n{email.body}" for email in index.find(person="veli")]
Path("veli.txt").write_text("\n\n".join(texts), encoding="utf-8")
```

**Which old backups can go?**

```python
from pathlib import Path

from maildepot import IncompleteError
from maildepot import MailData

MailData("backups").merge("mail")
for backup in Path("backups").iterdir():
    try:
        missing = MailData(backup).missing_from("mail")
        print(backup, "can go" if not missing else f"has {len(missing)} more emails")
    except IncompleteError as error:
        print(backup, "must stay:", error)
```

**Every month: merge, check, and tell**

```python
from maildepot import MailData
from maildepot import MailHome

report = MailData("backups").merge("mail")
print(report.added, "new emails;", "fine" if MailHome("mail").verify().is_ok else "look at the tree")
```

## Progress and speed

- `MailData("backups", progress=True)` shows a meter with a percentage, also for `MailHome`.
- `workers=4` reads PST and OST files with four processes. The result is the same. On Windows and
  macOS a script that uses it needs this around its calls:

  ```python
  from maildepot import MailData

  if __name__ == "__main__":
      MailData("backups", workers=4).merge("mail")
  ```

- mbox files are merged at about 65 MB per second, and PST files at 13 to 60 MB per second for each
  process, on a computer with a fast disk. 100 GB of PST files take one to three hours.
- `verify(deep=True)` reads all backups again, but does not build the emails of Outlook files anew.
- A few emails are in memory at a time. A `list()` of many emails holds them all, so loop where you
  can, or search with a `MailLite`, which reads an email only when you use it.
- The package logs with the standard `logging`, below the name `maildepot`.

## Helpers for other programs

`maildepot.accounts` guesses whose mail a mailbox holds and writes the guesses to a file you can edit:

```python
from maildepot import MailData
from maildepot.accounts import guess_addresses
from maildepot.accounts import name_accounts_by_address
from maildepot.accounts import write_account_map

mailboxes = list(MailData("backups"))
guesses = guess_addresses(mailboxes)
write_account_map("accounts.json", name_accounts_by_address(mailboxes, guesses))
backups = MailData("backups", accounts="accounts.json")
```

`maildepot.folders` knows the names of well-known folders in several languages:

```python
from maildepot.folders import canonical_folder
from maildepot.folders import register_folder_names

canonical_folder(("Gesendete Elemente",))  # ('Sent',)
register_folder_names({"Envoyés": "Sent"})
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
