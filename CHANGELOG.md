# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [2.4.0] - 2026-12-28

A mail home stays up to date by itself, also with Gmail, iCloud and Microsoft 365, and emails that are safe in it can be
deleted online. Versions 2.2 and 2.3 are not on PyPI, so if you come from 2.1, read the section 2.2.0 too.
Commands, mail homes and index files of 2.1 and 2.2 keep working, and so does `maildepot.toml`, except for some keys in
`[common]`, see Changed.

### Added

- `maildepot update` and `MailHome.update()` add new emails from the places a mail home was made from. A merge now
  notes these places and its options. Only new and changed mail files are read, nothing is ever taken out of the mail
  home, and the files written are checked.
- `update --add-login emma@gmail.com` and `MailHome.add_login()` download from Gmail, iCloud and other IMAP servers with
  an app password. Online, everything is only read. Gmail labels become email folders as in a Takeout, a daily limit
  keeps Google from stopping the account, and an interrupted download goes on.
- `update`, `free-space` and `upload` sign in to Microsoft 365 and Outlook.com, which accept no passwords:
  `--oauth2 microsoft`, or `add_login(user, token=MicrosoftLogin(...))` in Python. A person signs in once, and each run
  renews that. `--oauth2-browser` opens the sign-in page on this computer, for organizations that block codes.
  This was tested only with a stand-in, not with a real Microsoft account.
- `upload --to-folder GitHub` and `MailHome.upload(to_folder="GitHub")` put all emails into one folder of the server.
- The extra `online` installs keyring, which keeps app passwords and sign-ins in the password store of the computer, and
  msal, the package of Microsoft for its sign-in.
- `maildepot free-space` and `MailHome.free_space()` find emails online that the mail home holds, with the filters of
  `find`. `--delete` moves them to the trash there. With `--write-list` and `--delete-list`, you check and edit the list
  first. The number of emails has to be typed, each email is checked again just before it goes, and `--second-copy`
  allows only what another copy of the mail home holds too. In Python, `MailHome.write_list()` writes the list, and
  `free_space(delete_list=...)` reads it.
- A mail home can begin with an online account. `MailHome("online").add_login(...)`, `add_source()` and
  `maildepot update online --add-login ...` make it when the directory does not exist or is empty.
- The server, its port and the kind of connection follow from the address, for `update` and `upload`: Gmail, iCloud, Yahoo,
  AOL, Yandex, Fastmail, Outlook.com, and Proton Mail with its Bridge. `MailHome.upload(user=...)` needs no
  `host` then.
- Email folders and Gmail labels are known in Spanish, Japanese, French, Portuguese, Italian, Dutch and Polish too, and
  more names in English, German, Russian and Turkish.
- `update --accept-changes` also downloads emails again that are gone from the mail home, if they are still online.
- The documents say [what to do](docs/command-line.md#when-verify-finds-a-problem) for each problem that `verify` finds.
- `ServerError`, the base class of `UploadError`, for what goes wrong with a mail server.
- The page [Online](docs/online.md): app passwords, a weekly run with the Windows Task Scheduler, and how to free space.

### Changed

- For a mail home of 2.2 or older, `update` knows the mail files that were read, but not the directories they were in.
  Merge once more, or name them with `update --add-source`.
- `MicrosoftLogin` and `--oauth2 microsoft` need the extra `online` now. With a file of
  `--oauth2-cache` from 2.1, you sign in once more. A file that holds something else is never overwritten.
- `upload` uses an email folder that the server has in other letters, such as `projects` for `Projects`, and makes no
  second one.
- `upload` refuses several ways to log in at once, such as `--oauth2` with `--password-env`. What is typed wins over
  `maildepot.toml`.
- `.7z` files are read by folder-crawler, which maildepot already uses for zip and tar.gz files. It needs folder-crawler
  2.1. The extra `7z` stays, and installs the same as before.
- A key in `[common]` that no command has is an error now. It was ignored, so a misspelled one went unnoticed.
- A key in `[common]` means the same for every command. `to`, `from`, `tree`, `account`, `folder`, `limit`, `min-size`,
  `max-size`, `imap`, `port`, `security` and `password-env` do not, so they are an error there, and the message says
  where they belong. In the table of a command they work as before.
- `index` in `[find]` or `[summary]` takes back `sources` in `[common]`. That was an error.
- `false` in the table of a command takes back `true` in `[common]`, and `csv` there takes back `json`. Before, `true` in
  `[common]` won, and CSV and JSON could end up in one output, also with a typed `--csv` or `--json`.
- `~` works in every path, in Python, on the command line and in `maildepot.toml`, and every path is made absolute, with
  links followed. Before, `MailData("~/Mail")` said that nothing was there, and `export(..., "~/found")` made a directory
  named `~`. Mail homes and index files still know the files they read by another path.
- `MailHome(path)` for a directory that does not exist is no error any more. Searching it still is.
- A merge of a mail home into another one keeps its account names, and does not guess them again from the emails.
- In a mail home of an earlier version, an email folder such as `Éléments envoyés` stays, and new emails go to `Sent`. When
  an old mail file with this folder changes and is read again, its emails are added to `Sent` too. Merge into a new
  mail home to have all of them in one folder.
- `verify --deep` is faster for mail homes with many emails: 30 seconds instead of more than 60 for 60,000 emails.

### Fixed

- Folder names with `İ`, such as `İstenmeyen E-posta`, and names from a Mac, where an accent is a character of its own, were
  not recognized.
- Nothing stays in the temporary directory of the system. A `merge --dry-run` left its files there without a word when
  Windows still had one of them open. Now it tries again, and says so if one stays. What a killed run leaves is deleted
  by the next run.

## [2.2.0] - 2026-12-25

`scan` can collect the mail files of a disk in one directory, Thunderbird shows every email folder of a mail home, and
the documents are new. Commands, `maildepot.toml`, mail homes and index files of 2.1 keep working.

### Added

- `scan --copy-to` and `--move-to` copy or move the mail files found, and so do `MailData.copy_to()` and `move_to()`.
  No file is ever overwritten: files keep the directories they are in, or get a number with `--flat`.
  `mail-files.csv` lists where each one came from. `--dry-run` only shows it.
- `scan --copy-to DIR --unpack` copies only the mail files out of an archive, such as a Google Takeout, and
  `MailData.copy_to(unpack=True)` does the same.
- `--name-by-account` for `--copy-to` and `--move-to` names the files after the address of their mail, such as
  `emma@example.com-1.pst`. In Python, `copy_to(name_by_account=True)`.
- `--kind` and `--exclude` for every command that takes a `SOURCE`, and `scan --min-size`. In Python,
  `MailData(kinds=, min_size=, exclude=)`.
- `.7z` files are opened, with the new extra `7z`, which installs py7zr.
- The extra `all` installs all others: `pip install "maildepot[all]"`.
- One PDF for a whole search: `find --export case.pdf` and `export(emails, "case.pdf")` put the oldest email first
  and make a bookmark for each.
- Attachments that Apple Mail keeps in files of their own, beside its `.partial.emlx` files, are put back into their
  emails.
- `upload --account` can be repeated, and `upload --logins FILE` gives each account its own login.
- `summary --index` counts the emails of an index.
- `Mailbox.warning` says what is wrong with a file that can still be read in part.

### Changed

- The address of an Outlook file is found with about 40 emails instead of up to 3,000, when these agree. The others are
  read only if they don't, or with `--merge-aliases`. `scan --guess-addresses` may name fewer other addresses.
- The README and the pages in `docs/` are rewritten, and `examples/` has three worked scenarios, on Windows, macOS
  and Linux. Documents, messages and help texts use one word for one thing: a *mail file* holds many emails, and a
  *mail home* is what a merge writes. Scripts that read messages such as `4 mailboxes found` need the new words.
- `scan` ends with exit status 1 when an Outlook file is cut off, or when `--tree` or `--stats` cannot open a file.
- Broken links are passed by without a warning, so a scan of a whole disk is readable.

### Fixed

- The Gmail Takeouts of two people became one account, because both have their mail in a directory `Mail`. The same
  happened to other mbox and `.eml` files in directories of the same name. No email was lost. A mail home made of
  such files has to be merged again, into a new directory.
- An archive that holds more than 16 GB or 100,000 files, such as a large Google Takeout, was reported as one that
  cannot be read.
- Mozilla Thunderbird did not show email folders that hold only other email folders, such as `Projects` with
  `Projects/2024`, or any after `--split-by-year`. The merge now writes the empty file that Thunderbird looks for. For
  an older mail home, the next merge adds them.
- `merge --include` in a later merge did nothing for files that were merged before, and did not say so. It now adds what
  is new.
- `Clients.mbox/mbox`, as Apple Mail exports it, becomes the email folder `Clients` and not `mbox`.
- `scan` names Outlook files that are cut off.
- A directory with a link to itself was not searched any further.
- Attachment names written in plain UTF-8, without the usual encoding, came out as `caf??.pdf`.

An unchanged mail file is not read again. To get the attachments of Apple Mail into emails that 2.1 merged without them,
merge into a new mail home.

## [2.1.1] - 2026-12-27

Pinned the folder-crawler dependency to version 2.0.

## [2.1.0] - 2026-12-24

The three objects have names that say what they stand for, and the code has a folder for each task.
Commands, `maildepot.toml`, merged trees and index files stay as they are.

### Changed 

- New names. The old ones can still be imported, with a `DeprecationWarning`, until 3.0:

  | 2.0 | 2.1 | Stands for |
  |---|---|---|
  | `Mailboxes` | `MailData` | your scattered old mail: one or more paths |
  | `MailTree` | `MailHome` | the organized mail that a merge wrote: one folder |
  | `MailIndex` | `MailLite` | the index for fast searches: one SQLite file |

- The modules of the package are in folders named like the commands. `CONTRIBUTING.md` shows where to
  start. Only modules whose names start with an underscore moved.

## [2.0.0] - 2026-12-23

One object, `Mailboxes`, with plain options instead of helper objects, and errors that name each
mailbox that failed. The names of version 1 in Python are gone; the tables below say what to write
instead. Commands, `maildepot.toml` and the trees of version 1 keep working.

### Added

- `missing_from()` and `maildepot missing` tell which emails of a backup a tree does not have. Use them
  before you delete the backup.
- `maildepot summary` counts emails and their size by sender, year, month, account or folder.
- `find(person=)` and `find --person` search the sender and the recipients at once.
- `export()` and `save_attachments()`, `find --export` and `--attachments-to` write one zip file when the
  target ends with `.zip`.
- `save_attachments()` takes `names="*.pdf"` and `subfolder="{year}/{sender}"`; in the terminal,
  `--save-names` and `--subfolder`.
- Apple Mail's `.emlx` files are read, and Outlook's `.msg` files with the extra `maildepot[msg]`.
- Archives that are not opened, such as `.7z` and `.rar`, are named: `Mailboxes.not_opened`, a note in the
  terminal, and the reports of a merge.
- `MergeReport.added` counts the emails that this run wrote.
- `find`, `index`, `summary`, `verify` and `missing` read large Outlook files with several processes,
  `--workers`.

### Changed

- `verify --deep` is faster for Outlook files, because it no longer builds each email anew: 1.3 instead of 4.2
  seconds for 4,000 made-up emails, without the time that reading the file takes. It uses half of the
  processors, at most four, and shows a percentage.
- When a mailbox cannot be read, the others go on, and `IncompleteError` tells at the end what was done and
  what failed. Before, a search in Python only logged it.
- An email that was deleted in Thunderbird, but is still in its file, goes to `Trash`. Before, it came back
  in its old folder.
- A tree below a folder that is merged is no longer merged into itself.
- An email comes from a search with its text, attachments and data as attributes. In an index, the mailbox is
  read only when they are used.
- `account=` and `--account` also find a mailbox by the address of its mail, not only by its file name.
- `folder-crawler` 2.0 is needed.
- The README is short now. The details are in the pages in `docs/`, and tests run the examples in them.

### Removed

- Building blocks that nothing outside the package used, among them `Exporter`, `AttachmentStore`,
  `AddressTally`, `probe_sources`, `detect_kind`, `fold_text`, `load_messages` and `find_pdf_font`.

### New names in Python

| Version 1 | Version 2 |
|---|---|
| `mark_copies(find_sources(["D:/Backups"]))` | `Mailboxes("D:/Backups")` |
| `find_sources(paths, include_archives=False)` | `Mailboxes(*paths, archives=False)` |
| `find_sources(paths, account_map=AccountMap(names))` | `Mailboxes(*paths, accounts=names)` |
| `merge_mailboxes(sources, to, MergeOptions(...))` | `mail.merge(to, ...)` |
| `MergeOptions(deduplicate=False, max_file_size=2 * 1024**3)` | `mail.merge(to, dedup=False, max_size="2 GB")` |
| `MergeOptions(name_by_address=False)` | `mail.merge(to, keep_account_names=True)` |
| `MergeOptions(workers=4, fallback_charset="cp1254")` | `Mailboxes(path, workers=4, fallback_charset="cp1254")` |
| `MergeOptions(keep_folder_names=True, gmail_labels=False)` | `Mailboxes(path, keep_folder_names=True, gmail_labels=False)` |
| `show_progress=True`, `progress=meter` | `Mailboxes(path, progress=True)` |
| a source with the status `"failed"` in the report | `IncompleteError`, with the report in `.done` |
| `verify_tree(tree, deep=True)` | `MailTree(tree).verify(deep=True)` |
| `find_messages(sources, MessageFilter(senders=("bank",)))` | `mail.find(sender="bank")` |
| `MessageFilter(recipients=, subjects=, bodies=, texts=)` | `mail.find(text, to=, subject=, body=)` |
| `MessageFilter(attachment_names=, accounts=, folders=)` | `mail.find(attachment=, account=, folder=)` |
| `MessageFilter(after=datetime(2019, 1, 1, tzinfo=utc))` | `mail.find(after="2019")` |
| `found.folder == ("Inbox", "2019")` | `email.folder == "Inbox/2019"` |
| `build_index(file, sources)` | `MailIndex(file).update(mail)` |
| `load_messages(search_index(file, wanted))` | `MailIndex(file).find(...)` |
| `Exporter(to, "pdf")`, `add()`, `close()` | `export(emails, to, "pdf")` |
| `Exporter(to, save_attachments=True)` | `export(emails, to, attachments=True)` |
| `AttachmentStore(to)`, `add_all()`, `close()` | `save_attachments(emails, to)` |
| `upload_tree(tree, ImapSettings(host=, user=, password=))` | `MailTree(tree).upload(host, user, password)` |
| `ImapSettings(oauth2_token_provider=login.token)` | `MailTree(tree).upload(host, user, token=login)` |
| `tree_accounts(tree)` | `MailTree(tree).accounts` |
| `MailboxSource`, `source.folder` as a tuple | `Mailbox`, `mailbox.folder_path` |
| `AccountMap`, `guess_addresses()`, `write_account_map()` | the same in `maildepot.accounts` |
| `canonical_folder()`, `register_folder_names()` | the same in `maildepot.folders` |
| `PstFile`, `iter_mbox()`, `build_email()`, `fingerprint()` | the same in `maildepot.formats` |

## [1.1.5] - 2026-12-23

This release fixes ways in which mail was lost, or left unread, without a word. A
tree made by an earlier version may lack such mail: merge the backups again into a
new folder and compare the numbers.

### Fixed

- `merge` no longer cuts off mail that a mail program added to the tree after the last
  merge, and no longer takes mail of a file moved out of the tree for a duplicate. It
  stops before it writes anything and names the files; the new option
  `--accept-changes` (`accept_changes=True`) goes on with the tree as it is.
- A copy with clearly more text than the one kept, such as the full text of a message
  cut off in an older backup, is kept too and named in `issues.csv`.
- Emails without a Message-ID that differ only in their HTML text or in an attached
  message are no longer duplicates of each other.
- An archive, file or folder that cannot be opened, and an empty or damaged Outlook
  file, is reported as failed, with exit status 1. It was skipped in silence.
- In Outlook files, mail directly in the top folder and in folders beside it is read,
  and a folder that cannot be read is reported.
- An Outlook or `.gz` file that was repaired after a failed merge is read from its
  start, also when its size is the same.
- Maildir files with the names OfflineIMAP and other programs use, mail folders with
  names such as `node.js` or `notes.txt`, and mbox files that start with a blank line or
  a byte order mark are found. mbox files without blank lines between the emails are
  no longer read as one email.
- `upload` sends folders whose names start with `_`, and stops when `--folder` names a
  folder that does not exist.
- An edited `.ics` file in the tree is continued instead of started again.
- A file marked as a copy is read when the file it is a copy of was not chosen.
- `find --attachments-to` keeps an attachment called `manifest.csv`, and continues the
  manifest of an earlier run instead of replacing it.
- One email with a broken charset, one unreadable `.eml` file or one contact that
  cannot be converted no longer stops its whole mailbox.
- `verify` reports mailboxes the merge could not read, and reads Outlook files inside
  archives. `find` and `index` name the mailboxes they could not read; `find` exits
  with 1 then.
- Folders of your own called `Important`, `Starred` or `All Mail` are no longer
  treated as Gmail views.
- Attachments of appointments and other items that are not kept are named in
  `issues.csv`, and an email that is itself a file, as scanners send, counts as one with
  an attachment.
- A mailbox that changed since the last merge keeps its account. It was guessed again,
  and when the guess differed all its mail was written a second time.
- With `--no-dedup`, a mailbox that grew adds only its new emails.
- `find --export --format mbox` starts a numbered file when the export folder has
  one already, instead of adding the same emails again.
- Wrong option values in Python and in `maildepot.toml` are errors that name the
  valid ones, and one text stands for one value: `include="contacts"` works.

### Changed

- An archive with many mailboxes is unpacked once instead of once per mailbox. In a
  test with 60 folders in a 55 MB `.tar.gz` file, `merge` took 2.6 instead of 33 seconds
  and `verify --deep` 1.6 instead of 15.
- The folder list of an Outlook file is read once. It was read again for every 64
  items, which slowed down files with many folders and `--workers` most.
- `folder-crawler` 1.3.1 up to, but not including, 3.0 is supported.

## [1.1.4] - 2026-12-09

### Fixed

- `scan` no longer stops when `maildepot.toml` names an account map that does not
  exist yet, as in the example file; it says so and names accounts by address.
  Other commands report a missing or broken account map as a configuration error
  (exit status 2) instead of an operating system error.

## [1.1.3] - 2026-12-08

### Changed

- MIME boundaries of rebuilt Outlook items come from a hash of their parts
  instead of a random number, so merging the same mail again, or with more
  workers, writes the same bytes.

## [1.1.2] - 2026-12-08

### Fixed

- A changed occurrence of a recurring appointment that is marked free keeps
  `X-MICROSOFT-CDO-BUSYSTATUS:FREE` in the calendar file; free was read as no
  status and left out.

### Changed

- The tests read Outlook files through a stand-in for libpff and print pages
  through a stand-in for Playwright, so the PST reader, parallel reading and the
  browser renderer are tested on every system without sample files. Test
  coverage is 96%.

## [1.1.1] - 2026-12-07

### Fixed

- Folder names in ANSI PST files (Outlook 97 to 2002) are read in the code page of
  their mail instead of Western European, so `Silinmiş Öğeler` no longer shows as
  `Silinmiþ Öðeler`. The code page comes from the messages of the file, else from the
  system. Trees merged earlier from such a file keep the old names; merge again into a
  new tree to get the right ones.
- Gmail Takeout labels written as encoded words, such as
  `=?UTF-8?Q?A=C3=A7=C4=B1ld=C4=B1?=`, are decoded before they become folders.
  Turkish, German and Russian system labels (`Açıldı`, `Önemli`, `Kategori ...`) are
  left out like the English ones, and `Gönderilenler` and `Gelen Kutusu` go to `Sent`
  and `Inbox`.
- A dry run of `merge` into an existing tree closes the state file it copies into
  memory, so Windows no longer keeps `state.sqlite` locked until the program ends.

### Changed

- maildepot depends on `folder-crawler` from PyPI, the published name of `crawler`.
- The `examples` folder works through one real case in five steps, on the command
  line, with `maildepot.toml` and in Python, instead of PowerShell scripts.
- The README has badges, an install from PyPI and an example after each explanation.
- GitHub workflows for tests on Windows, macOS and Linux, coverage, CodeQL, OpenSSF
  Scorecard and publishing to PyPI, and a SECURITY.md on how to report a
  vulnerability.

## [1.1.0] - 2026-12-07

### Added

- `find --format html`: a page that shows the email as it was written, below a block
  with its headers and attachments. Images inside the email are embedded, scripts are
  removed, and a content security policy blocks content from the internet unless
  `--remote-content` is given. With `--with-attachments`, the attachments are linked.
- `find --format png`: one picture of the whole email.
- `find --renderer {text,browser,xhtml2pdf}` (`Exporter(renderer=...)`, `RENDERERS`):
  how PDF and PNG files are made. `text`, the default, is the PDF of 1.0.0 with the
  images of the body drawn below the text. `browser` prints the HTML page with
  Microsoft Edge, Google Chrome or Chromium through Playwright, as it looks on screen
  (`browser` extra, `--browser NAME`). `xhtml2pdf` lays the HTML page out without a
  browser (`xhtml2pdf` extra, with pypdfium2 for PNG).
- `scan --tree` and `scan --stats` (`probe_sources`, `MailboxProbe`, `FolderStats`):
  the folder tree of each mailbox with its item counts, from the folder table of a PST
  or OST file, and with `--stats` the unread emails, size and first and last date of
  each folder. `--json` adds them as `folders`.
- `upload --oauth2 microsoft` (`MicrosoftLogin`): sign in to Microsoft 365 and
  Outlook.com, which accept no passwords, with a code at microsoft.com/devicelogin;
  with `--oauth2-client-id`, `--oauth2-tenant` and `--oauth2-cache`. Needs no extra
  package. `ImapSettings.oauth2_token_provider` gives a fresh token at each login.
- `upload` connects and logs in again, then retries, when the server closes the
  connection during an upload, as Microsoft does when a token runs out.
- An `examples` folder with the work in steps and a `maildepot.toml` with every
  option and its default.

### Changed

- Images that the body of an email shows are no longer listed or saved as attachments
  by the `eml`, `html`, `pdf` and `png` exports.
- A failed login to Gmail or Microsoft says what the provider needs (an app password,
  or `--oauth2 microsoft`), and an unset `--password-env` variable says how to set it
  in PowerShell, Command Prompt and other shells.
- A `find --index FILE` typed on the command line replaces `sources` from the
  configuration file, and typed sources replace its `index`.
- fontTools, fpdf2 and xhtml2pdf log only errors, unless `--verbose` is given; a PDF
  export no longer prints a page of font subsetting messages per email.

### Fixed

- Outlook items whose HTML body is stored as UTF-16, or whose image Content-ID is in
  angle brackets or another letter case, now keep their inline images inside the body
  instead of as attachments.

## [1.0.0] - 2026-12-06

The first release.

### Added

- `maildepot verify TREE [--deep]` and `verify_tree`: check that every file a merge
  wrote is there with its size and number of messages; with `--deep`, that every email
  of every source is in the tree.
- `maildepot find` and `find_messages`: search any mailbox or merged tree by sender,
  recipient, subject, body, any text, attachment names, attachments or not, size, date,
  account, folder and read state, without regard to case or accents, or with regular
  expressions. Output as lines, CSV or JSON.
- `find --export DIR` and `Exporter`: write the emails found as `.eml`, mbox, text,
  Markdown or PDF (`pdf` extra), by account and folder or flat, with or without their
  attachments. `find --attachments-to DIR` and `AttachmentStore` save each different
  attachment once, with a `manifest.csv`.
- `maildepot index` and `build_index`, `search_index`, `load_messages`: an SQLite
  full-text index for instant searches with `find --index FILE`, updated in place.
- `maildepot upload` and `upload_tree`: copy an account of a tree to an IMAP server,
  with special-use folders, read state and dates kept, password or OAuth 2.0 login, and
  a record of what was sent so that a second run sends only the rest.
- `merge --include KINDS`: keep Outlook contacts as vCard, appointments and meetings
  (with recurrence, time zones, organizer and attendees) and tasks as iCalendar, sticky
  notes as Markdown and other items as JSON Lines, below `DEST/_items`.
- Resumable merges: the state of a tree lives in `DEST/_maildepot/state.sqlite`, saved
  every `--checkpoint-every` items. An interrupted merge goes on from its last
  checkpoint, and a merge into an existing tree adds new and changed sources only.
- `DEST/_maildepot/report.html`: accounts, folders and years, top senders, the largest
  messages and every source.
- `merge --workers N`: read PST and OST files with several processes.
- `merge --merge-aliases` and `merge_alias_accounts`: one account for the addresses of
  one person.
- Gmail Takeout files: each message goes to the folder of its labels
  (`--no-gmail-labels` turns this off), and the views `All Mail`, `Starred` and
  `Important` add only mail that is in no other folder, to `Archives`.
- `merge --collapse FOLDERS` (`MergeOptions.collapse`, `parse_collapse`,
  `collapse_folder`): merge the subfolders of `Inbox`, `Sent` or every folder into it.
- `--folder-names FILE` and `register_folder_names`: more folder names to unify.
- `--fallback-charset NAME` and `merge --csv-encoding NAME`.
- A `maildepot.toml` configuration file with default options per command.
- `MaildepotError` and its subclasses `ConfigError`, `DestinationError`,
  `ExportError`, `SearchIndexError` and `UploadError`.
- Zip members packed with Deflate64 are read through crawler 1.2's `deflate64` extra.

### Changed

- The command is `maildepot`, the package `maildepot`, and the reports go to
  `DEST/_maildepot`. Converted messages carry `X-Maildepot-Source` and
  `X-Maildepot-Folder`.
- `merge` writes into the destination directly instead of a `.part` directory, and
  accepts a destination that an earlier merge wrote.
- `merge_mailboxes` raises `DestinationError` (also a `FileExistsError`) and account
  maps raise `ConfigError` (also a `ValueError`).
- Exit status 2 for usage and configuration errors.

### Fixed

- Outlook subjects no longer start with stray control characters (`\x01\x01`) where
  Outlook stores a prefix length.
