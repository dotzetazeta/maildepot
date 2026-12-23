# Installation

| [Overview](../README.md) | [Library](library.md) | [Command line](command-line.md) | [Mail](mail.md) | [Upload](upload.md) | **Installation** | [API reference](api-reference.md) |
|---|---|---|---|---|---|---|

- **Install:** [the package](#the-package) · [extras](#extras)
- **Help:** [when something is not found](#when-something-is-not-found) ·
  [damaged Outlook files](#damaged-outlook-files)

## The package

You need Python 3.10 or newer.

```bash
pip install maildepot
```

This installs the package and the command `maildepot`, with
[folder-crawler](https://pypi.org/project/folder-crawler/) and
[libpff-python](https://pypi.org/project/libpff-python/), which reads Outlook files. You do not need
Outlook.

If you only want the command, [pipx](https://pipx.pypa.io/) keeps it apart from your other packages:

```bash
pipx install maildepot
```

## Extras

| Extra | Adds | You need it to |
|---|---|---|
| `pdf` | [fpdf2](https://pypi.org/project/fpdf2/) | export the text of emails as PDF |
| `browser` | [Playwright](https://pypi.org/project/playwright/) | export PDF and PNG files that look like the email on screen, made by your Edge or Chrome |
| `xhtml2pdf` | [xhtml2pdf](https://pypi.org/project/xhtml2pdf/), [pypdfium2](https://pypi.org/project/pypdfium2/) | export PDF files with the layout but without a browser, and PNG files |
| `msg` | [olefile](https://pypi.org/project/olefile/) | read `.msg` files, emails saved one by one from Outlook |

```bash
pip install "maildepot[pdf,msg]"
```

Without Edge and Chrome, `playwright install chromium` gets a browser for `browser`.

## When something is not found

| Message | Do this |
|---|---|
| `maildepot` is not a command | run `python -m maildepot`, or add Python's `Scripts` folder to `PATH` |
| Outlook .msg files need the olefile package | install the extra `msg` |
| a renderer needs another package | install the extra that the message names |
| not opened, unpack it to look inside | unpack the `.7z` or `.rar` file with 7-Zip, and name its folder |
| a zip member uses a compression that cannot be read | unpack the zip file with 7-Zip |

## Damaged Outlook files

A PST file that cannot be opened is named with the reason, and the others are still read.

1. When the message says that the file is cut off, the copy is incomplete. Copy it again.
2. Otherwise repair a copy with Outlook's Inbox Repair Tool, `scanpst.exe`. It comes with classic
   Outlook, but not with the new Outlook.
3. As a last resort, `readpst` of [libpst](https://www.five-ten-sg.com/libpst/) is more forgiving. On
   Linux or in WSL, `readpst -r -o OUT file.pst` writes mbox files that maildepot reads.
