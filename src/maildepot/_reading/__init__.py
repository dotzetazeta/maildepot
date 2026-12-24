"""Read any mailbox, email by email. Start with `reader`.

- `reader`: `SourceReader.iter_items` yields the items of any `Mailbox`
- `item`: `SourceItem`, one item: its data, its folder, its place in the file
- `unpacking`: read an archive once, however many mailboxes it holds
- `workers`: share large Outlook files among several processes
- `checks`: which email an item is, for `verify --deep`, without building it
- `overview`: the folders of a mailbox and their numbers, for `scan --tree`
- `settings`: the options that every call which reads has in common
"""
