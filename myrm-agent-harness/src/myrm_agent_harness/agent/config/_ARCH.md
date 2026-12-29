# config/

## Overview
Agent configuration package — unified export of all config types and utilities.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Agent configuration package — unified export of all config types and utilities. | — |
| exceptions.py | Core | Framework-level exception definitions. Business layer can inherit these | ✅ |
| file_io.py | Core | File I/O configuration. Defines resource limits (concurrent reads, file size caps), compiler-grade read output caps (max_chars/max_lines/max_line_length), regex safety (Re | ✅ |
| llm.py | Core | Agent configuration layer. Re-exports LLMConfig/ModelIdentity/ModelPricing/ResolvedModelMetadata from core.config (SSoT) and defines agent-specific AgentConfig, TracingConfig. | ✅ |
| llm_safety.py | Core | Provider safety normalization for LLM calls made outside the middleware chain (summary prefix, grace call). `normalize_messages()` is the production pair `sanitize_tool_history()` → `repair_dangling_tool_calls()`; a well-formed history is returned unchanged. | ✅ |
| provider_routing.py | Core | 从 `core.config.provider_routing` 透传导出供应商路由与目录身份唯一真源（`BUILTIN_PROVIDER_ROUTE_SEGMENT`、`BUILTIN_PROVIDER_MODELS_DEV_IDS`、`CATALOG_PROVIDER_FAMILY_ALIASES` / `catalog_provider_matches_owner` 等），供 `agent/`、前端代码生成与架构对账使用 | ✅ |
| parsers.py | Core | `to_route_model_id` 组合 provider_routing 前缀规则 | ✅ |
| presets.py | Core | Configuration presets layer. Provides best-practice configuration presets for common scenarios. | ✅ |
| readiness.py | Core | Framework-level readiness check infrastructure. Business layer inherits to implement | ✅ |
| validator.py | Core | Configuration validation layer. Checks config validity, consistency, and security, producing structu | ✅ |

## Key Dependencies

- `core.config` (LLMConfig, ModelIdentity, ModelPricing, ResolvedModelMetadata — Single Source of Truth)
- `agent.middlewares.tooling` (`llm_safety` loads the production tool-pairing functions lazily: the middleware package imports this package's consumers, so a module-level import would be circular)
- `backends`
- `toolkits`
- `utils`
