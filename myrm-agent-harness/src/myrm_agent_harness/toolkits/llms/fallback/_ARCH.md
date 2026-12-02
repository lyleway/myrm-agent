# fallback/

## Overview
Enhanced model fallback management. Supports cooldown periods and candidate pools.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Enhanced model fallback management. Supports cooldown periods and candidate pools | ✅ |
| config.py | Config | Configurable probe and cooldown policies for model fallback management. | ✅ |
| context.py | Core | Async-context-bound emitter binding via ContextVar. Lets business surfaces (SSE, telemetry) subscribe to failover/recovery events without coupling the manager to any transport. | ✅ |
| events.py | Core | Defines failover and recovery events that are emitted during model lifecycle. | ✅ |
| health_check.py | Core | `lightweight_health_check` (model typed by the `ProbeTarget` protocol): one trivial request cancelled at a hard `asyncio.wait_for` deadline (default 5 s), used to probe cooled-down failover candidates and by the server's reachability check. The model's own request timeout (minutes) never applies, and no output-token cap is forced (reasoning models reject one), so the deadline bounds the probe's cost. `probe_llm_health` returns the same probe as a `HealthProbeResult` that classifies the failure (`timeout` vs `provider_error`) and keeps the upstream reason, so a caller can explain *why* a provider is unreachable instead of reporting "no response". | ✅ |
| managed_llm.py | Core | LLM wrapper that transparently integrates ModelFallbackManager into LangChain's chat-model interface. It mirrors the main model's identity (`model`, `model_name`, `api_base`, `base_url`, `wire_protocol`), so code that reads the model it wraps (context pipeline, thinking-block cleaner) sees the real one. Tool binding and structured output go to the main model (which carries the reply contract), not through `_agenerate`, which keeps the call it serves in instance state. A `WrapsChatModels` that declares the main model alone, because a fallback only takes over when the main model fails, so its window is not the one to plan for. | ✅ |
| manager.py | Core | Model fallback manager. Maintains candidate pool, cooldown state, and selects the next available mod | ✅ |
| preflight_guard.py | Core | Zero-cost local check ManagedLLM runs ahead of every call: it estimates the prompt (and bound tools) in a worker thread and raises a `CONTEXT_OVERFLOW` error before any network call when the estimate exceeds the model's window minus the output budget. A failure of the guard itself is logged and the call goes through. | ✅ |
| probe_throttle.py | Core | Global probe throttle. Prevents concurrent requests from redundantly probing the same model. | ✅ |
| scenario.py | Core | Scenario-aware model selection. Optimizes model choice based on scenario (realtime/batch/balanced). | ✅ |

## Key Dependencies

- `infra`
