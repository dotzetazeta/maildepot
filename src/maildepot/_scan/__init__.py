"""Find the mailboxes below some folders. Start with `find`.

- `find`: `find_sources` looks at every file and returns a list of `Mailbox`
- `mailbox`: `Mailbox`, one PST file, mbox file or folder of messages
- `kinds`: what a file is, by its first bytes and its name
- `files`, `directories`, `archives`: a mailbox from a file, from a folder of
  messages, and from inside a zip or tar file
- `path_accounts`: the account and folder that the path of a mailbox suggests
- `copies`: files that are copies of each other are read once
- `tree`: the mail files of a tree that a merge wrote
"""
