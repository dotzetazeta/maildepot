# maildepot

[![CI](https://github.com/dotzetazeta/maildepot/actions/workflows/ci.yml/badge.svg)](https://github.com/dotzetazeta/maildepot/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/maildepot.svg)](https://pypi.org/project/maildepot/)
[![Python versions](https://img.shields.io/pypi/pyversions/maildepot.svg)](https://pypi.org/project/maildepot/)
[![Downloads](https://img.shields.io/pypi/dm/maildepot.svg)](https://pypistats.org/packages/maildepot?cacheSeconds=86400)
[![Codecov](https://codecov.io/gh/dotzetazeta/maildepot/branch/master/graph/badge.svg)](https://codecov.io/gh/dotzetazeta/maildepot)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/dotzetazeta/maildepot/badge)](https://scorecard.dev/viewer/?uri=github.com/dotzetazeta/maildepot)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/dotzetazeta/maildepot/blob/master/LICENSE)

maildepot finds email backups on your disks, converts Outlook mail to mbox, removes
duplicate emails and merges everything into one Thunderbird-style mbox tree per
account. It then checks, searches, exports and uploads that tree.

Use it from the command line (`maildepot`) or as a Python library.

```bash
pip install maildepot
maildepot scan D:/Backups
```

## Features

- Reads Outlook data files (`.pst`, `.ost`), mbox files (Thunderbird and other mail
  programs), directories of `.eml` files and maildir folders, in directory trees and
  inside zip, tar.gz and gz archives. Files are recognized by their content, so
  Thunderbird mailboxes without an extension (`Inbox`, `Sent`) are found too.
- Converts every Outlook email with nothing left out: the original internet headers,
  the plain text, HTML and RTF bodies, and every attachment byte for byte. Outlook
  contacts, calendars, tasks and notes can be kept as `.vcf`, `.ics`, `.md` and
  `.jsonl` files.
- Names every account by its email address, guessed from the mail, so that the backups
  of one person merge into one account whatever the files are called. Duplicates are
  removed by content.
- Never changes a source. Every merge has a dry run, keeps its progress in a state
  file and goes on after an interruption from its last checkpoint. A second merge into
  the same tree adds only the sources that are new or changed.
- `scan --tree` and `scan --stats` show the folders of a mailbox before it is used.
- `verify` checks a tree against what the merges wrote, `find` searches any mailbox or
  tree and exports what it finds as `.eml`, mbox, text, Markdown, HTML, PDF or PNG,
  `index` builds a search index for instant searches, and `upload` copies an account
  to an IMAP server, with the Microsoft 365 and Outlook.com sign-in built in.
- A `maildepot.toml` file sets default options per command.
- Shows progress meters on a terminal, holds one message in memory at a time, and reads
  PST and OST files with several processes on request.
- Python 3.10+. Requires [`folder-crawler`](https://pypi.org/project/folder-crawler/) and
  `libpff-python` (LGPL-3.0, prebuilt wheels for Windows, macOS and Linux).
- PDF and PNG export need one of the extras `pdf`, `browser` or `xhtml2pdf`; HTML
  export needs none.
- The [examples](https://github.com/dotzetazeta/maildepot/blob/master/examples/README.md) work through a real case step by step: on the
  command line, with a configuration file, and in Python. The
  [`maildepot.toml`](https://github.com/dotzetazeta/maildepot/blob/master/examples/maildepot.toml) there lists every option.

## Contents

- [Features](#features)
- [Installation](#installation)
- [Configuration file](#configuration-file)
- [Quick start](#quick-start)
- [Command line](#command-line)
- [Accounts and folders](#accounts-and-folders)
- [Conversion](#conversion)
- [Duplicates](#duplicates)
- [The mail tree](#the-mail-tree)
- [Resuming and adding sources](#resuming-and-adding-sources)
- [Searching and exporting](#searching-and-exporting)
- [Uploading to an IMAP server](#uploading-to-an-imap-server)
- [Library guide](#library-guide)
- [API reference](#api-reference)
- [Safety](#safety)
- [Progress and speed](#progress-and-speed)
- [Limitations](#limitations)
- [Layout](#layout)
- [Development](#development)

## Installation

```bash
pip install maildepot
pip install "maildepot[pdf]"        # PDF export with the text renderer (fpdf2)
pip install "maildepot[browser]"    # PDF and PNG as on screen, printed by Edge or Chrome
pip install "maildepot[xhtml2pdf]"  # PDF and PNG of the email's layout, no browser
pip install "maildepot[pdf,browser,xhtml2pdf]"  # all three renderers
```

This installs the `maildepot` command and the importable `maildepot` package.
`python -m maildepot` works as well.

The extras are independent; install the ones you use:

- `pdf` installs fpdf2 for the default `text` renderer.
- `browser` installs Playwright, which drives the Microsoft Edge or Google Chrome
  already on the computer and downloads nothing more. Without either browser, run
  `playwright install chromium` once.
- `xhtml2pdf` installs xhtml2pdf and pypdfium2. pypdfium2 also makes PNG pictures of
  the `text` renderer's PDFs.

Zip files that Windows Explorer packed with Deflate64 are read too: maildepot installs
`folder-crawler` with its `deflate64` extra.

## Configuration file

A `maildepot.toml` file in the current directory, or one given with `--config FILE`,
sets default options. It holds one table per command, with the long option names of
that command as keys, and a `common` table for options that several commands share:

```toml
[common]
account-map = "D:/Mail/accounts.json"
fallback-charset = "cp1254"
no-progress = false

[merge]
sources = ["D:/Backups", "E:/Old"]
to = "F:/Mail"
split-by-year = true
max-size = "2G"
include = "contacts,calendar"
workers = 4

[find]
sources = ["F:/Mail"]
csv-encoding = "utf-8"

[upload]
tree = "F:/Mail"
imap = "imap.gmail.com"
user = "ali@gmail.com"
password-env = "MAIL_PASSWORD"
```

With this file in the current directory, the commands need only what changes:

```bash
maildepot merge --dry-run          # merge D:/Backups E:/Old --to F:/Mail ...
maildepot find --from bank         # find F:/Mail --from bank --csv-encoding utf-8
maildepot upload --account ali@gmail.com
```

How the file is read:

- Options given on the command line win over the file:
  `maildepot merge --workers 1` reads with one process this once.
- A list in the file, such as `sources` or the repeatable `find --from`, is replaced by
  the values on the command line, not added to.
- A typed `find --index FILE` replaces `sources` from the file, and typed sources
  replace its `index`.
- A value of `common` is used by every command that has that option and ignored by the
  others.
- Positional arguments are keys too: `sources` (`scan`, `merge`, `find`, `index`) and
  `tree` (`verify`, `upload`). A single text may stand for a list of one.
- An unknown table, or an option the command does not have, stops the run with exit
  status 2 and a list of the valid names.

[`examples/maildepot.toml`](https://github.com/dotzetazeta/maildepot/blob/master/examples/maildepot.toml) lists every option with its
default value.

## Quick start

```bash
maildepot scan D:/Backups  # lists mailboxes and accounts; writes nothing
maildepot merge D:/Backups --to E:/Mail --dry-run
maildepot merge D:/Backups --to E:/Mail --include contacts,calendar
maildepot verify E:/Mail
maildepot find E:/Mail --from bank --after 2019 --export D:/Found --format pdf
maildepot upload E:/Mail --imap imap.gmail.com --user ali@gmail.com --dry-run
```

```python
from maildepot import MessageFilter
from maildepot import find_messages
from maildepot import find_sources
from maildepot import mark_copies
from maildepot import merge_mailboxes

sources = mark_copies(find_sources(["D:/Backups"]))
report = merge_mailboxes(sources, "E:/Mail", dry_run=True)
print(report.written, report.duplicates)
report = merge_mailboxes(sources, "E:/Mail")
tree = find_sources(["E:/Mail"])
for found in find_messages(tree, MessageFilter(senders=("bank",))):
    print(found.date, found.subject)
```

## Command line

```text
maildepot COMMAND [options] [arguments]
maildepot [-h | --help | --version]
```

Options may go before or after the arguments of a command. Run `maildepot -h` for an
overview and `maildepot COMMAND -h` for the options and examples of one command.
`maildepot --version` shows the version.

**Options of every command.**

| Option | Meaning |
|--------|---------|
| `--config FILE` | Read default options from `FILE`; see [Configuration file](#configuration-file) (default: `maildepot.toml` in the current directory, if there is one) |
| `--no-progress` | Never show progress meters (default: shown when standard error is a terminal) |
| `--fallback-charset NAME` | The charset of 8-bit text that names none and is not UTF-8, such as `cp1254` (default: the code page of this system) |
| `-v`, `--verbose` | Also log debug messages (default: off) |
| `-h`, `--help` | Show the help of the command and exit |

**Options of the commands that search for mailboxes** (`scan`, `merge`, `find`,
`index`).

| Option | Meaning |
|--------|---------|
| `--account-map FILE` | A JSON file of path pattern to account name; see [Accounts and folders](#accounts-and-folders) (default: accounts are guessed) |
| `--no-archives` | Do not look inside zip, tar.gz and gz archives (default: look) |
| `--folder-names FILE` | A JSON file of more folder names to unify, such as `{"Envoyés": "Sent"}` (default: none) |

**Commands.**

| Command | What it does |
|---------|--------------|
| `scan SOURCE...` | List the mailboxes found: kind, size, account, folder and location. Identical files are marked as copies. Writes nothing unless `--write-account-map` is given |
| `merge SOURCE... --to DEST` | Convert, deduplicate and write one mbox tree per account to `DEST`, with reports in `DEST/_maildepot`. `DEST` must be missing, empty or a tree that an earlier merge wrote |
| `verify TREE` | Check that every file a merge wrote is there, with its size and number of messages; with `--deep`, that every email of every source is in the tree. Changes nothing |
| `find [SOURCE...]` | List the emails that match the filters, read from any mailbox or tree, or from an index with `--index FILE`; with `--export DIR`, write them out |
| `index SOURCE...` | Build or update a search index for `find --index` |
| `upload TREE --imap HOST --user NAME` | Copy the mail of one account of a tree to an IMAP server |

Each `SOURCE` is a directory to search or a single file. A `TREE` is a destination that
`merge` wrote.

**Shared behavior.**

- Every command that writes files accepts `--dry-run`: `merge`, `find --export`,
  `find --attachments-to` and `upload`.
- Every command reads its sources only; no command changes, moves or removes a source.
- Every command can be interrupted with Ctrl+C. Run `merge`, `index` or `upload` again
  with the same arguments to go on where it stopped.
- `merge`, `find` and `index` name folders the same way, so `find` shows an email in
  the folder that `merge` puts it in. `find` and `index` take accounts from the paths or
  an account map; in a merged tree, that is the address.

**Options of `scan`.**

| Option | Meaning |
|--------|---------|
| `--json` | Print a JSON list of `kind`, `location`, `size`, `account`, `folder` and `copy_of` instead of lines (default: lines) |
| `--guess-addresses` | Guess the address of each mailbox as `merge` does and list the accounts under it, with an `[addr] location: address (from sent mail)` line per source, and `; also ...` for the owner's other addresses (`address`, `address_basis` and `address_aliases` with `--json`) (default: off) |
| `--write-account-map FILE` | Guess the addresses and write an account map of every source to its account to `FILE`, to edit and pass to `--account-map` (default: none) |
| `--tree` | Also show the folders of each mailbox, indented, with their number of items and a total. A PST or OST file needs only its folder table, so this is quick; an mbox, `.eml` or maildir mailbox is read to count. Mailboxes other than PST and OST are shown together per account (`folders` with `--json`) (default: off) |
| `--stats` | Show the folder tree with the unread emails, the size and the first and last date of each folder, and the number of other Outlook items and unreadable items; reads every message header (default: off) |

**Options of `merge`.**

| Option | Meaning |
|--------|---------|
| `--to DEST` | The tree to write (required) |
| `--dry-run` | Read and count everything, write nothing (default: write) |
| `--scope {folder,account,all}` | Where duplicates are looked for: the same folder of an account, the whole account, or everywhere (default: `folder`) |
| `--no-dedup` | Keep every copy (default: remove duplicates) |
| `--keep-account-names` | Do not name accounts by the address of their mail; keep the names from the paths (default: name by address) |
| `--merge-aliases` | Make one account of addresses that the mail shows to belong to one person (default: one account per address) |
| `--keep-folder-names` | Do not rename well-known folders such as `Sent Items` to `Sent` (default: rename) |
| `--no-gmail-labels` | Keep a Gmail Takeout file as one folder (default: place each message by its labels) |
| `--split-by-year` | Write each folder as one subfolder per year, such as `Inbox.sbd/2019` (default: one file per folder) |
| `--max-size SIZE` | Start a new file (`Inbox-002`, `Inbox-003`, ...) before a file grows past `SIZE`, such as `2G` or `500M` (default: no limit) |
| `--collapse FOLDERS` | Merge the subfolders of these top-level folders into them, comma separated, such as `Inbox,Sent`, or `all`: `Inbox.sbd/A` goes to `Inbox` (default: keep subfolders) |
| `--include KINDS` | Also keep these Outlook items, comma separated: `contacts`, `calendar`, `tasks`, `notes`, `other`, or `all` (default: email only) |
| `--workers N` | Read PST and OST files with `N` processes (default: `1`) |
| `--checkpoint-every N` | Save the progress every `N` items (default: `1000`) |
| `--csv-encoding NAME` | The encoding of the CSV reports (default: `utf-8-sig`, UTF-8 that Excel opens) |

`--scope`, `--no-dedup`, `--keep-folder-names`, `--no-gmail-labels`, `--collapse`,
`--split-by-year` and `--max-size` shape the tree, so a later merge into the same tree
must use the same values.

**Options of `verify`.**

| Option | Meaning |
|--------|---------|
| `--deep` | Also read every source again and check that each of its emails is in the tree (default: check the tree only) |

**Options of `find`.** Text values are found without regard to case or accents, so
`cagri` finds `Çağrı`. Repeat an option to accept any of its values; give several
options to need all of them.

| Option | Meaning |
|--------|---------|
| `--from TEXT` | The sender, name or address, contains `TEXT` (default: any) |
| `--to TEXT` | A recipient (`To`, `Cc`, `Bcc` or a delivery header), name or address, contains `TEXT` (default: any) |
| `--subject TEXT` | The subject contains `TEXT` (default: any) |
| `--body TEXT` | The body text contains `TEXT` (default: any) |
| `--text TEXT` | The sender, recipients, subject, body or an attachment name contains `TEXT` (default: any) |
| `--regex` | The `TEXT` values are regular expressions, matched without regard to case (default: plain text) |
| `--attachment-name PATTERN` | An attachment is named like `PATTERN`, such as `*.pdf` (default: any) |
| `--has-attachments`, `--no-attachments` | Only emails with, or without, attachments (default: any) |
| `--unread`, `--read` | Only unread, or read, emails (default: any) |
| `--min-size SIZE`, `--max-size SIZE` | The whole email is at least, or at most, `SIZE`, such as `5M` (default: any) |
| `--after DATE`, `--before DATE` | Sent on or after, or before, `DATE`: `2019-03-05`, `2019-03-05 14:30`, `2019-03` or `2019`, in UTC (default: any) |
| `--account PATTERN` | The account is like `PATTERN`, such as `ali@*` (default: any) |
| `--folder PATTERN` | The folder is like `PATTERN`, such as `Inbox` or `Inbox/*` (default: any) |
| `--index FILE` | Search this index instead of reading `SOURCE` (default: read the sources) |
| `--all` | List an email once per copy found (default: once) |
| `--csv`, `--json` | Print CSV rows, or a JSON list, of `date`, `from`, `to`, `subject`, `size`, `unread`, `attachments`, `account`, `folder`, `source`, `number` and `message_id` (default: one line per email) |
| `--limit N` | Stop after `N` emails (default: no limit) |
| `--keep-folder-names` | Show folders by their original names (default: as `merge` renames them) |
| `--no-gmail-labels` | Show a Gmail Takeout file as one folder (default: by labels) |
| `--export DIR` | Write the emails to `DIR/<account>/<folder>` (default: only list them) |
| `--format {eml,mbox,txt,md,html,pdf,png}` | The export format; see [Searching and exporting](#searching-and-exporting) (default: `eml`) |
| `--renderer {text,browser,xhtml2pdf}` | How `pdf` and `png` files are made: `text` (the body as text, its images below), `browser` (as on screen, printed by Edge or Chrome) or `xhtml2pdf` (the email's layout without a browser) (default: `text`) |
| `--browser NAME` | For `--renderer browser`: `msedge`, `chrome`, `chromium` or a browser program file (default: Edge, then Chrome, then Playwright's Chromium) |
| `--remote-content` | Let `html`, `pdf` and `png` files load images and styles from the internet, which tells senders that the email was opened (default: blocked, as in mail programs) |
| `--flat` | Write every exported file straight into `DIR` (default: by account and folder) |
| `--with-attachments` | Save the attachments of each exported email in a directory next to it (default: no) |
| `--pdf-font FILE` | A TrueType font for the `text` and `xhtml2pdf` renderers (default: Arial, Segoe UI, Calibri or DejaVu Sans, the first found) |
| `--attachments-to DIR` | Save each different attachment once in `DIR`, with a `manifest.csv` of where each was found (default: no) |
| `--dry-run` | List the files that would be written, write nothing (default: write) |
| `--csv-encoding NAME` | The encoding of `--csv` output and `manifest.csv` (default: `utf-8-sig`) |

**Options of `index`.**

| Option | Meaning |
|--------|---------|
| `--index FILE` | The index file to create or update (default: `maildepot-index.sqlite` in the current directory) |
| `--keep-folder-names` | Index folders by their original names (default: as `merge` renames them) |
| `--no-gmail-labels` | Index a Gmail Takeout file as one folder (default: by labels) |

**Options of `upload`.**

| Option | Meaning |
|--------|---------|
| `--imap HOST` | The IMAP server (required) |
| `--user NAME` | The login name (required) |
| `--account NAME` | The account directory of `TREE` to upload (default: the only one; required when there are several) |
| `--folder FOLDER` | Upload only this folder and its subfolders, such as `Inbox` or `Sent/2019`; repeat for more (default: every folder) |
| `--port N` | The server port (default: `993` for `ssl`, `143` otherwise) |
| `--security {ssl,starttls,none}` | How to protect the connection; `none` only for a server on this computer (default: `ssl`) |
| `--password-env VAR` | Read the password from the environment variable `VAR`, set in the same window (default: ask for it) |
| `--oauth2 microsoft` | Sign in to Microsoft 365 or Outlook.com with a code at microsoft.com/devicelogin; see [Microsoft sign-in](#microsoft-sign-in) (default: a password) |
| `--oauth2-client-id ID` | The application (client) ID of your app registration, for `--oauth2 microsoft` (required with it) |
| `--oauth2-tenant NAME` | `common` (any account), `consumers` (Outlook.com, Hotmail, Live), `organizations`, or a tenant ID or domain (default: `common`) |
| `--oauth2-cache FILE` | Keep the sign-in in `FILE`, so that the next run needs no code; anyone who can read `FILE` can read the mail (default: sign in each run) |
| `--oauth2-token-env VAR` | Log in with an OAuth 2.0 access token you got elsewhere, in the environment variable `VAR` (default: a password) |
| `--folder-prefix NAME` | Put every folder that is not special below `NAME`, such as `Old mail` (default: none) |
| `--dry-run` | Log in and list the folders that would be used, send nothing (default: send) |

**Workflow.** The commands build on each other. `scan` shows what `merge` will read
and under which account; `merge --dry-run` shows the counts; `merge` writes the tree;
`verify` checks it; `find` and `index` search it; `upload` moves an account to a mail
server:

```bash
maildepot scan D:/Backups E:/Old --guess-addresses
maildepot scan D:/Backups E:/Old --write-account-map accounts.json  # edit the names
maildepot merge D:/Backups E:/Old --to F:/Mail --account-map accounts.json --dry-run
maildepot merge D:/Backups E:/Old --to F:/Mail --account-map accounts.json
maildepot verify F:/Mail --deep
maildepot index F:/Mail --index F:/mail.sqlite
maildepot find --index F:/mail.sqlite --text invoice --export D:/Invoices --format pdf
```

**Examples by command.**

```bash
# scan SOURCE... [--json] [--guess-addresses] [--write-account-map FILE]
#   [--account-map FILE] [--no-archives] [--folder-names FILE] [common options]
maildepot scan D:/Backups
maildepot scan D:/Backups C:/Users/ali/AppData/Roaming/Thunderbird
maildepot scan D:/Backups --account-map accounts.json
maildepot scan D:/Backups --no-archives --json > sources.json
maildepot scan D:/Backups --guess-addresses
maildepot scan D:/Backups --write-account-map accounts.json
maildepot scan D:/Backups --folder-names folders.json --no-progress > sources.txt

# merge SOURCE... --to DEST [--dry-run] [--scope {folder,account,all}] [--no-dedup]
#   [--keep-account-names] [--merge-aliases] [--keep-folder-names] [--no-gmail-labels]
#   [--collapse FOLDERS] [--split-by-year] [--max-size SIZE] [--include KINDS]
#   [--workers N]
#   [--checkpoint-every N] [--csv-encoding NAME] [--account-map FILE] [--no-archives]
#   [--folder-names FILE] [common options]
maildepot merge D:/Backups --to E:/Mail --dry-run
maildepot merge D:/Backups --to E:/Mail
maildepot merge D:/Backups E:/Old --to E:/Mail --workers 4
maildepot merge D:/Old/outlook.pst --to E:/Outlook --no-dedup  # one file, every copy
maildepot merge D:/Backups --to E:/Mail --scope account --merge-aliases
maildepot merge D:/Backups --to E:/Mail --account-map accounts.json
maildepot merge D:/Backups --to E:/Mail --split-by-year --max-size 2G
maildepot merge D:/Backups --to E:/Mail --include contacts,calendar
maildepot merge D:/Backups --to E:/Mail --collapse Inbox,Sent  # no subfolders there
maildepot merge D:/Backups --to E:/Mail --keep-folder-names --no-gmail-labels
maildepot merge D:/Backups --to E:/Mail --keep-account-names --no-archives
maildepot merge D:/Backups --to E:/Mail --checkpoint-every 200 --csv-encoding utf-8
maildepot merge D:/Takeout --to E:/Mail --fallback-charset cp1254  # adds to E:/Mail

# verify TREE [--deep] [common options]
maildepot verify E:/Mail
maildepot verify E:/Mail --deep
maildepot verify E:/Mail --deep --fallback-charset cp1254

# find [SOURCE...] [filters] [--index FILE] [--all] [--csv | --json] [--limit N]
#   [--keep-folder-names] [--no-gmail-labels] [--export DIR] [--format FORMAT]
#   [--flat] [--with-attachments] [--pdf-font FILE] [--attachments-to DIR]
#   [--dry-run] [--csv-encoding NAME] [--account-map FILE] [--no-archives]
#   [--folder-names FILE] [common options]
maildepot find D:/Backups --from ali --after 2019-01-01
maildepot find E:/Mail --subject invoice --subject fatura --has-attachments
maildepot find E:/Mail --text "quarterly report" --account "ali@*"
maildepot find E:/Mail --body "çağrı" --folder "Inbox/*" --unread
maildepot find E:/Mail --regex --subject "^(re|fw): .*contract"
maildepot find E:/Mail --attachment-name "*.pdf" --min-size 5M --csv > big.csv
maildepot find E:/Mail --to boss@acme.com --before 2015 --json --limit 20
maildepot find E:/Mail --from bank --export D:/Found --format pdf
maildepot find E:/Mail --from bank --export D:/Found --flat --with-attachments
maildepot find E:/Mail --attachment-name "*.jpg" --attachments-to D:/Photos --dry-run
maildepot find --index mail.sqlite --text invoice --export D:/Found --format md
maildepot find D:/Backups --all --keep-folder-names --no-gmail-labels --no-attachments

# index SOURCE... [--index FILE] [--keep-folder-names] [--no-gmail-labels]
#   [--account-map FILE] [--no-archives] [--folder-names FILE] [common options]
maildepot index E:/Mail  # writes maildepot-index.sqlite
maildepot index D:/Backups E:/Mail --index D:/mail.sqlite
maildepot index E:/Mail --index D:/mail.sqlite  # again: reads only what changed

# upload TREE --imap HOST --user NAME [--account NAME] [--folder FOLDER]...
#   [--port N] [--security {ssl,starttls,none}] [--password-env VAR]
#   [--oauth2-token-env VAR] [--folder-prefix NAME] [--dry-run] [common options]
maildepot upload E:/Mail --imap imap.gmail.com --user ali@gmail.com --dry-run
maildepot upload E:/Mail --account ali@gmail.com --imap imap.gmail.com \
    --user ali@gmail.com --password-env MAIL_PASSWORD
maildepot upload E:/Mail --account ali@acme.com --imap outlook.office365.com \
    --user ali@acme.com --oauth2-token-env MAIL_TOKEN
maildepot upload E:/Mail --imap mail.example.com --user ali --folder Inbox \
    --folder Sent/2019 --folder-prefix "Old mail"
maildepot upload E:/Mail --imap localhost --port 1143 --security none --user ali
```

**Behavior notes.**

- Relative paths resolve against the current directory.
- Listings and results go to standard output; summaries, progress meters and errors go
  to standard error, so `maildepot find E:/Mail --csv > found.csv` writes only the rows.
- Output that goes to a file or a pipe is written as UTF-8, and a character the console
  cannot show is replaced.
- In Windows PowerShell 5.1, pipes between programs may garble non-ASCII text; redirect
  to a file instead.

**Exit status.**

| Status | When |
|--------|------|
| 0 | Success |
| 1 | An error; no mailbox found; a source or message could not be read (the rest is still done); `verify` found a problem; the server refused a message |
| 2 | A usage or configuration error |
| 130 | Interrupted with Ctrl+C |

## Accounts and folders

Every source belongs to an account, and every message keeps its folder path. `merge`
names each account by its email address, guessed from the mail itself. It reads the
headers of up to 3000 messages per PST file or account, at most 200 per folder and
sent mail first, and each message adds evidence for the addresses it names:

| Evidence | Weight per message |
|----------|--------------------|
| The `From` of sent mail: the PST's own sent folder, found by the mailbox in any Outlook language (its subfolders too), a sent folder by name in the known languages, or a Gmail `Sent` label | 4 |
| The mailbox Outlook delivered a PST or OST message to (its received-by properties), Exchange addresses turned into internet addresses through the other messages of the file | 4 |
| The envelope recipient that servers add to received mail: the first `Delivered-To`, `X-Original-To`, `Envelope-To` (and similar) or `for <...>` of a `Received` line | 3 |
| The earlier envelope recipients of forwarded mail, such as an old address forwarding to Gmail | 1 |
| The `From` of mail that never passed a mail server (no `Received` lines), filed outside the inbox | 2 in a PST, 1 elsewhere |
| Only without any of these, the `To` and `Cc` of personal mail: one recipient, or 0.5 each for two or three | 1 |

What is left out:

- **Deleted items, junk mail, drafts and the outbox.** They hold other people's mail or
  mail that was never sent. The PST marks them in any language; elsewhere they are
  known by name, and Gmail's `Trash`, `Spam` and `Draft` labels count too.
- **Mailing lists and bulk mail.** A message with `List-Id`, `List-Unsubscribe`,
  `Feedback-ID`, `Precedence: bulk` and the like, or `Auto-Submitted`, never counts by
  its `To` or `Cc`, which name the list, nor by its earlier envelope recipients.
- **Robots.** `noreply@`, `mailer-daemon@`, `postmaster@`, `bounce...@` and
  `undisclosed-recipients` are nobody's mailbox. A `+tag`, as in `ali+shop@gmail.com`,
  is dropped.

How the totals decide:

- **The address with the highest total wins.**
- **A data file named after its account** by Outlook, such as `ali@acme.com.pst`, keeps
  that name when its mail supports it at all (at least 5% of the winner's total). This
  is the `named by the data file` basis.
- **Aliases** are the owner's other addresses with real evidence: sent from, or
  delivered to, in at least two messages, and at least 3% of the winner's total.
- **`--merge-aliases`** makes one account of accounts whose addresses are aliases of
  each other, directly or through a chain. It is named after the address with the most
  sources.
- **Without any evidence,** an account keeps the name from its path (below).

Which sources are guessed together:

- Every PST and OST file is guessed on its own, so `old.pst`, `Outlook 2005.pst` and
  `backup/mail.pst` of one person all become `user1@outlook.com`, and their duplicates
  are removed.
- The mbox, `.eml` and maildir sources of one account are guessed together, because the
  sent mail and the inbox are separate files there.
- Sources named by an account map keep that name. `--keep-account-names` turns address
  naming off.

```bash
maildepot scan D:/Backups --guess-addresses   # see the guesses and their basis
maildepot merge D:/Backups --to E:/Mail --merge-aliases --dry-run
```

The names from paths, used without an address or with `--keep-account-names`:

| Source | Account | Folder |
|--------|---------|--------|
| PST or OST file | The file name without `.pst` or `.ost` and without a date stamp at its end or start, so dated backups such as `Outlook 09.03.2005.pst` and `Outlook 17.12.2004.pst` share the account `Outlook` | The PST folders below the top of the mailbox. Search folders, views and other system folders are left out |
| mbox file in a Thunderbird profile | The directory below `Mail/` or `ImapMail/`, such as `Local Folders` or `imap.gmail.com` | The path below it; `Inbox.sbd/Projects` becomes `Inbox/Projects` |
| Other mbox file | Its parent directory, or the archive name for a file at the top of an archive. `.sbd` directories above it are subfolders, not the account | The file name without `.mbox` or `.mbx`; in `Sent.sbd/2019`, `Sent/2019` |
| Directory of `.eml` files | Its parent directory, as for an mbox file; inside a Thunderbird profile, the directory below `Mail/` or `ImapMail/` | The directory name. Only the files directly in the directory belong to it |
| Maildir folder (a directory with `cur/` and `new/`) | The outermost maildir's name, or its parent's name when it is called `Maildir`, `.maildir` or `mail` | The outermost maildir is `Inbox`; a Maildir++ folder inside it such as `.Archive.2019` becomes `Archive/2019` |

The date stamps left out of PST and OST names are day-month-year dates such as
`09.03.2005` or `9-3-05`, year-month-day dates such as `2005-03-09` or `20050309`, and a
bare year such as `2005`, each with an optional time and in brackets or not. A name that
is only a date, such as `20050309.pst`, stays as it is.

An account map merges sources into one account, such as the same mailbox saved in
several backups. It is a JSON object of pattern to account name. Patterns use `*`, `?`
and `[...]`, ignore case, and are matched against the full source location
(`archive!/member` for a file inside an archive); the first match wins:

```json
{
  "*/outlook*.pst": "ali@acme.com",
  "*/backup-2019.zip!/*": "ali@acme.com",
  "*/imapmail/imap.gmail.com/*": "ali@gmail.com"
}
```

To check the names before a merge, run `scan --guess-addresses`. To change them, write
a map, edit the names and pass the file to `--account-map`:

```bash
maildepot scan D:/Backups --write-account-map accounts.json
maildepot merge D:/Backups --to E:/Mail --account-map accounts.json
```

When `maildepot.toml` sets `account-map` in `[common]`, `scan` skips a map that does
not exist yet with a note, so the same file can name the map before `scan` writes
it. The other commands stop with exit status 2 when the map is missing.

**Folder names.** Well-known top-level folders get the name Thunderbird uses, so that
their copies land in one folder: `Inbox`, `Sent`, `Drafts`, `Trash`, `Junk`, `Outbox`
and `Archives`.

- In a PST, `Sent`, `Trash`, `Outbox` and `Drafts` are found through the mailbox
  itself, in any Outlook language.
- Other folders, and all mbox folders, are matched by name in English, German, Turkish
  and Russian (see `WELL_KNOWN_FOLDER_NAMES`).
- A Gmail folder such as `[Gmail]/Sent Mail` moves to the top as `Sent`.
- Folder names that differ only in case, such as `INBOX` and `Inbox`, become one folder
  named as first seen.
- Folder names in old ANSI PST files (Outlook 97 to 2002) are read in the code page of
  their mail, so Turkish and other non-Western names come out right.
- `--keep-folder-names` turns renaming off.

To unify the names of other languages, pass a JSON object of name to well-known name
with `--folder-names`:

```json
{"Envoyés": "Sent", "Boîte de réception": "Inbox", "Corbeille": "Trash"}
```

```bash
maildepot merge D:/Backups --to E:/Mail --folder-names folders.json
```

**Collapsing subfolders.** `--collapse Inbox,Sent` merges the subfolders of `Inbox` and
`Sent` into them:

- `Inbox.sbd/A` and `Inbox.sbd/B` become part of `Inbox`, and copies between them count
  as duplicates.
- `--collapse all` does this for every top-level folder.
- The names are compared after renaming and without regard to case.
- Other Outlook items kept with `--include` are collapsed too.

```bash
maildepot merge D:/Backups --to E:/Mail --collapse Inbox,Sent
```

**Gmail.** A Gmail Takeout mbox file holds all mail in one file, with the labels of
each message in its `X-Gmail-Labels` header.

- Each message goes to the folder of its labels: trash, spam, drafts, sent mail and the
  inbox win, in that order, then the first label of your own (`Work/2019` becomes a
  subfolder), then `Archives`.
- Labels in other languages, and labels that Takeout wrote as encoded words such as
  `=?UTF-8?Q?...?=`, are decoded first, so `Gönderilenler` goes to `Sent`.
- Gmail's IMAP views `All Mail`, `Starred` and `Important` hold copies of mail that is
  in other folders, so they are read last. A message that is already in the account is
  a duplicate, and one that is not goes to `Archives`.
- `--no-gmail-labels` keeps the file as one folder.

```bash
maildepot merge D:/Takeout/takeout-2023.zip --to E:/Mail
maildepot merge D:/Takeout --to E:/Gmail --no-gmail-labels  # one folder per file
```

## Conversion

A PST keeps no original copy of an email: Outlook splits every message into properties
when it stores it. The email is rebuilt so that no content is lost.

- **Headers.** Received mail keeps its original internet headers (`Received`, `DKIM`,
  `Message-ID` and the rest) unchanged. Only the headers that describe the MIME
  structure (`Content-Type`, `MIME-Version` and similar) are rebuilt. Sent mail and
  drafts have no internet headers, so `Date`, `From`, `To`, `Cc`, `Bcc`, `Subject`,
  `Message-ID`, `In-Reply-To`, `References` and `Importance` are built from the message
  and its recipients.
- **Bodies.** The plain text and HTML bodies are kept as stored, the HTML in its own
  charset. An RTF body is added as `body.rtf` when there is no HTML body.
- **Attachments.** Every file attachment is kept byte for byte with its long file name,
  type and Content-ID. Images that the HTML body shows inline are placed next to it in
  `multipart/related`. An Outlook item attached to a message, such as a forwarded
  email, becomes an attached `message/rfc822` email.
- **Signed mail.** A clear-signed S/MIME message is written back as the signed entity
  Outlook kept, so its signature still verifies.
- **Status.** The read flag becomes the `Status` and `X-Mozilla-Status` headers, and
  `X-Maildepot-Source` and `X-Maildepot-Folder` record the PST and folder the message
  came from.

**Other Outlook items.** Mail, meeting requests and responses, posts and delivery
reports become email. With `--include`, the other items are kept below
`DEST/_items/<account>/<kind>/`, one file per folder:

| Kind | Items | File |
|------|-------|------|
| `contacts` | Contacts | `Contacts.vcf`: vCard 3.0 with names, company, up to three email addresses, phone numbers, postal addresses, web pages, birthday, anniversary, categories, notes and the photo |
| `calendar` | Appointments and meetings | `Calendar.ics`: iCalendar events with the time zone, recurrence rules, removed occurrences (`EXDATE`) and changed occurrences, the organizer and attendees, place, busy status, reminder and privacy |
| `tasks` | Tasks | `Tasks.ics`: iCalendar to-dos with start and due dates, status, percent complete and priority |
| `notes` | Sticky notes | One Markdown file per note |
| `other` | Distribution lists, journal entries and anything else | `<folder>.jsonl`: one JSON object per item with its class, subject, times and body; distribution lists add their members |

Thunderbird and most calendar programs import `.vcf` and `.ics` files. Items are
deduplicated per account by their content. Without `--include`, they are counted as not
kept.

```bash
maildepot merge D:/Backups --to E:/Mail --include contacts,calendar
maildepot merge D:/Backups --to E:/Mail --include all
```

`.eml` and maildir messages need no conversion and are copied as they are, with two
small exceptions:

- An `.eml` file that starts with an mbox `From ` line loses that line.
- A maildir message without a `Status` header gets one from its file name flags
  (`:2,S` is read, anything else unread).

Messages are read in file name order, `cur/` before `new/`.

## Duplicates

Two copies of one email rarely share bytes, so duplicates are found by content:

- **With a Message-ID,** two messages are duplicates when they have the same Message-ID
  (ignoring case and angle brackets) and the same attachments.
- **Without one,** they must have the same date to the second, sender address, subject,
  body text and attachments.
- Status headers, MIME boundaries and encodings do not matter.

Which copy is kept, and where copies are compared:

- The first copy is kept. mbox, `.eml` and maildir sources are read before PST and OST
  sources, each in path order, so the copy with the original bytes wins over a rebuilt
  one.
- `--scope` decides where copies are compared: `folder` (the same folder of the same
  account, the default), `account` or `all`.
- Identical source files found by `mark_copies` are read only once.
- The digests of the messages written are kept in the state file, not in memory, so
  later runs find duplicates against everything the tree already holds.

```bash
maildepot merge D:/Backups --to E:/Mail --scope account  # a copy in any folder
maildepot merge D:/Old/outlook.pst --to E:/Outlook --no-dedup  # keep every copy
```

## The mail tree

```text
E:/Mail/
  ali@acme.com/
    Inbox                 mbox file
    Inbox.sbd/Projects    subfolder of Inbox
    Sent
  imap.gmail.com/
    Inbox
  _items/
    ali@acme.com/
      contacts/Contacts.vcf
      calendar/Calendar.ics
  _maildepot/
    state.sqlite          what every run read and wrote; used to resume and verify
    sources.csv           every source: kind, location, account, status and counts
    duplicates.csv        every copy left out and the copy that was kept
    issues.csv            messages with lost or incomplete content, unreadable items
    summary.json          options, totals, files written and guessed addresses
    report.html           a page of the tree: accounts, folders, years, top senders,
                          the largest messages and every source
```

To open the tree in Thunderbird, copy an account directory into the
`Mail/Local Folders` directory of a Thunderbird profile while Thunderbird is closed, or
import the files with an mbox import add-on.

Two options change the file layout:

- `--split-by-year`: a folder holds one subfolder per year (`Inbox.sbd/2019`), and
  messages without a valid date go to `undated`.
- `--max-size SIZE`: a file that would grow past the size is continued in `Inbox-002`,
  `Inbox-003` and so on. A single message larger than the size gets a file of its own.

```bash
maildepot merge D:/Backups --to E:/Mail --split-by-year --max-size 2G
```

`duplicates.csv` and `issues.csv` grow with every run. `sources.csv`, `summary.json` and
`report.html` describe the whole tree after the last run.

## Resuming and adding sources

`merge` writes the tree in place and keeps a record of its work in
`DEST/_maildepot/state.sqlite`. Every `--checkpoint-every` items (default 1000) and at
the end of each source, it saves the size of every file it wrote, the digests of the
messages, the counts and how far each source was read, all at once.

- **After an interruption,** run the same command again. Every file is cut back to its
  size at the last checkpoint, which removes what was written after it, and each source
  goes on after the last item that was saved. The tree ends up as if the run had never
  stopped. Ctrl+C, a crash and a power cut all count as interruptions.
- **To add sources,** run `merge` again into the same tree with more `SOURCE`
  arguments. A source that an earlier run finished and that has not changed since (same
  size and modification time) is not read again and shows as `[done]`. New messages
  are compared with everything in the tree, so their duplicates are left out too.
- **The tree options must stay the same.** A run with another `--scope`, `--no-dedup`,
  `--keep-folder-names`, `--no-gmail-labels`, `--collapse`, `--split-by-year` or
  `--max-size` than
  the tree was made with stops with an error before it reads anything. Other options,
  such as `--include` or `--workers`, may change.
- **A dry run into an existing tree** reads the state into memory and counts what a
  real run would add, without changing the tree.

`verify` uses the same state file: it checks that every file has the size and the
number of messages the last checkpoint recorded. Do not edit an mbox file of the tree
by hand, or `verify` reports it and a resumed run cuts it back.

## Searching and exporting

`find` reads its sources the way `merge` does and lists the emails that match its
filters.

- The sources can be any backups or a merged tree; nothing is written.
- Each email is listed once, even if several backups hold it, unless `--all` is given.
- Text is compared without regard to case and accents: `istanbul` finds `İSTANBUL`, and
  `cagri` finds `Çağrı`.
- With `--regex`, the values are regular expressions, matched without regard to case
  only.

```bash
maildepot find D:/Backups --from bank --after 2019        # any backups
maildepot find E:/Mail --subject invoice --has-attachments  # a merged tree
maildepot find E:/Mail --regex --subject "^(re|fw): .*contract"
```

A line shows the date, sender, subject, account, folder and size:

```text
2019-06-03 09:00  Bank <info@bank.com>  Ekstre  [ali@acme.com/Inbox, 48.2 KB]
```

`--export DIR` writes each email found below `DIR/<account>/<folder>/`, named by its
date and subject, such as `2019-06-03 0900 Ekstre.eml`, with `-01`, `-02` added when a
name is taken:

| Format | File |
|--------|------|
| `eml` | The email byte for byte |
| `mbox` | One mbox file per account and folder, as in a merged tree |
| `txt` | The headers, the body as text and the list of attachments |
| `md` | The same as Markdown, with the headers in a table |
| `html` | A page that shows the email as it was written, below a block with its headers and attachments. Images inside the email are embedded, so the page needs nothing else to open; no extra needed |
| `pdf` | A4 pages, made by the `--renderer` below |
| `png` | One picture of the whole email, made by the `--renderer` below |

PDF and PNG files are made by one of three renderers, each with its own extra:

| `--renderer` | Result | Extra |
|--------------|--------|-------|
| `text` (default) | The headers and the body as text, the images of the body below it, in a font with Turkish, Cyrillic and Greek letters | `pdf`; PNG also needs `xhtml2pdf` |
| `browser` | The HTML page as it looks on screen: layout, fonts, colors, images. Printed by Microsoft Edge or Google Chrome, which runs hidden; content wider than the page is scaled down to fit | `browser` |
| `xhtml2pdf` | The HTML page laid out without a browser: text, tables, colors and images, with only part of CSS, so designed newsletters come out simpler | `xhtml2pdf` |

```bash
maildepot find E:/Mail --from bank --export D:/Found                 # .eml files
maildepot find E:/Mail --from bank --export D:/Found --format html
maildepot find E:/Mail --from bank --export D:/Found --format pdf    # text renderer
maildepot find E:/Mail --from bank --export D:/Found --format pdf --renderer browser
maildepot find E:/Mail --from bank --export D:/Found --format png --renderer xhtml2pdf
maildepot find E:/Mail --from bank --export D:/Found --flat --with-attachments
```

What HTML, PDF and PNG files leave out:

- Scripts, always.
- Everything from the internet, such as tracking pixels, unless `--remote-content` is
  given. Links still work.
- Images that the body shows, such as a logo in a signature, are part of the page, so
  they are neither listed nor saved (`--with-attachments`) as attachments. `eml`
  exports leave them out of the saved attachments too.

Outlook items whose HTML body links an image are converted with the image inside the
body, as Outlook shows it.

**Collecting attachments.** `--attachments-to DIR` saves every attachment of the emails
found in one directory, each different file once, named as attached.
`DIR/manifest.csv` lists every attachment found, with the file it was saved as, its
size, its BLAKE2b digest, and the date, sender, subject, account, folder and source of
its email.

```bash
maildepot find E:/Mail --attachment-name "*.pdf" --attachments-to D:/PDFs
```

**Search index.** Reading every source for each search takes as long as a merge.
`index` reads the sources once into an SQLite file with a full-text index of the
headers, body text and attachment names.

- `find --index FILE` then answers in a fraction of a second, with the same filters.
- Run `index` again to bring the index up to date. Only sources whose size or
  modification time changed, and sources an interrupted run did not finish, are read
  again.
- An export from an index reads the emails from their sources, each source once. An
  email whose source has changed since is left out with a warning.

```bash
maildepot index E:/Mail --index D:/mail.sqlite
maildepot find --index D:/mail.sqlite --text invoice --export D:/Found --format md
```

## Uploading to an IMAP server

`upload` copies the mail of one account of a tree to a mail server, such as Gmail,
Outlook.com, iCloud, Yandex or a company server.

- Each folder of the tree becomes a folder on the server, created when missing.
- `Inbox` goes to the server's `INBOX`. `Sent`, `Drafts`, `Trash`, `Junk` and
  `Archives` go to the server's folders marked for that use (RFC 6154), whatever they
  are called, such as `[Gmail]/Sent Mail` or `Sent Items`.
- Folder names with non-ASCII letters are encoded as IMAP requires.
- Each message keeps its read state and its date.
- Contacts and calendars are not uploaded.

Start with a dry run: it logs in and shows which server folder each folder goes to.

```bash
maildepot upload E:/Mail --account ali@gmail.com --imap imap.gmail.com \
    --user ali@gmail.com --password-env MAIL_PASSWORD --dry-run
```

**Resuming.** What was sent is recorded in `TREE/_maildepot/upload-state.sqlite`, per
server, user and folder, right after the server accepts each message.

- Run the same command again after an interruption, or after another merge, and only
  the messages not yet sent go.
- A message the server refuses, such as one larger than its limit, is listed and
  counted, and the upload goes on.

Most providers need an app password or OAuth 2.0 instead of your account password:

| Provider | Server | Login |
|----------|--------|-------|
| Gmail | `imap.gmail.com` | An app password (Google Account, Security, App passwords), with 2-step verification on |
| Outlook.com, Microsoft 365 | `outlook.office365.com` | `--oauth2 microsoft`; passwords and app passwords are refused |
| Yandex | `imap.yandex.com` | An app password, with IMAP access turned on in the mail settings |
| iCloud | `imap.mail.me.com` | An app-specific password |

Gmail shows each folder as a label. Providers limit how much may be uploaded per day;
when a large account reaches the limit, the server refuses the rest, and the next run
sends it. A failed login to Gmail or Microsoft says what the provider needs instead.

**A password in a variable.** `--password-env VAR` reads the password from an
environment variable, which must be set in the same window before maildepot runs:

| Shell | Command |
|-------|---------|
| PowerShell | `$env:MAIL_PASSWORD = "..."` |
| Command Prompt | `set MAIL_PASSWORD=...` |
| macOS and Linux | `export MAIL_PASSWORD=...` |

PowerShell's `$MAIL_PASSWORD = "..."` makes no environment variable, and one made with
`setx` is seen only by windows opened afterwards.

For example, to copy the `Invoices` folder of a work account to iCloud Mail with an
app-specific password (made at account.apple.com, under Sign-In and Security), in
PowerShell:

```powershell
$env:ICLOUD_PASSWORD = "xxxx-xxxx-xxxx-xxxx"
maildepot upload E:/Mail --account ali@acme.com --folder Invoices --imap imap.mail.me.com --user ali@icloud.com --password-env ICLOUD_PASSWORD --dry-run
```

The dry run logs in and lists where each folder would go:

```text
[folder] Invoices -> Invoices
ali@acme.com: 412 messages would be uploaded (38.6 MB), 0 sent before, 0 refused
```

Run the same command without `--dry-run` to upload. Without `--password-env`, maildepot
asks for the password and shows nothing as you type.

### Microsoft sign-in

Microsoft 365 (Exchange Online) and Outlook.com accept neither passwords nor app
passwords for IMAP, only OAuth 2.0 tokens. `--oauth2 microsoft` gets one without any
extra package:

1. maildepot prints a short code.
2. You open https://microsoft.com/devicelogin in any browser, enter the code and sign in
   as usual, with two-step verification.
3. The upload starts.

When the token runs out during a long upload, it is renewed and the connection opened
again by itself. With `--oauth2-cache FILE`, the next run signs in without a code.

Microsoft lets only registered apps ask for a token, so the sign-in needs the client
ID of an app registration, made once in the Microsoft Entra admin center. A Microsoft
365 administrator can make one for the organization; for Outlook.com, a free Azure
account gives a directory to make it in.

1. Open https://entra.microsoft.com, then **Applications > App registrations > New
   registration**.
2. Give it a name such as `maildepot`. Under **Supported account types**, choose the
   accounts that will upload: your organization only, or **Accounts in any
   organizational directory and personal Microsoft accounts** for Outlook.com too. No
   redirect URI is needed. Register.
3. Copy the **Application (client) ID** from the overview: that is `--oauth2-client-id`.
4. Under **Authentication**, set **Allow public client flows** to **Yes** and save.
5. Under **API permissions > Add a permission > APIs my organization uses**, search for
   **Office 365 Exchange Online**, choose **Delegated permissions** and tick
   **IMAP.AccessAsUser.All**. Add it. In an organization, an administrator may need to
   **Grant admin consent**.
6. IMAP must be on for the mailbox: in Outlook.com under **Settings > Mail > Forwarding
   and IMAP**; in Microsoft 365, an administrator turns it on per mailbox.

```bash
maildepot upload E:/Mail --account ali@acme.com --imap outlook.office365.com \
    --user ali@acme.com --oauth2 microsoft --oauth2-client-id 11111111-2222-3333-4444-555555555555 \
    --oauth2-cache D:/Keys/acme-token.json --dry-run
```

Use `--oauth2-tenant consumers` for an Outlook.com, Hotmail or Live address when the
app accepts personal accounts, or your organization's tenant ID when it accepts only
its own.

## Library guide

### Finding mailboxes

```python
from maildepot import AccountMap
from maildepot import find_sources
from maildepot import mark_copies

sources = find_sources(
    ["D:/Backups", "C:/Users/ali/AppData/Roaming/Thunderbird"],
    include_archives=True,  # also look inside zip, tar.gz and gz archives
    account_map=AccountMap({"*/outlook*.pst": "ali@acme.com"}),  # default: None
    limits=None,  # crawler ExtractionLimits for archives; None: the defaults
    progress=None,  # a crawler ProgressMeter, advanced once per file looked at
)
sources = mark_copies(
    sources,  # sets copy_of on files identical to an earlier one
    progress=None,  # a crawler ProgressMeter, advanced once per megabyte read
)

for source in sources:
    source.kind  # MailboxKind.PST, .OST, .MBOX, .EML or .MAILDIR
    source.location  # 'D:/Backups/old.zip!/Mail/Inbox' for an archive member
    source.account, source.folder  # 'Local Folders', ('Inbox',)
    source.is_pst  # True for PST and OST files
    source.is_directory  # True for a directory of .eml files or a maildir folder
```

- `find_sources` returns the mailboxes in path order and skips unreadable files and
  archives with a logged warning. It raises `FileNotFoundError` for a root that does
  not exist. Archives inside archives are not opened.
- `AccountMap.from_file("accounts.json")` loads a map and raises `ConfigError` if the
  file is missing or not valid JSON, or an account name is empty.
- A directory source's `path` is the directory (or the archive, with `member` the
  directory inside it ending in `/`), and its `size` is the total size of its message
  files.

`detect_kind` tells the kind of one file from its first bytes:

```python
from maildepot import detect_kind

with open("D:/Mail/Inbox", "rb") as stream:
    detect_kind(stream.read(4096), "Inbox")  # MailboxKind.MBOX
```

`probe_sources` looks inside mailboxes, as `scan --tree` and `scan --stats` do:

```python
from maildepot import probe_sources

for probe in probe_sources(
    sources,
    stats=False,  # True also reads every header: unread, size, dates
    temporary_dir=None,  # where a PST or OST inside an archive is unpacked
    progress=None,  # a crawler ProgressMeter, advanced once per item
):
    probe.source, probe.error  # error: why the mailbox could not be read, or None
    for folder in probe.folders:  # FolderStats, in tree order
        folder.path, folder.items  # ('Inbox', 'Projects'), 56
        folder.messages, folder.other, folder.unread  # with stats=True
        folder.size, folder.oldest, folder.newest, folder.errors
    probe.total()  # a FolderStats with the sums
```

Copies (`copy_of`) are left out. A PST or OST file's folders and counts come from its
folder table, empty folders included; other mailboxes are read to count.

### Guessing account addresses

```python
from maildepot import AccountMap
from maildepot import find_sources
from maildepot import guess_addresses
from maildepot import merge_alias_accounts
from maildepot import name_accounts_by_address
from maildepot import write_account_map

sources = find_sources(["D:/Backups"])
guesses = guess_addresses(
    sources,
    sample=3000,  # message headers read per PST file or account
    folder_sample=200,  # message headers read per folder
    limits=None,  # crawler ExtractionLimits for archives; None: the defaults
    temporary_dir=None,  # a directory to unpack PST files from archives; None: skip
    progress=None,  # a crawler ProgressMeter, advanced once per message read
)
guesses["D:/Backups/old.pst"]
# AddressGuess(address='user1@outlook.com', basis='sent', aliases=('user1@gmail.com',))
named = name_accounts_by_address(sources, guesses)  # accounts renamed, named=True
joined = merge_alias_accounts(named, guesses)  # aliases of one person: one account
count = write_account_map("accounts.json", joined)  # every source to its account
account_map = AccountMap.from_file("accounts.json")
sources = find_sources(["D:/Backups"], account_map=account_map)
```

- `guess_addresses` returns a guess per source location. It reads only the message
  headers, and leaves out sources without evidence and sources whose account came from
  an account map (`named`).
- It skips the sources it cannot read with a logged warning, and PST files inside
  archives unless `temporary_dir` is given.
- `merge_alias_accounts` gives each group of aliases the name of the account with the
  most sources; on a tie, the first by name.
- `write_account_map` writes the file atomically, replacing it if it exists.
- `merge_mailboxes` does all this itself unless `name_by_address=False`.

To weigh messages yourself, such as from another program, use an `AddressTally`:

```python
from maildepot import AddressTally

tally = AddressTally(sample=3000, folder_sample=200)
tally.add_store_name("ali", "ali@acme.com")  # the name Outlook shows for a data file
tally.add("ali", data, folder=("Inbox",))  # email bytes or only the headers; True
tally.wants("ali", ("Inbox",))  # whether one more message of that folder would count
tally.guesses()
# {'ali': AddressGuess(address='ali@acme.com', basis='store', aliases=())}
```

### Merging

```python
from crawler import DEFAULT_EXTRACTION_LIMITS

from maildepot import MergeOptions
from maildepot import merge_mailboxes

options = MergeOptions(
    deduplicate=True,  # remove duplicates
    scope="folder",  # "folder" | "account" | "all"
    keep_folder_names=False,  # True keeps "Sent Items" as is
    gmail_labels=True,  # False keeps a Gmail Takeout file as one folder
    collapse=frozenset(),  # parse_collapse("Inbox,Sent"): no subfolders there
    split_by_year=False,  # True writes Inbox.sbd/2019, Inbox.sbd/2020, ...
    max_file_size=None,  # bytes; 2 * 1024**3 starts Inbox-002 past 2 GiB
    limits=DEFAULT_EXTRACTION_LIMITS,  # crawler limits for reading archives
    name_by_address=True,  # False keeps the account names from the paths
    merge_aliases=False,  # True makes one account of a person's addresses
    include=frozenset({"contacts", "calendar"}),  # default: frozenset(), email only
    workers=1,  # processes that read PST and OST files
    checkpoint_every=1000,  # items between checkpoints
    csv_encoding="utf-8-sig",  # the encoding of the CSV reports
    fallback_charset=None,  # 8-bit text without a charset; None: the system's
)
report = merge_mailboxes(
    sources,
    "E:/Mail",
    options,
    dry_run=False,  # True reads and counts, writes nothing
    show_progress=False,  # True shows the guessing and merging meters on stderr
)
report.written, report.duplicates, report.skipped, report.errors, report.issues
report.files  # ['ali@acme.com/Inbox', 'ali@acme.com/Sent', ...]
report.items  # {'contacts': 120, 'calendar': 845}
report.resumed  # True when the run added to a tree an earlier run started
report.addresses  # {'ali@acme.com': 'ali@acme.com'}: the address of each account
report.address_bases  # {'ali@acme.com': 'sent'}; or 'received', or 'store'
report.address_aliases  # {'ali@acme.com': ['ali@gmail.com']}
for result in report.results:
    result.status, result.source.location, result.written  # 'merged', ..., 120
```

- `merge_mailboxes` raises `DestinationError` if the destination is a file, a
  directory that holds anything but a maildepot tree, or a tree made with other tree
  options (see [Resuming and adding sources](#resuming-and-adding-sources)).
- A source that fails is reported with status `"failed"` and its `error`; the others
  are still merged.
- On `KeyboardInterrupt` or any other exception, the state stays at the last
  checkpoint, and the next call goes on from there.

### Checking a tree

```python
from maildepot import verify_tree

report = verify_tree(
    "E:/Mail",
    deep=False,  # True reads every source again
    limits=None,  # crawler ExtractionLimits for archives; None: the defaults
    fallback_charset=None,  # the one the merge used
    progress=None,  # a crawler ProgressMeter, advanced once per message read
)
report.is_ok  # True
report.files, report.messages  # 14, 52113
report.sources, report.source_messages  # 0, 0 without deep
for problem in report.problems:
    problem.kind, problem.path, problem.detail
    # ('size', 'ali@acme.com/Inbox', '1,204 bytes; the merge wrote 1,203')
```

`verify_tree` changes nothing and raises `DestinationError` if the directory holds no
maildepot tree. A problem's `kind` is `"missing"`, `"size"`, `"count"`, `"unread"` (a
source could not be read again) or `"not-merged"` (emails of a source that are not in
the tree; `detail` lists the first ten item numbers).

### Finding messages

```python
import datetime

from maildepot import MessageFilter
from maildepot import find_messages
from maildepot import find_sources

message_filter = MessageFilter(
    senders=("bank",),  # From contains any of these
    recipients=(),  # To, Cc, Bcc or a delivery header contains any of these
    subjects=("ekstre", "statement"),
    bodies=(),
    texts=(),  # any of the above, or an attachment name
    has_attachments=True,  # None: any
    attachment_names=("*.pdf",),  # patterns
    min_size=None,  # bytes of the whole email
    max_size=None,
    after=datetime.datetime(2019, 1, 1, tzinfo=datetime.timezone.utc),  # inclusive
    before=None,  # exclusive
    accounts=("ali@*",),  # patterns, without regard to case
    folders=("Inbox", "Inbox/*"),
    unread=None,  # True: only unread; False: only read
    regex=False,  # True: the text values are regular expressions
)
for found in find_messages(
    find_sources(["E:/Mail"]),
    message_filter,
    unique=True,  # each email once, even if several sources hold it
    keep_folder_names=False,
    gmail_labels=True,
    limits=None,
    temporary_dir=None,  # a directory to unpack PST files from archives; None: skip
    fallback_charset=None,
    progress=None,  # a crawler ProgressMeter, advanced once per message read
):
    found.date, found.sender  # datetime(...), 'Bank <info@bank.com>'
    found.subject  # 'Ekstre'
    found.account, found.folder, found.size  # 'ali@acme.com', ('Inbox',), 49321
    found.data  # the email as bytes
```

An empty `MessageFilter()` matches every message. Filters on the body, attachments or
`texts` read the whole message; the others read only the headers. Sources that cannot
be read are skipped with a logged warning. `fold_text` folds text the way the filters
compare it:

```python
from maildepot import fold_text

fold_text("İSTANBUL Çağrı")  # 'istanbul cagri'
```

### Exporting

```python
from pathlib import Path

from maildepot import AttachmentStore
from maildepot import Exporter
from maildepot import MessageFilter
from maildepot import find_messages
from maildepot import find_pdf_font
from maildepot import find_sources

exporter = Exporter(
    "D:/Found",
    "pdf",  # one of EXPORT_FORMATS: eml, mbox, txt, md, html, pdf, png
    flat=False,  # True writes every file straight into the directory
    save_attachments=False,  # True saves each email's attachments next to it
    pdf_font=find_pdf_font(),  # a TrueType file; default: the first one found
    renderer="text",  # one of RENDERERS: "text" | "browser" | "xhtml2pdf"
    browser=None,  # "msedge", "chrome", "chromium" or a program file
    remote_content=False,  # True loads images from the internet
    fallback_charset=None,
    dry_run=False,  # True names the files without writing them
)
store = AttachmentStore(Path("D:/Attachments"), csv_encoding="utf-8-sig", dry_run=False)
message_filter = MessageFilter(senders=("bank",))
for found in find_messages(find_sources(["E:/Mail"]), message_filter):
    exporter.add(found)  # returns the file it went to
    store.add_all(found, fallback_charset=None)  # ['ekstre.pdf']: the names saved as
exporter.close()  # closes the mbox files and the browser
store.close()  # writes manifest.csv
exporter.files  # [Path('D:/Found/ali@acme.com/Inbox/2019-06-03 0900 Ekstre.pdf'), ...]
store.files, store.duplicates  # 41, 7
```

`Exporter` raises `ExportError` for an unknown format or renderer, and for `pdf` and
`png` when the renderer's package or a font is missing. `find_pdf_font` returns `None` when it finds none of
Arial, Segoe UI, Calibri, DejaVu Sans and Liberation Sans.

### Searching an index

```python
from maildepot import MessageFilter
from maildepot import build_index
from maildepot import find_sources
from maildepot import load_messages
from maildepot import search_index

report = build_index(
    "D:/mail.sqlite",
    find_sources(["E:/Mail"]),
    keep_folder_names=False,
    gmail_labels=True,
    limits=None,
    temporary_dir=None,
    fallback_charset=None,
    progress=None,  # a crawler ProgressMeter, advanced once per message read
)
report.indexed, report.unchanged, report.failed, report.messages  # 3, 0, 0, 52113
listed = list(
    search_index(
        "D:/mail.sqlite",
        MessageFilter(texts=("invoice",)),
        unique=True,
        fallback_charset=None,
    )
)
for found in load_messages(listed, limits=None, temporary_dir=None):
    found.data  # the email, read from its source
```

`search_index` yields messages by date, with `body` and `attachments` filled but no
`data`. It raises `SearchIndexError` when the file is missing or not a maildepot index.
`load_messages` reads each source once, so it yields the messages grouped by source.

### Uploading

```python
from maildepot import ImapSettings
from maildepot import tree_accounts
from maildepot import upload_tree

tree_accounts("E:/Mail")  # ['ali@acme.com', 'ali@gmail.com']
settings = ImapSettings(
    host="imap.gmail.com",
    user="ali@gmail.com",
    password="app password",  # or oauth2_token="..." for XOAUTH2
    oauth2_token=None,
    oauth2_token_provider=None,  # a function returning a fresh token per login
    port=None,  # default: 993 for "ssl", 143 otherwise
    security="ssl",  # "ssl" | "starttls" | "none"
    folder_prefix="",  # such as "Old mail"
    timeout=60,  # seconds
)
report = upload_tree(
    "E:/Mail",
    settings,
    account="ali@gmail.com",  # default: the only account of the tree
    folders=("Inbox", "Sent/2019"),  # default: every folder
    dry_run=True,  # True logs in and lists the folders, sends nothing
    progress=None,  # a crawler ProgressMeter, advanced once per mbox file
)
report.uploaded, report.already, report.failed  # 4120, 0, 1
report.folders  # {'Inbox': 'INBOX', 'Sent': '[Gmail]/Sent Mail', ...}
report.failures  # [('Inbox', 'message too large')]
```

For Microsoft 365 and Outlook.com, `MicrosoftLogin` signs in with a device code and
renews the token:

```python
from maildepot import MicrosoftLogin

login = MicrosoftLogin(
    "11111111-2222-3333-4444-555555555555",  # the client ID of your app registration
    tenant="common",  # "consumers", "organizations" or a tenant ID
    cache="D:/Keys/acme-token.json",  # default: None, sign in each time
    show=print,  # receives the "enter the code ..." instructions
)
settings = ImapSettings(
    host="outlook.office365.com", user="ali@acme.com", oauth2_token_provider=login.token
)
```

`upload_tree` raises `UploadError` when it cannot connect or log in, or a folder cannot
be created. `encode_imap_folder("Çağrı")` returns the folder name in IMAP's modified
UTF-7, `'&AMc-a&AR8-r&ATE-'`.

### Configuration and folder names

```python
from maildepot import find_config
from maildepot import load_config
from maildepot import load_folder_names
from maildepot import register_folder_names

path = find_config(None)  # Path('maildepot.toml') in the current directory, or None
load_config("maildepot.toml")  # {'merge': {'split_by_year': True, ...}, ...}
register_folder_names(load_folder_names("folders.json"))  # {"Envoyés": "Sent"}
register_folder_names({"Gönderilenler": "Sent"})
```

`find_config` raises `ConfigError` when a given file is missing; `load_config` raises it
for invalid TOML, with option names turned into identifiers (`split-by-year` to
`split_by_year`). `register_folder_names` adds to `WELL_KNOWN_FOLDER_NAMES` for the rest
of the process.

### Reading PST and mbox files

```python
from maildepot import PstFile
from maildepot import build_email
from maildepot import iter_mbox

with PstFile("D:/Backups/outlook.pst") as pst_file:
    pst_file.display_name  # 'Personal Folders'
    pst_file.named_properties  # the file's map of named properties
    pst_file.count_entries(only_folders=None)  # 5120
    for entry in pst_file.iter_entries(only_folders=None):  # {"Sent"}: sent mail
        entry.folder, entry.role, entry.number  # ('Sent Items',), 'Sent', 12
        if entry.message is None:
            print(entry.error)
            continue
        entry.message.message_class  # 'IPM.Note'
        issues: list[str] = []
        data = build_email(
            entry.message,
            extra_headers=[("X-Archive", "2019")],  # added after its own headers
            issues=issues,  # receives problems such as linked attachments
        )

with open("D:/Mail/Inbox", "rb") as stream:
    for message in iter_mbox(stream):
        message.from_line, message.data  # b'From - Mon Jan 01 ...', b'Subject: ...'
```

`PstFile` raises `OSError` for a file libpff cannot open. `iter_entries` yields an entry
with `error` set for an item that cannot be read and goes on with the next one.
`build_email` returns the email as bytes with LF line endings, not yet quoted for mbox.
`iter_mbox` yields each message's bytes exactly as stored, including `>From ` quoting.

### Folders and fingerprints

```python
from maildepot import WELL_KNOWN_FOLDER_NAMES
from maildepot import canonical_folder
from maildepot import collapse_folder
from maildepot import fingerprint
from maildepot import parse_collapse

canonical_folder(["Gesendete Elemente", "2019"])  # ('Sent', '2019')
canonical_folder(["Sent Items"], keep_names=True)  # ('Sent Items',)
canonical_folder(["Elementos enviados"], role="Sent")  # ('Sent',)
collapse_folder(("Inbox", "A", "B"), parse_collapse("Inbox,Sent"))  # ('Inbox',)
collapse_folder(("Projects", "X"), parse_collapse("Inbox,Sent"))  # ('Projects', 'X')
WELL_KNOWN_FOLDER_NAMES["входящие"]  # 'Inbox'
fingerprint(b"Message-ID: <1@acme.com>\n\nHello\n")  # 16 bytes
fingerprint(b"Subject: Hi\n\n>From here\n", quoted=False)  # not quoted for mbox
```

## API reference

These names are importable from `maildepot`. Optional arguments after `*` are
keyword-only.

**Finding and merging.**

| Function | Returns |
|----------|---------|
| `find_sources(roots, *, include_archives=True, account_map=None, limits=None, progress=None)` | `list[MailboxSource]` of every mailbox below `roots` (directories or files), in path order |
| `mark_copies(sources, *, progress=None)` | A new list with `copy_of` set on files identical to an earlier one |
| `detect_kind(head, name="")` | The `MailboxKind` of a file from its first bytes and name, or `None` |
| `probe_sources(sources, *, stats=False, temporary_dir=None, progress=None)` | `list[MailboxProbe]`, the folders of each source that is not a copy |
| `guess_addresses(sources, *, sample=3000, folder_sample=200, limits=None, temporary_dir=None, progress=None)` | `dict[str, AddressGuess]` of source location to its address |
| `name_accounts_by_address(sources, guesses)` | A new list with each guessed source's account set to its address and `named` set |
| `merge_alias_accounts(sources, guesses)` | A new list with accounts that are aliases of each other made one |
| `write_account_map(path, sources)` | Writes a JSON account map of every source's location to its account; returns the number of sources |
| `merge_mailboxes(sources, destination, options=None, *, dry_run=False, show_progress=False)` | `MergeReport`; raises `DestinationError` |
| `verify_tree(destination, *, deep=False, limits=None, fallback_charset=None, progress=None)` | `VerifyReport`; raises `DestinationError` for a directory without a tree |

**Searching, exporting and uploading.**

| Function | Returns |
|----------|---------|
| `find_messages(sources, message_filter=None, *, unique=True, keep_folder_names=False, gmail_labels=True, limits=None, temporary_dir=None, fallback_charset=None, progress=None)` | An iterator of `FoundMessage` |
| `fold_text(text)` | `text` without case and accents, as the filters compare it |
| `build_index(index_path, sources, *, keep_folder_names=False, gmail_labels=True, limits=None, temporary_dir=None, fallback_charset=None, progress=None)` | `IndexReport`; raises `SearchIndexError` for a file that is not an index |
| `search_index(index_path, message_filter=None, *, unique=True, fallback_charset=None)` | An iterator of `FoundMessage` without `data`, by date; raises `SearchIndexError` |
| `load_messages(messages, *, limits=None, temporary_dir=None)` | An iterator of the `messages` with `data` read, grouped by source |
| `find_pdf_font()` | The path of a TrueType font with Turkish and Cyrillic letters, or `None` |
| `tree_accounts(tree)` | The account directories of a tree, sorted |
| `upload_tree(tree, settings, *, account=None, folders=(), dry_run=False, progress=None)` | `UploadReport`; raises `UploadError` |
| `encode_imap_folder(name)` | `name` in the modified UTF-7 of IMAP |

**Configuration, folders and lower-level functions.**

| Function | Returns |
|----------|---------|
| `find_config(explicit)` | The configuration file to use: `explicit`, else `maildepot.toml` in the current directory, else `None`; raises `ConfigError` for a missing `explicit` |
| `load_config(path)` | `dict[str, dict[str, object]]` of table to options, `-` in names turned into `_`; raises `ConfigError` |
| `parse_item_kinds(text)` | `frozenset` of the kinds in `"contacts,calendar"` or `"all"`; raises `ConfigError` for an unknown kind |
| `canonical_folder(folder, *, role=None, keep_names=False)` | The folder path with a well-known top-level folder renamed |
| `parse_collapse(text)` | `frozenset` of the lowercase folder names in `"Inbox,Sent"`, or `{COLLAPSE_ALL}` for `"all"`; raises `ConfigError` for an empty list |
| `collapse_folder(folder, collapse)` | `folder` cut to its top-level folder when that is in `collapse` (or `collapse` holds `COLLAPSE_ALL`) |
| `load_folder_names(path)` | `dict[str, str]` from a JSON file of folder name to well-known name; raises `ConfigError` |
| `register_folder_names(names)` | `None`; adds the names to `WELL_KNOWN_FOLDER_NAMES` |
| `fingerprint(data, *, quoted=True)` | The 16-byte duplicate fingerprint of an email |
| `build_email(message, *, extra_headers=None, issues=None)` | The `MapiMessage` as email bytes; content problems are appended to `issues` |
| `iter_mbox(stream)` | An iterator of `MboxMessage` from a binary stream |

**Options and results.**

| Name | Fields or methods |
|------|-------------------|
| `MergeOptions` | (frozen) `deduplicate=True`, `scope="folder"`, `keep_folder_names=False`, `gmail_labels=True`, `collapse=frozenset()`, `split_by_year=False`, `max_file_size=None`, `limits=DEFAULT_EXTRACTION_LIMITS`, `name_by_address=True`, `merge_aliases=False`, `include=frozenset()`, `workers=1`, `checkpoint_every=1000`, `csv_encoding="utf-8-sig"`, `fallback_charset=None` |
| `MergeReport` | `destination`, `dry_run`, `results`, `files`, `bytes_written`, `issues`, `addresses` (account to address), `address_bases` (account to `"sent"`, `"received"` or `"store"`), `address_aliases` (account to its other addresses), `items` (kind to count), `resumed`; properties `messages`, `written`, `duplicates`, `skipped`, `errors` |
| `SourceResult` | `source`, `status` (`"merged"`, `"done"`, `"copy"` or `"failed"`), `messages`, `written`, `duplicates`, `items`, `skipped`, `errors`, `error` |
| `VerifyReport` | `destination`, `files`, `messages`, `sources`, `source_messages`, `problems`; property `is_ok` |
| `VerifyProblem` | (frozen) `kind` (`"missing"`, `"size"`, `"count"`, `"unread"` or `"not-merged"`), `path`, `detail` |
| `MessageFilter` | (frozen) `senders=()`, `recipients=()`, `subjects=()`, `bodies=()`, `texts=()`, `has_attachments=None`, `attachment_names=()`, `min_size=None`, `max_size=None`, `after=None`, `before=None`, `accounts=()`, `folders=()`, `unread=None`, `regex=False`; property `needs_body` |
| `FoundMessage` | `source`, `account`, `folder`, `number`, `data`, `date` (aware or `None`), `sender`, `recipients`, `subject`, `size`, `unread`, `message_id=""`, `attachments=[]`, `from_line=None`, `body=""`, `has_content=False` |
| `IndexReport` | `path`, `indexed`, `unchanged`, `failed`, `messages` |
| `Exporter(directory, export_format="eml", *, flat=False, save_attachments=False, pdf_font=None, renderer="text", browser=None, remote_content=False, fallback_charset=None, dry_run=False)` | `add(found)` returns the file written, `close()`; `files`, `format`, `renderer`, `directory`. `EXPORT_FORMATS` and `RENDERERS` list the choices |
| `AttachmentStore(directory, *, csv_encoding="utf-8-sig", dry_run=False)` | `add_all(found, fallback_charset=None)` saves every attachment of a `FoundMessage` and returns the names saved as, `close()` writes `manifest.csv`; `files` (files saved), `duplicates` (attachments saved before) |
| `ImapSettings` | (frozen) `host`, `user`, `password=None`, `oauth2_token=None`, `oauth2_token_provider=None`, `port=None`, `security="ssl"`, `folder_prefix=""`, `timeout=60` |
| `MicrosoftLogin(client_id, *, tenant="common", cache=None, show=print)` | `token()` returns an access token for Microsoft IMAP, signing in with a device code or renewing it; raises `UploadError` |
| `MailboxProbe` | `source`, `folders` (`list[FolderStats]` in tree order), `has_stats`, `error`; `total()` |
| `FolderStats` | `path`, `items`, `messages`, `other`, `unread`, `size`, `oldest`, `newest`, `errors`; `add(other)` |
| `UploadReport` | `account`, `dry_run`, `uploaded`, `already`, `failed`, `bytes_uploaded`, `folders` (tree folder to server folder), `failures` (`(folder, reason)` pairs) |

**Mailboxes and addresses.**

| Name | Fields or methods |
|------|-------------------|
| `MailboxKind` | Enum: `PST` (`"pst"`), `OST` (`"ost"`), `MBOX` (`"mbox"`), `EML` (`"eml"`), `MAILDIR` (`"maildir"`) |
| `MailboxSource` | (frozen) `kind`, `path`, `member` (`None` outside archives), `size` (`None` if unknown), `account`, `folder=()`, `copy_of=None`, `named=False` (the account came from an account map or an address); properties `location`, `is_pst` and `is_directory` |
| `AccountMap(patterns=None)` | `patterns` (`dict[str, str]`), `from_file(path)` (class method), `account_for(location)` returns an account or `None` |
| `AddressGuess` | (frozen) `address` (lowercase), `basis` (`"sent"`, `"received"` or `"store"`), `aliases=()` (the owner's other addresses, most supported first) |
| `AddressTally(*, sample=3000, folder_sample=200)` | `add(account, data, *, folder=(), role=None, message=None)` returns whether the message counted, `add_store_name(account, name)`, `wants(account, folder=())`, `is_full(account)`, `count(account)`, `guesses()`, `addresses()`, `bases()` |

**PST and mbox files.**

| Name | Fields or methods |
|------|-------------------|
| `PstFile(path)` | Context manager; `path`, `codepage`, `display_name`, `named_properties`, `iter_entries(*, only_folders=None, skip_folders=None, per_folder=None, headers_only=False, start=0, stop=None)` (only, or all but, these well-known top-level folders, such as `{"Sent"}`; at most `per_folder` items per folder; with `headers_only`, no attachments or RTF body; only entries numbered after `start` up to `stop`), `count_entries(*, only_folders=None, skip_folders=None, per_folder=None)`, `close()`; raises `OSError` if the file cannot be opened |
| `PstEntry` | `folder`, `role` (`"Sent"`, `"Trash"`, `"Outbox"`, `"Drafts"` or `None`), `number` (from 1), `message`, `error` |
| `MapiMessage` | `properties`, `recipients` (list of `PropertyBag`), `attachments` (list of `MapiAttachment`), `rtf_body`; property `message_class` |
| `MapiAttachment` | `properties`, `data` (file bytes or `None`), `embedded` (an attached Outlook item as `MapiMessage`, or `None`) |
| `PropertyBag` | `values` (property id to raw value), `codepage`, `missing`; `from_record_sets(record_sets, *, codepage=1252)` (class method), `has(id)`, `text(id)`, `subject()`, `binary(id)`, `integer(id)`, `time(id)` (UTC), `node_id(id)`, `message_codepage(*, default=1252)` |
| `MboxMessage` | (frozen) `from_line` (bytes, no line ending), `data` (bytes as stored) |

**Constants.**

| Constant | Contents |
|----------|----------|
| `DEDUP_SCOPES` | `("folder", "account", "all")` |
| `ITEM_KINDS` | `("contacts", "calendar", "tasks", "notes", "other")` |
| `ITEMS_DIR_NAME` | `"_items"`, the directory of the tree that holds other Outlook items |
| `STATE_DIR_NAME` | `"_maildepot"`, the directory of the tree that holds its state and reports |
| `INDEX_FILE_NAME` | `"maildepot-index.sqlite"`, the default index of the `index` command |
| `CONFIG_FILE_NAME` | `"maildepot.toml"` |
| `COMMON_SECTION` | `"common"`, the table of the configuration file that every command reads |
| `COLLAPSE_ALL` | `"*"`, the value of `parse_collapse("all")`: collapse every folder |
| `EXPORT_FORMATS` | `("eml", "mbox", "txt", "md", "pdf")` |
| `IMAP_SPECIAL_USE` | `{"Sent": "\\Sent", "Drafts": "\\Drafts", "Trash": "\\Trash", "Junk": "\\Junk", "Archives": "\\Archive"}` |
| `DEFAULT_ADDRESS_SAMPLE`, `DEFAULT_FOLDER_SAMPLE` | `3000` and `200`, the message headers `guess_addresses` reads per PST file or account, and per folder |
| `SKIPPED_FOLDERS` | `{"Trash", "Junk", "Drafts", "Outbox"}`, the folders `guess_addresses` does not read |
| `BASIS_SENT`, `BASIS_RECEIVED`, `BASIS_STORE` | `"sent"`, `"received"` and `"store"`, the values of `AddressGuess.basis` |
| `WELL_KNOWN_FOLDER_NAMES` | Lowercase folder names in English, German, Turkish and Russian, mapped to `Inbox`, `Sent`, `Drafts`, `Trash`, `Junk`, `Outbox`, `Archives` and Gmail's views |
| `__version__` | The package version, such as `"1.0.0"` |

**Exceptions.** Every maildepot error is a `MaildepotError`. The others are standard:
`FileNotFoundError` for a missing source root and `OSError` for a PST that cannot be
opened.

| Exception | Raised when |
|-----------|-------------|
| `MaildepotError` | The base class of the errors below |
| `ConfigError` | A configuration file, account map, folder names file or option value is invalid; also a `ValueError` |
| `DestinationError` | A merge destination is not empty and holds no tree, or holds a tree made with other tree options; also a `FileExistsError` |
| `ExportError` | An export format is unknown or PDF export cannot run; also a `ValueError` |
| `SearchIndexError` | An index file is missing or is not a maildepot index |
| `UploadError` | The connection or login fails, or a server folder cannot be created |

```python
from maildepot import DestinationError
from maildepot import MaildepotError
from maildepot import find_sources
from maildepot import merge_mailboxes

try:
    merge_mailboxes(find_sources(["D:/Backups"]), "E:/Mail")
except DestinationError as exc:
    print(f"choose another destination: {exc}")
except MaildepotError as exc:
    print(f"maildepot: {exc}")
```

## Safety

- **Read-only sources.** PST, OST, mbox, `.eml`, maildir and archive files are opened
  for reading only. Nothing in a source is changed, moved or removed.
- **Dry runs.** `merge --dry-run` reads every message and reports what would be
  written and what is a duplicate, without changing the destination, even an existing
  tree. `find --dry-run` names the files an export would write, and `upload --dry-run`
  sends nothing.
- **Interrupt-safe merges.** The state is saved at checkpoints in one SQLite
  transaction, and a resumed run cuts every file back to its size at the last
  checkpoint. Reports, calendar files and notes are written to a temporary name and
  moved into place.
- **Existing trees only.** `merge` writes only into a missing or empty directory, or
  into a tree that an earlier merge wrote with the same tree options. It never mixes
  into other files.
- **Bounded archives.** Archive members are read within crawler's extraction limits. A
  PST inside an archive needs random access, so it is copied to a temporary file on the
  destination drive, after a free-space check, and removed right after it is read.
- **Nothing dropped silently.** Every duplicate left out is in `duplicates.csv`, and
  every message with lost or incomplete content is in `issues.csv`. A message that
  cannot be read or converted is reported and skipped, and the rest of its file is
  still merged. `verify --deep` proves that every email of every source is in the tree.
- **Uploads once.** Each message is recorded as soon as the server accepts it, so a
  repeated upload never sends a message twice to the same folder.

## Progress and speed

The commands show progress meters on standard error when it is a terminal, and
`--no-progress` turns them off:

| Meter | Counts | Command |
|-------|--------|---------|
| `Searching` | Files looked at | `scan`, `merge`, `find`, `index` |
| `Comparing files` | Megabytes read to find identical files | `scan`, `merge`, `find`, `index` |
| `Guessing addresses` | Message headers read | `scan --guess-addresses`, `merge` |
| `Merging` | Megabytes of the sources done, of the total, with a percentage | `merge` |
| `Checking` | Messages read | `verify` |
| `Reading`, `Indexing` | Messages read | `find`, `index` |
| `Uploading` | mbox files done | `upload` |

A meter appears only after its step has run for half a second.

**Time.** Measured on a 4-core Linux machine with one process:

| Source | Speed |
|--------|-------|
| mbox, `.eml`, maildir | About 65 MB/s, with duplicates removed and written out |
| PST and OST, rebuilding the emails | About 13 MB/s for text mail, 60 MB/s for mail with large attachments, plus libpff's own reading |

- 100 GB of mbox files take about half an hour, and 100 GB of PST files one to three
  hours, depending on the mail and the disks.
- `--workers 4` reads PST and OST files with four processes, which helps on a machine
  with several cores and a fast disk.
- A slow disk (a USB 2 drive reads about 30 MB/s) sets the pace instead.

Measure your own speed with a dry run of one large file, then use more processes:

```bash
maildepot merge "D:/Backups/Outlook 2005.pst" --to E:/Test --dry-run
maildepot merge D:/Backups --to E:/Mail --workers 4
```

**Memory.** One message is held at a time per process, plus the digests of the
messages since the last checkpoint. The digests of the whole tree live in the state
file on disk.

**Disk.** The output is about the size of the unique mail. Mail from PST files grows
by about a third, because attachments are stored in base64 in mbox. A search index
holds the text of every email, not its attachments.

## Limitations

- **Attached Outlook items.** libpff gives no direct access to an Outlook item attached
  to another item, so maildepot decodes the item's properties itself. Values that
  Outlook stores outside the item's own block, usually long bodies, the item's own
  attachments and its internet headers, cannot be reached. The item is still attached
  with everything that could be read, and the message is listed in `issues.csv`.
- **Linked attachments.** Attachments that are only links to files are not stored in the
  PST; they are listed in `issues.csv` with their path.
- **Exchange addresses.** Sent mail from an Exchange account may name recipients only by
  their Exchange address. Such recipients keep their display name without an address.
- **Address guessing.** `scan --guess-addresses` does not unpack PST and OST files
  inside archives, so it lists them under their path names; `merge` unpacks and names
  them. A PST with no sent mail and only mailing-list mail without envelope headers
  may get no address and keeps its path name; name it with an account map.
- **Calendars.** Recurring appointments are converted with their pattern, removed and
  changed occurrences. Attachments of appointments and the attendees' responses are not
  kept. Time zones come from the appointment's own time zone record.
- **Zip compression.** Zip members packed with PPMd or other methods Python cannot
  unpack are skipped with a warning that names the archive; unpack it with 7-Zip and
  scan the directory instead. Deflate64 needs crawler's `deflate64` extra.
- **Damaged PST files.** A PST that libpff cannot open is reported with the reason and
  skipped; the other sources are still merged. When its index points past the end of
  the file, the file is cut off, usually by an incomplete copy or download: copy it
  again from its source. Otherwise repair a copy with Outlook's Inbox Repair Tool
  (`scanpst.exe`), which comes with classic Outlook and the Microsoft 365 desktop apps
  but not with the new Outlook. As a last resort, `readpst` from libpst (on Linux or
  WSL: `readpst -r -o OUT file.pst`) is more forgiving and writes mbox files that
  maildepot reads.
- **Formats.** `.msg` files are not read, and there is no export to PST. `.7z` and
  `.rar` archives and archives inside archives are not opened.

## Layout

The implementation modules are private; the public API is re-exported from
`maildepot/__init__.py`.

| Module | Responsibility |
|--------|----------------|
| `_sources.py` | Mailbox detection, the directory and archive search, accounts, `AccountMap` |
| `_folders.py` | Well-known folder names, Gmail labels and the Thunderbird file layout |
| `_pst.py` | Reading PST and OST folders and items with libpff |
| `_properties.py`, `_named.py` | MAPI property ids and values, named properties |
| `_mime.py`, `_text.py` | Building an email from MAPI properties; decoding text and attachments |
| `_calendar.py`, `_contacts.py`, `_items.py` | Appointments and tasks as iCalendar, contacts as vCard, writing other items |
| `_mbox.py` | Reading mbox files and mboxrd quoting |
| `_source_item.py`, `_reading.py`, `_parallel.py` | Reading the items of any source, PST files in several processes |
| `_addresses.py` | Guessing account addresses, aliases and account maps |
| `_dedup.py` | Fingerprints and a fast MIME parser for them |
| `_state.py`, `_merge.py`, `_report.py` | The state database, the merge and its reports |
| `_verify.py` | Checking a tree |
| `_find.py`, `_index.py`, `_export.py`, `_render.py` | Search, the search index, export, and HTML pages printed as PDF or PNG |
| `_probe.py` | The folders of a mailbox and their stats, for `scan --tree` |
| `_upload.py`, `_oauth.py` | IMAP upload, Microsoft sign-in |
| `_config.py`, `_exceptions.py`, `_progress.py` | The configuration file, the exceptions, progress in megabytes |
| `_cli.py`, `_cli_common.py`, `_cli_mail.py`, `_cli_search.py`, `__main__.py` | `maildepot` and `python -m maildepot` |

## Development

Clone the repository and install it in editable mode with the test and lint tools:

```bash
git clone https://github.com/dotzetazeta/maildepot.git
cd maildepot
pip install -e ".[dev,pdf,xhtml2pdf,browser]"
black src tests
isort src tests
ruff check src tests
mypy src
pytest
MAILDEPOT_TEST_PST_DIR=D:/Samples pytest  # also runs the tests on real PST files
MAILDEPOT_TEST_BROWSER=msedge pytest      # also the browser renderer, with Edge
```

Publishing a GitHub release (tag `vX.Y.Z`) builds the package and uploads it to PyPI
through [`publish.yml`](https://github.com/dotzetazeta/maildepot/blob/master/.github/workflows/publish.yml), with PyPI trusted publishing.

## License

MIT; see [LICENSE](https://github.com/dotzetazeta/maildepot/blob/master/LICENSE).
