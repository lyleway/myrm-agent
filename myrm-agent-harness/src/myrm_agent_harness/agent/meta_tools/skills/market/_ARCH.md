# market/

## Overview
External marketplace skill install meta-tool (LLM-facing name: `skill_market_tool`; actions: `search`, `install`, `install_from_url`). The host (the product layer) builds it with `create_skill_market_tool` and mounts it on Turn 1 when `enable_skill_market` is ON, passing it through `tools=`; neither `get_meta_tools` nor `SkillAgent` creates it.

**Boundary**: searches and installs from **external sources** (GitHub, skills.sh, etc.). For skills already bound to the agent, use `skill_search_tool` + `skill_select_tool` instead.

**Host contract**: the description and the install result send the model to the skill catalog and the built-in `skill_select_tool`. An agent running with `no_builtin_tools` gets neither, so its host leaves this tool unmounted.

**Not done on purpose** (each with the condition that reopens it):
- A "detail" action beyond `search`, `install` and `install_from_url`: the product asks for search and install in chat, and the catalog's detail view is an HTTP route. When the product wants details in chat, one commit adds the action, both description languages (the twin parity gate checks them), the protocol member and its server implementation, with tests.
- Uninstall from chat: the skills HTTP API and `skill_manage` (`delete`) already cover it, and a chat entry would give the model a write path with cascading deletion (`agent/skills/market/file_uninstall.py`). When the product promises uninstalling market skills from chat, one commit adds a single uninstall flow shared by the route and the tool (dependents check, disable, clearing every agent's allowlist, audit, config version, `SKILL_POOL_UPDATED`).
- A Chinese version of the dynamic hints that this tool and `skill_select_tool` append to their descriptions: they are English-only (conditional cross-references to `skill_search_tool`), the select hint has always read that way in Chinese sessions, and nothing shows harm. Reopen when a real-model comparison shows Chinese sessions doing worse on these two tools.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Skill market meta-tool. | — |
| skill_market_tool.py | Core | Skill market meta-tool (LLM name: `skill_market_tool`). | ✅ |

## Key Dependencies

- `backends`
