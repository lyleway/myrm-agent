"""Loads SQLAlchemy before pytest-cov starts coverage, so a dotted ``--cov=app.pkg.module`` keeps the database tests green.

Coverage resolves a dotted source with ``importlib.util.find_spec``, which imports the parent packages (for
``app.api.integrations.*`` that pulls in SQLAlchemy) inside ``sys_modules_saved()`` and then deletes every module that
block imported from ``sys.modules`` (``coverage/inorout.py``, ``coverage/misc.py``). The tests import SQLAlchemy a second
time, and its Cython modules keep the first load's state: every test that runs a query fails with ``TypeError:
'InternalTraversal' object is not callable``. Modules imported before coverage starts survive that deletion.

``pyproject.toml`` loads this module with ``-p``: pytest imports ``-p`` plugins before the setuptools plugins, pytest-cov
among them, whose ``pytest_load_initial_conftests`` starts coverage. Only third-party modules are listed: ``app`` must
stay unimported until ``tests/conftest.py`` has pointed ``MYRM_DATA_DIR`` at a temporary directory.
"""

import importlib

PRELOADED_MODULES = ("sqlalchemy.engine", "sqlalchemy.ext.asyncio", "sqlalchemy.orm", "sqlalchemy.sql")

for _module in PRELOADED_MODULES:
    importlib.import_module(_module)
