# select/

## Overview

Skill selection meta-tool. Bound skill catalog (`get_metadata_summary` XML) is injected into the conversation's HumanMessages via `skill_catalog_delivery.py`: the **first** one carries the frozen `<bound_skills>` baseline, a later one the `<bound_skills_update>` tail — not in `skill_select_tool` tool description. MCP skills (e.g. `mcp_12306_mcp_skill`) appear in that catalog; MCP function docs load via tool return / workspace files after selection. `skill_names` accepts one or more jointly applicable skills; generic selection rules stay in the static tool description, L1 keeps only hidden/search rules and, when an MCP entry lists its functions, the `<function_index_rules>` block. Rule 1 (select on turn 1) carries one exception: when the catalog says an entry can be used without selecting it, follow the catalog. Such an entry lists `<functions>` (`agent/skills/runtime/function_index.py`); the model calls them from `bash_code_execute_tool` and selects the skill only for the full signatures, so a task one function answers skips the select round. A name the model writes is resolved with `resolve_skill_reference` (exact name, storage id, then a canonical spelling that must be unique): `data-analysis`, `data_analysis_skill` and `Data-Analysis` select the same skill, and an ambiguous spelling is reported as not found, never guessed. Bookkeeping (the loaded-skill scope, `skill_instances`) uses the name the catalog lists; the `<skill_entry name>` echoes what the model typed.

## Architecture

```
Bound skills → resolve_catalog_display_skills() → get_metadata_summary()
                                         ↓
                    ensure_skill_catalog_in_messages() → first HumanMessage <bound_skills>
                    plan_catalog_update()/prepend_catalog_update() → later HumanMessage <bound_skills_update>
                                         ↓
                              LLM sees catalog via messages[]
                                         ↓
                    skill_select_tool.description = static rules only (prompt-cache stable)
                                         ↓
                    ┌── explicit [use X] → SkillAgent._preload_explicit_skill()
                    │                      → 0-roundtrip SOP injection into HumanMessage
                    │                      → passes through unchanged when no named skill delivers an SOP
                    │
                    └── implicit (LLM auto-select) → skill_select_tool(skill_names)
                                         ↓
                         ┌── first load → full SOP ToolMessage (普通 skill 作者文档；MCP L2 单 server ≤8000 tokens（仅名称索引时 ≤3000）)
                         └── already loaded → concise summary (~200 tokens)
```

**Explicit skill injection**: When the user explicitly invokes a skill (via slash command or command palette), the message arrives as `[use skill_name] args`. `SkillAgent._preload_explicit_skill()` detects this pattern, calls `get_skill_document()` to load the SOP, and injects it directly into the query with an `[IMPORTANT: ...]` header. This eliminates one LLM round trip (2-5s + 500-2000 token savings per invocation). If none of the named skills can deliver an SOP (not found, unreadable, no content), the query passes through unchanged, without a NOTE: an agent with the built-in skill tools reads the tag under Rule 6 of this tool's description, one without them receives the text as typed; a bundle `[use s1,s2]` injects the skills that deliver an SOP and names every skill it left out (unknown name, unreadable SOP, past the preload size budget) with its reason in a `[NOTE: ...]` line after the header, so the model can load it with `skill_select_tool` (an agent without the built-in tools is told to tell the user instead).

**Loaded-skill deduplication**: Uses `get_loaded_skills()` ContextVar to detect already-loaded skills, read per name at the moment the name is reached: a skill named twice in one call, or under two spellings, loads its SOP once and each later mention gets the summary. Returns a concise summary via `build_reload_summary()` / `build_reload_summary_with_index()` in `skill_document_loader.py` (tool names from `MCPSkillData.tools` + compact linked index + `file_path` hint, ~200 tokens) instead of the full SOP, preventing the select → compact → re-select token waste loop. Separate `skill_select_tool` calls in one assistant message run concurrently and are not serialized, so each can still deliver the same skill's SOP. A skill enters the loaded scope only after its SOP is delivered (`add_loaded_skill` follows a successful `get_skill_document`): the skill-boundary guardrail (`middlewares/guardrails/providers/skill_boundary.py`) and the turn's tool allowlist (`middlewares/tooling/skill_attenuation_middleware.py`) read that scope, so claiming a skill before its load finishes would change what they allow while the model holds no SOP yet, and a concurrent call could answer "already loaded" for a skill whose load then fails.

**L1 disclosure footer** (`l1_disclosure_footer.py`): On first load, `get_skill_document()` in `skill_document_loader.py` appends `[Linked files]` (from `list_skill_resources`, allowed subdirs only, capped) and `[Skill config]` (schema defaults ∪ instance `config_overrides`, redacted) to the ToolMessage/HumanMessage body only — not SystemMessage. MCP skills skip footer. Instance map wired from server `default_skill_instances` → harness `_default_skill_instances` (same SSOT as env bash injection).

**Cross-turn persistence**: `SkillAgent.run()` calls `rehydrate_loaded_skills_from_history()` (`agent/skills/runtime/session_skills_rehydrate.py`) before the first model call. It merges prior `skill_select_tool` evidence from `chat_history` with `context.session_loaded_skill_names` (server SSOT on `Chat.session_loaded_skill_names`, survives compaction and the 50-message history window). Recorded names resolve through the same `resolve_skill_reference`, so a session that recorded a skill under another spelling (the runtime name with a `_skill` suffix) still restores it, once per skill; the turn-end write-back stores the listed names, so the stored names become the catalog's spelling. Bundle `[use s1,s2]` preload registers **every** successfully injected skill in `loaded_skills` before the first model call so trust attenuation unions all `allowed_tools`.

**Usage stats**: First load / successful file read notes the selection via `backends.skills.usage_recorder.record_skill_selection()`; the run's end writes one use per skill to `{skill_dir}/.stats.json` for Curator (`commit_skill_run_usage`). Selecting is a use, never an outcome: failed loads and missing files leave no trace, reload summaries do not re-record, and the run scope dedupes repeats.

**Prompt cache**: `skill_select_tool` description bytes are static rules only (no skill names); `skill_search_tool` cross-references are injected via `with_dynamic_hints` and stripped by `_weave_dynamic_schemas` when search is not mounted. `hidden_count` appears on the HumanMessage ``<bound_skills>`` attribute and in catalog `routing_rules` when the L1 token budget omits entries, which are then named on one `<hidden_skill_names>` line; inline catalogs emit no generic routing rules. Bind changes update the new HumanMessage (messages[] tail), not tool schema — avoids `tool_definitions_changed`. The first HumanMessage `<bound_skills>` baseline is written once per (re)built conversation and never rewritten; a bind-list drift on a continued thread is delivered as `<bound_skills_update>` (full current list) on the new HumanMessage (`agent/_internals/skill_catalog_turn.py`). The in-process `skill_search_tool` index is rebuilt when the bound-set fingerprint changes, on new-message and HITL `Command(resume=…)` turns alike; crossing the L1 token budget (hidden_count > 0 with a searchable available model_invocable bound skill) mounts `skill_search_tool` and so changes the tool array of a continued thread (counted as `tools_signature_changes` in `turn_context`); once a catalog block of the thread named hidden skills, the tool stays mounted on every later turn and resume of that thread, also after the bound set shrinks until everything is inline. Explicit injection operates on HumanMessage only — zero impact on tool-prefix cache.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Skill selection tool module + `get_skill_document` export. | — |
| skill_select_tool.py | Core | Static-description skill selection meta-tool; invoke handler resolves each written name with `resolve_skill_reference` and loads the SOP. | ✅ |
| skill_document_loader.py | Core | SOP load pipeline, L2 file read, reload summaries, L1 footer orchestration. `get_skill_document` returns an empty string when no SOP can be delivered (the backend read failed and is logged, it returned no content, or the skill has no document source), so neither `skill_select_tool` nor the `[use]` preload counts that skill as loaded. A stored skill's document carries `skill_call_notice` under its title (call a script by its full `.claude/skills/<name>/…` path as one plain command; what a plain call is lives in `agent/skills/runtime/skill_invocation.py`). A dynamic command in a skill document (a backticked command after `!`) runs with a 10 s deadline, its output read through `communicate_bounded` (5 MiB per pipe, then cut to 2000 characters in the document), and the command, started in its own process group, is killed together with everything it started at the deadline or when the run is cancelled. | ✅ |
| l1_disclosure_footer.py | Core | L1 linked-files index + config block footer for `get_skill_document`. | ✅ |

## Key Dependencies

- `backends.skills` (SkillBackend, SkillMetadata)
- `agent.skills.runtime.catalog_summary` (get_metadata_summary)
- `agent.skill_agent` (SkillAgent._preload_explicit_skill — consumer of `get_skill_document`)
- `agent.skill_agent.skill_reference` (`resolve_skill_reference` — unique resolution of a written skill name; imported lazily, the package eagerly imports the meta-tools)
