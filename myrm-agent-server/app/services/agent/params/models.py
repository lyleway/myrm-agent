"""[INPUT]
- myrm_agent_harness.core.config.gateway::ToolGatewayConfig (POS: 工具网关配置契约)
- app.services.agent.builtin_specs.builtin_tool_ids / builtin_tool_validation (POS: 内置工具清单与必选校验)

[OUTPUT]
- ModelSelection, AgentConfigRequest, AgentRequest, GoalBudgetRequest, MentionReferenceRequest 等请求模型

[POS]
Agent 参数转换的请求模型 SSOT：前端请求体到内部参数的唯一契约。
"""

from __future__ import annotations

import logging
from typing import Literal

from myrm_agent_harness.core.config.gateway import ToolGatewayConfig
from pydantic import BaseModel, Field, field_validator
from pydantic.alias_generators import to_camel

from app.services.agent.builtin_specs.builtin_tool_ids import DEFAULT_ENABLED_BUILTIN_TOOLS
from app.services.agent.builtin_specs.builtin_tool_validation import RequiredBuiltinTools

MultimodalQuery = str | list[dict[str, object]]

logger = logging.getLogger(__name__)


class ModelSelection(BaseModel):
    """Frontend model selection — no API Key, only the choice."""

    provider_id: str
    model: str
    base_url: str | None = None
    model_kwargs: dict[str, object] | None = None
    credential_pool_strategy: str | None = None
    reasoning_effort: str | None = Field(
        default=None,
        description="Reasoning effort level (e.g. low, medium, high, max)",
    )
    supports_vision: bool | None = Field(
        default=None,
        description="Whether the model supports image input (from frontend customModelInfo)",
    )
    fallback_provider_id: str | None = None
    fallback_model: str | None = None
    safety_fallback_provider_id: str | None = None
    safety_fallback_model: str | None = None

    @field_validator("provider_id", mode="before")
    @classmethod
    def _coerce_provider_id(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        from app.services.agent.params.model_config import normalize_storage_provider_id

        return normalize_storage_provider_id(value)

    class Config:
        alias_generator = to_camel
        populate_by_name = True


class AgentConfigRequest(BaseModel):
    """Agent configuration from frontend (replaces DB-only agent profile)."""

    skill_ids: list[str] = []
    skill_configs: dict[str, dict[str, object]] | None = None
    enabled_builtin_tools: RequiredBuiltinTools = Field(
        default_factory=lambda: list(DEFAULT_ENABLED_BUILTIN_TOOLS),
    )
    browser_source: str | None = Field(
        default=None,
        description="Browser acquisition mode (launch/connect/extension/auto/remote)",
    )
    dialog_policy: str | None = Field(
        default=None,
        description="Dialog handling strategy (smart/auto_accept/auto_dismiss/wait_for_agent)",
    )
    session_recording: str | None = Field(
        default=None,
        description="Browser session recording mode (off/on_failure/always)",
    )
    auto_restore_domains: list[str] = []
    orchestration_mode: str | None = Field(
        default=None,
        description="Explicit orchestration mode ('standard' for Direct-FC or 'orchestrated' for PTC Dynamic Workflow)",
    )
    kanban_default_board_id: str | None = Field(
        default=None,
        description="Chat session target kanban board for LLM tool default_board_id",
    )
    system_prompt: str | None = Field(
        default=None,
        description=(
            "Chat-level replacement of the saved agent system prompt. Omitted: the saved prompt is used. "
            "A string replaces it as a whole; an empty string clears it."
        ),
    )
    tool_gateway_config: ToolGatewayConfig | None = None

    @field_validator("kanban_default_board_id")
    @classmethod
    def validate_kanban_default_board_id(cls, v: str | None) -> str | None:
        if v is None:
            return None
        trimmed = v.strip()
        if not trimmed:
            return None
        if len(trimmed) > 32:
            raise ValueError("kanban_default_board_id must be at most 32 characters")
        return trimmed

    @field_validator("browser_source")
    @classmethod
    def validate_browser_source(cls, v: str | None) -> str | None:
        valid = {"auto", "launch", "connect", "extension", "remote"}
        if v is not None and v not in valid:
            raise ValueError(f"browser_source must be one of {valid}, got '{v}'")
        return v

    @field_validator("dialog_policy")
    @classmethod
    def validate_dialog_policy(cls, v: str | None) -> str | None:
        valid = {"smart", "auto_accept", "auto_dismiss", "wait_for_agent"}
        if v is not None and v not in valid:
            raise ValueError(f"dialog_policy must be one of {valid}, got '{v}'")
        return v

    @field_validator("session_recording")
    @classmethod
    def validate_session_recording(cls, v: str | None) -> str | None:
        valid = {"off", "on_failure", "always"}
        if v is not None and v not in valid:
            raise ValueError(f"session_recording must be one of {valid}, got '{v}'")
        return v

    class Config:
        alias_generator = to_camel
        populate_by_name = True


class GoalBudgetRequest(BaseModel):
    max_tokens: int | None = None
    max_usd: float | None = None
    max_time_seconds: int | None = None
    max_turns: int | None = None
    convergence_window: int | None = None
    loop_on_pause: bool = False
    max_loop_restarts: int = 10
    acceptance_criteria: list[dict[str, object]] | None = None
    constraints: list[str] | None = None
    protected_paths: list[str] | None = None
    ui_summary: str = Field(default="", max_length=120)
    checkpoint_mode: str = "none"

    class Config:
        alias_generator = to_camel
        populate_by_name = True


class MentionReferenceRequest(BaseModel):
    """Structured GUI @ reference selected by the user."""

    type: Literal[
        "workspace_file",
        "workspace_folder",
        "uploaded_file",
        "generated_file",
        "artifact_range",
        "git_diff",
        "git_staged",
        "url",
        "codebase",
        "wiki_concept",
        "wiki_raw_file",
        "prior_chat",
    ]
    path: str | None = Field(default=None, max_length=4096)
    file_id: str | None = Field(default=None, max_length=256)
    url: str | None = Field(default=None, max_length=4096)
    label: str | None = Field(default=None, max_length=512)
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    concept_name: str | None = Field(default=None, max_length=512)
    range: str | None = Field(default=None, max_length=256)
    content: str | None = Field(default=None, max_length=500_000)

    class Config:
        alias_generator = to_camel
        populate_by_name = True


class ArchiveRestoreActionRequest(BaseModel):
    """Typed GUI archive restore action."""

    type: Literal["archive_restore"] = "archive_restore"
    restore_arg: str = Field(..., min_length=1, max_length=4096)

    class Config:
        alias_generator = to_camel
        populate_by_name = True


class MigrationReadinessAnchorRequest(BaseModel):
    """One-shot migration readiness anchor for first-turn outcome telemetry."""

    import_batch_id: str = Field(..., min_length=1, max_length=80)
    readiness_status: Literal["ready", "warning", "critical"]

    class Config:
        alias_generator = to_camel
        populate_by_name = True


class TurnCapabilityTelemetryRequest(BaseModel):
    """Server-side terminal telemetry context for one-turn capability override."""

    source: Literal["direct", "queue_drain"]
    effective_skill_count: int = Field(..., ge=0, le=1000)
    effective_mcp_count: int = Field(..., ge=0, le=1000)

    class Config:
        alias_generator = to_camel
        populate_by_name = True


class AgentRequest(BaseModel):
    """Agent streaming request — backend resolves API keys from DB."""

    message_id: str
    chat_id: str | None = None
    agent_id: str | None = None
    migration_readiness_anchor: MigrationReadinessAnchorRequest | None = None
    turn_capability_telemetry: TurnCapabilityTelemetryRequest | None = None
    migration_bound_project_id: str | None = Field(
        default=None,
        max_length=255,
        description="One-shot post-migration project bind applied after chat persist, before workspace resolve.",
    )
    workspace_dir: str | None = Field(
        default=None,
        max_length=1024,
        description="One-shot workspace bind for the first turn of a chat that has no workspace yet. "
        "Ignored when the chat belongs to a project or already owns a workspace.",
    )
    blueprint_id: str | None = None
    ephemeral_subagents: dict[str, object] | None = None
    query: MultimodalQuery = ""
    use_workflow: bool = False
    workflow_template_id: str | None = Field(
        default=None,
        max_length=64,
        description="Pinned workflow template id — skips orchestrator LLM script generation.",
    )
    workflow_template_args: dict[str, str] | None = Field(
        default=None,
        description="Placeholder substitutions applied to pinned template script before execution.",
    )
    goal: GoalBudgetRequest | None = None

    model_selection: ModelSelection | None = None
    fallback_model_selection: ModelSelection | None = None
    safety_fallback_model_selection: ModelSelection | None = None
    lite_model_selection: ModelSelection | None = None
    fallback_lite_model_selection: ModelSelection | None = None
    vision_fallback_model_selection: ModelSelection | None = None

    light_model_selection: ModelSelection | None = None
    fallback_light_model_selection: ModelSelection | None = None

    reasoning_model_selection: ModelSelection | None = None
    fallback_reasoning_model_selection: ModelSelection | None = None

    code_model_selection: ModelSelection | None = None
    fallback_code_model_selection: ModelSelection | None = None
    long_doc_model_selection: ModelSelection | None = None
    fallback_long_doc_model_selection: ModelSelection | None = None

    agent_config: AgentConfigRequest | None = None

    user_instructions: str | None = Field(
        default=None,
        description="Instructions the client composes (global instruction, companion intro); the agent system prompt is added server-side.",
    )
    fetch_raw_webpage: bool = False
    enable_memory: bool = True
    memory_require_confirmation: bool = True
    enable_memory_auto_extraction: bool = True
    enable_conversation_search: bool = False
    incognito_mode: bool = False
    enable_advanced_retrieval: bool = False
    mcp_cfg: list[dict[str, object]] | None = None
    retrieval_dict: dict[str, object] | None = None
    timezone: str | None = None
    action_mode: str = "fast"
    search_depth: str = "normal"
    reasoning_display_mode: Literal["off", "collapsed", "inline"] | None = None
    locale: str | None = None
    force_external_agent: str | None = None
    # The user agreed to hand this chat's earlier messages to ``force_external_agent`` even though the chat never
    # talked to it.
    external_history: bool = False
    privacy_enabled: bool = False
    privacy_s2_action: str | None = None
    privacy_s3_action: str | None = None
    privacy_routing: dict[str, str] | None = None
    privacy_custom_keywords_s2: list[str] | None = None
    privacy_custom_keywords_s3: list[str] | None = None
    privacy_custom_patterns_s2: list[str] | None = None
    privacy_custom_patterns_s3: list[str] | None = None
    privacy_sensitive_tools_s2: list[str] | None = None
    privacy_sensitive_tools_s3: list[str] | None = None
    privacy_deep_scan: bool | None = None
    code_execution_allow_network: bool | None = None
    security_preset: Literal["hitl", "accept_edits", "explore"] | None = None
    timestamp: float | None = None
    quote: str | None = None

    mention_references: list[MentionReferenceRequest] | None = None
    mentioned_agent_ids: list[str] | None = Field(default=None, description="Explicitly @ mentioned agent IDs")
    uploaded_file_ids: list[str] | None = Field(
        default=None,
        description="IDs of files attached to this message (from drag-and-drop upload). "
        "Large files will be copied to the agent workspace for code execution access.",
    )
    archive_restore_actions: list[ArchiveRestoreActionRequest] | None = None
    engine_params: dict[str, object] | None = None
    active_moa_preset_id: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "Session-level MoA preset id from the chat model picker. "
            "Enables advisor overlay when the agent profile has a matching configured preset."
        ),
    )
    auto_moa_reasoning: bool = Field(
        default=False,
        description="When True and routing tier is REASONING, automatically activate MoA advisor overlay.",
    )
    auto_moa_preset_id: str | None = Field(
        default=None,
        max_length=64,
        description="Target MoA preset id to activate when auto_moa_reasoning triggers (defaults to 'review').",
    )
    session_knowledge_base_ids: list[str] | None = Field(
        default=None,
        description="Explicit session-mounted knowledge base (shared context) IDs from Unified Knowledge Base Picker.",
    )

    resume_value: dict[str, object] | None = None
    sibling_group_id: str | None = None
    regenerate_instruction: str | None = None

    @field_validator("workspace_dir")
    @classmethod
    def normalize_workspace_dir(cls, value: str | None) -> str | None:
        """A blank folder is no folder, so nothing downstream validates or stores whitespace."""
        return (value or "").strip() or None

    class Config:
        alias_generator = to_camel
        populate_by_name = True
