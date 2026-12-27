# Upload

| [Overview](../README.md) | [Library](library.md) | [Command line](command-line.md) | [Mail](mail.md) | [Online](online.md) | **Upload** | [Installation](installation.md) | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|---|

Your old mail is in one place now, but only on this computer. An upload copies it to a mail server, and then
it is in Gmail, in Outlook and on your phone.

- **Do it:** [first steps](#first-steps) · [providers](#providers) · [the password](#the-password) ·
  [several accounts](#several-accounts)
- **Microsoft:** [sign in](#microsoft) · [register an app](online.md#register-an-app)
- **Know:** [email folders](#email-folders) · [everything into one folder](#everything-into-one-folder) ·
  [when it stops](#when-it-stops) · [check the result](#check-the-result)

Before you start:

- One run uploads the accounts you name with `--account`, to one login. To give each account a login of its
  own, see [several accounts](#several-accounts).
- The server must allow **IMAP**, and most providers want an **app password**, not your normal one.
- **The mail home remembers what it sent.** Upload from the same mail home each time. From a new one, or
  without `_maildepot/upload-state.sqlite`, every email is sent again and you have it twice on the server.

## First steps

Begin with a dry run. It logs in and shows where each email folder goes, but sends nothing:

```powershell
maildepot upload mail-home --account emma@example.com --user you@gmail.com --dry-run
```

You see something like this:

```text
[folder] Inbox -> INBOX
[folder] Projects/2024 -> Projects/2024
[folder] Sent -> [Gmail]/Sent Mail
emma@example.com: 412 emails would be uploaded (38.2 MB), 0 sent before, 0 refused
```

Try one small email folder first, look at it in your mail program, and then send the rest:

```powershell
maildepot upload mail-home --account emma@example.com --folder Projects --user you@gmail.com
maildepot upload mail-home --account emma@example.com --user you@gmail.com
```

In Python:

```python
from maildepot import MailHome

home = MailHome("mail-home")
print(home.accounts)
plan = home.upload(
    user="you@gmail.com", password="app password", account="emma@example.com", dry_run=True
)
print(plan.folders)
report = home.upload(user="you@gmail.com", password="app password", account="emma@example.com")
print(report.uploaded, "sent;", report.already, "sent before;", report.failures)
```

## Providers

For an address of these providers, such as `you@gmail.com`, maildepot knows the server. If your address has another
domain, as at a company, name the server with `--imap`.

| Provider | Server | Log in with |
|---|---|---|
| Gmail | `imap.gmail.com` | an app password; two-step verification must be on |
| Outlook.com, Microsoft 365 | `outlook.office365.com` | the [Microsoft sign-in](#microsoft); passwords are refused |
| iCloud | `imap.mail.me.com` | an app-specific password |
| Fastmail | `imap.fastmail.com` | an app password; the Basic plan has no IMAP |
| Yandex | `imap.yandex.com` | an app password; IMAP must be allowed in the settings |
| Yahoo | `imap.mail.yahoo.com` | an app password |
| AOL | `imap.aol.com` | an app password |
| Proton Mail | `127.0.0.1`, port 1143, `starttls` | the password that Proton Mail Bridge shows; Bridge must be running |
| your own server | its name | your password; `--security starttls` if it wants that |

## The password

Without an option, `maildepot upload` asks for the password and shows nothing while you type. For a script,
put it into an environment variable and name the variable with `--password-env MAIL_PASSWORD`. Set it in the
same window:

| Shell | Command |
|---|---|
| PowerShell | `$env:MAIL_PASSWORD = "..."` |
| Command Prompt | `set MAIL_PASSWORD=...` |
| macOS, Linux | `export MAIL_PASSWORD=...` |

## Several accounts

Put them into a CSV file, one line for each account. It has no passwords in it, only the names of the
environment variables that have them:

```text
account,user,password-env
emma@example.com,emma@company.example,EMMA_PASSWORD
daniel@example.com,daniel@company.example,DANIEL_PASSWORD
```

```powershell
maildepot upload mail-home --imap imap.company.example --logins logins.csv --dry-run
maildepot upload mail-home --imap imap.company.example --logins logins.csv
```

- When `password-env` is empty, you are asked for that password before the first upload starts.
- If one login is refused, the others go on. The exit status is 1.
- `--account emma@example.com` takes only this line of the file.
- Every account goes to the same server. `--logins` works with passwords, not with the Microsoft sign-in.

Or should several accounts end up in **one** login, such as an archive? Then repeat `--account`:

```powershell
maildepot upload mail-home --account emma@example.com --account daniel@example.com --imap imap.company.example --user archive
```

Their emails share `Inbox`, `Sent` and the others there. An email that both have in the same email folder is
sent once.

In Python, call `upload()` once for each account:

```python
from maildepot import MailHome

home = MailHome("mail-home")
passwords = {"emma@example.com": "one app password"}  # from your password manager
for account, password in passwords.items():
    report = home.upload("imap.company.example", account, password, account=account)
    print(account, report.uploaded, "sent;", report.failed, "refused")
```

## Microsoft

Microsoft takes no passwords for IMAP. You sign in on a page of Microsoft instead, with the ID of an app that you
[register once](online.md#register-an-app). It needs the extra: `pip install "maildepot[online]"`.
It was [not tried with a real Microsoft account](online.md#sign-in-to-microsoft) yet, so begin with `--dry-run`.

```powershell
maildepot upload mail-home --user emma@example.com --oauth2 microsoft --oauth2-client-id 11111111-2222-3333-4444-555555555555 --oauth2-cache token.json --dry-run
```

1. maildepot shows a short code. With `--oauth2-browser`, the page opens on this computer, and there is no code.
2. Open https://microsoft.com/devicelogin, enter the code, and sign in as usual.
3. The upload starts. When a long upload outlasts the sign-in, it is renewed.

- `--oauth2-cache` keeps the sign-in in a file for the next run. Without it, you sign in at each run. Whoever has this
  file can read your mail.
- For an Outlook.com, Hotmail or Live address, add `--oauth2-tenant consumers`.
- [Sign in to Microsoft](online.md#sign-in-to-microsoft) has more, also for when it is refused.

```python
from maildepot import MailHome
from maildepot import MicrosoftLogin

login = MicrosoftLogin("11111111-2222-3333-4444-555555555555", cache="token.json")
MailHome("mail-home").upload(user="emma@example.com", token=login, account="emma@example.com")
```

Do you have a token from elsewhere? Give it as `token="..."`, or on the command line in a variable that
`--oauth2-token-env` names.

## Email folders

- `Inbox`, `Sent`, `Drafts`, `Trash`, `Junk` and `Archives` go to the email folders the server has for them,
  whatever they are called there. All others are made.
- `--folder-prefix "Old mail"`, or `folder_prefix=`, puts the others inside one of that name, so that they
  don't mix with what you have. `Inbox`, `Sent` and the like stay outside of it.
- `--folder Inbox`, or `folders="Inbox"`, uploads only this email folder and those inside it.
- When the server has a folder with the same name in other letters, such as `projects`, the emails go there.
- Emails keep their date, and whether they were read. Contacts and calendars are not uploaded.

### Everything into one folder

`--to-folder` puts all emails into a single email folder of the server, also those from `Inbox` and `Sent`. That is
useful for a mail home that holds only one kind of email, such as the notifications of GitHub:

```powershell
maildepot upload github-home --user you@gmail.com --to-folder GitHub
```

```python
from maildepot import MailHome

home = MailHome("mail-home")
home.upload(
    user="you@gmail.com", password="app password", account="emma@example.com", to_folder="GitHub"
)
```

- The folder is made if it is not there. `/` puts it inside another one: `Projects/GitHub`.
- `Inbox`, `Sent`, `Drafts`, `Trash`, `Junk` and `Archives` mean the server's own ones here too.
- An email that is in several email folders of the account is sent once.
- With `--folder`, only these email folders go there.
- It does not go together with `--folder-prefix`.

## When it stops

Large uploads stop. The connection breaks, or the provider allows only so much per day. Run the same command
again: what the server took is in `mail-home/_maildepot/upload-state.sqlite`, and is not sent twice.

An email the server refuses, because it is too large for example, is listed, and the others go on.

## Check the result

Is all of it there? `missing` can tell, when you have the server's mail on disk, as in the profile of a
Thunderbird that downloaded everything, or as the maildirs of your own server:

```powershell
maildepot missing mail-home/emma@example.com --from /var/vmail/emma
```
