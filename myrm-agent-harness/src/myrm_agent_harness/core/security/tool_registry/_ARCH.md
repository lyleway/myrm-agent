# tool_registry/

## Overview

Tool metadata registry domain — the SSOT for built-in tool names, permission-type
mapping, canonical params, safety metadata, and canonical tool-group mapping.
Nine files by concern: `registry.py` holds the permission/group SSOTs and the safety resolver; `governance.py` holds the audit-only governance coverage declarations that `registry.py` re-exports; `ptc_safety.py` holds the dynamic safety store of MCP tools; `persistent_state_tools.py` holds the one list of the memory, kanban-orchestrator and skill-install mutators that a read-only session denies and the untrusted ingress fence fences; `file_args.py` is the one definition of which arguments carry a file tool's files that the engine, the approval hash, the taint extractors and the session grant share, and of the `:START-END` line-range grammar that the verdict strips and the file tools parse; `url_args.py` is the one definition of which arguments carry a network tool's URLs and of which tools take them, shared by the engine's URL syntax check, blocklist, per-domain approval and rule targets and by the taint exemption;
`safety_table.py` holds the `SafetyMetadata` model and the `TOOL_SAFETY_METADATA`
table; `taint_extractors.py` holds the pure argument extractors that label taint sources;
`safety.py` is the module-load coverage gate warning when built-in
tools lack explicit safety declarations. `__init__.py` is the aggregation facade
preserving the flat-module import surface for all consumers.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Aggregation facade — re-exports registry + safety public/internal symbols. | ✅ |
| registry.py | Core | Tool safety SSOT — TOOL_PERMISSION_MAP, BUILTIN_TOOL_NAMES, TOOL_GROUP_MAP/TOOL_TO_GROUP/TOOL_GROUP_NAMES, PARENT_BOUND_WRITER_TOOLS (writers over the running agent's own todo file, goal and kanban board, derived from the groups and safety metadata), TOOL_CANONICAL_PARAMS, AUTO_APPROVED_BUILTIN_TOOLS/AUTO_APPROVE_REASONS/RULESET_COVERAGE_WHITELIST/EXPLICIT_MCP_FALLBACK_TOOLS/DYNAMICALLY_RESOLVED_TOOL_NAMES (governance audit declarations), resolve_safety_metadata/resolve_permission_type/compute_canonical_args_hash, the PTC store symbols re-exported from `ptc_safety.py`, module-load safety gate. Two vocabularies live here: tool names (`BUILTIN_TOOL_NAMES`) and permission types (the values of `TOOL_PERMISSION_MAP`); a set keyed by tool name holds tool names only, and a check that needs the permission type of a call takes it from `resolve_permission_type(tool_name, tool_input)`. | ✅ |
| ptc_safety.py | Core | Dynamic safety store of MCP tools reached through the PTC proxy — `MCPAnnotations`, `register_ptc_safety_metadata` / `get_ptc_safety_metadata`, thread-safe `unregister_ptc_safety_metadata` / `evict_ptc_safety_metadata_by_prefix`, and the private table and lock behind them. A tool has one record, keyed by its prefixed name (`mcp__{server}__{tool}`), the identity the permission rules, the loop guard and the connection pool use; registering a name again replaces its record, and a script's skill import reaches the same key through `McpSkillSet.resolve_tool` of the run's own agent. `registry.py` re-exports every symbol and reads the table in `resolve_safety_metadata`. | ✅ |
| persistent_state_tools.py | Core | `PERSISTENT_STATE_MUTATOR_TOOLS` — the built-in tools, each governed under its own name, that write a memory entry (`memory_save_tool`, `memory_manage_tool`), plan or cancel work on the kanban board (the orchestrator tools `kanban_add_task`, `kanban_unblock`, `kanban_cancel_task`, `kanban_retry_task`, `kanban_revise_plan`) or install a skill (`skill_market_tool`). `read_only_permissions()` denies them and `DISALLOWED_UNTRUSTED_TOOLS` fences them, both from this one set. The kanban worker tools are not in it: a worker reports on its one bound task and keeps working under any posture. | ✅ |
| safety_table.py | Core | `SafetyMetadata` dataclass, `_FAIL_CLOSED_DEFAULTS` and the `TOOL_SAFETY_METADATA` opt-in whitelist (re-exported by `registry.py`); taint extractors are imported from `taint_extractors.py`. | ✅ |
| file_args.py | Core | `FILE_ARG_KEYS` (every argument name a file tool receives its files under), `PATHS_ALIAS_KEYS` (the subset `file_read_tool` accepts for its `paths`), `coerce_path_list` (the one reading of an array or JSON-array-text path argument, shared with `FileReadInput`, the concurrency router and `url_args.py`), `typed_file_args` (each path string of a string, a JSON-array text or a list, exactly as sent: the text a file tool opens; a name made only of whitespace is a name; a caller judging a tool that is not a file tool names further argument keys through the keyword-only `extra_keys`, which leaves `FILE_ARG_KEYS` as it is), `file_arg_values` (the typed paths, each followed by the spelling without the whitespace around it when there is any, because a path that names nothing heals to the trimmed spelling), `READ_RANGE_PATTERN` (the one grammar of a path's trailing `:START-END` / `:START-` line range; `parse_path_with_range` of the file tools reads its numbers with it), `strip_read_range` (the file a path names, regex-only so it is safe on any text), `is_url`, `names_host_file` (whether a path names a file on the host: not a URL and not the `/mcp/` or `vault://` namespace, which count only at the start of the text, so a space before `http://` or `/mcp/` makes a host name of it), `host_file_paths` (the host files a call may open, spelling by spelling through `names_host_file`, each path in the form with and without its range / cut at the first colon, each once at its first place, in time linear in the number of entries; accepts the same `extra_keys`). Shared by the engine's path-zone verdict and rule targets, the session directory grant (through `typed_file_args`: a grant follows the text a tool opens), the approval-hash canonical params of `file_read_tool` and the taint extractors. | ✅ |
| url_args.py | Core | `URL_ARG_KEYS` (`url` for `browser_navigate_tool`, `urls` for `web_fetch_tool`) and `url_arg_values` (every non-empty URL of a call, passed as a string, a JSON array string or a list, read with `coerce_path_list`), `url_host` (the canonical host of a URL, as `utils/url_syntax.py` spells it; a string with no canonical form stands for itself), `url_arg_hosts` (the distinct hosts of a call, in order) `url_arg_error` (why a value containing `://` has no canonical form: a backslash, a percent-encoded host, a malformed authority or port) and `URL_BEARING_PERMISSIONS` (the permission types `web_fetch`, `net_fetch` and `browser_navigate` of the tools that take those arguments; a host list judges only their calls by them, because a `url` key on any other call names nothing the tool dials). Shared by the engine's URL syntax check, domain blocklist, per-domain approval and rule targets and by the taint exemption, so a fetch is judged by the pages it actually names; `TOOL_CANONICAL_PARAMS["web_fetch_tool"]` hashes the same `urls` argument. | ✅ |
| taint_extractors.py | Core | Pure taint-label extractors for tool arguments — `sanitize_url_for_taint` / `taint_url_from_args` (scheme+host+path only), `taint_secret_file_from_args` (credential files named by any file-tool argument spelling, including the `paths` list `file_read_tool` actually sends and its `path:START-END` selector; template markers are judged on the file name only), `taint_secret_command_from_args`; wired into `TOOL_SAFETY_METADATA` as `taint_extractor` callbacks. | ✅ |
| safety.py | Core | `check_safety_coverage()` — module-load warning when built-in tools (BUILTIN_TOOL_NAMES ∪ EXPLICIT_MCP_FALLBACK_TOOLS) lack TOOL_SAFETY_METADATA entries. Scope mirrors the CI governance gate. | ✅ |
| `governance.py` | Core | Governance coverage declarations for built-in tools. — AUTO_APPROVE_REASONS: valid governance reason categories; AUTO_APPROVED_BUILTIN_TOOLS: built-in tool → governance approval reason; EXPLICIT_MCP_FALLBACK_TOOLS: tools that intentionally keep the mcp_invoke ASK baseline; DYNAMICALLY_RESOLVED_TOOL_NAMES: tools resolved by sub-action inside resolve_permission_type() (+1 more) | ✅ |

## Governance Coverage Declarations

Built-in tools NOT in `TOOL_PERMISSION_MAP` and NOT covered by a dynamic
`resolve_permission_type()` branch MUST be declared in
`AUTO_APPROVED_BUILTIN_TOOLS` with a reason from `AUTO_APPROVE_REASONS`.
Permission types produced by `TOOL_PERMISSION_MAP` without an explicit
`DEFAULT_RULESET` rule MUST be declared in `RULESET_COVERAGE_WHITELIST`.
These declarations are audit metadata consumed by
`scripts/validate_tool_registry.py` (CI gate); they do not change runtime
permission resolution. Adding a built-in tool that silently bypasses governance
fails the CI gate.

The gate iterates the **registered built-in universe** (CORE/HIGH_PRIORITY/EXTENDED
layers of `_TOOL_LAYERS` + server bootstrap), not the static
`BUILTIN_TOOL_NAMES` whitelist. A registered tool is covered when it has a
permission mapping, a dynamic resolver branch (its name must be in
`DYNAMICALLY_RESOLVED_TOOL_NAMES` — the single source of truth for
`resolve_permission_type()` sub-action branches, consumed by the gate so the
list cannot drift), an `AUTO_APPROVED_BUILTIN_TOOLS`
declaration, or an `EXPLICIT_MCP_FALLBACK_TOOLS` declaration (intentional
`mcp_invoke=ASK` for high-blast-radius tools that must NOT be promoted to their
own name — promoting would flip the runtime baseline to ALLOW). The gate also
enforces bidirectional consistency: `BUILTIN_TOOL_NAMES` must be a subset of
the registered built-in universe, and must not overlap
`EXPLICIT_MCP_FALLBACK_TOOLS`. EXTERNAL-layer tools are server vendor tools
governed by the server layer; the harness gate only
annotates them as `server_managed` and never forces a declaration on them.

## Key Dependencies

- None within `core.security` (foundation layer); `safety.py` lazily imports `registry.py` from within the function body to avoid a load-time cycle.

## Consumers

- `agent/security/tool_registry.py` — thin facade re-exporting public + private symbols
- `agent/middlewares/` (tool_conflict_gate, approval, _runtime_tool_governance) — permission/safety resolution
- `agent/security/config.py` (`read_only_permissions`) and `agent/security/guards/untrusted_ingress_fence.py` — `PERSISTENT_STATE_MUTATOR_TOOLS`
- `toolkits/mcp/tool_processing.py` — PTC dynamic safety registration
- `backends/skills/_runtime.py` — TOOL_GROUP_NAMES for skill conditional activation
- `tests/agent/security/test_tool_registry.py` — monkeypatches `registry.BUILTIN_TOOL_NAMES` + logs via `core.security.tool_registry.safety`
