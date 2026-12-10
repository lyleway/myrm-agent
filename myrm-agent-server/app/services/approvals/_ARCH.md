# services/approvals — 统一拦截审批流模块

## 架构概述

本模块实现跨端的统一拦截与审批决策业务层（Approval Registry）。
基于 Harness 审批中间件抛出的 `interrupt()` 中断，将审批请求落库至 `approvals` 表（ORM：`ApprovalRecord`），并广播 SSE 事件至 Web 前端；待审批记录的会话来自 IM 时，还把与通知分发器同一张的审批卡（`core/notifications/approval_card.build_approval_card`：所有者语言、按钮只给点得动的路由、不含请求载荷）发给会话对端。`outbound_draft` 不推：它只由所有者决定，所有者收到的是通知分发器的卡。
IM/渠道 ActionButton 回调由 `channels/routing/commands/router_commands/approval.py::_handle_action_button_approval` 处理：解析 `approval:{action}:{id}` → 权限校验 → `resolve_approval` 落库 → 编辑原 IM 消息 → `SessionGate.submit(resume_msg)` 恢复 Agent。`resolve_approval` 事务起始先取 SQLite 写锁（`acquire_write_lock`）再读后写，仅处理 `status == "PENDING"` 的记录，已解决的审批返回 `None`（幂等保护：并发的重复点击、`/draft` 与 TTL 清理排队等待后读到已定案状态，只有一方生效，另一方不会翻转状态；等锁最多一个 `busy_timeout`，超时才以 `database is locked` 失败；IM 点击落在已处理的审批上时，原卡片被改写为“已处理”提示，且不含可点击按钮）。Web Drawer 对 `subagent_approval` 由前端 `resumeApprovalStream` 先 resume，再由本模块 `resolve_approval` 落库；growth/无 thread_id 项仅落库不 resume。
支持通过 `expires_at` 和 Cron 定时任务进行超时审批 (TTL) 的自动降级与自动清理。清理任务（`cleanup_expired_approvals`）只把过期记录定案（`TIMEOUT`；`auto_send` 的被扣留回复为 `APPROVED`）并刷新所涉聊天的运行摘要待审批计数（没有运行的聊天靠计数归零回到空闲），不唤醒 Agent；挂起 Agent 的超时恢复由 harness `ApprovalTimeoutScheduler` 在计时器到点时完成（自动拒绝并恢复，与手动处理通过 `resolve_if_first` 幂等竞争）。

**External Agent Permission（外部 Agent 逐条权限审批）**：`action_type == "external_agent_permission"` 的审批项是外部 Agent（`safe` 模式）要读写文件、执行命令、联网时向人发出的权限请求，由 `services/external_agents/permission_broker.py` 创建，无 `thread_id`（不涉及 LangGraph 恢复）。等它的不是被挂起的 Agent，而是同一进程里正在流式输出的委托回合：`external_agent_permission.PendingPermissionAnswers` 按审批 ID 保存每个回合等待的 future，`ApprovalRegistry.resolve_approval` 与 `cleanup_expired_approvals` 在状态提交后 `settle` 它并广播 `APPROVAL_RESOLVED`（`action: decided` / `expired`），所以 WebUI、IM 按钮、批量三个入口都不需要知道外部 Agent 的存在；回合先结束的请求由 `withdraw`（`CANCELLED` / `TIMEOUT`）关闭并广播 `withdrawn`，上一个服务进程遗留的请求在启动时由 `withdraw_pending_of_type` 一并关闭（回合随进程消亡，没有人会收到答复）。拒绝时人写的理由（`comment`）保存在载荷的 `decision_note` 里（最多 1 000 字符）并作为拒绝理由交还给 Agent；批准时的备注不转交。三个入口对该类型都在 `resolve_approval` 之后直接返回（不恢复任何 Agent 运行、不发「空闲」状态，聊天仍在运行）；批量批准里 `execute` / `delete` / `move`（severity `high`）与破坏性命令走既有的高危二次确认。**常驻规则的提议与授予**：聊天里的请求若可以被规则覆盖且整体展示给了人，broker 在载荷里放 `rule_offer`（`kind` / `label` / `ttl_seconds`）；人批准时选了「始终允许」且连接受信（路由 `takes_rule_offer`），`resolve_approval(remember=True)` 才在提议存在、状态为 `APPROVED` 的记录上写 `rule_granted`；`edited_payload` 里的 `rule_offer` / `rule_granted` 一律剥掉（授予不能被伪造或预先放进去）；broker 读回 `rule_granted(record)` 后才把候选存成规则。批量批准、IM 按钮与文字回答都不带 `remember`，所以不会创建规则。

**Outbound Draft Review（Channel HITL）**：`action_type == "outbound_draft"` 的审批项用于 Channel 消息草稿审核。当 Topic 配置 `replyMode: "draft_review"` 时，Agent 的 Channel 回复被整条拦截为 ApprovalRecord 而非直接发送：`payload.outbound` 是回复的完整快照（附件、按钮、线程等，不含正文），`payload.draft_content` 是可编辑正文且为正文的唯一来源；审批无法创建时回复一并不发送（fail-closed，审核承诺“未经批准不外发”）。审批通过后按快照原样发出（附件随行），拒绝或超时丢弃时释放快照中的临时附件。超时行为由 `draft_timeout_action` 控制（`auto_send` 或 `auto_reject`）。此类审批无 `thread_id`（不涉及 LangGraph 恢复）。所有定案入口（WebUI、IM 按钮、`/draft` 命令、批量、TTL 清理）统一收口于 `ApprovalRegistry`：状态提交后调用 `outbound_draft.finalize_outbound_draft`——通过则发送（发不出去时以错误 toast / IM 通知 / 通知中心告知 owner，因为“批准”等于向对方承诺了回复），拒绝或超时则释放临时附件；无论哪种结果，都会关闭路由器扣留回复时留在发送方会话里的“待审核”占位消息（`payload.placeholder_id`）。调用方（WebUI router、IM 按钮 handler、`/draft` handler）只负责各自的响应与卡片更新，发送与释放都在这里收口。

Growth drafts（`skill_draft` / `skill_patch` / `semantic_memory`）统一存储于 `ApprovalRecord`，但 **无 `thread_id` 的后台 growth 项不进 `GET /approvals` 全局 recovery 列表**（走 `/skills/drafts` + Agent 洞察 tab）；**有 `thread_id` 的 inline HITL** 仍走本模块与全局 Drawer。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `registry.py` | 核心 | 拦截审批流注册、多端推送 (SSE + Channels)、`list_pending` 过滤后台 growth draft、`list_pending_growth`（背景 growth 去重/上限 SSOT）、`find_pending_outbound_drafts`（按审批 ID 前缀查找待审核的被扣留回复，只返回 outbound_draft、最多 2 条，供 `/draft` 命令）、`resolve_approval`（可带 `comment`：外部 Agent 权限请求的拒绝理由；可带 `remember`：人采纳该请求提议的常驻规则；外部权限记录决定后的 payload 由 `settled_payload` 定，其余类型只把 `edited_payload` 并进去）与 `cleanup_expired_approvals` 事务起始先取 SQLite 写锁（并发定案只有一方生效，另一方读到已定案状态），外部 Agent 权限请求在状态提交后 `settle` 等待它的回合并广播 `APPROVAL_RESOLVED`；`withdraw` / `withdraw_pending_of_type`（关闭没人决定、背后请求已经结束的待审批并广播，同样先取写锁）；并在 outbound_draft 状态提交后（会话释放之后）调用 `finalize_outbound_draft`（定案的唯一收口；TTL 清理对多条草稿并发收尾）；create/resolve 与 TTL 清理后 `_sync_copilot_pending` 刷新 RunDigest 待审批计数（清理对所涉聊天各刷新一次）；`resolve_pending_browser_takeover_for_chat`（续跑时结算滞留的浏览器接管审批）逐条走 `resolve_approval`，与其他定案一样先取写锁、一样刷新计数；`count_pending_for_chat`（运行摘要、新回合的待审批闸门与卡住提醒共用的待审批计数）、`list_pending` 与 `list_pending_growth` 共用同一条后台成长判定 | ✅ |
| `external_agent_permission.py` | 核心 | 注册表与等待回合之间的连接：`ACTION_TYPE`、`PendingPermissionAnswers`（`expect` 登记并返回 future、`forget`、`settle(record)` 把已定案记录的裁决交给等待者并返回有无等待者、`waiting_count`）、进程级实例 `pending_permission_answers`、`verdict_of(status, note)`（只有 `APPROVED` 放行；`TIMEOUT` 说无人应答；拒绝带 `decision_note`）、`note_of`、`NO_ANSWER_MESSAGE`、`DECISION_NOTE_KEY` / `DECISION_NOTE_CHARS`、常驻规则的载荷键 `RULE_OFFER_KEY`（broker 放入的提议）/ `RULE_GRANTED_KEY`（批准时人采纳提议的记号）与 `rule_granted(record)`（读回已决定的记录有没有这个记号，记录缺失或值不是 `true` 按没有）、`settled_payload(payload, edited, comment=, grant=)`（外部权限请求被人决定后的 payload：编辑并进去但写不进 `rule_offer` / `rule_granted`，理由去空白并截到 `DECISION_NOTE_CHARS`，只有记录带 `rule_offer` 且 `grant` 为真才记 `rule_granted`；返回新字典，不改入参）。决定可能来自另一个线程上处理的请求，所以用 `call_soon_threadsafe` 回到回合所在的循环 | ✅ |
| `chat_peer_card.py` | 核心 | `push_approval_card_to_chat_peer(record, chat_id)`：IM 会话的审批请求被创建时，把与通知分发器同一张的审批卡（所有者语言、按钮只给点得动的路由、只含身份 / 级别 / 原因、不含载荷）推给会话对端；网页聊天没有对端，什么也不发；尽力而为、永不抛出 | ✅ |
| `outbound_draft.py` | 核心 | 被扣留回复（`outbound_draft`）定案后的唯一收尾：`finalize_outbound_draft()`（发送或释放 + 关闭发送方占位消息 + 发送失败告知 owner；永不抛出，因为决定已落库）、`send_outbound_draft_payload()` / `discard_outbound_draft_payload()`（由整条回复快照重建与释放临时附件）、`draft_code()` / `DRAFT_CODE_MIN_CHARS`（被扣留回复在聊天里的短码：审核请求打印审批 ID 前 8 位，`/draft` 接受 6 位及以上） | ✅ |
| `connector_binding.py` | 核心 | 连接器账号绑定：`ConnectorAccountBinding`（issuer + 账号指纹 + 代数）、`bind_approval_to_connector`（把绑定作为元数据附在审批 payload 上，不建新表）、`should_invalidate`（指纹不同或连接重建过代 → 审批已过期）、`invalidate_pending_for_account`（连接器换号/断连时作废绑定了旧账号的待审批，返回作废 ID 列表，调用方逐条按拒绝定案并给出理由；未绑定的审批不受账号变化影响） | ✅ |
| `draft_first_tier.py` | 核心 | 草稿先行层：`should_stage_outbound`（已注册第三方可见工具的发送在配置开启 `draft_first_channels` 的渠道必须暂存）、`stage_tool_send_as_draft`（以 `outbound_draft` 类型建审批替代直接派发，payload 带 `origin: "tool_send"` 区分工具类暂存与渠道回复）、`DraftFirstTierError`（工具包装层交回模型的信号：内容安全，只待 owner 放行，附 draft_code）；入队即审阅——五端决策面与 `finalize_outbound_draft` 收尾原样复用，不双问；无人值守任务不进队 | ✅ |
| `waiting_view.py` | 核心 | 统一 Waiting 视图与原子取消：`list_waiting`（三类待定源——暂存草稿、在途投递、已触发计时器——的只读聚合，不写任何存储）、`cancel_outbound`（CAS 取消：`cancel_fn` 只在记录仍处提交前阶段时取胜，胜负二态互斥返回 `CANCELLED` / `ALREADY_SENT_LOST_RACE`）；取消只作用于投递队列与暂存草稿，计时器在此视图只读（其取消走计时器调度器） | ✅ |
## `list_pending` / `list_pending_growth` / `count_pending_for_chat` 契约

- **`list_pending` 包含**：工具 HITL、`thread_id` 非空的 inline `skill_draft` 等需全局 Drawer recovery 的项。
- **`list_pending` 排除**：`action_type ∈ growth/constants.py::GROWTH_ACTION_TYPES` 且 `thread_id` 为空（Agent Draft Inbox / `/skills/drafts`）。这条判定的 Python 形式是 `growth/constants.py::is_background_growth_approval`（创建审批时据此分流 SSE），SQL 形式是 `ApprovalRegistry._BACKGROUND_GROWTH`（下面三个查询共用），改规则时两处一起改。
- **`count_pending_for_chat`**：该聊天 PENDING 且不属于上述后台 growth 的数量，与 `list_pending` 用同一条判定，所以状态条上的数、新回合闸门与全局列表不会各算各的。
- **`list_pending_growth`**：仅返回 PENDING 后台 growth drafts（与 `list_pending` 互补），供 `draft_notification.persist_skill_draft_record` 做去重抑制与 pending 上限检查；避免 `list_pending` 的过滤导致重复提案无限堆积。
- **SSE**：后台 growth 创建时（`PENDING` 或非 `PENDING`）一律不广播 `APPROVAL_REQUIRED` / `SKILL_GROWTH_UPDATED`（由 `draft_notification` 统一发 `NEW_SKILL_DRAFT` / `SKILL_GROWTH_UPDATED`，避免双发）。

## 模块依赖

- `app.database.models.approval` -> 访问 `ApprovalRecord` 存储拦截任务。
- `app.database.factory` -> `acquire_write_lock`：定案（读后写）事务起始先取 SQLite 写锁。
- `app.services.event.app_event_bus` -> `ServerEventBus` 下发 SSE 实时通信唤醒 Web/Desktop 卡片。
- `app.core.notifications.approval_card` / `app.core.channel_bridge`（网关、`resolve_user_locale`）-> 审批卡由 `chat_peer_card` 推给会话 IM 对端。
- `myrm_agent_harness.toolkits.acp.types.PermissionVerdict` -> `external_agent_permission` 的裁决类型（harness 不依赖业务层，业务层把审批决定翻译成它）。
- `myrm_agent_harness.agent.types` -> 使用 `Command` 恢复挂起的 Agent State。
