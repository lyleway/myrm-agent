# builtin/

## Overview

Builtin domain skills for repeated-domain acceleration. Each skill owns a `manifest.json` (domains and tool
metadata) plus a `tools/` package of self-contained async callables. `__init__.py` statically registers every
runnable tool in `BUILTIN_DOMAIN_TOOLS`, the only executable source of domain tools.

## Architecture

```
__init__.py                        BUILTIN_DOMAIN_TOOLS[(skill_id, tool)] -> async callable (the only runnable code)
bilibili/manifest.json             Bilibili domains + tool metadata
bilibili/tools/*.py                Bilibili video feed, comments and export tools
douyin/manifest.json               Douyin domains + tool metadata
douyin/tools/get_video_feed.py     Douyin video feed tool
x_com/manifest.json                X domains + tool metadata
x_com/tools/get_timeline_posts.py  X timeline tool
xiaohongshu/manifest.json          Xiaohongshu domains + tool metadata
xiaohongshu/tools/get_note_feed.py Xiaohongshu note feed tool
```

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Registry | Static registry `BUILTIN_DOMAIN_TOOLS` mapping `(skill_id, tool_name)` to builtin async callables | ✅ |
| `bilibili/` | Skill | Bilibili manifest and tools under `tools/` | ✅ |
| `douyin/` | Skill | Douyin manifest and tools under `tools/` | ✅ |
| `x_com/` | Skill | X (Twitter) manifest and tools under `tools/` | ✅ |
| `xiaohongshu/` | Skill | Xiaohongshu manifest and tools under `tools/` | ✅ |

## Allowed Dependencies

- `myrm_agent_harness.toolkits.browser.session` (typing only)
- Skill tool modules and the standard library
- No runtime filesystem loading of tools
