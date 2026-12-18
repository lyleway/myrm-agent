"""Agent core runtime types.

1. 本文件的 INPUT/OUTPUT/POS 注释

[INPUT]
- core.security.redact::redact_sensitive_text (POS: Full redactor: assignments, header lines, connection strings, token shapes)
- utils.token_economics.usage_ledger::DROPPED_STREAM_FINISH_REASON (POS: 断流 finish_reason 遥测哨兵)
- utils.token_economics.tracker::TokenUsage (POS: Token 使用追踪类型，记录 prompt/completion/total tokens)
- agent.security.types::SecurityConfig (POS: 工具执行安全配置)
- streaming.types::ContextBudgetSnapshot (POS: 上下文预算快照)

[OUTPUT]
- CompletionStatus: LLM 回复完成状态枚举（COMPLETE, TRUNCATED, CONTENT_FILTERED）
- map_to_completion_status(): 将 LLM 提供商原始 finish_reason（含断流哨兵）映射为领域枚举
- AgentRunStatistics: Agent 执行统计数据类（duration, tool_call_count, token_usage, completion_status 等），`record_error()` 以脱敏后的文本记录运行失败
- QuoteAttachment: 划词引用附件（source_message_id, quoted_text），通过 HumanMessage.additional_kwargs 传递给 inject_ephemeral_quote()
- WorkspaceBinding: Agent 运行工作区绑定配置（mode, root_path, chat_id, task_id）
- AgentRuntimeSpec: Agent 运行时规范（agent_id, name, system_prompt, allowed_tools, skill_ids 等），Server 层编译、Harness 层执行
- AgentRuntimeConfig: Agent 运行时配置（recursion_limit, timeout_seconds, collect_artifacts, security_config）

[POS]
Agent core runtime type definitions. Defines completion status, run statistics, quote attachments, workspace bindings, and runtime specs.

"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from myrm_agent_harness.core.security.redact import redact_sensitive_text
from myrm_agent_harness.utils.token_economics.tracker import TokenUsage
from myrm_agent_harness.utils.token_economics.usage_ledger import (
    DROPPED_STREAM_FINISH_REASON,
)

if TYPE_CHECKING:
    from myrm_agent_harness.agent.security.types import SecurityConfig
    from myrm_agent_harness.agent.streaming.types import ContextBudgetSnapshot
    from myrm_agent_harness.toolkits.mcp.config import MCPConfig


class CompletionStatus(StrEnum):
    """LLM response completion status — domain enum, provider-agnostic."""

    COMPLETE = "complete"
    TRUNCATED = "truncated"
    CONTENT_FILTERED = "filtered"


_TRUNCATED_REASONS = frozenset({"length", "max_tokens"})
_FILTERED_REASONS = frozenset(
    {
        "content_filter",
        "refusal",
        "SAFETY",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "RECITATION",
        "IMAGE_SAFETY",
    }
)


def map_to_completion_status(raw_finish_reason: str | None) -> CompletionStatus:
    """Map LLM provider's raw finish_reason to domain enum.

    OpenAI/DeepSeek/Moonshot: stop → COMPLETE, length → TRUNCATED, content_filter → CONTENT_FILTERED
    Anthropic:  end_turn → COMPLETE, max_tokens → TRUNCATED, refusal → CONTENT_FILTERED
    Gemini:     STOP → COMPLETE, MAX_TOKENS → TRUNCATED, SAFETY/BLOCKLIST/... → CONTENT_FILTERED

    A stream that ended without the provider's final chunk carries the
    ``DROPPED_STREAM_FINISH_REASON`` sentinel; the cut-off answer may be missing
    its tail, so it maps to TRUNCATED rather than being reported as COMPLETE.
    """
    if raw_finish_reason in _TRUNCATED_REASONS or raw_finish_reason == DROPPED_STREAM_FINISH_REASON:
        return CompletionStatus.TRUNCATED
    if raw_finish_reason in _FILTERED_REASONS:
        return CompletionStatus.CONTENT_FILTERED
    return CompletionStatus.COMPLETE


@dataclass
class AgentRunStatistics:
    """Agent execution statistics."""

    total_duration_seconds: float = 0.0
    node_execution_count: int = 0
    tool_call_count: int = 0
    message_chunk_count: int = 0
    was_cancelled: bool = False
    error_message: str | None = None
    token_usage: TokenUsage | None = None
    model_usage: dict[str, dict[str, object]] | None = None
    primary_model: str | None = None
    cost_usd: float = 0.0
    cost_status: str = "unknown"
    completion_status: CompletionStatus = CompletionStatus.COMPLETE
    compression_exhausted: bool = False
    context_budget: ContextBudgetSnapshot | None = None

    def record_error(self, error_type: str, message: str) -> None:
        """Keep the run's failure as text with credentials masked.

        The text leaves the process in the SESSION_END hook payload, so a key a provider echoed back in its
        error message never reaches a hook endpoint.
        """
        self.error_message = redact_sensitive_text(f"{error_type}: {message}")


@dataclass(frozen=True, slots=True)
class QuoteAttachment:
    """划词引用附件，用于在当前轮次瞬态注入引用文本。

    业务层（Server）接收前端划词引用请求时构建此对象，
    通过 HumanMessage.additional_kwargs 传递给 Harness 层。
    Harness 的 inject_ephemeral_quote() 将引用原文以 <quoted_context>
    XML 标签内联到当前 HumanMessage.content 中（阅后即焚）。
    DB 保存的是用户原始文本，下一轮从 DB 重建历史时引用自然消失，
    历史消息零修改，Prompt Cache 前缀保持稳定。

    Attributes:
        source_message_id: 被引用的原始消息的数据库 ID。
        quoted_text: 用户划选的纯文本内容。
    """

    source_message_id: str
    quoted_text: str


@dataclass(frozen=True, slots=True)
class WorkspaceBinding:
    """Workspace binding configuration for an agent run.

    Defines the root path and mode for the execution workspace, replacing the
    implicit reliance on session_id.
    """

    mode: str  # "chat", "background", or "subagent"
    root_path: str
    chat_id: str | None = None
    task_id: str | None = None


@dataclass(frozen=True, slots=True)
class AgentRuntimeSpec:
    """The single source of truth for creating and running an agent.

    This specification encapsulates all runtime configuration, replacing fragmented
    parameters. It is compiled by the Server layer and executed by the Harness layer.
    """

    agent_id: str | None
    name: str
    system_prompt: str | None

    # --- Capabilities ---
    allowed_tools: list[str] = field(default_factory=list)
    no_builtin_tools: bool = False
    """When True, leaves out every built-in meta tool and the skill catalog that sends the model to them.

    Tools the host passes in and middleware tools stay; the turn receipt still lists the bound skills. The
    catalog stays out even when a host tool shares the name of ``skill_select_tool`` or ``skill_search_tool``.
    What a host tool's own text tells the model is the host's to keep true: the skill market tool
    (``create_skill_market_tool``) sends the model to the skill catalog and ``skill_select_tool``, so a host that
    sets this leaves it unmounted.
    """
    tool_groups: list[str] = field(default_factory=list)
    skill_ids: list[str] = field(default_factory=list)
    skill_configs: dict[str, dict[str, object]] | None = None
    mcp_servers: list[MCPConfig] = field(default_factory=list)
    openapi_services: list[dict[str, object]] = field(default_factory=list)

    # --- Runtime Policies ---
    workspace_binding: WorkspaceBinding | None = None
    # User-facing turn budget (1 turn = 1 LLM tool round); the harness maps it
    # to ``2 * max_iterations`` LangGraph nodes (each turn consumes model +
    # tools nodes). Aligned with subagent ``max_turns`` semantics.
    max_iterations: int = 50

    # --- Additional Config ---
    locale: str | None = None
    prompt_locale: str | None = None
    channel_name: str | None = None
    security_config: SecurityConfig | None = None
    engine_params: dict[str, object] | None = None
    max_context_tokens: int | None = None
    """The context window of the agent's model in tokens, as the host's model settings state it.

    The window decides how many external tool schemas the agent is given. ``None`` leaves it to what the model object
    reports (``get_model_context_limit``); a window nobody knows is planned for as a large one. It is read once, when
    the agent is assembled. Compaction and summary thresholds do not read it: they read the per-request
    ``AgentContext.max_context_tokens`` (128,000 when absent), so give both places the same window.
    """


@dataclass(frozen=True, slots=True)
class EngineParams:
    """Tunable parameters for the agent execution engine (middlewares)."""

    # Tool calls one run may make, all tools and ``bash_code_execute_tool`` alone; a call past the cap is answered
    # with an error result instead of running. ``None`` sets no cap: a run is bounded by its round budget and the
    # loop guards.
    max_tool_calls: int | None = None
    max_bash_calls: int | None = None
    max_replan_attempts: int = field(default=3)
    enable_replan: bool = field(default=True)
    enable_context_compression: bool = field(default=True)
    enable_active_tool_prune: bool = field(default=True)
    active_prune_threshold_tokens: int = field(default=2048)
    # Sent to the provider as ``parallel_tool_calls`` with every model call that offers tools; ``None`` leaves the
    # provider's default.
    enable_parallel_tool_calls: bool | None = field(default=None)
    timeout_seconds: int | None = field(default=None)


@dataclass(frozen=True, slots=True)
class AgentRuntimeConfig:
    """Agent runtime configuration (distinct from config.llm.AgentConfig which is the full config bundle)."""

    # Model rounds the run may take, two a round (a bare model/tools loop's steps); the runtime scales the
    # graph's own step limit to the middleware chain it was built with.
    recursion_limit: int = field(default=50)
    timeout_seconds: int | None = field(default=None)
    collect_artifacts: bool = field(default=False)
    security_config: SecurityConfig | None = field(default=None)
    locale: str | None = field(default=None)
    prompt_locale: str | None = field(default=None)
    channel_name: str | None = field(default=None)
    no_builtin_tools: bool = field(default=False)
    engine_params: EngineParams = field(default_factory=EngineParams)
    agent_id: str = field(default="")
