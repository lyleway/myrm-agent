# chat 服务模块


---

## 架构概述

聊天业务域。提供聊天会话和消息的 CRUD 操作，包含分页、搜索、自动标题生成、工作空间清理联动和无损上下文压缩、智能会话专注与刷新 (Focus & Flush)。
消息写入统一使用增量追加模式（`append_message`），后端是消息的权威数据源。
Conversation Recall 通过会话摘要索引、消息段 SQLite/FTS5 索引与 `compacted_summary`，为 Agent 提供精确历史会话证据而不在检索路径调用 LLM。

**Mixin 组合模式**：`ChatService` 通过 Python Mixin 组合模式，各域方法定义在独立文件中（每个 < 410 行），ChatService 作为统一入口。消费者使用单一 import 路径。

**会话**：`ChatService` 所有写相关方法内部自动通过 `async with UnitOfWork() as uow:` 管理数据库会话与事务。Chat/Message 主表是权威数据源，先完成提交；Conversation Recall 属于可重建的派生索引，在主表提交后以有界 best-effort 方式追加，失败或超时由启动 `bootstrap_missing` 回填。这样索引锁或 FTS 故障不会阻塞用户消息对后续请求可见。

**智能会话专注与刷新 (Focus & Flush)**：在不销毁底层沙箱环境（进程、依赖、文件系统）的前提下，通过数据库层面的**软删除** (`soft_delete_all_messages_for_chat`) 来清空当前会话的 LLM 上下文，同时清除 `compacted_summary` 与 ConversationRecall，并删掉工作区里的计划文件（计划属于被清空的会话，文件却在被保留的工作区里；有回合在跑时文件留给那一回合，见 `chat_todo_sync.py`）。实现零上下文重新出发，大幅节省 Token 并提升模型专注度。

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `chat_service.py` | ✅ 核心 | ChatService 门面类，通过 Mixin 组合各域方法 | ✅ |
| `_base.py` | ✅ 基础 | `_ChatRepositoryPort` 协议 + `_ChatServiceBase` 基类（`_cr()` 访问器） | ✅ |
| `chat_crud.py` | ✅ 核心 | `_ChatCrudMixin`: Chat CRUD（`create_or_update_chat` 对已有会话整体替换消息，替换前读 `branch_has_plan`、提交后对账计划文件，新建会话不碰文件）、session flush（消息、摘要、检查点、外部 Agent 会话与计划文件一并清空）、Pinned Threads (pin/unpin/reorder, max 9)、`ensure_default_workspace_dir`、`ensure_chat_source`（web→cron 打标并同步 recall 索引 source）；`update_chat_title` 起手取写锁（网页端自动保存与 IM 标题生成都不重试，读后写被并发提交挤掉会让聊天停在占位标题） | ✅ |
| `chat_deletion.py` | ✅ 核心 | `_ChatDeletionMixin`: 会话删除生命周期——软删除回收站 (trash/restore/permanent-delete/empty/batch-delete/orphan-empty-session purge)；permanent-delete/empty 将只读预读剥离独立短事务，写事务升级 `BEGIN IMMEDIATE` 防并发 snapshot 冲突；会话结束后的状态拆除（checkpoint、会话级授权、运行时缓存、记忆级联、会话工作空间与产物）统一委托 `chat_disposal`，永久删除只作用于回收站内的会话（过期的回收站视图不会清空已被恢复会话的消息与 `chat_bound_rows` 行） | ✅ |
| `chat_channel.py` | ✅ 核心 | `_ChatChannelMixin`: 渠道聊天解析与创建（`get_channel_chat_by_key`、`get_or_create_channel_chat`：命中且无需改绑只读不写，创建与改绑起手取写锁并在锁内回读，同键并发创建收敛到一个聊天、别人握锁时排队而不是以 `database is locked` 失败，唯一索引 `uq_chat_channel_session` 兜底；调用方不得持有已写入的事务，否则要等调用方放锁） | ✅ |
| `chat_disposal.py` | ✅ 核心 | 会话结束后的拆除步骤单一定义：`clear_conversation_state`（先让停着的澄清卡退役（`release_parked_hitl`），再清 LangGraph checkpoint 线程 + 会话级时效授权 + 拒绝熔断计数——授权与计数按网页聊天回合记录时用的会话键 `chat_session_id(chat_id)` 清，不是裸 chat id；checkpoint 清不干净只返回 False，授权照清）、`reset_external_agent_sessions`（焦点刷新专用：只停该 chat 的外部 Agent 池，让内存里的 CLI 会话 id 失效，不动执行缓存与沙箱；落库的会话 id 由刷新事务置空）、`clear_runtime_caches`（停着的卡（`release_parked_hitl`：认领仲裁键并丢弃停着的收集器，旧卡的计时器不再续跑已删除的聊天）、外部 Agent 运行时池、执行缓存、该聊天的后台 shell 作业（`_end_background_jobs`：按会话键 `chat_session_id(chat_id)` 调 harness `kill_session_jobs`，结束运行中的作业与已结束但进程组里仍留有进程的作业；注册表失败只记日志、不挡后面的步骤；聊天「停止」不结束作业，删除聊天（含软删除）才结束，焦点刷新也不结束）、ephemeral delta、自适应唤醒的预算与停止标记；ephemeral delta 的 SQLite 清理在工作线程里等写锁，因为持锁的协程要靠事件循环才能放锁）、`remove_chat_event_log`（事件日志文件，含每轮完整提示词与工具结果；放在运行时停止之后）、`clear_extract_retry_queue`、`forget_chat_memories`（记忆级联删除 + 重试队列）、`remove_chat_files`（存储工作空间与 ArtifactVault 对象一次批量清理，`cleanup_chat_workspaces` 失败只记录，留给后续清扫；回收前记下存在的沙箱，回收后仍有留存会话在用它的（分叉共享父沙箱）把清单写回该文件夹（`_realign_recycled_sandboxes`，留存会话按 `workspace_dir` 查，回收站里的也算，写失败只记日志）；再逐个会话调用 harness `remove_session_context` 清除共享上下文根里的会话目录与文件访问记录——分支书签、置顶清单不在会话工作空间内，只有这一步够得着；目录名是 id 的有损映射，而书签与置顶清单按原始 id 寻址，只有 id 与其映射相同的会话才删目录（连同同映射的其他会话放在里面的文件），其余（如 `a:b` 与 `a_b` 共用一个映射目录）不删目录、只删自己的访问记录，`a:b` 自己的书签与置顶清单留在按原始 id 命名的目录里，每日保留期清扫只清过期文件与空目录、清不掉它们，名为 `system`（宿主状态）与 `default`（无键 id 的共用目录）的会话什么都不删；单个会话失败只记录、不影响下一个）、`remove_chat_worktrees`（会话的 git worktree：未提交的改动先提交到它的分支再删目录，存不下的目录留给启动清扫；失败只记录）、`dispose_permanently_deleted_chats`（先停生产者再抹状态）。永久删除、清空回收站与两个自动清除经 `dispose_permanently_deleted_chats` 走全部步骤，焦点刷新、软删除与安全清空只组合适用的步骤，每一步 fail-open | ✅ |
| `chat_bound_rows.py` | ✅ 核心 | 只存聊天 id、没有外键指向 `chats` 的表的单一清单 `CHAT_BOUND_TABLES`（widget_kv / approvals / commitments / fission_task_records）与 `delete_trashed_chat_bound_rows`（每条 DELETE 自带回收站判断，过期的 id 列表不会误删已恢复会话的数据，500 个 id 一批）；永久删除、清空回收站、安全清空与网页无痕会话的归档 scrub（`instance_archive/table_policy.py`）共用这一份，遗留行会把已删对话的内容经主动承诺带进其它会话；守卫测试 `tests/services/chat/test_chat_bound_rows.py` 对完整 schema 校验：含聊天列的表要么在清单里，要么在带理由的例外表里 | ✅ |
| `chat_retention.py` | ✅ 核心 | 时间型永久删除策略：回收站超过 30 天（`purge_expired_trash`）与无痕会话空闲超过 1 小时（`purge_idle_incognito_chats`：只取 `source == "web"` 的会话——外部转录借用无痕标记只为不进侧边栏，且其同步水位不会重新导入被清掉的内容；有回合在跑的会话顺延到下一轮）；同一轮里 `purge_incognito_uploads` 删除无痕会话绑定的上传（被清除会话的立即删，会话行始终不存在且创建超过 `INCOGNITO_UPLOAD_ORPHAN_GRACE`=24 小时的清扫，只看 UPLOAD；存储失败只记 warning，不影响会话清除，剩余由下一轮再选中；规则见 `core/storage/_ARCH.md`）；只决定哪些会话到期，会话删除委托 `ChatService`，与手动永久删除走同一套拆除 | ✅ |
| `chat_message.py` | ✅ 核心 | `_ChatMessageMixin`: 消息追加（超大 user 消息由 `_park_user_text` 存为聊天工作区 `.myrm/pastes/` 下的文件：库里只留预览与路径指针，`extra_data.spillover` 记相对工作区的 path/大小/sha256/预览，库里存的占位块与回合里代理读到的那一份字节一致；带附件的消息其 `extra_data.original_query` 里的文本一并换成指针，历史回放不含全文；写文件在工作线程里做，写不了时整条消息原样留在库里；`append_message(spill_workspace=)` 由调用方指定落点，缺省取该 chat 智能体运行的工作区（`find_chat_workspace_root`），因此智能体文件工具读得到；`last_message`/`first_message`/`title` 与会话召回索引取预览而不是指针；没有工作区可放文件时消息原样留在库里）、分页查询、assistant 消息持久化（持久化后联动用量同步与记忆影响账本投影）；`ensure_chat_and_append_user_message(mark_read=True)` 仅由人工发送路径传入，同事务把 `last_read_at` 盖为用户在场时刻（`datetime.utcnow()`，与 `Message.created_at` 同时钟域；幂等重试早退不盖章），系统注入（wakeup）保持默认 `False`；后台完成通知行（`is_wakeup_notice`）不写 `last_message`/`first_message`/`title`（会话列表预览与标题只来自人说的话），只刷新 `updated_at` | ✅ |
| `catchup_brief.py` | ✅ 核心 | Catchup 收件箱的纯函数投影：`extract_catchup_brief` 把未读消息与 progress steps 压成有界 `CatchupBrief`（提示/回复预览、改动文件、工具计数、`needs_from_user` 编码 approval/error/question；wakeup 系统行不算用户提示）；状态与需求为封闭词表，由前端本地化 | ✅ |
| `chat_usage_sync.py` | ✅ 核心 | `sync_chat_usage` + `ChatUsageCache` 实例：assistant 消息落库及轮次突变（retry/undo/truncate/rewind/regenerate/switch_sibling）后聚合该 chat 全部 active 消息 extra_data 的 `tokenEconomics` 快照，覆盖式写 `Chat.total_calls/total_tokens/total_usd`；进程内 TTL 缓存按「最后聚合消息 id」校验防重复全量聚合且不漏最新消息；源为 DB 消息级数据，不依赖 event-log 文件 | ✅ |
| `chat_memory_events.py` | ✅ 辅助 | 将 assistant 消息的 `citedMemoryRefs` / `memoryRetrievalTraces` 投影为记忆操作账本事件（`record_memory_influence_event`），消息持久化的有界 best-effort 副作用 | ✅ |
| `chat_history.py` | ✅ 核心 | `_ChatHistoryMixin`: Web/Channel 历史加载（含 compaction summary 注入）、FTS5 搜索（FTS 表达式之外把键入文本一并交给仓储，FTS 无命中时仓储按键入文本做子串回退；命中的 `sent_at` 一律带偏移输出（库里存的是不带偏移的 UTC，客户端会把不带偏移的时间当作本地时间读，所以缺偏移时按 UTC 补上）；查询失败时返回空结果，WARNING 只记错误本身，键入文本不进日志） | ✅ |
| `turn_outline_service.py` | ✅ 辅助 | `TurnOutlineProjectionService`: 将会话消息折叠为轮次大纲投影（`TurnOutlineItem`），供聊天详情与 `GET /chats/{chat_id}/outline` 导航轨使用；转存的超长粘贴按预览列出，不显示指针 XML；后台完成通知行（`is_wakeup_notice`）不开新轮次 | ✅ |
| `chat_turn.py` | [Pass] 核心 | `_ChatTurnMixin`: 重试/撤销/截断/rewind/重新生成、兄弟消息切换；rewind 支持 `scope=conversation/both`（both 联动文件 revert 与异常自愈补偿，conversation-only 联动孤儿快照清理，文件侧步骤在 `rewind_files.py`）；rewind 从头到尾占住该聊天（`hold_session_for_continuity`）：先预留会话的入口（用户消息、目标续跑、审批超时后的恢复、重启后的重放、唤醒回合）在占着期间起不来；轮次占着、IM 回合在跑（`chat_busy` 探针）或网关排空时返回 `SESSION_BUSY`；不预留会话的入口（语音实时、OpenAI 兼容、语音桥）与占着期间才开始的 IM 回合不被拦；rewind 只删它第一步查到的那批行（锚点及其之后的所有行，含不活跃的兄弟行：`message_ids_from` + `delete_messages_after(only_ids=…)`），文件还原只覆盖其中的活跃行，期间别处写入的行（IM 回复、后台任务完成通知）既不被还原也不被删；所有改写历史的事务（重试、撤销、截断、重新生成、兄弟切换、rewind 的删除步）起手取写锁（`UnitOfWork(write=True)`：读与写之间别的写入方提交，不会让写入以 `database is locked` 失败），并在同一事务里调用 `settle_compaction_after_history_change` 结算 compaction 摘要（摘要写于变更点之后就清空，更早的保留；删了行时重建召回索引），任何读者都看不到与消息不一致的摘要；必须取锁的是压缩耗尽后的自动撤销（失败只记日志）与已还原文件的回退（前一步不可逆），其余入口失败时 HTTP 报错、IM `/retry`·`/undo` 回复失败文字、用户可重发（取锁判据见 `database/_ARCH.md` 的 WAL 并发调优）；撤销/重试/截断后重算会话列表预览时跳过后台完成通知行；分支突变后：撤销/重试/截断/回退立即清空该会话的 checkpoint 线程（`invalidate_chat_checkpoint`），重新生成与兄弟切换不清线程、由 `history_sync_token` 失配使下一轮重建；`Chat.total_*` 用量重算 + `_sync_todos_for_active_branch` 让工作区的计划清单对齐留下的分支（每个入口在改历史之前先经 `_branch_had_plan` 问分支有没有计划，改完后带着答案同步：分支折叠出非空计划就写文件，改前有计划或会话已空而改后没有就删文件，改前分支就没有计划则保留）；一次什么也没删的 rewind 一律经 `RewindResult.refused(...)` 返回 | [Pass] |
| `rewind_files.py` | ✅ 核心 | rewind 里碰工作区文件与快照状态的四步（模块级函数，由 `chat_turn.py` 的 rewind 按需调用）：`snapshot_pre_rewind`（带文件还原的 rewind 先取体系 B `PRE_ROLLBACK` 工作区快照作为可撤销保护点，取不到只记警告、不挡 rewind）、`restore_pre_rewind_snapshot`（文件还原抛错时用该快照恢复工作区）、`revert_files_for_messages`（按消息从新到旧还原体系 A 的回合快照，因为后面的消息会再次改写前面消息改过的文件；有还原时通知智能体；返回去重后的文件、告警与跳过的文件）、`cleanup_orphan_snapshots`（只回退对话时清掉被删消息的快照状态，免得下次查文件变更时又从磁盘水合回来） | ✅ |
| `chat_title.py` | ✅ 核心 | 独立聊天标题生成服务：支持轻量模型自动总结、多级容灾降级调用与智能 Snippet 后备提取；截断到提示窗口前先按隐私策略脱敏（避免跨截断点的敏感串半截泄漏） | ✅ |
| `chat_compaction.py` | ✅ 核心 | `_ChatCompactionMixin`: compaction summary 更新、后台 drain 调度与 LLM 离线摘要（跟随真实模型窗口；摘要经共用的 `do_persist_to_db` 写回并先提交，再归档显著工具结果——落库会重建召回索引、会清掉先前的归档；摘要截在闸门所见最新行之前的最后一条活跃消息（会话已被 Flush 清空则不调模型），期间该边界被删除或被停用则丢弃该摘要；累计节省按 `compact_chat` 的口径计（旧摘要与其后消息，不重复计旧摘要已覆盖的行）；送给摘要模型的内容由 harness 出站闸门按隐私策略脱敏，库内消息与召回归档保持原文） | ✅ |
| `chat_helpers.py` | ✅ 辅助 | 用于内部解耦的通用 DTO 和静态辅助函数（如消息过滤、Snippet清理：`_sanitize_snippet` 只给界面，转义并保留 `<mark>`；模型读的是召回行的纯文本 `window`，不经它，转义会把引号包着的凭据变成实体而躲过脱敏；`strip_reasoning_tags` 去掉推理标签）；`WAKEUP_MESSAGE_ID_PREFIX` 标识系统注入的 wakeup 用户行，`is_wakeup_notice`（`extra_data` 里的 `wakeup_notice` 标记）是「这条用户行是系统写的后台完成通知、不是用户说的话」的唯一判定，轮次大纲、分享页、导出据此跳过；`SPILLOVER_EXTRA_KEY` 约定转存粘贴在 `extra_data` 里的键；`shown_user_text`（列表、轮次大纲展示预览）与 `exported_user_text`（导出、分享页：预览 + 字数说明，不暴露占位块与工作区路径）；`RewindResult` 是回退的结果，`RewindResult.refused(error, …)` 构造「什么也没删」的那一种。 | ✅ |
| `usage_cache.py` | ✅ 辅助 | `ChatUsageCache`: 进程内 TTL 缓存（默认 5s，key=chat_id），携带「最后聚合 assistant 消息 id」，同一会话连续消息落库/连续突变防抖；last_message_id 变化（新消息或 sibling 切换）强制重算 | ✅ |
| `compact_service.py` | ✅ 核心 | 无损上下文压缩 **facade**（实现见 `compact/` 子包，包外调用方一律经它导入）；导出 `compact_chat` / `CompactResult` / `CompactReason` / idle estimate / cooldown / anti-thrash 接线 / `do_persist_to_db`（所有压缩写入者共用的落库入口）/ `tokens_replaced_by_summary`（累计节省统计口径）/ `settle_compaction_after_history_change`（改写历史后的摘要结算） | ✅ |
| `compact/` | ✅ 核心 | 压缩子模块：`service.py`（compact_chat）、`persist.py`、`history_change.py`（改写历史后的摘要结算）、`idle_estimate.py`、`message_io.py`、`summarize_guard.py`、`llm_config.py`、`archive.py` | ✅ |
| `stale_compact_gate.py` | ✅ 核心 | Pre-reply idle stale compaction gate（`engine_params.idle_compact_after_seconds`，默认 0；idle 锚点=本回合之前的最后一条消息时间（Web 回合先提交自己的用户行再进门禁，`turn_message_id` 把这一行排除在外，否则任何聊天都像刚活跃过、门禁永远判不到空闲；Channel 在入站消息落库之前调用，不传）；**idle predicate：tokens>floor only（无 min_messages）**；request-level token floor（summary+tail+overhead）；gate 向 `compact_chat` 传递 `request_tokens_for_guard` 与 anti-thrash 同口径；**compression failure cooldown** + **anti-thrash**；**模型窗口不可用 fail-closed**；Web 经 `pre_reply_compact_sse` 发 `active` 与一个收尾 phase 的 SSE；Channel 入站前 best-effort 调用） | ✅ |
| `conversation_search_service.py` | ✅ 核心 | Agent 历史会话召回服务；FTS5 召回（候选取数在此，scope 与可见性过滤在仓储 SQL 层，命中的构造与打分交 `conversation_search_hits.py`）、索引覆盖度元数据注入、`expand_message_id` 窗口、source refs、CJK 两档平滑降级（CjkFtsQueryPlanner）；FTS 无命中时按模型键入的查询做子串回退（规划出的查询是词元表达式，不是原文），只随第一档规划查询执行一次，后续档只放宽 FTS 表达式、不重复扫表（`test_search_typed_text.py` 钉住）；交给模型的 snippet 取召回行的 `window`（存储原文的纯文本，不做 HTML 转义；用户自己写的 `<mark>` 原样保留，FTS 高亮是仓储层的非字符标记，不会与它混淆），FTS 命中的窗口在排名与 `min_score` 过滤之后交 `conversation_search_snippet.py` 重建，界面用的 `source_ref.snippet` 仍转义并带高亮；`test_conversation_search_service.py` 钉住两者的分工，`test_conversation_search_redaction.py` 钉住用户写的标签原样读回 | ✅ |
| `conversation_search_hits.py` | ✅ 核心 | 会话召回命中的构造与打分，只读召回行、不碰数据库。`fts_hit` 把 BM25 rank（经 `relevance_from_rank` 转为越强越高的相关度）与名次、同 agent 加成、`source_interaction_boost`（cron 降权、交互式来源加权）加权成分数，不看时间（相关度会饱和而时间不会，加一项时间会让较新的弱匹配压过较旧的强匹配）；`rank_fts_hits` 以确定性 RRF 融合后把名次归一化到 [0, 1] 供 `min_score` 过滤；`recent_hit` 按列表位置打分；命中的 `snippet` 是召回行的 `window`，`source_ref.snippet` 则转义并带高亮；命中的 `updated_at` 是它所指消息的发送时间（检索命中是命中的那条消息，列表命中是会话的最后一条消息），`created_at` 是会话创建时间，工具把前者写进命中头（请求带时区时按该时区写，否则按 UTC 写）；界面来源卡片只带 `updated_at`；`test_conversation_search_ranking.py` 钉住排序、打分与降权数值，`test_conversation_recall_times.py` 钉住检索命中、最近命中、管理列表、`@chat:` 候选与健康摘要读出的时间、命中头按请求时区写时间、UTC 写不下的时间只让所在命中没有时间而不拖垮检索，以及打分不看时间，`test_conversation_search_service.py` 钉住两种 snippet 的分工 | ✅ |
| `conversation_search_snippet.py` | ✅ 辅助 | 召回命中窗口的脱敏层。`redact_hit_windows` 对每个入选命中取 FTS 窗口所在的存储原文（先看内存里的摘要与标题，再经 `fetch_window_context` 依次查消息片段、整段对话文本、列表用的最新消息），窗口前后各取 8000 字符整段脱敏，再读出模型可见的片段；`redacted_window` 从两端对齐（窗口之前、之后的文本分别脱敏，窗口取两者之间），一端落在遮蔽区内时由另一端加原始窗口长度定位（遮蔽缩短了窗口时会多带一点相邻文本；前端对齐而后端对不齐时，还要核对从窗口起点往后的文本单独脱敏后与整段脱敏结果的尾部一致，因为被切开的密钥块会从头标记遮到文本结尾，读起来像整个密钥块遮蔽的开头），两端都落在遮蔽区内（窗口整个在密钥块里）、或窗口在存储原文里找不到（含存储文本自带高亮标记字符、会话在排名之后被排除出召回）时片段置空，不会把未脱敏的切片交出去；推理标签在脱敏之后去除；`test_conversation_search_snippet_window.py`（逐个窗口位置扫描）与 `test_conversation_search_redaction.py`（真实服务栈）钉住 | ✅ |
| `conversation_recall_query.py` | ✅ 辅助 | Conversation Recall 查询规划；精确 FTS 优先，结合 CjkFtsQueryPlanner 两档平滑降级（strict / relaxed），在结果不足时提供无 LLM 的本地 OR/term 宽召回兜底并透出 is_relaxed；含标点的 ASCII 词合成一个短语，规划出的每条查询都是 FTS5 能解析的表达式（`tests/unit/test_conversation_recall_cjk_query.py` 在真实 FTS5 表上核对）。 | ✅ |
| `conversation_recall_index_service.py` | ✅ 核心 | Conversation Recall 索引生命周期服务；统一回填（**startup `bootstrap_missing`**）、重建、增量追加、排除/恢复、删除、健康检查、管理列表、**GUI `@chat:` `search_citable_chats` SSOT**（列出的会话与模型的会话检索遵守同一个可见性条件：没被排除、不是网页无痕会话，条件来自仓储的 `filter_sql`，服务层不做第二道过滤；范围按 `scope="all"` 读，不受 agent 或来源限制；FTS 无命中时按键入文本做子串回退）。 | ✅ |
| `salient_tool_archive_service.py` | ✅ 核心 | 显著工具原话与报错归档服务；在长会话压缩前按显著度评分（非零退出码、错误标记、高危关键词）提炼工具原话与报错，以单行 `Tool[name] cmd=… exit=N` 头加输出片段存入 Conversation Recall 索引。 | ✅ |
| `session_continuity_service.py` | ✅ 核心 | truncate/undo/retry/rewind 后 `invalidate_chat_checkpoint` 先让该会话停着的澄清卡退役（`release_parked_hitl`，不论线程清得掉与否），再清空 LangGraph checkpoint 线程（fail-closed，下一轮由存储的历史重建）；rewind 成功后 pause active Goal（rewind 占着聊天，没有先预留会话的回合在跑，目标经 `GoalRegistry.resolve_provider` 读存储里的）；`hold_session_for_continuity` 在历史分几步改写期间占住该聊天（先问 `chat_busy` 探针有没有 IM 回合在跑，再经 `turn_lease.hold_chat` 占网关会话，不带消息 id 与取消令牌；轮次占着、IM 回合在跑或网关排空时抛 `SessionBusyError`；退出时只放掉仍是预留态的占用，已被流接管的归流自己放）；`is_chat_in_use(chat_id)` 只问不占：有 IM 回合在跑（`chat_busy` 探针）或网关占着该会话（`turn_lease.is_chat_held`，回合或回退）就为真，给只需避开在跑回合文件的调用方用（历史改动后的计划对齐） | ✅ |
| `history_sync.py` | ✅ 核心 | 对话历史单一权威的业务半边：`decide_history_mode`（存储的 `history_sync_token` 等于「活跃分支 + 压缩摘要」的摘要才 `continue`，其余、读失败、从未记录一律 `replace`）、`commit_history_sync`（本回合的回答已落库且仍活跃才写入摘要，持写锁，不动 `updated_at`，失败只记警告）、`history_digest`（摘要含压缩摘要与活跃消息 id 的有序序列；消息正文不会原地修改，id 即身份） | ✅ |
| conversation_fork_manager.py | ✅ 核心 | 对话分支与独立验收管理（批量消息插入（消息构造在 `conversation_fork_steps.py`） + commit 后清空子会话 checkpoint 线程（子会话 `history_sync_token` 为空，首轮由存储历史重建） + Fork 关系追踪与多代 root/depth DAG 溯源（沿父链向上的走法是 `ForkLineageRepository.ancestors`，外部 Agent 会话的谱系查询共用它） + 完整 Chat 元数据继承 + `compacted_before_id` ID 映射 + fork 失败时清理孤儿 checkpoint + `acceptance_verifier` 挑剔验收 Prompt 注入与独立审计分支 + 不可变 `fork_point` 事件日志记录 + commit 后把历史里点名的长粘贴文件复制进子会话工作区） | ✅ |
| `conversation_fork_steps.py` | ✅ 辅助 | `ConversationForkManager.fork_conversation` 的各步骤：只在分支点是最后一条消息时读父会话 checkpoint、分支标题与工作区（父会话自己的目录，否则项目绑定）、消息克隆（验收分支末尾追加审计提示）、checkpoint 克隆、不可变 `fork_point` 事件追加；事务与 `get_checkpointer` 取用留在管理器里；checkpoint 读取 / 克隆与事件追加失败只记日志，不使分支失败 | ✅ |
| `conversation_fork_types.py` | ✅ 辅助 | `ConversationForkManager` 返回的三个 NamedTuple：`ForkCreateResult`（success、new_chat_id、parent_chat_id、fork_point、error）、`ForkChildInfo`（单个子分支）、`ForkInfoResponse`（含 root_chat_id 与 depth）；不依赖任何项目模块 | ✅ |
| `context_branch_fork.py` | ✅ 核心 | 从 volume snapshot bookmark 读取 jsonl 并 fork 新 chat（无 compaction 状态，对齐 GUI checkpoint branch；同样把快照里点名的长粘贴文件带进子会话工作区） | ✅ |
| `handoff.py` | ✅ 辅助 | 跨平台会话交接：将 Chat 的 channel_session_key 重绑定到目标渠道，键是目标对端此刻按请求开启的会话键（`started_session_key`，`:e=s<UTC 时间戳>`，与重置策略无关，之后的回合与命令按同一个解析器解到它），支持 UNIQUE 冲突自动解决和 pairing 验证 | ✅ |
| `share_token.py` | ✅ 辅助 | 对话分享 HMAC+TTL 无状态签名 token 创建/验证/无密码确定性重建（同 payload+exp 同 token，GUI 状态查询据此恢复分享链接，零存储原始 token） | ✅ |
| `share_renderer.py` | ✅ 辅助 | 对话分享只读 HTML 页面 SSR 渲染（Markdown 渲染走分享页共用管线 `core/security/share/share_markdown.py`（markdown-it-py，关闭原始 HTML，开 `breaks`）+ Agent 身份卡片 + 消息历史（长粘贴显示开头与字数）+ OG metadata + Dark Mode + XSS 防护；宽表格经共用管线包进 `.table-wrap`，在消息气泡内横向滚动（单元格按词换行，超长串才撑宽）；页面外壳文案（角色标签、消息数及单复数、无标题/默认智能体兜底名、页脚、`<html lang>`）按必填关键字参数 `lang` 以访客语言（中/英）输出，会话内容与用户自定义的智能体名保持原样；后台完成通知行不进入分享页；先滤掉不可读的行（非 user/assistant、后台完成通知）再取最近 `_MAX_SHARED_MESSAGES`=200 条，超出时对话上方有本地化提示「仅显示最近 N 条，共 M 条消息」，页脚数的是可读消息总数；消息时间与页脚日期一律换算成 UTC 并标「UTC」——页面不跑脚本，换不成访客时区；小号文字（时间、页脚、模型徽标、截断提示、引用块、表格表头）在浅 / 深两套主题下对比度均 ≥ 4.5，表头底色在两套主题下都与气泡底色不同；助手消息里的链接有显式的浅 / 深两套颜色（只设颜色、保留浏览器默认下划线），在气泡与表头底色上对比度均 ≥ 4.5，markdown 链接渲染成锚点而 `javascript:` 链接不渲染成锚点；消息正文、页面标题与链接预览里的凭据经 harness `redact_sensitive_text` 遮蔽（预览先遮蔽再截断，截断位置切不出半截密钥；智能体名片不遮蔽），整页在工作线程里构建，遮蔽的 CPU 开销不占事件循环，页面每次访问现算、不缓存；呈现部分由 `test_chat_share_renderer_presentation.py` 钉住，遮蔽部分由 `test_chat_share_renderer_redaction.py` 钉住） | ✅ |
| `effective_workspace.py` | ✅ 核心 | SSOT：`resolve_effective_chat_workspace` — 会话自己的隔离副本（`chat.workspace_dir` 落在会话工作树目录之下且仍可绑定，见 `services/workspace/session_worktree/`）> project.workspace_path > chat.workspace_dir > JIT sandbox（已存储但包含受保护位置的路径，如家目录或 `/`，读侧直接跳过，不论由谁写入，都不会把整棵目录树交给沙箱）；供 GET chat、converter（`params/conversion/chat_context.py`）、files suggest/browse、fork、`ensure_default_workspace_dir` 共用；`find_chat_workspace_root`（严格：会话不存在且 id 非法时返回 `None`）与 `resolve_chat_workspace_root`（宽松：无 chat id 时回退进程工作区）是 vault / 产物 / 工作台读取会话文件的唯一根来源；`find_chat_workspace_root(include_trashed=True)` 对回收站会话也答（清单所在文件夹，`chat_list_folder` 用它）；`find_chat_workspace_root(include_trashed=True)` 对回收站会话也答（清单所在文件夹，`chat_list_folder` 用它）；读文件系统的判定（是否隔离副本、是否仍可绑定）在工作线程里做，调用方是请求处理器，事件循环不能被一次磁盘等待占住 | ✅ |
| `context_bomb_guard.py` | ✅ 核心 | 入站大文本门禁与透明沙箱工作区文件外溢：人写的文本过 `USER_TEXT_LIMITS`（>64,000 字符，或词元压力 >16,000，中日韩文本约 8,900 字）才停车，其余原样进提示、原样入库，所以普通长文章仍可被模型一次读完、刷新后仍可复制编辑；`is_oversized` 与人写文本的引擎读同一个限额对象。IM 渠道附带的参考文档是第三方文本，仍按 harness 默认线（>16,000 字符或压力 >8,000）停车。**所有入口共用同一个 harness `SpilloverEngine`**：回合入口（`ContextGuardService`）、带附件的查询（`guard_and_spill_query`）与持久化（`process_incoming_content(kept=True)`）对同一段文本写出同一个文件、渲染字节一致的占位块，所以代理线程里留着的首轮占位块与库里存的一致，指向的文件也一直在。人写的文本进 `.myrm/pastes/payload_<摘要>.md`（`kept=True`，不被清扫、随工作区存亡；目录里放一个 `.gitignore`（`*`）自我忽略）；IM 渠道附带的参考文档进 `.myrm/spillover/`（24h 清扫）。占位块里的路径一律相对工作区（文本换了机器、被分叉后仍成立），开头的 `[use skill]` 显式调用标签保持在占位块之前（技能列表至多 1,024 个字符，更长的不算标签，随整段文本一起停放）；没有可用工作区时原样放行（不写占位块，交网关体积兜底），写文件失败抛 `OSError` 由调用方保留原文。`carry_parked_files_to_fork` 在分叉（`ConversationForkManager` / `ContextBranchForkService`）成功后，把子会话历史里占位块点名的文件从父会话工作区复制进子会话的工作区（经一个零限额的复制专用引擎 `_CARRY_ENGINE`：文件是按当年的限额停的，复制不依赖今天的限额；落在同名文件旁并带自忽略文件；同一目录不复制；只认 `.myrm/pastes/` 直属文件；复制失败不影响分叉）。不处理的情形：项目文件夹里的粘贴文件与智能体写进项目的其他文件一样，随项目存留，聊天被永久删除时不会被清理；会话换绑工作区（绑定项目或改为另一个目录）时已有粘贴文件不会自动搬过去。`replace_query_text` 把一条查询的文本换成指定内容、其余块（图片等）原样保留 | ✅ |
| `chat_todo_sync.py` | [Pass] 核心 | 聊天显示的计划解析（`resolve_session_todo_store`：先读该 chat 在工作区里的清单，读不到才退到活跃分支消息折叠出的计划）与全部分支突变（retry/regenerate/undo/truncate/rewind/switch_sibling）、Focus & Flush 和保存会话（整体替换已有会话的消息）之后工作区进度文件对分支的对齐（`sync_workspace_todos_for_active_branch(chat_id, had_branch_plan=…)`；各入口在改历史之前用 `branch_has_plan` 取 `had_branch_plan`：改后分支折叠出非空计划就写文件，改前有计划或会话已空（Focus & Flush 之后）而改后没有就删文件，否则保留——IM、定时任务、旧聊天的计划只在文件里、分支从没持有过它，改历史不该删它；改前读不出分支时按没有计划处理并记 WARNING，宁可留下文件也不误删）；读写都落在该 chat 的 run 所在的工作区（`find_chat_workspace_root`：项目目录 / chat 自己的工作区 / `chat_{id}` 沙箱）里该 chat 自己的清单上，不碰同一工作区里其他 chat 的清单；有回合在该聊天里跑（IM 回合或网关占着会话，见 `is_chat_in_use`）时整个对齐跳过并记 WARNING：清单这时归那一回合，它的消息要到回合结束才入库，按库里的分支对齐会把它刚写的计划删掉（占着聊天做改写的回退传 `caller_holds_chat=True`，它自己的占用不算回合）；读会话消息、定位工作区或读清单失败时只记 WARNING 并跳过该步（同步保留原清单；解析在清单读不到时退到分支折叠，折叠也失败则无计划），不抛给调用方；`chat_list_folder` 给出清单所在的文件夹（回收站会话也算，移动文件夹的判定读它的前后值）；`seed_todos_in_workspace(chat_id, caller_holds_chat=…)` 是只写不删的对齐（`write_only`），清单随文件夹走时用：分叉路由在子会话落定工作区后写一次，隔离与移除副本使工作文件夹变化时在持有变更锁的同一把锁内写（`caller_holds_chat=True`），共享沙箱被回收后由 `chat_disposal` 为仍在用它的留存会话写回；写失败只记 WARNING，不抛给调用方 | [Pass] |
| `command_matrix/` | ✅ 核心 | 全量系统指令全景目录（5大领域20+项核心指令）与基于会话状态机的情境感知智能推荐服务（`CommandMatrixService`，对接 Harness 框架层 `CapabilityDiscoveryEngine`） | [command_matrix/_ARCH.md](command_matrix/_ARCH.md) |

---

## Mixin 组合结构

```
ChatService
  ├─ _ChatCrudMixin      (chat_crud.py)
  │    CRUD、session flush、ensure_chat_source、ensure_default_workspace_dir、pin/unpin/reorder
  ├─ _ChatDeletionMixin  (chat_deletion.py)
  │    trash (soft-delete/restore/permanent-delete/empty/batch-delete)、orphan empty session purge
  ├─ _ChatChannelMixin   (chat_channel.py)
  │    get_channel_chat_by_key、get_or_create_channel_chat
  ├─ _ChatMessageMixin   (chat_message.py)
  │    append_message、ensure_chat_and_append_user_message、persist_assistant_message_safe
  ├─ _ChatHistoryMixin   (chat_history.py)
  │    load_web_chat_history、load_channel_history、search_messages
  ├─ _ChatTurnMixin      (chat_turn.py)
  │    retry_last_turn、regenerate_last_turn、undo_last_turn、switch_sibling、generate_chat_title
  └─ _ChatCompactionMixin (chat_compaction.py)
       update_compaction_summary、schedule_background_drain、flush_compaction_debt
```

所有 mixin 继承 `_ChatServiceBase`，通过 `_cr(uow)` 访问类型化的 repository。

---

## 消息持久化

### Web 端

| 方法 | 职责 |
|------|------|
| `ensure_chat_and_append_user_message()` | 确保 chat 存在并存储 user message（Agent 入口调用）；同 `chat_id + message_id + content` 的重试请求走幂等复用，不重复写入 user turn；首轮自带的 `workspace_dir` 随新会话行一起写入，已存在的会话不受它影响（改目录走 `PATCH /chats/{id}/workspace`） |
| `load_web_chat_history()` | 从 DB 加载历史，返回框架层格式（带 `{ts}` 元数据） |
| `persist_assistant_message_safe()` | 流结束后存储 assistant message，把 `citedMemoryRefs` 与 `memoryRetrievalTraces` 旁路写入记忆操作账本，并旁路调用 `sync_chat_usage` 重建 `Chat.total_*` 用量缓存；当传入 `request_message_id`（WebUI 回合的 `r-` 前缀请求 ID）时写入 `extra_data["request_message_id"]`，供前端刷新后 hydrate 恢复该回合标识（assistant 消息 DB 主键为 UUID，与文件快照的 `r-` key 对齐依赖此字段） |
| `search_messages()` | FTS5 全文搜索历史消息（snippet 高亮 + 分页 + trigram 中文分词 + since/until 时间范围过滤） |
| `ConversationSearchService.search()` | Agent 工具用历史会话召回；空查询返回最近会话，非空查询走消息段索引并返回精准 snippet + compacted_summary + source refs |

### 频道端

| 方法 | 职责 |
|------|------|
| `get_or_create_channel_chat()` | 幂等获取/创建频道会话（命中只读；创建与改绑起手取写锁、锁内回读） |
| `append_message()` | 增量追加单条消息，自动更新 Chat 元数据；超大 user 文本外溢到 `spill_workspace`（可选）下的 `.myrm/pastes/` |
| `load_channel_history()` | 加载历史消息为 ChannelHistoryEntry 格式 |

---

## 依赖关系

### 内部依赖
- `app/database/repositories/uow.py`：使用 UnitOfWork 管理 Chat/Message 主表事务，确保主表失败自动回滚；派生 recall 索引不再阻塞主表提交。
- `app/database/repositories/chat_repo/`：Chat/Message CRUD 与 sibling group 持久化仓储；消息级全文检索由其委托给 `chat_message_search_repo.py`。
- `app/database/repositories/conversation_recall/`：Conversation Recall 索引子包；`repo/` 编排索引写入与 health 查询，`sql.py`/`types.py` 承担 SQL 契约与 DTO 转换。
- `app/database/repositories/conversation_recall/lookup_repo.py`：Conversation Recall 只读可见性查找仓储，用于 prior_chat mention 文档查找与 `expand_message_id` 窗口读取（统一 scope、排除与网页无痕的可见性过滤）。
- `app/services/chat/conversation_recall_index_service.py`：Conversation Recall 生命周期边界，供 ChatService、Compaction、Fork 与管理 API 统一调用。
- `app/database/`：Chat、Message 模型
- `app/services/infra/`：删除聊天时清理会话工作空间
- `myrm_agent_harness.toolkits.memory.ephemeral_delta.notify`：删除聊天时清理会话级 ephemeral delta 运行态缓存

### 被依赖方
- `app/api/chats/`：聊天 API 路由（含 `/compact` 受理与 `/compact/runs/{run_id}` 查询、`/share` 端点）
- `app/api/agents/general_agent/streaming.py`：Web Agent 统一入口（user message 持久化 + 历史加载，支持 fast/agent；legacy `consensus` 由 orchestrator 返回 400）
- `app/core/channel_bridge/agent_executor/`：频道 Agent 执行器（持久化 + 历史加载 + 流式出站）
- `app/core/channel_bridge/compact_handler.py`：IM `/compact` 命令业务实现（实现 CompactHandler 协议）
- `app/ai_agents/general_agent/tool_setup/`：将 `ConversationHistorySearchProvider` 绑定为 `memory_search_tool` 的 sessions corpus 后端（opt-in `memoryEnableConversationSearch`）。

---

## 无损上下文压缩

### 设计原则

- **无损**：原始消息永不删除，UI 展示不受影响
- **持久化**：摘要存储在 Chat 记录的 `compacted_summary` 字段
- **增量**：多次压缩仅处理 `compacted_before_id` 之后的新消息
- **备份**：压缩前将完整上下文写入文件系统（JSONL 格式）
- **统一**：手动 `/compact`、Pipeline 自动摘要与空闲 drain 共用 `do_persist_to_db()` 写入压缩元数据（Pipeline 经 `persist_compaction()` 回调进入）
- **质量**：使用框架层 `generate_structured_summary`，包含质量审计和重试机制

### 数据模型

Chat 表新增多个字段用于支撑高级功能：

| 字段 | 类型 | 说明 |
|------|------|------|
| `compacted_summary` | Text | LLM 生成的结构化摘要 |
| `compacted_before_id` | String | 最后一条被压缩消息的 ID（增量边界） |
| `compacted_at` | DateTime | 最后压缩时间 |
| `compacted_tokens_saved` | Integer | 累计节省的 token 数 |
| `ephemeral_subagents` | JSON | JIT 虚拟团队名册（用于会话恢复与子 Agent 隔离） |
| `session_loaded_skill_names` | JSON | 会话级已加载技能名 SSOT（压缩/历史裁剪后仍可用于 rehydrate） |
| `external_cli_sessions` | JSON | 外部 CLI Agent 的原生会话 id（`{session_id: {cli_session_id, cwd}}`），服务重启后 `--resume` 续接同一外部对话；无痕 chat 不写，fork 不继承，上下文 flush 在同一事务置空 |
| `external_agent_permission_rules` | JSON | 聊天里外部 Agent 的常驻权限规则（人批准某个请求时顺带选了「始终允许」；每条含 `id` / `agent` / `kind` / `label` / `created_at` / `expires_at` 与 `execute` 的 `key` 或 `edit` 的 `roots`），存活 8 小时、最多 50 条、同一件事再批准只续期；无痕 chat 不写，fork 与存档恢复不继承，上下文 flush 不清；只由 `permission_rules/store.py` 经 `ChatPermissionRuleRepository` 读写 |
| `total_calls`, `total_tokens`, `total_usd` | Int/Float | O(1) 性能的 BYOK 大盘资源用量缓存，由 assistant 消息落库及轮次突变（retry/undo/truncate/rewind/regenerate/sibling 切换）时旁路重建（消息级 `tokenEconomics` 快照求和，覆盖式写，幂等且崩溃自愈）更新 |
| `deleted_at` | DateTime(nullable) | 软删除时间戳。NULL=活跃，非NULL=已移入回收站。30天后由 `_db_maintenance_job` 自动永久删除 |
| `share_revoked_at` | DateTime(nullable) | 对话分享撤回时间戳。非NULL时所有 HMAC token 即使未过期也拒绝访问 |
| `share_token_fingerprint` | String(64) | 当前活跃分享 token 的 SHA-256 指纹（create 时写入；revoke 后清空）。仅指纹落库，原始 token 零存储 |
| `share_revoked_fingerprints` | JSON(list[str]) | 已撤销 token 指纹集合（单调追加、永不移除）。撤销把活跃指纹移入集合，新建链接把被它替换的旧链接指纹也移入集合，因此**撤销过或被替换的链接永不复活**（重新分享只清 chat 级标记，集合保留，旧 token 永久 404） |
| `share_token_expires_at` | Integer | 活跃分享 token 的过期时间（unix 秒，create 时写入；revoke 不清）。GUI 状态查询用它确定性重建无密码链接（同 payload+exp 同 token），无需落库原始 token |
| `share_token_protected` | Boolean | 活跃分享是否密码保护（create 时写入）。密码 token 无法重建（密码不落库），状态查询仅返回状态不返回链接 |

### 触发方式

| 入口 | 触发条件 | 说明 |
|------|----------|------|
| `POST /api/chats/{chat_id}/compact` | 用户手动调用 | Web API 受理端点：立即返回 202、运行 id 与运行状态，压缩在后台运行（`compact/run.py`） |
| `GET /api/chats/{chat_id}/compact/runs/{run_id}` | 页面轮询 | 页面受理的那次手动压缩的状态（`running` / `succeeded` / `failed`）与结果；登记里没有（进程重启、已被更新的运行挤出登记）或属于别的聊天的 id 返回 404 |
| IM `/compact` 命令 | 用户手动调用 | 通过 AgentRouter 处理 |
| Web 前端 `/compact` 斜杠命令 | 用户手动调用 | MessageInput 拦截，显示确认对话框（警告 Prompt Cache 清除） |
| Pipeline SummarizeProcessor | token 超阈值自动触发 | 通过 `on_summary_persist` 回调异步写入 DB |

### 压缩架构

```
框架层 (myrm-agent-harness)                 业务层 (app)
┌────────────────────────┐                  ┌──────────────────────┐
│ generate_structured_   │◀─────────────────│ compact_chat         │
│ summary                │                  │ - 读、模型、写三段   │
│ - 质量审计             │                  │ - 使用调用方 db      │
│ - 重试机制             │                  └──────────────────────┘
│ - 增量合并             │
└────────────────────────┘
                                                        │
                                                        ▼
                                            ┌──────────────────────┐
                                            │ do_persist_to_db     │
                                            │ - 核心 DB 操作       │
                                            │ - 起手取写锁         │
                                            │ - 不自动 commit      │
                                            └──────────────────────┘
                                                        ▲
                                                        │
                                            ┌──────────────────────┐
                                            │ persist_compaction   │
                                            │ - 异步回调           │
                                            │ - 新建 session 并提交│
                                            └──────────────────────┘
                                                        ▲
                                                        │
                                            ┌──────────────────────┐
                                            │ ContextPipeline      │
                                            │ Middleware           │
                                            └──────────────────────┘
```

### 用户交互流程

**手动压缩（Web 前端）**:
1. 用户输入 `/compact`
2. 前端显示确认对话框（warning 样式）
3. 提示：手动压缩会清除 Prompt Cache，建议等待自动压缩
4. 用户确认后调用 `POST /api/chats/{chat_id}/compact`：服务端受理并立即返回 202（压缩由模型摘要整段历史，耗时远超代理链上一个请求能活的时间）；同一聊天已有压缩在跑时加入它，不起第二个
5. 后端在后台运行 `compact_chat()`（运行自带数据库会话）：先读取并提交，调用摘要模型时不持有数据库快照，再落库（起手取写锁）并提交（分段见下文「事务模型与并发安全」）
6. 前端 `compactChat` 按受理时拿到的运行 id 按间隔查询 `GET /api/chats/{chat_id}/compact/runs/{run_id}` 直到运行结束（服务端连续不可达超过 `COMPACT_POLL_OUTAGE_LIMIT_MS` 才放弃，404 立即放弃）；`runManualCompaction` 把省下 token 的结果交给 store（摘要横幅、策略面板与用量环据此更新），压缩不改消息行，所以不重载消息列表

**自动压缩（Pipeline）**:
1. Pipeline 检测到 token 超过阈值（如 90%）
2. 调用 `generate_structured_summary()` 生成摘要
3. 通过 `persist_compaction()` 回调异步写入 DB
4. 创建独立 session，fire-and-forget 模式

**事务模型与并发安全**：
- **同步路径**（IM `/compact`、回复前门禁、空闲压缩）：使用调用方 session，`compact_chat` 分三段。读段读取会话与待压缩消息后立即提交，让读快照在模型调用之前结束；模型调用段（秒到分钟级）不持有任何数据库快照，否则期间别处的任何一次提交都会让随后的写入以 `SQLITE_BUSY_SNAPSHOT` 失败（`busy_timeout` 不覆盖这一种），摘要白付费；写段调用 `do_persist_to_db` 并提交，它先读压缩边界再写，所以起手 `acquire_write_lock`，读与写之间没有别的写入者可插入的空档。压缩后的连续无效次数由守卫记录函数经存储自带的连接写进 Chat 行，不在调用方会话里留下未提交的写，会话在落库提交后保持无事务。
- **Web API 路径**（`POST /compact`）：请求只受理，压缩在 `compact/run.py` 登记的后台任务里跑，任务用 `get_session()` 自带会话，不借已随请求关闭的会话（拒绝路径上借用它会留下未结束的读事务与被占用的连接）。运行按 id 登记并只留最近 `COMPACT_RUN_HISTORY` 条（丢最早已结束的，进行中的从不丢），页面按自己拿到的 id 查询，所以同聊天后来的另一次运行不会顶掉它的结果；进行中的再来请求就加入它（拿到同一个 id）；运行失败时记录状态、业务码与消息（`ValueError` 为 400 校验错误，其余为 500 内部错误，异常文本经脱敏），任务被取消或结束时没有结果的运行记为失败。登记在进程内，单进程部署是前提，重启后查询返回 404，页面据此立即判为失败。进程停机时 `_shutdown` 与 Agent gateway 排空并行、有界（`COMPACT_RUN_DRAIN_TIMEOUT_S`）地等进行中的运行做完：受理后请求已结束，uvicorn 不会替它等，不排空则事件循环收尾时任务被取消、摘要不落库。
- **失败冷却**：摘要超时、摘要失败与落库失败（`ValueError`，先回滚）都会写入失败冷却并立即提交（会话不提交就关闭会把它回滚，下一次空闲回合会为同一个失败的摘要再付一次费）。
- **异步路径**（Pipeline 自动触发）：`persist_compaction` 创建新 session，fire-and-forget，不阻塞 Agent；它与进行中的回合并行，期间别处随时可能提交，同样靠 `do_persist_to_db` 起手的写锁保住摘要，否则读与写之间的一次提交就会让落库以 `database is locked` 失败（只记日志，摘要丢失）。
- **防并发控制**：`compact_chat` 层有按 `chat_id` 的内存 `asyncio.Lock`，同一会话已有压缩在进行时直接返回 `concurrent_compaction_in_progress`，不会出现并发的持久化归档覆盖或历史损坏；Web 入口在它之前先加入进行中的运行，只有 IM `/compact`、回复前门禁与空闲压缩这些不经登记的调用方会撞上这把锁。
- **与历史变更一致**：摘要是它所覆盖消息的派生物，消息被改写时摘要在同一事务里跟着结算（见 `compact/history_change.py`）：摘要写于变更点之后（含没有写入时间）就清空三个压缩字段，更早写入的摘要仍有效、保留；摘要生成期间边界被删掉或被停用（重新生成、兄弟切换、Focus & Flush），`do_persist_to_db` 拒绝落库，所以变更之后才落库的摘要也不会留下。

**架构特点**：
- 手动 `/compact` 和自动压缩使用相同的算法和 prompt
- 人工请求（Web API、IM `/compact`）以 `explicit_request` 调用 `compact_chat`：anti-thrash 守卫只约束自动压缩，不拦人工请求，其结果计入连续无效次数但至多计到守卫上限（人工反复重试不会让会话被判为压缩出错）
- 摘要逻辑集中在框架层，强制使用 `with_structured_output` 获取结构化上下文摘要
- 业务层通过协议调用
- `do_persist_to_db` 是 DB 操作核心（自带写锁，由调用方提交），由两种路径共享

### Agent 历史加载

`load_web_chat_history` / `load_channel_history` 检测到 `compacted_summary` 时：
1. 注入摘要作为第一条 `assistant` 消息（`[Previous conversation summary]` 标记）
2. 仅加载 `compacted_before_id` 之后的消息
3. Agent 实际接收的上下文 = 摘要 + 最近消息
4. Pipeline 的 SummarizeProcessor 能检测此标记做增量合并
