# API reference

| [Overview](../README.md) | [Library](library.md) | [Command line](command-line.md) | [Mail](mail.md) | [Upload](upload.md) | [Installation](installation.md) | **API reference** |
|---|---|---|---|---|---|---|

- **Objects:** [MailData](#maildata) · [MailHome](#mailhome) · [MailLite](#maillite)
- **Search:** [find](#find) · [Email](#email)
- **Functions:** [export, save_attachments](#functions)
- **Results:** [reports](#reports) · [Mailbox](#mailbox) · [errors](#errors)
- **For other programs:** [helper modules](#helper-modules)

Paths can be `str` or `Path`. Where several texts are expected, pass a list; for one, the text is enough.
Sizes are bytes, or text such as `"5 MB"`. Dates are `date`, `datetime`, or text such as `"2019"`, `"2019-03"`
or `"2019-03-05"`.

## MailData

`MailData(*paths, ...)`: your scattered old mail, in one or more folders or files. It is only read.

| Option | Default | Meaning |
|---|---|---|
| `archives` | `True` | also look into zip, tar.gz and gz files |
| `accounts` | `None` | account names by path pattern: a dict, or a JSON file |
| `keep_folder_names` | `False` | do not rename `Sent Items` to `Sent` and the like |
| `gmail_labels` | `True` | sort a Gmail Takeout file into folders by its labels |
| `fallback_charset` | `None` | the charset of old text that names none; `None` is the one of this computer |
| `workers` | `1` | how many processes read a large PST or OST file |
| `progress` | `False` | draw progress meters |
| `limits` | `DEFAULT_EXTRACTION_LIMITS` | how much is read from an archive: `ExtractionLimits` of `crawler.archives` |

| Method or attribute | Returns | Does |
|---|---|---|
| `merge(to, ...)` | `MergeReport` | [merges](#merge) everything into one tree |
| `find(text=None, *, ...)` | iterator of `Email` | [searches](#find) |
| `missing_from(tree)` | list of `Email` | what a tree, or other `MailData`, does not have |
| `not_opened` | list of paths | archives of formats that are not opened |
| `for mailbox in backups`, `len(backups)` | `Mailbox` | each mailbox; how many |

### Merge

`merge(to, *, ...)` writes to a new or empty folder, or adds to the tree of an earlier merge.

| Option | Default | Meaning |
|---|---|---|
| `dry_run` | `False` | read and count, write nothing |
| `include` | `()` | also `"contacts"`, `"calendar"`, `"tasks"`, `"notes"`, `"other"` or `"all"` |
| `dedup` | `True` | leave out copies |
| `scope` | `"folder"` | where a copy counts: `"folder"`, `"account"` or `"all"` |
| `split_by_year` | `False` | a folder per year |
| `max_size` | `None` | start a new file before one grows larger |
| `collapse` | `()` | put the folders below these into them; `"all"` for every folder |
| `keep_account_names` | `False` | name accounts by their files, not by address |
| `merge_aliases` | `False` | one account for several addresses of one person |
| `accept_changes` | `False` | go on after a mail program changed the tree |
| `checkpoint_every` | `1000` | save the progress after so many items |
| `csv_encoding` | `"utf-8-sig"` | encoding of the reports |

## MailHome

`MailHome(path, *, fallback_charset=None, workers=1, progress=False)`: the organized mail that `merge()` wrote, in one folder.

| Method or attribute | Returns | Does |
|---|---|---|
| `verify(*, deep=False)` | `VerifyReport` | checks the files; with `deep`, also every email of every backup |
| `find(text=None, *, ...)` | iterator of `Email` | [searches](#find) |
| `upload(host, user, password=None, *, token=None, account=None, folders=(), folder_prefix='', port=None, security='ssl', timeout=60.0, dry_run=False)` | `UploadReport` | copies an account to an IMAP server |
| `accounts` | list of names | the accounts in the tree |
| `path` | `Path` | the folder of the tree |
| `for mailbox in tree` | `Mailbox` | each mail file |

- `token` is a `MicrosoftLogin`, a token as text, or a function that returns one.
- `security` is `"ssl"`, `"starttls"` or `"none"`.

`MicrosoftLogin(client_id, *, tenant="common", cache=None, show=print)`: signs in to Microsoft. `cache` is a file
that keeps the sign-in, and `show` gets the text with the code. `token()` returns a valid token.

## MailLite

`MailLite(path='maildepot-index.sqlite', *, fallback_charset=None)`: an index for fast searches, in one SQLite file.

| Method | Returns | Does |
|---|---|---|
| `update(mailboxes)` | `IndexReport` | reads `MailData`, a `MailHome` or a path; only what changed |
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
| `account` | `None` | in an account such as `"ali@*"` |
| `folder` | `None` | in a folder such as `"Inbox"` or `"Inbox/*"` |
| `unread` | `None` | unread with `True`, read with `False` |
| `has_attachments` | `None` | with or without attachments |
| `regex` | `False` | the texts are regular expressions |
| `unique` | `True` | `False`: every copy of an email |
| `skip_unreadable` | `False` | `True`: no error at the end for mailboxes that cannot be read |

## Email

| Attribute | Meaning |
|---|---|
| `date` | `datetime` with a time zone, or `None` |
| `sender` | such as `Ali Veli <ali@acme.com>` |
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
| `folder` | its folder, such as `Inbox/2019` |
| `mailbox` | the `Mailbox` it was found in |
| `is_loaded` | whether `data` is there without reading the mailbox again |

## Functions

| Function | Returns | Does |
|---|---|---|
| `export(emails, to, format='eml', *, attachments=False, flat=False, renderer='text', browser=None, pdf_font=None, remote_content=False, fallback_charset=None, dry_run=False)` | list of paths | writes emails to a folder or a `.zip` file |
| `save_attachments(emails, to, *, names=(), subfolder='', csv_encoding='utf-8-sig', fallback_charset=None, dry_run=False)` | list of paths | saves attachments to a folder or a `.zip` file |

- `emails` is what `find()` returned, a list of emails, or one email.
- `format` is `"eml"`, `"mbox"`, `"txt"`, `"md"`, `"html"`, `"pdf"` or `"png"`.
- `renderer`, for PDF and PNG, is `"text"`, `"browser"` or `"xhtml2pdf"`. `browser` names one, such as `"msedge"`.
- `subfolder` can use `{year}`, `{month}`, `{sender}` and `{account}`.
- When no email is found, nothing is written, and the list is empty.

## Reports

**MergeReport**, from `merge()`. The numbers are for all backups in this call, also those merged before.

| Attribute | Meaning |
|---|---|
| `written`, `added` | emails of these backups that are in the tree; those that this run wrote |
| `duplicates` | copies left out |
| `errors`, `issues` | items that could not be read; emails that were kept but lack something |
| `messages`, `skipped` | items read; contacts and the like that were not asked for |
| `items` | contacts and the like that were written, by kind |
| `results` | one entry per mailbox: `source`, `status` (`"merged"`, `"done"`, `"copy"` or `"failed"`), `error` and its numbers |
| `failures`, `not_opened` | mailboxes that could not be read, with the reason; archives that were not opened |
| `files`, `bytes_written` | the mail files, from the folder `destination`; their size |
| `addresses`, `address_bases`, `address_aliases` | the address of each account, what it was guessed from, other addresses |
| `resumed`, `dry_run` | whether the tree was there before; whether this was a dry run |

**VerifyReport**, from `verify()`:

| Attribute | Meaning |
|---|---|
| `is_ok` | whether there is no problem |
| `problems` | list with `kind`, `path` and `detail` |
| `files`, `messages` | what was checked in the tree `destination` |
| `sources`, `source_messages` | what was read again with `deep=True` |

The `kind` of a problem is `"missing"`, `"size"` or `"count"` for a file of the tree, `"unfinished"` or
`"unread"` for a backup that could not be read to its end, and `"not-merged"` for emails that are not in
the tree.

**UploadReport**, from `upload()`:

| Attribute | Meaning |
|---|---|
| `uploaded`, `already`, `failed` | emails sent, sent by an earlier run, refused |
| `failures` | the folder and reason of each refused one |
| `folders` | the folder on the server for each folder |
| `account`, `bytes_uploaded`, `dry_run` | what was uploaded, and how much |

**IndexReport**, from `update()`:

| Attribute | Meaning |
|---|---|
| `indexed`, `unchanged` | mailboxes read, and those left as they were |
| `messages` | emails added |
| `failed`, `failures` | how many mailboxes could not be read, and why |
| `path` | the index file |

## Mailbox

| Attribute | Meaning |
|---|---|
| `path`, `member` | the file or folder; its name in the archive, or `None` |
| `location` | both as one text, such as `old.zip!/Mail/Inbox` |
| `kind` | `"pst"`, `"ost"`, `"mbox"`, `"eml"`, `"emlx"`, `"msg"`, `"maildir"`, or `"unknown"` with an `error` |
| `account`, `folder` | whose it is; its folder, empty for Outlook files, which hold many |
| `folder_path` | the folder as a tuple |
| `size` | in bytes, or `None` |
| `copy_of` | the location of an earlier file with the same content, which is not read twice |
| `error` | why it cannot be read, or `None` |
| `is_pst`, `is_directory` | an Outlook data file; a folder of files |
| `named` | whether the account name was given and not guessed |

## Errors

| Error | Base | Means |
|---|---|---|
| `MaildepotError` | `Exception` | any error of this package |
| `IncompleteError` | `MaildepotError` | some mailboxes failed; `.done` has the result, `.failed` the reasons by path |
| `ConfigError` | `MaildepotError` | a wrong argument or configuration file |
| `DestinationError` | `MaildepotError` | not a place for a tree, or a tree that was changed |
| `ExportError` | `MaildepotError` | an email cannot be written this way |
| `SearchIndexError` | `MaildepotError` | no index, or not one of this package |
| `UploadError` | `MaildepotError` | the server cannot be reached or refuses |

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
| `name_accounts_by_address(mailboxes, guesses)` | returns the mailboxes with these account names |
| `merge_alias_accounts(mailboxes, guesses)` | gives the addresses of one person one name |
| `write_account_map(path, mailboxes)` | writes the names to a JSON file, for `accounts=` |
| `AccountMap` | such a file or dict: `AccountMap.from_file(path)`, `.account_for(location)` |
| `BASIS_SENT`, `BASIS_RECEIVED`, `BASIS_STORE` | what a guess rests on: sent mail, received mail, the name of the file |

**`maildepot.folders`**

| Name | Does |
|---|---|
| `canonical_folder(folder, *, role=None, keep_names=False)` | returns the folder a merge would use |
| `register_folder_names(names)` | adds names such as `{"Envoyés": "Sent"}` |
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
