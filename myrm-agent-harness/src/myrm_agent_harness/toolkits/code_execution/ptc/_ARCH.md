# ptc/ — Workflow RPC（DW PTC 基础设施）

## Overview

**PTC 家族 SSOT**：见 [EXECUTION_SYSTEM.md § PTC 家族](../EXECUTION_SYSTEM.md#ptc-家族programmatic-tool-calling)。

本目录实现 **DW PTC** 分支：RPC 基础设施，供 LLM 编写的 Python 脚本通过 **有界工具集**（`spawn_subagent`、`notify`）调用 Harness 能力，中间结果不进 LLM context。

**MCP PTC**（脚本批量调 MCP）走 bash + `skills.*/tools.*` IPC，**不经过**本目录 RpcServer。两分支同属 PTC，实现路径不同。

## Architecture

```
Dynamic Workflow engine
         ↓
inject_ptc_for_python_execution(ptc_tools=[spawn, notify])
         ↓
PtcRpcServer (asyncio UDS/TCP)
         ↓
Child Process ← myrm_tools.py (generated stubs for allowed tools only)
        ↓                     ↑
  script runs      ←→   _rpc_call() per tool
        ↓
  stdout/stderr → returned to workflow summarizer
```

## File Index

| File | Role | Description |
|------|------|-------------|
| __init__.py | Package | Public API exports |
| _ARCH.md | Doc | This architecture document |
| models.py | Data | Pydantic models: PtcConfig, RPC protocol, execution trace |
| security.py | Security | Env scrubbing, blocked params, safe prefixes |
| helpers.py | Codegen | Built-in helper source (json_parse, shell_quote, retry, path_join) |
| stub_generator.py | Codegen | Generates myrm_tools.py from the enabled tool list. Stubs return the tool's native payload (`-> object`): dict/list stay structured, strings stay strings, empty becomes `None`. Optional params are forwarded with `is not None` so `""`/`0`/`False` are not dropped. |
| rpc_server.py | Server | Asyncio UDS/TCP server (one per execution). A request spends the call budget only after its token is checked; a call whose client closes its end first is cancelled and gets no answer; `stop()` cancels the calls in flight before it waits for the server to close. |
| dispatcher.py | Dispatch | Routes RPC requests to `tool.ainvoke()`, records trace. Normalizes the result to a JSON-native payload (unwraps `ToolMessage.artifact`, dumps Pydantic models) so orchestration primitives declared `-> dict` reach scripts as dicts. |
| context.py | Context | PTC nesting guard ContextVar (`ptc_nesting_guard`); read at inject entry to reject nested sessions. | ✅ |
| ptc_injection.py | Orchestrator | Ephemeral RPC server lifecycle + env injection; fail-closed when RPC start fails (no plain exec fallback). |

## Key Design Decisions

1. **UDS default, TCP fallback** — UDS provides zero-TCP-handshake latency and filesystem-based auth (chmod 600). TCP for Windows only. The server mints a per-process bearer token compared in constant time; a request without it is rejected.

   **Track comparison** (they are separate transports; do not assume one's protections cover the other):

   | | Track 2 — this dir (`rpc_server.py`) | Track 1 — `agent/skills/mcp/ipc_proxy.py` |
   |---|---|---|
   | Socket mode | `0600` | `0600` |
   | Socket directory | private `myrm_ptc-<pid>` with `0700` | private `myrm-agent-mcp-<pid>` with `0700` |
   | Request auth | per-process bearer token, constant-time compare | per-process bearer token, constant-time compare |
   | Call budget | `PtcConfig.max_tool_calls` (50) per execution (the server lives for one execution), spent only by requests that passed the token check | `DEFAULT_MAX_CALLS_PER_EXECUTION` (50) per script, keyed by trace id (`ipc_call_budget.py`); plus a loose per-session backstop `DEFAULT_SESSION_CALL_CEILING` (500 calls / 600 s) against a script that re-keys its trace id |
2. **Length-prefixed binary protocol** — 4-byte big-endian length prefix + JSON body. Simple, fast, no framing ambiguity.
3. **One connection per call** — Eliminates connection pooling complexity. UDS connect() is ~10μs locally. The client keeps its end open until it has read the answer, so end-of-stream (or a reset) while the call runs means nobody is left to receive the result: the server cancels the call, records it as failed in the trace, and writes nothing. A client that half-closes after sending is treated the same way. A tool body already running in a worker thread cannot be interrupted; its result is dropped.
4. **Security-first** — Env scrubbing removes all secrets, recursive PTC blocked, terminal params filtered.
5. **Direct tool calls** — Dispatcher calls `tool.ainvoke()` itself, outside the agent graph: a script's calls do not pass `tool_interceptor_middleware`, its guards or the executor's request-stop gate. They are bounded by the per-execution call budget (design point 1) and by cancelling the script.
6. **Project mode** — When enabled, child process runs in user workspace with venv python, allowing import of project dependencies (pandas, numpy, etc.). Resolves paths at runtime from executor ContextVar.
7. **Prompt contract** — The bash tool description (`TOOL_DESCRIPTION_EN` / `TOOL_DESCRIPTION_ZH`) teaches raw Python source as the command, with skill/MCP calls batched through `asyncio.gather`; single-step work uses native tools. DW orchestration uses inject_ptc with spawn/notify only.

## Dependencies

- `pydantic` (models)
- `langchain_core.tools` (BaseTool for stub generation and dispatch)
- Standard library: `asyncio`, `socket`, `struct`, `json`, `tempfile`
