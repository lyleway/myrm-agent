# context_pipeline/

## Overview

Request-time context assembly and budget — compression intent, cache feedback,
schema fingerprint, and the ContextPipeline middleware factory.

Detailed design: [MIDDLEWARE_SYSTEM.md](../MIDDLEWARE_SYSTEM.md)

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Public export for `create_context_pipeline_middleware`. | — |
| `context_pipeline_middleware.py` | Core | `create_context_pipeline_middleware` factory integrating ContextPipeline (tracks active `request.model` across failover graph rebuilds, cache keyed by `(effective_max_context_tokens, model_name, compress_start_ratio)`, propagates run-scoped downward clamps and distinct main/summarizer physical windows into `ProcessorContext.metadata`); the pipeline runs inside `internal_run_scope`, so no model call it makes (a summary, an archive checkpoint, a host callback's extraction task) streams to the user: only the request's own call does. | ✅ |
| `context_pipeline_helpers.py` | Internal | Compression intent, cache usage feedback, context budget metadata, `RequestTokens` (the local estimate of a request split into messages and bound tools; one tool tokenization per model call), schema fingerprint helpers and the pruning status events. | ✅ |
| `wire_probe.py` | Internal | One calibration sample per turn: the first model call whose usage the provider reports is measured before the call (characters, a 16-hex digest, the local token estimate of messages and of tools) and paired with the provider's `prompt_tokens`; exported through `record_turn_context` as `wire_chars`, `wire_msgs_tokens`, `wire_tools_tokens`, `wire_prompt_tokens`, `wire_model` (the configured model id, empty when the model has none), `wire_hash`. Integers, a model id and a digest only, never text. | ✅ |

## Key Dependencies

- `agent.context_management` — context pipeline processors
