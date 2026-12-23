# Contributing

| [Overview](README.md) | [Library](docs/library.md) | [Command line](docs/command-line.md) | [Mail](docs/mail.md) | [Upload](docs/upload.md) | [Installation](docs/installation.md) | [API reference](docs/api-reference.md) |
|---|---|---|---|---|---|---|

## Set up

```bash
git clone https://github.com/dotzetazeta/maildepot.git
cd maildepot
pip install -e ".[dev,pdf,xhtml2pdf,browser,msg]"
```

## Check a change

```bash
black src tests
isort src tests
ruff check src tests
mypy src tests
pytest
```

1. Run these before you open a pull request. CI runs them on Windows, Linux and macOS.
2. Add a test for what you change. The tests write their own small mailboxes; `tests/helpers.py` has a
   stand-in for Outlook files and `tests/msg_files.py` writes `.msg` files.
3. Write it in `CHANGELOG.md` under *Unreleased*.
4. Change the pages in `docs/` in the same commit. `tests/test_docs.py` runs the examples in them,
   follows every link, and looks for every public name and option.

Two variables turn on more tests: `MAILDEPOT_TEST_PST_DIR` names a folder with real PST files, and
`MAILDEPOT_TEST_BROWSER` a browser such as `msedge`. Never commit real mail.

## Find your way in the code

All paths are in `src/maildepot`. Modules without an underscore are public.

| Path | What it does |
|---|---|
| `_mailboxes.py`, `_mail_tree.py`, `_mail_index.py`, `_searching.py`, `_email.py` | what a script uses: `Mailboxes`, `MailTree`, `MailIndex`, their `find()`, and `Email` |
| `_exporting.py`, `_missing.py`, `_account_choice.py`, `_settings.py` | `export()` and `save_attachments()`, `missing_from()`, `account=`, options they share |
| `_cli/` | the command line: `entry.py` starts it, and each command has a module |
| `_sources.py`, `_folders.py`, `_addresses.py` | find mailboxes, name folders and accounts |
| `_reading.py`, `_source_item.py`, `_parallel.py`, `_spool.py` | read the items of any mailbox, with several processes, and from archives |
| `_pst.py`, `_msg_file.py`, `_rtf.py`, `_properties.py`, `_named.py` | Outlook files and what is in them |
| `_mbox.py`, `_emlx.py` | mbox files and Apple Mail |
| `_mime.py`, `_text.py`, `_contacts.py`, `_calendar.py` | make emails, contacts and appointments from Outlook items |
| `_dedup.py`, `_checks.py` | tell whether two emails are the same, the second without building the email |
| `_merge/` | the merge: `run.py` does it, `state.py` remembers it, `changes.py` notices changes, `reports.py` writes the reports |
| `_verify.py`, `_find.py`, `_index.py`, `_export.py`, `_render.py`, `_probe.py` | what the commands `verify`, `find`, `index` and `scan --tree` do |
| `_upload.py`, `_oauth.py` | IMAP and the Microsoft sign-in |
| `_config.py`, `_values.py`, `_progress.py`, `_exceptions.py` | `maildepot.toml`, dates and sizes, meters, errors |
| `accounts.py`, `folders.py`, `formats.py` | helpers that other programs use too |

## Release

1. Set the version in `src/maildepot/_version.py`, and the date in `CHANGELOG.md`.
2. Publish a GitHub release with the tag `vX.Y.Z`. The workflow `publish.yml` uploads it to PyPI.
