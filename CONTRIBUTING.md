# Contributing

| [Overview](README.md) | [Library](docs/library.md) | [Command line](docs/command-line.md) | [Mail](docs/mail.md) | [Online](docs/online.md) | [Upload](docs/upload.md) | [Installation](docs/installation.md) | [API reference](docs/api-reference.md) |
|---|---|---|---|---|---|---|---|

## Set up

```bash
git clone https://github.com/dotzetazeta/maildepot.git
cd maildepot
pip install -e ".[dev,all]"
```

## Check a change

```bash
black src tests
isort src tests
ruff check src tests
mypy src tests
pytest
pytest --cov=src/maildepot --cov-report=term-missing --cov-report=html
```

1. Run these before you open a pull request. CI runs them on Windows, Linux and macOS.
2. Add a test for what you change. The tests write their own small mail files; `tests/helpers.py` has a
   stand-in for Outlook files and `tests/msg_files.py` writes `.msg` files.
3. Write it in `CHANGELOG.md` under *Unreleased*.
4. Change the pages in `docs/` in the same commit. `tests/test_docs.py` runs the examples in them,
   follows every link, and looks for every public name and option.

Two variables turn on more tests: `MAILDEPOT_TEST_PST_DIR` names a folder with real PST files, and
`MAILDEPOT_TEST_BROWSER` a browser such as `msedge`. Never commit real mail.

## Find your way in the code

All paths are in `src/maildepot`. Names without an underscore are public.

**Start with `_mail_data.py`.** `MailData` is what a script uses first, and each of its methods leads to
one of the folders below. `_mail_home.py` and `_mail_lite.py` do the same for a mail home and for an index.

Each task has a folder, named like the commands:

| Folder | What it does | Open first |
|---|---|---|
| `_cli/` | the command line, one file per command | `entry.py` |
| `_scan/` | find the mail files in directories and archives | `find.py` |
| `_collect/` | copy or move them to one directory | `collect.py` |
| `_merge/` | merge them into one mail home, and verify it | `run.py` |
| `_update/` | add what is new later, from disks and online accounts | `update.py` |
| `_free_space/` | delete online what the mail home holds | `plan.py` |
| `_search/` | `find`, `index`, `missing` | `find.py` |
| `_export/` | save emails and attachments | `export.py` |
| `_upload/` | send a mail home to a mail server | `upload.py` |

The tasks are built on these:

| Folder | What it does | Open first |
|---|---|---|
| `_server/` | talk to a mail server | `imap.py` |
| `_reading/` | read any mail file, email by email | `reader.py` |
| `_owners/` | work out whose mail it is | `guess.py` |
| `_outlook/` | Outlook files and what is in them | `pst.py` |
| `_messages/` | one email: text, headers, mbox files, duplicates | `text.py` |
| `_common/` | sizes and dates, progress, comparing names | `values.py` |

The `__init__.py` of a folder names every file in it. `accounts.py`, `folders.py` and `formats.py` are small
public modules for other programs.

A folder uses only the folders below it, in this order from top to bottom:

```text
_cli      _mail_data.py  _mail_home.py  _mail_lite.py
_export
_free_space
_update
_upload
_server
_search   _merge
_owners
_reading
_outlook
_collect
_scan
_messages
_common
```

`tests/test_structure.py` checks this order, and that a new file goes into a folder. The tests have the same
folders: what `_merge/changes.py` does is tested in `tests/merge/test_changes.py`.

## Release

1. Set the version in `src/maildepot/_version.py`, and the date in `CHANGELOG.md`.
2. Publish a GitHub release with the tag `vX.Y.Z`. The workflow `publish.yml` uploads it to PyPI.
