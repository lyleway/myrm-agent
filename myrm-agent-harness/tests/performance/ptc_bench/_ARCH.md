# tests/performance/ptc_bench/

## Overview

Measurement tooling for PTC tool routing. It is not shipped in the harness wheel and no production path reads it: removing this directory removes every benchmark switch with it. Three commands run from the harness root, `uv run python -m tests.performance.ptc_bench {offline,e2e,drift}`, and each writes its whole report as JSON with `--json PATH` after printing the fixed-width tables a person reads.

- `offline` costs nothing: no model, no network. A deterministic surface of 840 tools (10 servers x 6 resources x 14 actions, names in each server's house style, English and Chinese queries) is served by real stdio MCP child processes (`stub_server.py`) and routed by the production `route_external_tools` under each arm. The report holds the prompt volume per arm for catalogs of 20, 160 and 800 tools on one server and of 100, 300 and 800 tools on ten servers; the search quality of the PTC servers (recall at 1 and 5, reciprocal rank, no-hit rate, latency) for four queries per tool (English, raw Chinese, `中文/english`, identifier); the same figures over a second catalog of 11 familiar servers whose Chinese requests the synonym lexicon was not tuned to, with how many of ten requests nobody serves still get an answer; the schema size of a 300-operation OpenAPI service and what production does with it; how many hidden-parameter facts (nested fields, array items, enums, examples, parameter descriptions) the L2 and L3 documents show a model; the cost and verdict of the MCP path floor on calls of growing size; and the security matrix, which runs the red-line suites and counts a failing case as a bypass. `--no-security` skips that last section.
- `e2e` costs money and says so: the harness supplies the loop, the statistics and the report; the caller supplies the tasks (`--tasks`, JSON list of `{id, prompt, expected}`), the executor (`--executor module:factory`, an `AgentExecutor` that runs one task with a real agent and returns a verdict plus a normalised usage) and the prices (`--pricing input,cached_input,output[,cache_write]`, USD per million tokens). No price and no model is built in. Every finished run is appended to `--records` as one JSON line, an executor error aborts the run, and the arm order rotates with the repeat. A comparison is declared with `--compare CANDIDATE:BASELINE` (exploratory) or `--confirm CANDIDATE:BASELINE` (confirmatory, at most two).
- `drift` reads one `turn_context` object per line (the `wire_*` facts `agent/middlewares/context_pipeline/wire_probe.py` writes into a turn's token economics) and reports, per model, how many provider tokens one locally estimated token costs (5th, 50th, 95th percentile), the median share of the local estimate that is tool schemas, the median characters per provider token, and how often one identical wire was counted two ways. A turn that took no sample is skipped; a malformed sample is an error. Fewer than `--min-samples` (30) samples per model are marked as anecdotes.

The arms are `off` (every MCP server direct), `auto` (production routing) and `only` (every MCP server through PTC). An arm rewrites the direct-schema pool of the running benchmark process and nothing else, so it is process-wide: agents are built one arm at a time, inside `routing_arm`, and the end-to-end runner is sequential for the same reason. Statistics are seeded; a difference between arms is judged on the task-level paired difference with a bootstrap interval that resamples whole tasks, and the Wilson interval only describes one arm's pooled rate. Counts and sizes in the offline report repeat exactly; times are what the machine did and are never asserted.

Tests: the default selection runs the unit tests; `test_offline.py` and the real-server classes are marked `integration` (child processes), run them with `-m integration`.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Core | Package marker and the statement of what this package is and is not | ✅ |
| `__main__.py` | Core | The command line: `offline`, `e2e`, `drift`; prints the tables, writes `--json`, silences production logging while `offline` measures, loads the executor named `module:factory` | ✅ |
| `arms.py` | Core | `Arm` and `routing_arm()`: the comparison switch, which patches the direct-schema pool (`direct_budget`) of this process only; `parse_arms()` | ✅ |
| `vocabulary.py` | Core | Data: 10 servers, 60 resources with plural and Chinese name, 14 actions with descriptions, queries and HTTP shape | ✅ |
| `catalog.py` | Core | The deterministic workload: `build_catalog()` (first N tools of the 840), `build_queries()` (four per tool), `build_nested_tools()` (schemas that hide parameters behind unique tokens) | ✅ |
| `openapi_spec.py` | Core | The same surface as an OpenAPI 3 document, operation for operation | ✅ |
| `stub_server.py` | Core | Child-process stdio MCP server that serves one group's tools with the schemas exactly as written | ✅ |
| `sources.py` | Core | `stdio_fleet()` (one real MCP server per group, connection pool cleared before and after) and `openapi_tools()` (the OpenAPI bridge's tools) | ✅ |
| `volumes.py` | Core | Prompt volume per arm through the production routing and generators (`measure_arm`), the OpenAPI outcome (`measure_openapi`), `listed_and_signed()` | ✅ |
| `search_probe.py` | Core | `measure_search()`: recall, reciprocal rank, no-hit and latency of the production skill search engine over the routed skills; `measure_heldout()`: the same figures over the held-out catalog, plus how many unserved requests still get an answer | ✅ |
| `heldout.py` | Core | Data: 11 servers with their own wording, 65 requests (English and Chinese) and 10 requests nobody serves, written apart from the synonym lexicon so the figures are not fitted to it | ✅ |
| `nested_probe.py` | Core | `measure_nested()`: share of each schema fact kind that the L2 body (of a 10-tool and of an 80-tool server, since the budget ladder gives up object fields first) and the L3 tool document show | ✅ |
| `floor_probe.py` | Core | `measure_floor()`: wall time and verdict of the path floor on eight workloads against a real directory tree | ✅ |
| `security_probe.py` | Core | `run_security_suites()`: runs the red-line suites, counts passed, failed, errors, known residuals (strict xfail) and residuals that now pass; a bypass is any failing case | ✅ |
| `offline.py` | Core | `run_offline()` and the typed report of the offline benchmark | ✅ |
| `stats.py` | Core | Wilson interval, task-level paired difference, quantile, the comparison design and its cap of two confirmatory comparisons | ✅ |
| `e2e_types.py` | Core | `BenchTask`, `Usage`, `TaskRun`, `RunRecord`, `Pricing` (cache-weighted cost), the `AgentExecutor` contract | ✅ |
| `e2e.py` | Core | `run_e2e()`: every task under every arm, interleaved with rotating order, summarised per arm and per comparison | ✅ |
| `scripted_agent.py` | Core | `ScriptedAgent`: an executor whose verdict and usage depend only on task id and arm, for the runner's tests | ✅ |
| `drift.py` | Core | `parse_sample()`, `load_samples()`, `build_drift()`: provider tokens per local token per model from online wire samples | ✅ |
| `report_text.py` | Core | `table()`, `render_offline()`, `render_e2e()`, `render_drift()`: the fixed-width text of each report | ✅ |
| `test_arms.py` | Unit/Integration | Each arm's effect on routing, parsing, nothing outliving the block, and routing over real servers | — |
| `test_catalog.py` | Unit | Determinism, spread over every server, four queries per tool, unique findable nested facts, the OpenAPI document | — |
| `test_volumes.py` | Unit | How a SKILL.md body is read: which tools it lists, which it signs | — |
| `test_offline.py` | Integration | The offline benchmark on real child-process servers: properties of the measurement, never pinned numbers | — |
| `test_heldout.py` | Unit | The held-out catalog is well formed (11 servers, every request names a tool its server has, each tool is asked for once, every request is Chinese) and the lexicon keeps recall, no-hit and false hits within floors measured on it | — |
| `test_floor_probe.py` | Unit | Each floor workload falls on the side of the budget it is named for | — |
| `test_security_probe.py` | Unit | The suites exist; the pytest summary is read the way pytest writes it | — |
| `test_stats.py` | Unit | Interval, paired difference, comparison design, quantile | — |
| `test_e2e.py` | Unit | The runner on a scripted agent: design checks, rotation, the arm in force, cost and statistics | — |
| `test_drift.py` | Unit | Sample parsing and the per-model ratio | — |
| `test_report_text.py` | Unit | The text reports print what the reports hold and mark what must not be over-read | — |
| `test_cli.py` | Unit | Argument forms, the three subcommands, the files they write, quiet production logs while `offline` runs | — |
