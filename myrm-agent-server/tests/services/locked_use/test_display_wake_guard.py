"""Tests for the conftest guard that keeps unit tests from waking the developer's display.

[INPUT]
- tests.services.locked_use.conftest（POS: autouse 夹具 ``_block_real_display_wake`` 拦住真实唤醒进程）

[OUTPUT]
- 未打桩的用例拉起 ``caffeinate`` 被当场拒绝、其余命令仍走真实 Popen、对 Popen 打桩的用例照常捕获调用且
  结束后拦截自动恢复的断言

[POS]
守住「漏打桩的用例不得拉起真实 ``caffeinate``」：``unlock`` 的唤醒先于一切判据，缺了这道拦截，同一个漏洞在
macOS 上悄悄唤醒屏幕、在 Linux CI 上才报找不到命令。
"""

import subprocess
import sys
from unittest.mock import patch

import pytest

_WAKE_COMMAND = ["caffeinate", "-u", "-t", "2"]


def test_an_unpatched_test_cannot_spawn_the_display_wake() -> None:
    with pytest.raises(AssertionError, match="display-wake"):
        subprocess.Popen(_WAKE_COMMAND)


def test_other_commands_still_reach_the_real_popen() -> None:
    assert subprocess.run([sys.executable, "-c", "raise SystemExit(7)"], check=False).returncode == 7


def test_patching_popen_replaces_the_guard_and_it_comes_back() -> None:
    with patch("subprocess.Popen") as popen:
        subprocess.Popen(_WAKE_COMMAND)
    popen.assert_called_once_with(_WAKE_COMMAND)

    with pytest.raises(AssertionError, match="display-wake"):
        subprocess.Popen(_WAKE_COMMAND)
