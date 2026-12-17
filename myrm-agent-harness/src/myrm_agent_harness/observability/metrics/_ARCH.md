# metrics/

## Overview
Harness-layer generic metrics utilities for any project using the Myrm framework.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Metrics factory with NoOp fallback when `[observability]` / prometheus-client is absent; idempotent registration reuses an existing collector on repeated module loads. | ✅ |
| agent_metrics.py | Core | Harness-layer generic Agent monitoring metrics reusable by any Myrm-based project. | ✅ |
| circuit_breaker_metrics.py | Core | Prometheus metrics for circuit breaker monitoring. | ✅ |
| db_pool_collector.py | Core | Harness-layer generic database connection pool monitor reusable by any Myrm-based project. | ✅ |
| event_log_metrics.py | Core | Framework-level metrics; myrm-agent-server / UIs can scrape the same myrm_ series. | ✅ |
| goal_metrics.py | Core | Goal lifecycle Prometheus metrics — 6 counters (created/completed/budget_limited/paused/cancelled/resumed) + 3 histograms (duration/tokens/cost). Recorded by GoalManager at state transitions. | ✅ |
| provider_window_metrics.py | Core | `record_window_outcome()`: counter of rate-limit-class LLM errors by the signal their retry boundary was read from (`none` = no boundary found); drift alarm for the provider-window extractor. | ✅ |
| registry.py | Core | Provides standard, built-in metrics collection for the Agent framework. | ✅ |
| security_metrics.py | Core | Security and policy enforcement metrics: `policy_denial_total` (policy denial tracking), `security_floor_hits_total` (how often the path floor and its entry guards decide on their own, labelled by the closed set `FloorHit`, whose `spend_ipc` and `spend_ipc_unreadable` split the payment refusals of the script server by cause and add up to all of them; `record_floor_hit(kind)` counts one hit and never records the text of the parameter that caused it) and `ptc_script_reads_total` (the inline scripts that import a skill and are run, labelled `read` or `unread` by whether the host read the script whole; `record_script_read(outcome)` counts one; scripts refused before they run are not counted). | ✅ |
| tool_order_metrics.py | Core | `record_tool_order()`: counter of tool calls by how the conflict gate ordered them against the calls of their model message (`held_for_order` / `predecessor_absent` / `turn_unidentified`); makes the ordering observable. | ✅ |
