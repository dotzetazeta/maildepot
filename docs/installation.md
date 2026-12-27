# Installation

| [Overview](../README.md) | [Library](library.md) | [Command line](command-line.md) | [Mail](mail.md) | [Online](online.md) | [Upload](upload.md) | **Installation** | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|---|

One command, and no Outlook needed.

- **Install:** [the package](#the-package) · [extras](#extras)
- **Help:** [when something is not found](#when-something-is-not-found) ·
  [damaged Outlook files](#damaged-outlook-files)

## The package

You need Python 3.10 or newer.

```bash
pip install maildepot
```

With all [extras](#extras), for PDF and PNG files, `.msg`, `.7z` and online accounts:

```bash
pip install "maildepot[pdf,browser,xhtml2pdf,msg,7z,online]"
pip install "maildepot[all]"  # the same, shorter
```

You get the Python package and the command `maildepot`. Two packages come with it:
[libpff-python](https://pypi.org/project/libpff-python/) reads Outlook files, so you do not need Outlook, and
[folder-crawler](https://pypi.org/project/folder-crawler/) goes through directories and archives.

If you only want the command, [pipx](https://pipx.pypa.io/) keeps it apart from your other packages. On newer
Linux systems, where `pip` refuses to install into the system's Python, this is the easy way:

```bash
pipx install maildepot
```

## Extras

Finding, merging, updating, checking, searching and uploading work without any extra. So does exporting as EML,
mbox, HTML, Markdown and text. You need these for PDF, PNG, `.msg` and `.7z` files, for saved passwords, and
for Microsoft accounts:

| Extra | Adds | You need it to |
|---|---|---|
| `pdf` | [fpdf2](https://pypi.org/project/fpdf2/) | export the text of emails as PDF |
| `browser` | [Playwright](https://pypi.org/project/playwright/) | export PDF and PNG files that look like the email on screen, made by your Edge or Chrome |
| `xhtml2pdf` | [xhtml2pdf](https://pypi.org/project/xhtml2pdf/), [pypdfium2](https://pypi.org/project/pypdfium2/) | export PDF files with the layout but without a browser, and PNG files |
| `msg` | [olefile](https://pypi.org/project/olefile/) | read `.msg` files, emails saved one by one from Outlook |
| `7z` | [py7zr](https://pypi.org/project/py7zr/) | look inside `.7z` files |
| `online` | [keyring](https://pypi.org/project/keyring/), [msal](https://pypi.org/project/msal/) | keep the passwords of [update](online.md) in the password store of your computer, and [sign in to Microsoft](online.md#sign-in-to-microsoft) |
| `all` | all of the above | not think about it |

The three for PDF also bring [pypdf](https://pypi.org/project/pypdf/), which joins emails into one PDF. Take
only what you need, for example:

```bash
pip install "maildepot[pdf,msg]"
```

Without Edge and Chrome, `playwright install chromium` gets a browser for `browser`.

## When something is not found

| Message | Do this |
|---|---|
| `maildepot` is not a command | run `python -m maildepot`, or add Python's `Scripts` directory to `PATH` |
| Outlook .msg files need the olefile package | install the extra `msg` |
| the Microsoft sign-in needs msal | install the extra `online` |
| a renderer needs another package | install the extra that the message names |
| not opened; `pip install "maildepot[7z]"` opens .7z files | install the extra `7z` |
| not opened; unpack it to look inside | unpack the `.rar` file, with 7-Zip for example, and scan the directory |
| a zip member uses a compression that cannot be read | unpack the zip file with 7-Zip |
| `cannot be listed` or `cannot be read`, on macOS | allow the terminal **Full Disk Access** in the system settings, see [Mail](mail.md#where-mail-programs-keep-them) |

## Damaged Outlook files

PST files break easily, and an old disk often has a broken one. maildepot names it with the reason, and
reads the others. What you can do:

1. When `scan` warns that the file is cut off, the copy is incomplete. Copy it again. What is left of it is
   still read.
2. Otherwise repair a copy with Outlook's Inbox Repair Tool, `scanpst.exe`. It comes with classic
   Outlook, but not with the new Outlook.
3. As a last resort, `readpst` of [libpst](https://www.five-ten-sg.com/libpst/) is more forgiving. On
   Linux or in WSL, `readpst -r -o OUT file.pst` writes mbox files that maildepot reads.
