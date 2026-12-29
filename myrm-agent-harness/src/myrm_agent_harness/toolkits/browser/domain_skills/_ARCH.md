# domain_skills/

## Overview

Builtin domain skills for repeated-domain acceleration. Each skill is a `manifest.json` (domains and tool metadata)
plus a static registry of runnable tools, `builtin.BUILTIN_DOMAIN_TOOLS`, which is the only source of executable code.
Navigate injection shows tool signatures (~20 tokens per tool); `run_site_tool` in `browser_manage_tool` runs a tool
from the registry. Nothing is loaded from disk or from a user directory at runtime.

## Architecture

```
manifest.json                      DomainSkillStore: domains + tool metadata (read-only)
builtin/__init__.py                BUILTIN_DOMAIN_TOOLS[(skill_id, tool)] -> async callable (the only runnable code)
```

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports DomainSkillStore, DomainSkillManifest, DomainTool, get_global_domain_skill_store | ✅ |
| types.py | Core | DomainSkillManifest, DomainTool frozen dataclasses (agent-facing metadata) | ✅ |
| store.py | Core | DomainSkillStore: manifest loading at construction, domain matching, process-wide singleton | ✅ |
| social_export.py | Utility | Social media data export helper (Excel .xlsx / UTF-8-SIG CSV) | ✅ |

| Submodule | Description |
|-----------|-------------|
| builtin/ | Builtin skills (x-com, bilibili, xiaohongshu, douyin): `manifest.json`, `tools/*.py` modules, and the static registry `__init__.py` |

## Allowed Dependencies

- Standard library (json, functools, logging, pathlib, urllib.parse)
- No `agent/`, `runtime/`, `backends/` imports
