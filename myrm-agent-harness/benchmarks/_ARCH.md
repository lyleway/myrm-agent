# benchmarks/

## Overview
Standalone benchmark probes for validating runtime and agent performance characteristics without writing report artifacts.

## Active Benchmarks

| File | Role | Description | CI |
|------|------|-------------|-----|
| bench_startup_performance.py | Diagnostic | Agent/toolkit import and startup latency regression gate | Yes |
| bench_boundary_detection.py | Diagnostic | Harness/business boundary detection performance + regression vs `baseline_boundary.json` (scan cost compared per file, so tree growth is not read as a slowdown) | Yes |
| context_archive_benchmark.py | Diagnostic | Context archive hash, gzip, atomic write, schema-v2 restore-map costs | No |
| bench_tracing_overhead.py | Diagnostic | Instrumentation cost of one logical model call with the NoOp default and with the SDK pipeline of `setup_tracing` writing to in-memory sinks (each scenario in its own process); reports, does not gate; the figures in `infra/tracing/TRACE_STORAGE_SYSTEM.md` come from it | No |
| bench_delegation.py | Diagnostic | Delegation layer against a scripted ACP agent with no model: cold turn, warm turn, approval round trip and the host CPU of a cold turn, then the five reliability self-tests (message delivery, event-loop stall, agent killed mid-turn, model API unreachable, host restart); JSON out, exit 1 when a self-test fails, timings are reported and never gated; the figures in `toolkits/acp/ACP_SYSTEM.md` section 9 come from it | No |
| _delegation_selftests.py | Support | The five self-tests of `bench_delegation.py`, each a pass or a fail with the figures that led to it | No |
| _delegation_kit.py | Support | Turn-driving kit shared by the timings and the self-tests, written against the public `api.delegation` surface only | No |
| _delegation_stub_agent.py | Support | The scripted ACP agent (`/hold`, `/silent`, `/ask`, `/history`; optional on-disk sessions so a restarted agent gives a conversation back; every session it opens or gives back reports the mode `default` that it asks in, which the kit's config declares as `ask_mode`) | No |
| baseline_boundary.json | Baseline | Saved boundary-detection baseline for `--check-regression` | Yes |

## Key Dependencies

- `myrm_agent_harness.infra`
- `myrm_agent_harness.observability`
- `myrm_agent_harness.agent.context_management`
- `myrm_agent_harness.api.delegation`
