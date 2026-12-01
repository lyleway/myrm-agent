"""状态桥文件原语单测 — 整文件替换瞬间的瞬时错误重试。

[INPUT]
- app.services.locked_use.bridge_io（POS: 有限重试的读取与替换）
- app.services.locked_use.curtain_bridge（POS: 读/写状态桥的两个消费者）

[OUTPUT]
- 重试预算的边界：瞬时错误重试到成功、预算耗尽抛出最后一次错误、非瞬时错误不重试、正常路径不睡眠
- 消费者语义：瞬时「不存在」重试后读到完整状态；缺失文件耗尽预算后静默降级（无告警）

[POS]
Windows 上读者撞上对方整文件替换会得到 FileNotFoundError / PermissionError；这些用例用注入的
失败序列固定重试语义，真实的跨进程并发由壳侧 privacy_curtain_state_io_python_tests 在 Windows 上压测。
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.services.locked_use import bridge_io
from app.services.locked_use.curtain_bridge import mark_pending_auto_unlock, read_curtain_state

_PAUSE = 0.25


@pytest.fixture
def sleeper(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """替换 bridge_io 的睡眠并给出可辨认的间隔，以断言重试节奏而不真睡眠。"""
    sleep = MagicMock()
    monkeypatch.setattr(bridge_io.time, "sleep", sleep)
    monkeypatch.setattr(bridge_io, "IO_RETRY_PAUSE_SECONDS", _PAUSE)
    return sleep


def _flaky_read_text(failures: list[OSError], document: str) -> MagicMock:
    """按序抛出 failures，之后返回完整文档的 Path.read_text 替身。"""
    return MagicMock(side_effect=[*failures, document])


def test_read_succeeds_first_try_without_sleeping(tmp_path: Path, sleeper: MagicMock) -> None:
    state_file = tmp_path / "curtain_state.json"
    state_file.write_text("doc", encoding="utf-8")
    assert bridge_io.read_text_retrying(state_file) == "doc"
    sleeper.assert_not_called()


@pytest.mark.parametrize("transient", [FileNotFoundError, PermissionError])
def test_read_retries_transient_errors_then_succeeds(transient: type[OSError], sleeper: MagicMock) -> None:
    read_text = _flaky_read_text([transient(), transient()], "doc")
    with patch.object(Path, "read_text", read_text):
        assert bridge_io.read_text_retrying(Path("curtain_state.json")) == "doc"
    assert read_text.call_count == 3
    assert [call.args for call in sleeper.call_args_list] == [(_PAUSE,)] * 2


def test_read_raises_last_error_after_the_budget(sleeper: MagicMock) -> None:
    read_text = MagicMock(side_effect=FileNotFoundError("gone"))
    with patch.object(Path, "read_text", read_text), pytest.raises(FileNotFoundError, match="gone"):
        bridge_io.read_text_retrying(Path("curtain_state.json"))
    assert read_text.call_count == bridge_io.IO_ATTEMPTS
    assert sleeper.call_count == bridge_io.IO_ATTEMPTS - 1


def test_read_does_not_retry_a_non_transient_error(sleeper: MagicMock) -> None:
    read_text = MagicMock(side_effect=IsADirectoryError("is a directory"))
    with patch.object(Path, "read_text", read_text), pytest.raises(IsADirectoryError):
        bridge_io.read_text_retrying(Path("curtain_state.json"))
    assert read_text.call_count == 1
    sleeper.assert_not_called()


def test_replace_retries_permission_error_then_succeeds(tmp_path: Path, sleeper: MagicMock) -> None:
    source = tmp_path / "state.tmp"
    target = tmp_path / "state.json"
    source.write_text("new", encoding="utf-8")
    real_replace = os.replace
    attempts = {"count": 0}

    def held_twice(src: Path, dst: Path) -> None:
        attempts["count"] += 1
        if attempts["count"] <= 2:
            raise PermissionError(dst)
        real_replace(src, dst)

    with patch.object(bridge_io.os, "replace", held_twice):
        bridge_io.replace_retrying(source, target)
    assert attempts["count"] == 3
    assert target.read_text(encoding="utf-8") == "new"
    assert sleeper.call_count == 2


def test_replace_does_not_retry_a_missing_source(tmp_path: Path, sleeper: MagicMock) -> None:
    with pytest.raises(FileNotFoundError):
        bridge_io.replace_retrying(tmp_path / "absent.tmp", tmp_path / "state.json")
    sleeper.assert_not_called()


def test_replace_raises_permission_error_after_the_budget(sleeper: MagicMock) -> None:
    replace = MagicMock(side_effect=PermissionError("held"))
    with patch.object(bridge_io.os, "replace", replace), pytest.raises(PermissionError, match="held"):
        bridge_io.replace_retrying(Path("a.tmp"), Path("a.json"))
    assert replace.call_count == bridge_io.IO_ATTEMPTS
    assert sleeper.call_count == bridge_io.IO_ATTEMPTS - 1


def test_read_curtain_state_survives_a_transient_missing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeper: MagicMock
) -> None:
    """对方恰在替换时读到 FileNotFoundError：重试后得到完整状态，而不是被当成「没有状态」。"""
    state_file = tmp_path / "curtain_state.json"
    state_file.write_text(json.dumps({"active": True, "lastPhysicalInputMs": 7, "pendingAutoUnlock": True}), encoding="utf-8")
    monkeypatch.setenv("MYRM_CURTAIN_STATE_FILE", str(state_file))
    real_read_text = Path.read_text
    attempts = {"count": 0}

    def replaced_once(self: Path, *args: str, **kwargs: str) -> str:
        attempts["count"] += 1
        if attempts["count"] <= 2:
            raise FileNotFoundError(self)
        return real_read_text(self, *args, **kwargs)

    with patch.object(Path, "read_text", replaced_once):
        state = read_curtain_state()
    assert state is not None
    assert state.pending_auto_unlock is True
    assert state.last_physical_input_ms == 7
    assert sleeper.call_count == 2


def test_mark_pending_survives_a_transient_permission_error_on_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeper: MagicMock
) -> None:
    """替换目标恰被壳读着：重试后租约位照常落盘，不丢失、不留下临时文件。"""
    state_file = tmp_path / "curtain_state.json"
    state_file.write_text(json.dumps({"active": True, "pendingAutoUnlock": False}), encoding="utf-8")
    monkeypatch.setenv("MYRM_CURTAIN_STATE_FILE", str(state_file))
    real_replace = os.replace
    attempts = {"count": 0}

    def held_once(src: Path, dst: Path) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise PermissionError(dst)
        real_replace(src, dst)

    with patch.object(bridge_io.os, "replace", held_once):
        assert mark_pending_auto_unlock() is True
    assert json.loads(state_file.read_text(encoding="utf-8"))["pendingAutoUnlock"] is True
    assert sorted(path.name for path in tmp_path.iterdir()) == ["curtain_state.json"]


def test_missing_bridge_file_degrades_silently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """非桌面端部署没有状态桥文件：耗尽重试预算后读写都静默降级，不刷告警。"""
    monkeypatch.setenv("MYRM_CURTAIN_STATE_FILE", str(tmp_path / "absent.json"))
    with caplog.at_level(logging.WARNING):
        assert read_curtain_state() is None
        assert mark_pending_auto_unlock() is False
    assert caplog.records == []
