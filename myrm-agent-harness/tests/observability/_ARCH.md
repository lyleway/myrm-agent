# tests/observability/

## Overview

Unit tests for **top-level** `myrm_agent_harness.observability` (metrics, diagnostics, tracing). Tool SSE tests live under `tests/agent/streaming/broadcast/`.

## File Index

| Area | Files |
|------|-------|
| diagnostics | `test_diagnostics_manager.py`, `test_diagnostics_protocols.py`, `test_diagnostics_registration.py`, `test_probes.py`, `test_probes_extended.py`, `test_probe_fts5_check.py` (database probe FTS5 index check against real FTS5 indexes), `test_vector_probe.py` (VectorDB probe against a really locked data directory) |
| tracing | `test_tracing.py` |
| metrics | `test_metrics.py`, `test_registry.py`, `test_goal_metrics.py`, `test_tool_order_metrics.py` |
| auth | `test_auth_detector.py` |

## Key Dependencies

- `myrm_agent_harness.observability`
