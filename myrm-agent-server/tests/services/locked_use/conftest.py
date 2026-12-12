"""locked_use 测试域共享夹具。

[INPUT]
- app.services.locked_use.unattended（POS: 模块级租约/计数/在途获取状态）
- app.services.locked_use.curtain_bridge.SHELL_PID_ENV（POS: 壳进程身份环境变量名）
- app.services.locked_use.service.MacScreenUnlocker.relock（POS: 真实回锁键序入口）
- subprocess.Popen（POS: 唤醒屏幕的 caffeinate 进程的唯一出口）

[OUTPUT]
- 每个用例自动复位 watcher 模块级状态、并默认令桌面壳存活、Locked Use 已授权、机前无人、
  状态桥读写零重试间隔、拦住真实回锁键序的 autouse 夹具
- 拦住真实唤醒进程（``caffeinate``）的 autouse 夹具：漏打桩的用例在任何平台都当场失败
- real_relock（恢复真实 ``relock`` 实现，供专门测回锁键序的用例）
- dead_shell_pid（已退出进程的 PID，模拟壳崩溃）

[POS]
watcher 的计数器、租约与在途获取状态是模块级全局，复位后用例之间互不串扰。
状态桥对「文件暂时不存在」会重试，缺失文件的用例默认不真睡眠，重试间隔本身由 test_bridge_io 单独断言。
状态桥读侧把「壳存活」折进有效帷幕态：默认以本测试进程充当壳，需要失联场景的用例
改用 dead_shell_pid。授权开关默认开启，需要「未授权」的用例显式关闭。在场探针默认
判定主人已离开，需要「人在机前」的用例经 set_hid_idle 显式声明，避免结果随开发机上的
真实键鼠活动或 CI 平台而变。``MacScreenUnlocker.relock`` 默认打桩：真实入口会经
osascript 发出锁屏键序，任何漏打桩的用例都不能落到真机；专门测回锁键序的用例改用
``real_relock``。唤醒用的 ``caffeinate`` 同样不得被真实拉起：``unlock`` 的唤醒先于一切判据，
漏打桩的用例在 macOS 上会悄悄唤醒开发机屏幕，在 Linux CI 上才因找不到命令而失败，所以夹具让它
在任何平台都当场失败；用例对 ``subprocess.Popen`` 打桩即替换这道拦截，结束后自动恢复。
"""

# 步骤门禁的 pyright 看不到服务端的命名空间包 ``tests``（harness 的常规 ``tests`` 包会遮蔽它），
# 因而把 ``tests.support`` 导入报为无法解析；pytest 实际导入正常。
# pyright: reportMissingImports=false

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Callable
from unittest.mock import DEFAULT, MagicMock

import pytest

from app.services.locked_use import bridge_io, unattended
from app.services.locked_use.curtain_bridge import SHELL_PID_ENV
from app.services.locked_use.service import MacScreenUnlocker
from tests.support.curtain_watcher import AWAY_IDLE_SECONDS, dead_process_pid, set_hid_idle

# 夹具打桩前的真实回锁入口；专门测键序的用例经 real_relock 恢复它。
_REAL_RELOCK: Callable[[type[MacScreenUnlocker]], bool] = MacScreenUnlocker.relock.__func__  # noqa: PLC0414 - 捕获被 autouse 夹具替换前的真实键序入口


# 夹具打桩前的真实 Popen：除唤醒进程外的调用原样转交给它。
_REAL_POPEN = subprocess.Popen


def _refuse_display_wake(args: object, *_: object, **__: object) -> object:
    """拒绝唤醒屏幕的 ``caffeinate``；其余命令返回 ``DEFAULT``，交给被包装的真实 Popen。"""
    if isinstance(args, (list, tuple)) and args and args[0] == "caffeinate":
        raise AssertionError("the test would spawn the real display-wake process; patch subprocess.Popen in the test")
    return DEFAULT


@pytest.fixture(autouse=True)
def _block_real_display_wake(monkeypatch: pytest.MonkeyPatch) -> None:
    """拦住真实唤醒进程：漏打桩的用例不得在开发机上唤醒屏幕，也不得只在 Linux CI 上因缺命令而失败。"""
    monkeypatch.setattr(subprocess, "Popen", MagicMock(wraps=_REAL_POPEN, side_effect=_refuse_display_wake))


@pytest.fixture(autouse=True)
def _reset_watcher_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """每个用例重置模块级状态，令桌面壳默认存活、Locked Use 默认已授权、机前默认无人，避免用例间串扰。"""
    monkeypatch.setattr(unattended, "_unlock_failures", 0)
    monkeypatch.setattr(unattended, "_lease_held", False)
    monkeypatch.setattr(unattended, "_release_retry_at", 0.0)
    monkeypatch.setattr(unattended, "_watcher_task", None)
    monkeypatch.setattr(unattended, "_acquire_task", None)
    monkeypatch.setattr(unattended, "_lease_guard", asyncio.Lock())
    monkeypatch.setenv(SHELL_PID_ENV, str(os.getpid()))
    monkeypatch.setenv("MYRM_LOCKED_USE_ENABLED", "true")
    monkeypatch.setattr(bridge_io, "IO_RETRY_PAUSE_SECONDS", 0.0)
    set_hid_idle(monkeypatch, AWAY_IDLE_SECONDS)
    # 拦住真实回锁键序：漏打桩的用例也不能发出锁屏 chord。
    monkeypatch.setattr(MacScreenUnlocker, "relock", classmethod(lambda cls: True))


@pytest.fixture
def real_relock(monkeypatch: pytest.MonkeyPatch) -> None:
    """恢复真实 ``MacScreenUnlocker.relock``（用例自行对 subprocess 打桩）。"""
    monkeypatch.setattr(MacScreenUnlocker, "relock", classmethod(_REAL_RELOCK))


@pytest.fixture
def dead_shell_pid() -> int:
    """一个刚退出并已被回收的进程 PID：模拟壳崩溃/被强杀后的失联壳。"""
    return dead_process_pid()
