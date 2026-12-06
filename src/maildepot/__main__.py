"""Run the email command line: `python -m maildepot`."""

from __future__ import annotations

import sys

from maildepot._cli import main

if __name__ == "__main__":
    sys.exit(main())
