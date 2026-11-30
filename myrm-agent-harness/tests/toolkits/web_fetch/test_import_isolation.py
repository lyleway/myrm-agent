"""No module of web_fetch may load the browser toolkit or a browser-driver package when it is imported.

The tiers that need a real browser live in the ``myrm-fetch-engine`` add-on. A module-level import of
``toolkits.browser`` (or of a driver package) anywhere in web_fetch would put 127 browser modules, and through
them the driver packages, back on the import path of every web_fetch user. The package imports some of its modules
lazily, so the probe imports all of them, not only what ``import web_fetch`` pulls in.

[INPUT]
- toolkits.web_fetch (POS: the package whose import chains are measured)

[OUTPUT]
- test_importing_every_web_fetch_module_loads_no_browser_code: a fresh interpreter that imports each module holds no browser module

[POS]
Regression guard for the browser-free import chains of web_fetch. It runs in a subprocess because every other test
in the session has already imported the browser toolkit.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

_DRIVER_PACKAGES = ("patchright", "playwright", "camoufox", "scrapling", "curl_cffi", "browserforge")

_PROBE = f"""
import importlib
import json
import pkgutil
import sys

import myrm_agent_harness.toolkits.web_fetch as package

modules = [info.name for info in pkgutil.walk_packages(package.__path__, package.__name__ + ".")]
for name in modules:
    importlib.import_module(name)

drivers = {_DRIVER_PACKAGES!r}
loaded = sorted(
    name
    for name in sys.modules
    if name.startswith("myrm_agent_harness.toolkits.browser") or name.split(".", 1)[0] in drivers
)
print(json.dumps({{"imported": len(modules), "loaded": loaded}}))
"""


def test_importing_every_web_fetch_module_loads_no_browser_code() -> None:
    # The child imports from the same roots as this process, however the package was made importable here.
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(entry for entry in sys.path if entry)}
    result = subprocess.run(
        [sys.executable, "-c", _PROBE],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    probe = json.loads(result.stdout.strip().splitlines()[-1])
    assert probe["imported"] > 30, "the probe found too few web_fetch modules to mean anything"
    assert probe["loaded"] == [], f"web_fetch pulls in browser code at import time: {probe['loaded'][:5]}"
