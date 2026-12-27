# Online

| [Overview](../README.md) | [Library](library.md) | [Command line](command-line.md) | [Mail](mail.md) | **Online** | [Upload](upload.md) | [Installation](installation.md) | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|---|

New emails arrive every day, and most of them only in Gmail, iCloud or Microsoft 365. `update` brings them into the
mail home too. When they are safe there, `free-space` can delete them online, so that the account does not fill up.

- **Every week:** [update](#update) · [add Gmail or iCloud](#add-gmail-or-icloud) ·
  [begin with an online account](#begin-with-an-online-account) · [get an app password](#get-an-app-password) ·
  [run it by itself](#run-it-by-itself)
- **Microsoft 365 and Outlook.com:** [sign in](#sign-in-to-microsoft) · [register an app](#register-an-app)
- **Free space:** [see what can go](#see-what-can-go) · [check and edit the list](#check-and-edit-the-list) ·
  [delete](#delete) · [when an email is safe](#when-an-email-is-safe)
- **Know:** [the first download](#the-first-download) · [in Python](#in-python) ·
  [when something is wrong](#when-something-is-wrong)

What each command may do to your mail:

| Command | On your disks | Online | In the mail home |
|---|---|---|---|
| `update` | only reads | only reads | only adds |
| `free-space` | only reads | nothing, it reports | nothing |
| `free-space --delete`, `--delete-list` | only reads | moves emails to the trash, after you typed their number | nothing |

You need no old mail for this: [begin with an online account](#begin-with-an-online-account), and maildepot makes the
mail home. If you have old mail files, [merge](command-line.md#merge) them first, or keep the two apart.

## Update

The mail home remembers where its mail came from. So this is all:

```bash
maildepot update mail-home
```

You see one line for each place:

```text
D:/Thunderbird    12 new emails
emma@gmail.com    202 new emails
214 new emails; what was written is checked
```

- **On your disks** it searches the same directories again, with the same choice of files as the merge. Only
  files that are new or changed are read. A Takeout that you put there is found too.
- **Online** it downloads only emails that it has not seen before.
- **It never takes anything away.** Delete an email in Gmail or on the disk, and the mail home still has it.
- **Each email is kept once,** also when it came from an old Outlook file years ago. The rules are those of the
  first merge, see [Duplicates](mail.md#duplicates).
- **It checks what it wrote.** The exit status is 1 when something could not be read or is wrong, and 0 when
  all is well.

A new place to look at, such as another disk, is added once:

```bash
maildepot update mail-home --add-source phone
maildepot update mail-home --show-sources
```

`--remove-source phone` forgets it again. Its emails stay in the mail home. When a disk is not connected, its line
says `not there`, and the other places are updated all the same.

Was the mail home made with version 2.2 or older? It knows the mail files that it read, but not the directories
they were in. Add each directory once with `--add-source`, so that new files in it are found.

## Add Gmail or iCloud

1. Install the extra that keeps passwords safe: `pip install "maildepot[online]"`.
2. [Get an app password](#get-an-app-password).
3. Add the account. You are asked for the app password, and the first download starts.

```powershell
maildepot update mail-home --add-login emma@gmail.com
```

From now on, `maildepot update mail-home` includes this account and asks nothing.

- **The password** is kept in the password store of your computer: the Credential Manager of Windows, the
  Keychain of macOS, or the Secret Service of Linux. It is in no file of maildepot. Without the extra, each update
  asks for it.
- **Emails go to the account with this address** in the mail home. To choose another one, add
  `--account emma@example.com`.
- **Spam and trash** are not downloaded.
- **Gmail labels** become email folders, by the same rules as for a [Takeout](mail.md#gmail).
- **Nothing changes online.** Emails that you have not read stay unread.

The server and its port follow from the address for these providers:

| Provider | Addresses | Password |
|---|---|---|
| Gmail | `gmail.com`, `googlemail.com` | [an app password](#get-an-app-password) |
| iCloud | `icloud.com`, `me.com`, `mac.com` | [an app password](#get-an-app-password) |
| Yahoo, AOL | `yahoo.com`, `yahoo.fr` and other countries, `ymail.com`, `aol.com` | an app password |
| Yandex | `yandex.com`, `yandex.ru`, `ya.ru` and other countries | an app password; allow IMAP in the settings |
| Fastmail | `fastmail.com`, `fastmail.fm` | an app password |
| Proton Mail | `proton.me`, `protonmail.com`, `pm.me` | the password that Proton Mail Bridge shows; Bridge must be running |
| Outlook.com | `outlook.com`, `hotmail.com`, `live.com`, `msn.com` and other countries | none; you [sign in to Microsoft](#sign-in-to-microsoft) |
| Microsoft 365 | any address of a company or school | none; you [sign in to Microsoft](#sign-in-to-microsoft) |

For other providers that allow IMAP with a password, name the server, and the address if your login name is not one. A
company or school whose mail is at Google has the server `imap.gmail.com`.

```powershell
maildepot update mail-home --add-login emma@example.com --imap imap.example.com
maildepot update mail-home --add-login emma --imap imap.example.com --account emma@example.com
```

`--remove-login emma@gmail.com` forgets the account and its password. Its emails stay in the mail home.

## Begin with an online account

The directory does not have to exist. The first account makes a mail home there:

```powershell
maildepot update online-home --add-login emma@gmail.com
```

In Python, the same is:

```python
from maildepot import MailHome

online = MailHome("online-home")
online.add_login("emma@gmail.com", "app password")
online.update()
```

- **Nothing of yours is touched.** The directory must be new or empty. If it has other files, maildepot stops.
- **When the login fails, no mail home is made.**
- Before `update` there are no emails in it, so make a search index after it.

You can keep one mail home for old mail and one for online mail, and make one of both when you need it:

```python
from maildepot import MailData
from maildepot import MailHome

MailData("mail-home", "online-home").merge("all-mail")

MailHome("online-home").update()  # later: first the new emails from online,
MailHome("all-mail").update()  # then what is new in the two mail homes
```

The accounts and email folders stay as they are in the two, and each email is kept once in each email folder. Only the
mail home with the login knows what is online, so use `free-space` there.

## Sign in to Microsoft

Microsoft 365 and Outlook.com accept no passwords from mail programs. You sign in on a page of Microsoft instead, and
for that Microsoft wants to know which app is asking. So you register one, once, and get an ID for it.

**This part is new and was not tried with a real Microsoft account,** only with a stand-in in the tests. Begin with
`update`, which only reads online. If something fails, please
[report it](https://github.com/dotzetazeta/maildepot/issues) with the message, but without your address and IDs.

1. Install the extra: `pip install "maildepot[online]"`.
2. [Register an app](#register-an-app) and copy its client ID. In an office, the administrator does this once for
   everybody.
3. Add the account, with this ID:

```powershell
maildepot update mail-home --add-login emma@company.example --oauth2 microsoft --oauth2-client-id 11111111-2222-3333-4444-555555555555
```

4. maildepot shows a short code. Open https://microsoft.com/devicelogin on any device, enter the code, and sign in as
   usual. The first download starts.

From now on, `maildepot update mail-home` and `free-space` include this account and ask nothing.

- **No code, please:** many organizations block sign-ins with a code. Add `--oauth2-browser`, and the page of Microsoft
  opens in the browser of this computer instead.
- **For an Outlook.com, Hotmail or Live address,** add `--oauth2-tenant consumers`. If the app was registered for one
  organization only, give the ID or the domain of that organization there.
- **How long it lasts:** each run renews the sign-in. You have to sign in again when you did not run maildepot for
  90 days, when your password changed, or when the administrator ends it. Then run the command with `--add-login`
  again. A scheduled run does not wait for you; it reports the account as failed and updates the others.
- **Where it is kept:** in the password store of your computer. `--oauth2-cache FILE` keeps it in a file instead, for a
  server for example. Whoever has this file can read your mail, so keep it private, and use one for each person.
- **What is left out:** spam and trash as always, and the calendar, contacts, tasks and notes, which Microsoft also shows
  as email folders.

In Python:

```python
from maildepot import MailHome
from maildepot import MicrosoftLogin

home = MailHome("mail-home")
login = MicrosoftLogin("11111111-2222-3333-4444-555555555555", browser=True)
home.add_login("emma@company.example", token=login)  # once; a browser opens
home.update()
```

`tenant="consumers"` is for Outlook.com, and `cache="token.json"` keeps the sign-in in a file. Without `browser=True`,
the code is printed.

**Is a personal Outlook.com account refused** with *User is authenticated but not connected*? Then the sign-in worked, but
Microsoft does not open the mailbox. First check that IMAP is on, in Outlook.com under **Settings > Mail > Forwarding
and IMAP**. Some accounts are refused all the same. In that case, export the mail in Outlook.com under **Settings >
General > Privacy and data > Export mailbox**, and put the file into a directory that `update` looks at.

## Register an app

This needs Microsoft 365 or an Azure subscription. In an organization, an administrator can do it.

1. Open https://entra.microsoft.com, then **App registrations > New registration**.
2. Name it, such as `maildepot`. Under **Supported account types**, choose who will sign in; for Outlook.com, the choice
   with **personal Microsoft accounts**.
3. Copy the **Application (client) ID**.
4. Under **Authentication**, set **Allow public client flows** to **Yes**.
5. For `--oauth2-browser`, add a platform there too: **Mobile and desktop applications**, with the redirect URI
   `http://localhost`.
6. Under **API permissions > Add a permission > APIs my organization uses**, choose **Office 365 Exchange Online**,
   **Delegated permissions**, **IMAP.AccessAsUser.All**. In most organizations, an administrator has to grant it before
   anybody can sign in.
7. IMAP must be on for each mailbox. The administrator sees that in the Exchange admin center.

The app can only read and change the mail of the person who signs in, not that of others.

## Get an app password

An app password is a long password for one program. You can delete it at any time, and your real password stays with
you.

**Gmail**

1. Turn on [2-Step Verification](https://myaccount.google.com/signinoptions/two-step-verification), if it is off.
2. Open https://myaccount.google.com/apppasswords, type a name such as `maildepot`, and choose **Create**.
3. Copy the 16 letters. Google shows them only once.
4. In Gmail, open **Settings > See all settings > Labels** and see that **Show in IMAP** is on for **All Mail**.
   Under **Forwarding and POP/IMAP**, **Do not limit the number of messages in an IMAP folder** must be chosen.
   Otherwise maildepot sees only a part of your mail.

Some accounts of companies and schools do not allow app passwords. Ask the administrator, or put a
[Takeout](https://takeout.google.com) into a directory that `update` looks at.

**iCloud**

1. Open https://account.apple.com and sign in.
2. Under **Sign-In and Security**, choose **App-Specific Passwords**, then **+**.
3. Type a name such as `maildepot`, and copy the password.

If iCloud refuses the login with the whole address, use the part before the `@`:

```powershell
maildepot update mail-home --add-login emma --imap imap.mail.me.com --account emma@icloud.com
```

Google and Apple cancel these passwords when you change the password of the account. Then get a new one, and run the
command with `--add-login` again.

## The first download

A full Gmail account takes days. Google stops an account for a while when a program downloads too much in one day, so
maildepot takes at most 2 GB in 24 hours from Gmail. The rest waits, and each run goes on:

```text
emma@gmail.com    21,480 new emails, 63,122 wait for the next run (daily limit)
```

- **Faster: begin with a Takeout.** [Export your mail](https://takeout.google.com), and merge the file. The emails
  are still downloaded, but they are already in the mail home, so it can be used at once.
- `--max-per-day 1G` changes the limit. `--local-only` leaves the online accounts out this time.
- An interrupted download goes on where it stopped.

## Run it by itself

maildepot has no program that runs in the background. Your system can start `update` for you.

**Windows**

In PowerShell, this makes a task that runs every Sunday at noon and writes what happened to a file:

```powershell
schtasks /Create /TN "maildepot update" /SC WEEKLY /D SUN /ST 12:00 /TR 'cmd /c maildepot update E:\MailHome >> E:\maildepot-update.txt 2>&1'
schtasks /Run /TN "maildepot update"
```

1. Run `maildepot update` once by hand first, so that the password is saved.
2. The second line starts the task now, to try it. Then look into `E:\maildepot-update.txt`.
3. Open **Task Scheduler** from the Start menu and find `maildepot update`. **Last Run Result** is `0x0` when all is
   well, and `0x1` when something needs a look.
4. In its **Properties**, under **Settings**, tick **Run task as soon as possible after a scheduled start is
   missed**. Then it also runs when the computer was off on Sunday.

If the file says that `maildepot` is not recognized, use its full path in the task. `where.exe maildepot` shows it.

**macOS and Linux**

This line in `crontab -e` does the same:

```text
0 12 * * 0  maildepot update "$HOME/mail-home" >> "$HOME/maildepot-update.txt" 2>&1
```

On Linux, the password store is locked until you log in. For a server, name an environment variable that holds the
password instead, with `--password-env EMMA_PASSWORD` when you add the login.

## See what can go

First look, without any risk. This only reports:

```powershell
maildepot free-space E:/MailHome --before 2020
```

```text
emma@gmail.com: 3,120 emails, 6.4 GB, are safe in the mail home
14 stay online: it is starred
2 stay online: the mail home does not have it
they are listed in E:/MailHome/_maildepot/kept-online.csv
```

It takes the same [filters](command-line.md#filters) as `find`, with the same meaning. A few that help:

```powershell
maildepot free-space E:/MailHome --min-size 10M
maildepot free-space E:/MailHome --from newsletter --before 2024
maildepot free-space E:/MailHome --folder Travel --read
maildepot free-space E:/MailHome --account emma@gmail.com --has-attachments --before 2022-07
```

- The email folder, the size, and whether an email was read are taken from the online account.
- maildepot reads the mail files here to be sure. In a test, that took a minute for each GB of emails with much text;
  emails with large attachments are faster. `--folder`, `--account` and `--min-size` make it shorter, and a list that
  you made does too.
- Emails that arrived after the last `update` are counted, but cannot go. Run `update` first.
- To read the emails themselves, use `find` with the same filters.

## Check and edit the list

Three thousand emails are too many to trust a number. Write them to a list, and look:

```powershell
maildepot free-space E:/MailHome --before 2020 --write-list old.csv
```

The file has one row for each email, and opens in Excel or any editor:

| action | date | from | subject | account | folder | size | attachments | id |
|---|---|---|---|---|---|---|---|---|
| delete | 2019-03-05 10:00 | Grace Miller | Photos | emma@gmail.com | Inbox | 8120411 | beach.jpg | id-1-17-9f2c61d0a4b8 |
| keep | 2019-04-11 08:30 | Bank | Your contract | emma@gmail.com | Inbox | 240120 | contract.pdf | id-1-18-52d7e0c3f961 |

**To keep an email online, change `delete` to `keep` in its row, or remove the row.** Save the file as CSV. Then:

```powershell
maildepot free-space E:/MailHome --delete-list old.csv
```

Only the rows that still say `delete` go, after the question below.

- **The list can only make the deletion smaller.** A row that you add by hand, a changed ID, or another word in the
  column `action` stops the command before anything is deleted.
- **Rows that Excel hides with a filter are still in the file.** Write `keep` into them, or remove them.
- A file that exists is never overwritten.

## Delete

If you need no list of your own, go straight on with `--delete`. It writes the list too, and waits:

```powershell
maildepot free-space E:/MailHome --before 2020 --delete
```

```text
the list of the 3,120 emails: E:/MailHome/_maildepot/free-space-1.csv

After this, the mail home is the only copy. With --second-copy DIR, a copy on another disk is checked too.
In Gmail, an email in the trash is gone from all its labels.
Type 3120 to move them to the trash online, or press Enter to stop and look at E:/MailHome/_maildepot/free-space-1.csv:
```

What protects you:

- **Nothing is deleted without the number.** You type it yourself, and no option skips that. So a scheduled run or a
  configuration file cannot delete anything.
- **`--delete` needs a filter,** such as `--before 2020`, so that a whole account is never emptied by accident.
- **Each email is checked again** just before it goes. If it changed online, or its mail file changed here, it stays.
- **Emails go to the trash, not away for good.** Gmail and iCloud keep them there for 30 days, and you can put them
  back. With Microsoft 365, your organization decides how long. maildepot never empties the trash. The space is free when
  the trash is emptied, by you or by the provider.
- **Starred emails stay online,** unless you add `--include-starred`. Drafts always stay.
- **A log** names every email that was moved: `_maildepot/moved-to-trash.csv` in the mail home.
- **Interrupted?** Run the same command again for the rest.

**Think of the second copy.** When the trash is emptied, the mail home may be the only place that has these emails, and
disks break. Copy the mail home to another disk, and let maildepot check that copy too:

```powershell
maildepot free-space E:/MailHome --before 2020 --delete --second-copy F:/MailHome
```

Then only emails that both hold can go. Try it with a few emails that you don't need, and look at the trash
online, before you delete thousands.

## When an email is safe

All of this must be true, and it is checked in each run:

1. `update` downloaded the whole email, not only its headers.
2. A mail file of the mail home holds this email, with the same attachments and no less text. maildepot reads the mail
   file for this, and does not rely on what it remembers.
3. That mail file could be read to its end, and has as many emails as the last merge wrote into it.
4. The email is not marked as deleted in Thunderbird, which would drop it the next time it compacts the folder.

If one is not true, the email stays online. `_maildepot/kept-online.csv` names it with the reason, and the others are
not held up.

## In Python

```python
from maildepot import MailHome

home = MailHome("mail-home")
home.add_login("emma@gmail.com", "app password")  # once; later runs take the saved password
report = home.update()
for source in report.sources:
    print(source.name, source.added, source.waiting)

plan = home.free_space(before="2020", second_copy="second-home")  # deletes nothing
print(len(plan.emails), "emails,", plan.size, "bytes")
plan.emails = [email for email in plan.emails if "contract" not in email.subject]
print(home.move_to_trash(plan), "are in the trash now")
```

To check the emails in Excel first, write [the same list](#check-and-edit-the-list) as the command does:

```python
from maildepot import MailHome

home = MailHome("mail-home")
plan = home.free_space(sender="notifications@github.com")
home.write_list(plan, "old.csv")
```

Change `delete` to `keep` for what should stay online, save the file, and give it back:

```python
from maildepot import MailHome

home = MailHome("mail-home")
plan = home.free_space(delete_list="old.csv")  # deletes nothing either
print(len(plan.emails), "can go,", len(plan.kept), "stay")
home.move_to_trash(plan)
```

- `free_space()` checks the emails of the list again. Those that are not safe any more are in `plan.kept`, with the
  reason.
- It takes no filters together with `delete_list`. If you gave `include_starred` or `second_copy` for the first plan,
  give them again.
- The file is the same for the command and for Python: write it with one, and use it with the other.

`move_to_trash()` checks each email again, as the command does, but it asks no question. Your program decides.
[API reference](api-reference.md#mailhome) has all arguments.

## When something is wrong

| Message | Do this |
|---|---|
| login failed | use an app password, not your normal one; after a change of the account's password, get a new one |
| no password is saved for it | run `update` with `--add-login` again, and install the extra `online` |
| there is no sign-in to Microsoft that still works | run `update` with `--add-login` and `--oauth2 microsoft` again |
| Microsoft refuses the sign-in | the text in brackets says what to change, often in the [app](#register-an-app); try `--oauth2-browser` |
| Gmail does not show All Mail | see step 4 for [Gmail](#get-an-app-password) |
| not there; connect the disk | connect it, or forget the place with `--remove-source` |
| the connection was lost | run the same command again; it goes on |
| changed since the last merge | a mail program changed the mail home; run `update --accept-changes`, then try again. Emails that are gone from the mail home are downloaded again |
| 3 emails cannot be read | the server did not send them; each `update` asks for them again, and they stay online |
