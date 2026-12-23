# Upload

| [Overview](../README.md) | [Library](library.md) | [Command line](command-line.md) | [Mail](mail.md) | **Upload** | [Installation](installation.md) | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|

Copy the mail of one account to an IMAP server.

- **Start:** [first steps](#first-steps) · [providers](#providers) · [the password](#the-password)
- **Microsoft:** [sign in](#microsoft) · [register an app](#register-an-app)
- **Know:** [folders](#folders) · [when it stops](#when-it-stops)

## First steps

Begin with a dry run. It logs in and shows where each folder goes:

```powershell
maildepot upload mail --account ali@acme.com --imap imap.gmail.com --user ali@gmail.com --dry-run
maildepot upload mail --account ali@acme.com --imap imap.gmail.com --user ali@gmail.com
```

```python
from maildepot import MailTree
from maildepot import Mailboxes

Mailboxes("backups").merge("mail")
tree = MailTree("mail")
print(tree.accounts)
plan = tree.upload(
    "imap.gmail.com", "ali@gmail.com", "app password", account="ali@acme.com", dry_run=True
)
print(plan.folders)
report = tree.upload("imap.gmail.com", "ali@gmail.com", "app password", account="ali@acme.com")
print(report.uploaded, "sent;", report.already, "sent before;", report.failures)
```

`--folder Inbox`, or `folders="Inbox"`, uploads only this folder and what is below it.

## Providers

| Provider | Server | Log in with |
|---|---|---|
| Gmail | `imap.gmail.com` | an app password; two-step verification must be on |
| Outlook.com, Microsoft 365 | `outlook.office365.com` | the [Microsoft sign-in](#microsoft); passwords are refused |
| Yandex | `imap.yandex.com` | an app password; IMAP must be allowed in the settings |
| iCloud | `imap.mail.me.com` | an app-specific password |

## The password

Without an option, `maildepot upload` asks for the password and shows nothing while you type. To run it
without a question, put the password in an environment variable and name it with
`--password-env MAIL_PASSWORD`. Set it in the same window:

| Shell | Command |
|---|---|
| PowerShell | `$env:MAIL_PASSWORD = "..."` |
| Command Prompt | `set MAIL_PASSWORD=...` |
| macOS, Linux | `export MAIL_PASSWORD=...` |

## Microsoft

Outlook.com and Microsoft 365 want a sign-in in the browser. You need the ID of an app, which you
[register once](#register-an-app).

```powershell
maildepot upload mail --imap outlook.office365.com --user ali@acme.com --oauth2 microsoft --oauth2-client-id 11111111-2222-3333-4444-555555555555 --oauth2-cache token.json --dry-run
```

1. maildepot shows a short code.
2. Open https://microsoft.com/devicelogin, enter the code, and sign in as usual.
3. The upload starts. When the sign-in runs out, it is renewed.

`--oauth2-cache` keeps the sign-in for the next run. Whoever has this file can read your mail.
For an Outlook.com, Hotmail or Live address, add `--oauth2-tenant consumers`.

```python
from maildepot import MicrosoftLogin

login = MicrosoftLogin(
    "11111111-2222-3333-4444-555555555555", tenant="common", cache="token.json"
)
# MailTree("mail").upload("outlook.office365.com", "ali@acme.com", token=login)
```

Do you have a token from elsewhere? Give it as `token="..."`, or on the command line in a variable that
`--oauth2-token-env` names.

## Register an app

An administrator can do this for an organization. For Outlook.com, a free Azure account is enough.

1. Open https://entra.microsoft.com, then **Applications > App registrations > New registration**.
2. Name it, such as `maildepot`. Under **Supported account types**, choose who will upload; for
   Outlook.com, the choice with **personal Microsoft accounts**. A redirect URI is not needed.
3. Copy the **Application (client) ID**.
4. Under **Authentication**, set **Allow public client flows** to **Yes**.
5. Under **API permissions > Add a permission > APIs my organization uses**, choose **Office 365
   Exchange Online**, **Delegated permissions**, **IMAP.AccessAsUser.All**. An administrator may have to
   grant it.
6. IMAP must be on for the mailbox. In Outlook.com it is under **Settings > Mail > Forwarding and
   IMAP**.

## Folders

- `Inbox`, `Sent`, `Drafts`, `Trash`, `Junk` and `Archives` go to the folders the server has for them,
  whatever their names are. Other folders are made.
- `--folder-prefix "Old mail"`, or `folder_prefix=`, puts the other folders below one of that name.
- Emails keep their date and whether they were read. Contacts and calendars are not uploaded.

## When it stops

Run the same command again. What the server took is remembered in
`mail/_maildepot/upload-state.sqlite`, so nothing is sent twice. That also helps when a provider allows
only so much per day. An email the server refuses, because it is too large for example, is listed, and
the others go on.
