# Work in steps with a maildepot.toml: the same steps as work-in-steps.ps1, with
# the paths and options kept in one file instead of on every command line.
#
# 1. Copy maildepot.toml and this script into a work folder, such as E:/MailWork.
# 2. Edit maildepot.toml: at least the lines marked CHANGE (sources, to, tree),
#    and any option you want for every run, such as include = "contacts,calendar"
#    in [merge] or renderer = "browser" in [find].
# 3. Open PowerShell in that folder and run:
#        powershell -ExecutionPolicy Bypass -File work-in-steps-with-config.ps1
#
# maildepot reads maildepot.toml from the current folder by itself. Anything
# typed on a command line still wins over the file, so one-off changes need no
# edit: `maildepot merge --dry-run` is a dry run of the configured merge.
#
# Each step waits for Enter; stop with Ctrl+C at any time. Nothing ever changes
# the backups themselves.

Set-Location -Path $PSScriptRoot

function Step($Title) {
    Write-Host ""
    Write-Host "=== $Title ===" -ForegroundColor Cyan
}

function Next {
    Read-Host "Press Enter for the next step (Ctrl+C stops)" | Out-Null
}

# 1. Mailboxes and their folders, from [scan] sources.
Step "1. Mailboxes and their folders"
maildepot scan --tree
Next

# 2. The guessed account addresses.
Step "2. Account addresses"
maildepot scan --guess-addresses
Next

# 3. Optional account map to correct. After editing it, set
#    account-map = "accounts.json" in [common] of maildepot.toml.
Step "3. Account map to edit"
maildepot scan --write-account-map accounts.json
Write-Host "Edit accounts.json and set account-map in maildepot.toml, then press Enter."
Next

# 4. Dry run of the merge in [merge]: counts only, writes nothing.
Step "4. Merge, dry run"
maildepot merge --dry-run
Next

# 5. The merge. Run it again after an interruption, or with more sources.
Step "5. Merge"
maildepot merge
Next

# 6. Check the tree in [verify].
Step "6. Verify"
maildepot verify --deep
Next

# 7. Build the index of [index], then search it. The filters could live in
#    [find] too; here they are typed, as they change from search to search.
Step "7. Index and search"
maildepot index
maildepot find --index maildepot-index.sqlite --from bank --after 2019 --limit 20
Next

# 8. Export with the format and renderer of [find].
Step "8. Export"
maildepot find --index maildepot-index.sqlite --from bank --after 2019 `
    --export E:/Found --with-attachments --dry-run
maildepot find --index maildepot-index.sqlite --from bank --after 2019 `
    --export E:/Found --with-attachments
Next

# 9. Upload with the server and login of [upload]. Set the password variable in
#    this window first when [upload] uses password-env:
#        $env:MAIL_PASSWORD = "abcd efgh ijkl mnop"
Step "9. Upload, dry run"
maildepot upload --dry-run
# maildepot upload
