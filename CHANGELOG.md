# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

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
- An `examples` folder: the work in steps as PowerShell scripts, with and without a
  configuration file, and a `maildepot.toml` with every option and its default.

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

The first release as a package of its own. maildepot continues the `email` tool of
doctree 0.4.2 (`doctree-email`), which doctree 0.5.0 no longer has.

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
  `DEST/_maildepot` instead of `DEST/_email`. Converted messages carry
  `X-Maildepot-Source` and `X-Maildepot-Folder` instead of `X-Doctree-Source` and
  `X-Doctree-Folder`.
- `merge` writes into the destination directly instead of a `.part` directory, and
  accepts a destination that an earlier merge wrote.
- `merge_mailboxes` raises `DestinationError` (also a `FileExistsError`) and account
  maps raise `ConfigError` (also a `ValueError`).
- Exit status 2 for usage and configuration errors.

### Fixed

- Outlook subjects no longer start with stray control characters (`\x01\x01`) where
  Outlook stores a prefix length.
