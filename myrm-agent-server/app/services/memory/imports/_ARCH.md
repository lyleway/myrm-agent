# services/memory/imports 模块架构

## 架构概述

记忆导入 adapter 目录、服务端绑定导入审查会话、纯导入计划校验、关系型导入批次/条目事务账本、崩溃安全回滚 journal、导入后自动诊断、账本权威回滚预演与基于 exact mutation refs 的精准回滚、回滚后完整性探针、画像 revision 乐观并发保护、已下线的集成记忆同步所留存量数据的启动清除。

导入来源词汇表由 `app/schemas/memory/import_sources.py` 唯一声明（SSOT）；API 请求白名单、适配器分发、迁移来源清单与命令中心投影全部从该模块派生，新增来源只需声明一次。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `import_adapter_utils.py` | 辅助 | 导入适配器共享工具。集中 `build_result`、`unsupported_result`、`object_dict`、`text`、`rule_fields`（只带规则正文的来源补齐存储必需的 `trigger`/`action`，无条件的规则适用所有项目）和 warning code 常量 | ✅ |
| `import_adapters.py` | 核心 | 记忆导入 dry-run dispatcher。Wizard 来源（含 pi/plur/pasted_memory）与 Memory Center 手动导入共用同一分发；`_source` 标签优先于 Markdown 启发式 | ✅ |
| `import_agentmemory.py` | 辅助 | AgentMemory 导入解析器。处理 agentmemory export 格式解析 | ✅ |
| `import_chatgpt.py` | 辅助 | ChatGPT 竞品导入解析器。解析 ChatGPT conversations.json 的 tree-based mapping 结构到 episodic 记忆类型 | ✅ |
| `import_claude_code.py` | 辅助 | Claude Code JSONL 导入解析器。调用 claude_code_parser 消费 JSONL transcript | ✅ |
| `import_claude_code_parser.py` | 辅助 | Claude Code JSONL transcript 解析器。逐行解析 JSONL entry、id 去重（last-write-wins）、entry 分类（user/assistant/summary/system）、对话 turn 重建、summary→semantic / turn→episodic / error→procedural 映射 | ✅ |
| `import_codex.py` | 辅助 | Codex 竞品导入解析器。解析 Codex instructions、memories（MEMORY.md/memory_summary.md）和 settings 到原生记忆类型 | ✅ |
| `import_cursor.py` | 辅助 | Cursor 竞品导入解析器。解析 Cursor rules 和 settings 到原生记忆类型 | ✅ |
| `import_gbrain.py` | 辅助 | gbrain 竞品导入解析器。解析 gbrain export 的 Markdown+YAML frontmatter 页面，按 page type 映射到 profile/episodic/semantic 三桶 | ✅ |
| `import_gemini.py` | 辅助 | Gemini 竞品导入解析器。解析 Gemini `conversations`/`chats` 导出结构到 episodic 分桶；迁移向导来源清单不声明该来源（上传通道没有对应检测器），由 Memory Center 手动导入或 `auto` 探测命中时使用 | ✅ |
| `import_hermes.py` | 辅助 | Hermes 记忆车道解析器。MEMORY.md/USER.md → semantic/profile；SOUL/AGENTS 由 migration 指令车道处理 | ✅ |
| `import_ledger.py` | 核心 | 记忆导入批次/条目事务账本服务。维护 confirmed/rollback_in_progress/rolled_back/partial/rollback_failed 批次状态和 imported/skipped/rolled_back/conflict/missing/rollback_failed 条目状态，保存内容盲回滚事实、结构化 warning code、rollback health counter 和自动诊断摘要 | ✅ |
| `import_mem0.py` | 辅助 | Mem0 竞品导入解析器。将 Mem0 扁平 memory 列表映射为原生 semantic 桶 | ✅ |
| `import_myrm_archive.py` | 辅助 | Myrm Archive 导入解析器。处理 Myrm Memory Archive 的 memory section | ✅ |
| `import_native_json.py` | 辅助 | Native JSON 导入解析器。处理原生 JSON 格式导入映射 | ✅ |
| `import_openclaw.py` | 辅助 | OpenClaw 竞品导入解析器。解析 OpenClaw sessions 和 memory entries | ✅ |
| `import_pasted.py` | 辅助 | 粘贴导入确定性车道（无导出包来源的唯一通道）。解析 `[YYYY-MM-DD] - 内容` 行与分类标题到 procedural/profile/semantic 三桶，日期写入时间戳，超限显式拒绝，入库前清洗密钥；对外暴露 `refusal_result` 供模型车道复用 | ✅ |
| `import_pasted_model.py` | 辅助 | 粘贴导入模型车道：把 agent 模型抽取出的条目（`_model_items`）映射到 profile/procedural/semantic/episodic 四桶（profile 保留 key/value，模型留空的键由导入会话补成内容寻址键、留空的值取正文；procedural 取模型写的 trigger 作触发条件并以规则正文作 action），模型未配置、文本超预算或抽取失败时由调用方回落确定性解析并附 `pasted_model_extraction_failed` 警示 | ✅ |
| `import_plur.py` | 辅助 | PLUR 竞品导入解析器。按 Open Engram Standard v1 解析 `engrams.yaml`（statement/type/status/scope/domain），active 之外的状态按理由跳过，时间戳不臆造 | ✅ |
| `import_trae.py` | 辅助 | TRAE 竞品导入解析器。解析 TRAE project/user rules 与 settings，映射到 procedural 与 profile 记忆分桶（Memory Center 手动导入层） | ✅ |
| `import_windsurf.py` | 辅助 | Windsurf 竞品导入解析器。解析 Windsurf cascade memories 与 settings，映射到 semantic 与 profile 记忆分桶（Memory Center 手动导入层） | ✅ |
| `readiness.py` | 核心 | 导入后运行就绪合同聚合（provider/diagnostic/MCP/rules → ready/warning/critical + issue codes）；`build_readiness_issue` 填充 issue.settings_path；issue→settings_path SSOT 与 gap 文案；供确认车道、审查会话与 agent stream preflight 共用 | ✅ |
| `retired_integration_memory_purge.py` | 辅助 | 已下线的集成记忆同步所留存量数据的启动清除：删除向量集合 `integration_memory` 与记忆目录下的 `integration_graph.db`（含 `-wal` / `-shm` 旁文件）；幂等，由 `app/server/warmup.py` 在后台预热时调用，失败只记警告、不挡启动。wiki 原文 `raw/integrations/` 下镜像过来的页面和由它们编译出的概念页都不动：概念页可能并入了用户别的来源，批量删有丢数据的风险，所以由用户用 wiki 的「删除 raw 源文件」逐页删除；已保存的 wiki 来源同步配置里的旧字段 `mirror_integrations_to_wiki` 读时被忽略（`WikiSourceSyncConfig` 不设额外字段），下次保存时不再写出 | ✅ |
| `secret_scrubber.py` | 辅助 | 敏感凭据过滤管道。在外部会话建索前脱敏 API Key、Bearer Token、AWS 秘钥和私钥；粘贴导入同样先过该管道 | ✅ |
| `external_transcript_sync.py` | 核心 | 外部 Agent 转录增量同步服务。管理 Watermark 游标，驱动隐身会话存储与 ConversationRecall FTS5 建索 | ✅ |
| `import_rollback.py` | 核心 | 记忆导入回滚辅助。封装账本条目分类、profile revision 并发冲突检测、结构化 warning 生成、普通记忆 exact mutation refs 回滚和 profile 乐观回滚 | ✅ |
| `import_session_data.py` | 辅助 | 记忆导入会话数据转换。负责 payload 指纹、纯导入计划、normalized data JSON 转换、内容型 profile 条目补键、有界预览样本、导入 metadata 注入、transaction item 构建和 profile 导入前后 revision snapshot 采集 | ✅ |
| `import_session_models.py` | 辅助 | 记忆导入会话 DTO。定义 confirm、rollback preview 和含 exact ref drilldown / integrity status 的 rollback result 服务层返回对象 | ✅ |
| `import_sessions/` | 核心 | 记忆导入审查会话子包：`service.py`（组合与 db/ledger 状态）、`queries.py`（批次/会话查询、清理与指标）、`dry_run.py`（dry-run 创建与确认）、`rollback.py`（回滚预览/执行/恢复）、`readiness.py`（诊断与就绪复核）、`base.py`（异常、事实类型与共享状态）。详见 [import_sessions/_ARCH.md](import_sessions/_ARCH.md) | ✅ |
