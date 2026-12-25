"""Merge mail files into one tree of mail files. Start with `run`.

- `run`: `merge_mailboxes` reads every mail file and writes each email once
- `options`: how to merge; some options stay fixed for a tree
- `state`: the SQLite file that remembers every email of the mail home
- `places`: where the mail came from and how it was merged, for the next update
- `pending`: what was written since the state was saved last
- `mail_files`: the mbox files of the mail home while they are written
- `items`: contacts, appointments, tasks and notes
- `changes`: what a mail program did to the mail home since the last merge
- `results`, `reports`, `html_report`: what a merge returns and reports
- `verify`: check a tree, and whether it holds every email of its backups
"""
