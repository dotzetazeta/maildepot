# Examples

One real-world case, worked through the five steps of `maildepot`, three ways:

- [On the command line](#on-the-command-line), every option typed out.
- [With `maildepot.toml`](#with-maildepottoml), the same commands with the paths and
  options kept in a file.
- [In Python](#in-python), the same work with the library.

[`maildepot.toml`](maildepot.toml) in this folder lists every option of every command
with its default value and what it does.

## The case

Ali has years of mail scattered over one disk:

```text
D:/Backups/
├── old-laptop/outlook.pst           Outlook 2007, work mail
├── old-laptop/archive 2012.pst      the same account, archived
├── thunderbird-profile/Mail/...     Thunderbird, a personal Gmail account
└── takeout-2023.zip                 a Gmail Takeout export
```

Ali wants one clean mail tree in `E:/Mail`, one account per address, without
duplicates. Then Ali wants to find the bank statements, save them as PDF, and copy
the work account to iCloud Mail.

## The five steps

| Step | Command | What it does |
|------|---------|--------------|
| 1 | `scan` | Lists the mailboxes found and the account each belongs to |
| 2 | `merge` | Converts, deduplicates and writes one mbox tree per account; try `--dry-run` first |
| 3 | `verify` | Checks the tree against what the merge wrote |
| 4 | `find` | Searches any mailbox or the tree, and exports what it finds |
| 5 | `upload` | Copies an account of the tree to an IMAP server |

Nothing changes the backups in `D:/Backups`: every command only reads them.

## On the command line

Each command names its paths and options itself.

```bash
# 1. scan: what is there, its folders, and whose it is
maildepot scan D:/Backups --tree
maildepot scan D:/Backups --guess-addresses
maildepot scan D:/Backups --write-account-map E:/MailWork/accounts.json  # to correct

# 2. merge: count first, then write
maildepot merge D:/Backups --to E:/Mail --account-map E:/MailWork/accounts.json \
    --include contacts,calendar --collapse Inbox --dry-run
maildepot merge D:/Backups --to E:/Mail --account-map E:/MailWork/accounts.json \
    --include contacts,calendar --collapse Inbox

# 3. verify: the tree, then the tree against every backup
maildepot verify E:/Mail
maildepot verify E:/Mail --deep

# 4. find: build an index once, then search and export
maildepot index E:/Mail --index E:/MailWork/mail.sqlite
maildepot find --index E:/MailWork/mail.sqlite --from bank --after 2019
maildepot find --index E:/MailWork/mail.sqlite --from bank --after 2019 \
    --export E:/Found --format pdf --renderer browser --with-attachments

# 5. upload: a dry run, then the upload
maildepot upload E:/Mail --account ali@acme.com --imap imap.mail.me.com \
    --user ali@icloud.com --password-env ICLOUD_PASSWORD --dry-run
maildepot upload E:/Mail --account ali@acme.com --imap imap.mail.me.com \
    --user ali@icloud.com --password-env ICLOUD_PASSWORD
```

In PowerShell, end a continued line with `` ` `` instead of `\`, and set the password
in the same window first: `$env:ICLOUD_PASSWORD = "xxxx-xxxx-xxxx-xxxx"`.

## With `maildepot.toml`

Put this file in a work folder, such as `E:/MailWork`, and run `maildepot` from there.
It is read by itself; `--config FILE` names another one.

```toml
[common]
account-map = "accounts.json"

[scan]
sources = ["D:/Backups"]

[merge]
sources = ["D:/Backups"]
to = "E:/Mail"
include = "contacts,calendar"
collapse = "Inbox"

[verify]
tree = "E:/Mail"

[index]
sources = ["E:/Mail"]
index = "mail.sqlite"

[find]
index = "mail.sqlite"
format = "pdf"
renderer = "browser"
with-attachments = true

[upload]
tree = "E:/Mail"
account = "ali@acme.com"
imap = "imap.mail.me.com"
user = "ali@icloud.com"
password-env = "ICLOUD_PASSWORD"
```

The commands then hold only what changes from run to run. Each line shows the
command without the file, then with it:

| Step | Without `maildepot.toml` | With `maildepot.toml` |
|------|--------------------------|-----------------------|
| 1 | `maildepot scan D:/Backups --tree` | `maildepot scan --tree` |
| 1 | `maildepot scan D:/Backups --guess-addresses` | `maildepot scan --guess-addresses` |
| 1 | `maildepot scan D:/Backups --write-account-map E:/MailWork/accounts.json` | `maildepot scan --write-account-map accounts.json` |
| 2 | `maildepot merge D:/Backups --to E:/Mail --account-map E:/MailWork/accounts.json --include contacts,calendar --collapse Inbox --dry-run` | `maildepot merge --dry-run` |
| 2 | `maildepot merge D:/Backups --to E:/Mail --account-map E:/MailWork/accounts.json --include contacts,calendar --collapse Inbox` | `maildepot merge` |
| 3 | `maildepot verify E:/Mail --deep` | `maildepot verify --deep` |
| 4 | `maildepot index E:/Mail --index E:/MailWork/mail.sqlite` | `maildepot index` |
| 4 | `maildepot find --index E:/MailWork/mail.sqlite --from bank --after 2019` | `maildepot find --from bank --after 2019` |
| 4 | `maildepot find --index E:/MailWork/mail.sqlite --from bank --after 2019 --export E:/Found --format pdf --renderer browser --with-attachments` | `maildepot find --from bank --after 2019 --export E:/Found` |
| 5 | `maildepot upload E:/Mail --account ali@acme.com --imap imap.mail.me.com --user ali@icloud.com --password-env ICLOUD_PASSWORD --dry-run` | `maildepot upload --dry-run` |
| 5 | `maildepot upload E:/Mail --account ali@acme.com --imap imap.mail.me.com --user ali@icloud.com --password-env ICLOUD_PASSWORD` | `maildepot upload` |

Good to know:

- An option typed on the command line wins over the file:
  `maildepot find --format html --export E:/Found` exports HTML this once.
- A typed list replaces the file's list: `maildepot scan E:/Old --tree` scans
  `E:/Old` only, not `D:/Backups`.
- A typed `SOURCE` replaces the file's `index` for `find`, and a typed `--index`
  replaces its `sources`.
- An option the command does not have stops the run with a list of the valid names,
  so a typo cannot go unnoticed.

## In Python

The same five steps with the library. Each call takes the options the command line
does, as keyword arguments.

```python
import datetime
import os
from pathlib import Path

from maildepot import AccountMap
from maildepot import Exporter
from maildepot import ImapSettings
from maildepot import MergeOptions
from maildepot import MessageFilter
from maildepot import build_index
from maildepot import find_sources
from maildepot import guess_addresses
from maildepot import load_messages
from maildepot import mark_copies
from maildepot import merge_mailboxes
from maildepot import name_accounts_by_address
from maildepot import probe_sources
from maildepot import search_index
from maildepot import upload_tree
from maildepot import verify_tree
from maildepot import write_account_map

work = Path("E:/MailWork")

# 1. scan
sources = mark_copies(find_sources(["D:/Backups"]))
for probe in probe_sources(sources):  # scan --tree
    for folder in probe.folders:
        print(probe.source.location, "/".join(folder.path), folder.items)
guesses = guess_addresses(sources)  # scan --guess-addresses
for location, guess in guesses.items():
    print(location, guess.address, guess.basis)
write_account_map(work / "accounts.json", name_accounts_by_address(sources, guesses))

# 2. merge, with the corrected account map
account_map = AccountMap.from_file(work / "accounts.json")
sources = mark_copies(find_sources(["D:/Backups"], account_map=account_map))
options = MergeOptions(
    include=frozenset({"contacts", "calendar"}),
    collapse=frozenset({"inbox"}),
)
report = merge_mailboxes(sources, "E:/Mail", options, dry_run=True)
print(report.written, "emails would be written,", report.duplicates, "duplicates")
report = merge_mailboxes(sources, "E:/Mail", options)

# 3. verify
check = verify_tree("E:/Mail", deep=True)
print("tree is fine" if check.is_ok else check.problems)

# 4. find: index once, then search and export
index = work / "mail.sqlite"
build_index(index, find_sources(["E:/Mail"]))
since_2019 = datetime.datetime(2019, 1, 1, tzinfo=datetime.timezone.utc)
wanted = MessageFilter(senders=("bank",), after=since_2019)
listed = list(search_index(index, wanted))
exporter = Exporter("E:/Found", "pdf", renderer="browser", save_attachments=True)
for found in load_messages(listed):
    exporter.add(found)
exporter.close()
print(len(exporter.files), "files written")

# 5. upload
settings = ImapSettings(
    host="imap.mail.me.com",
    user="ali@icloud.com",
    password=os.environ["ICLOUD_PASSWORD"],
)
result = upload_tree("E:/Mail", settings, account="ali@acme.com", dry_run=True)
print(result.folders)  # {'Inbox': 'INBOX', 'Sent': 'Sent Messages', ...}
result = upload_tree("E:/Mail", settings, account="ali@acme.com")
print(result.uploaded, "sent,", result.already, "sent before,", result.failed, "refused")
```

Install the extras the example uses: `pip install "maildepot[browser]"` for the
browser renderer. With `renderer="text"` (the default) it is `maildepot[pdf]`.
