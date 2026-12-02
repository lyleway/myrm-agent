# builtin_specs 模块

## 架构概述

预置智能体规格与 builtin 工具域：规格数据（纯数据层）+ 工具 ID SSOT + DTO validators + 自动初始化。对外聚合门面在根目录 `../builtin_agent_specs.py`。

上级文档：[../_ARCH.md](../_ARCH.md)。

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `types.py` | 核心 | `_BuiltInAgentSpec` dataclass（含 `max_iterations` 轮数语义字段）+ `_TOOL_*` 工具集常量 SSOT（含 `_TOOL_COWORK` = default + kanban） | ✅ |
| `concise_reply_style.py` | 辅助 | `CONCISE_REPLY_STYLE`：简洁型预置智能体共用的简短回复规则（含作用域一句），追加在各自 `system_prompt` 末尾；其余风格文本（创意 / 详尽 / 友好）直接写在对应规格的 `system_prompt` 里 | ✅ |
| `core.py` | 核心 | 核心预置智能体规格（`_CORE_BUILTIN_AGENTS`）；`builtin-economy` = Knowledge Work Cowork preset（`KNOWLEDGE_WORK_SYSTEM_PROMPT` + `CONCISE_REPLY_STYLE`） | ✅ |
| `search.py` | 核心 | Web 搜索预置智能体（`prompt_mode=search`，`max_iterations=30/50` 轮数预算）；Web UI  persona，非 Channel 绑定目标 | ✅ |
| `extended.py` | 核心 | 扩展预置智能体规格（`_EXTENDED_BUILTIN_AGENTS`） | ✅ |
| `vertical.py` | 核心 | 垂直领域预置智能体规格（`_VERTICAL_BUILTIN_AGENTS`） | ✅ |
| `builtin_tool_ids.py` | 核心 | `enabled_builtin_tools` SSOT：19 canonical IDs（17 UI 可切换 + 2 Agent 基线无开关）；含 `skill_market` / `skill_manage`（默认 OFF，Turn1 条件挂载）；`strip_deploy_incompatible_builtin_tools()` 按 deploy 剔除 `computer_use`（VNC）与 `external_cli`（仅 local/Tauri）；`normalize` 静默剥离 baseline ID；`persist_enabled_builtin_tools` DB 写校验 | ✅ |
| `builtin_tool_wire_cost.py` | 核心 | 配置面板的上下文占用实测表 `BUILTIN_TOOL_TOKENS`：15 个可开关的内置工具各自挂载的真实工具定义，按描述语言（英 / 中）各一个 token 值；`toggle_tool_costs(enabled_toggle_ids, locale)` 按占用从大到小返回已开启开关的成本（去重，无表项的 ID 如 Agent 基线不计）。零 I/O，由 `tests/services/agent/test_builtin_tool_wire_cost.py` 对着真实工具定义钉住 | ✅ |
| `builtin_tool_validation.py` | 辅助 | Pydantic `RequiredBuiltinTools` / `OptionalBuiltinTools` validators for DTO/API models | ✅ |
| `builtin_initializer.py` | 核心 | Built-in Agent 自动初始化 — lifespan Phase 1b 幂等创建 `builtin_agent_specs` 中的全部预置智能体（从该模块导入规格）；预置体默认不绑定 user 技能（`default_skill_ids` 为空即「不筛选」）；prebuilt 技能可见性由**用户开关** `enabled_prebuilt_ids` 统一决定（`app/core/skills/loader.py::create_skill_backend` 的 `allowed_prebuilt_ids` 白名单），与 agent 无关——所有预置体共享同一份用户级启用集（新装默认为空）；sync spec-controlled 字段含 `memory_extraction_preset` 与 `max_iterations`；`suggestion_prompts` 仅在 DB 值为空时填充（保护用户自定义）；re-export `_BUILTIN_AGENTS`/`_TOOL_*` 保持外部导入兼容 | ✅ |
| `__init__.py` | 辅助 | 子包标识；公共 API 由根门面 re-export | ✅ |

---

## 依赖关系

- 本目录 `builtin_tool_ids.py` — `DEFAULT_ENABLED_BUILTIN_TOOLS`
- `app/ai_agents/prompts/deliverable_discipline.py` — `KNOWLEDGE_WORK_SYSTEM_PROMPT`
- 本目录 `concise_reply_style.py` — `CONCISE_REPLY_STYLE`
- `app/services/agent/builtin_agent_specs.py` — 聚合 `_BUILTIN_AGENTS` 并 re-export 类型/常量
