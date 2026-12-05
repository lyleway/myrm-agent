"""Architecture test: pytest starts with SQLAlchemy already loaded, so a dotted ``--cov`` source keeps the database tests green.

A dotted ``--cov=app.pkg.module`` makes coverage import the parent packages and delete them from ``sys.modules`` again;
SQLAlchemy then loads a second time and its Cython modules fail every query (see ``tests/support/preload_sqlalchemy.py``).
The remedy is a startup plugin named in the ``pyproject.toml`` ``addopts``. These tests pin that the project's real pytest
configuration loads it, and that importing it loads what it promises without importing ``app``, which would open the data
directory before ``tests/conftest.py`` has pointed it at a temporary one.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

_SERVER_ROOT = Path(__file__).resolve().parent.parent.parent
_PYPROJECT = _SERVER_ROOT / "pyproject.toml"
_PLUGIN = "tests.support.preload_sqlalchemy"

_PROBE = f"""
import json
import sys

from {_PLUGIN} import PRELOADED_MODULES

print(json.dumps({{
    "missing": [name for name in PRELOADED_MODULES if name not in sys.modules],
    "app": sorted(name for name in sys.modules if name == "app" or name.startswith("app.")),
}}))
"""


def test_the_project_configuration_loads_the_preload_plugin(pytester: pytest.Pytester) -> None:
    # An explicit path keeps ``testpaths`` (absent under the pytester root) from raising a configuration warning.
    config = pytester.parseconfig("-c", str(_PYPROJECT), "--rootdir", str(pytester.path), str(pytester.path))
    assert config.pluginmanager.has_plugin(_PLUGIN), f"pyproject.toml addopts must load {_PLUGIN} with -p"


def test_importing_the_plugin_loads_sqlalchemy_and_leaves_the_application_unimported() -> None:
    completed = subprocess.run([sys.executable, "-c", _PROBE], cwd=_SERVER_ROOT, capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {"missing": [], "app": []}
