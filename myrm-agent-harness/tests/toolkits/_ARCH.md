# tests/toolkits/

## Overview

Mirrors `src/myrm_agent_harness/toolkits/<name>/` — one subdirectory per shipped toolkit package.

## Rules

1. **Name parity**: `tests/toolkits/<name>/` must have a matching `src/myrm_agent_harness/toolkits/<name>/` package.
2. **No empty shells**: every subdirectory must contain at least one `test_*.py` (or be deleted). Empty dirs with only `__pycache__` are forbidden.
3. **Root-level tests**: only genuinely cross-toolkit shared tests may live as `tests/toolkits/test_*.py` beside subdirs. Single-domain tests must live in their toolkit's subdirectory (e.g. MCP tests go under `mcp/`).

## Submodule index

| Path | Mirrors | Notes |
|------|---------|-------|
| `browser/` | `toolkits/browser/` | Real Chromium tests need `integration` / `e2e` markers |
| `code_execution/` | `toolkits/code_execution/` | Sandbox / security |
| `computer_use/` | `toolkits/computer_use/` | Live tests that reach the real desktop stack stay out of the default run (`integration` marker or an opt-in env var) |
| `git_workspace/` | `toolkits/git_workspace/` | Real `git` against throwaway repositories and a local bare remote; ssh and `gh` are scripts, nothing reaches the internet |
| `mcp/` | `toolkits/mcp/` | MCP client pool；真实 loopback 服务器覆盖 TLS/mTLS、重定向防护、连接池熔断/单飞、工具枚举与会话重连；永不应答的真实 stdio 服务覆盖慢失败的后台探测与被取消的启动（不留进程、不卡在 SDK 的传输收尾），永不应答的回环 streamable HTTP / SSE 服务覆盖同一条路径的远程形态（连接被放开） |
| `memory/` | `toolkits/memory/` | Memory manager |
| `openapi_bridge/` | `toolkits/openapi_bridge/` | Spec parsing / tool generation / HTTP executor; the executor's credential binding and retry rules have their own files while its path template and value encoding sit with the request-execution tests, and `conftest.py` scripts the HTTP layer |
| `terminal/` | `toolkits/terminal/` | Real pty tests on POSIX; the real ConPTY suite runs on a Windows host only; the Windows adapter is also covered by a pywinpty double on every host |
| `wiki/` | `toolkits/wiki/` | Wiki pipeline |
| *(other subdirs)* | same-name under `src/.../toolkits/` | See disk listing |

## Gate

`tests/architecture/test_toolkits_test_mirror.py` enforces name parity and non-empty test trees.

## Parent

[tests/_ARCH.md](../_ARCH.md)
