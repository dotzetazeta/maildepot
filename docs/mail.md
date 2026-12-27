# Mail

| [Overview](../README.md) | [Library](library.md) | [Command line](command-line.md) | **Mail** | [Online](online.md) | [Upload](upload.md) | [Installation](installation.md) | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|---|

What happens to your mail between the old files and the mail home, and why.

- **Before:** [mail files](#mail-files) · [where mail programs keep them](#where-mail-programs-keep-them)
- **During a merge:** [accounts](#accounts) · [email folders](#email-folders) · [Gmail](#gmail) ·
  [duplicates](#duplicates) · [damaged mail](#damaged-mail)
- **After:** [the mail home](#the-mail-home) ·
  [open the result in a mail program](#open-the-result-in-a-mail-program) ·
  [contacts and calendars](#contacts-calendars-tasks-and-notes)
- **Details:** [emails from Outlook files](#emails-from-outlook-files) · [limits](#limits)

## Mail files

A mail file can have any name. Thunderbird calls it `Inbox`, without an extension, and people call it
`copy of old mail (2).bak`. So maildepot opens every file and looks at how it starts.

| Mail file | Recognized by |
|---|---|
| Outlook data files, `.pst` and `.ost` | content |
| mbox files, with or without an extension | content |
| directories with `.eml` files | extension |
| directories with Apple Mail's `.emlx` files | extension |
| directories with Outlook's `.msg` files | content; reading them needs the extra `msg` |
| maildir, the format of many mail servers | its directories `cur` and `new` |

- A directory of `.eml`, `.emlx` or `.msg` files counts as one mail file, and so does each maildir folder.
- `.zip`, `.tar.gz`, `.tgz` and `.gz` files are opened, and the mail files in them are read in place. So are
  `.7z` files, with the [extra](installation.md#extras) `7z`. An archive inside an archive is not opened.
- `.rar` and other archives are not opened. They are named, so that you can unpack them.
- A directory such as `Clients.mbox`, which Apple Mail exports, is the email folder `Clients`.
- **Attachments that Apple Mail keeps apart** are put back into their emails. Apple Mail stores large ones
  in files of their own, in `Attachments` beside `Messages`.

## Where mail programs keep them

You don't need this table to scan a whole disk. It helps when you want only the mail of one program.

| Program | Look in |
|---|---|
| Outlook on Windows | `Documents\Outlook Files` for `.pst`, `%LOCALAPPDATA%\Microsoft\Outlook` for `.ost` |
| Mozilla Thunderbird | `%APPDATA%\Thunderbird`, `~/Library/Thunderbird`, `~/.thunderbird` |
| Apple Mail | `~/Library/Mail` |
| a Linux mail server | `~/Maildir` of each user, or a directory such as `/var/vmail` |

- Close the mail program first, so that its files don't change while they are read.
- macOS protects `~/Library/Mail`. Allow your terminal to read it under **System Settings > Privacy &
  Security > Full Disk Access**.

## Accounts

`backup.pst`, `Outlook 2009.pst` and `old.pst` may all be the same person's mail. The file name can't tell,
but the emails can. maildepot reads the headers of about 40 emails from all over each Outlook file and works out
whose mail it is. Only when these don't agree, it reads more, up to 3,000. The mail home then has one directory
for each email address.

What counts, from most to least:

1. who sent the emails in `Sent`, and which address Outlook delivered to
2. the address that mail servers wrote into the headers, such as `Delivered-To`
3. the name of the file or directory, when the emails say nothing

Newsletters, automatic mail, drafts, junk and deleted mail are ignored.

Each Outlook file, and each mbox file from Gmail, is judged by its own emails. Other mbox and `.eml` files are
judged together with those beside them, because `Sent` and `Inbox` are separate files there. So the Takeouts of
two people stay two accounts, although both have their mail in a directory `Mail`.

**When a guess is wrong,** correct it before you merge. Write the guesses to a file, edit it, and use it:

```bash
maildepot scan backups --guess-addresses
maildepot scan backups --write-account-map accounts.json
maildepot merge backups --to mail-home --account-map accounts.json
```

The file maps paths to account names. The first pattern that fits wins:

```json
{
  "*/outlook*.pst": "emma@example.com",
  "*/backup-2019.zip!/*": "emma@example.com"
}
```

- `!/` stands between an archive and the file in it.
- `--merge-aliases` joins several addresses of one person, when the emails show that they belong together.
- `--keep-account-names` uses the names of files and directories, and no addresses.

## Email folders

The same email folder has many names: `Sent`, `Sent Items`, `Gesendete Elemente`. After a merge there is one.

- `Inbox`, `Sent`, `Drafts`, `Trash`, `Junk`, `Outbox` and `Archives` get these names everywhere. All other
  email folders keep their own.
- Outlook files say which email folder is which, in any language. In other files the name decides. maildepot knows the
  names of Gmail, Outlook, iCloud, Yahoo, Proton Mail, Yandex and Thunderbird in English, Spanish, German, Japanese,
  French, Portuguese, Russian, Italian, Dutch, Polish and Turkish.
- For more languages, put the names into a JSON file such as `{"Skickat": "Sent"}` and give it with
  `--folder-names`.
- `--keep-folder-names` renames nothing.
- Thunderbird keeps a deleted email in its file until the folder is compacted. Such emails go to `Trash`.

## Gmail

Gmail Takeout gives you one large mbox file with everything in it. The labels are in the emails, so
maildepot uses them to sort the mail into email folders again:

1. trash, spam, drafts, sent mail and the inbox, in this order
2. else the first label of your own; `Work/2019` becomes `2019` inside `Work`
3. else `Archives`

`--no-gmail-labels` leaves the file as one email folder. If you copied Gmail with a mail program instead,
`All Mail`, `Starred` and `Important` repeat emails of other folders. Only what is nowhere else is kept from
them, in `Archives`.

## Duplicates

Three backups of one inbox hold most emails three times, and never quite byte for byte: one program marks
them as read, another changes the line endings. maildepot compares what stays the same.

- **With a Message-ID:** two emails are the same when the Message-ID and the attachments are.
- **Without one:** when date, sender, subject, text and attachments are.
- **Not sure? Both stay.** If a later copy has clearly more text, the first one was probably cut off. Both
  are kept, and `issues.csv` names them.

The first copy wins. mbox and `.eml` files are read before Outlook files, because they hold emails as they
were sent.

**Decide the scope before the first merge.** It says how far apart two copies may be, and a mail home keeps
the scope it started with:

| `--scope` | Each email is kept once | Good for |
|---|---|---|
| `folder` | in each email folder of an account; the default | different backups, sorted by hand |
| `account` | in each account | backups of the same mailbox over time |
| `all` | in the whole mail home | one person with several accounts |

An example: an email was in `Inbox` in January and you moved it to `Work` in February. With backups of both
months, `folder` keeps it in both places, and `account` keeps the first.

## Damaged mail

Old disks have damaged files. maildepot saves what it can and tells you what it could not.

- **A mail file cannot be opened:** it is listed with the reason, and the others are merged. The exit status
  is 1.
- **One email cannot be read:** it is listed in `issues.csv`, and the rest of the file is merged.
- **An email came through incomplete,** such as one whose attachment was only a link in Outlook: it is
  merged, and listed in `issues.csv` too.

For a PST file that does not open, see
[Damaged Outlook files](installation.md#damaged-outlook-files).

## The mail home

It is an ordinary directory. You can look into it, copy it and back it up like any other.

```text
mail-home/
  emma@example.com/
    Inbox                   an mbox file
    Inbox.sbd/Projects      the email folder Projects inside Inbox
    Sent
  emma.clark@example.org/
    Inbox
  _items/
    emma@example.com/contacts/Contacts.vcf
  _maildepot/
    report.html             accounts, email folders, years, senders, largest emails
    sources.csv             every mail file that was read, with its numbers
    duplicates.csv          every copy left out, and the one that stayed
    issues.csv              what is damaged or incomplete
    summary.json            the numbers of the last merge
    state.sqlite            what was merged so far; don't delete it
    online.sqlite           what was downloaded from your online accounts; don't delete it
    kept-online.csv         what free-space left online, and why
    moved-to-trash.csv      what free-space moved to the trash online
```

- **Open `report.html` first.** It shows in one page what you have.
- **To add mail later,** run `update`, or merge other mail files into the same mail home. Files that were merged
  and did not change are not read again. [Online](online.md) shows how to include Gmail and iCloud.
- **After an interruption,** run the same command. Progress is saved every 1,000 items.
- **Disk space:** about as much as the emails without their duplicates. Emails from Outlook files grow by
  about a third.
- **Let mail programs work with a copy.** They change the files they open. The next merge notices that and
  stops, unless you say `--accept-changes`.

## Open the result in a mail program

Every file in an account's directory is an mbox file, and a directory such as `Inbox.sbd` holds the email
folders inside `Inbox`. How to get them into a program depends on the program.

**Mozilla Thunderbird**

Inside an account, the files are as Thunderbird wants them. Only the account itself needs a directory that
ends with `.sbd`, and an empty file of the same name beside it. If you just copy `emma@example.com` into the
profile, you see its email folders, but no emails in them. This script makes the copy:

```python
import shutil
from pathlib import Path

from maildepot import MailHome

local_folders = Path("profile/Mail/Local Folders")  # in your Thunderbird profile
home = MailHome("mail-home")
for account in home.accounts:
    shutil.copytree(home.path / account, local_folders / f"{account}.sbd")
    (local_folders / account).touch()  # an empty email folder that holds the others
```

1. In Thunderbird, open **Help > Troubleshooting Information** and then the profile directory. Its
   `Mail/Local Folders` is the path to put into the script.
2. Close Thunderbird and run the script.
3. Start Thunderbird. Each account is a folder under **Local Folders**.

This was tried with Thunderbird 140. Is your mail home from version 2.1 or older? Then merge once more into
it, with any source, before you copy. That adds empty files such as `Projects` for email folders that hold
only others, without which Thunderbird does not show them.

**Apple Mail**

Choose **File > Import Mailboxes**, then **Files in mbox format**, and the directory of an account. The emails
appear in a mailbox called **Import**, from where you can drag them. See
[Apple's guide](https://support.apple.com/guide/mail/mlhlp1030/mac).

**GNOME Evolution and KMail**

Both import mbox files: Evolution under **File > Import**, one file at a time, and KMail with its
[Import Wizard](https://docs.kde.org/stable_kf6/en/akonadi-import-wizard/importwizard/).

**Outlook, Gmail and other online accounts**

They take no mbox files. [Upload](upload.md) the account to an IMAP server instead, and the mail shows up in
every program that uses it.

## Contacts, calendars, tasks and notes

A PST file is more than mail. By default a merge takes only the emails. Ask for the rest with `--include`:

```bash
maildepot merge backups --to mail-home --include contacts,calendar
```

| `--include` | You get |
|---|---|
| `contacts` | vCard files, `.vcf` |
| `calendar` | iCalendar files, `.ics`, with repeated and changed appointments |
| `tasks` | iCalendar files, `.ics` |
| `notes` | one Markdown file per note |
| `other` | JSON lines: distribution lists, journal entries and the rest |
| `all` | all of these |

Did you forget it in the first merge? Run the merge again with `--include`. It reads the Outlook files once
more, so they must still be there, and adds only what is new.

They are in `_items` of the mail home. Thunderbird and most address books and calendars import `.vcf` and
`.ics` files. Each item comes once per account.

## Emails from Outlook files

Outlook does not store an email as it was sent. It takes it apart, into fields of a database. maildepot puts
it together again, and this is what you get:

- **Headers:** received mail has its original ones. For sent mail they are built from what Outlook knows.
- **Text:** plain text and HTML stay as they are. An RTF text without HTML is added as `body.rtf`.
- **Attachments:** byte for byte, with their names. Pictures stay where they were in the text.
- **Signed mail (S/MIME):** the signature is still valid.
- **Origin:** the headers `X-Maildepot-Source` and `X-Maildepot-Folder` say where the email came from.

## Limits

Better to know these before you delete anything:

- **Attachments that Apple Mail never downloaded** are on the server only. `issues.csv` names each such
  email. Open it in Apple Mail, or choose **Mailbox > Export Mailbox** there and merge the export. The same
  goes for attachments kept apart when Apple Mail's directories are inside an archive: unpack it first, with
  `scan --copy-to DIR --unpack`.
- **An Outlook item attached to another one** may lack its long texts and its own attachments. `issues.csv`
  names such emails.
- **Appointments** lose their attachments and the answers of the people invited.
- **Sent mail of an Exchange account** may name people without their address.
- **Encrypted emails** are merged, but stay encrypted, so their text cannot be searched.
- **No export to PST.**
