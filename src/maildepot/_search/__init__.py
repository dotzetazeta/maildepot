"""Search mail, with or without an index. Start with `find`.

- `find`: `find_messages` reads mail files and yields the emails that match
- `filters`: what to look for, and whether an email matches it
- `message`: what a search knows of an email it found
- `email`: `Email`, what a script gets for each of them
- `index`: the same search in an SQLite file, without reading the mail again
- `missing`: the emails of a backup that a tree does not hold
- `searchable`: the `find()` that all three objects of the package share
"""
