"""帷幕状态桥的文件原语 — 对整文件替换瞬间的瞬时错误做有限重试。

[INPUT]
- 标准库 os / time / pathlib（POS: 文件读取、原子替换、重试间隔）

[OUTPUT]
- read_text_retrying: 读文本；文件暂时不存在或被拒绝时重试，预算耗尽才抛出
- replace_retrying: os.replace；目标被占住而被拒绝时重试，预算耗尽才抛出
- IO_ATTEMPTS / IO_RETRY_PAUSE_SECONDS: 重试预算（与 Tauri privacy_curtain_state_io 同值，跨语言契约）

[POS]
curtain_bridge 的 I/O 底座。Windows 上读者撞上另一进程的整文件替换，会得到「文件不存在」或「拒绝访问」，
重试之后都会读到完整文档；一次 FileNotFoundError 因此不是「没有状态」的结论，只有耗尽预算仍不存在才是。
只在出错时才睡眠，正常路径零开销；耗尽预算至少要 90 ms（9 次 10 ms 睡眠，实际略高）。
本文件只依赖标准库：壳侧的跨进程测试按路径单独加载它，测的就是生产代码。
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

# 与 Tauri commands/privacy_curtain_state_io.rs 的 IO_ATTEMPTS / IO_RETRY_PAUSE 同值（勿单侧改动）。
IO_ATTEMPTS = 10
IO_RETRY_PAUSE_SECONDS = 0.01

_T = TypeVar("_T")


def _retrying(operation: Callable[[], _T], transient: tuple[type[OSError], ...]) -> _T:
    """重试 ``transient`` 里的错误直到成功或预算耗尽；耗尽时抛出最后一次的错误。"""
    attempt = 1
    while True:
        try:
            return operation()
        except transient:
            if attempt >= IO_ATTEMPTS:
                raise
            attempt += 1
            time.sleep(IO_RETRY_PAUSE_SECONDS)


def read_text_retrying(path: Path) -> str:
    """读 UTF-8 文本；对方恰在替换文件时的 FileNotFoundError / PermissionError 重试后即好。"""
    return _retrying(lambda: path.read_text(encoding="utf-8"), (FileNotFoundError, PermissionError))


def replace_retrying(source: Path, target: Path) -> None:
    """``os.replace``；目标恰被对方占着时的 PermissionError 重试后即好（源文件丢失不是瞬时错误）。"""
    _retrying(lambda: os.replace(source, target), (PermissionError,))
