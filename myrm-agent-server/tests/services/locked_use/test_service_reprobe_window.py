"""Wake-window re-probe loop and the source of the typing criterion.

[INPUT]
- app.services.locked_use.service.MacScreenUnlocker（POS: 键入前判据与唤醒后的复探窗口）

[OUTPUT]
- screen_requires_authentication 原样转发探测器的双判据结论（不缓存、不改写）
- 判据为假时的复探循环：窗口内会话自行打开 → SUCCESS（沿途零钥匙串读取、零键入）；
  窗口耗尽仍未打开 → STILL_LOCKED

[POS]
与 test_service.py 互补：后者把复探窗口置零以免白等，这里用正窗口覆盖循环本身；
窗口耗尽用假时钟判定，不依赖真实耗时。
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from myrm_agent_harness.api.security import ScreenLockState

from app.services.locked_use import service
from app.services.locked_use.service import MacScreenUnlocker, UnlockAttemptOutcome


@pytest.fixture(autouse=True)
def _no_wake_or_settle_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """唤醒与键入后的真实等待与断言无关，置零；复探窗口与间隔由各用例自己声明。"""
    monkeypatch.setattr(service, "_UNLOCK_WAKE_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(service, "_UNLOCK_SETTLE_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(service, "_UNLOCK_REPROBE_INTERVAL_SECONDS", 0.0)


@pytest.fixture
def no_password_demanded() -> Iterator[SimpleNamespace]:
    """系统不要密码：判据为假，钥匙串读取与键入入口都挂着断言，唤醒的 caffeinate 被拦住。"""
    with (
        patch.object(MacScreenUnlocker, "screen_requires_authentication", return_value=False),
        patch.object(MacScreenUnlocker, "get_password") as get_password,
        patch("subprocess.Popen") as wake,
        patch("subprocess.run") as typing,
    ):
        yield SimpleNamespace(get_password=get_password, wake=wake, typing=typing)


class TestAuthenticationCriterionSource:
    @pytest.mark.parametrize("verdict", [True, False])
    def test_detector_verdict_is_forwarded_verbatim(self, verdict: bool) -> None:
        detector = MagicMock()
        detector.requires_authentication.return_value = verdict
        with patch("app.services.locked_use.service.get_default_screen_detector", return_value=detector):
            assert MacScreenUnlocker.screen_requires_authentication() is verdict
        detector.requires_authentication.assert_called_once_with()


class TestReprobeWindow:
    @pytest.mark.asyncio
    async def test_session_that_opens_inside_the_window_is_success(
        self, monkeypatch: pytest.MonkeyPatch, no_password_demanded: SimpleNamespace
    ) -> None:
        """判据为假、会话在窗口内的第三次复探才打开：沿途等待并复探，仍零读取零键入。"""
        monkeypatch.setattr(service, "_UNLOCK_REPROBE_WINDOW_SECONDS", 30.0)
        locked, unlocked = ScreenLockState.LOCKED, ScreenLockState.UNLOCKED
        # 入口两次探测（已解锁？已锁？）之后才进入复探循环。
        probes = [locked, locked, locked, locked, unlocked]
        with patch.object(MacScreenUnlocker, "lock_state", side_effect=probes) as lock_state:
            assert await MacScreenUnlocker.unlock() is UnlockAttemptOutcome.SUCCESS
        assert lock_state.call_count == len(probes)
        no_password_demanded.get_password.assert_not_called()
        no_password_demanded.typing.assert_not_called()
        no_password_demanded.wake.assert_called_once()

    @pytest.mark.asyncio
    async def test_window_that_runs_out_counts_as_still_locked(
        self, monkeypatch: pytest.MonkeyPatch, no_password_demanded: SimpleNamespace
    ) -> None:
        """窗口 1.5 s：假时钟在第三次复探后越过截止点，期间两次等待、没有一次键入。"""
        monkeypatch.setattr(service, "_UNLOCK_REPROBE_WINDOW_SECONDS", 1.5)
        ticks = iter([100.0, 100.5, 101.0, 101.6])
        monkeypatch.setattr(service, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
        with patch.object(MacScreenUnlocker, "lock_state", return_value=ScreenLockState.LOCKED) as lock_state:
            assert await MacScreenUnlocker.unlock() is UnlockAttemptOutcome.STILL_LOCKED
        assert lock_state.call_count == 5  # 入口两次 + 复探三次
        assert next(ticks, None) is None  # 四个时钟读数恰被用完
        no_password_demanded.get_password.assert_not_called()
        no_password_demanded.typing.assert_not_called()
