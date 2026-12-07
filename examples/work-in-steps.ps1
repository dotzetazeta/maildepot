# Work in steps, everything on the command line (no maildepot.toml).
#
# From old backups to one clean mail tree, then search, export and upload it.
# Each step waits for Enter, so you can read its output before going on; stop
# with Ctrl+C at any time. Nothing ever changes the backups themselves.
#
# Run it in PowerShell:   powershell -ExecutionPolicy Bypass -File work-in-steps.ps1
# or copy the commands one by one into a terminal.
#
# Change these four paths first.
$Backups = "D:/Backups"      # where the PST, OST, mbox and .eml backups are
$Tree    = "E:/Mail"         # the merged tree to write (new or empty folder)
$Found   = "E:/Found"        # where step 7 exports emails
$Work    = "E:/MailWork"     # account map and search index go here

New-Item -ItemType Directory -Force -Path $Work | Out-Null

function Step($Title) {
    Write-Host ""
    Write-Host "=== $Title ===" -ForegroundColor Cyan
}

function Next {
    Read-Host "Press Enter for the next step (Ctrl+C stops)" | Out-Null
}

# 1. See what is there. Writes nothing.
#    --tree shows the folders of each mailbox with their item counts; a PST or
#    OST needs only its folder table, so this is quick. Add --stats for unread
#    counts, sizes and dates (reads every header, slower).
Step "1. Mailboxes and their folders"
maildepot scan $Backups --tree
Next

# 2. Who owns each mailbox? merge names every account by its email address,
#    guessed from the mail itself. Check the guesses here.
Step "2. Account addresses"
maildepot scan $Backups --guess-addresses
Next

# 3. Optional: write the guesses to a file you can correct, then pass it to
#    the next steps with --account-map. Edit the names in a text editor:
#    {"D:/Backups/old/outlook.pst": "ali@acme.com", ...}
Step "3. Account map to edit"
maildepot scan $Backups --write-account-map "$Work/accounts.json"
Write-Host "Edit $Work/accounts.json now if a name is wrong, then press Enter."
Next

# 4. Dry run: read everything and count, write nothing. Shows how many emails,
#    duplicates and unreadable items there are, per source.
Step "4. Merge, dry run"
maildepot merge $Backups --to $Tree --account-map "$Work/accounts.json" `
    --include contacts,calendar --dry-run
Next

# 5. The real merge. Interrupted? Run the same command again: it goes on from
#    its last checkpoint. More backups later? Run it with them added.
#    Options that shape the tree (--scope, --split-by-year, --max-size,
#    --collapse, ...) must stay the same for every merge into one tree.
Step "5. Merge"
maildepot merge $Backups --to $Tree --account-map "$Work/accounts.json" `
    --include contacts,calendar
Write-Host "Open $Tree/_maildepot/report.html for an overview."
Next

# 6. Check the tree: every file there, with the right size and count. --deep
#    also reads every source again and checks that each email is in the tree.
Step "6. Verify"
maildepot verify $Tree --deep
Next

# 7. Search. An index makes every later search instant; build it once and run
#    the same command after each merge to bring it up to date.
Step "7. Index and search"
maildepot index $Tree --index "$Work/mail.sqlite"
maildepot find --index "$Work/mail.sqlite" --from bank --after 2019 --limit 20
Next

# 8. Export what you found. Formats: eml, mbox, txt, md, html, pdf, png.
#    --dry-run first shows the file names; html needs no extra package.
#    For pdf and png choose a renderer:
#      --renderer text       default, needs:  pip install "maildepot[pdf]"
#      --renderer browser    as on screen,    pip install "maildepot[browser]"
#      --renderer xhtml2pdf  no browser,      pip install "maildepot[xhtml2pdf]"
Step "8. Export"
maildepot find --index "$Work/mail.sqlite" --from bank --after 2019 `
    --export $Found --format html --with-attachments --dry-run
maildepot find --index "$Work/mail.sqlite" --from bank --after 2019 `
    --export $Found --format html --with-attachments
maildepot find --index "$Work/mail.sqlite" --has-attachments `
    --attachments-to "$Found/attachments"
Next

# 9. Upload one account to a mail server. Start with --dry-run: it logs in and
#    shows which server folder each folder goes to, and sends nothing.
#
#    Gmail: an app password (Google account > Security > 2-Step Verification >
#    App passwords). Put it in a variable in this same window:
#        $env:MAIL_PASSWORD = "abcd efgh ijkl mnop"
#    Microsoft 365 / Outlook.com: no passwords at all; use --oauth2 microsoft
#    with the client ID of your app registration (see the README), and enter
#    the code it shows at https://microsoft.com/devicelogin.
Step "9. Upload, dry run"
maildepot upload $Tree --account ali@gmail.com --imap imap.gmail.com `
    --user ali@gmail.com --password-env MAIL_PASSWORD --dry-run
# The real upload; run it again after an interruption to send only the rest:
# maildepot upload $Tree --account ali@gmail.com --imap imap.gmail.com `
#     --user ali@gmail.com --password-env MAIL_PASSWORD
#
# Microsoft:
# maildepot upload $Tree --account ali@acme.com --imap outlook.office365.com `
#     --user ali@acme.com --oauth2 microsoft --oauth2-client-id YOUR-CLIENT-ID `
#     --oauth2-cache "$Work/acme-token.json" --dry-run
