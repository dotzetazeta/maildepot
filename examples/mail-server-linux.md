# A mail server that retires

**Linux, Dovecot, a new provider.** A small company runs its own mail server, and it is about to be switched
off. There are three users, `alice`, `brian` and `support`. A cron job has packed `/var/vmail` into a
`.tar.gz` file every night:

```text
/srv/backup/
├── mail-2026-12-01.tar.gz
├── mail-2026-12-02.tar.gz
└── ...                       each has vmail/company.example/alice/Maildir/ and so on
```

The administrator wants all mail on the new server, including what users deleted by mistake in the last month,
and an archive that can still be searched in ten years.

Steps: [look inside](#1-look-inside) · [merge a month of backups](#2-merge-a-month-of-backups) ·
[keep it up to date](#3-keep-it-up-to-date) · [move to the new server](#4-move-to-the-new-server) ·
[keep an archive](#5-keep-an-archive)

## 1. Look inside

Nothing has to be unpacked. One backup is enough for a look:

```bash
pipx install maildepot
maildepot scan /srv/backup/mail-2026-12-01.tar.gz --guess-addresses
```

```text
maildir     1.1 GB  alice@company.example  Inbox  /srv/backup/mail-2026-12-01.tar.gz!/vmail/company.example/alice/Maildir/
maildir   310.2 MB  alice@company.example  Projects/2024  /srv/backup/mail-2026-12-01.tar.gz!/vmail/company.example/alice/Maildir/.Projects.2024/
maildir   420.8 MB  alice@company.example  Sent  /srv/backup/mail-2026-12-01.tar.gz!/vmail/company.example/alice/Maildir/.Sent/
```

The server calls an email folder `.Projects.2024`. In the merge it is `2024` inside `Projects`, as the users
see it.

## 2. Merge a month of backups

Thirty backups hold nearly the same mail thirty times, and that is what a merge is for:

```bash
maildepot merge /srv/backup --to /srv/mail-home --scope account --dry-run
maildepot merge /srv/backup --to /srv/mail-home --scope account
```

**`--scope account` is the important part.** During the month, users moved emails from `Inbox` to other
email folders. With the default, each such email would be in both. With `account`, each user has it once. It
stays where the oldest backup has it, because files are read in the order of their names. A mail home keeps
this setting, so it has to be right the first time.

An email that a user deleted on the 15th is in the backup of the 14th, so it is in the mail home too. That
is wanted here. It also means that spam and private mail come back, so tell the users.

## 3. Keep it up to date

The old server runs for two more weeks. The same merge, every night after the backup, adds what is new:

```bash
#!/bin/sh
# /usr/local/bin/merge-mail
maildepot merge /srv/backup --to /srv/mail-home --scope account --no-progress || exit 1
maildepot verify /srv/mail-home --no-progress
```

```text
30 3 * * *  /usr/local/bin/merge-mail > /var/log/merge-mail.log 2>&1 || mail -s "mail merge failed" admin@company.example < /var/log/merge-mail.log
```

- Backups that were merged before are not read again, so a night takes as long as one backup.
- The exit status is 0 only when everything could be read. See
  [Exit status](../docs/command-line.md#exit-status).
- You may delete merged backups. But then `verify --deep` can't check them any more, so run it before.

## 4. Move to the new server

Each user has a login on the new server. `logins.csv` says which account goes to which one. It names the
environment variables with the passwords, not the passwords:

```text
account,user,password-env
alice@company.example,alice@company.example,ALICE_PASSWORD
brian@company.example,brian@company.example,BRIAN_PASSWORD
support@company.example,support@company.example,SUPPORT_PASSWORD
```

A dry run shows whether every login works, and where the email folders go:

```bash
export ALICE_PASSWORD='...' BRIAN_PASSWORD='...' SUPPORT_PASSWORD='...'
maildepot upload /srv/mail-home --imap imap.example.net --logins logins.csv --dry-run
maildepot upload /srv/mail-home --imap imap.example.net --logins logins.csv --account alice@company.example
maildepot upload /srv/mail-home --imap imap.example.net --logins logins.csv
```

- **Alice first.** The second command uploads one user, to look at the result. The third sends the rest.
- **One login is refused?** The others go on, and the exit status is 1.
- **On the last day,** merge once more and upload again. Only new emails are sent.
- **Always from the same mail home.** It remembers what it sent. If you build a new one and upload that,
  every user has every email twice.
- **It stopped?** Many providers limit what you may upload per day. Run the same command the next day.
- **Microsoft 365** wants a [sign-in in the browser](../docs/upload.md#microsoft) for each user, one at a
  time, with `--account` and `--user` instead of the file.

Then compare one user. If the new server is yours too, and keeps maildirs, ask it directly:

```bash
maildepot missing /srv/mail-home/alice@company.example --from /var/vmail/company.example/alice
```

## 5. Keep an archive

The mail home is the archive. It is plain mbox files, so it can be read without maildepot, and with Python's
own `mailbox` module. Add an index to search it:

```bash
maildepot verify /srv/mail-home --deep
maildepot index /srv/mail-home --index /srv/mail-index.sqlite
maildepot find --index /srv/mail-index.sqlite --account support@company.example --text "serial number" --before 2020
maildepot summary --index /srv/mail-index.sqlite --by account,year --csv > /srv/mail-per-year.csv
```

It has everybody's mail in it, readable for anyone who can open the files. So limit who can:
`chmod -R go= /srv/mail-home /srv/mail-index.sqlite`.
