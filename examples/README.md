# Examples

| File | What it is |
|------|------------|
| [`work-in-steps.ps1`](work-in-steps.ps1) | From backups to a clean mail tree, then search, export and upload, one step at a time, with every option on the command line |
| [`work-in-steps-with-config.ps1`](work-in-steps-with-config.ps1) | The same steps, with the paths and options in `maildepot.toml` |
| [`maildepot.toml`](maildepot.toml) | Every option of every command, with its default value and what it does |

The scripts are for PowerShell on Windows. Each step waits for Enter, so you can
read its output first, and each command also works on its own in any terminal
(on macOS and Linux, write `\` instead of PowerShell's `` ` `` at the end of a
continued line).

## The steps

1. `scan --tree`: which mailboxes there are, and their folders.
2. `scan --guess-addresses`: which account each mailbox belongs to.
3. `scan --write-account-map FILE`: write those guesses to a file to correct.
4. `merge --dry-run`: count what a merge would write.
5. `merge`: write the tree. Run again after an interruption or with more backups.
6. `verify --deep`: check the tree against the backups.
7. `index`, `find --index`: search instantly.
8. `find --export`: write what you found as eml, html, pdf, png and more.
9. `upload --dry-run`, `upload`: copy an account to a mail server.

## Using `maildepot.toml`

Put `maildepot.toml` in a work folder and run maildepot from there: it is read
by itself (or name one with `--config FILE`). Every option is in it. The lines
that are not commented out hold the values maildepot uses anyway, so the file
changes nothing until you edit it; the lines marked `CHANGE` hold paths to
replace. Remove the `#` in front of an option to use it.

Options typed on the command line win over the file, so the file holds what
stays the same and the command line what changes, such as `--dry-run` or a
search filter.
