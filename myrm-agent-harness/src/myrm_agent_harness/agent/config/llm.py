"""LLM 与 Agent 配置。

提供统一的 LLM 配置接口，支持多种 LLM 提供商（OpenAI, Anthropic, Azure 等）。

LLMConfig 与模型身份值对象定义在 ``core.config``（Single Source of Truth），
本模块 re-export 以保持 ``agent.config`` 公共 API 一致。
TracingConfig, AgentConfig 为 agent 层特有配置。

[INPUT]
core.config.llm::LLMConfig (POS: LLM configuration — framework-agnostic model config.)
core.config.model_identity::ModelIdentity, ModelPricing, ResolvedModelMetadata, WindowSource (POS: Immutable model identity & call-scoped pricing.)

[OUTPUT]
- LLMConfig: re-export from core.config.llm
- ModelIdentity, ModelPricing, ResolvedModelMetadata, WindowSource: re-export from core.config.model_identity
- AgentConfig: Agent 运行时配置（Pydantic BaseModel，带字段验证和冲突检测）
- TracingConfig: 可视化追踪配置（dataclass）

[POS]
Agent configuration layer. Re-exports LLMConfig from core and defines agent-specific
config types (AgentConfig, TracingConfig) with strict Pydantic field validation.

"""

from dataclasses import dataclass

from pydantic import BaseModel, Field, field_validator, model_validator

from myrm_agent_harness.core.config.llm import LLMConfig
from myrm_agent_harness.core.config.model_identity import (
    ModelIdentity,
    ModelPricing,
    ResolvedModelMetadata,
    WindowSource,
)


@dataclass
class TracingConfig:
    """可视化追踪配置 (Tracing)

    支持本地开源可视化 (Arize Phoenix)。
    """

    enable_local_ui: bool = False  # 是否启用本地 Phoenix UI (需安装 [observability] 依赖)


class AgentConfig(BaseModel):
    """Agent 配置（支持后端路由）

    所有字段由调用方显式传入，不读取环境变量。
    使用 Pydantic 进行严格字段验证，避免运行时错误。

    Example:
        >>> from myrm_agent_harness.backends.skills import CompositeSkillBackend, LocalSkillBackend, StorageSkillBackend
        >>> from myrm_agent_harness.toolkits.storage import StorageProvider
        >>> from myrm_agent_harness.agent.skills.mcp import MCPConfig
        >>> from myrm_agent_harness.toolkits.code_execution import ExecutionConfig, ExecutionMode
        >>>
        >>> config = AgentConfig(
        ...     llm=LLMConfig(model="gpt-4", api_key="sk-..."),
        ...     skill_backend=CompositeSkillBackend(
        ...         routes={
        ...             "/user/": LocalSkillBackend("./user_skills"),
        ...             "/system/": StorageSkillBackend(storage_backend),
        ...         }
        ...     ),
        ...     mcp_configs=[MCPConfig(...)],
        ...     code_execution_config=ExecutionConfig(mode=ExecutionMode.LOCAL),
        ... )
    """

    # LLM 配置（必需）
    llm: LLMConfig = Field(..., description="LLM configuration")

    # 技能后端（可选）
    skill_backend: object | None = Field(default=None, description="Skill backend for loading skills")

    # MCP 配置（可选）
    mcp_configs: list[object] | None = Field(default=None, description="MCP server configurations")

    # 可视化追踪配置（可选）
    tracing_config: TracingConfig | None = Field(default=None, description="Tracing and UI configuration")

    # 代码执行配置（可选）
    code_execution_config: object | None = Field(default=None, description="Code execution sandbox configuration")

    # Agent 配置
    system_prompt: str | None = Field(default=None, description="Custom system prompt")
    recursion_limit: int = Field(
        default=50,
        description="Run budget in model/tools loop steps, two per round (50 allows 25 rounds of tool calls)",
        ge=1,
        le=1000,
    )
    timeout_seconds: int | None = Field(default=None, description="Global timeout in seconds", gt=0)
    locale: str | None = Field(
        default=None,
        description="Locale for error messages and diagnostics (e.g., 'en', 'zh-CN'). None=auto-detect from environment",
    )

    # 工件配置
    enable_artifacts: bool = Field(default=True, description="Enable artifact generation")
    artifacts_output_path: str | None = Field(default=None, description="Output path for generated artifacts")

    # Planner 子智能体配置（可选）
    planner_config: object | None = Field(default=None, description="Planner subagent configuration")
    planner_llm_config: LLMConfig | None = Field(
        default=None,
        description="Dedicated LLM config for planner (optional, defaults to main LLM)",
    )

    # Vision Fallback 配置（可选）
    vision_fallback_llm: LLMConfig | None = Field(
        default=None,
        description="Vision fallback model (optional) for converting images to text when main model lacks vision",
    )

    model_config = {
        "arbitrary_types_allowed": True,  # Allow SkillBackend, ExecutionConfig, etc.
    }

    @field_validator("system_prompt")
    @classmethod
    def validate_system_prompt(cls, v: str | None) -> str | None:
        """Validate system_prompt is not empty and not too large."""
        if v is not None:
            if not v.strip():
                raise ValueError("system_prompt cannot be empty string")
            if len(v) > 100_000:
                raise ValueError(f"system_prompt too large: {len(v)} > 100000 characters")
        return v

    @model_validator(mode="after")
    def validate_config_consistency(self) -> "AgentConfig":
        """Validate configuration consistency (detect conflicting settings).

        Note: enable_artifacts=True without artifacts_output_path is allowed
        (framework may use default path), but will trigger a warning in health check.
        """
        return self

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "AgentConfig":
        """从字典显式构造配置（业务层调用）

        Args:
            data: 配置字典

        Returns:
            验证后的 AgentConfig 实例

        Example:
            config = AgentConfig.from_dict({
                "llm": {"model": "gpt-4", "api_key": "sk-..."},
                "recursion_limit": 100
            })
        """
        return cls.model_validate(data)

    @classmethod
    def from_preset(cls, name: str, llm: LLMConfig, **overrides: object) -> "AgentConfig":
        """从预设创建配置（业务层调用）

        Args:
            name: 预设名称（development, production, saas）
            llm: LLM 配置（业务层提供）
            **overrides: 覆盖预设的字段

        Returns:
            基于预设的 AgentConfig 实例

        Example:
            llm = LLMConfig(model="gpt-4", api_key="sk-...")
            config = AgentConfig.from_preset("development", llm, recursion_limit=300)

        Raises:
            ValueError: 未知的预设名称
        """
        from .presets import BUILTIN_PRESETS

        if name not in BUILTIN_PRESETS:
            available = ", ".join(BUILTIN_PRESETS.keys())
            raise ValueError(f"Unknown preset: {name}. Available: {available}")

        preset = BUILTIN_PRESETS[name]
        config_dict = {**preset.config_dict, "llm": llm, **overrides}
        return cls.from_dict(config_dict)


__all__ = [
    "AgentConfig",
    "LLMConfig",
    "ModelIdentity",
    "ModelPricing",
    "ResolvedModelMetadata",
    "TracingConfig",
    "WindowSource",
]
