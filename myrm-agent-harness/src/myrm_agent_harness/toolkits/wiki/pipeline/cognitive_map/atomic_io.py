"""Atomic text writes for OKF cognitive map artifacts.

[INPUT]
- myrm_agent_harness.infra.atomic_write::atomic_write (POS: UTF-8 encode-before-truncate temp file + fsync + replace)

[OUTPUT]
- atomic_write_text: atomic write helper delegating to ``infra.atomic_write.atomic_write``

[POS]
OKF 认知地图底层原子写入工具函数。
"""

from __future__ import annotations

from pathlib import Path

from myrm_agent_harness.infra.atomic_write import atomic_write


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text via encode-first temp file, fsync, and replace."""
    atomic_write(path, content, mode=None)
