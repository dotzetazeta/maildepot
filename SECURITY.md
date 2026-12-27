# Security policy

## Supported versions

Only the latest release of `maildepot` gets security fixes. Upgrade with
`pip install --upgrade maildepot` before you report a problem.

## Reporting a vulnerability

Please do not open a public issue for a security problem.

Report it privately through GitHub instead:

1. Open the [Security tab](https://github.com/dotzetazeta/maildepot/security) of the
   repository.
2. Choose **Report a vulnerability**.
3. Describe the problem, the version you use, and the steps or a file that shows it.

You get an answer within 7 days. When the problem is confirmed, a fixed release is
published and the advisory is made public with credit to you, unless you prefer
otherwise.

## Scope

maildepot only reads the backups you point it at. It sends mail only to the IMAP
server of your login with `upload`, and signs in to Microsoft only when you ask for it.
`update` only reads the online accounts you add to it, and keeps their passwords and
sign-ins in the password store of your computer, or a sign-in in the file you name. `free-space` is the only command that deletes: it moves emails
to the trash of these accounts, after you typed their number.
Problems that matter most are ones where a crafted mail file, email or archive makes it
write outside the target directory, use too much memory or disk, or run code; where
an exported HTML, PDF or PNG file loads remote content although `--remote-content`
is off; where `free-space` deletes an email that the mail home does not hold; or where
a password or sign-in token leaks into logs or files.
