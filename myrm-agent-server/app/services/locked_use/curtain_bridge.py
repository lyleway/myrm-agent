"""帷幕状态桥 — server 与 Tauri 共享的 curtain_state.json 读写。

[INPUT]
- MYRM_CURTAIN_STATE_FILE / MYRM_DESKTOP_RUNTIME_FILE / MYRM_SHELL_PID 环境变量（Tauri python_backend 注入；POS: 桌面端文件桥路径与壳进程身份）
- Tauri commands::privacy_curtain_state（POS: 帷幕状态桥，curtain_state.json 的 Tauri 侧唯一读写入口）
- app.services.locked_use.bridge_io（POS: 对整文件替换瞬间的瞬时错误做有限重试的读取与替换）

[OUTPUT]
- read_curtain_state / mark_pending_auto_unlock / clear_pending_auto_unlock
- CurtainBridgeState / EXCLUDED_CAPTURE_TITLES（POS: CU 截图排除通道的窗口 title 契约，注入由 unattended.attach_desktop_session 调 harness 完成）
- shell_alive / SHELL_PID_ENV（POS: 壳存活判定与跨进程契约名）

[POS]
server 无人值守编排与 Tauri 帷幕状态机的唯一共享通道。
读侧（watcher/goal 截图）对文件缺失、损坏或不是 JSON 对象一律返回 None（非桌面端部署
零此文件）；None 表示「读不出」，不是「没有租约」——租约属主是服务端内存里的持有标记，
持租约的 watcher 在 None 时仍走租约出口，壳存活由 ``shell_alive`` 判定。写侧仅
pendingAutoUnlock 租约位（active/autoEngaged/lastPhysicalInputMs/relockError
归 Tauri 所有，server 绝不覆写）。该位是**电平**而非脉冲：服务端持有
代解锁租约期间保持置位（桌面壳据此维持帷幕遮蔽），仅在确认回锁后清除。
双方都以整文件原子替换写入（读者不会读到撕裂文档）；Windows 上读者撞上对方的替换会短暂得到
「文件不存在」或「拒绝访问」，所以读与读-改-写的读取都经 bridge_io 重试，耗尽预算仍不存在才算缺失。
无文件锁，读-改-写之间的并发写入可能丢失一次更新，仅当 Tauri 恰在同一毫秒因物理输入写盘时发生：
被覆盖的清除只让帷幕多保持（安全方向），被覆盖的置位会使帷幕提前收起。

状态文件里的 active 只是壳最后一次写下的声明：帷幕窗口、输入守卫都活在壳进程里，
壳崩溃/被强杀后文件不会被任何人更新。因此读侧把 ``CurtainBridgeState.active``
定义为**有效**帷幕态（文件 active ∧ 壳存活），代解锁授权、手机端「屏幕已保护」
徽标等所有消费方读到的都是真实遮蔽状态；``shell_alive`` 单独暴露，供 watcher
在有报告与无报告两种情况下区分「主人撤下帷幕（人在场，不反锁）」与「壳失联（无人遮蔽，必须回锁）」。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

from app.services.locked_use.bridge_io import read_text_retrying, replace_retrying

logger = logging.getLogger(__name__)

# 与 Tauri privacy_curtain 窗口 title 的跨进程契约（勿单侧改名）。
EXCLUDED_CAPTURE_TITLES: tuple[str, ...] = ("Privacy Curtain",)

# 与 Tauri python_backend 注入的壳进程 PID 环境变量的跨进程契约（勿单侧改名）。
# 壳崩溃后 server 会被 init 收养，getppid 不再指向壳，所以壳身份必须由壳显式注入。
SHELL_PID_ENV = "MYRM_SHELL_PID"

# 与 Tauri desktop_runtime_state 的跨进程契约（勿单侧改名）。
DESKTOP_RUNTIME_FILE_ENV = "MYRM_DESKTOP_RUNTIME_FILE"

# 静默期：帷幕上最近物理输入后 N 秒内不代解锁（防反复触碰驱动的解锁死循环）。
QUIET_PERIOD_SECONDS = 300.0
# 代解锁密码错误重试上限（超限暂停编排；用户亲自解锁自然恢复）。
MAX_UNLOCK_ATTEMPTS = 3


def locked_use_enabled_from_env() -> bool:
    """Spawn-time fallback：Tauri 在 Sidecar 启动时注入 MYRM_LOCKED_USE_ENABLED。

    非桌面端部署（未注入）恒 False：代解锁仅存在于 Tauri 桌面端授权场景。
    """
    return os.environ.get("MYRM_LOCKED_USE_ENABLED", "").strip().lower() in ("1", "true", "yes")


def _parse_locked_use_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("1", "true", "yes"):
            return True
        if normalized in ("0", "false", "no", ""):
            return False
    return None


def _locked_use_enabled_from_runtime_file() -> bool | None:
    """读取 desktop_runtime.json；路径未注入时返回 None（非桌面 Sidecar）。"""
    path_raw = os.environ.get(DESKTOP_RUNTIME_FILE_ENV, "").strip()
    if not path_raw:
        return None
    path = Path(path_raw)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Desktop runtime bridge read failed: %s", exc)
        return False
    if not isinstance(raw, dict):
        return False
    for key in ("lockedUseEnabled", "locked_use_enabled"):
        if key in raw:
            parsed = _parse_locked_use_bool(raw[key])
            if parsed is not None:
                return parsed
    return False


def locked_use_enabled() -> bool:
    """离席授权 SSOT：runtime 文件优先，spawn env 兜底。

    保存设置后 Tauri 写盘即可生效，无需重启 Sidecar。
    """
    runtime = _locked_use_enabled_from_runtime_file()
    if runtime is not None:
        return runtime
    return locked_use_enabled_from_env()


@dataclass(frozen=True)
class CurtainBridgeState:
    """curtain_state.json 的 server 侧只读快照。

    ``active`` 是有效帷幕态（文件 active ∧ 壳存活），不是文件原值。
    """

    active: bool
    last_physical_input_ms: int
    pending_auto_unlock: bool
    shell_alive: bool

    @property
    def quiet_period_elapsed(self) -> bool:
        """最近物理输入距今是否已超过静默期。"""
        elapsed_ms = time.time() * 1000 - self.last_physical_input_ms
        return elapsed_ms / 1000.0 >= QUIET_PERIOD_SECONDS


def curtain_state_path() -> Path | None:
    """状态桥文件路径；非 Tauri 桌面端部署（未注入环境变量）返回 None。"""
    raw = os.environ.get("MYRM_CURTAIN_STATE_FILE", "").strip()
    return Path(raw) if raw else None


def shell_alive() -> bool:
    """桌面壳进程是否仍存活（存在、非僵尸、且仍是拉起本 server 的那个壳）。

    壳消失后状态文件里的 active 只是它的遗言。PID 未注入或非法一律按失联处理
    （fail-closed）：状态桥存在而壳身份不明时，宁可不代解锁。

    壳先于它拉起的 server 启动，所以壳的 PID 一旦被无关进程复用，复用者必晚于本进程
    创建——以创建时间先后识别复用，无需记录基线；只在同一时钟粒度内才会把同刻进程当作壳。
    """
    raw = os.environ.get(SHELL_PID_ENV, "").strip()
    if not raw.isdecimal() or int(raw) <= 0:
        return False
    try:
        shell = psutil.Process(int(raw))
        if shell.status() == psutil.STATUS_ZOMBIE:
            return False
        shell_created_at: float = shell.create_time()
        server_created_at: float = psutil.Process().create_time()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    return shell_created_at <= server_created_at


def read_curtain_state() -> CurtainBridgeState | None:
    """读帷幕状态；路径未配置、文件缺失、损坏或瞬时错误耗尽重试预算时返回 None。

    None 是「读不出」，不是「没有租约」。未持租约的调用方（授权闸口、对外载荷）可按
    未拉帷幕处理；已持租约的 watcher 必须保留持有事实，改用 ``shell_alive`` 判定壳存活。
    """
    path = curtain_state_path()
    if path is None:
        return None
    try:
        data = json.loads(read_text_retrying(path))
        if not isinstance(data, dict):
            logger.warning("Curtain state bridge read failed: document is not a JSON object")
            return None
        alive = shell_alive()
        return CurtainBridgeState(
            active=bool(data.get("active", False)) and alive,
            last_physical_input_ms=int(data.get("lastPhysicalInputMs", 0)),
            pending_auto_unlock=bool(data.get("pendingAutoUnlock", False)),
            shell_alive=alive,
        )
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as error:
        logger.warning("Curtain state bridge read failed: %s", error)
        return None


def _write_pending_flag(value: bool) -> bool:
    """Set the server-owned lease bit; False when the bridge file is unusable.

    The file is replaced atomically: the desktop shell polls it every second and a
    truncated document would read as the default (inactive) state.
    """
    path = curtain_state_path()
    if path is None:
        return False
    temp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        data = json.loads(read_text_retrying(path))
        if not isinstance(data, dict):
            return False
        data["pendingAutoUnlock"] = value
        temp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        replace_retrying(temp_path, path)
        return True
    except FileNotFoundError:
        # No state to edit: the shell has not created the bridge file yet. Not a fault.
        return False
    except (OSError, ValueError) as error:
        logger.warning("Curtain pending flag write failed: %s", error)
        with contextlib.suppress(OSError):
            temp_path.unlink(missing_ok=True)
        return False


def mark_pending_auto_unlock() -> bool:
    """Acquire/hold the unlock lease: the desktop shell keeps the curtain up.

    The flag is a *level*, not a pulse: the shell never consumes it on a tick.
    It stays set for as long as we keep the screen unlocked and is released by
    :func:`clear_pending_auto_unlock` after a verified re-lock. The only other
    writer is the shell's input guard, which clears it together with a lock
    request when someone physically touches the curtain. If this process dies
    mid-lease the flag stays set, so the display remains covered (fail-safe)
    until the next process adopts and releases it.
    """
    return _write_pending_flag(True)


def clear_pending_auto_unlock() -> bool:
    """Release the unlock lease after the screen is verifiably locked again."""
    return _write_pending_flag(False)


def curtain_status_payload() -> dict[str, object]:
    """帷幕状态的对外载荷（HTTP 响应与移动端 hub 共用的单一映射）。

    非桌面端部署（无状态桥文件）返回 ``available=False``，消费方据此隐藏帷幕 UI。
    ``active`` 是有效帷幕态：壳已失联时为 False，手机端不会再显示「屏幕已保护」。
    """
    state = read_curtain_state()
    if state is None:
        return {"available": False, "active": False}
    return {"available": True, "active": state.active}
