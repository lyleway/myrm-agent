# database 模块架构


---

## 架构概述

数据库模块。提供 SQLAlchemy 异步 ORM、数据库连接管理、模型定义和数据库迁移。

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `models/` | ✅ 核心 | SQLAlchemy ORM 模型包，按业务域拆分为子模块（chat/agent/memory/config/cron/channel/media/security/skill/notification/kanban/batch_directory），`chat.py` 的 `Chat` 含会话级 JSON：`ephemeral_subagents`、`session_loaded_skill_names`（已加载技能名 SSOT，供 harness rehydrate）；`memory.py` 包含 Shared Context 上下文/绑定/写入提案、记忆操作账本、导入 dry-run 审查会话模型、导入批次账本和导入条目账本，`agent.py` 包含 Agent 基础配置（含 `mcp_tool_selections` per-server 工具白名单 JSON 列）与 WebUI rollback 快照 (`AgentProfileSnapshot`)，`agent_history.py` 为乐观锁审计与 Prompt 浏览，`batch_directory.py` 为批量目录并行 Prompt 批次元数据模型，`__init__.py` 统一 re-export |
| `repositories/` | ✅ 核心 | 领域仓储层（Repository Pattern），封装 Agent/Chat 等聚合的读写与 ORM 映射 | ✅ |
| `operations/` | ✅ 辅助 | 数据库运维工具子包：备份工厂、容灾恢复、SQLite 忙/锁检测、FastAPI 异常处理器、遗留数据清理 |
| `connection.py` | ✅ 核心 | 数据库连接管理（异步会话工厂）；`get_db` 提供的会话生命周期与单次 HTTP 请求一致；`init_database` 仅在仍有待执行迁移（`has_pending_migrations`）时、在 `run_migrations` 前于工作线程执行 fail-closed pre-migration backup（没有待执行迁移的启动不复制整库），并在初始化后经由 `validate_schema_gate_async` 执行 Fail-Closed Schema Gate 门禁校验 |
| `factory.py` | ✅ 核心 | SQLite 数据库引擎和会话工厂创建。`PRAGMA foreign_keys=ON` + WAL + 异步连接池（`SQLITE_POOL_SIZE` 默认 5 / `max_overflow` 默认 10，dev stack 注入 8/8）+ `PRAGMA busy_timeout`（`get_sqlite_busy_timeout_ms()` / `SQLITE_BUSY_TIMEOUT_MS`，dev stack 注入 15s）+ mmap。事务策略（`register_sqlite_transaction_events`）：`begin` 事件发普通 `BEGIN`（deferred，WAL 快照读无锁），`before_cursor_execute` 检测 DML/DDL，**纯写事务首条语句升级为 `BEGIN IMMEDIATE`**（空事务 COMMIT 后重入，写锁等待由 SQLite busy handler 在 aiosqlite worker 线程完成，**不阻塞 asyncio 事件循环**），**读-改-写事务保持 deferred 快照**（防丢失更新；并发写冲突时由 busy handler 转 503 让客户端重试）。必然写入且需先读的工作单元（如用户消息落库）改用 `acquire_write_lock(session)`（`UnitOfWork(write=True)` 封装）在事务起始处先取写锁：并发写入方在 busy_timeout 内等待，不会在读与写之间提交而使本事务以 `SQLITE_BUSY_SNAPSHOT`（`database is locked`，不受 busy_timeout 保护）失败；引擎未启用本策略时为 no-op，事务已读过则抛 `RuntimeError`。引擎的连接类是 harness 的 `RollbackBeforeCloseConnection`（`connect_args["factory"]`，与 harness 短连接 / 长连接用的是同一个类），**关闭前先回滚**：任务在语句执行与 `RETURNING` 取行之间被取消时，SQLAlchemy 会关闭（丢弃）该连接，而 SQLite 的 `sqlite3_close_v2` 会把仍有未完成语句的连接留作 zombie，连同写事务的 WAL 写锁一直保留到那个游标被垃圾回收，其它写入方都得等满 busy_timeout 后以 `database is locked` 失败；先回滚就释放写锁（测试 `tests/database/test_factory_cancelled_statement.py`）。引擎以 `hide_parameters=not echo` 创建：失败语句的报错信息不列出绑定参数（聊天检索绑定的是键入文本，不能经 WARNING 日志带出），`DATABASE_ECHO` 开启时才回显语句及其参数。Sandbox 模式下 `settings.database.sqlite_path` 指向 CP 挂载卷 |
| `migrations/` | ✅ 核心 | 数据库迁移子包：接入 Harness 层的 `StatefulMigrationEngine` 执行版本化 SQL 迁移（精准计时 `duration_ms`、基线平滑升级 Baseline、慢查询捕获、结构化失败报告；状态持久化在 `_schema_migrations` 与 `_schema_indexes`），迁移与索引两条只追加的语句清单拆成按文件序号首尾相接的段文件，一次性数据修复语句冻结在常量文件里；`has_pending_migrations` 只读判断是否还缺版本，决定启动是否需要迁移前快照。见 [migrations/_ARCH.md](migrations/_ARCH.md) | ✅ |
| `column_types.py` | ✅ 核心 | 列类型 `UtcDateTime`（`TypeDecorator`，底层 `DateTime(timezone=True)`）：写入与读回都经 `as_utc` 换算成带 UTC 偏移的时间，SQLite 不存偏移且读回不带时区，换算收在列上，读写方不再各自补；cron 四表的 13 个时间列都用它，守门测试 `tests/database/test_cron_utc_column_types.py` | ✅ |
| `personality_style_merge.py` | ✅ 辅助 | 沟通风格并入 `system_prompt` 的冻结语句常量：16 个非默认风格的文本在此固定，语句文本是迁移账本的校验源，与会继续演进的预设表分开 | ✅ |
| `allowlist_store.py` | ✅ 核心 | DBAllowlistStore — allowlist database persistence (AllowlistStore Protocol). All methods accept `user_id` and optional `agent_id` param per protocol for hosted MCP scope isolation. Provides load/save/remove operations with UUID primary keys. 读回的 `expires_at` / `created_at` 按 UTC 取 epoch（SQLite 不存偏移），恰在到期瞬间的条目不授予，守门测试 `tests/unit/database/test_allowlist_store.py` |
| `dto/` | ✅ 核心 | 数据传输对象（DTO），按使用面拆 6 个模块（literals / message / chat / pagination / agent_config / agent）+ 出口：消息/聊天/agent 的请求响应模型、通用分页契约、存储值 Literal 与 `normalize_workspace_policy`；字段默认值一律写成 `Field(default=…)` 关键字形式。见 [dto/_ARCH.md](dto/_ARCH.md) | — |

---

## Sandbox 模式

- 所有部署模式统一使用 SQLite（存储在沙箱持久化卷 `/persistent/data/data.db`）。

---

## SQLite 观测

- 环境变量：`SQLITE_POOL_SIZE`、`SQLITE_BUSY_TIMEOUT_MS`（解析与上下限见 `factory.py`）、`DATABASE_ECHO`（语句日志，带绑定参数；关闭时报错信息也不列出参数）。
- HTTP：`app/main.py` 调用 `register_database_operational_handlers(app)`。SQLite 忙/锁 → **503**，`code=51005`；`Retry-After` 由 `sqlite_busy_retry_after_seconds()` 换算，与 `PRAGMA busy_timeout` 同源，秒数上限 60。
- 契约测试：`tests/database/test_db_operational_handlers.py`（ASGI 传输层集成验证）。
- 脚本均在仓库 `myrm-agent-server/` 下执行：`uv run python scripts/sqlite_pool_smoke.py`、`uv run python scripts/sqlite_write_contention_smoke.py`。输出为**本机单次运行**测量值，非 SLA，也不覆盖全部 API 路径。

## 🔍 SQLite 高级特性与调优
- **WAL 并发调优**: `factory.py`（`register_sqlite_transaction_events`）事务策略：deferred `BEGIN`（快照读无锁）+ 写语句升级 `BEGIN IMMEDIATE`（纯写事务首条语句；空事务 COMMIT 后重入，busy_timeout 保护）。读后写的单元是否起手取写锁，看它失败后有没有补救：以下三类起始即取写锁（经 `UnitOfWork(write=True)`；不经它的会话直接调用 `acquire_write_lock`）——回合内没有 HTTP 503 重试通道的单元（后台任务里的用户消息落库：读后写会直接失败并中止该回合；IM 会话的创建与改绑 `services/chat/chat_channel.py`：失败时触发它的消息被丢弃）、失败只记日志的路径（自动的如压缩耗尽后的撤销；HTTP 批准里的副产物如批准技能草稿后的绑定与退回待审 `api/skills/drafts.py`、进化提案 Fork 之后的智能体重绑定 `services/skills/evolution_review/disk_content.py`；改标题 `services/chat/chat_crud.py` 的 `update_chat_title`：网页端自动保存与 IM 标题生成都只记日志、不重试）、前一步不可逆的单元（已还原文件的回退；草稿已落地后的盖章 `services/skills/draft_notification.py`）；HTTP 一次性操作、用户命令与失败后可重做的副产物失败只意味着重做，一般仍走延迟快照（`services/chat/chat_turn.py` 的撤销与重试删除单元零成本，也取了锁）；另有读后写单元同样起手取锁，理由写在各自的注释或模块 `_ARCH.md` 里：`services/approvals/registry.py`（审批决议与超时清扫）、`services/budget/channel_budget.py`、`services/config/service.py`（`ConfigService.set`：版本检查读行后写行与审计，`/config/sync` 逐项调用它）、`services/external_agents/cli_session_store.py`、`adapters/skill_optimization/snapshot_repo.py`、`services/skills/evolution_review/persistence.py`、`services/chat/compact/persist.py`（压缩落库 `do_persist_to_db` 起手取写锁，手动压缩与 Pipeline 回调共用；`compact/service.py` 读完先提交结束读快照再调模型）。读后要经**其它 session（同一引擎）**提交写入、最后再用请求会话写入的工作单元（`mutation_batch_service.rollback_skill_mutation_batch`），既不能带着读快照写（其它 session 的提交使本会话末尾写以 `SQLITE_BUSY_SNAPSHOT` 失败），也不能用 `acquire_write_lock`（持锁会让其它 session 的写等满 busy_timeout，自己锁自己）：读完立即 `session.rollback()` 结束读事务，末尾写开新事务。
- **FTS5 虚拟表**: `migrations/` 子包中创建了基于 `External Content` 模式的 `messages_fts` 虚拟表（使用 SQLite 隐式整数 `rowid` 作为 `content_rowid`），并建立 `INSERT/UPDATE/DELETE` 触发器，实现底层零冗余自动同步。在会话永久删除与清空回收站路径中（`chat_repo/`），先显式按 `chat_id` 删除 `messages` 消息触发 FTS5 原生清理（永久删除只对回收站内的会话生效，非回收站会话的消息不会被删），防止外键级联绕过触发器产生孤儿索引。Conversation Recall 的 raw SQL 契约位于 `repositories/conversation_recall/sql.py`，提供 `conversation_recall_documents` 会话摘要索引与 `conversation_recall_segments` 消息段 FTS5 索引，支持 `trigram` 中文分词、scope/fork/exclusion 查询、精准 message_id 证据和不含文本的健康指标。
- **Baseline Migration**: 状态表里没有任何记录、而 `baseline_check_sql` 检测到库已存在时，`StatefulMigrationEngine` 自动标记所有迁移为已执行（baselined），支持旧数据库平滑升级。状态表与基线行分两次提交，进程在二者之间被杀后，下一次启动补完基线，而不是把语句从 V0 重放到一个它们没建过的库上；基线行幂等写入，两个进程同时决定基线也不冲突。
