"""The key vocabulary against the real key table each platform's input layer reads.

The interpreter hands a backend a name; a name its table lacks is a KeyError (macOS) or a silent no-op (Windows
pyautogui, xdotool exit 0), so every name `backend_names` lists must be in the table the backend itself consults.

Covers:
- macOS: every name is a key of the table the Quartz input layer reads (the module imports on every platform)
- Windows: every name is valid for pyautogui on the platform that ships its real table (the Windows CI job)
- Linux: asserted against the real xdotool in test_linux_real_x11.py (the Linux CI job)
"""

from __future__ import annotations

import importlib
import sys

import pytest

from myrm_agent_harness.toolkits.computer_use.backends.macos.input import _KEYCODES
from myrm_agent_harness.toolkits.computer_use.keys.vocabulary import KEY_EXITS
from tests.toolkits.computer_use._key_vocabulary_support import backend_names


def test_every_macos_name_is_a_key_of_the_quartz_table() -> None:
    missing = sorted(backend_names("macos") - _KEYCODES.keys())

    assert not missing, f"names the macOS input layer cannot press: {missing}"


def test_the_vocabulary_lists_names_for_every_platform() -> None:
    """The assertions above and below are not vacuous: each platform has names, and no key is nameless everywhere."""
    for platform in ("macos", "windows", "linux"):
        assert len(backend_names(platform)) > 60
    assert all(any(exits.on(p) is not None for p in ("macos", "windows", "linux")) for exits in KEY_EXITS.values())


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows key table is pyautogui's, which loads only on Windows")
def test_every_windows_name_is_valid_for_pyautogui() -> None:
    # Loaded by name: the package is installed on Windows only, so type checkers elsewhere cannot resolve its source.
    pyautogui = importlib.import_module("pyautogui")

    invalid = sorted(name for name in backend_names("windows") if not pyautogui.isValidKey(name))

    assert not invalid, f"names pyautogui silently ignores: {invalid}"
