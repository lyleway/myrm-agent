"""Absolute paths for tests of the delegation layer, which accepts only an absolute path, judged by the host's own rules.

A POSIX literal such as ``/tmp/ws`` has no drive on Windows and so is not absolute there: a test that hands one to the
layer fails on Windows for a reason that has nothing to do with the layer.
"""

from __future__ import annotations

import os
from pathlib import Path

_ROOT = Path(os.path.abspath(os.sep))


def absolute(*parts: str) -> str:
    """The absolute path that ``parts`` name under the root of the current drive; no such directory need exist.

    ``absolute("work", "repo")`` is ``/work/repo`` on POSIX and ``C:\\work\\repo`` on Windows.
    """
    return str(_ROOT.joinpath(*parts))


def spelled(*parts: str) -> str:
    """The absolute path with ``parts`` exactly as given, so ``""``, ``"."`` and ``".."`` stay in it as one spelling of a
    directory among many; ``spelled("work", "", "repo", "")`` is ``/work//repo/`` on POSIX."""
    return os.sep.join([str(_ROOT).rstrip(os.sep), *parts])
