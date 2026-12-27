# API reference

| [Overview](../README.md) | [Library](library.md) | [Command line](command-line.md) | [Mail](mail.md) | [Online](online.md) | [Upload](upload.md) | [Installation](installation.md) | **API reference** |
|---|---|---|---|---|---|---|---|

Every public name, with its arguments and defaults. To learn how they work together, read
[Library](library.md).

A **mail file** here is a file or directory that holds many emails, such as a PST file. A **mail home** is the
directory that `merge()` writes; arguments called `tree` take one.

- **Objects:** [MailData](#maildata) · [MailHome](#mailhome) · [MailLite](#maillite)
- **Search:** [find](#find) · [Email](#email)
- **Functions:** [export, save_attachments](#functions)
- **Results:** [reports](#reports) · [Mailbox](#mailbox) · [errors](#errors)
- **For other programs:** [helper modules](#helper-modules)

Paths can be `str` or `Path`. Where several texts are expected, pass a list; for one, the text is enough.
Sizes are bytes, or text such as `"5 MB"`. Dates are `date`, `datetime`, or text such as `"2019"`, `"2019-03"`
or `"2019-03-05"`.

## MailData

`MailData(*paths, ...)`: the mail files in one or more places. They are only read, and only `move_to()`
moves them.

| Option | Default | Meaning |
|---|---|---|
| `kinds` | `()` | only these kinds, such as `"pst"` or `["pst", "mbox"]`; `()` is every kind |
| `min_size` | `None` | only mail files at least this large |
| `exclude` | `()` | leave out files and directories by name, as `"*.bak"`, or by path, as `"D:/Windows"` |
| `archives` | `True` | also look into `.zip`, `.tar.gz` and `.gz` files, and `.7z` with the extra `7z` |
| `accounts` | `None` | account names by path pattern: a dict, or a JSON file |
| `keep_folder_names` | `False` | do not rename `Sent Items` to `Sent` and the like |
| `gmail_labels` | `True` | sort a Gmail Takeout file into email folders by its labels |
| `fallback_charset` | `None` | the charset of old text that names none; `None` is the one of this computer |
| `workers` | `1` | how many processes read a large PST or OST file |
| `progress` | `False` | draw progress meters |
| `limits` | 200 times its size | how much is read from an archive: `ExtractionLimits` of `crawler.archives` |

| Method or attribute | Returns | Does |
|---|---|---|
| `merge(to, ...)` | `MergeReport` | [merges](#merge) all emails into one mail home |
| `find(text=None, *, ...)` | iterator of `Email` | [searches](#find) |
| `copy_to(directory, *, flat=False, unpack=False, name_by_account=False, dry_run=False)` | dict of old to new `Path` | [copies](#copy_to-and-move_to) the mail files |
| `move_to(directory, *, flat=False, dry_run=False)` | dict of old to new `Path` | [moves](#copy_to-and-move_to) them |
| `missing_from(tree)` | list of `Email` | the emails that a mail home, or other `MailData`, does not have |
| `not_opened` | list of paths | archives of formats that are not opened |
| `for mail_file in data`, `len(data)` | `Mailbox` | each mail file; how many |

### Merge

`merge(to, *, ...)` writes to a new or empty directory, or adds to the mail home of an earlier merge.

| Option | Default | Meaning |
|---|---|---|
| `dry_run` | `False` | read and count, write nothing |
| `include` | `()` | also `"contacts"`, `"calendar"`, `"tasks"`, `"notes"`, `"other"` or `"all"` |
| `dedup` | `True` | leave out copies |
| `scope` | `"folder"` | where an email is kept once: in each mail `"folder"`, each `"account"`, or `"all"` |
| `split_by_year` | `False` | an email folder per year |
| `max_size` | `None` | start a new file before one grows larger |
| `collapse` | `()` | put the email folders inside these into them; `"all"` for every one |
| `keep_account_names` | `False` | name accounts by their files, not by address |
| `merge_aliases` | `False` | one account for several addresses of one person |
| `accept_changes` | `False` | go on after a mail program changed the mail home |
| `checkpoint_every` | `1000` | save the progress after so many items |
| `csv_encoding` | `"utf-8-sig"` | encoding of the reports |

### copy_to and move_to

- **No file is overwritten.** One whose name is taken gets a number, such as `outlook-01.pst`, or stays out
  when the content is the same.
- The files keep the directories they are in. With `flat` they go straight into `directory`; `.eml` files,
  maildirs and Apple Mail's files keep theirs.
- Copies of another file, mail homes and unreadable files are left where they are. An archive is taken as a
  whole. `copy_to(directory, unpack=True)` takes only the mail files in it; the archive stays, and the old path
  of a file has `!/` after the archive.
- With `name_by_account`, files go straight into `directory` and are named after the address of their mail:
  `emma@example.com-1.pst`, or `emma@example.com-Inbox-1.mbox` for one email folder. A file whose emails don't
  say whose they are keeps its name.
- `mail-files.csv` in `directory` lists the origin, size and SHA-256 checksum of each file.
- `IncompleteError` comes at the end when a file could not be taken; its `done` has the others.

## MailHome

`MailHome(path, *, fallback_charset=None, workers=1, progress=False)`: the merged mail, in the directory
that `merge()` wrote. A directory that does not exist, or is empty, becomes a mail home with the first `add_login()` or
`add_source()`.

| Method or attribute | Returns | Does |
|---|---|---|
| `verify(*, deep=False)` | `VerifyReport` | checks its files; with `deep`, also that every email of the old mail files is in it |
| `find(text=None, *, ...)` | iterator of `Email` | [searches](#find) |
| `update(*, online=True, max_per_day=None, accept_changes=False, dry_run=False, passwords=None)` | `UpdateReport` | adds new emails from its `sources` |
| `sources` | list of texts | where `update()` looks: paths, then the users of online accounts |
| `add_source(path)` | `None` | also looks at this directory or file from now on |
| `add_login(user, password=None, *, token=None, host=None, account=None, port=None, security=None, password_env=None)` | `bool` | also downloads from this online account from now on; tells whether the password or sign-in is saved |
| `remove_source(name)` | `bool` | forgets one of the `sources`; its emails stay |
| `free_space(text=None, *, ...)` | `FreeSpaceReport` | finds emails online that are safe here; deletes nothing |
| `write_list(report, path)` | `None` | writes the `emails` of that report to a new CSV file, to edit them |
| `move_to_trash(report, *, passwords=None)` | `int` | moves the `emails` of that report to the trash online |
| `upload(host=None, user=None, password=None, *, token=None, account=None, folders=(), folder_prefix='', to_folder=None, port=None, security=None, timeout=60.0, dry_run=False)` | `UploadReport` | copies an account to an IMAP server |
| `accounts` | list of names | the accounts in it |
| `path` | `Path` | its directory |
| `for mail_file in home` | `Mailbox` | each mbox file |

- `host` of `add_login()` is known for Gmail, iCloud, Outlook.com, Yahoo, AOL, Yandex, Fastmail and Proton Mail Bridge, and
  with a `MicrosoftLogin`. `account` is the account here for its
  emails; without it, the address. `password_env` names an environment variable that is read at each update.
- `max_per_day` limits what is downloaded from each online account in 24 hours, such as `"1 GB"`. Without it, Gmail
  has a limit of 2 GB. `passwords` maps users to passwords that are not saved.
- `free_space()` takes the arguments of [`find()`](#find) except `unique` and `skip_unreadable`, and also
  `include_starred=False`, `second_copy=None` (the path of another copy of the mail home), `delete_list=None` and `passwords=None`.
- `delete_list` is a file from `write_list()` or `free-space --write-list`. Only the emails that it still says to delete are
  looked at, so it takes no filters.
- `token` of `add_login()` is a `MicrosoftLogin`, for Microsoft 365 and Outlook.com. For `upload()`, it can also be a token as
  text, or a function that returns one.
- `folder_prefix` puts email folders that the server has no place for inside one of that name. `to_folder` puts all emails
  into one email folder of the server. Give one of them.
- `security` is `"ssl"`, `"starttls"` or `"none"`.

### MicrosoftLogin

`MicrosoftLogin(client_id, *, tenant='common', cache=None, browser=False, show=print)`: signs in to Microsoft 365 and
Outlook.com. It needs the extra `online`.

| Argument or method | Meaning |
|---|---|
| `client_id` | the ID of the [app you registered](online.md#register-an-app) |
| `tenant` | `"common"`, `"consumers"` for Outlook.com, `"organizations"`, or the ID or domain of one |
| `cache` | a file that keeps the sign-in; without it, `add_login()` uses the password store of the computer |
| `browser` | `True` opens the sign-in page on this computer; `False` shows a code to enter on any device |
| `show` | a function that gets the text for the person; with `None`, nobody is asked, and a sign-in that no longer works is an error |
| `token()` | returns a valid token, and lets the person sign in if that is needed |

## MailLite

`MailLite(path='maildepot-index.sqlite', *, fallback_charset=None)`: an index for fast searches, in one
SQLite file.

| Method | Returns | Does |
|---|---|---|
| `update(mailboxes)` | `IndexReport` | reads the emails of `MailData`, a `MailHome` or a path; later only what changed |
| `find(text=None, *, ...)` | iterator of `Email` | [searches](#find); by date |

## Find

`MailData`, `MailHome` and `MailLite` have the same `find(text=None, *, ...)`.

| Option | Default | Finds emails |
|---|---|---|
| `text` | `None` | with this in the subject, text, sender, recipients or attachment names |
| `sender` | `None` | from somebody whose name or address has this |
| `to` | `None` | to somebody like that |
| `person` | `None` | from or to somebody like that |
| `subject` | `None` | with this in the subject |
| `body` | `None` | with this in the text |
| `attachment` | `None` | with an attachment such as `"*.pdf"` |
| `after` | `None` | sent on this day or later |
| `before` | `None` | sent before this day |
| `min_size` | `None` | at least this large |
| `max_size` | `None` | at most this large |
| `account` | `None` | in an account such as `"emma@*"` |
| `folder` | `None` | in an email folder such as `"Inbox"` or `"Inbox/*"` |
| `unread` | `None` | unread with `True`, read with `False` |
| `has_attachments` | `None` | with or without attachments |
| `regex` | `False` | the texts are regular expressions |
| `unique` | `True` | `False`: every copy of an email |
| `skip_unreadable` | `False` | `True`: no error at the end for mail files that cannot be read |

## Email

| Attribute | Meaning |
|---|---|
| `date` | `datetime` with a time zone, or `None` |
| `sender` | such as `Emma Clark <emma@example.com>` |
| `address` | the address of the sender, in lower case |
| `recipients` | everybody it was sent to |
| `subject` | the subject |
| `body` | the text, without HTML |
| `attachments` | list of `Attachment`: `name`, `content_type`, `size` and `data`, the bytes |
| `data` | the whole email as bytes |
| `size` | its size in bytes |
| `is_unread` | whether it is marked unread |
| `message_id` | the `Message-ID` header |
| `account` | the account it is in |
| `folder` | its email folder, such as `Inbox/2019` |
| `mailbox` | the `Mailbox` it was found in |
| `is_loaded` | whether `data` is there without reading the mail file again |

## Functions

| Function | Returns | Does |
|---|---|---|
| `export(emails, to, format='eml', *, attachments=False, flat=False, renderer='text', browser=None, pdf_font=None, remote_content=False, fallback_charset=None, dry_run=False)` | list of paths | writes emails to `to` |
| `save_attachments(emails, to, *, names=(), subfolder='', csv_encoding='utf-8-sig', fallback_charset=None, dry_run=False)` | list of paths | saves attachments to `to` |

**The name you give as `to` decides what you get:**

| `to` | `export` | `save_attachments` |
|---|---|---|
| `"found"` | a directory with one file per email | a directory with the attachments |
| `"found.zip"` | one zip file with the same files | one zip file with the same files |
| `"found.pdf"` | one PDF with all emails, the oldest first, and a bookmark for each | |

```python
from maildepot import MailData
from maildepot import export
from maildepot import save_attachments

data = MailData("backups")
export(data.find(sender="bank"), "found")  # a directory
export(data.find(sender="bank"), "found.zip")  # one zip file
save_attachments(data.find(sender="bank"), "invoices.zip", names="*.pdf")
```

- `emails` is what `find()` returned, a list of emails, or one email.
- `format` is `"eml"`, `"mbox"`, `"txt"`, `"md"`, `"html"`, `"pdf"` or `"png"`.
  `"found.pdf"` needs none of them, and takes no `attachments`.
- Nothing is overwritten. A file whose name is taken gets a number, and a `.zip` or `.pdf` that exists raises
  `ExportError`.
- `renderer`, for PDF and PNG, is `"text"`, `"browser"` or `"xhtml2pdf"`. `browser` names one, such as
  `"msedge"`.
- `subfolder` can use `{year}`, `{month}`, `{sender}` and `{account}`.
- When no email is found, nothing is written, and the list is empty.

## Reports

**MergeReport**, from `merge()`. The numbers are for all mail files in this call, also those merged before.

| Attribute | Meaning |
|---|---|
| `written`, `added` | emails of these mail files that are in the mail home; those that this run wrote |
| `duplicates` | copies left out |
| `errors`, `issues` | items that could not be read; emails that were kept but lack something |
| `messages`, `skipped` | items read; contacts and the like that were not asked for |
| `items` | contacts and the like that were written, by kind |
| `results` | one entry per mail file: `source`, `status` (`"merged"`, `"done"`, `"copy"` or `"failed"`), `error` and its numbers |
| `failures`, `not_opened` | mail files that could not be read, with the reason; archives that were not opened |
| `files`, `bytes_written` | the mbox files written, from the directory `destination`; their size |
| `addresses`, `address_bases`, `address_aliases` | the address of each account, what it was guessed from, other addresses |
| `resumed`, `dry_run` | whether the mail home was there before; whether this was a dry run |

**VerifyReport**, from `verify()`:

| Attribute | Meaning |
|---|---|
| `is_ok` | whether there is no problem |
| `problems` | list with `kind`, `path` and `detail` |
| `files`, `messages` | what was checked in the mail home `destination` |
| `sources`, `source_messages` | what was read again with `deep=True` |

The `kind` of a problem is `"missing"`, `"size"` or `"count"` for a file of the mail home, `"unfinished"` or
`"unread"` for an old mail file that could not be read to its end, and `"not-merged"` for emails that are
not in the mail home. [What to do](command-line.md#when-verify-finds-a-problem) depends on it.

**UpdateReport**, from `update()` of a `MailHome`:

| Attribute | Meaning |
|---|---|
| `added` | new emails in the mail home `destination` |
| `sources` | one entry per place: `name`, `added`, `waiting` (for the next run, because of the daily limit), `unreadable`, `error` and `is_online` |
| `problems` | files of the mail home that are not as they were just written |
| `failures` | what could not be read or is wrong, with the reason |
| `dry_run` | whether nothing was written |

**FreeSpaceReport**, from `free_space()`:

| Attribute | Meaning |
|---|---|
| `emails` | the emails that can go, each with `date`, `sender`, `subject`, `account`, `folder`, `size` and `attachments` |
| `size` | their size online, in bytes |
| `kept` | the emails that stay online, each with `email` and `reason` |
| `not_downloaded` | how many emails `update()` has to download first |
| `include_starred` | whether starred emails can go too |
| `moved` | the emails that `move_to_trash()` moved |
| `failures` | accounts and mail files that could not be read, with the reason |

**UploadReport**, from `upload()`:

| Attribute | Meaning |
|---|---|
| `uploaded`, `already`, `failed` | emails sent, sent by an earlier run, refused |
| `failures` | the email folder and reason of each refused one |
| `folders` | the email folder on the server for each one here |
| `account`, `bytes_uploaded`, `dry_run` | what was uploaded, and how much |

**IndexReport**, from `update()`:

| Attribute | Meaning |
|---|---|
| `indexed`, `unchanged` | mail files read, and those left as they were |
| `messages` | emails added |
| `failed`, `failures` | how many mail files could not be read, and why |
| `path` | the index file |

## Mailbox

One mail file: what `MailData` and `MailHome` give you in a loop.

| Attribute | Meaning |
|---|---|
| `path`, `member` | the file or directory; its name in the archive, or `None` |
| `location` | both as one text, such as `old.zip!/Mail/Inbox` |
| `kind` | `"pst"`, `"ost"`, `"mbox"`, `"eml"`, `"emlx"`, `"msg"`, `"maildir"`, or `"unknown"` with an `error` |
| `account`, `folder` | whose it is; its email folder, empty for Outlook files, which hold many |
| `folder_path` | the email folder as a tuple |
| `size` | in bytes, or `None` |
| `copy_of` | the location of an earlier file with the same content, which is not read twice |
| `error` | why it cannot be read, or `None` |
| `warning` | what is wrong with a file that can be read in part, such as a PST file that is cut off, or `None` |
| `is_pst`, `is_directory` | an Outlook data file; a directory of files |
| `named` | whether the account name was given and not guessed |

## Errors

| Error | Base | Means |
|---|---|---|
| `MaildepotError` | `Exception` | any error of this package |
| `IncompleteError` | `MaildepotError` | some mail files failed; `.done` has the result, `.failed` the reasons by path |
| `ConfigError` | `MaildepotError` | a wrong argument or configuration file |
| `DestinationError` | `MaildepotError` | not a place for a mail home, or one that a mail program changed |
| `ExportError` | `MaildepotError` | an email cannot be written this way |
| `SearchIndexError` | `MaildepotError` | no index, or not one of this package |
| `ServerError` | `MaildepotError` | a mail server cannot be reached or refuses |
| `UploadError` | `ServerError` | the same, in an upload |

`__version__` is the version of the package.

## Names of 2.0

`Mailboxes`, `MailTree` and `MailIndex` are the names that `MailData`, `MailHome` and `MailLite` had in
2.0.0. They still work, with a `DeprecationWarning`, until 3.0.

## Helper modules

They do parts of the work for other programs.

**`maildepot.accounts`**

| Name | Does |
|---|---|
| `guess_addresses(mailboxes)` | returns an `AddressGuess` by location: `address`, `basis` and `aliases` |
| `name_accounts_by_address(mailboxes, guesses)` | returns the mail files with these account names |
| `merge_alias_accounts(mailboxes, guesses)` | gives the addresses of one person one name |
| `write_account_map(path, mailboxes)` | writes the names to a JSON file, for `accounts=` |
| `AccountMap` | such a file or dict: `AccountMap.from_file(path)`, `.account_for(location)` |
| `BASIS_SENT`, `BASIS_RECEIVED`, `BASIS_STORE` | what a guess rests on: sent mail, received mail, the name of the file |

**`maildepot.folders`**

| Name | Does |
|---|---|
| `canonical_folder(folder, *, role=None, keep_names=False)` | returns the email folder a merge would use |
| `register_folder_names(names)` | adds names such as `{"Skickat": "Sent"}` |
| `load_folder_names(path)` | reads them from a JSON file |
| `WELL_KNOWN_FOLDER_NAMES` | the names it knows |

**`maildepot.formats`**

| Name | Does |
|---|---|
| `iter_mbox(stream)` | yields each `MboxMessage` of an mbox file: `from_line` and `data` |
| `PstFile` | an open Outlook file, for `with`; `.iter_entries()` yields a `PstEntry` with `folder`, `message` and `error` |
| `build_email(message, *, extra_headers=None, issues=None)` | makes the bytes of an email from a `MapiMessage` |
| `MapiMessage`, `MapiAttachment`, `PropertyBag` | an item, its attachments and their properties |
| `fingerprint(data, *, quoted=True)` | what two copies of an email have in common; `quoted=False` for an email that is not from an mbox file |
