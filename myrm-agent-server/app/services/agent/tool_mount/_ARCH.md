# tool_mount/

## Overview

Server SSOT for **when** harness meta tools (file + shell bundle) mount per product entry.

Harness `get_meta_tools(file_access_mode, enable_shell_tools)` remains the factory; this module is the product decision layer.

## Mount matrix

| Surface | FileAccessMode | Meta shell | SSOT |
| --- | --- | --- | --- |
| `WEB_CHAT`, `CHANNEL`, `KANBAN`, `VOICE`, `EVAL` | `FULL` | On | `resolve_agent_mount` |
| `WEB_FAST` | `SPILL_AND_UPLOADS` | Off | `resolve_agent_mount` |
| `CRON` unrestricted | `FULL` | On | `resolve_agent_mount` |
| `CRON` restricted | Allow-list | Allow-list | `tools_policy` intersect + `resolve_agent_mount(..., cron_job_tools_allowed=...)` |
| Delegated child (`CustomAgentFactory`, `EphemeralAgentFactory`) | `FULL` if the bound capability allows WRITE, else `WORKSPACE_READ_ONLY` | On iff the capability allows EXECUTE (no handle bound: `FULL`, On); a child that cannot execute keeps its directly bound MCP / OpenAPI tools and is not handed the ones only a script can call (the harness leaves them out with a warning) | `resolve_child_meta_mount` |

## PTC

`apply_ptc_meta_mount` in factory: forces `FileAccessMode.FULL` + shell when the agent reaches an MCP server or an enabled OpenAPI service (`reaches_external_services`) **only if** shell was already enabled (respects Fast / Cron file-only). Fast clears both kinds of service and Cron binds none, so neither can meet the harness refusal `external_tools_require_shell` (a service only scripts can call on an agent that cannot run one); `tests/core/cron/test_cron_binds_no_external_services.py` keeps Cron that way.

## Files

| File | Role |
| --- | --- |
| `surfaces.py` | `ExecutionSurface` enum |
| `resolver.py` | `resolve_agent_mount`, `resolve_child_meta_mount`, `reaches_external_services`, `apply_ptc_meta_mount` — preserves profile flags including `enable_skill_market` / `enable_skill_manage` |

Persist catalog ID `code_execute` remains in `builtin_tool_ids.AGENT_BASELINE_BUILTIN_TOOLS`; runtime flag is `enable_shell_tools`.
