"""Where the Chromium installer is going to download from, read from its own dry run.

[INPUT]
- patchright CLI, run as ``python -m patchright install --dry-run chromium`` (POS: lists every build it would fetch with
  its download URL and fetches nothing)

[OUTPUT]
- installer_download_urls: the download URL of every build the installer plans to fetch under a given environment

[POS]
For the tests of the mirror fallback and of the offline unit-test environment. The installer composes each URL from the
download-host variables and its own path layout, so its plan shows where an install would go without running one, and
the layout is the installer's, not a copy of it kept in a test.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Mapping

_DOWNLOAD_URL = re.compile(r"^\s*Download url:\s+(\S+)\s*$", re.MULTILINE)
_DRY_RUN_TIMEOUT_S = 60


def installer_download_urls(env: Mapping[str, str]) -> list[str]:
    """The URLs ``patchright install chromium`` would fetch with ``env`` as its environment, without fetching any."""
    result = subprocess.run(
        [sys.executable, "-m", "patchright", "install", "--dry-run", "chromium"],
        capture_output=True,
        text=True,
        timeout=_DRY_RUN_TIMEOUT_S,
        env=dict(env),
        check=True,
    )
    return _DOWNLOAD_URL.findall(result.stdout)
