"""Work out whose mail a mail file holds. Start with `guess`.

- `guess`: `guess_addresses` reads a sample of each mail file
- `outlook`: read the sample of one Outlook file, as small as it can be
- `addresses`: who sent an email, and who received it
- `evidence`: what the emails of an account say about its owner
- `decision`: the address that this evidence supports best
- `naming`: name accounts by their address; write the account map
- `choice`: the mail files that `account=` or `--account` means
"""
