# core/cron 模块架构


---

## 架构概述

定时任务系统的**业务层适配器**。核心调度引擎和工具位于框架层
`myrm_agent_harness.toolkits.cron`；本目录提供 SQLAlchemy 存储、Agent 执行器、Channel 推送与跨进程文件锁实现。

Agent 执行时不使用配置快照，而是从 `config_loader` 实时读取用户最新的
providers/search 配置。模型优先级：`智能体配置的 model` > `CronJob.model` > `用户默认模型`。
所有解析的模型均为用户在前端可见的配置，无隐式 fallback。

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `adapters/setup.py` | 核心 | 组装入口，创建 CronScheduler + entitlement-guarded CronManager + CronStore 单例 | — |
| `adapters/entitlement_guarded_manager.py` | 核心 | Sandbox slot gate + lifecycle guard + tools_allowed normalize（REST + agent SSOT） | — |
| `adapters/lifecycle_guard.py` | 核心 | 创建/更新时拦截 myrm 服务 restart/stop（含 pre_condition_script 与 shell 验收标准的 command） | — |
| `adapters/tools_policy.py` | 核心 | Cron job tools_allowed 校验、runtime 求交、受限 job 跳过 baseline 强制 | — |
| `adapters/sqlalchemy_store.py` | 核心 | CronStore SQLAlchemy 实现：Job/Run/MonitorState CRUD；`list_jobs`/`count_jobs` 支持 `chat_id`/`project_id`/`name_filter`（名称子串匹配，不区分大小写，`%` / `_` 按字面量处理；任务没有所有者概念，部署为单用户实例）；`include_system`（默认 True：调度、启动恢复与重名检查要看全部任务）为 False 时排除保留名（`__` 前缀），用转义后的前缀匹配而不是 `NOT LIKE '__%'`，因为 `_` 是单字符通配符，后者会把 `ab` 这样的名字一并藏掉，与 `InMemoryCronStore` 的行为一致性由 `tests/core/cron/adapters/test_cron_store_contract.py` 对两种实现跑同一组用例守住，`get_job` 路径对 legacy `monitor_config` 做 opportunistic 规范化回写，并提供可节流的批量清洗入口用于启动时历史数据治理（含结构化清洗统计与续清标记） | — |
| `adapters/sqlalchemy_inflight.py` | 核心 | `SqlAlchemyInflightMixin`：在飞运行标记（`cron_inflight` 表）的写入、清除与列出，混入 `SqlAlchemyCronStore`；标记属于运行、不挂在任务行上，进程死在运行中时留下，下次启动据此报告被打断的运行 | — |
| `adapters/sqlalchemy_mapping.py` | 核心 | ORM <-> Domain 双向映射：CronJobModel/CronRunModel/MonitorStateModel 与框架领域对象的转换 | — |
| `adapters/sqlalchemy_aggregation.py` | 核心 | Token 用量聚合查询（按天/按任务/按模型），CronStore 协议之外的业务扩展 | — |
| `adapters/agent_runner/` | 核心 | JobRunner：ConfigService + AgentFactory；可选 `workflow_template_id` 走 pinned DW（`create_dynamic_workflow_stream` unattended）；执行前 `validate_cron_template_at_execution`（trust/args/readonly）；Cron 绑模板同 SSOT；cron 渠道 `enable_cron_eager=False` 且剔除 `cron` builtin；[SILENT] + SituationReport | — |
| `adapters/situation_sections.py` | 核心 | SituationSection 具体实现（PendingReminders、SystemHealth、PatternDiscovery、DailyWorkSummary），及 builder 工厂函数 | ✅ |
| `adapters/channel_delivery.py` | 核心 | ResultDelivery 实现：IM 渠道经 `MessageBus.send_now` 同步投递（与队列发送同一套准备/路由/失败记账，失败抛给调度器），产出里的工作区交付物随消息作为附件；Webhook 委托给框架的 `WebhookDelivery` | — |
| `adapters/channel_deliverables.py` | 核心 | Cron 产出 → IM 交付物：扫描产出文本中的工作区相对路径（绑定 chat 的 workspace）→ 附件 + 超限/压缩提示 + 网页接力按钮（仅有附件时；纯文本路由降级为链接） | ✅ |
| `adapters/delivery_resolver.py` | 核心 | Cron 工具 webhook URL → `DeliveryConfig`（非空 → `webhook`；格式化在投递层）；`NON_OUTBOUND_CHANNELS`（chat / silent / none）：无需外发渠道的唯一定义 | — |
| `adapters/feishu_bot_webhook.py` | 核心 | Feishu/Lark bot v2 hook 专用 POST（`msg_type=text`） | — |
| `adapters/sqlalchemy_trigger_provider.py` | 核心 | TriggerProvider 实现：从数据库查询带 triggers 的活跃任务，执行 event regex / system_event / webhook 匹配 | ✅ |
| `adapters/memory_lock.py` | 核心 | ConcurrencyLock 实现：基于 OS 级文件锁的跨进程协作 | ✅ |
| `adapters/injection_scan.py` | 核心 | Cron prompt 注入扫描：复用 harness PROMPT_INJECTION_PATTERNS（12 种模式），逐行 regex 匹配 | ✅ |
| `adapters/acceptance_verification.py` | 核心 | Cron 直接执行路径的 acceptance_criteria 验证：复用 harness VerificationGatekeeper 对成功结果做结构化验收 | ✅ |
| `adapters/_ARCH.md` | 核心 | 适配器子目录文档 — [_ARCH.md](adapters/_ARCH.md) | — |
| `notifier.py` | 核心 | 调度器的通知回调：把引擎抛出的 `CronNotice`（运行结果、被崩溃打断的运行、自动暂停：到期、达到次数上限、失败导致的暂停）按种类定级别、标题与文案（`channel_t` 按用户语言渲染；系统任务的保留存储名换成用户认识的名称），发布 `CRON_UPDATED`（带原始任务名，只用来触发前端刷新）与 `SYSTEM_NOTIFICATION` | ✅ |
| `blueprints/` | 子包 | 自动化蓝图：`core/` 类型与注册/填充逻辑，`catalog/` 按主题存放 21 个内置蓝图；详见 [blueprints/_ARCH.md](blueprints/_ARCH.md) | — |
| `__init__.py` | 入口 | 包标记，不导出名称；`adapters/` 不经此入口 | — |

---

## Harness 依赖

调度引擎与 `CronStore` / `JobRunner` / `ResultDelivery` / `ConcurrencyLock` / `TriggerProvider` Protocol 由 PyPI `myrm-agent-harness` 提供；本目录仅含 Server 侧 SQLAlchemy 存储、Agent 执行器、渠道投递与跨进程锁适配器。

---

## 依赖关系

```
myrm_agent_harness.toolkits.cron (框架层，零业务依赖)
    ├── 内置实现：ShellJobRunner, NotificationRunner, InMemoryCronStore, WebhookDelivery
    ├── 5 个 Protocol：CronStore, JobRunner, ResultDelivery, DistributedLock, TriggerProvider
    ↑ Protocol 注入
app.core.cron.adapters.setup (组装入口)
    ├── SqlAlchemyCronStore   → sqlalchemy_mapping (ORM 映射)
    │                         → sqlalchemy_aggregation (用量统计)
    │                         → sqlalchemy_inflight (在飞运行标记)
    │                         → app.database.models (CronJobModel, CronRunModel, CronInflightModel)
    ├── AgentJobRunner        → app.core.channel_bridge.config_loader (实时配置加载)
    │                         → app.ai_agents (AgentFactory, GeneralAgent)
    ├── ChannelResultDelivery → app.core.channel_bridge (channel_gateway)
    │                         → channel_deliverables (工作区交付物 → 附件 + 网页接力按钮)
    │                         → WebhookDelivery (框架内置，webhook 投递委托)
    ├── delivery_resolver     → tool_setup.create_cron_tools(delivery_resolver=..., default_delivery=..., blueprint_catalog_provider=...)
    ├── feishu_bot_webhook    → channel_delivery 检测 hook URL 时 Feishu 文本格式投递
    ├── SqlAlchemyTriggerProvider → TriggerProvider (事件/Webhook/系统事件触发匹配)
    │                              → app.database.models (CronJobModel)
    └── CrossProcessCronLock   → ConcurrencyLock (OS File Lock)
```

---

## Agent 执行流程

```
CronJob { prompt, model?, schedule.stagger_ms? }
    ↓ scheduler._dispatch()  ← 这次运行的下一个槽位已由 _admit 订下
    ↓ stagger: sleep(random(0, stagger_ms))  ← 防 thundering-herd
    ↓ AgentJobRunner._run_once()
    ↓ _build_effective_prompt(job)  ← 周期任务追加 [SILENT] 指令
config_loader.load_user_configs()  ← 实时读取（30s TTL 缓存）
    ↓
resolve_model_config(providers, model_override=agent.model or job.model)
    ↓ _resolve_override: enabledModels 校验 + providerType 兼容匹配 + _to_route_model_id 重新生成模型名
    ↓ 如果 override 无效则 fallback 到用户 defaultModelConfig（前端可见）
ModelConfig + SearchServiceConfig
    ↓ AgentFactory.create_general_agent()
GeneralAgent.process_stream()
    ↓ _StreamAccumulator 收集 message/tasks_steps/sources
JobResult (text + metadata)
    ↓ scheduler._try_deliver()
    ↓ 检测 [SILENT] 标记 → skip delivery（仅成功结果）
    ↓ ChannelResultDelivery.deliver()
    ↓ IM 渠道: 扫描产出中的工作区交付物（附件 + 网页接力按钮）→ bus.send_now(msg) — 路由/降级后复用渠道自身重试策略
    ↓ Webhook: _retry(max=2, backoff=2s/4s) — 永久错误跳过重试
    ↓ 失败 → delivery_status=FAILED + delivery_error 记录到 CronRunRecord
```

---

## 失败告警机制

当定时任务连续失败达到阈值时，scheduler 自动通过 delivery 发送告警消息：

- **双层告警**：
  - **FailureDeliveryEditor**：失败时将结果投递到独立通道（`job.failure_delivery`）
  - **FailureAlertEditor**：连续失败达到阈值后发送告警（`job.failure_alert: FailureAlertConfig`）
- **FailureAlertConfig**：`enabled`, `after`（阈值，默认 3）, `cooldown_seconds`（冷却，默认 3600s）, `delivery`（可选独立投递通道）
- **全局默认**：`CronConfig.failure_alert` 提供全局默认告警配置
- **三级优先级链**：告警投递目的地解析为 `job.failure_delivery > CronConfig.failure_delivery > job.delivery`。
  `CronConfig.failure_delivery` 通过环境变量 `CRON_FAILURE_WEBHOOK_URL` 配置，作为全局安全网防止渠道宕机时告警静默丢失。
  `_maybe_send_failure_alert()` 使用 `dataclasses.replace()` 创建临时 job 副本以替换 delivery 字段
- **暂停时不受限**：这次收尾写入把任务暂停时（熔断、连续失败超过 `max_retries`、一次性任务终局失败），告警不受 `after` 阈值与冷却限制，立即发出；暂停后任务不再运行，用户只能由这条消息得知（`engine/failure_alerts.py`）
- **重置**：任务成功执行后清除 `last_failure_alert_at`
- **前端**：CronRunHistory 提供 FailureDeliveryEditor + FailureAlertEditor，CronJobCard 显示 alert 标签

---

## 执行记录 Telemetry

每次执行记录包含丰富的遥测数据：

- **model**: 实际使用的模型名称（`provider/model`）
- **usage**: input/output/total token 统计（来自 `_StreamAccumulator` 捕获的 `message_end` 事件）
- **delivery_status**: 结果推送状态（delivered/failed/skipped）
- **delivery_error**: 推送失败时的错误信息

数据流：`AgentJobRunner._consume_stream()` → 捕获 `message_end` 事件中的 usage →
`_StreamAccumulator.to_result()` 写入 metadata → `scheduler._run_and_record()` 提取
telemetry 和 delivery 状态 → 写入 `CronRunRecord`

API 支持：分页（offset/limit）、状态过滤（ok/error）、全局查询（无 job_id）

---

## 运行时策略

### 启动恢复与优雅停止（Startup Recovery & Graceful Stop）

周期任务的下一个槽位在其运行开始之前就已订下（`scheduler._admit` 用一次条件写订槽，再启动运行），所以进程崩溃不会留下没有下一时刻的启用任务。每次运行在做任何事之前先写一行在飞标记（`cron_inflight` 表，见 `adapters/sqlalchemy_inflight.py`），任务的最后一次运行结束时清除；进程死在运行中时标记留在表里，下一次启动据此得知那次运行。标记属于运行而不属于任务行（没有外键，任务被删后运行仍在继续）。服务重启后 `StartupRecovery.run()` 依次执行三步：

0. **报告被打断的运行**（`report_interrupted(counted=True)`）：对每个遗留标记，先删标记，再给任务写一条 ERROR 运行记录（`trigger_source=recovery`，错误为 `Interrupted: the server stopped before this run finished`，起点取标记时间、时长为 0，因为崩溃不留下结束时间）并计一次失败（`consecutive_failures + 1`，超过 `max_retries` 则暂停任务（`paused_reason=RUN_FAILURES`）并清空下一时刻）；任务已被删除的标记直接丢弃。被打断的一次性任务仍然到点，在 grace 窗口内由第 2 步重新投递，所以每次运行都让进程崩溃的一次性任务在第三次尝试后被暂停；周期任务已订下下一个槽位，不会被重启重跑。崩溃留下的中断记录在记录与失败数存好之后，还会以 `RUN_INTERRUPTED` 通知交给 `on_notice`（不带文字，错误原文只留在运行记录里；`StartupRecovery` 的 `on_interrupted(job, paused)`，调度器接 `JobExecutor.notify_interrupted`；投递渠道为 `none` 的任务不发这条 `RUN_INTERRUPTED`；这次失败正是使任务暂停的原因时（崩溃前已被用户暂停的不算），紧接着再发一条 `JOB_PAUSED_BY_FAILURE`，与投递渠道无关；回调失败只丢通知、不影响报告）
1. **Phase 1 — Missed-Slot 精确回放**：对 CRON 类型任务，用 `compute_prev_run()` 计算上一个
   应执行槽位，若 `prev_slot` 晚于 `max(last_run_at, updated_at)` 说明确实漏执行，立即回放。
   跳过处于 error backoff 窗口内的任务（`is_in_error_backoff()`），不回放从未运行过的新任务
2. **Phase 2 — Grace 窗口内到期任务**：对 `next_run_at <= now` 且在 `misfire_grace_seconds`
   窗口内的任务正常执行；超过 grace 的订下下一个槽位并记为 SKIPPED（一次性任务记为完成），不执行

后两步都把任务交给调度器的准入 `_admit`。纯函数 `is_in_error_backoff()`、`compute_prev_run()` 均在 helpers/parser 中，
无 I/O 依赖，易于单元测试。

**优雅停止**：`CronScheduler.stop()` 先给仍在飞的运行写记录（`report_interrupted(counted=False)`：`trigger_source=shutdown`，错误为 `Interrupted: the application was stopping before this run finished`，不计失败、不发通知），再取消全部运行任务并最多等 0.5 秒（桌面端壳在约 2 秒后强杀慢退出，记录在取消之前写下，强杀也不会丢），最后释放调度器锁；停止删掉了标记，下次启动不会重复报告。分布式锁不能在持有者存活期间转交给另一个进程：启动时每个标记都被当作已死进程的遗迹。

**边界**：订下槽位与写入标记之间进程死亡，这一个槽位的运行丢失且没有记录（下一个槽位已订，一次性任务不预订，不受影响）；运行已经收尾、只差清除标记时进程死亡，下次启动无法与未收尾的运行区分，会按被打断报告并计一次失败；同一任务在上一次运行清除标记的同一瞬间启动新运行，新运行的标记可能被一并清掉，这次运行若恰好被打断则没有记录；被打断的 cron 任务不会重跑被打断的那个槽位（运行前订下一槽位的写入已让 `updated_at` 越过它，`advance_next_run` 订槽时显式盖戳），而上报不改 `updated_at`，补回放起点（`max(last_run_at, updated_at)`）不动，停机期间错过的槽位照常补回放一次。

### Timeout

每个 CronJob 可配置 `timeout_seconds`（默认 300s / 5 分钟），
harness `JobExecutor` 用 `asyncio.wait_for` 包装 `runner.run(job)`，超时后记录为失败（`retry_safe=False`，见下）；它包住整个 `runner.run`（含进程内重试），且与 agent runner 自己的超时同值而更早开始，因此到点时总是它先触发；executor 生成的超时结果不带运行进度信息。

### 失败重试

两层，各管一段：

- **进程内重试**（`AgentJobRunner._run_with_retries`）：agent 任务一次触发失败后，最多再跑 `max_retries` 次，间隔 `min(retry_backoff_ms × 2^attempt, 30s)` 加抖动；带 `retry_at` 的推迟与熔断不重试。
- **按计划重试**（harness `JobExecutor._update_after_run`）：整次触发失败后，下次执行时间按失败次数取退避档 `BACKOFF_SCHEDULE_MS`（30s → 1m → 5m → 15m → 60m）；连续失败超过 `max_retries` 次自动暂停。一次性任务只对瞬时错误（限流、过载、网络、超时、5xx）重试；熔断是循环保护的裁决，它的消息引用被拦下的工具与参数、可能带瞬时关键词，所以不按关键词判瞬时、不重试。

`JobResult.retry_safe=False` 的运行两层都不重试，三类原因：已经发起过会改变状态的工具调用（步骤记录里有对 `is_mutating_tool` 判为有副作用的工具，未登记的工具按有副作用计；动态工作流任务以任一步骤开始为准）、用尽了整段时间预算、失败的原因重跑也不会消失。后者由 `adapters/failure_recoverability.is_transient_failure` 判定：agent 流的 `MyrmLLMError` 取它记录的 `error_code`，其余异常现场分类，按 `FailoverReason.recoverability` 只有 TRANSIENT 可重跑（未知原因按 TRANSIENT）；缺少必需设置（`ConfigIncompleteError`）同样不重跑。任务本身被门禁拒绝（没有 prompt、提示词注入扫描、工作流模板执行校验，以及一次性任务的预算用尽）恒不重跑。进程内不再重跑；recurring 任务把下次执行定到下一个常规时间点而不是退避时间，一次性任务直接暂停；失败照常计数，第 `max_retries + 1` 次连续失败时暂停。失败告警不等 `after` 次连续失败，立即发出（冷却仍生效），正文只写任务名、连续失败次数、最后一次错误，以及「不会提前重跑」和下次常规执行时间。没有发起过这类工具调用、失败原因又是瞬时的运行（例如模型服务商限流、过载、网络错误，或只做了搜索、读文件之后的失败）仍按上面两层重试。

预算阻断（本地是日预算的 `block` 策略，托管版是平台额度用尽）对 recurring 任务不是失败而是跳过：`AgentJobRunner._run_once` 返回跳过结果并写一条 WARNING，跳过原因本地为 `budget_blocked`、托管版为 `credit_exhausted`（`_budget_skip_reason` 按 `get_deployment_capabilities().uses_platform_budget` 选），executor 记为 SKIPPED、不计失败、任务保持 ACTIVE，进程内不重跑，下一个常规时间点再检查预算；预算恢复（本地日预算按天重置或上调上限，托管版充值）后自动恢复，不需要手动恢复任务。一次性任务没有下一个时间点（跳过会把它记成已完成），遇到该门禁仍记为失败。

### 并发控制

调度器用一个 Semaphore 限制同时执行的任务数：`CronConfig.max_concurrent`，默认 3（server 不覆盖）。超出上限的任务在槽位前排队，拿到槽位后才按存储中的最新定义启动，排队期间被暂停或删除的任务不再运行。

### Misfire Grace

`misfire_grace_seconds`（默认 300s）控制错过的执行窗口：
- 超过 grace 期的任务不会立即执行，而是重新调度到下一个周期
- 一次性任务超过 grace 期直接标记为 COMPLETED

### Stagger 随机延迟

防止大量任务在同一时刻触发（thundering-herd），采用如下设计：

- **`Schedule.stagger_ms`**：可选字段，表示随机延迟窗口（毫秒）
- **智能默认**：`stagger_ms=None` 时，自动检测整点 cron 表达式（如 `0 * * * *`），
  设置 5 分钟默认延迟窗口（`_DEFAULT_TOP_OF_HOUR_STAGGER_MS`）
- **精确执行**：`stagger_ms=0` 表示无延迟，严格按时触发
- **执行时**：`_dispatch()` 在获取 semaphore 之前 sleep `random(0, stagger_ms)` 毫秒
- **API 透传**：前端可通过 `ScheduleCreate.stagger_ms` 配置

### [SILENT] 静默机制

减少周期性任务"无事可报"时的干扰推送，采用如下设计：

- **零数据库改动**：不增加任何字段
- **Agent 端**：`agent_runner._build_effective_prompt()` 为周期性任务（cron/interval）
  自动追加 `[SILENT]` 指令，告诉 Agent "无异常时回复 `[SILENT]`"
- **Scheduler 端**：`_try_deliver()` 检测到输出以 `[SILENT]` 开头时，
  跳过推送（`delivery_status=skipped, delivery_error=silent_response`）
- **一次性任务不受影响**：`ScheduleKind.ONCE` 不注入 SILENT 指令

### Heartbeat No-Content Skip

在 [SILENT] 机制之前拦截——如果 SituationReport 所有 section 均无内容，
直接跳过 LLM 调用，从源头节省 token 和延迟。

- **触发条件**：仅 heartbeat 任务（`job.name == HEARTBEAT_JOB_NAME`），
  且 `SituationReportBuilder.build()` 所有 section 返回 `None`
- **关键改动**：
  - `SystemHealthSection.build()` 在无异常时返回 `None`（不再无条件返回统计字符串）
  - `AgentJobRunner._inject_situation_report()` 返回 `(prompt, has_content)` 元组
  - `AgentJobRunner._run_once()` 当 `has_content=False` 时返回 `JobResult(skipped=True, skip_reason="no-content")`
- **记录机制**：`executor.run_and_record()` 检测到 `result.skipped=True` 后调用
  `_record_skipped_by_runner()`，统一走 `_record_skipped()` 内部方法，
  记录 `RunStatus.SKIPPED` + `DeliveryStatus.SKIPPED`，前端显示琥珀色标签
- **与 [SILENT] 的关系**：互补，非替代。No-Content Skip 拦截在 LLM 调用之前（节省 token），
  [SILENT] 拦截在 LLM 响应之后（节省推送）。有内容时仍依赖 [SILENT] 处理"无异常"响应

### Heartbeat Follow-up Delivery Ack

Heartbeat 注入的 proactive follow-up 采用两阶段投递确认（注入 ≠ SENT）：

- **注入**：`PendingCommitmentsSection.build()` 注册 attempt ID 到 `delivery_tracker` ContextVar
- **确认**：`agent_runner._finalize_heartbeat_follow_up_delivery()` 在 heartbeat Agent 运行结束后：
  - 非空且非 `[SILENT]` 输出 → `confirm_follow_up_delivery(delivered=True)` → 标记 SENT
  - `[SILENT]` 或空输出 → `confirm_follow_up_delivery(delivered=False)` → snooze 6h
  - skip/fail → `reset_follow_up_delivery()`，保持 pending 下轮重试
- **snooze 而非丢弃**：静默心跳不会把 commitment 标记为 dismissed，而是 snooze

### Output Hash 去重

过滤连续相同输出的重复推送，与 [SILENT] 互补（[SILENT] 处理"无事可报"，去重处理"重复内容"）：

- **可选开关**：`CronJob.deduplicate: bool = False`，用户在创建/编辑任务时选择开启
- **判断逻辑**：`executor._try_deliver()` 在 [SILENT] 检查之后、实际推送之前，
  计算输出的 SHA-256 hash（前 32 字符），与 `job.last_output_hash` 对比
- **跳过条件**：hash 相同 → `delivery_status=skipped, delivery_error=duplicate_output`
- **状态更新**：hash 不同时更新 `job.last_output_hash`，通过 `save_job` 持久化
- **关闭时清除**：通过 patch 关闭 deduplicate 时自动清除 `last_output_hash`

### Cron 通知（实时 Toast）

引擎只陈述事实：每次运行结果、每次被崩溃打断的运行与每次自动暂停都以 `CronNotice` 交给调度器的 `on_notice` 回调（`adapters/setup.py` 接 `notifier.publish_cron_notice`），级别与措辞由本层决定。

- **后端**：`notifier.py` 发布 `CRON_UPDATED`（刷新定时任务视图）与 `SYSTEM_NOTIFICATION`（用户读到的提示），经 SSE 到 WebUI，同一事件也进 Web Push、IM 卡片与语音播报；两条事件都用事件总线默认的回放，服务启动时（崩溃恢复）发出、早于任何客户端连接的通知，之后连上的客户端仍会收到（`tests/core/cron/test_cron_notifier.py`）
- **种类与级别**：`RUN_SUCCEEDED` → `success`，`RUN_FAILED` → `error`，`RUN_INTERRUPTED`（被崩溃打断的运行，引擎不带文字，说明由本层的 `cron_notice_interrupted_message` 给出）/ `JOB_EXPIRED` / `JOB_MAX_FIRES_REACHED` / `JOB_PAUSED_BY_FAILURE`（调度器已自动暂停该任务）→ `warning`；级别写入 `meta_data.level`，前端 toast 按级别展示
- **失败暂停**：`JOB_PAUSED_BY_FAILURE` 由运行收尾（`run_closer._update_after_run`）在唯一出口发出，只在这次写入把任务从非暂停改为暂停时发一次，覆盖熔断、连续失败超过 `max_retries`、一次性任务终局失败、算不出下一个槽位（首次出错即暂停：槽位只取决于任务自己的调度字段，重试结果相同；原因 `Schedule error: …` 写进任务的 `last_error`）这几条暂停路径，它们都经 `engine/helpers.pause_job` 暂停，并把原因记进 `CronJob.paused_reason`（`PauseReason`：熔断 `CIRCUIT_BREAK`，连续失败与一次性任务的其他终局失败 `RUN_FAILURES`，算不出槽位 `SCHEDULE_ERROR`），REST 的任务响应与心跳状态带出它，界面据此说明为什么停了；用户暂停、到期、次数上限的暂停没有原因，恢复或用户改状态时清除；被跳过的运行（`skipped_runs.py`）算不出槽位时同样暂停并通知；崩溃恢复里因崩溃失败而触发的暂停（崩溃循环保护，`recovery.py`，原因 `RUN_FAILURES`）由 `notify_interrupted` 在那条 `RUN_INTERRUPTED` 之后补发。用户在运行途中或崩溃之前自己暂停的任务不通知。它排在这次运行的 `RUN_FAILED` 之后；熔断的定时运行不发 `RUN_FAILED`，由这条暂停通知单独告知（手动试跑不暂停任务，仍发 `RUN_FAILED`）；它与投递渠道无关，投递渠道为 `none` 的任务也会收到；文案不分原因（`cron_notice_failure_message`），只引导用户到执行记录里查看原因后再恢复
- **语言**：标题与暂停说明由 `channel_t` 按用户语言渲染（`cron_notice_*` 键，覆盖 en / zh-CN）；运行结果的正文是 `[显示名] ` 加执行输出（失败时是错误）的前 100 个字符：引擎的 `CronNotice.text` 只带这段片段，显示名与方括号由本层拼接；心跳的保留存储名 `__heartbeat__` 显示为 `cron_system_job_heartbeat`（en `Agent Auto-Check` / zh-CN `Agent 自动巡检`），其余任务原样
- **过滤**：`delivery_status=skipped`（SILENT 响应）不发通知
- **语音**：运行结果沿用 `voice_background_task_done` 类型；任务绑定了聊天时，双工语音在该聊天里播报

### Webhook 投递

支持将任务执行结果通过 HTTP POST 发送到外部系统：

- **通道配置**：`DeliveryConfig(channel="webhook", target="https://...")`
- **Payload**：JSON 格式，包含 `event`, `job_id`, `job_name`, `status`, `output`, `model`, `usage`, `executed_at`, `duration_ms`
- **安全**：`X-Webhook-Signature: sha256=<hmac>` 使用 auto-generated `DeliveryConfig.secret`（64 字符 hex）签名 body
- **超时**：10s 连接 / 30s 读取
- **重试**：指数退避 2 次（2s → 4s），4xx 错误视为永久性错误跳过重试
- **集成**：与 SILENT/failureAlert/deliveryStatus 机制无缝协作
- **前端**：CronJobCard 显示 webhook 标签，CronRunHistory 页面提供 delivery 编辑器 + WebhookGuide 签名验证指南（Secret 复制 + 多语言代码示例）

### 工具层安全栏杆

`cron_manage_tool` 工具内置三道安全机制，防止 Agent 误创建高频/周期任务或无限循环：

1. **`recurring_confirmed`**：创建周期性调度（cron_expr / every_minutes / 蓝图）时必须显式设置
   `recurring_confirmed=true`，否则返回错误；不带蓝图的一次性提醒，错误信息建议改用 `at` 调度。
   LLM 在工具调用时需要主动"确认"这是周期性意图。
2. **最小间隔限制**：`every_minutes` 不得低于 `_MIN_INTERVAL_MINUTES`（5 分钟），
   防止创建过于频繁的轮询任务导致 token 浪费。
3. **Cron Self-Scheduling Guard**：用 `ContextVar` 标记当前协程
   处于 cron 执行上下文中。`cron_manage_tool` 的 `add/update` 动作检测到此标记时直接拒绝，
   防止定时任务在执行过程中创建新的定时任务（避免无限任务链）。
   `agent_runner._run_once()` 在执行前 `enter_cron_execution_context()`，
   在 `finally` 中 `exit_cron_execution_context()` 确保 context 一定被还原。

### Cooldown（执行冷却）

防止高频触发场景下任务过于密集：

- **数据模型**：`CronJob.cooldown_seconds: int = 0`（0 表示无冷却）
- **调度层**：executor 在执行前检查 `last_run_at + cooldown_seconds > now`，不满足则跳过
- **API 层**：`CronJobCreate/Update` 支持 `cooldown_seconds`（0–86400）
- **前端**：CronRunHistory 提供 CooldownEditor

### Max Fires（最大执行次数）

限制任务总执行次数，适用于有限次数的自动化场景：

- **数据模型**：`CronJob.max_fires: int | None = None`（None 表示不限制），`CronJob.fire_count: int = 0`
- **调度层**：scheduler 在运行开始时递增 `fire_count`，下一次触发前 `pre_execution_check` 发现 `fire_count >= max_fires` 即把任务置为 PAUSED 并通知用户（`JOB_MAX_FIRES_REACHED`）；跳过（前置条件不满足、预算阻断、内存紧张、心跳无内容）与推迟（`retry_at`）的运行没有真正执行，由 `skipped_runs.py` 退回这一次计数，所以上限统计的是真正执行过的次数；失败的运行已经执行过，仍然计数
- **API 层**：`CronJobCreate/Update` 支持 `max_fires`（≥1），`CronJobResponse` 返回 `fire_count`
- **前端**：CronJobCard 显示 `fire_count / max_fires` 标签，CronRunHistory 提供 MaxFiresEditor

### Expires At（过期时间）

任务自动过期停用：

- **数据模型**：`CronJob.expires_at: datetime | None = None`
- **调度层**：运行前检查（`pre_execution_check`）发现 `expires_at <= now`，把任务置为 PAUSED 并通知用户（`JOB_EXPIRED`）
- **API 层**：`CronJobCreate/Update` 支持 `expires_at`（ISO 格式）；管理器在创建与更新时拒绝已经过去的时间（REST 返回 400，文案带按当前时间算出的未来示例），也拒绝不晚于首次运行的时间（创建，以及设置新调度的更新，否则任务不运行就过期；文案点名首次运行时间并给出其后一天的示例）；清除过期时间、保持存量值不变的更新、只改过期时间的更新（按现在判断，它是已在运行任务的停止日期）不受影响
- **前端**：CronJobCard 显示过期时间图标，CronRunHistory 提供 ExpiresAtEditor（保存前拒绝已过去的时间）

### Session Target（会话模式）

控制每次执行使用独立会话还是主对话会话：

- **数据模型**：`CronJob.session_target: SessionTarget = 'isolated'`
- **`isolated`**：每次执行创建独立会话（默认，推荐用于定时任务）
- **`daily`**：同日多次执行共享上下文（通过 CronRunRecord 历史注入），跨日自动新建。适用于需要识别趋势变化的监控任务
- **`main`**：在用户主对话会话中执行（适用于需要上下文连续性的场景）
- **API 层**：`CronJobCreate/Update` 支持 `session_target`
- **前端**：SessionTargetEditor 提供三种模式选择（isolated/daily/main）

### Run Retention（记录保留）

控制执行记录保留天数：

- **数据模型**：`CronJob.run_retention_days: int = 30`
- **清理逻辑**：scheduler 低频清理任务根据此字段清理过期记录
- **API 层**：`CronJobCreate/Update` 支持 `run_retention_days`（1–365）
- **前端**：CronRunHistory 提供 RunRetentionEditor（快捷按钮 7/30/90 天 + 自定义输入）

### Active Hours（活跃时段限制）

允许每个 CronJob 配置「活跃时段」：

- **数据模型**：`ActiveHours(start, end, tz)` — start/end 为 `HH:MM` 格式，tz 为 IANA 时区名
- **调度层**：`scheduler._dispatch()` 在执行前调用 `is_within_active_hours()`，
  不在活跃时段则跳过本次执行：定时到点的槽位记一条 SKIPPED 运行记录并订下下一个槽位（`next_eligible_run` 只选落在时段内的时刻），不视为失败；一次性任务不受活跃时段限制
- **跨午夜**：支持 `start > end` 的跨午夜场景（如 22:00–06:00）
- **不可达的时段**：创建、编辑与恢复任务时，若周期日程的运行永远落不进时段（扫描到的下一个槽位在时段外且至少一天之后），管理器拒绝并说明原因（`CronValidationMixin._book_slot`）；一次性任务不受限，每隔几秒触发的日程不会被误拒
- **工具层**：`cron_manage_tool` 工具接受 `active_start`, `active_end`, `active_tz` 参数
- **API 层**：`CronJobCreate/Update` 支持 `active_hours` JSON 字段
- **前端**：CronJobCard 显示紫色 SunMoon 图标 + 时段标签，CronRunHistory 提供 ActiveHoursEditor 编辑器

### Trigger 系统（事件驱动执行）

支持三种非 Cron 触发方式，使任务从"被动等待"变为"主动巡逻"：

- **Event Trigger**：入站消息通过 regex 模式匹配触发任务，支持按 channel 过滤
- **System Event Trigger**：结构化系统事件（source + event_type + filters 精确匹配）
- **Webhook Trigger**：HTTP 请求命中 webhook 端点，path + 请求头 `x-webhook-secret` 携带的共享密钥校验（常量时间比较）

架构分层：
- **框架层**（harness）：`TriggerConfig` 容器 + `TriggerProvider` 协议 + `dispatch_*` 调度方法 + 安全工具
- **业务层**（server）：`SqlAlchemyTriggerProvider` 实现 + ORM 映射 + 入站 API（JSON body 传参） + **`inbound_event_dispatch`（SSOT：`AgentRouter._dispatch_inbound_message`（`routing/pipeline/inbound.py`，经其 `_fire_event_triggers` 步骤）在 approval/reaction/slash 过滤后、且仅对访问策略放行的发送者调用（`routing/sender_admission.py`，失败即拒绝），派发前先过风控闸门，命中的消息不拉起作业；`channel_ingress` 仅入队）**
- **前端**：`TriggerEditor` 组件（webhook 完整 URL + curl 示例 + secret 展示/复制 + event regex 实时验证 + system event 配置）

Context 传递设计：触发器匹配时生成 `context` 字符串注入到 `runner.run(job, context=context)`，
AgentJobRunner 将 context 追加到 prompt 末尾，让 Agent 知道触发来源和数据。
使用 keyword-only 参数（`*, context: str = ""`）而非修改 CronJob，避免数据污染。

安全机制：
- Webhook secret 自动生成（32 字节 hex），请求头里的密钥原文经 `hmac.compare_digest` 常量时间比较（共享密钥，不是对请求体做 HMAC 签名）；没有密钥的触发器一律不触发
- Event regex ReDoS 防护（`max_pattern_bytes=65536`）
- SSRF 防护（DNS 解析检测私有 IP）

---

## 性能优化

### N+1 查询优化

**问题识别**：`list_jobs` API 在为每个 job 生成 response 时，调用 `get_monitor_state()` 获取重置信息，导致 N+1 查询问题。

**解决方案**：
- **协议扩展**：`CronStore` 添加 `batch_get_monitor_states(job_ids) -> dict[str, MonitorState]` 方法
- **实现层**：`SqlAlchemyCronStore` 使用 `WHERE job_id IN (...)` 单次批量查询
- **API 层**：`list_jobs` 通过 `CronManager.batch_get_monitor_states()` 批量获取所有状态，同步生成 response

**效果**：`list_jobs` 的状态查询从每个任务一次降为整页一次（`sqlalchemy_store.py` 的 `MonitorStateModel.job_id.in_(job_ids)`），数据库往返次数与任务数无关（O(1)）；批量接口的契约由 `tests/core/cron/adapters/test_cron_store_contract.py` 覆盖。

### 代码组织优化

**辅助方法**：
- **`_reset_baseline_on_change(job_id, reset_reason)`**：独立的 baseline 重置辅助方法
- **职责**：清空 baseline data，记录重置时间和原因，持久化状态
- **触发条件**：`command`、`prompt` 或 `monitor_type` 变更时自动触发
- **容错性**：reset 失败时只记录 warning 日志，不阻塞 job 更新（监控是附加功能，不影响核心 CRUD）

**手动重置**：
- **`reset_monitor_baseline()`**：记录 `last_reset_at` 和 `last_reset_reason='manual'`
- 统一自动/手动重置的追踪机制，提供完整的操作审计

**类型安全**：
- **`MonitorType`** = `Literal["set", "hash"]`
- **`ResetReason`** = `Literal["manual", "command_change", "prompt_change", "monitor_type_change", "ttl_expired"]`
- 编译期捕获拼写错误，IDE 自动补全
