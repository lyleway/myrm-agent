# agent/_factory/

## Overview
SkillAgent factory assembly: external tool routing (every MCP server and OpenAPI service is bound as direct tools or offered to scripts, against one shared schema budget), the script-execution guard, and the `create_skill_agent` pipeline.

## External tool routing

| File | Role | Description |
|------|------|-------------|
| `__init__.py` | Package | SkillAgent factory assembly package marker. |
| `direct_budget.py` | Core | The one rule that decides how many external tool schemas an agent carries in every request. `AGGREGATE_DIRECT_TOKEN_BUDGET = 15_000` is shared by every MCP server and OpenAPI service of the agent. `direct_budget(context_window, scripts_available=...)` is 0 for a known window of at most `SMALL_CONTEXT_WINDOW_TOKENS = 32_768` while scripts can run (without scripts a service moved off the tools could not be reached, so the standard pool stays) and the standard pool for any larger or unknown window. `demote_over_budget(sizes, budget)` returns the positions to move to scripts: the largest first until the rest fit, an earlier one before a later one of the same size. |
| `mcp_routing.py` | Core | The MCP half. `discover_mcp_servers` connects the servers in parallel (`asyncio.gather`; a server that fails or offers no tool is skipped; one whose latest start failed after taking its whole connect limit is not started again while the call waits, `get_connection(..., defer_slow_failures=True)`: a background probe of the pool retries it and it joins the first assembly after the probe succeeded), measures what the schemas of each server's tools cost in a request (`ConnectedMcpServer.schema_tokens`) and judges every tool with `annotations.judge_tools` and the `host_serial` of this agent's own config of the server; configs are serialized through the `mcp_config_to_runtime_dict` SSOT. `McpDiscovery(servers, safety)` is the agent's own result: nothing is registered process-wide, so two agents routed in one process cannot see or replace each other's MCP skills or tool records, and `safety` is the `McpToolSafety` snapshot of every connected server's tools, direct and script alike. `direct_mcp_tools` binds the tools of the servers kept direct, each wrapped with the shared explicit `cache_ttl_seconds` + `cacheable_tools` result cache used by scripts too and run under the chat's own `oversized_handler_scope`, so the pooled session, which holds no handler, persists the chat's oversized results with the chat's handler in the chat's context. `mcp_script_skills` turns the servers moved to scripts into one skill each. |
| `openapi_routing.py` | Core | The OpenAPI half. `load_openapi_services(configs)` loads the enabled services (`OpenAPIBridge.load_service`; a service that fails to load or offers no endpoint is skipped with a warning) and raises `ConfigIncompleteError` (`openapi_load_failed`) when services are enabled but none yields an endpoint. A service costs `OpenAPIService.direct_schema_tokens()` when bound as tools and becomes one script skill (`build_openapi_skills`) when moved to scripts. |
| `external_tools.py` | Core | `route_external_tools(spec, script_execution=..., context_window=...)`: the one place assembly learns what an agent reaches outside the host. Measures every MCP server and OpenAPI service against the one pool `direct_budget` gives the agent, moves the largest that do not fit to scripts whole, and returns `ExternalTools(direct_tools, skills, safety)` (OpenAPI tools first; the OpenAPI skills are named against the skill names the MCP skills hold). A skill is only called from a script, so an agent that cannot run one must not be handed it. When the agent's own configuration has no tool that runs scripts the assembly stops with `ConfigIncompleteError` (`external_tools_require_shell`) naming the services, instead of building an agent whose catalog lists functions it can never call; when the capability a delegated child runs under withholds EXECUTE (`check_capability_access`, the predicate the file and shell executors enforce) no setting of its own could help and its other tools still work, so the skills are left out with a warning and the child is built without them. |
| `builder.py` | Core | Wires `route_external_tools` into `create_skill_agent`: `script_execution` is `enable_shell_tools and not spec.no_builtin_tools`, and `context_window` is `spec.max_context_tokens`, else the window `get_model_context_limit` reads from the main model (the smaller one for a wrapper that serves requests through several models). First calls `executor.warm_up()` so the rest of the assembly and the first model request hide the executor's one-time setup. Turn1 mount via `file_access_mode` (FileAccessMode SSOT). Hands the agent the immutable `McpSkillSet` of the skills (MCP and OpenAPI alike) and the immutable `McpToolSafety` of the tool records its routing produced (both empty when the agent has no MCP server or OpenAPI service). Wires dedicated/fallback compactor LLM (`summarizer_llm`) into context pipeline middleware. Maps the user-facing turn budget `spec.max_iterations` to `2 * max_iterations` LangGraph nodes (1 turn = model + tools nodes), aligned with subagent `max_turns * 2`. |

```
route_external_tools(spec, script_execution, context_window)
  ├─ discover_mcp_servers()     connect in parallel, measure schema tokens, judge every tool
  ├─ load_openapi_services()    enabled services but no endpoint loaded → ConfigIncompleteError (openapi_load_failed)
  ├─ direct_budget(window, scripts_available)
  │    ├─ known window <= 32,768 and scripts can run → 0 (every service goes to scripts)
  │    └─ otherwise → 15K tokens shared by every server and service
  ├─ demote_over_budget(sizes)  the largest go to scripts whole, until the rest fit
  │    ├─ kept   → Turn1 direct tools (MCP tools with the shared result cache, OpenAPI endpoints)
  │    └─ moved  → one script skill per server or service
  └─ a skill the agent cannot call from a script
       ├─ the capability it runs under withholds EXECUTE (delegated child) → skills left out, warning logged
       └─ its configuration has no script execution → ConfigIncompleteError (external_tools_require_shell)
```

A service is routed by what it costs together with the others, never by its kind or by how a provider splits its tools across servers. Between windows of 33K and 64K tokens the standard pool is unchanged; only a known window of at most 32,768 tokens plans for no direct schema.

Routing policy and why blind-call gateways and tool-level deferral are not offered: `TOOL_DESIGN_STRATEGY.md` §2.5 and §10.2.

## Verification

| Layer | Tests |
| --- | --- |
| Unit | `tests/agent/_factory/test_direct_budget.py`, `test_external_tools.py`, `test_external_tools_budget.py`, `test_openapi_routing.py`, `test_mcp_routing_route.py`, `test_mcp_routing_safety.py`, `test_builder_context_window.py`, `test_builder_openapi_routing.py`, `test_builder_mcp_skill_set.py` |
| Integration | `tests/agent/_factory/test_mcp_routing_real_stdio_integration.py` (a real stdio server over the pool), `tests/agent/_factory/test_mcp_routing_slow_failure_integration.py` (a real stdio server that never answers next to a healthy one: the first assembly pays the wait once and later ones do not, assemblies that meet the same start share it, one probe retries it and a server that recovers is in the assembly after, an assembly cancelled in the middle of a start leaves no process and no recorded failure, a server that fails at once is started again and gets no probe, and stopping the pool under a probe in flight leaves no process), `tests/integration/test_openapi_fail_loud_integration.py`, `tests/agent/skills/mcp/test_openapi_skill_full_stack.py` (script → IPC server → proxy → service → real HTTP) |
| Architecture gate | `tests/architecture/test_openapi_fail_loud_gate.py`, `test_mcp_routing_two_outcomes.py`, `test_chat_model_wrappers_declare_models.py` |
| Chrome E2E (server) | `myrm-agent-server/tests/e2e/test_openapi_fail_loud_chrome_e2e.py`: load_failed UI SSE |
