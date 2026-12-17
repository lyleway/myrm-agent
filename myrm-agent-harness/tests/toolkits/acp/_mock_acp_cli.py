"""The command-line flags the scripted agent was started with, read from ``sys.argv``."""

from __future__ import annotations

import sys


def flag_value(name: str) -> str | None:
    """The value after ``--name`` on the agent's own command line, or None when the flag is absent."""
    args = sys.argv[1:]
    return args[args.index(name) + 1] if name in args else None
