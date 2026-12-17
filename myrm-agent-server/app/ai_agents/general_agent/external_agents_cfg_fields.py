"""Parsers for the single fields of one external-agent config entry.

[INPUT]
- myrm_agent_harness.toolkits.acp.drivers::command_driver (POS: The agent a command is, when a driver names it) [lazy]
- myrm_agent_harness.toolkits.acp.auth::is_valid_account_name (POS: Whether a name is one an account can have) [lazy]
- myrm_agent_harness.toolkits.acp.types::AuthMode, PermissionMode (POS: ACP runtime config contract) [TYPE_CHECKING]
- app.platform_utils.deployment_capabilities::get_deployment_capabilities (POS: whether the deployment keeps subscription logins)
- app.config.settings::settings (POS: Gateway wall-clock ceiling that bounds a delegated turn) [lazy]

[OUTPUT]
- _auth_mode / _permission_mode / _ask_mode / _share_memory / _cfg_int / _turn_timeout / _normalized_env / _account: Config parsing helpers (the memory of the user is shared with an agent only when its config says ``shareMemory: true``, exactly; a deployment that keeps no subscription logins resolves every auth mode to api_key; an unknown permission mode fails closed to safe; only a custom ACP agent has an ``askMode``, the session mode the user says it asks in; the turn timeout defaults to 30 min and stays under the Gateway ceiling; the account is the one a name allows, or none)

[POS]
GeneralAgent 外部 Agent 配置条目的字段解析层：每个字段在这里变成运行时可以信任的值（未知权限模式失败即收紧、
部署不允许订阅登录时一律 api_key、记忆只在显式同意时共享、回合超时受 Gateway 上限约束）。
归一化、指纹与池注册在 external_agents_runtime_config.py 里组合这些解析。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.platform_utils.deployment_capabilities import get_deployment_capabilities

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.acp.types import AuthMode, PermissionMode

logger = logging.getLogger(__name__)

_DEFAULT_TURN_TIMEOUT_SECONDS = 1800
# A delegated turn is cut by the Gateway's wall-clock ceiling anyway; ending it a little earlier lets the
# runtime stop the CLI itself and report a timeout the user can read.
_CEILING_MARGIN_SECONDS = 60


def _auth_mode(cfg: dict[str, object]) -> AuthMode:
    """Resolve the configured auth mode, defaulting to subscription (use login state).

    A deployment that does not allow subscription login runs every delegated CLI on an API key whatever the stored
    config says, so a login left on the host cannot carry delegated work onto someone's subscription.
    """
    if not get_deployment_capabilities().allows_subscription_login:
        return "api_key"
    return "api_key" if cfg.get("authMode") == "api_key" else "subscription"


def _permission_mode(cfg: dict[str, object]) -> PermissionMode:
    """Resolve the configured permission mode; a missing or unknown value fails closed to ``safe``.

    The harness refuses to launch under a mode name it does not know, so the name is validated here instead.
    """
    match cfg.get("permissionMode"):
        case "allow_all":
            return "allow_all"
        case "safe" | None:
            return "safe"
        case other:
            logger.warning("Unknown external agent permissionMode %r; using 'safe'", other)
            return "safe"


def _ask_mode(cfg: dict[str, object], command: str, backend_type: str) -> str | None:
    """The session mode the user says a custom ACP agent asks the host in, or ``None``.

    A known agent's mode is its contract's, and only an ACP agent has one: a stored value for any other is not passed on.
    """
    from myrm_agent_harness.toolkits.acp.drivers import command_driver

    raw = cfg.get("askMode")
    if backend_type != "acp" or command_driver(command) is not None or not isinstance(raw, str):
        return None
    return raw.strip() or None


def _share_memory(cfg: dict[str, object]) -> bool:
    """Whether the user chose to share their memory with this agent: only an explicit ``true`` counts (a consent)."""
    return cfg.get("shareMemory") is True


def _cfg_int(cfg: dict[str, object], key: str, default: int) -> int:
    """Extract an int value from a config dict with safe fallback."""
    v = cfg.get(key, default)
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    if isinstance(v, str):
        try:
            return int(v.strip())
        except ValueError:
            return default
    return default


def _turn_timeout(cfg: dict[str, object]) -> int:
    """Whole-turn time limit of a delegated CLI turn.

    A missing or non-positive value means the default, which is generous because a CLI turn that edits
    code and runs tests takes minutes; the Gateway's wall-clock ceiling caps it.
    """
    from app.config.settings import settings

    value = _cfg_int(cfg, "timeout", _DEFAULT_TURN_TIMEOUT_SECONDS)
    if value <= 0:
        logger.warning("Invalid external agent timeout %r; using %ds", cfg.get("timeout"), _DEFAULT_TURN_TIMEOUT_SECONDS)
        value = _DEFAULT_TURN_TIMEOUT_SECONDS
    ceiling = int(settings.agent.execution_hard_ceiling) - _CEILING_MARGIN_SECONDS
    return min(value, max(ceiling, 1))


def _normalized_env(cfg: dict[str, object]) -> dict[str, str] | None:
    """Return a stable env mapping used by RuntimeConfig or None."""
    raw_env = cfg.get("env")
    if not isinstance(raw_env, dict):
        return None

    normalized: dict[str, str] = {}
    for raw_key, raw_value in raw_env.items():
        key = raw_key if isinstance(raw_key, str) else str(raw_key)
        normalized[key] = raw_value if isinstance(raw_value, str) else str(raw_value)

    if not normalized:
        return None
    return {key: normalized[key] for key in sorted(normalized)}


def _account(cfg: dict[str, object]) -> str | None:
    """The account the agent runs as, or ``None`` for the CLI's own login; a name no account can have raises ``ValueError``."""
    from myrm_agent_harness.toolkits.acp.auth import is_valid_account_name

    raw = cfg.get("account")
    if raw is None or raw == "":
        return None
    if isinstance(raw, str) and is_valid_account_name(raw):
        return raw
    msg = f"invalid account name {raw!r}"
    raise ValueError(msg)
