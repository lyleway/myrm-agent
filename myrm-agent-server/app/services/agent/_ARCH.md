# agent 服务模块


---

## 架构概述

Agent 业务域。提供 Agent CRUD 管理、流式执行（General / FastSearch）、Web 搜索服务，以及统一的 Agent 执行网关（并发控制、超时保护、可观测性）。

本层同时承担 Saved Agent 运行时契约的单一事实源职责。前端设置页、聊天配置面板、Web/Channel/Cron 入口和 DB 自定义子 Agent 都通过这里持久化和读取同一份配置，避免字段在不同入口之间漂移。

Harness 工具层级 SSOT：`myrm-agent-harness/.../tool_management/tool_layers.py` 与 [tool_management/_ARCH.md](myrm-agent-harness/src/myrm_agent_harness/agent/tool_management/_ARCH.md)。

## Tool loading dual-track

| Track | When | CORE file/bash | Primary SSOT |
| --- | --- | --- | --- |
| **General** | Default saved agent; Web non-fast; **Channel/IM**; Cron/Kanban | On | `tool_mount.resolve_agent_mount` → harness `get_meta_tools` |
| **Search/Fast** | Web chat `action_mode=fast` only | UECD read-only (`FileAccessMode.SPILL_AND_UPLOADS`) | `params/conversion/tool_surface.py` + `tool_mount.resolve_agent_mount(WEB_FAST)` |
| **Cron narrow** | Job `tools_allowed` without baseline | Optional off | `core/cron/adapters/tools_policy.py` |

Design notes:

- `DEFAULT_ENABLED_BUILTIN_TOOLS` excludes `file_ops` / `code_execute` by design; baseline IDs are stripped on persist and forced at runtime on General track.
- `tool_mount.resolve_agent_mount` is the server execution layer for harness CORE meta mount.
- **Channel/IM binds General agents only** (`SqlTopicManager.bind_topic` rejects `prompt_mode=search`; `resolve_topic` / `get_all_topics` purge legacy Search binds; IM `/bind` + Settings API). Search/Fast is Web `action_mode=fast`.
- Saved agents with `prompt_mode=search` (Quick Search presets) are Web UI personas; non-fast Web chat still loads General CORE tools with search-oriented prompts.
- Sub-agent readonly: harness `WorkspacePolicy.READ_ONLY_SANDBOX` + `delegate_task(readonly=True)`; separate from General CORE.

---

## 子模块

| 模块 | 地位 | 职责 | 文档 |
|------|------|------|------|
| `backends/` | ✅ 核心 | Agent Profile/Secret/MCP OAuth 持久化后端 | [_ARCH.md](backends/_ARCH.md) |
| `evolution/` | ✅ 核心 | 技能进化调度（stream 完成触发 + 后台 monitor + 技能免疫） | [_ARCH.md](evolution/_ARCH.md) |
| `execution_cache/` | ✅ 核心 | Chat 级 `BuiltExecutionUnit` 池（POOLED / EPHEMERAL） | [_ARCH.md](execution_cache/_ARCH.md) |
| `outbound_notify/` | ✅ 辅助 | Agent 点名投递的出站 Channel 通知 | [_ARCH.md](outbound_notify/_ARCH.md) |
| `memory_brief_telemetry/` | ✅ 核心 | Memory Brief CP 遥测（契约、dropped 落盘、metrics、flush、dispatcher） | [_ARCH.md](memory_brief_telemetry/_ARCH.md) |
| `memory_guardian_guard_telemetry/` | ✅ 核心 | Memory Guardian 守卫不可用 CP 遥测（dispatcher + pending 落盘） | [_ARCH.md](memory_guardian_guard_telemetry/_ARCH.md) |
| `builtin_specs/` | ✅ 核心 | 预置智能体规格与 builtin 工具 SSOT（types + core/search/extended/vertical 分段；`builtin_initializer` 自动初始化 / `builtin_tool_ids` 工具 ID 清单 / `builtin_tool_validation` DTO validators） | [_ARCH.md](builtin_specs/_ARCH.md) |
| `goals/` | ✅ 核心 | Goal 域：会话级 Goal 注册表 + draft 生成 + headless 流触发 + WAIT/orphan 恢复 | [_ARCH.md](goals/_ARCH.md) |
| `profile/` | ✅ 核心 | Agent Profile 域：配置解析（`profile_resolver`）+ builtin 工具标志映射 + 快照回滚服务 | [_ARCH.md](profile/_ARCH.md) |
| `background_job/` | ✅ 核心 | 后台 bash 任务域：启动 reconcile + finish 闭环 WebUI 通知 | [_ARCH.md](background_job/_ARCH.md) |
| `tool_mount/` | ✅ 核心 | Meta-tool mount SSOT — `resolve_agent_mount` / `resolve_child_meta_mount` / `apply_ptc_meta_mount` | [_ARCH.md](tool_mount/_ARCH.md) |
| `params/` | ✅ 核心 | HTTP 请求 → `GeneralAgentParams` 转换层 | [_ARCH.md](params/_ARCH.md) |
| `readiness/` | ✅ 核心 | Per-agent 配置就绪预检（6 维度 ready/warning/blocked + Settings deep link） | [_ARCH.md](readiness/_ARCH.md) |
| `stream_session/` | ✅ 核心 | General Agent SSE 流式会话编排 | [_ARCH.md](stream_session/_ARCH.md) |
| `turn_lease/` | ✅ 核心 | 服务端自启回合（目标续跑、审批超时恢复、崩溃重放）的会话占用 + 取消令牌租约 | [_ARCH.md](turn_lease/_ARCH.md) |
| `streaming_support/` | ✅ 核心 | SSE 格式化、Failover、内容收集、Multiplexer、takeover 链接注入、出站事件脱敏 | [_ARCH.md](streaming_support/_ARCH.md) |
| `adaptive_wakeup/` | ✅ 核心 | 后台任务与子智能体完成后的自适应唤醒：有界预算决定每次完成的去向、每次完成都留一条通知行、唤醒回合在会话空闲且用户没有叫停时于 `server_turn_lease` 下运行，详见 [adaptive_wakeup/_ARCH.md](adaptive_wakeup/_ARCH.md) | - |

> **API 边界**：预置智能体模板实例化（`instantiate-template`）在 `app/api/agents/templates.py`，不在本 services 层。

---

## 根目录文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `gateway.py` | ✅ 核心 | Agent 执行网关 — 并发/内存压力熔断/排队与执行超时/优雅排空/活跃会话元数据；**`reserve_session` / `release_session`**（persist 前预占，`reserved_only`→`execute_stream`）；**`release_if_reserved_only`**（turn 在 `execute_stream` 接管前退出时清理残留预占，避免 chat 永久 busy；返回是否确实释放了残留预占）；互斥 busy 经 SSE **`error_type:AgentBusyError`**（HTTP 200，非 HTTP 409）；`interrupt()` / `interrupt_session`；**`get_session_id_by_message`**（由回合消息 id 反查会话：按消息 id 的 Stop 端点据此知道该给哪个会话挂「停止后不自行唤醒」）；**`is_session_interrupted`**（该会话的回合已被要求停止、尚未收尾：中断信号存活期等于回合的流，空闲会话恒为 False；无消息 id 也无取消令牌的服务端自启回合只靠它识别「正在停止」）；`ActiveSessionInfo` 弱引用 + `current_message_id`；**`is_session_active` / `active_session_ids`**（执行中会话的单点只读视图，Catchup 与 session map 据此判定 running/working）；**出站脱敏**：`execute_stream` 放出的每个事件先过 `streaming_support/outbound_scrub.py` 的 `scrub_outbound_event`，字符串里的主机路径与凭据被遮蔽，审批请求里每个动作请求的授权文件夹 `grantDirectories` 与这次调用的参数 `args` 是客户端会原样回传、按字符偏移指向或照它打开的数据，主机路径原样放行（只此两个位置，`args` 里的凭据仍被遮蔽） |
| `confidence_approval_flow.py` | ✅ 核心 | 多信号风控审批流 — 基于置信度 + 2 个客观确定性信号（diff 变化范围、历史成功率）的智能审批。高分且全部风控信号绿灯时静默自动合并，任何红灯或 runtime failure 修复即降级人工 Diff Review；引擎运行期间 SKILL.md 又被改动、因而基于已过期文本生成的提案直接丢弃。`ApprovalResult.risk_signals` 记录降级原因；risk_signals / runtime evidence 持久化为 `reason_code`、`remediation` 和审核证据供前端展示 |
| `agent_service.py` | ✅ 核心 | Agent CRUD；分页列表排除产品面隐藏的内置智能体。WebUI mutable 变更前委托 `ProfileSnapshotService`；`update_agent` 返回 `AgentUpdateOutcome`（含 `snapshot_saved`）。MCP 配置变更后 POOLED 单元由 `compute_execution_fingerprint` 在下一 turn 重建；凭据字段与传输头不进指纹（凭据轮换不重建），stdio 已存 `required_secrets` 经 `stdio_secrets_digest` 进入指纹。创建/更新/删除/回滚后经 `profile/profile_mutation.py::finalize_profile_mutation` 失效 `AgentProfileResolver` 缓存并热重载 CommandRegistry。 |
| `mcp_runtime_prepare.py` | ✅ 核心 | MCP 配置 secret/OAuth 注入 SSOT；factory build 共用 | ✅ |
| `provider_binding_inventory.py` | ✅ 核心 | 只读全绑定清单聚合器与零残留清理 SSOT（覆盖 Agent 主/备/安全备/路由槽、MoA 预设、子代理预设与 10 槽 `defaultModelConfig` 及 `fallbacks[]`，预留 Cron 收集器钩子） | ✅ |
| `moa_preset_resolver.py` | ✅ 核心 | Agent Profile 顾问自动激活与会话级 MoA preset 解析：支持 manual/always/risk_triggered 声明式激活策略，结合显式请求、REASONING tier 与高危工具触发条件动态生效，presets.{default,review,fast} 独立 ref 池与参数模板 | ✅ |
| `external_cli_gate.py` | ✅ 核心 | Local persist gate：`external_cli` ∈ `enabled_builtin_tools` 时要求 Settings CLI backend 或本地 auto-detect；与 runtime `_resolve_external_agent_cfgs` 同源 |
| `builtin_agent_specs.py` | ✅ 门面 | 聚合 `_BUILTIN_AGENTS`（26 个内置智能体规格：core 5 + search 1 + extended 5 + vertical 15，分四段 tuple）+ re-export 类型/工具常量；实现位于 `builtin_specs/` |
| `approval_payload.py` | ✅ 辅助 | LangGraph interrupt → ApprovalRegistry payload SSOT（nested payload 优先，flat semantic DOM HITL 字段回退）；`is_tool_stuck_pause` 判定 loop guard 的暂停（`action_type=tool_stuck`）：它无人可答、不是审批，`streaming.py` 不为它登记审批记录、不发 `awaiting_approval`，收集器按它落「已暂停」步骤；语音桥、IM 渠道流（`stream_events`）与阶段步进器（`stream_session/phase_stepper.py`）也用它：语音桥播报停下、IM 记 `tool_stuck_paused` 并在回复里说明、步进器不为它推进到「等待审批」节点；Web 前端与浏览器扩展侧栏按同一个 `action_type` 在客户端判断，改标记时一并改；`event_awaits_answer` 判定一个流事件是否让回合停下来等用户作答（`approval_required`、`tool_approval_request`、`clarification_required`，循环守卫暂停除外）：`streaming.py`（登记审批记录、发 `awaiting_approval`）与 `stream_pipeline`（回合结束时把池化单元标为 parked）共用这一个判定，两处不会对同一个事件各说各话；`is_browser_takeover_request` 判定 `browser_ask_human` 的中断（`action_type=browser_takeover`，要人去浏览器里做一步，没有可批的东西），看板运行的流累积器用它给这类阻塞写专门的原因句、不当审批说；`is_held_for_person_request` 判定审批请求的审查配置里有没有带 `heldForPerson` 的调用（只能由人答复，harness 的 `_interrupt_payload` 写下标记），看板运行的流累积器同样用它给这类阻塞写专门的原因句：请求只能由本人批，而看板任务无人值守 |
| `memo_scope.py` | ✅ 核心 | 模型调用 memo 的业务侧装配：按「回合身份 + 账本路径」构造本回合的 memo 作用域并包住 agent 流；作用域 token 只跨单次 `__anext__`（跨 Task 关闭 async generator 不会触发 ContextVar.reset 报错）；没有回合身份或账本路径时不启用，行为不变 |
| `parked_overlay.py` | ✅ 核心 | 停在中断上的回合的安全覆盖：`park_security_overlay` 在事件离开服务端之前按聊天 id 存下整份覆盖（同一聊天的新停靠替换旧的）；`continue_parked_security_overlay` 供恢复请求（query 为 `Command`）装配前取回，与自己的覆盖取更严者（没有停靠则返回自己的覆盖；存下的值读不回来则抛错，不无姿态地续写）。只为有聊天行的回合存：新会话的行要到第一次生成事件才提交，澄清可能先于它，流水线在停靠前经 `commit_pending_session` 先提交草稿行；没有聊天行的运行（如看板任务）不存，它们的续写取自己的覆盖；只有恢复请求读它，别的运行不清除它，聊天永久删除时外键级联删除 | ✅ |
| `streaming.py` | ✅ 核心 | General Agent Harness 流式桥接（Gateway + SSE 事件转换）；`PhaseWaiter` 通用阶段暂停/恢复门控（Dynamic Workflow 的计划确认与 human ask 等它）；browser takeover 事件经 `streaming_support/takeover_live_assist.py` 在服务端直出 `live_assist_url`；finally 中检测 interrupt 类事件（approval/clarification）并发布 `awaiting_approval` session_status 激活侧边栏 per-chat 注意力指示（loop guard 的 `tool_stuck` 暂停除外：无人可答，不登记审批记录——登记了，下一条用户消息会被 `orchestrator` 的待审批守卫当成「正忙」拒绝——也不发该状态）；POOLED 路径经 `finalize_agent_session` 释放外部 Agent 运行时池并解除包装器对池化单元的引用（单元的写回与 parked 标记由 `stream_pipeline` 在回合锁内交还，`finalize_agent_session` 只对没交还的运行兜底，见 `execution_cache/_ARCH.md`） | ✅ |
| `swarm_fission_resume.py` | ✅ 核心 | Swarm Fission 流式包装器：拦截 `swarm_fission` 事件，调用 Harness `execute_swarm_fission`，发射带 `failed_count`/`partial_success` 的 `tasks_steps`，再以 `Command(resume=...)` 恢复父 Agent；`delegate_task` 工具装在 `GeneralAgent` 包装里的内层 `SkillAgent` 上，所以交给 Harness 的是内层智能体（包装里没有内层智能体时抛错，而不是返回一个「没有工具」的失败批次） | ✅ |
| `fission_config.py` | ✅ 辅助 | 从 Agent `engine_params.max_parallel_fission` 解析并发上限（默认 3，上限 5），供 Web/Channel/Kanban/FastSearch 统一传入 `execute_swarm_fission` |
| `steering/` | ✅ 核心 | Steering 域：会话级 SteeringToken 注册表 + 政策模式引用队列（去重/上限/信封/计数器），域唯一入口 `steering/__init__.py` | [_ARCH.md](steering/_ARCH.md) |
| `wakeup_handler.py` | ✅ 核心 | **Idle Wakeup & Event-Driven Continuation** 的 Server 入口（`ServerWakeupHandler.on_async_wakeup`）：harness 上报的是启动子智能体那次运行的会话键 `chat_<chat_id>`，这里经 `chat_id_from_session_id` 换回会话 id，在脱离的后台任务里交给 `AdaptiveWakeupService.handle_settlement`（不阻塞 harness 清理钩子）。唤醒回合属于该会话自己的智能体，所以不看 harness 传来的 `agent_id`；回合的构建与流式执行在 `adaptive_wakeup/wake_turn_stream.py`。`on_results_read` 接收智能体在自己回合里读到的已结算结果，记进 `AdaptiveWakeupService.note_results_read`，使只为交付这些结果而排队的唤醒回合不再起（`list` 与 `wait` 取回的最终结果都算） |
| `shell_background_tasks.py` | ✅ 核心 | registry + Store 合并 REST 门面；`task_id=shell:{job_id}`；`list_shell_background_tasks` / `cancel_shell_background_task` / `find_shell_background_task` / `write_shell_background_stdin`；行带 `leftover_processes`（已结束任务启动的程序仍在运行的数量），`cancel_shell_background_task` 对这类任务停的是它留下的程序；已结束任务的 `completed_at` 取 registry 记录的结束时刻 `finished_at`（kill 刚标记、reader 尚未记录时回落到最后一次进度上报的时间）；等待输入的运行中任务，`interactive_prompt` 由输出尾部加上未结束的最后一行（`registry.get_partial_line`，提示没有换行符，不在任何输出行里）解析。 |
| `context_compaction_telemetry.py` | ✅ 核心 | Context 压缩遥测分发器。配置来自 `settings.control_plane` + `settings.context_compaction_telemetry`（`ContextCompactionTelemetryConfig.from_settings()`）；读取 Harness `TaskMetrics` 快照，有界队列 + 批量 flush + 背压保护异步上报 Control Plane（`events` 契约，`X-Telemetry-Subject` 头）。 |
| `context_guard_service.py` | ✅ 核心 | Context Guard 入站防线（仅 Web 流式入口 `stream_session/orchestrator.py`；IM 渠道的长文本由持久化层 `ChatService.append_message(spill_workspace=)` 外溢到智能体工作区）：超大 prompt（人写文本 >64,000 字符或 >16,000 token 压力，见 `USER_TEXT_LIMITS`）经 `ContextBombDefenseService.process_incoming_content(kept=True)` 透明外溢到「Agent 实际运行的工作区」的 `.myrm/pastes/`（与入库消息同一个文件、同一个占位块；首轮占位块会留在代理线程里被后续回合回放，所以文件不被清扫；新会话尚无 DB 行，走 JIT 路径 `params.workspace_resolve.default_chat_workspace_path`；无可用工作区或 chat_id 非法则原样放行，交网关体积兜底；未超限的短消息不查工作区），开头的 `[use skill]` 标签保持在占位块之前；`sweep_all_workspaces` 只清扫各 chat 工作区里的临时外溢文件（`.myrm/spillover/`，如渠道参考文档） | ✅ |
| `search.py` | ✅ 辅助 | Web 搜索服务封装 | ✅ |
| `browser_skill_binding.py` | ✅ 辅助 | `enable_browser` 时合并 peripheral prebuilt `browser-automation` skill（`is_core:false`）；由 `AgentFactory.create_general_agent` 调用，覆盖 Web/Cron/Channel/Kanban 全入口 | ✅ |
| `platform_config.py` | ✅ 核心 | WebUI 平台级模型/检索配置 SSOT：`load_platform_model_config` / `load_llm_from_model_config` / `load_platform_llm`（wire-aware）/ `webui_model_preflight_warning` / `resolve_xai_search_config`；`load_platform_embedding_config` 只读 `retrieval` 一条设置并返回可空的 embedding 配置（不依赖 LLM 提供商是否已配置，该条目解密失败也按未配置处理；记忆管理器入口据此决定稠密或关键词模式，缺省不报错），`require_platform_embedding_config` 仅供必须有真实 embedding 的能力使用的结构检查，`verify_platform_embedding_ready` 结构检查 + 真实探活（供 Memory A/B 评测入口 fail-fast，缺失或不可用即抛 `ConfigIncompleteError`） | ✅ |
| `session_access_service.py` | ✅ 核心 | 会话目录 grant 持久化：bootstrap/resume/persist/revoke · 部署边界 gate（云卷边界、可写危险根）与拖拽授权被拒时的 `DirectoryGrantRefusedError`（路由答 403） · resume 与 path-ASK 统一验证链（resume 的 `grantDirectories` 是审批卡列出的文件夹，逐个过部署边界与禁止区后授权；对已持有的只读根授予可写即升级并持久化；只处理 `approve` 决议；有文件夹要授时先读聊天行已持有的文件夹再授，新授的加在它们之上——resume 请求的上下文起初没有文件夹，只存新授的会把聊天已持有的覆盖掉；没有要授的文件夹时不读聊天行；授权、撤销与 resume 授权共用 `_load_chat_roots`） · 已存的授权根按存下的原样读回（`access_roots_from_json` 不去空白：名字以空格结尾的文件夹不会被读成上一级） | ✅ |
| `runtime_context.py` | ✅ 核心 | `build_agent_runtime_context` — 统一注入 `user_id`（`SINGLE_TENANT_USER_ID`，harness `skill_manage` 与 `skill_market` 的安装动作强制要求）+ `execution_mode` + `disabled_skill_roots` 至全部 agent 入口（Web/IM/Cron/Kanban/Wakeup/Eval/Goal stream/Timeout auto-resume/Offline recovery/OpenAI-compatible API/Voice） | ✅ |
| `oauth_refresher.py` | ✅ 核心 | OAuth2 token 自动刷新（DB 持久化 + AES 加密 + per-issuer 并发锁防 stampede + Double-Checked Locking + 共享 `oauth_credentials_lock` 合并写回防跨 issuer 丢失更新，写回前校验 issuer 仍存在防止复活已断开集成；交换请求作为独立 task 屏蔽调用方取消，避免单次使用的 refresh token 轮换后无人保存）；支持 Google Workspace / xAI 及任何标准 refresh_token 授权的 issuer，续期得到的凭证带与已存条目相同的 `allowed_hosts`；失败记忆：被供应商永久拒绝的 refresh token 按指纹记住、不再重试（重新登录得到新 token 即解除），瞬时失败有 30s 冷却，避免故障期每次 LLM 调用都打到上游；refresh 失败时发布 `OAUTH_REAUTH_REQUIRED` 事件（仅供应商以 400/401 加 OAuth 错误体拒绝该授权或缺少 refresh_token 时；403 这类套餐/权益拦截、网关/代理返回的无 OAuth 错误体的 4xx 与超时、限流、5xx 同按瞬时失败冷却；per-issuer 300s 去重）；`is_refresh_rejected` 只读查询失败记忆（无 I/O、不触发刷新），供凭证列表标出需重新登录的授权；存放凭证的 blob 用已丢失的密钥封存、解不开时，刷新按「无可用凭证」返回 `None`（与没有该行同答），不把解密错误抛给调用方 | ✅ |
| `oauth_token_policy.py` | ✅ 核心 | OAuth 令牌寿命与刷新失败的纯函数策略（无 I/O、无模块状态）：`TOKEN_REFRESH_LEAD_S` 提前量、`TRANSIENT_REFRESH_COOLDOWN_S`（瞬时失败后对同一签发方的固定冷却 30 s）、`jwt_expiry` / `resolve_expires_at`（新签发访问令牌的到期时间）、`credential_expiry` / `is_refresh_due`（已存凭证是否到期）、`is_renewable`（凭证带 refresh_token 与 token_url 即可自行续期，访问令牌到期不代表连接失效）、`classify_refresh_failure`（仅 400/401 且带 OAuth 错误体判需重新授权，其余含 403 重试可愈）、`refresh_token_fingerprint`（refresh token 的不可逆标识）；由 `oauth_refresher`、MCP OAuth 令牌库（`backends/mcp_oauth_store`）、xAI 设备码登录与 `provider_oauth_tokens` 共用，对「何时过期、哪些失败可重试」口径一致 | ✅ |
| `provider_oauth_tokens.py` | ✅ 核心 | 订阅（provider OAuth）令牌的 LLM 调用托管：`PROVIDER_OAUTH_ISSUERS` 登记哪些 provider 的令牌来自订阅存储；`refresh_provider_oauth_credentials` 在配置加载时续期到期令牌（等待预算 2s，不拖垮 3s 期限的就绪探针）；`resolve_oauth_marker` 把 WebUI 发来的占位 key 换成已存的新鲜令牌并校验目标主机仍是签发主机（`/verify`、`/check-reachability`、`/speed-test` 使用，预算 10s）；`freshen_api_key` 是 harness api-key refresher 的钩子（仅处理本模块签发过的 key，自带 API Key 的用户不触碰令牌存储）；订阅不可用时抛 `ProviderOAuthUnavailableError` | ✅ |
| `llm_access.py` | ✅ 辅助 | WebUI 配置驱动的 LLM 实例解析（`get_llm_for_user` / `get_optional_llm_for_user`；`get_llm_for_user(temperature=…)` 用于要把运行间波动压到最小的调用方，如安全审核，替换已配置的 temperature）；`api.dependencies` re-export | ✅ |
| `skill_instance_resolver.py` | ✅ 核心 | Agent profile `skill_configs.instance_name` → runtime `default_skill_instances` map（singleton / `default` / explicit）；`resolve_runtime_skill_instance_bindings` 为 factory SSOT；`validate_agent_skill_config_instances` + `serialize_agent_skill_configs` 在 Agent create/update 时校验并序列化 instance 绑定（400 / JSON persist）；`factory.py` 消费 | ✅ |
| `browser_snapshot.py` | ✅ 辅助 | Browser snapshot payload SSOT（WebUI 与 mobile remote 路由共用）；`chat_id` 必填，委托 harness `capture_browser_view_update_data` | ✅ |
| `resolve_enable_web_fetch.py` | ✅ 辅助 | 从 `agent_security_raw.capabilities` 推导 `enable_web_fetch`（bool 门控 web_fetch_tool Turn1 bind；Web 转换器用同一个值决定 `@url` 引用指向该工具还是报未读）；Web/Channel/Cron/Kanban/Eval/Voice 全入口共享 | ✅ |
| `template_utils.py` | ✅ 辅助 | Agent 模板实例化共享工具（`PREBUILT_AGENTS_DIR` / `resolve_i18n` / `ensure_skills_enabled`），API templates router 与 onboarding presets 复用 | ✅ |
| `session_credential_assembler.py` | ✅ 核心 | 统一会话凭据组装——`assemble_session_credentials` / `session_credentials_scope` / `user_config_session_credentials_scope` 注入 `EphemeralUserCredential`；`credential_track`（`CredentialTrack`）选择凭证池：个人轨道发放所有者的 OAuth 令牌与 xAI provider 密钥（xAI OAuth 与 provider 密钥并存时只发放 OAuth），其余轨道只发放渠道令牌；技能可用性 gate 也经它判定，「列出」与回合实际拿到的凭证同源；每个凭证带 `allowed_hosts`（经 `services/integrations/credential_hosts.py` 按 issuer 决定它可出示给哪些主机，渠道令牌只按平台表绑定、渠道自己的配置不能声明主机）；`XAI_ISSUER` 规范 xAI issuer key | ✅ |
| `agent_assembler_service.py` | ✅ 核心 | 模块化能力拼装服务 — 针对 6 大类积木（大脑/人设/工具/技能/记忆/沙箱）提供依赖合法性体检、预制积木卡片库以及即时微沙箱演练试跑 | ✅ |









---

## AgentGateway

所有 Agent 执行（General / FastSearch / Headless Wakeup）都经过 `AgentGateway`：

- **全局并发控制**：`Semaphore(AGENT_MAX_CONCURRENT)` 防止服务器过载。后台异步唤醒任务（Headless）同样受此保护，防止与前台活跃会话抢占资源导致 OOM 或 429 限流。
- **内存压力熔断**：实现 `PressureSubscriber` 协议，订阅 Harness `MemoryPressureMonitor`。当压力 ≥ CRITICAL 时，阻塞新 Agent 执行（已运行的不受影响），直到压力降至 WARNING/NORMAL 或 `queue_timeout` 到期。
- **排队超时**：等待超过 `AGENT_QUEUE_TIMEOUT` 秒抛 `AgentQueueTimeout`；异常携带 `reason`（`memory_pressure` / `user_limit` / `global_limit` 三态）与 `active_sessions` 占用者快照，供 `stream_finalize` 渲染结构化 SSE 错误（`error_kind=concurrency_limit` + `diagnostic_result` 含 i18n 用户文案与 resolution_steps）
- **执行看门狗**：idle 静默判定 — 事件流每次产出事件即续期 deadline（分层阈值：默认 `AGENT_EXECUTION_TIMEOUT`、fission 2x、goal 3600s）；静默间隙超过阈值或总时长超过硬顶 `AGENT_EXECUTION_HARD_CEILING`(3600s) 抛 `AgentExecutionTimeout`（活跃流不因总时长被杀）
- **中断支持**：`interrupt()` 信号全部运行中 Agent 停止；`interrupt_session(chat_id)` 单会话停止；`get_active_message_id(chat_id)` 供 chat cancel 同步 harness `CancellationRegistry`
- **优雅排空**：`begin_drain(timeout=120)` 进入 draining 状态 → 拒绝新 turn（`AgentDrainingError`）→ 等待 `_active_sessions` 清空或超时 → 超时后 `interrupt_all()` 强制中断。`cancel_drain()` 撤销排空重新接受请求。`app/server/lifespan/shutdown.py::_shutdown()` 和 `POST /shutdown` API 均在关闭组件前先 drain；CP 销毁沙箱前通过 `POST /api/v1/system/drain` 触发（休眠不 drain：回收器只休眠无在途工作的沙箱），`DELETE /api/v1/system/drain` 取消
- **活跃会话追踪**：`ActiveSessionInfo` 元数据（chatId、agentType、agentId、elapsedSeconds、current_message_id），`get_active_sessions()` 和 `get_available_slots()` 供 Multi-Pane 工作台和 Fleet Overview 使用
- **API 端点**：`GET /agents/active-sessions`（Multi-Pane 状态）、`POST /api/agent/interrupt`（远程中断）、`POST /agents/chats/{chat_id}/cancel`（scoped pair 单 chat 取消：interrupt + registry）

环境变量配置：`AGENT_MAX_CONCURRENT`(20), `AGENT_MAX_PER_USER`(3), `AGENT_QUEUE_TIMEOUT`(10s), `AGENT_EXECUTION_TIMEOUT`(300s, idle 阈值), `AGENT_EXECUTION_HARD_CEILING`(3600s, 总时长硬顶)

---

## Saved Agent 运行时契约

业务层统一管理以下关键字段，并保证它们可以跨入口稳定读写：

- `agent_type`（`individual` | `team`，团队型 Agent 运行时自动注入 Leader Operating Protocol + 成员名册）
- `skill_configs`（per-skill `is_core` + optional `instance_name` for multi-instance skills；save 时 server 校验 instance 存在）
- `skill_ids`
- `mounted_skill_ids`（legacy DB column；Agent execution runtime 与产品 UI 不读；skill evolution CoW 仍通过 `evolution_review/disk_content.py` 维护）
- `mcp_ids`
- `mcp_tool_selections`（per-MCP-server 工具白名单 `{server_name: [tool_name, ...]}`，由前端智能体编辑器管理，注入 `MCPConfig.tool_include` 实现工具级最小权限）
- `enabled_builtin_tools`
- `subagent_ids`
- `security_overrides`
- `default_security_preset`（per-agent 默认会话安全预设 hitl/accept_edits/explore；前端绑定/切换该 Agent 及进入任意聊天时按默认重置会话 `security_preset`（无默认回落 hitl），后端仅透出字段不套运行时逻辑，Cron/渠道无人值守保持 fail-closed）
- `allow_discovery`（是否允许被其他智能体动态发现并委派）
- `max_iterations`
- `workspace_policy`
- `memory_policy`
- `engine_params`
- `session_policy`（per-agent IM 会话策略覆盖：mode/daily_reset_hour/idle_minutes，存储在 metadata 中，优先于全局 personalSettings.sessionPolicy）
- `suggestion_prompts`（前端空白状态启发式提示，智能体自定义优先于默认提示池）

读取路径：

- 设置页编辑器 → Agent CRUD API → `AgentService`
- 聊天配置面板保存/更新 → Agent CRUD API → `AgentService`
- Web / Channel / Cron 运行时读取 → `AgentProfileResolver`
- DB 自定义子 Agent 转运行时 subagent 配置 → `app/ai_agents/subagent_catalog.py`

---

## 依赖关系

### 内部依赖
- `app/ai_agents/`：AgentFactory、GeneralAgentParams
- `app/database/`：Agent 模型和 Schema
- `myrm_agent_harness/`：WebSearchTools

Memory Brief 遥测链（仅 sandbox Control Plane 场景）：

`stream_message_end` / `stream_finalize` → `memory_brief_telemetry`（`enqueue_memory_brief_status_telemetry`）→ `flush.py` → Control Plane；契约见 `contract.py`；dropped 落盘与失败指数退避重试窗口见 `dropped_store.py`。

### 被依赖方
- `app/api/agents/`：Agent API 路由
- `app/api/integrations/search.py`：搜索 API
