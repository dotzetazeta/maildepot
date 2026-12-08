# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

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
