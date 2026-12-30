# discover_capability/

## Overview
Unified Capability Discovery gateway. Indexes agent-bound searchable skills (MCP PTC + user skills) into a BM25 (lexical) search index. When bound skills exceed inline catalog capacity (`hidden_skill_count > 0`) and at least one searchable available model-invocable bound skill exists, ``sync_discover_capability_tool()`` registers the discovery tool (LLM-facing name: `skill_search_tool`); otherwise it removes it. Stream and HITL resume paths call the same sync when the bound set or its retention changed (`agent/_internals/skill_catalog_turn.py`), and compile the agent's graph again when the tool comes or goes; a thread whose catalog block already sent the model to the tool keeps it registered (`retain`) after the bound set shrank until everything is inline; an agent running with `no_builtin_tools` is never synced, since its registry refuses the tool.

**Query contract**: the index matches words in skill names and descriptions, and those are mostly English, so the description and the `query` argument ask for English keywords plus synonyms and do not promise that any language works. The engine translates the Chinese terms of its lexicon into English before it searches (`agent/meta_tools/skills/search/`), so a Chinese request can still reach an English skill; a term outside the lexicon is not translated, which is why the prompt keeps asking for English. A miss names the retry (English keywords or synonyms) and lists the bound skills as `- name: start of the description` lines, so the model can pick one by name instead of spending another round: all of them for a small catalog, as many as fit `ZERO_HIT_DIGEST_MAX_TOKENS` (500) for a large one, followed by the number left out and a pointer to `query='*'` (the full list, to use last); with no skill bound it names the retry only. A hit ends with the same one-line retry, except the `*` listing itself. The `No capabilities found` prefix is stable for callers that test for it.

**Boundary**: searches the **agent-bound skill library**. External marketplace install uses ``skill_market_tool`` when **product Turn1-mount** enables it (`enable_skill_market` / market backend wired in server `tool_setup/skill.py`); otherwise the discovery tool description points users to Settings → Skills → Discover.

## MCP / OpenAPI overflow policy (SSOT)

**Current harness outcomes** — see ``TOOL_DESIGN_STRATEGY.md`` §2.5:

| Outcome | When |
|---------|------|
| **Direct FC Turn1** | The service stays inside the one pool every MCP server and OpenAPI service of the agent shares: together ≤ `AGGREGATE_DIRECT_TOKEN_BUDGET` (15,000 tok); the largest are demoted first until the rest fit |
| **PTC** | The service is demoted (one skill per server or service); a known window ≤ `SMALL_CONTEXT_WINDOW_TOKENS` (32,768 tok) with scripts available demotes all of them |

Whether a further routing outcome is worth adding is under evaluation: `TOOL_DESIGN_STRATEGY.md` §10.2.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| discover_capability_tool.py | Core | Unified discovery meta-tool (LLM name: `skill_search_tool`), index sync (`sync_discover_capability_tool`; `retain` keeps the tool registered when every skill fits the inline catalog, for a thread already sent to it), `<BoundSkills>` XML output with a one-line retry hint; a search that finds nothing answers with the bound-skill digest (`_skill_digest`: one line per skill, descriptions cut at 80 characters, 500-token ceiling); description varies by `market_tool_mounted` and locale. | ✅ |
## Key Dependencies

- `backends`
- `toolkits`
- `agent.tool_management`
