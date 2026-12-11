"""locked_use 测试域共享夹具。

[INPUT]
- app.services.locked_use.unattended（POS: 模块级租约/计数/在途获取状态）
- app.services.locked_use.curtain_bridge.SHELL_PID_ENV（POS: 壳进程身份环境变量名）
- app.services.locked_use.service.MacScreenUnlocker.relock（POS: 真实回锁键序入口）

[OUTPUT]
- 每个用例自动复位 watcher 模块级状态、并默认令桌面壳存活、Locked Use 已授权、机前无人、
  状态桥读写零重试间隔、拦住真实回锁键序的 autouse 夹具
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
``real_relock``。
"""

# 步骤门禁的 pyright 看不到服务端的命名空间包 ``tests``（harness 的常规 ``tests`` 包会遮蔽它），
# 因而把 ``tests.support`` 导入报为无法解析；pytest 实际导入正常。
# pyright: reportMissingImports=false

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable

import pytest

from app.services.locked_use import bridge_io, unattended
from app.services.locked_use.curtain_bridge import SHELL_PID_ENV
from app.services.locked_use.service import MacScreenUnlocker
from tests.support.curtain_watcher import AWAY_IDLE_SECONDS, dead_process_pid, set_hid_idle

# 夹具打桩前的真实回锁入口；专门测键序的用例经 real_relock 恢复它。
_REAL_RELOCK: Callable[[type[MacScreenUnlocker]], bool] = MacScreenUnlocker.relock.__func__  # noqa: PLC0414 - 捕获被 autouse 夹具替换前的真实键序入口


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
