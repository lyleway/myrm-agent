# services/migration 模块架构

## 架构概述

外部 AI 助手数据迁移服务层（三部署均等：Local/Tauri 使用文件系统扫描，Cloud/SaaS 通过 ZIP 上传）。五车道编排：指令（Agent system_prompt / 全局设置 / `.myrm/rules`）、全局记忆、技能审核、凭证 opt-in、**MCP 配置迁移**、**Hermes Cron 定时任务（paused 导入 + batch rollback）**。Wizard dry-run 必须使用 source id 映射的 memory adapter（禁止裸 `auto` 误路由）。OpenClaw workspace Markdown 合并进 `openclaw_memory`；多 workspace 同文件名合并。MCP 配置从竞品 payload 自动提取并转换为 MCPServerConfig 格式，默认 `enabled: false`，用户在前端审核后手动启用；当竞品显式声明 `supports_parallel_tool_calls: false`（或 `supportsParallelToolCalls: false`）时，会映射为 `hostSerial: true` 保留串行策略语义；`transport=http` 会归一化为 `streamable_http`；若提供 `keepalive_interval` / `keepaliveInterval`，仅在 remote transport 且 `>=5s` 时透传为 `keepaliveInterval` 供长连接保活，`stdio` 或低于 5 秒的值会被忽略并在 preview 中标记解释。渠道在覆盖矩阵标 manual。迁移来源元数据由 `source_manifest.py` 单一真源维护（display name / import source / discover mode / deep-link capability），API 明确下发 `source_manifest_authoritative` 覆盖语义，前端据此决定是否替换本地默认映射；当 payload 未完整覆盖 SSOT source ids 时会自动降级 `source_manifest_authoritative=false`。

### 支持范围策略（封闭集合）

**Wizard 自动发现的来源（本地 filesystem scan）固定为 6 种：**

| id | 产品名 | 发现方式 |
|----|--------|----------|
| `hermes` | Hermes | 本地 scan |
| `openclaw` | OpenClaw | 本地 scan |
| `claude` | Claude Code | 本地 scan（含 `projects/*/memory` 自动记忆与设置里的 `autoMemoryDirectory`） |
| `codex` | Codex | 本地 scan（含 `memories/MEMORY.md` / `memories/memory_summary.md`） |
| `pi` | Pi | 本地 scan |
| `plur` | PLUR | 本地 scan（`PLUR_PATH` / `~/.plur` / `engrams.yaml`）+ ZIP upload |

**ZIP upload 检测的来源（Cloud/SaaS 与 Local 均可）：**

| id | 产品名 | 发现方式 |
|----|--------|----------|
| `chatgpt` | ChatGPT | ZIP upload 内检测 conversations.json |
| `gbrain` | gbrain | ZIP upload 内检测 ≥3 个含 YAML frontmatter `type:` 字段的 .md 文件 |
| `plur` | PLUR | ZIP upload 内检测 Open Engram Standard 的 `engrams.yaml` |

**政策**：不添加 Cowork、Cursor、Windsurf、Trae、QwenPaw 或其他工具的 Wizard 扫描/导入。Memory Center 手动导入（如 `cursor_rules`、`mem0`、归档 JSON）与 Wizard discover **解耦**，不受此政策限制。ChatGPT 属于 upload-only 类型，不扩展 filesystem probe。

新增 probe/loader 须修改本 `_ARCH.md` 并获产品确认；默认拒绝。

**Architecture 守门**：`tests/architecture/test_migration_source_closure.py` 强制 probe 模块、manifest 本地扫描 id 集合与 loader 注册三处同步。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `source/`（子包） | 核心 | 迁移源处理子域：发现、SSOT 清单、探针、payload 加载与拆分、迁移 DTO、凭证导入、模型迁移。9 个 `source_*` 模块聚合于此，`source/__init__.py` 为聚合门面统一 re-export | ✅ |
| `hermes/`（子包） | 核心 | Hermes 迁移子域：cron 迁移（jobs.json → Myrm CronJob 映射 + dry-run plan + confirm 写入 CronManager 默认 paused + batch rollback）。MoA 预设**不迁移**（Hermes 与 Myrm 的 preset 语义不能完全兼容），仅在导入 readiness 中提示用户到智能体设置手动开启。2 个 `hermes_*` 模块聚合于此，`hermes/__init__.py` 为聚合门面统一 re-export | ✅ |
| `_loaders_openclaw.py` | 核心 | OpenClaw 复杂 loader（多 workspace、sessions、skills） | ✅ |
| `_loaders_pi.py` | 核心 | Pi loader（AGENTS.md、settings.json、auth.json、sessions/*.jsonl、skills/） | ✅ |
| `_loaders_claude.py` | 核心 | Claude Code 车道：CLAUDE.md/CLAUDE.local.md 规则、`projects/*/memory` 自动记忆（索引仅作兜底）、settings/MCP 配置、skills 与 transcripts | ✅ |
| `_loader_utils.py` | 辅助 | 跨 loader 共享工具函数（load_usage_sidecar 读取 Hermes .usage.json、serialize_transcript 转录本序列化、extract_env_key_names 列出 `.env` 里可导入的 key 名并标注来源为 env） | ✅ |
| `env_secrets.py` | SSOT | 竞品 `.env` 里哪些变量算 provider key（`IMPORTABLE_PROVIDERS` / `ENV_TO_PROVIDER_ID`，变量名取自 transport 的 `PROFILES.api_key_env` 加竞品别名）、哪些 provider 不能凭 key 单独建行（`MULTI_ENDPOINT_PROVIDERS`：区域或套餐不同端点不同）、key 名的来源标记（`KEY_FROM_ENV` 可导入 / `KEY_FROM_AUTH` 只能手动填）与 `.env` 读取（`read_env_keys`：可导入的 key，加没有对应 provider 的 key 变量名）；迁移预览、payload 的 key 名列表与导入三处共用，对「什么算 key」不会各说各话 | ✅ |
| `obsidian_vault_hints.py` | 辅助 | Obsidian vault 路径发现（Codex/Claude settings → 规范化目录路径，供 workspace bind + wiki import 交接） | ✅ |
| `instruction_writer.py` | 核心 | 写入 Agent.systemPrompt、personalSettings（以 `MIGRATION_CONFIG_DEVICE_ID` 记审计；回滚后清用户配置缓存）、`.myrm/rules` | ✅ |
| `memory_import_binding.py` | 辅助 | 全局 namespace MemoryManager 工厂 | ✅ |
| `instruction_rollback.py` | 辅助 | 与 memory import batch 绑定的指令车道回滚 | ✅ |
| `session_lane.py` | 核心 | 外部竞品（Claude Code, Hermes 等）转录本会话车道服务：dry-run 预览转换、confirm 批量落库 Chat / Message 表、挂载初始轻量上下文、严格保持静态前缀一致以最大化 Prompt Cache 命中 | ✅ |
| `skill_binding.py` | 辅助 | 技能审核通过后绑定 Agent profile | ✅ |
| `skill_bundle_writer.py` | 核心 | 技能审核通过后把竞品技能包写入本地技能主根：覆盖前备份 SKILL.md（`.bak-migration`），按 Hermes `.usage.json` 记录播种 `.stats.json` 账本；同名技能已有账本时一律保留（账本是在本机积累的运行证据：结果计数、历史、pinned），与批量导入替换技能时沿用旧账本的策略一致 | ✅ |
| `mcp_config_converter.py` | 核心 | 竞品 MCP 配置 → MCPMigrationItem → config dict / preview；无状态转换器；并发策略映射（`supports_parallel_*` ↔ `hostSerial`）；transport 别名收敛（`http` → `streamable_http`）；可选保活间隔映射（`keepalive*` → `keepaliveInterval`；仅 remote transport 生效，`stdio` 或低于 5 秒时标记 `keepaliveIntervalIgnored` 供前端解释） | ✅ |
| `workbuddy_skills_mapping.py` | 辅助 | WorkBuddy Top 20 核心技能映射映射表与解析器 | ✅ |
| `workspace_bind_candidates.py` | 辅助 | OpenClaw migration → project workspace bind 候选路径 + Obsidian/md fingerprint；dry-run/confirm 响应与 session metadata SSOT | ✅ |

### source/ 子包内部结构

```
source/
├── __init__.py               # 聚合门面，统一 re-export 9 个模块公共符号
├── source_discovery.py       # 数据类 + discover_external_sources 编排入口
├── source_manifest.py        # 迁移来源 SSOT（display name / import map / discover / deep-link）
├── source_probes.py          # 6 源 filesystem probe（hermes/claude/openclaw/codex/pi/plur）
├── source_payload_loader.py  # 公共 API：load_source_payload / build_coverage_items / extract_pending_skills
├── source_payload_loaders_impl.py # 基础 loaders（hermes/codex/chatgpt/gbrain）+ re-export 三个来源车道
├── source_payload_split.py   # payload 拆分为 instruction 与 memory 两路
├── source_migration_types.py # 四车道迁移 DTO
├── source_secrets_importer.py # opt-in 从竞品 .env 导入 API Key
└── source_model_migrator.py  # 竞品模型配置 → Myrm 模型设置
```

## 模块依赖

- `app.services.memory.imports.import_adapters` — 记忆车道 dry-run / confirm
- `app.services.memory.imports.import_sessions` — dry-run 会话 metadata（instruction plan）
- `app.services.memory.operations.crud.import_archive` — 竞品发现 payload 编排入口
- `app.api.skills.migrations` — 技能审核队列 API
- `app.services.config.service` — 凭证车道 opt-in 写入
