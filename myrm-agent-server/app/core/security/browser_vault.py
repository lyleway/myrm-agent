"""SessionVault instance management for browser session persistence.

[INPUT]
- myrm_agent_harness.toolkits.browser::SessionVault (POS: 加密 session 存储)
- myrm_agent_harness.toolkits.browser::FileVaultBackend / load_or_create_key (POS: 文件后端与密钥管理)

[OUTPUT]
- get_global_session_vault: 获取全局 SessionVault 单例（默认智能体的浏览器会话、设置页的会话列表与删除共用）
- get_agent_session_vault: 获取 agent 专属 SessionVault（按 agent_id 物理隔离）
- all_session_vaults: 全局 vault 与磁盘上每个 agent 目录的 vault（撤销某网站的登录时遍历全部已保存会话）
- cleanup_all_agent_vaults: 清理所有 agent vault 中的过期 session
- cleanup_all_vaults: 清理全局 vault 与所有 agent vault 中的过期 session（设置页按钮与定时维护的唯一入口）

[POS]
SessionVault 实例管理。全局 vault 服务默认智能体（`agent_id` 为空或 `default`）的浏览器会话，
以及设置页的已保存会话列表与删除；agent vault 服务自定义智能体，按 agent_id 子目录物理隔离，
防止不同智能体登录同一网站时 session 互相覆盖，代价是设置页的列表读不到它们。
过期清理（`cleanup_all_vaults`）遍历全部 vault。
"""

import logging
import re
from pathlib import Path

from myrm_agent_harness.toolkits.browser import (
    FileVaultBackend,
    SessionVault,
    load_or_create_key,
)

logger = logging.getLogger(__name__)

_global_vault: SessionVault | None = None
# One vault per directory, keyed by the directory name: every caller of a directory shares the vault's lock.
_agent_vaults: dict[str, SessionVault] = {}

_SAFE_DIR_RE = re.compile(r"[^a-zA-Z0-9_\-]")


def _safe_dir_name(agent_id: str) -> str:
    """Sanitize agent_id into a filesystem-safe directory name."""
    return _SAFE_DIR_RE.sub("_", agent_id)[:200]


def _get_state_dir() -> Path:
    from app.config.settings import settings

    return Path(settings.database.state_dir)


def _get_encryption_key() -> bytes:
    key_path = _get_state_dir() / "vault.key"
    return load_or_create_key(key_path)


def get_global_session_vault() -> SessionVault:
    """获取全局 SessionVault 单例（默认智能体的浏览器会话、设置页的会话列表与删除共用）。

    Returns:
        SessionVault 全局实例
    """
    global _global_vault

    if _global_vault is None:
        state_dir = _get_state_dir()
        vault_dir = state_dir / "session_vault"
        encryption_key = _get_encryption_key()
        backend = FileVaultBackend(vault_dir)

        _global_vault = SessionVault(backend, encryption_key)

        logger.info("Global SessionVault initialized (vault_dir=%s)", vault_dir)

    return _global_vault


def get_agent_session_vault(agent_id: str) -> SessionVault:
    """获取 agent 专属 SessionVault（按 agent_id 子目录物理隔离）。

    每个非默认智能体拥有独立的 session 存储目录，防止多智能体
    登录同一网站时 session 互相覆盖。

    Args:
        agent_id: 智能体唯一标识

    Returns:
        该 agent 专属的 SessionVault 实例
    """
    return _agent_vault_in_dir(_safe_dir_name(agent_id))


def _agent_vault_in_dir(dir_name: str) -> SessionVault:
    """Return the SessionVault of the agent directory *dir_name*, creating it on first use."""
    vault = _agent_vaults.get(dir_name)
    if vault is None:
        vault_dir = _get_state_dir() / "session_vault" / dir_name
        vault = SessionVault(FileVaultBackend(vault_dir), _get_encryption_key())
        _agent_vaults[dir_name] = vault
        logger.info("Agent SessionVault initialized (vault_dir=%s)", vault_dir)
    return vault


def _agent_dir_names() -> list[str]:
    """The names of the agent vault directories that exist under session_vault/."""
    vault_root = _get_state_dir() / "session_vault"
    if not vault_root.exists():
        return []
    return [sub_dir.name for sub_dir in vault_root.iterdir() if sub_dir.is_dir()]


def all_session_vaults() -> list[SessionVault]:
    """全局 vault 与磁盘上每个 agent 目录的 vault，用于需要遍历全部已保存会话的操作（如撤销某网站的登录）。"""
    return [get_global_session_vault(), *(_agent_vault_in_dir(name) for name in _agent_dir_names())]


async def cleanup_all_agent_vaults() -> int:
    """清理所有 agent vault 子目录中的过期 session。

    扫描 session_vault/ 下的所有子目录，每个目录使用与在用会话相同的共享实例执行过期清理。

    Returns:
        总共清理的过期 session 数量
    """
    total_removed = 0
    for dir_name in _agent_dir_names():
        try:
            total_removed += await _agent_vault_in_dir(dir_name).cleanup_expired()
        except Exception as exc:
            logger.warning("Failed to cleanup expired sessions in agent directory %s: %s", dir_name, exc)

    return total_removed


async def cleanup_all_vaults() -> int:
    """清理全局 vault 与所有 agent vault 中的过期 session。

    Returns:
        总共清理的过期 session 数量
    """
    removed = await get_global_session_vault().cleanup_expired()
    return removed + await cleanup_all_agent_vaults()
