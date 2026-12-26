"""Core config — framework-agnostic configuration types.

[INPUT]
- .gateway::ToolGatewayConfig (POS: tool gateway settings)
- .llm::LLMConfig (POS: framework-agnostic LLM configuration)
- .model_identity::ModelIdentity, ModelPricing, ResolvedModelMetadata, WindowSource (POS: immutable identity & call-scoped pricing)

[OUTPUT]
- Re-exports LLMConfig, ModelIdentity, ModelPricing, ResolvedModelMetadata, ToolGatewayConfig, WindowSource

[POS]
Package entry point for framework-agnostic configuration types shared across agent/ and toolkits/ without coupling.
"""

from myrm_agent_harness.core.config.gateway import ToolGatewayConfig
from myrm_agent_harness.core.config.llm import LLMConfig
from myrm_agent_harness.core.config.model_identity import (
    DEFAULT_MAX_CONTEXT_TOKENS,
    ModelIdentity,
    ModelPricing,
    ResolvedContextWindow,
    ResolvedModelMetadata,
    WindowSource,
)

__all__ = [
    "DEFAULT_MAX_CONTEXT_TOKENS",
    "LLMConfig",
    "ModelIdentity",
    "ModelPricing",
    "ResolvedContextWindow",
    "ResolvedModelMetadata",
    "ToolGatewayConfig",
    "WindowSource",
]
