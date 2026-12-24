"""Outlook files, and emails, contacts and appointments made of them.

Start with `pst`. An Outlook item is a list of numbered properties and not an
email, so each kind of item has a module that builds the usual format:

- `pst`: the folders and items of PST and OST files
- `msg`: `.msg` files, one item each
- `properties`, `named_properties`: what the numbers mean, and their values
- `email`: an item as an internet email
- `rtf`: the packed text body of some items
- `contacts`, `calendar`: vCards, and iCalendar appointments and tasks
"""
