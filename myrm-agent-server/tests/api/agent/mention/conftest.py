"""Workspace isolation shared by the @-mention tests.

[INPUT]
- pytest tmp_path / monkeypatch (POS: per-test directory and patching)

[OUTPUT]
- _temp_dirs_under_tmp_path: autouse fixture that points ``tempfile.tempdir`` at the test's ``tmp_path``

[POS]
Several mention tests make their workspaces with ``mkdtemp()`` (some hold git repositories); this keeps them where
pytest removes them instead of leaving them in the system temp directory.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _temp_dirs_under_tmp_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Workspaces these tests make with mkdtemp() (several hold git repos) live where pytest removes them."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
