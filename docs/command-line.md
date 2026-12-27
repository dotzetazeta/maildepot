# Command line

| [Overview](../README.md) | [Library](library.md) | **Command line** | [Mail](mail.md) | [Online](online.md) | [Upload](upload.md) | [Installation](installation.md) | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|---|

- **Start:** [first steps](#first-steps) · [options for every command](#options-for-every-command) ·
  [exit status](#exit-status) · [a configuration file](#a-configuration-file)
- **Mail files:** [scan](#scan) · [merge](#merge) · [update](#update) · [verify](#verify) · [missing](#missing) ·
  [copy or move them](#copy-or-move-the-mail-files)
- **Emails:** [find](#find) · [filters](#filters) · [export](#export) · [index](#index) ·
  [summary](#summary)
- **Online:** [update](#update) · [free-space](#free-space) · [upload](#upload)

## First steps

Two commands sound alike, and they are not. `scan` looks for **mail files** on a disk: PST files, mbox files,
maildirs. `find` looks for **emails** inside them.

```bash
maildepot scan backups
maildepot merge backups --to mail-home --dry-run
maildepot merge backups --to mail-home
maildepot verify mail-home --deep
maildepot find mail-home --person grace --after 2019
```

- **`SOURCE`** in the help is where to look: a disk, a directory or one mail file. You can give several.
- **`MAIL_HOME`** and **`DEST`** are the mail home, the directory that `merge` writes.
- **Patterns** such as `"*.pdf"` need quotes, or your shell replaces them.
- **Stop** any command with Ctrl+C. Run `merge`, `update`, `index` or `upload` again, and it goes on.
- **Help:** `maildepot -h` lists the commands, and `maildepot find -h` the options and examples of one.

Your old mail files are only read. The one exception is `scan --move-to`, which moves them.

## Options for every command

| Option | Does |
|---|---|
| `--config FILE` | reads options from this file; without it, from `maildepot.toml` in the current directory |
| `--no-progress` | shows no progress meter |
| `--fallback-charset NAME` | the charset of old text that names none, such as `cp1252` for Western Europe |
| `-v`, `--verbose` | logs more |

These are for the commands that take a `SOURCE`:

| Option | Does |
|---|---|
| `--kind KIND` | takes only mail files of this kind: `pst`, `ost`, `mbox`, `eml`, `emlx`, `msg` or `maildir`; repeat for more |
| `--exclude PATTERN` | leaves out files and directories with such a name, as `"*.bak"`, or such a path, as `"D:/Windows"`; repeat for more |
| `--no-archives` | does not look into `.zip`, `.tar.gz`, `.gz` and `.7z` files |
| `--account-map FILE` | names accounts by this file; see [Accounts](mail.md#accounts) |
| `--folder-names FILE` | more names for well-known email folders; see [Email folders](mail.md#email-folders) |
| `--workers N` | reads large PST and OST files with N processes; not for `scan` |

## Exit status

A script needs to know whether it may go on. The exit status tells:

| Status | Means |
|---|---|
| 0 | everything worked |
| 1 | something could not be read, a check found a problem, or emails are missing |
| 2 | the command line or the configuration file is wrong |
| 130 | stopped with Ctrl+C |

- With status 1, the rest is still done. What failed is listed with the reason.
- Lists go to standard output, and messages to standard error. So `maildepot find mail-home --csv > found.csv`
  writes only the rows.

## Temporary files

An Outlook file in an archive is unpacked before it can be read. `merge` does so in the mail home. The other commands and
`merge --dry-run` use the temporary directory of the system, which needs the space.

- They are deleted at the end of the run, also after an error or Ctrl+C.
- When a run is killed, for example by closing its window, the next run of maildepot deletes them.

## A configuration file

Tired of typing the same paths? Put them into `maildepot.toml` in the directory where you work. Each command
has a table with the long names of its options, and `[common]` is for options that mean the same for all:

```toml
[common]
account-map = "accounts.json"

[merge]
sources = ["backups", "phone"]
to = "mail-home"
include = "contacts,calendar"

[verify]
tree = "mail-home"

[find]
sources = ["mail-home"]
```

Then `maildepot merge --dry-run` is enough.

- The table of a command wins over `[common]`: `json = false` in `[find]` takes back `json = true` in `[common]`. A
  list replaces the list there; it is not added to it.
- These keys mean different things in different commands, so they are an error in `[common]`: `to`, `from`, `tree`,
  `account`, `folder`, `limit`, `min-size`, `max-size`, `imap`, `port`, `security` and `password-env`. For example,
  `max-size` is the size of a file for `merge`, and of an email for `find`.
- The file is only for the command line. [In Python](library.md#your-own-configuration-file), you pass what you need.
- Paths can start with `~`, your home directory. Relative ones start in the directory where you work.
- What you type wins over the file. A list you type replaces the list there.
- A misspelled option is an error, so it cannot go unnoticed.
- [examples/maildepot.toml](../examples/maildepot.toml) has every option with its default.

## scan

**Finds the mail files on a disk.** Start here when you don't know what you have, or where. `scan` goes
through every directory, however deep, and tells for each mail file what it is, how large it is and where it
is.

```bash
maildepot scan backups
maildepot scan backups phone --tree
maildepot scan backups --guess-addresses
maildepot scan backups --stats --json
maildepot scan backups --write-account-map accounts.json
```

This is what you see:

```text
pst         1.4 GB  Outlook  -  D:/Old PCs/laptop/Outlook 2009.pst
mbox      310.5 MB  pop.example.com  Inbox  D:/Old PCs/desktop/Thunderbird/Mail/pop.example.com/Inbox
mbox       88.0 MB  mail-2016  Inbox  D:/USB/mail-2016.zip!/Inbox
pst         1.4 GB  backup  -  D:/USB/backup.pst  (copy of D:/Old PCs/laptop/Outlook 2009.pst)
4 mail files found, 1 of them copies
```

- The columns are the kind, the size, the account, the email folder and the path. An Outlook file has `-` for
  the email folder, because it holds many.
- The account is only taken from the path here. `--guess-addresses` reads the emails and shows the addresses
  that `merge` will use.
- `!/` means inside an archive, and `copy of` that the same file was found before. `merge` reads it once.
- **A whole disk** has directories that cannot be read. Their messages go to standard error, so
  `maildepot scan D:/ > mail-files.txt 2> problems.txt` keeps them apart. `--exclude D:/Windows` saves the
  time.
- **`[WARN]`** names an Outlook file that is cut off, because somebody copied it only in part. It is still
  read, but look for a better copy.
- `scan` looks only at the start of each file. `--tree` opens the mail files, and names those that cannot be
  opened.
- With a warning or an unreadable file, the exit status is 1.

| Option | Does |
|---|---|
| `--tree` | shows the email folders in each mail file, and how many items they have |
| `--stats` | also unread emails, sizes and dates; reads every email |
| `--min-size SIZE` | only mail files at least this large, such as `1M` |
| `--guess-addresses` | shows whose mail it is, as `merge` will name the accounts |
| `--write-account-map FILE` | writes the guesses to a file that you can edit |
| `--json` | prints JSON |

### Copy or move the mail files

**Collects the mail files of a disk in one directory.** You don't need this before a merge, which reads them
where they are. It helps when you want to keep the original files, or take them to another computer.

```bash
maildepot scan backups --kind pst --kind ost --min-size 1M --copy-to outlook-files --dry-run
maildepot scan backups --kind pst --kind ost --min-size 1M --copy-to outlook-files
maildepot scan backups --move-to all-mail-files --flat
maildepot scan backups --copy-to all-mail-files --unpack
maildepot scan backups --copy-to originals --unpack --name-by-account
```

**No file is ever overwritten,** even when a hundred of them are called `outlook.pst`:

- They keep the directories they are in: `backups/2009/outlook.pst` goes to
  `outlook-files/backups/2009/outlook.pst`.
- With `--flat` they go straight into the new directory. When a name is taken, the next file gets a number:
  `outlook.pst`, `outlook-01.pst`, `outlook-02.pst`.
- A file that is there already with the same content is not copied again. So you can repeat the command.
- `mail-files.csv` in the new directory lists where each file came from, with its size and SHA-256 checksum.

**An archive with mail in it is copied or moved as a whole,** with everything else that is in it. With
`--unpack`, only its mail files are copied. The mail of a Google Takeout, without the photos:

```text
backups/takeout-2026.zip!/Takeout/Mail/All mail.mbox                    in the archive
all-mail-files/backups/takeout-2026/Takeout/Mail/All mail.mbox          with --unpack
all-mail-files/All mail.mbox                                            with --unpack --flat
```

The archive itself stays where it is. A mail file in it that is the same as another one is left out.

**With `--name-by-account`, the name says whose mail it is.** The files go straight into the new directory, and
each account has its own numbers:

```text
backups/2009/outlook.pst                                originals/emma@example.com-1.pst
backups/laptop/archive.pst                              originals/emma@example.com-2.pst
backups/old/outlook.pst                                 originals/daniel@example.com-1.pst
backups/takeout-2026.zip!/Takeout/Mail/Work.mbox        originals/emma@example.com-Work-1.mbox
```

- An mbox file keeps the name of its email folder, because nothing inside the file says it. `merge` reads such
  a name as the email folder `Work` of `emma@example.com`.
- A file whose emails don't say whose they are keeps its own name. So does a whole archive, without `--unpack`.
- The address is found as in a [merge](mail.md#accounts). An Outlook file in an archive is unpacked once more for
  it, to the temporary directory, which needs the space.
- To choose the names yourself, give an `--account-map`.

**Finding the addresses takes time:** about 25 minutes for 150 GB of mail on a hard disk. A dry run can keep
what it found, so that the real run does not search again. You can also correct the names in between:

```bash
maildepot scan backups --copy-to originals --name-by-account --write-account-map accounts.json --dry-run
maildepot scan backups --copy-to originals --name-by-account --account-map accounts.json
```

| Option | Does |
|---|---|
| `--copy-to DIR` | copies the mail files into this directory |
| `--move-to DIR` | moves them; to another drive, each one is copied, compared, and only then deleted |
| `--unpack` | with `--copy-to`: copies only the mail files out of `.zip`, `.tar.gz`, `.gz` and `.7z` archives |
| `--flat` | without their directories; `.eml` files, maildirs and Apple Mail keep them, because they belong together |
| `--name-by-account` | names the files after the address of their mail, and puts them straight into the directory |
| `--dry-run` | shows what would go where, and writes nothing |

What stays where it is: files that are a copy of another one, mail homes, and files that cannot be read.
Close Outlook first, because it locks its files.

## merge

**Puts the emails of many mail files into one mail home:** one directory for each account, one mbox file for
each email folder, each email once. [The mail home](mail.md#the-mail-home) shows what you get.

```bash
maildepot merge backups --to mail-home --dry-run
maildepot merge backups phone --to mail-home
maildepot merge backups --to second-home --scope account --split-by-year --max-size 2G
maildepot merge backups --to third-home --include contacts,calendar --collapse Inbox --workers 1
```

Think about three things before the first merge. A mail home does not change the first two later:

- **How far apart duplicates may be,** with `--scope`. For backups of the same mailbox over time, use
  `account`. See [Duplicates](mail.md#duplicates).
- **How the files are cut,** with `--split-by-year`, `--max-size` and `--collapse`.
- **What else to keep from Outlook files,** with `--include`. This one you may add later: the next merge
  reads the Outlook files again and takes only what was not asked for before.

To add mail, run `merge` again with the new files and the same mail home. For new emails in the same places, use
[update](#update).

| Option | Does |
|---|---|
| `--to DEST` | the mail home: a new or empty directory, or the one of an earlier merge |
| `--dry-run` | reads and counts, writes nothing |
| `--include KINDS` | also keeps `contacts`, `calendar`, `tasks`, `notes`, `other` or `all` of Outlook |
| `--scope` | where an email is kept once: in each `folder`, each `account`, or `all` |
| `--no-dedup` | keeps every copy |
| `--split-by-year` | makes an email folder per year, such as `Inbox/2019` |
| `--max-size SIZE` | starts a new file before one grows larger, such as `2G` |
| `--collapse FOLDERS` | puts the email folders inside these into them, such as `Inbox,Sent` or `all` |
| `--keep-account-names` | names accounts by their files, not by address |
| `--merge-aliases` | makes one account of several addresses of one person |
| `--keep-folder-names` | does not rename `Sent Items` to `Sent` and the like |
| `--no-gmail-labels` | keeps a Gmail Takeout file as one email folder |
| `--accept-changes` | goes on after a mail program changed the mail home |
| `--checkpoint-every N` | saves its progress every N items; without it, 1000 |
| `--csv-encoding NAME` | encoding of the reports; without it, `utf-8-sig`, which Excel opens |

A later merge into the same mail home needs the same `--scope`, `--no-dedup`, `--split-by-year`, `--max-size`,
`--collapse`, `--keep-folder-names` and `--no-gmail-labels`. If one differs, it stops and tells you which.

## update

**Adds new emails to a mail home,** from the places it was made from. It reads only mail files that are new or
changed, and can also download from Gmail, iCloud, Microsoft 365 and other mail servers. [Online](online.md) explains that step by
step, and how to run it every week.

```bash
maildepot update mail-home
maildepot update mail-home --add-source phone
maildepot update mail-home --show-sources
```

```powershell
maildepot update mail-home --add-login emma@gmail.com
```

If the directory does not exist, `--add-login` or `--add-source` [makes a mail home](online.md#begin-with-an-online-account)
there. Nothing is changed on your disks or online, and nothing is taken out of the mail home. The options of the first merge,
such as `--scope` and `--include`, are used again.

| Option | Does |
|---|---|
| `--show-sources` | lists the places and online accounts, and does nothing else |
| `--add-source PATH` | also looks at this directory or file from now on; repeat for more |
| `--remove-source PATH` | no longer looks there; its emails stay |
| `--add-login USER` | also downloads from this online account from now on; asks for its app password, or signs in with `--oauth2` |
| `--remove-login USER` | forgets this account and its password; its emails stay |
| `--imap HOST` | the server of `--add-login`; known for Gmail, iCloud, Outlook.com, Yahoo, AOL, Yandex, Fastmail and Proton Mail Bridge |
| `--account NAME` | the account of the mail home for its emails; without it, the address |
| `--port N`, `--security` | `ssl`, `starttls` or `none`, and its port; both follow from the provider, and are otherwise `ssl` and 993 |
| `--password-env VAR` | takes the password from this variable at each update, and saves none |
| `--oauth2 microsoft` | for Microsoft 365 and Outlook.com: [signs in to Microsoft](online.md#sign-in-to-microsoft) instead of a password |
| `--oauth2-client-id ID` | the [app you registered](online.md#register-an-app); needed for `--oauth2` |
| `--oauth2-tenant NAME` | `consumers` for Outlook.com, `organizations`, or the ID or domain of one; without it, `common` |
| `--oauth2-browser` | opens the sign-in page on this computer, and shows no code |
| `--oauth2-cache FILE` | keeps the sign-in in this file, not in the password store |
| `--dry-run` | counts what is new, writes nothing |
| `--local-only` | leaves out the online accounts |
| `--max-per-day SIZE` | downloads at most this much from each account in 24 hours; without it, 2 GB from Gmail |
| `--accept-changes` | goes on after a mail program changed the mail home |

## verify

**Checks the mail home itself.** Is every file there, with its size and its number of emails?

```bash
maildepot verify mail-home
maildepot verify mail-home --deep --workers 1
```

`--deep` also reads all the old mail files again, and looks for each of their emails in the mail home. That
takes about as long as reading them the first time. It uses half of your processors, at most four, unless you
say `--workers`. The old files must still be where they were.

### When verify finds a problem

`verify` changes nothing. Each problem has a word that says what to do:

| Problem | What happened | Do this |
|---|---|---|
| `size` | a file is longer or shorter than maildepot left it, often because a mail program opened it | run `update --accept-changes` |
| `missing` | a file of the mail home is gone | put it back, or run `update --accept-changes` |
| `count` | the size is right, but not the number of emails: the content was changed or damaged | put back a copy of the file, or merge into a new mail home |
| `unfinished` | an old mail file was not read to its end | run `merge` or `update` again; if it stays, the file is probably damaged |
| `unread` | with `--deep`: an old mail file cannot be read now | connect its disk |
| `not-merged` | with `--deep`: emails of an old mail file are not in the mail home | merge into a new mail home |

- **Copy the file first,** before you use `--accept-changes`. It takes the mail home as it is now.
- Then `update` adds the emails that are gone from the mail home again, if an old mail file still has them, or if they
  are still online. That includes emails you deleted there with a mail program.
- An email that is in no old mail file and not online any more cannot come back. This is what a
  [second copy](online.md#delete) of the mail home is for.
- Contacts and calendars in `_items` do not come back this way. Merge into a new mail home for them.

## missing

**Answers one question: can I delete this old file?** It lists the emails that a mail file has and the mail
home does not.

```bash
maildepot missing backups --from mail-home
```

| Option | Does |
|---|---|
| `--from MAIL_HOME` | the mail home that should have them |
| `--csv`, `--json` | prints rows or JSON |

- The exit status is 0 only when nothing is missing **and** everything could be read. A damaged file, or a
  `.rar` file that was not opened, may hold more, so it gives 1.
- `verify --deep` checks the files that were merged. `missing` works with any file, also one that never was.
- `missing` compares emails. Contacts and calendars are not checked.

## find

**Finds emails,** in a mail home, in an index, or straight in old mail files without a merge.

```bash
maildepot find mail-home --from bank --after 2019
maildepot find backups --person grace --folder "Inbox/*" --folder Inbox
maildepot find backups --text invoice --has-attachments --csv
maildepot find backups --regex --subject "^(re|fw): .*contract"
```

You get one line for each email: date, sender, subject, account, email folder and size.

### Filters

`find`, `summary` and `free-space` take these.

- **The same option twice** means *or*: `--from bank --from insurance` finds both.
- **Different options** mean *and*: `--from bank --after 2019` needs both.
- **Case and accents** do not matter: `zoe` finds `Zoë`.

| Option | Finds emails |
|---|---|
| `--from TEXT`, `--to TEXT` | from, or to, somebody whose name or address has this |
| `--person TEXT` | from or to this person |
| `--subject TEXT`, `--body TEXT` | with this in the subject, or in the text |
| `--text TEXT` | with this in any of them or in the name of an attachment |
| `--regex` | the texts above are regular expressions |
| `--attachment-name PATTERN` | with an attachment such as `"*.pdf"` |
| `--has-attachments`, `--no-attachments` | with, or without, attachments |
| `--unread`, `--read` | not read, or read |
| `--after DATE`, `--before DATE` | sent on this day or later, or before it: `2019`, `2019-03`, `2019-03-05` |
| `--min-size SIZE`, `--max-size SIZE` | at least, or at most, this large: `5M` |
| `--account PATTERN`, `--folder PATTERN` | in this account or email folder: `"emma@*"`, `"Inbox/*"` |

### Output

| Option | Does |
|---|---|
| `--limit N` | stops after N emails |
| `--all` | lists every copy of an email |
| `--csv`, `--json` | prints rows or JSON; `--csv-encoding NAME` sets the encoding of the rows |
| `--keep-folder-names`, `--no-gmail-labels` | shows email folders as they are, not as `merge` names them |
| `--index FILE` | searches this [index](#index) and no `SOURCE` |

### Export

**Add `--export` to a search, and the emails found are written to files.** `--attachments-to` writes their
attachments. The name you give decides what you get:

| Name | You get |
|---|---|
| `found` | a directory with one file per email |
| `found.zip` | one zip file with the same files in it |
| `found.pdf` | one PDF with all emails, the oldest first, and a bookmark for each |

```bash
maildepot find backups --person bank --export bank.zip
maildepot find backups --person bank --export bank.pdf
maildepot find backups --person bank --export found --format html --with-attachments
maildepot find backups --person bank --export letters --format txt --flat --csv > letters.csv
maildepot find backups --attachments-to invoices --save-names "*.pdf" --subfolder "{year}/{sender}"
maildepot find backups --subject invoice --export planned --format md --dry-run
```

| `--format` | You get |
|---|---|
| `eml` | each email as it is, for any mail program; the default |
| `mbox` | one mbox file per email folder |
| `pdf`, `png` | pages, or one picture, of each email; needs an [extra](installation.md#extras) |
| `html` | each email as it looks, with its pictures in the file |
| `txt`, `md` | the text, with the headers above it |

File names begin with the date, such as `2019-03-05 1000 Invoice.pdf`. With `--flat` all files are in one
directory, so they sort like a timeline. Nothing is overwritten: a file whose name is taken gets a number,
and a `.zip` or `.pdf` that exists stops the command.

| Option | Does |
|---|---|
| `--export DIR` | writes the emails into this directory, or into `bank.zip` or `bank.pdf` |
| `--format` | the format, from the table above; `bank.pdf` needs none |
| `--flat` | puts all files into one directory, not by account and email folder |
| `--with-attachments` | also saves the attachments of each email beside it |
| `--renderer` | how PDF and PNG files are made: `text`, `browser` or `xhtml2pdf` |
| `--browser NAME` | the browser for that: `msedge`, `chrome`, `chromium` or a program file |
| `--pdf-font FILE` | a TrueType font for the other two |
| `--remote-content` | loads images from the internet, which tells the sender |
| `--attachments-to DIR` | saves each attachment once, into a directory, or into one file such as `invoices.zip` |
| `--save-names PATTERN` | only attachments with such a name |
| `--subfolder NAME` | sorts them, by `{year}`, `{month}`, `{sender}` and `{account}` |
| `--dry-run` | only names the files it would write |

## free-space

**Deletes emails online that are safe in the mail home,** for the accounts that [update](#update) downloads from. By
default it only reports. [Online](online.md#see-what-can-go) explains it step by step, and
[when an email is safe](online.md#when-an-email-is-safe).

```powershell
maildepot free-space E:/MailHome --before 2020
maildepot free-space E:/MailHome --before 2020 --write-list old.csv
maildepot free-space E:/MailHome --delete-list old.csv
maildepot free-space E:/MailHome --min-size 10M --delete --second-copy F:/MailHome
```

It takes the [filters](#filters) of `find`. An email goes to the trash of the online account, where most
providers keep it for 30 days. Before that, you type the number of emails to confirm.

| Option | Does |
|---|---|
| `--write-list FILE` | writes the emails that can go to a new CSV file; change `delete` to `keep` for those that stay |
| `--delete-list FILE` | moves the emails to the trash whose rows still say `delete`; takes no filters |
| `--delete` | moves all emails found to the trash; needs at least one filter |
| `--second-copy DIR` | only emails that this copy of the mail home holds too |
| `--include-starred` | starred emails can go too |

The exit status is 1 when an account or a mail file could not be read, when an email could not be moved, or when you
did not confirm.

## index

**Makes searching fast.** A search has to read every email each time. An index reads them once, and then
`find` answers in a moment.

```bash
maildepot index mail-home --index mail-index.sqlite
maildepot find --index mail-index.sqlite --text invoice
```

- Run it again after a merge. It reads only what changed.
- Without `--index` the file is `maildepot-index.sqlite`.
- In an index, `--text` and `--body` find words from their start: `voice` does not find `invoice`.
- The attachments themselves are not in the index, only their names. Leave the mail home where it is: an
  export reads them from there.
- It also takes `--keep-folder-names` and `--no-gmail-labels`.

## summary

**Counts emails** and their size. Good for a first look, and for finding out who fills your disk.

```bash
maildepot summary mail-home --by sender,year
maildepot summary mail-home --by month --after 2019
maildepot summary backups --by sender --has-attachments --limit 10 --csv
maildepot index mail-home
maildepot summary --index maildepot-index.sqlite --by year --text invoice
```

| Option | Does |
|---|---|
| `--by FIELDS` | what to count by: `sender`, `year`, `month`, `account`, `folder`; without it, `account,year` |
| `--index FILE` | counts in this [index](#index) and no `SOURCE`, which takes a moment |
| `--limit N` | shows the first N rows |
| `--csv`, `--json` | prints rows or JSON |

It also takes the [filters](#filters) of `find`.

## upload

**Copies accounts of a mail home to a mail server,** so that you see the mail in Gmail, Outlook or on your
phone. [Upload](upload.md) explains it step by step, with the settings for each provider.

```powershell
maildepot upload mail-home --account emma@example.com --user you@gmail.com --dry-run
maildepot upload mail-home --account emma@example.com --user you@gmail.com
maildepot upload mail-home --account emma@example.com --user you@gmail.com --folder Projects/GitHub --to-folder GitHub
```

| Option | Does |
|---|---|
| `--user NAME` | your login name, for most providers the address |
| `--imap HOST` | the server; known for Gmail, iCloud, Outlook.com, Yahoo, AOL, Yandex, Fastmail and Proton Mail Bridge |
| `--account NAME` | the account of the mail home; needed when it has several; repeat to send more to this login |
| `--logins FILE` | a CSV file that gives each account its own login; see [Several accounts](upload.md#several-accounts) |
| `--folder FOLDER` | only this email folder and those inside it; repeat for more |
| `--folder-prefix NAME` | puts email folders of your own inside this one; `Inbox`, `Sent` and the like stay outside |
| `--to-folder NAME` | puts all emails into this [one folder](upload.md#everything-into-one-folder), also those of `Inbox` and `Sent` |
| `--port N`, `--security` | `ssl`, `starttls` or `none`, and its port; both follow from the provider, and are otherwise `ssl` and 993 |
| `--password-env VAR` | takes the password from this variable; without it, you are asked |
| `--oauth2 microsoft` | [signs in to Microsoft](upload.md#microsoft) instead of a password |
| `--oauth2-client-id ID`, `--oauth2-tenant NAME`, `--oauth2-browser` | as for [update](#update) |
| `--oauth2-cache FILE` | keeps the sign-in in this file for the next run; without it, you sign in at each run |
| `--oauth2-token-env VAR` | takes a token from this variable |
| `--dry-run` | logs in and shows where the email folders go |
