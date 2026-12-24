"""Work out whose mail a mailbox holds. Start with `guess`.

- `guess`: `guess_addresses` reads a sample of each mailbox
- `addresses`: who sent an email, and who received it
- `evidence`: what the emails of an account say about its owner
- `decision`: the address that this evidence supports best
- `naming`: name accounts by their address; write the account map
- `choice`: the mailboxes that `account=` or `--account` means
"""
