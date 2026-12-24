# Examples

One case from beginning to end, three ways: [on the command line](#on-the-command-line),
[with a configuration file](#with-maildepottoml) and [in Python](#in-python).
[`maildepot.toml`](maildepot.toml) in this folder lists every option of every command.

## The case

Ali has years of mail scattered over one disk:

```text
D:/Backups/
├── old-laptop/outlook.pst           Outlook 2007, work mail
├── old-laptop/archive 2012.pst      the same account, archived
├── thunderbird-profile/Mail/...     Thunderbird, a personal Gmail account
└── takeout-2023.zip                 a Gmail Takeout export
```

Ali wants one tidy tree in `E:/Mail`, without duplicates, wants to know that the backups can go, needs
the bank statements as PDF files, and wants the work account in iCloud Mail.

| Step | Command | What it does |
|---|---|---|
| 1 | `scan` | lists the mailboxes and whose they are |
| 2 | `merge` | writes one tree, one folder per account |
| 3 | `verify`, `missing` | check that nothing got lost |
| 4 | `find` | finds the statements and exports them |
| 5 | `upload` | copies an account to a server |

Nothing changes the backups in `D:/Backups`.

## On the command line

```powershell
# 1. What is there, and whose is it? Correct the names in accounts.json if you like.
maildepot scan D:/Backups --tree
maildepot scan D:/Backups --write-account-map accounts.json

# 2. Count first, then write.
maildepot merge D:/Backups --to E:/Mail --account-map accounts.json --include contacts,calendar --dry-run
maildepot merge D:/Backups --to E:/Mail --account-map accounts.json --include contacts,calendar

# 3. Is everything there?
maildepot verify E:/Mail --deep
maildepot missing D:/Backups --from E:/Mail

# 4. Find the statements and export them.
maildepot index E:/Mail --index mail.sqlite
maildepot find --index mail.sqlite --from bank --after 2019
maildepot find --index mail.sqlite --from bank --after 2019 --export E:/Statements --format pdf --renderer browser
maildepot find --index mail.sqlite --from bank --attachments-to E:/Files --save-names "*.pdf" --subfolder "{year}"

# 5. See where the folders go, then upload.
maildepot upload E:/Mail --account ali@acme.com --imap imap.mail.me.com --user ali@icloud.com --dry-run
maildepot upload E:/Mail --account ali@acme.com --imap imap.mail.me.com --user ali@icloud.com
```

## With maildepot.toml

Put this file into a work folder and run `maildepot` there. The commands then hold only what changes.

```toml
[common]
account-map = "accounts.json"

[scan]
sources = ["D:/Backups"]

[merge]
sources = ["D:/Backups"]
to = "E:/Mail"
include = "contacts,calendar"

[verify]
tree = "E:/Mail"

[missing]
sources = ["D:/Backups"]
from = "E:/Mail"

[index]
sources = ["E:/Mail"]
index = "mail.sqlite"

[find]
index = "mail.sqlite"
format = "pdf"
renderer = "browser"

[upload]
tree = "E:/Mail"
account = "ali@acme.com"
imap = "imap.mail.me.com"
user = "ali@icloud.com"
```

| Step | Command |
|---|---|
| 1 | `maildepot scan --write-account-map accounts.json` |
| 2 | `maildepot merge --dry-run`, then `maildepot merge` |
| 3 | `maildepot verify --deep`, `maildepot missing` |
| 4 | `maildepot index`, then `maildepot find --from bank --after 2019 --export E:/Statements` |
| 5 | `maildepot upload --dry-run`, then `maildepot upload` |

- What you type wins over the file: `maildepot find --format html --export E:/Pages` writes HTML this once.
- A misspelled option in the file is an error that lists the valid names.

## In Python

```python
from getpass import getpass

from maildepot import IncompleteError
from maildepot import MailData
from maildepot import MailHome
from maildepot import MailLite
from maildepot import export
from maildepot import save_attachments

BACKUPS = "D:/Backups"
TREE = "E:/Mail"

# 1. What is there?
backups = MailData(BACKUPS, progress=True)
for mailbox in backups:
    print(mailbox.account, mailbox.folder, mailbox)

# 2. Merge it. A damaged file does not stop the others.
try:
    report = backups.merge(TREE, include=["contacts", "calendar"])
except IncompleteError as error:
    print(error)
    report = error.done
print(report.written, "emails,", report.duplicates, "duplicates left out")

# 3. Is everything there?
tree = MailHome(TREE, progress=True)
for problem in tree.verify(deep=True).problems:
    print(problem.kind, problem.path, problem.detail)

# 4. Find the statements and export them.
index = MailLite("mail.sqlite")
index.update(tree)
export(index.find(sender="bank", after="2019"), "E:/Statements", "pdf", renderer="browser")
save_attachments(index.find(sender="bank"), "E:/Files", names="*.pdf", subfolder="{year}")

# 5. Upload the work account.
password = getpass("App-specific password: ")
sent = tree.upload("imap.mail.me.com", "ali@icloud.com", password, account="ali@acme.com")
print(sent.uploaded, "sent,", sent.already, "sent before,", sent.failed, "refused")
```

`renderer="browser"` needs `pip install "maildepot[browser]"`. Without `renderer`, a PDF file has the plain
text of the email and needs `maildepot[pdf]`.
