"""Puts a checkout's packages first on the import path and checks that a test run imports them from there.

[INPUT]
- importlib.util::find_spec (POS: resolves a package to its file without importing it)

[OUTPUT]
- put_first_on_path: moves an entry to the front of sys.path, listed once, ahead of a stale copy that an inherited
  PYTHONPATH lists first
- assert_imported_from: raises RuntimeError naming the package and both paths when a package resolves outside the
  checkout directory it belongs to

[POS]
Used by tests/conftest.py: the paths are put first before any test module is imported, and the check runs right after.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from importlib.util import find_spec
from pathlib import Path


def put_first_on_path(entry: str) -> None:
    """Move ``entry`` to the front of ``sys.path``. Skipping an entry that is already listed is not enough: an install
    may list it further back, behind a stale checkout that an inherited PYTHONPATH put first."""
    sys.path[:] = [entry, *(item for item in sys.path if item != entry)]


def assert_imported_from(roots: Mapping[str, Path]) -> None:
    """Raise when a package named in ``roots`` would be imported from outside its checkout directory.

    A stale install or an inherited PYTHONPATH can resolve a package to another checkout; the suite would then run that
    checkout's code and its results would not describe this one. A root that is not a directory is not checked, so a
    layout without the sibling harness checkout keeps the installed package.
    """
    for name, root in roots.items():
        if not root.is_dir():
            continue
        spec = find_spec(name)
        origin = None if spec is None else spec.origin
        if origin is None or not Path(origin).resolve().is_relative_to(root.resolve()):
            raise RuntimeError(
                f"{name} would be imported from {origin}, not from its checkout at {root}; "
                "check PYTHONPATH and the active environment"
            )
