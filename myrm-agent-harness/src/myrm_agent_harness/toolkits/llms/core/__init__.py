"""LLM core: LLM classes, manager, and strategy-aware credential pool."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.llms.core.credential_pool import (
        CredentialPool,
        CredentialPoolStrategy,
        normalize_api_keys,
    )
    from myrm_agent_harness.toolkits.llms.core.key_pool_llm import KeyPoolLLM
    from myrm_agent_harness.toolkits.llms.core.llm import TransportChatModel, create_chat_model
    from myrm_agent_harness.toolkits.llms.core.manager import LLMManager, llm_manager

_EXPORTS: dict[str, tuple[str, str]] = {
    "TransportChatModel": ("myrm_agent_harness.toolkits.llms.core.llm", "TransportChatModel"),
    "CredentialPool": ("myrm_agent_harness.toolkits.llms.core.credential_pool", "CredentialPool"),
    "CredentialPoolStrategy": ("myrm_agent_harness.toolkits.llms.core.credential_pool", "CredentialPoolStrategy"),
    "KeyPoolLLM": ("myrm_agent_harness.toolkits.llms.core.key_pool_llm", "KeyPoolLLM"),
    "LLMManager": ("myrm_agent_harness.toolkits.llms.core.manager", "LLMManager"),
    "create_chat_model": ("myrm_agent_harness.toolkits.llms.core.llm", "create_chat_model"),
    "llm_manager": ("myrm_agent_harness.toolkits.llms.core.manager", "llm_manager"),
    "normalize_api_keys": ("myrm_agent_harness.toolkits.llms.core.credential_pool", "normalize_api_keys"),
}

__all__ = [
    "TransportChatModel",
    "CredentialPool",
    "CredentialPoolStrategy",
    "KeyPoolLLM",
    "LLMManager",
    "create_chat_model",
    "llm_manager",
    "normalize_api_keys",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
