"""Find the mail files below some folders. Start with `find`.

- `find`: `find_sources` looks at every file and returns a list of `Mailbox`
- `search`: where to look, as a mail home remembers it for the next update
- `mailbox`: `Mailbox`, one PST file, mbox file or folder of messages
- `kinds`: what a file is, by its first bytes and its name
- `files`, `directories`, `archives`: a mail file from a file, from a folder of
  messages, and from inside a zip or tar file
- `members`: which archives are looked into, and what to do about the others
- `limits`: how much is read from one archive
- `path_accounts`: the account and folder that the path of a mail file suggests
- `choice`: which files to look at, by kind, size and name
- `copies`: files that are copies of each other are read once
- `tree`: the mail files of a tree that a merge wrote
"""
