# services/kanban/ 模块架构

## 架构概述

Kanban 看板业务编排层。协调 Harness 的 KanbanStore/KanbanDispatcher 与 Server 层的
SqlAlchemy 持久化适配器，对 API 层暴露干净的业务 API。根目录仅含门面与单域模块；
同域实现细节分别位于 `task_runner/`、`service_mixins/`、`diagnostics/`、`pipeline/`、
`decompose/`、`specify/` 六个子包。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 导出 KanbanService | ❌ |
| `service.py` | ✅ 入口 | KanbanService 单例 facade（mixin 组合） | ✅ |
| `service_mixins/` | ✅ 子包 | KanbanService 组合域（聚合入口被 service.py 门面与包根 `__init__.py` 消费；根操作模块因 mixin 依赖链须穿透 `.types`，见其 `__init__.py` IMPORT CONSTRAINT） | - |
| ├─ `core.py` | ✅ 核心 | 单例状态、runner/specifier/decomposer 注入、`_wake_dispatcher`、agent 校验 | ❌ |
| ├─ `types.py` | ✅ 核心 | DTO/异常/常量 | ❌ |
| ├─ `ai_mixin.py` | ✅ 核心 | specify/decompose 工作流薄壳（直连 orchestrator） | ❌ |
| ├─ `board_task_mixin.py` | ✅ 核心 | Board/Task 写操作薄壳（`update_board` 透传 `dispatchers` 使 settings 变更热生效） | ❌ |
| └─ `query_dispatcher_mixin.py` | ✅ 核心 | 读查询薄壳 + dispatcher 生命周期（`KanbanReadMixin` / `KanbanDispatcherMixin`）；`start_boot_dispatchers` 在后台为每个看板启动 dispatcher（可延后首次启动；复用已读取的 board 行，每 25 个看板让出 50ms；跳过已有运行中 dispatcher 的看板），启动耗时不随看板数增长；`shutdown` 让启动在下一个步骤边界结束（等待立即唤醒、不再启动后续看板、进行中的一步做完，不在数据库调用中途取消；超过宽限期才取消，再超过则放弃并告警），然后并发停止全部 dispatcher | ❌ |
| `task_runner/` | ✅ 子包 | TaskRunner 执行域（聚合出口见其 `__init__.py`） | - |
| ├─ `runner.py` | ✅ 核心 | KanbanTaskRunner 编排入口（`task.external_agent` 非空时跳过 worker 装配、goal 映射与完成闸门，改走 `external.run_on_external_agent`：外部 Agent 收尾的话就是任务结果，整体信封 4 小时，任务自设的 `max_runtime_seconds` 优先）；goal-mode GoalProvider 注入（未终结 PAUSED/BUDGET_LIMITED/WAIT 目标智能断点续跑）；`_augment_context` 把 `workspace_root`（工作目录）与 metadata `context_annotations`（业务注入的执行指令，如批量目录产物要求）追加进 worker 上下文；**`_workspace_lock` 对共享工作目录做 per-workspace 写串行化**（realpath 规范化 key + 同 workspace 任务互斥，worktree/None workspace 天然不阻塞，等待时按用户 locale 写友好 `progress_note`，锁表用后即清；**供应商额度窗口：`MyrmLLMError` 携带可等待的 `cooldown_remaining_ms`（≤24h）时返回 `BLOCKED` + `BlockKind.SCHEDULED` + `scheduled_until`，不计失败、窗口结束由 dispatcher 自动解除，超界或无信号走原失败路径**）；agent 装配委托 `agent_run.execute_agent`，结果裁决委托 `outcomes`；每次运行新建一个 `_StreamAccumulator` 交给 agent 运行，结束后把它的 `unanswered_request_reason`（停在审批或浏览器要人的请求上时的原因句）作为 `request_reason` 交给裁决 | ✅ |
| ├─ `agent_run.py` | ✅ 核心 | 单任务 worker agent 装配与流消费（`execute_agent`，由 `KanbanTaskRunner._execute_agent` 委托）；worker 工具绑定；运行结束经 `usage.record_run_usage` 把用量与费用交给派发器；team protocol 注入 `user_instructions` 尾；注入 `event_log_dir` 使 kanban 任务写 event_log（供 RunsHub/看板 drawer trace 回放）；per-task `model_override` 优先于 agent profile 默认模型解析（override 无效时回退默认模型并记录 WARNING）；`_worker_security_config` 默认给无人值守的 worker 补成免审批，任务元数据带 `inherit_approval_policy`（语音桥超时转后台的交接）时不补、按已保存的审批策略判；**`enable_memory` 遵循用户全局 `enableMemory` 开关（`resolve_memory_enabled`，与 channel/voice/cron 一致），看板无人值守任务不写用户已关闭的记忆** | ✅ |
| ├─ `outcomes.py` | ✅ 核心 | 一次运行结束后对任务的裁决：`map_goal_outcome`（goal 终态及 PAUSED/WAIT/BUDGET_LIMITED 挂起态向 KanbanTask 存储原子同步 `BLOCKED` 状态、`block_kind`、`blocked_reason` 与 `acceptance_results` 结构化元数据）；`resolve_run_outcome`（重读任务态执行完成闸门：agent 自设 BLOCKED 优先 → 完成意图 → 停在没人能回答的请求上（审批、只能由本人批的审批或浏览器要人，`request_reason`，返回 HUMAN 阻塞，不计失败次数、不重试）→ 协议违规）；`PROTOCOL_VIOLATION_MSG`、`APPROVAL_NEEDED_BLOCK_REASON`、`PERSON_APPROVAL_NEEDED_BLOCK_REASON`、`TAKEOVER_NEEDED_BLOCK_REASON` | ✅ |
| ├─ `stream.py` | ✅ 核心 | Stream 累积（`_StreamAccumulator.unanswered_request_reason`：运行没出错、流上出现 `tool_approval_request` / `approval_required` 时，记第一个请求的原因句——浏览器要人（`browser_takeover`）用 `TAKEOVER_NEEDED_BLOCK_REASON`，审批里有带 `heldForPerson` 的调用（`approval_payload.is_held_for_person_request`）用 `PERSON_APPROVAL_NEEDED_BLOCK_REASON`，其余用 `APPROVAL_NEEDED_BLOCK_REASON`；循环守卫暂停不算）、附件、multimodal query；PDF/Office 提取经 `files_service.get_content` SSOT | ❌ |
| ├─ `profile.py` | ✅ 核心 | Agent profile 解析 | ❌ |
| ├─ `usage.py` | ✅ 核心 | `record_run_usage`：运行结束时把 token 用量与费用放到库里的任务上——派发器收口读的是库里读回的对象，只改传给 runner 的那个会随 SQL 存储丢失；上一次留下而没被取走的用量被这一次的替换；永不抛错（丢了数字不该让已经跑完的运行失败） | ✅ |
| ├─ `background.py` | ✅ 核心 | 持久后台任务的运行令牌：`register_background_tokens` / `unregister_background_tokens` 把一次运行的取消与转向令牌交给后台任务处理器；其它任务为空操作，两者都不抛错 | ✅ |
| ├─ `external/` | ✅ 子包 | 任务交给外部 Agent 执行的那一半（`run_on_external_agent`：策略闸门、运行时池、单回合流、逐条审批（Agent 的放行档位取自任务自己，默认 `safe`）、无人应答阻塞、会话跟着任务；见其 `_ARCH.md`） | - |
| └─ `worktree/` | ✅ 子包 | Git worktree 隔离域（聚合出口见其 `__init__.py`；`lifecycle.py` 路径解析/创建/合并编排，`merge.py` merge 前置 git 步骤，`cleanup.py` 清理，`landing_gate.py` 父任务合并失败时拦住依赖任务的运行入口，`workdir_gate.py` 已存的工作目录过宽时拦住运行入口；worktree add/remove/分支删除/merge 与 per-repository merge 锁/auto-commit/身份兜底/分支名校验委托 harness 的 git 工具集 `myrm_agent_harness.api.git_workspace`） | - |
|    ├─ `__init__.py` | ✅ 核心 | 聚合门面：re-export `resolve_base_dir`/`resolve_workspace`/`create_worktree`/`merge_task_worktree`/`cleanup_worktree`/`worktree_dir`/`_sanitize_git_branch`/`_worktree_branch_name` | ❌ |
|    ├─ `lifecycle.py` | ✅ 核心 | Worktree 生命周期编排：`resolve_base_dir`/`resolve_workspace`/`create_worktree`/`merge_task_worktree`/`_worktree_branch_name`（分支唯一化） | ❌ |
|    ├─ `merge.py` | ✅ 核心 | merge 前置 git 辅助（`_ensure_target_branch_checked_out`） | ✅ |
|    ├─ `cleanup.py` | ✅ 核心 | safe/force 清理（`cleanup_worktree`，dirty 保留防丢数据） | ✅ |
|    ├─ `workdir_gate.py` | ✅ 核心 | `KanbanTaskRunner.run` 入口闸门 `hold_for_unusable_workdir`：任务（或 board `default_workdir`）解析出的工作目录经 `is_workspace_root_grantable` 复判，过宽（家目录、盘符根、含受保护位置或应用状态目录的上级）则返回 HUMAN 阻塞（原因 `WORKDIR_TOO_BROAD_REASON`，前端译成界面语言，与 `shared/config/kanban_blocked_reasons.json` 一致性由 `test_blocked_reason_contract.py` 保证）；写入口已拒绝这类路径，这里兜住没经过写入口的值（导入实例、直接写库）；在构造上下文之前返回，不调用模型、不改变提示词 | ✅ |
|    └─ `landing_gate.py` | ✅ 核心 | `KanbanTaskRunner.run` 入口闸门 `hold_for_unlanded_parents`：先等父任务在途合并，再按父任务事件流里最新的 `MERGE_CONFLICT` 事件判定其代码没进分支，命中且用户未确认则返回 HUMAN 阻塞；在构造上下文之前返回，不调用模型 | ✅ |
| `diagnostics/` | ✅ 子包 | 诊断域（聚合出口即 `__init__.py`，保留原 `diagnostics.py` 公共 API） | - |
| ├─ `__init__.py` | ✅ 核心 | 诊断引擎工厂、摘要（`create_diagnostic_engine`、`CARD_FAST_RULES`、`compute_diagnostics_summary`） | ✅ |
| ├─ `rules.py` | ✅ 核心 | 5 条诊断规则（滞留/失败/阻塞/死依赖/triage）+ 阈值与 helpers | ❌ |
| └─ `cycle_rules.py` | ✅ 核心 | 循环阻塞 / IN_REVIEW 审批滞留 2 条诊断规则 | ❌ |
| `pipeline/` | ✅ 子包 | Pipeline 模板域（聚合出口见其 `__init__.py`） | - |
| ├─ `instantiator.py` | ✅ 核心 | Pipeline 模板实例化与 DAG 预估（`estimate_pipeline_plan`）；依赖父任务时继承 `source_chat_id`；`repeat_for_item_skills` 按平台注入 `extra_skill_ids` | ✅ |
| └─ `spec_io.py` | ✅ 核心 | Pipeline frontmatter 解析；`TaskSeed.repeat_for_item_skills` 按 repeat 项注入技能 | ✅ |
| `board_ops.py` | ✅ 核心 | Board CRUD + `project_id/milestone_id` 作用域校验与绑定；`update_board` 在 settings 变更时热刷新运行中 dispatcher（`refresh_board`）；删板前记录任务 id，删除成功后按 `task_id` 撤回其待审批并唤醒等待方 | ❌ |
| `replan_ops.py` | ✅ 核心 | Plan Revision 业务编排：单事务原子修订、自动取消/熔断 RUNNING worker、级联 promote 解锁子任务与 SSE 广播 | ✅ |
| `task_ops.py` | ✅ 核心 | Task add/update/delete；`completion_criteria` 经共享严格解析器校验：区分 `UNSET`（未传/不变）、显式 `null`（清空）与显式 `[]`/空白/混合坏项（整组拒绝），并禁止 `metadata`/`metadata_patch` 覆写；任务要么在内置 worker 上跑（`agent_id` / `model_override` / `goal_mode` 塑造这个 worker），要么在用户的外部 Agent 上跑（`external_agent`，它自带模型与回合循环），不能两者兼有：`_checked_external_agent` 按任务写入后的样子判断，不论调用方改了哪个字段；换执行者时失败计数与错误清零；`external_permission_mode`（人在建任务时给外部 Agent 定下的放行档位）只在 `add_task` 写入，没有外部 Agent 的任务不能带 `allow_all`（`_checked_permission_mode`），换外部 Agent 或交还 worker 经 `KanbanTask.set_external_agent` 退回 `safe`；update 对 `require_approval` 有状态守卫（IN_REVIEW/COMPLETED/FAILED/ARCHIVED 禁改，仅活动状态 TRIAGE/BACKLOG/READY/RUNNING/BLOCKED 可改，避免审批流程开始后语义矛盾）；改派执行者或删除任务后撤回该任务的待审批并唤醒等待方 | ❌ |
| `move_orchestrator.py` | ✅ 核心 | move/reclaim/cancel 编排；改派给 Myrm Agent（`handoff`、`reclaim` 换 Agent）即结束任务在外部 Agent 上的运行（经 `KanbanTask.set_external_agent(None)` 清空 `external_agent` 并把放行档位退回 `safe`，handoff 事件记 `from_external_agent`）；IN_REVIEW 源/目标守卫（手动 move 绕过审批禁止）；带分支任务移到 COMPLETED / ARCHIVED 时，worktree 合并 / 清理经 `spawn_worktree_op` 在请求之外执行（先等 `git_slot`），请求不等 git（大仓库每条要数秒，批量会拖过客户端超时）；COMPLETED 的下游任务在合并落地后才放行（`_merge_then_release_dependents`，合并抛错或被取消也放行，否则下游永远停在 BACKLOG；在排队时被关机取消、合并根本没有开始，会记一条 `MERGE_CONFLICT` 事件），ARCHIVED 与无分支任务的下游立即放行；该后台合并经 `spawn_worktree_op(lands=…)` 登记为该任务的落地，在合并落地前被手动晋升、或被另一个父任务提前放行的下游，建工作区前仍会等它；目标模式任务从 BLOCKED 解除阻塞时，同步恢复它 `kanban:<task_id>` 键下的目标（经 `GoalRegistry.resolve_provider` 读写存储里的目标，不登记 provider：此刻没有回合在跑）；`moved` 事件经 `publish_task_event` 发布（detail 与 `block_kind` 同派发器事件）；离开 RUNNING、进入终态或改派时撤回任务待审批并唤醒等待方（手动 reclaim 同样撤回） | ❌ |
| `worktree_ops.py` | ✅ 核心 | worktree 生命周期委派：`cleanup_task_worktree`（ARCHIVED safe cleanup，dirty 保留）、`merge_task_worktree`（COMPLETED 合并，失败经 `record_merge_failure` 追加 `MERGE_CONFLICT` 事件含 `conflicts` 列表）；`spawn_worktree_op`：登记到 harness 的 `track_background_task`（强引用 + 优雅关闭等待），失败写日志而不是消失，`lands=<task_id>` 把该后台合并登记为任务的落地（见 `worktree_landing.py`）；`git_slot`：后台合并 / 清理同时跑 git 的上限（`_MAX_CONCURRENT_GIT_OPS`=2，每个事件循环一个信号量），否则一次批量排队的几十条会同时占满线程池，拖慢排队它们的那条请求；派发器自己的合并不使用它，免得排在批量清理后面而它的下游已经被放行 | ❌ |
| `worktree_landing.py` | ✅ 核心 | 进行中的已完成任务合并登记表（每个事件循环一张，按 task_id）：`register_landing` 由 `spawn_worktree_op(lands=…)` 调用，合并结束即移除；`wait_parents_landed` 由 `resolve_workspace`（建工作区前）与 `hold_for_unlanded_parents`（判定前）调用——依赖任务先等它父任务进行中的合并落地。调度器在父任务完成后立刻放行子任务而合并在后台跑，没有它子任务的 worktree 会从还不含父任务产出的 HEAD 切出。登记表为空时不读库；合并失败也结束等待（失败记在父任务上，是否放行由 `landing_gate` 判定）；最长等 120 秒后照常启动；用 `asyncio.wait`，超时与等待者被取消都不会取消合并 | ✅ |
| `review_ops.py` | ✅ 核心 | IN_REVIEW 审批编排：approve→COMPLETED（promote dependents、error 清空）、reject→READY（reason 回写 error、retry_count 重置），优先委托 dispatcher，fallback 走 store 原子 CAS 流转 + 统一 action（task_completed/task_rejected）+ 完成/驳回通知补发（emit_task_rejected）；非 IN_REVIEW 幂等 no-op | ✅ |
| `retry_ops.py` | ✅ 核心 | FAILED 任务人工重试编排：委托 dispatcher.retry_task（harness 单一实现：重置预算 + CAS FAILED→READY + `RETRYING` 事件 + emit/wake），无 dispatcher 时直接调用 harness `retry_failed_task` 并补发 `task_retrying` SSE；非 FAILED 幂等 no-op（返回当前状态），任务不存在返回 None | ✅ |
| `race_orchestrator.py` | ✅ 核心 | 赛马编排：1 task→N lane 子任务扇出（`parent_task_id` 分组，各绑智能体/`model_override`，或绑一个外部 Agent（`LaneSpec.external_agent`，与智能体/模型互斥，违反时 `RaceError(bad_lane_executor)`；都不设则跟随父任务；车道不继承父任务的放行档位，一律先询问），继承分支、工作目录与 `completion_criteria`，`require_approval=True`；任务横跨多个仓库（有 `extra_repos`）时拒绝发起——`RaceError(race_single_repository)`，赛马在一个仓库里比较各车道的改动）；槽位门禁（N≤`max_concurrent_tasks`）+成本确认门禁（`estimate_race_cost` 走 runs 聚合（`run_tokens` 优先取运行上报的总量，否则输入加输出，不把总量与分项相加），260 前 interim）；`pick_race_winner` 走 approve 合并 winner、ARCHIVED 归档 loser（分支保留）、无分支父任务 COMPLETED 无 git 副作用；`RACE_STARTED`/`RACE_DECIDED` 审计事件 | ✅ |
| `dependency_ops.py` | ✅ 核心 | 依赖边 CRUD、promote | ❌ |
| `board_summary.py` | ✅ 核心 | `build_board_summary`（含 `stale_running_count`） | ❌ |
| `dispatch_gate.py` | ✅ 核心 | 启动派发门：`task_dispatchable(task)` 是派发器逐任务的闸门——外部 Agent 的任务不需要 provider 与模型（Agent 自带登录），所以没配 provider 的服务器照样跑它；内置 worker 的任务需要 provider，缺默认模型时只拦没有固定自己模型的任务；`dispatch_allowed()` 回答已存配置能否启动任一任务（只在配置确实缺 provider / 缺默认模型（`ConfigIncompleteError`）时返回 False，其它异常一律放行：门本身出错不该挡住任务）；配置判定缓存几秒且并发调用共享一次评估，成百上千个看板不会同时查配置表；派发器按它决定是否 claim READY 任务 |
| `dispatcher_lifecycle.py` | ✅ 核心 | Dispatcher 启停、boot recovery（`start_dispatcher` 可接收调用方刚读出的 board 行，成百上千个看板同时启动时省掉逐看板的查询；启动门是逐任务的 `DispatchGate`，对每个 READY 任务询问；`KanbanCompletionVerifier` 以 board `default_workdir` 构造以解析候选目录）；注册 task_completed/failed/blocked、task_review_requested 与 task_rejected 通知回调（SSE 经 `publish_task_event`）；task_completed 钩子经 `spawn_worktree_op(lands=task_id)` 在被追踪的后台任务里 merge（store 传入，失败可追加 `MERGE_CONFLICT` 事件；该合并登记为任务落地，下游建工作区前等它）；注册 `BatchDirectoryService.dispatcher_event_hook`（批量目录项目终态检测 → 完成/失败通知）；`shutdown_dispatchers` 并发停止全部 dispatcher（等待不随看板数累加），单个失败只记日志、不影响其余 | ❌ |
| `event_publisher.py` | ✅ 核心 | SSE ServerEventBus 发布、`publish_task_event`（任务级更新：detail 是任务当前状态的原因，派发器的 `task_*` 与手动 `moved` 共用；已阻塞任务带 `block_kind`，定时阻塞的 detail 为空，由消费者安静处理）、`emit_btw_done`、`emit_source_chat_done`（completed/failed/blocked，scheduled block 跳过，共用 `_terminal_status`/`_terminal_result`；`_terminal_result` 每种终态只读自己的字段：完成读 `result`、阻塞读 `blocked_reason`、失败不带文本（`error` 是运行的异常原文，含供应商类名、工具名、SQL，用户无法据此行动，完整内容留在看板运行记录；与 `friendly_errors.py`「原文不进聊天」同一取向），不跨字段回退，因为任务被驳回或重试后仍带着上一次的 `result`，手动移动的卡片仍带着原有的 `error`）、`emit_review_requested`（IN_REVIEW 进入时 pending_review 通知）、`emit_task_rejected`（reject 时 rejected 通知，原因只取 `error`，共用 `_publish_task_notice`）；`_build_background_done_payload` 统一构造 BACKGROUND_TASK_DONE 载荷（BTW/source_chat 路由，thread_id/user_id 空值兜底，含 board_id 供通知点击直达看板 in_review 列） | ❌ |
| `query_ops.py` | ✅ 核心 | Store 只读查询（含 `source_chat_id` / `project_id` 过滤）与 user comment | ❌ |
| `kanban_attach_handler.py` | ✅ 核心 | Worker `kanban_attach` 回调：workspace 路径（相对路径与 `/workspace/...` 抽象路径按 resolve_workspace 基准解析，适配 worktree 隔离）+ HTTPS URL（SSRF guard）→ files vault + task attachment_ids | ✅ |
| `decompose/` | ✅ 子包 | 分解域（聚合出口见其 `__init__.py`） | - |
| ├─ `decomposer.py` | ✅ 核心 | PlatformTaskDecomposer（`load_platform_llm` + WebUI config） | ✅ |
| └─ `orchestrator.py` | ✅ 核心 | TRIAGE→子任务图编排；子任务继承父任务 `source_chat_id`、`model_override` 与 `external_agent`（外部 Agent 上的任务没有 Myrm Agent 可指派，子任务不带指派人），不继承 `require_approval`（审批门禁作用于聚合交付物），也不继承 `external_permission_mode`（人放行的是这张任务，不是模型据此写出的步骤，子任务一律先询问）；子任务按 body 提取的 `completion_criteria` 走显式字段而不是 metadata_patch | ✅ |
| `specify/` | ✅ 子包 | 规范化域（聚合出口见其 `__init__.py`） | - |
| ├─ `specifier.py` | ✅ 核心 | PlatformTaskSpecifier | ✅ |
| └─ `orchestrator.py` | ✅ 核心 | TRIAGE→spec 编排（`SPECIFY_ALL_MAX_CONCURRENT`、批扫） | ✅ |
| `llm_utils.py` | ✅ 核心 | LLM 辅助工具（specify/decompose 共用） | ✅ |
| `criteria_parser.py` | ✅ 核心 | Markdown `- [ ]` checklist → `completion_criteria` semantic 数组；`parse_markdown_criteria` 提取（section 感知：仅识别 `Acceptance criteria`/`验收条件` 标题后清单，无标题 fallback 全局扫描）+ `attach_completion_criteria` 安全附加（不覆盖用户已有 criteria，纯函数不原地修改；specify/decompose apply 时使用，schema 对齐 goal_handler `_parse_im_goal_text`） | ❌ |
| `task_attachment_ids.py` | ✅ 核心 | 任务附件 ID 持久化 | ❌ |
| `task_approvals.py` | ✅ 核心 | `withdraw_task_approvals`：任务终止/归档/删除/改派/重派/重试/审核收尾时撤回绑定到该任务的 `PENDING` 审批（立即 `settle` 唤醒等待回合）；与 `ApprovalRegistry.withdraw_pending_for_task(s)` 衔接，R1 `TaskCommand` 再将其并入单一写事务 | ✅ |
| `gc.py` | ✅ 核心 | KanbanGCService 自动垃圾回收 | ✅ |

## 依赖关系

### 内部依赖
- `app/core/kanban/adapters/`：SqlAlchemyKanbanStore 持久化实现
- `app/services/event/app_event_bus`：AppEvent、AppEventType、get_event_bus（SSE 实时事件发布）
- `myrm_agent_harness/toolkits/kanban/`：KanbanDispatcher、TaskRunner Protocol、域类型、context_builder
- `myrm_agent_harness/toolkits/kanban/diagnostics`：诊断框架 DTO/Protocol/Engine
- `app/services/agent/profile_resolver`：AgentProfileResolver
- `app/services/files/attachment_settings`：`extractDocumentText` 开关
- `app/services/files/content_extraction`：PDF/Office 字节流提取
- `app/ai_agents/agents`：AgentFactory、GeneralAgentParams

### 被依赖方
- `app/api/kanban/`：HTTP 路由层调用 KanbanService、诊断引擎
- `app/services/agent/`：AgentService.delete_agent() 级联调用 clear_agent_references()
