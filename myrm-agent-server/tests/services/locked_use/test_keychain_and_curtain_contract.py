"""锁屏/帷幕跨语言契约守护 — server 与 Tauri 双实现的漂移防线。

[INPUT]
- app.services.locked_use.service.MacScreenUnlocker（POS: server 侧锁屏原语）
- app.services.locked_use.curtain_bridge / bridge_io（POS: 状态桥及其重试预算）
- myrm-agent-desktop/src-tauri/src/{utils/screen_credential.rs, commands/privacy_curtain.rs,
  commands/privacy_curtain_state.rs, commands/privacy_curtain_state_io.rs,
  commands/desktop_runtime_state.rs, runtime/python_backend.rs}
  （POS: Tauri 侧锁屏/帷幕/runtime 桥与壳进程身份注入，源码字符串契约提取目标）

[OUTPUT]
- Keychain service/account、帷幕窗 title、curtain_state 字段、壳 PID 环境变量、状态文件重试预算五契约对齐断言
- curtain_state.json 跨进程读写协议 round-trip

[POS]
锁屏原语因跨语言（Rust/Python）与跨进程韧性（任一侧存活即可守屏）
保持双实现；本测试把两侧的跨进程契约（Keychain 条目、窗口 title、
serde 字段）钉死为单一事实源，任何单侧漂移立即变红。
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from app.services.locked_use import bridge_io
from app.services.locked_use.curtain_bridge import (
    DESKTOP_RUNTIME_FILE_ENV,
    EXCLUDED_CAPTURE_TITLES,
    SHELL_PID_ENV,
    locked_use_enabled,
    mark_pending_auto_unlock,
    read_curtain_state,
)
from app.services.locked_use.service import MacScreenUnlocker


def _desktop_dir() -> Path:
    """向上定位与 server 同级的桌面端源码目录（本仓根或其上层工作区皆可）。"""
    for parent in Path(__file__).resolve().parents:
        if (parent / "myrm-agent-desktop" / "src-tauri").is_dir():
            return parent / "myrm-agent-desktop"
    raise AssertionError("myrm-agent-desktop not found from tests/services/locked_use")


def _tauri_source(relative: str) -> str:
    return (_desktop_dir() / "src-tauri" / relative).read_text(encoding="utf-8")


def test_keychain_service_contract_aligned() -> None:
    """Keychain service 名两侧必须一致（密码写入方=读取方）。"""
    rust = _tauri_source("src/utils/screen_credential.rs")
    match = re.search(r'KEYCHAIN_SERVICE:\s*&str\s*=\s*"([^"]+)"', rust)
    assert match is not None, "Tauri KEYCHAIN_SERVICE constant not found"
    assert match.group(1) == MacScreenUnlocker.KEYCHAIN_SERVICE


def test_keychain_account_contract_aligned() -> None:
    """Keychain account 名两侧必须一致。"""
    rust = _tauri_source("src/utils/screen_credential.rs")
    match = re.search(r'KEYCHAIN_ACCOUNT:\s*&str\s*=\s*"([^"]+)"', rust)
    assert match is not None, "Tauri KEYCHAIN_ACCOUNT constant not found"
    assert match.group(1) == MacScreenUnlocker.KEYCHAIN_ACCOUNT


def test_curtain_window_title_contract_aligned() -> None:
    """CU 截图排除契约：harness 排除 title 必须命中 Tauri 帷幕窗 title。"""
    rust = _tauri_source("src/commands/privacy_curtain.rs")
    match = re.search(r'\.title\("([^"]+)"\)', rust)
    assert match is not None, "Tauri curtain window title not found"
    assert match.group(1) in EXCLUDED_CAPTURE_TITLES


def test_shell_pid_env_contract_aligned() -> None:
    """壳存活凭据：Tauri 注入的环境变量名必须与 server 读取的一致（改名即「壳永远失联」→ 代解锁整体失效）。"""
    rust = _tauri_source("src/runtime/python_backend.rs")
    match = re.search(r'\.env\(\s*"(MYRM_SHELL_PID)"\s*,\s*std::process::id\(\)', rust)
    assert match is not None, "Tauri python_backend must inject the shell PID via std::process::id()"
    assert match.group(1) == SHELL_PID_ENV


def test_desktop_runtime_file_env_contract_aligned() -> None:
    """离席 runtime 桥：Tauri 注入的环境变量名必须与 server 读取的一致。"""
    rust = _tauri_source("src/commands/desktop_runtime_state.rs")
    match = re.search(
        r'pub const DESKTOP_RUNTIME_FILE_ENV:\s*&str\s*=\s*"([^"]+)"',
        rust,
    )
    assert match is not None, "Tauri DESKTOP_RUNTIME_FILE_ENV constant not found"
    assert match.group(1) == DESKTOP_RUNTIME_FILE_ENV

    backend = _tauri_source("src/runtime/python_backend.rs")
    assert "desktop_runtime_state::DESKTOP_RUNTIME_FILE_ENV" in backend
    assert "desktop_runtime_state::RUNTIME_STATE_FILE" in backend


def test_desktop_runtime_json_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Rust camelCase runtime JSON 与 server locked_use_enabled() 对齐。"""
    runtime_file = tmp_path / "desktop_runtime.json"
    runtime_file.write_text(json.dumps({"lockedUseEnabled": True}), encoding="utf-8")
    monkeypatch.setenv(DESKTOP_RUNTIME_FILE_ENV, str(runtime_file))
    monkeypatch.setenv("MYRM_LOCKED_USE_ENABLED", "false")
    assert locked_use_enabled() is True


def test_curtain_state_fields_contract_aligned() -> None:
    """curtain_state.json serde 契约：Rust camelCase 字段集 = server 解析字段 ∪ 壳专属字段。"""
    rust = _tauri_source("src/commands/privacy_curtain_state.rs")
    struct = re.search(r"pub struct CurtainState\s*\{(.*?)\n\}", rust, re.DOTALL)
    assert struct is not None, "Tauri CurtainState struct not found"
    rust_fields = re.findall(r"pub (\w+):", struct.group(1))
    assert rust_fields, "Tauri CurtainState has no public fields"

    # serde(rename_all = "camelCase") 映射：snake_case → lowerCamelCase。
    expected_keys = {
        "".join(part.capitalize() if index else part for index, part in enumerate(field.split("_"))) for field in rust_fields
    }
    # server 侧解析键集合（read_curtain_state 的映射目标）与 server 有意不读的壳专属键：
    # 壳新增字段必须在两者之一显式归类，否则契约变红。
    server_keys = {"active", "lastPhysicalInputMs", "pendingAutoUnlock"}
    shell_only_keys = {"autoEngaged", "relockError"}
    assert expected_keys == server_keys | shell_only_keys, (
        f"curtain_state.json serde contract drifted: rust={sorted(expected_keys)} "
        f"server={sorted(server_keys)} shell_only={sorted(shell_only_keys)}"
    )


def test_state_file_retry_budget_contract_aligned() -> None:
    """状态文件重试预算两侧必须同值：Windows 上读者撞上对端整文件替换的瞬时错误靠它吸收，单侧改动会让一侧先放弃。"""
    rust = _tauri_source("src/commands/privacy_curtain_state_io.rs")
    attempts = re.search(r"const IO_ATTEMPTS:\s*u32\s*=\s*(\d+);", rust)
    pause = re.search(r"const IO_RETRY_PAUSE:\s*Duration\s*=\s*Duration::from_millis\((\d+)\);", rust)
    assert attempts is not None, "Tauri IO_ATTEMPTS constant not found"
    assert pause is not None, "Tauri IO_RETRY_PAUSE constant not found"
    # 本目录的 autouse 夹具把共享模块的重试间隔置零，预算要拿全新加载的那份来比。
    spec = importlib.util.spec_from_file_location("bridge_io_pristine", bridge_io.__file__)
    assert spec is not None and spec.loader is not None
    pristine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pristine)
    assert int(attempts.group(1)) == pristine.IO_ATTEMPTS
    assert int(pause.group(1)) == round(pristine.IO_RETRY_PAUSE_SECONDS * 1000)


def test_curtain_state_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """状态桥协议：Rust 写的 camelCase JSON 可被 server 完整解析；server 的
    pending 写入只碰自己拥有的键位，绝不覆写 Tauri 字段。"""
    state_file = tmp_path / "curtain_state.json"
    state_file.write_text(
        json.dumps(
            {
                "active": True,
                "autoEngaged": True,
                "lastPhysicalInputMs": 42,
                "pendingAutoUnlock": False,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("MYRM_CURTAIN_STATE_FILE", str(state_file))

    state = read_curtain_state()
    assert state is not None
    assert state.active is True
    assert state.last_physical_input_ms == 42
    assert state.pending_auto_unlock is False

    assert mark_pending_auto_unlock() is True
    data = json.loads(state_file.read_text(encoding="utf-8"))
    assert data["pendingAutoUnlock"] is True
    # server 只写 pending 位：Tauri 拥有的字段必须原样保留。
    assert data["active"] is True
    assert data["autoEngaged"] is True
    assert data["lastPhysicalInputMs"] == 42


def test_curtain_state_missing_file_is_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """非桌面端部署（无状态桥文件）静默降级：read → None、mark → False。"""
    monkeypatch.setenv("MYRM_CURTAIN_STATE_FILE", str(tmp_path / "absent.json"))
    assert read_curtain_state() is None
    assert mark_pending_auto_unlock() is False
