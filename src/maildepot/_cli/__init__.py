"""The command line: `maildepot` or `python -m maildepot`.

`entry` builds the parser, applies the configuration file and runs the chosen
command. Each command has a module of its own, called like the command.
"""

from maildepot._cli.entry import main

__all__ = ["main"]
