"""The command line: `maildepot` or `python -m maildepot`.

`entry` builds the parser, applies the configuration file and runs the chosen
command. Each command has a module of its own, called like the command.

- `entry`: start here
- `scan`, `merge`, `verify`, `missing`, `find`, `summary`, `index`, `upload`:
  the commands
- `common`, `filters`, `output`: options and output that commands share
- `logins`: the file that says which account goes to which login
- `config`: the options in `maildepot.toml`
"""

from maildepot._cli.entry import main

__all__ = ["main"]
