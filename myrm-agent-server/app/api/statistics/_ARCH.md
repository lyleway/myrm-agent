# api/statistics/

## 架构概述

会话分析、上下文健康与 rate limit 统计 HTTP 层。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | Statistics package entrypoint. | ✅ |
| `agent_usage.py` | 模块 | Per-Agent usage analytics — per-agent token/cost breakdown with sparkline trends. | ✅ |
| `context_health/`（子包） | 模块 | Statistics context-health 域：`context_health.py`（门面）、`builder/`（compaction/pruning aggregate，按阶段拆 5 个模块）、`context_health_cache.py`（cache-health 层）、`context_health_restore.py`（restore-health 归一化层）。`context_health/__init__.py` 为聚合门面。 | ✅ |
| `daily_journal.py` | 模块 | Daily journal API. The day is the viewer's calendar day in the zone the `timezone` query or `X-Timezone` header names (UTC without one); every time it returns (`started_at`, `created_at`, `resolved_at`, the timeline's `time`) is ISO text with an explicit UTC offset, because SQLite reads the stored UTC back without one and the browser would take that text for its own clock. | ✅ |
| `daily_wrap.py` | 模块 | Daily Wrap API — AI-generated daily activity summary with SQLite caching. The day is the viewer's calendar day in the zone the `timezone` query or `X-Timezone` header names (UTC without one), the day the journal reads. The instant a summary was written (`generated_at`) is ISO text with an explicit UTC offset on the answer that wrote it and on every kept one, because SQLite reads the stored UTC back without one. Generation is bounded by `_WRAP_LLM_TIMEOUT_S` (60 s); a stalled lite model surfaces as a 408 `timeout_error`, because a bare `TimeoutError` would be reported by `internal_error()` as a database timeout. | ✅ |
| `assessment_import.py` | 模块 | 评估导入漏斗观测 API：写入 `import_attempted/import_succeeded/import_failed/dropped_report` 事件（维度含 `surface`、`trigger`、`failure_reason`）；聚合导入成功率/失败率、recent-candidate 入口占比、失败原因分布，含 90 天 retention 清理。 | ✅ |
| `assessment_import_value.py` | 模块 | 评估导入后价值锚点 API：`value-summary` 端点，优先按 `import_id`，兼容回退 `project_id + artifact_version_id` 关联导入台账与任务/里程碑状态，输出导入后任务完成率、里程碑完成率、激活率。 | ✅ |
| `expert_summon.py` | 模块 | 专家召唤漏斗观测 API：写入 `surface_viewed/search_used/summon_attempted/summon_succeeded/summon_failed/route_applied/route_apply_failed/first_message_sent/dropped_report` 事件；聚合召唤成功率、路由应用率、首条发送转化率、use_case 触发率、搜索辅助率、失败原因分布，并做 90 天 retention 清理。 | ✅ |
| `growth_dashboard.py` | 模块 | Growth Dashboard API — single endpoint assembling memory, activity, cost/savings and weekly summaries with the skill panels provided by `skill_growth/`; each DB-backed fetcher opens its own session (an `AsyncSession` is not safe for concurrent use) and the weekly cron count is an aggregate over executed (`ok`/`error`) runs. | ✅ |
| `learning_timeline.py` | 模块 | Unified Learning Timeline API — chronologically aggregates memory records and skill evolution events with stable `<timestamp>|<id>` cursor pagination and inline governance that delegates to the memory-center mutation service (soft delete, lock semantics) and the curator lifecycle (skill archive, pinned guard). | ✅ |
| `learning_loop.py` | 模块 | Five-Ring Closed Learning Loop Status API — reports the real counters behind the five rings (distinct sessions that ended in the lookback window from the event log, skill-growth case counters shared with the growth page, per-type memory counts, conversations); no derived estimates or composite score, and a ring whose source cannot be read — including a single unreadable memory type — is `null`. | ✅ |
| `router/` | 路由 | 基础统计路由，按端点域分 3 个模块（usage / tools / activity）+ `common`：usage 统计与雷达、按天/会话用量、工具稳定性与健康、全局活跃模式、Top 会话、导航徽标；`__init__` 在挂载 session/timeline/radar 等子路由前先注册本包端点。见 [router/_ARCH.md](router/_ARCH.md) | ✅ |
| `session_analytics.py` | 模块 | 会话级分析 API。提供单个会话的详细统计（token、工具、LLM 耗时构成、事件时间线（只含 type 与 timestamp，不回传事件 payload；明细由脱敏后的 trace 端点提供）、任务指标、Context Doctor 上下文构成四色细分与热点诊断）和执行追踪。`llm_breakdown` 由 `_build_llm_duration_breakdown` 从 event_log `token_usage` 事件按模型分桶聚合（call_count/total_duration_ms，过滤无 duration_ms 的 legacy/失败事件）；`streamTtft` 由 `usage_aggregation` 产出后透传（消除幽灵类型）。`/session/{id}/trace` 访问条件：Chat 记录存在 **或** event_log 文件存在（支持 kanban 任务无 Chat 记录但有 event_log 的回放）；trace 的 tool_calls 由 `_attach_security_labels` 按 `tool_call_id` 合并 `security_audit` 决策（decision/reason/tainted/ts 透出，无审计 no-op）。session_id 白名单 `[A-Za-z0-9:_-]` 校验（两个端点共用 `_validate_session_id`，内部调用共享 `is_safe_session_id`（app/core/utils/session_id.py），拒绝 `..`/反斜杠/空字节构造的路径逃逸）。 | ✅ |
| `session_model_sessions.py` | 模块 | Model-specific session usage listing API（`GET /usage/model-sessions`），按模型维度列出会话用量。 | ✅ |
| `session_trace.py` | 路由 | 会话执行轨迹与甘特可观测性 API：从 event_log 恢复任务级执行流；挂载安全审计决策；丰富 LLM 思考 vs 工具执行性能甘特切片；透传重试与异常元数据；提供基于线程池的安全自然语言任务检索（`/traces/search`）。 | ✅ |
| `session_trace_enrichment.py` | 模块 | 会话轨迹丰富辅助：提供执行轨迹与甘特图指标丰富、性能统计、安全标签关联以及记忆事件投影辅助。 | ✅ |
| `skill_growth/`（子包） | 模块 | 成长看板技能侧数据域：技能进化时间线、逐技能用量/结果趋势（窗口为看板所选范围）、7 天健康判定（成功率与质量状态只计已观测结果，需达到 Curator 最小观测门槛，否则 `UNPROVEN`）。账本只留最近一批运行，窗口内可能缺失更早运行的技能标 `truncated`。`__init__.py` 为聚合门面，详见 `skill_growth/_ARCH.md`。 | ✅ |
| `prompt_cache_radar.py` | 路由 | 系统级 Prompt Cache 命中率雷达（`/traces/prompt-cache-radar`）：跨会话异步聚合 prompt cache 命中率、新鲜输入 vs 缓存读取与预估成本节省，消除事件循环阻塞。 | ✅ |
| `turn_capability.py` | 模块 | 单轮 Skill/MCP 能力覆写观测 API：写入 selection/applied/noop/queue/completed/failed/busy-requeue/dropped 事件；`send_failed` 仅接受 `failure_reason` 枚举（`network_error/archive_restore_invalid/abort/server_error/risk_held/unknown_error`）；聚合 apply/noop/queue/completion/failure 率、selected/effective 规模均值、source 分解与失败原因分布，并做 90 天 retention 清理。 | ✅ |
| `usage_aggregation.py` | 模块 | Coerce SQLAlchemy Row / tuple results into aggregate_usage inputs；聚合 token/cost/cache 指标并输出端到端 `streamTtft` 统计摘要（sampleCount/avg/p95，基于 `streamTtftMs` 样本，不依赖 usage 字段是否存在）；re-export `aggregate_chat_usage_rows`（会话级消息 extra_data 聚合，重建 Chat.total_* 用量缓存）。 | ✅ |
| `wiki_evidence.py` | 模块 | Wiki 证据链观测 API：写入 evidence_surface/snippet_open/snippet_close/query_attempted/query_submitted(success)/dropped_report/quality_outcome_negative 事件（支持 `context_key` 口径隔离；query 事件支持 `turn_distance` 观测；`quality_outcome_negative` 当前由含 KB 证据回答的 Regenerate/Undo 触发），聚合输出 snippet expansion、deep verification、re-query、quick bounce、dwell 与 negative outcome 指标，并新增 query attempt/success 成功率口径；内置 90 天 retention 周期清理；在 dropped/snippet/outcome 触发事件上评估治理告警，并通过系统通知+冷却去重（内存+DB）形成闭环。 | ✅ |
| `wiki_evidence_alerts.py` | 模块 | Wiki 证据治理告警辅助：`maybe_emit_governance_alerts`（质量告警 + 冷却去重）、`reset_wiki_evidence_alert_state_for_test`（test-only 内存状态重置）。 | ✅ |
| `timezone_helper.py` | 辅助 | 统计端点用户时区解析与日期转换辅助：优先级按 Query 参数 -> Header (X-Timezone) -> 安全回退 UTC（绝不回退服务器系统本地时区）；提供 naive/aware datetime 至用户目标时区转换函数。 | ✅ |
| `outbound_action_view.py` | 模块 | 外发动作只读投影：`project_outbound_actions` 把单会话事件流 JSONL 的 tool_call 事实与 `security_audit` 决策按 `tool_call_id` 合并成一条可过滤列表（`OutboundActionEntry`）；分类先走已注册第三方可见维度，未覆盖的调用回退既有不可逆社交/财务分类器，仍认不出的诚实标为 `classification_uncovered` 而非静默丢弃；渠道侧台账（`outbound_action_ledger`）在 API 层另作一源联接，不在此投影内写入任何数据。 | ✅ |

