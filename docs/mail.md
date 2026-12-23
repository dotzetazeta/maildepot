# Mail

| [Overview](../README.md) | [Library](library.md) | [Command line](command-line.md) | **Mail** | [Upload](upload.md) | [Installation](installation.md) | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|

What maildepot reads, how it decides, and what it writes.

- **Read:** [formats](#formats) · [accounts](#accounts) · [folders](#folders) · [Gmail](#gmail)
- **Decide:** [duplicates](#duplicates) · [damaged mail](#damaged-mail)
- **Write:** [the tree](#the-tree) · [Outlook items](#contacts-calendars-tasks-and-notes) ·
  [emails from Outlook files](#emails-from-outlook-files)
- **Know:** [limits](#limits)

## Formats

| Mail | How it is found |
|---|---|
| Outlook data files, `.pst` and `.ost` | by content |
| mbox files of Thunderbird and others, with or without an extension | by content |
| folders of `.eml` files | by extension |
| Apple Mail, `.emlx` | by extension; the folder names come from the `.mbox` folders |
| single Outlook emails, `.msg` | by content; needs the extra `msg` |
| maildir folders | by their folders `cur` and `new` |
| all of these in `.zip`, `.tar.gz`, `.tgz` and `.gz` files | opened and read in place |

Archives inside archives, and formats such as `.7z` and `.rar`, are not opened. They are named, so
that you can unpack them.

## Accounts

A merge names each account by its email address and not by the file. So `old.pst` and
`Outlook 2005.pst` of one person become one account. The address is guessed from up to 3,000 emails
of each file:

- the sender of sent mail, and the mailbox Outlook delivered to, count most
- then the address in the headers that mail servers add, such as `Delivered-To`
- newsletters, robots, drafts, junk and deleted mail do not count
- without any evidence, the name comes from the file or folder

To see the guesses, and to change them, write an account map and edit it:

```bash
maildepot scan backups --guess-addresses
maildepot scan backups --write-account-map accounts.json
maildepot merge backups --to mail --account-map accounts.json
```

The map is a JSON file. The first pattern that fits the path of a mailbox wins:

```json
{
  "*/outlook*.pst": "ali@acme.com",
  "*/backup-2019.zip!/*": "ali@acme.com"
}
```

- `!/` separates an archive from the file in it.
- `--keep-account-names` keeps the names from the paths.
- `--merge-aliases` makes one account of several addresses, when the mail shows that they belong to one
  person.

## Folders

- Well-known folders get one name: `Inbox`, `Sent`, `Drafts`, `Trash`, `Junk`, `Outbox` and
  `Archives`. So `Gesendete Elemente` and `Sent Items` become one folder.
- Outlook files say themselves which folder is which, in every language. Other folders are known by
  their names in English, German, Turkish and Russian.
- More names go into a JSON file such as `{"Envoyés": "Sent"}`, for `--folder-names`.
- `--keep-folder-names` renames nothing.
- An email that Thunderbird marked as deleted, but that is still in its file, goes to `Trash`.

## Gmail

A Gmail Takeout file holds all mail in one file. Each email goes to the folder of its labels:

1. trash, spam, drafts, sent mail and the inbox, in this order
2. else the first label of your own; `Work/2019` becomes a folder in a folder
3. else `Archives`

`--no-gmail-labels` keeps the file as one folder. The views `All Mail`, `Starred` and `Important` hold
mail that is in other folders too. Of these, only what is nowhere else is kept, in `Archives`.

## Duplicates

- **With a Message-ID:** two emails are the same when it is the same and the attachments are too.
- **Without one:** date, sender, subject, text and attachments must be the same.
- What mail programs change does not matter: read marks, line endings, encodings.
- **More text wins a place:** when a later copy has clearly more text, because the first was cut off,
  both stay, and `issues.csv` names them.

The first copy stays. Files with original emails, such as mbox and `.eml`, are read before Outlook
files. `scope` says where a copy counts:

| `scope` | An email comes once |
|---|---|
| `"folder"` | in each folder of an account; the default |
| `"account"` | in each account |
| `"all"` | in the whole tree |

## Damaged mail

- An email that cannot be read is listed in `issues.csv` with its place. The rest goes on.
- A mailbox that cannot be read is an [error at the end](library.md#when-something-fails).
- An email that was kept but lost something, such as an attachment that Outlook only linked to, is in
  `issues.csv` too.

`verify --deep` finds every email of every backup in the tree again, or names it.

## The tree

```text
mail/
  ali@acme.com/
    Inbox                 an mbox file
    Inbox.sbd/Projects    the folder Projects in Inbox
    Sent
  ali@gmail.com/
    Inbox
  _items/
    ali@acme.com/contacts/Contacts.vcf
  _maildepot/
    report.html           accounts, folders, years, senders, largest emails
    sources.csv           every backup, with its numbers
    duplicates.csv        every copy left out, and the one that stayed
    issues.csv            what is damaged or incomplete
    summary.json          the numbers of the last run
    state.sqlite          what was merged; needed to add mail and to verify
```

- **Thunderbird:** close it, and copy the folder of an account into `Mail/Local Folders` of its profile.
  Work with the copy, and the tree stays as it is.
- **An interrupted merge** goes on from its last checkpoint, which is saved every 1,000 items. What was
  written after it is cut off and written again.
- **The disk space** is about that of the mail without its duplicates. Mail from Outlook files grows by
  about a third.

## Contacts, calendars, tasks and notes

Outlook files hold more than mail. Ask for it with `include`, or `--include`:

| Kind | You get |
|---|---|
| `contacts` | vCard files, `.vcf` |
| `calendar` | iCalendar files, `.ics`, with repeated and changed appointments |
| `tasks` | iCalendar files, `.ics` |
| `notes` | one Markdown file per note |
| `other` | JSON lines: distribution lists, journal entries and the rest |

Thunderbird and most calendars import `.vcf` and `.ics` files. Each item comes once per account.

## Emails from Outlook files

Outlook does not keep emails as they were sent, but in pieces. maildepot puts them together again:

- Received mail has its original headers. For sent mail they are built from what Outlook knows.
- The plain text and the HTML text stay as they are. An RTF text without HTML is added as `body.rtf`.
- Every attachment stays byte for byte, with its name. Pictures in the text stay in their place.
- Signed mail (S/MIME) still has a valid signature.
- `X-Maildepot-Source` and `X-Maildepot-Folder` tell where the email came from.

## Limits

- An Outlook item attached to another one may lack its long texts and its own attachments, because the
  library that reads the files does not reach them. `issues.csv` names such emails.
- Attachments of appointments, and the answers of invited people, are not kept.
- Sent mail of an Exchange account may name people without an address.
- `.emlx` files keep large attachments in files beside them. These are not put back into the email;
  `issues.csv` names the email.
- Encrypted emails stay encrypted. They are merged like others, but their text cannot be searched.
- There is no export to PST.
