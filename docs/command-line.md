# Command line

| [Overview](../README.md) | [Library](library.md) | **Command line** | [Mail](mail.md) | [Upload](upload.md) | [Installation](installation.md) | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|

- **Start:** [first steps](#first-steps) · [options for every command](#options-for-every-command) ·
  [exit status](#exit-status) · [a configuration file](#a-configuration-file)
- **Merge:** [scan](#scan) · [merge](#merge) · [verify](#verify) · [missing](#missing)
- **Search:** [find](#find) · [filters](#filters) · [export](#export) · [index](#index) ·
  [summary](#summary)
- **Move:** [upload](#upload)

## First steps

```bash
maildepot scan backups
maildepot merge backups --to mail --dry-run
maildepot merge backups --to mail
maildepot verify mail --deep
maildepot find mail --person veli --after 2019
```

`maildepot -h` lists the commands. `maildepot find -h` shows the options and examples of one. A `SOURCE`
is a folder or a file; you can give several. A `TREE` is what `merge` wrote. Put patterns in quotes, or
your shell replaces them.

No command changes a backup. Stop any command with Ctrl+C; run `merge`, `index` or `upload` again and it
goes on.

## Options for every command

| Option | Does |
|---|---|
| `--config FILE` | reads options from this file; without it, from `maildepot.toml` in the current folder |
| `--no-progress` | shows no progress meter |
| `--fallback-charset NAME` | the charset of old text that names none, such as `cp1254` for Turkish |
| `-v`, `--verbose` | logs more |

These are for the commands that take a `SOURCE`:

| Option | Does |
|---|---|
| `--no-archives` | does not look into zip, tar.gz and gz files |
| `--account-map FILE` | names accounts by this file; see [Accounts](mail.md#accounts) |
| `--folder-names FILE` | more names for well-known folders; see [Folders](mail.md#folders) |
| `--workers N` | reads large PST and OST files with N processes; not for `scan` |

## Exit status

| Status | Means |
|---|---|
| 0 | everything worked |
| 1 | something could not be read, a check found a problem, or emails are missing |
| 2 | the command line or the configuration file is wrong |
| 130 | stopped with Ctrl+C |

When a mailbox fails, the others go on. The failed ones are listed with the reason. Lists go to standard
output, and messages to standard error. So `maildepot find mail --csv > found.csv` writes only the rows.

## A configuration file

`maildepot.toml` in the current folder saves typing. It has a table for each command, with the long names
of its options, and `[common]` for all:

```toml
[common]
fallback-charset = "cp1254"

[merge]
sources = ["backups", "phone"]
to = "mail"
include = "contacts,calendar"

[verify]
tree = "mail"

[find]
sources = ["mail"]
```

Then `maildepot merge --dry-run` is enough. What you type wins over the file, and a list you type replaces
the list there. [examples/maildepot.toml](../examples/maildepot.toml) has every option with its default.

## scan

Lists the mailboxes: kind, size, account, folder and place. It writes nothing.

```bash
maildepot scan backups phone
maildepot scan backups --tree
maildepot scan backups --guess-addresses
maildepot scan backups --stats --json
maildepot scan backups --write-account-map accounts.json
```

| Option | Does |
|---|---|
| `--tree` | shows the folders of each mailbox and how many items they have |
| `--stats` | also unread emails, sizes and dates; reads every email |
| `--guess-addresses` | shows whose mail it is, as `merge` will name the accounts |
| `--write-account-map FILE` | writes the guesses to a file that you can edit |
| `--json` | prints JSON |

## merge

Puts all mail into one tree, one folder per account, each email once. What it writes is in
[The tree](mail.md#the-tree).

```bash
maildepot merge backups --to mail --dry-run
maildepot merge backups phone --to mail
maildepot merge backups --to other --scope account --split-by-year --max-size 2G
maildepot merge backups --to third --include contacts,calendar --collapse Inbox --workers 1
```

| Option | Does |
|---|---|
| `--to DEST` | the tree: a new or empty folder, or the tree of an earlier merge |
| `--dry-run` | reads and counts, writes nothing |
| `--include KINDS` | also keeps `contacts`, `calendar`, `tasks`, `notes`, `other` or `all` of Outlook |
| `--scope` | where a copy counts: `folder`, `account` or `all` |
| `--no-dedup` | keeps every copy |
| `--split-by-year` | makes a folder per year |
| `--max-size SIZE` | starts a new file before one grows larger, such as `2G` |
| `--collapse FOLDERS` | puts the folders below these into them, such as `Inbox,Sent` or `all` |
| `--keep-account-names` | names accounts by their files, not by address |
| `--merge-aliases` | makes one account of several addresses of one person |
| `--keep-folder-names` | does not rename `Sent Items` to `Sent` and the like |
| `--no-gmail-labels` | keeps a Gmail Takeout file as one folder |
| `--accept-changes` | goes on after a mail program changed the tree |
| `--checkpoint-every N` | saves its progress every N items; without it, 1000 |
| `--csv-encoding NAME` | encoding of the reports; without it, `utf-8-sig`, which Excel opens |

Run it again to add mail. `--scope`, `--no-dedup`, `--split-by-year`, `--max-size`, `--collapse`,
`--keep-folder-names` and `--no-gmail-labels` must then be the same.

## verify

```bash
maildepot merge backups --to mail
maildepot verify mail
maildepot verify mail --deep --workers 1
```

Checks that every file of the tree is there, with its size and number of emails. `--deep` reads all
backups again and looks for each of their emails in the tree. It uses half of your processors, at most
four, unless you say `--workers`.

## missing

Lists the emails of a backup that a tree does not have. Use it before you delete the backup.

```bash
maildepot merge backups --to mail
maildepot missing backups --from mail
```

| Option | Does |
|---|---|
| `--from TREE` | the tree that should have them |
| `--csv`, `--json` | prints rows or JSON |

The exit status is 0 only when nothing is missing and everything could be read.

## find

Lists emails from backups, a tree or an index.

```bash
maildepot find backups --from bank --after 2019
maildepot find backups --person veli --folder "Inbox/*" --folder Inbox
maildepot find backups --text invoice --has-attachments --csv
maildepot find backups --regex --subject "^(re|fw): .*contract"
```

### Filters

`find` and `summary` take these. Give an option several times, and one of its values is enough. Give
several options, and an email must meet them all. Upper and lower case and accents do not matter.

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
| `--account PATTERN`, `--folder PATTERN` | in this account or folder: `"ali@*"`, `"Inbox/*"` |

### Output

| Option | Does |
|---|---|
| `--limit N` | stops after N emails |
| `--all` | lists every copy of an email |
| `--csv`, `--json` | prints rows or JSON; `--csv-encoding NAME` sets the encoding of the rows |
| `--keep-folder-names`, `--no-gmail-labels` | shows folders as they are, not as `merge` names them |
| `--index FILE` | searches this [index](#index) and no `SOURCE` |

### Export

```bash
maildepot find backups --person bank --export bank.zip
maildepot find backups --person bank --export found --format html --with-attachments
maildepot find backups --attachments-to invoices --save-names "*.pdf" --subfolder "{year}/{sender}"
maildepot find backups --subject invoice --export planned --format txt --flat --dry-run
```

| Option | Does |
|---|---|
| `--export DIR` | writes the emails into this folder, or into one zip file such as `bank.zip` |
| `--format` | `eml`, `mbox`, `txt`, `md`, `html`, `pdf` or `png`; see [Export](library.md#export) |
| `--flat` | puts all files into one folder, not by account and folder |
| `--with-attachments` | also saves the attachments of each email beside it |
| `--renderer` | how PDF and PNG files are made: `text`, `browser` or `xhtml2pdf` |
| `--browser NAME` | the browser for that: `msedge`, `chrome`, `chromium` or a program file |
| `--pdf-font FILE` | a TrueType font for the other two |
| `--remote-content` | loads images from the internet, which tells the sender |
| `--attachments-to DIR` | saves each attachment once, into a folder or a zip file |
| `--save-names PATTERN` | only attachments with such a name |
| `--subfolder NAME` | sorts them, by `{year}`, `{month}`, `{sender}` and `{account}` |
| `--dry-run` | only names the files it would write |

## index

Reads all mail once, so that `find` answers in a moment.

```bash
maildepot index backups --index mail.sqlite
maildepot find --index mail.sqlite --text invoice
```

Run it again to bring it up to date; it reads only what changed. Without `--index` the file is
`maildepot-index.sqlite`. In an index, `--text` and `--body` find words from their start. It also takes
`--keep-folder-names` and `--no-gmail-labels`.

## summary

Counts emails and their size.

```bash
maildepot summary backups --by sender,year
maildepot summary backups --by month --after 2019
maildepot summary backups --by sender --has-attachments --limit 10 --csv
```

| Option | Does |
|---|---|
| `--by FIELDS` | what to count by: `sender`, `year`, `month`, `account`, `folder`; without it, `account,year` |
| `--limit N` | shows the first N rows |
| `--csv`, `--json` | prints rows or JSON |

It also takes the [filters](#filters) of `find`.

## upload

Copies one account of a tree to an IMAP server. [Upload](upload.md) explains it step by step.

```powershell
maildepot upload mail --imap imap.gmail.com --user ali@gmail.com --dry-run
maildepot upload mail --account ali@acme.com --folder Inbox --imap imap.gmail.com --user ali@gmail.com
```

| Option | Does |
|---|---|
| `--imap HOST`, `--user NAME` | the server and your name there |
| `--account NAME` | the account of the tree; needed when it has several |
| `--folder FOLDER` | only this folder and those below it; repeat for more |
| `--folder-prefix NAME` | puts folders of your own below this one |
| `--port N`, `--security` | `ssl`, `starttls` or `none`; the port follows from it |
| `--password-env VAR` | takes the password from this variable; without it, you are asked |
| `--oauth2 microsoft` | signs in to Microsoft in the browser |
| `--oauth2-client-id ID`, `--oauth2-tenant NAME` | the app you registered, and who may sign in |
| `--oauth2-cache FILE` | keeps the sign-in for the next run |
| `--oauth2-token-env VAR` | takes a token from this variable |
| `--dry-run` | logs in and shows where the folders go |
