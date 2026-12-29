"""Agent configuration package — unified export of all config types and utilities.

子模块：
- llm: LLM 与 Agent 配置（LLMConfig, AgentConfig）
- llm_safety: 出站消息的工具调用/结果配对规范化，与中间件链同源（normalize_messages）
- parsers: 路由模型名解析和转换（to_route_model_id, parse_route_model_id）
- file_io: 文件 I/O 资源限制与正则安全配置（FileIOConfig）
- validator: 配置健康检查（ConfigIssue, check_config_health）
- presets: 配置预设（ConfigPreset, BUILTIN_PRESETS）
- provider_routing: 设置界面 provider id 到路由段的映射（BUILTIN_PROVIDER_ROUTE_SEGMENT）
- readiness: 配置完整性检查（ConfigReadinessChecker, ConfigReadinessResult）
- exceptions: 配置异常定义（ConfigIncompleteError, InvalidConfigError）
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.config.exceptions import (
        ConfigIncompleteError,
        ConfigValidationError,
        InvalidConfigError,
    )
    from myrm_agent_harness.agent.config.file_io import DEFAULT_FILE_IO_CONFIG, FileIOConfig
    from myrm_agent_harness.agent.config.llm import AgentConfig, LLMConfig
    from myrm_agent_harness.agent.config.llm_safety import normalize_messages
    from myrm_agent_harness.agent.config.parsers import parse_route_model_id, to_route_model_id
    from myrm_agent_harness.agent.config.presets import BUILTIN_PRESETS, ConfigPreset
    from myrm_agent_harness.agent.config.provider_routing import (
        BUILTIN_PROVIDER_MODELS_DEV_IDS,
        BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID,
        BUILTIN_PROVIDER_ROUTE_SEGMENT,
        CATALOG_PROVIDER_FAMILY_ALIASES,
        canonical_catalog_provider_family,
        catalog_provider_matches_owner,
    )
    from myrm_agent_harness.agent.config.readiness import ConfigReadinessChecker, ConfigReadinessResult
    from myrm_agent_harness.agent.config.validator import ConfigIssue, check_config_health

__all__ = [
    "BUILTIN_PRESETS",
    "BUILTIN_PROVIDER_MODELS_DEV_IDS",
    "BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID",
    "BUILTIN_PROVIDER_ROUTE_SEGMENT",
    "CATALOG_PROVIDER_FAMILY_ALIASES",
    "DEFAULT_FILE_IO_CONFIG",
    "AgentConfig",
    "ConfigIncompleteError",
    "ConfigIssue",
    "ConfigPreset",
    "ConfigReadinessChecker",
    "ConfigReadinessResult",
    "ConfigValidationError",
    "FileIOConfig",
    "InvalidConfigError",
    "LLMConfig",
    "canonical_catalog_provider_family",
    "catalog_provider_matches_owner",
    "check_config_health",
    "normalize_messages",
    "parse_route_model_id",
    "to_route_model_id",
]

_LAZY_IMPORTS = {
    "ConfigIncompleteError": ("myrm_agent_harness.agent.config.exceptions", "ConfigIncompleteError"),
    "ConfigValidationError": ("myrm_agent_harness.agent.config.exceptions", "ConfigValidationError"),
    "InvalidConfigError": ("myrm_agent_harness.agent.config.exceptions", "InvalidConfigError"),
    "DEFAULT_FILE_IO_CONFIG": ("myrm_agent_harness.agent.config.file_io", "DEFAULT_FILE_IO_CONFIG"),
    "FileIOConfig": ("myrm_agent_harness.agent.config.file_io", "FileIOConfig"),
    "AgentConfig": ("myrm_agent_harness.agent.config.llm", "AgentConfig"),
    "LLMConfig": ("myrm_agent_harness.agent.config.llm", "LLMConfig"),
    "normalize_messages": ("myrm_agent_harness.agent.config.llm_safety", "normalize_messages"),
    "parse_route_model_id": ("myrm_agent_harness.agent.config.parsers", "parse_route_model_id"),
    "to_route_model_id": ("myrm_agent_harness.agent.config.parsers", "to_route_model_id"),
    "BUILTIN_PRESETS": ("myrm_agent_harness.agent.config.presets", "BUILTIN_PRESETS"),
    "ConfigPreset": ("myrm_agent_harness.agent.config.presets", "ConfigPreset"),
    "BUILTIN_PROVIDER_MODELS_DEV_IDS": (
        "myrm_agent_harness.agent.config.provider_routing",
        "BUILTIN_PROVIDER_MODELS_DEV_IDS",
    ),
    "BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID": (
        "myrm_agent_harness.agent.config.provider_routing",
        "BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID",
    ),
    "BUILTIN_PROVIDER_ROUTE_SEGMENT": (
        "myrm_agent_harness.agent.config.provider_routing",
        "BUILTIN_PROVIDER_ROUTE_SEGMENT",
    ),
    "CATALOG_PROVIDER_FAMILY_ALIASES": (
        "myrm_agent_harness.agent.config.provider_routing",
        "CATALOG_PROVIDER_FAMILY_ALIASES",
    ),
    "canonical_catalog_provider_family": (
        "myrm_agent_harness.agent.config.provider_routing",
        "canonical_catalog_provider_family",
    ),
    "catalog_provider_matches_owner": (
        "myrm_agent_harness.agent.config.provider_routing",
        "catalog_provider_matches_owner",
    ),
    "ConfigReadinessChecker": ("myrm_agent_harness.agent.config.readiness", "ConfigReadinessChecker"),
    "ConfigReadinessResult": ("myrm_agent_harness.agent.config.readiness", "ConfigReadinessResult"),
    "ConfigIssue": ("myrm_agent_harness.agent.config.validator", "ConfigIssue"),
    "check_config_health": ("myrm_agent_harness.agent.config.validator", "check_config_health"),
}

if __debug__:
    _lazy_set = set(_LAZY_IMPORTS.keys())
    _all_set = set(__all__)
    _extra = _lazy_set - _all_set
    if _extra:
        raise RuntimeError(f"agent.config: _LAZY_IMPORTS has symbols not in __all__: {_extra}")


def __getattr__(name: str) -> object:
    """Lazy load agent.config components on first access."""
    if name in _LAZY_IMPORTS:
        from importlib import import_module

        module_path, attr_name = _LAZY_IMPORTS[name]
        module = import_module(module_path)
        value = getattr(module, attr_name)
        globals()[name] = value
        return value

    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
