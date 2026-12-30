# core/config/

## Overview
Framework-agnostic configuration types. Provides LLMConfig, ModelIdentity, ModelPricing, ResolvedModelMetadata, ToolGatewayConfig, and wire protocol identifiers used by both agent/ and toolkits/ without coupling.

## File & Submodule Index

| File | Role | Description |
|------|------|-------------|
| __init__.py | Package | Re-exports DEFAULT_MAX_CONTEXT_TOKENS, LLMConfig, ModelIdentity, ModelPricing, ResolvedContextWindow, ResolvedModelMetadata, WindowSource, ToolGatewayConfig. |
| llm.py | Core | LLMConfig (Pydantic BaseModel with from_env classmethod and to_resolved_metadata snapshot builder). |
| model_identity.py | Core | Single fallback SSOT `DEFAULT_MAX_CONTEXT_TOKENS` (128,000) plus immutable `ModelIdentity`, call-scoped `ModelPricing`, `WindowSource`, `ResolvedContextWindow`, and `ResolvedModelMetadata` value objects decoupling canonical provider/model identity and pricing from wire routing. |
| provider_routing.py | Core | Provider routing & identity SSOT (`BUILTIN_PROVIDER_ROUTE_SEGMENT`, `BUILTIN_PROVIDER_MODELS_DEV_IDS`, `BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID`, `CATALOG_PROVIDER_FAMILY_ALIASES`, `canonical_catalog_provider_family`, `catalog_provider_matches_owner`, route normalization) shared across `toolkits/`, `agent/`, server parity checks, and frontend codegen. |
| gateway.py | Core | ToolGatewayConfig for external tool gateway connection settings. |
| wire.py | Core | Wire protocol identifiers (`chat_completions`, `responses`, `anthropic_messages`) for LLM HTTP transports. |

## Key Dependencies

- No internal dependencies (foundation layer)
