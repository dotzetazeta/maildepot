"""The command line: `maildepot` or `python -m maildepot`.

`entry` builds the parser, applies the configuration file and runs the chosen
command. Each command has a module of its own, called like the command.

- `entry`: start here
- `scan`, `merge`, `update`, `verify`, `missing`, `find`, `summary`, `index`,
  `free_space`, `upload`: the commands
- `common`, `filters`, `output`: options and output that commands share
- `config`: the options in `maildepot.toml`, and what `mailhome` means for a command
"""

from maildepot._cli.entry import main

__all__ = ["main"]
