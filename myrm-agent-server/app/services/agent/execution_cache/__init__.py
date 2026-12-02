"""Chat-scoped SkillAgent execution cache public exports.

[INPUT]
- execution_cache.fingerprint::build_execution_scope_key, compute_execution_fingerprint (POS: execution_cache 指纹层，把 build 期固化的配置稳定哈希为 scope key)
- execution_cache.registry::get_execution_cache (POS: chat 级 BuiltExecutionUnit 池)
- execution_cache.session_lifecycle::finalize_agent_session, hand_back_pooled_unit (POS: pooled 回合单元交还、解除引用 / ephemeral 收尾)
- execution_cache.stdio_secrets::read_stdio_secrets_digest (POS: stdio MCP 服务器启动所用密钥已存值的摘要，由调用方交给指纹)
- execution_cache.types::BuiltExecutionUnit, ExecutionMode (POS: execution_cache 类型层，pooled/ephemeral 模式与可复用构建单元)
- execution_cache.unit_ops::apply_built_unit, capture_built_unit, detach_wrapper_refs (POS: execution_cache 单元操作，在 GeneralAgent 与 BuiltExecutionUnit 间迁移重资源引用)

[OUTPUT]
- ChatAgentExecutionCache, ExecutionMode, fingerprint helpers (含 ``read_stdio_secrets_digest``), unit apply/capture

[POS]
execution_cache 包入口。WebUI/Channel 复用 BuiltExecutionUnit；Cron/Eval 走 ephemeral。
"""

from app.services.agent.execution_cache.fingerprint import (
    build_execution_scope_key,
    compute_execution_fingerprint,
)
from app.services.agent.execution_cache.registry import (
    ChatAgentExecutionCache,
    close_execution_cache_for_chat,
    close_execution_cache_for_chat_all_agents,
    get_execution_cache,
)
from app.services.agent.execution_cache.session_lifecycle import (
    finalize_agent_session,
    hand_back_pooled_unit,
    resolve_execution_mode,
)
from app.services.agent.execution_cache.stdio_secrets import read_stdio_secrets_digest
from app.services.agent.execution_cache.types import BuiltExecutionUnit, ExecutionMode
from app.services.agent.execution_cache.unit_ops import (
    apply_built_unit,
    capture_built_unit,
    detach_wrapper_refs,
)

__all__ = [
    "BuiltExecutionUnit",
    "ChatAgentExecutionCache",
    "ExecutionMode",
    "apply_built_unit",
    "build_execution_scope_key",
    "capture_built_unit",
    "close_execution_cache_for_chat",
    "close_execution_cache_for_chat_all_agents",
    "compute_execution_fingerprint",
    "detach_wrapper_refs",
    "finalize_agent_session",
    "get_execution_cache",
    "hand_back_pooled_unit",
    "read_stdio_secrets_digest",
    "resolve_execution_mode",
]
