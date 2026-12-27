# One client, for the lawyer

**macOS, Apple Mail, Gmail.** Daniel Reed worked for Northwind for eight years, and now there is a dispute.
The lawyer wants every email between the two, in order, as one PDF, with the attachments, and a list of
them.

The emails are in three places:

- Apple Mail on Daniel's Mac, in `~/Library/Mail`
- an old Gmail account, as a Takeout export: `~/Downloads/takeout-20260301.zip`
- a mailbox called `Clients` that Daniel exported from Apple Mail years ago, on the desktop

Steps: [let the terminal read the mail](#1-let-the-terminal-read-the-mail) ·
[find and copy the mail files](#2-find-and-copy-the-mail-files) · [merge](#3-merge) ·
[look for missing attachments](#4-look-for-missing-attachments) ·
[export for the lawyer](#5-export-for-the-lawyer)

## 1. Let the terminal read the mail

macOS keeps other programs out of `~/Library/Mail`. Open **System Settings > Privacy & Security > Full Disk
Access**, switch it on for your terminal, and restart the terminal. Quit Apple Mail too, so that nothing
changes while it is read.

## 2. Find and copy the mail files

```bash
pip install "maildepot[browser]"
maildepot scan ~/Library/Mail ~/Downloads ~/Desktop --guess-addresses
```

```text
mbox       88.4 MB  daniel@example.org  Clients  /Users/daniel/Desktop/Clients.mbox/mbox
mbox        2.6 GB  you@gmail.com  All mail Including Spam and Trash  /Users/daniel/Downloads/takeout-20260301.zip!/...
emlx        1.9 GB  daniel@example.org  INBOX  /Users/daniel/Library/Mail/V10/.../INBOX.mbox/.../Messages
emlx      240.7 MB  daniel@example.org  Sent Messages  /Users/daniel/Library/Mail/V10/.../Sent Messages.mbox/...
```

In a dispute, somebody may ask later what the PDF was made from. So Daniel first copies the mail files as
they are today, and works with the copy:

```bash
maildepot scan ~/Library/Mail ~/Downloads ~/Desktop --copy-to ~/case/mail-files
```

`~/case/mail-files/mail-files.csv` lists each file with its origin, its size and its SHA-256 checksum. The
Takeout file stays zipped, and the attachments that Apple Mail keeps beside its emails are copied along.

## 3. Merge

```bash
maildepot merge ~/case/mail-files --to ~/case/mail --scope account
maildepot verify ~/case/mail --deep
```

**`--scope account`**, because the same email is in the export and in Apple Mail, in email folders with
different names. The lawyer needs it once.

## 4. Look for missing attachments

Apple Mail stores large attachments in files of their own, and the merge puts them back into the emails. But
some were never downloaded to this Mac. Then the merge counts the email as `with issues`, and
`~/case/mail/_maildepot/issues.csv` names it:

```text
attachments of 1234.partial.emlx are not in the email, because Apple Mail keeps them in other files that were not found: Contract.pdf
```

For these, open the email in Apple Mail while the Mac is online, or select the mailbox and choose **Mailbox >
Export Mailbox**. Then copy and merge once more, with the same commands. An email that was incomplete
before may now be there twice, once without the attachment and once with it, because maildepot keeps both
when it can't be sure. If `issues.csv` still has entries, hand it over too.

## 5. Export for the lawyer

First look at what the search finds. A domain catches everybody at the company:

```bash
maildepot find ~/case/mail --person @northwind.example --after 2018 --before 2026
```

Is somebody missing, who wrote from a private address? Give `--person` again for each of them. Then export:

```bash
maildepot find ~/case/mail --person @northwind.example --person tom.baker@example.net --after 2018 --before 2026 --export ~/case/northwind.pdf --renderer browser --attachments-to ~/case/attachments --csv > ~/case/list.csv
maildepot find ~/case/mail --person @northwind.example --person tom.baker@example.net --after 2018 --before 2026 --export ~/case/originals.zip
```

- **One PDF:** `northwind.pdf` has every email as it looks on screen, the oldest first, with a bookmark for
  each, such as `2019-03-05 Contract draft`.
- **The attachments:** each one is saved once in `attachments`, and `manifest.csv` there says which emails
  it came with.
- **The list:** `list.csv` has date, sender, recipients, subject and Message-ID of every email.
- **The originals:** `originals.zip` has the emails byte for byte, as `.eml` files, with all their headers.
  A PDF can't show that.
- Dates are in UTC. An email sent at midnight may be on the day before or after.

One PDF per email instead? Give a name without `.pdf`: `--export ~/case/pdf --format pdf --flat`.

**Back into Apple Mail?** `~/case/mail` has mbox files, which Apple Mail
[imports](../docs/mail.md#open-the-result-in-a-mail-program).
