# core/config/

## Overview
Framework-agnostic configuration types. Provides LLMConfig, ModelIdentity, ModelPricing, ResolvedModelMetadata, ToolGatewayConfig, and wire protocol identifiers used by both agent/ and toolkits/ without coupling.

## File & Submodule Index

| File | Role | Description |
|------|------|-------------|
| __init__.py | Package | Re-exports LLMConfig, ModelIdentity, ModelPricing, ResolvedModelMetadata, WindowSource, ToolGatewayConfig. |
| llm.py | Core | LLMConfig (Pydantic BaseModel with from_env classmethod and to_resolved_metadata snapshot builder). |
| model_identity.py | Core | Immutable `ModelIdentity`, call-scoped `ModelPricing`, `WindowSource`, and `ResolvedModelMetadata` value objects decoupling canonical provider/model identity and pricing from wire routing. |
| gateway.py | Core | ToolGatewayConfig for external tool gateway connection settings. |
| wire.py | Core | Wire protocol identifiers (`chat_completions`, `responses`, `anthropic_messages`) for LLM HTTP transports. |

## Key Dependencies

- No internal dependencies (foundation layer)
