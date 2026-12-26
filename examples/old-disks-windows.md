# Years of old disks

**Windows, Outlook, Thunderbird.** Emma Clark copied every old computer to one external disk before throwing
it away. Now `D:` has 40,000 directories, and somewhere in them are twenty years of email:

```text
D:/
├── Old PCs/2009 laptop/Documents/Outlook 2009.pst
├── Old PCs/2015 desktop/AppData/Roaming/Thunderbird/Profiles/ab12.default/Mail/...
├── Projects/2017/bridge/saved emails/          emails saved one by one, as .eml files
├── USB copy/mail-2016.zip                      a Thunderbird Inbox and a PST file
├── USB copy/misc/backup.pst                    the PST file of 2009 once more
├── USB copy/misc/broken.pst                    a copy that was interrupted
└── USB copy/misc/old.7z                        nobody remembers what is in it
```

Emma doesn't know this list yet. Emma wants all email in one place, wants it in Thunderbird and in Gmail, and
wants to empty the disk without regret.

- [Find the mail files](#1-find-the-mail-files) · [check whose they are](#2-check-whose-they-are) ·
  [merge](#3-merge) · [prove that nothing is missing](#4-prove-that-nothing-is-missing) ·
  [use the mail](#5-use-the-mail) · [keep it up to date](#6-keep-it-up-to-date)
- The same [with a configuration file](#with-a-configuration-file) and [in Python](#in-python)

## 1. Find the mail files

The extras are for `.7z` files and PDF export. The disk has far more than mail on it, so the list goes into
one file, and everything that cannot be read into another:

```powershell
pip install "maildepot[all]"
maildepot scan D:/ --tree > mail-files.txt 2> problems.txt
```

`mail-files.txt` starts with one line for each mail file:

```text
pst         2.1 GB  Outlook  -  D:/Old PCs/2009 laptop/Documents/Outlook 2009.pst
mbox      310.5 MB  pop.example.com  Inbox  D:/Old PCs/2015 desktop/.../Mail/pop.example.com/Inbox
eml         1.2 MB  bridge  saved emails  D:/Projects/2017/bridge/saved emails
mbox      180.0 MB  mail-2016  Inbox  D:/USB copy/mail-2016.zip!/Inbox
pst       900.3 MB  outlook  -  D:/USB copy/mail-2016.zip!/outlook.pst
pst         2.1 GB  backup  -  D:/USB copy/misc/backup.pst  (copy of D:/Old PCs/2009 laptop/Documents/Outlook 2009.pst)
pst       120.0 MB  broken  -  D:/USB copy/misc/broken.pst
mbox       45.2 MB  old  Inbox  D:/USB copy/misc/old.7z!/Inbox
```

Below it, `--tree` lists the email folders in each file. `problems.txt` has one line:

```text
[WARN] D:/USB copy/misc/broken.pst: the file is cut off: its last 2,002,976 bytes are missing, and mail may be missing with them; copy it again from its source if you can
```

**What to do:** look for a better copy of `broken.pst`. Without one, go on. A merge takes what is left in
the file. If it does not open at all, try `scanpst.exe`, see
[Damaged Outlook files](../docs/installation.md#damaged-outlook-files).

## 2. Check whose they are

A merge sorts by email address. The addresses are guessed from the emails, and guesses can be wrong, so look
at them first:

```powershell
maildepot scan D:/ --write-account-map accounts.json
```

Open `accounts.json` in an editor. `backup.pst` and `Outlook 2009.pst` should have the same address. If a
file has the wrong one, or an old address that should join the new one, change it there.

## 3. Merge

Count first. A dry run reads everything and writes nothing, so it takes a while on a large disk.

```powershell
maildepot merge D:/ --to E:/MailHome --account-map accounts.json --include contacts,calendar --dry-run
maildepot merge D:/ --to E:/MailHome --account-map accounts.json --include contacts,calendar --workers 4
```

- **Another disk for the result.** `D:` is to be emptied, so the mail home is on `E:`.
- **`--include`**, because Emma's old address book is in the PST files too. A later merge can still add it,
  but only while the disk is there.
- **`--workers 4`** reads the large PST files with four processes.
- **The computer went to sleep at 60%?** Run the same command again. It goes on.

Then open `E:/MailHome/_maildepot/report.html`. It shows accounts, years, senders and what was left out.

## 4. Prove that nothing is missing

Before the disk is emptied, two questions. Is the mail home complete? And is there anything on the disk that
never made it?

```powershell
maildepot verify E:/MailHome --deep
maildepot missing D:/ --from E:/MailHome --workers 4
```

Both say that all is there. But neither can know what was in the lost part of `broken.pst`. Delete it only
when you know that you don't need it.

Emma also keeps the original Outlook files, just in case, and nothing else of the disk:

```powershell
maildepot scan D:/ --kind pst --kind ost --copy-to E:/OutlookFiles --dry-run
maildepot scan D:/ --kind pst --kind ost --copy-to E:/OutlookFiles
```

There are two files called `Outlook 2009.pst` on many a disk. They can't overwrite each other: every file
keeps its directories below `E:/OutlookFiles`, and `backup.pst` stays out, because it is a copy.
`mail-files.csv` says where each one came from.

`missing` compares emails. Look into `_items` of the mail home to see that the contacts and calendars are
there.

## 5. Use the mail

**Find something.** An index makes it fast:

```powershell
maildepot index E:/MailHome --index E:/mail-index.sqlite
maildepot find --index E:/mail-index.sqlite --person grace --text bridge
maildepot find --index E:/mail-index.sqlite --from bank --export E:/Statements --format pdf --renderer browser
maildepot find --index E:/mail-index.sqlite --person grace --text bridge --export E:/bridge.pdf
```

**In Thunderbird:** copy the accounts with the
[script for Thunderbird](../docs/mail.md#open-the-result-in-a-mail-program). Copying the directories by hand
shows empty email folders.

`E:/Statements` gets one PDF per email, and `E:/bridge.pdf` is one PDF with the whole conversation.

**In Gmail:** upload the account, first as a dry run. `--folder-prefix` keeps the old email folders together.

```powershell
maildepot upload E:/MailHome --account emma@example.com --imap imap.gmail.com --user you@gmail.com --folder-prefix "Old mail" --dry-run
maildepot upload E:/MailHome --account emma@example.com --imap imap.gmail.com --user you@gmail.com --folder-prefix "Old mail"
```

Keep `E:/MailHome` afterwards. It remembers what was uploaded, so a second run sends only what is new.

## 6. Keep it up to date

New emails go on arriving in Gmail, and the account is nearly full. Emma gets an
[app password](../docs/online.md#get-an-app-password) and adds the account to the mail home:

```powershell
maildepot update E:/MailHome --remove-source D:/
maildepot update E:/MailHome --add-login emma@gmail.com --account emma@example.com
```

`D:` is empty now, so `update` need not look there. The first download takes three evenings, because Gmail allows only
so much per day. After that, the Windows Task Scheduler
[runs it every Sunday](../docs/online.md#run-it-by-itself).

Then Emma looks at the large old emails that are safe at home, and frees the space:

```powershell
maildepot free-space E:/MailHome --before 2022 --min-size 5M --write-list large.csv
maildepot free-space E:/MailHome --delete-list large.csv --second-copy F:/MailHome
```

In Excel, Emma changed `delete` to `keep` for the photos of a wedding, so these stay in Gmail. `F:` is a second disk with
a copy of the mail home. The emails are in Gmail's trash for 30 days, in case something was wrong.

## With a configuration file

Put this into `maildepot.toml` in a work directory, and run `maildepot` there:

```toml
[common]
account-map = "accounts.json"

[scan]
sources = ["D:/"]

[merge]
sources = ["D:/"]
to = "E:/MailHome"
include = "contacts,calendar"
workers = 4

[verify]
tree = "E:/MailHome"

[missing]
sources = ["D:/"]
from = "E:/MailHome"

[index]
sources = ["E:/MailHome"]
index = "E:/mail-index.sqlite"

[find]
index = "E:/mail-index.sqlite"
format = "pdf"
renderer = "browser"

[upload]
tree = "E:/MailHome"
account = "emma@example.com"
imap = "imap.gmail.com"
user = "you@gmail.com"
folder-prefix = "Old mail"
```

| Step | Command |
|---|---|
| 1 | `maildepot scan --tree` |
| 2 | `maildepot scan --write-account-map accounts.json` |
| 3 | `maildepot merge --dry-run`, then `maildepot merge` |
| 4 | `maildepot verify --deep`, then `maildepot missing` |
| 5 | `maildepot index`, `maildepot find --from bank --export E:/Statements`, `maildepot upload --dry-run` |

What you type wins over the file: `maildepot find --format html --export E:/Pages` writes HTML this once.

## In Python

```python
from getpass import getpass

from maildepot import IncompleteError
from maildepot import MailData
from maildepot import MailHome
from maildepot import MailLite
from maildepot import export


def main() -> None:
    # 1. Which mail files are there?
    data = MailData("D:/", accounts="accounts.json", workers=4, progress=True)
    for mail_file in data:
        print(mail_file.kind, mail_file.account, mail_file.path, mail_file.warning or "")
    print("Unpack these yourself:", data.not_opened)
    MailData("D:/", kinds=["pst", "ost"]).copy_to("E:/OutlookFiles")

    # 2. Merge them. A damaged file does not stop the others.
    try:
        report = data.merge("E:/MailHome", include=["contacts", "calendar"])
    except IncompleteError as error:
        print(error)
        report = error.done
    print(report.written, "emails,", report.duplicates, "duplicates left out")

    # 3. Is every email there?
    home = MailHome("E:/MailHome", progress=True)
    for problem in home.verify(deep=True).problems:
        print(problem.kind, problem.path, problem.detail)

    # 4. Find the statements and export them.
    index = MailLite("E:/mail-index.sqlite")
    index.update(home)
    export(index.find(sender="bank"), "E:/Statements", "pdf", renderer="browser")

    # 5. Upload the account.
    password = getpass("App password: ")
    sent = home.upload(
        "imap.gmail.com",
        "you@gmail.com",
        password,
        account="emma@example.com",
        folder_prefix="Old mail",
    )
    print(sent.uploaded, "sent,", sent.already, "sent before,", sent.failed, "refused")


if __name__ == "__main__":  # needed for workers on Windows and macOS
    main()
```

`accounts.json` comes from step 2 above.
