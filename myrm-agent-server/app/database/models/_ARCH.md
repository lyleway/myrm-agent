# database/models — ORM 模型包

## 架构概述

按业务域拆分的 SQLAlchemy ORM 模型包。`__init__.py` 统一 re-export 所有模型，
外部统一使用 `from app.database.models import X` 导入，无需感知内部子模块结构。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 核心 | 包入口，统一 re-export 所有模型 | ✅ |
| `base.py` | 核心 | DeclarativeBase 基类 | ✅ |
| `api_key.py` | 域模块 | APIKey（OpenAI 兼容 API Key 模型） | ✅ |
| `batch_directory.py` | 域模块 | BatchDirectoryProjectModel（Batch 目录并行 prompt 项目） | ✅ |
| `chat.py` | 域模块 | Chat（含 `history_sync_token`：上一轮完成时 agent 检查点线程所对应的对话摘要，NULL 表示线程不可信、下一轮重建；`external_agent_permission_rules`：聊天里外部 Agent 的常驻权限规则，只由规则存储写）, Message, ConversationFork, InterruptedTurnMarker（crash auto-continue write-ahead marker）；系统通知行的 `extra_data` 标记键 `SYSTEM_NOTICE_EXTRA_KEYS`（后台任务完成、语音任务完成），写入方与重试读取同一份定义；`NOT_WAKEUP_NOTICE`：后台完成通知行（`wakeup_notice` 标记）之外的 SQL 条件，统计「人说了什么」的查询共用 | ✅ |
| `commitment.py` | 域模块 | CommitmentModel（隐式承诺/跟进追踪） | ✅ |
| `agent.py` | 域模块 | Agent (含 tool_gateway_config, cron_post_run_verify, busy_input_mode 列), AgentSecret, AgentProfileSnapshot（WebUI rollback SSOT） | ✅ |
| `agent_history.py` | 域模块 | AgentProfileHistory（乐观锁 version 审计 + Prompt 浏览，非 rollback SSOT） | ✅ |
| `chat_parked_overlay.py` | 域模块 | ChatParkedOverlay（停在中断上的回合的安全覆盖，以聊天 id 为键；外键指向 `chats`（`ON DELETE CASCADE`）：聊天永久删除时随行删除，进回收站则保留；由 `create_all` 建表，已有库由迁移重建加上外键） | ✅ |
| `chat_worktree.py` | 域模块 | ChatWorktree（会话在一个仓库里的隔离工作副本：源仓库、副本目录、分支、起点提交、撤销隔离时还原会话工作目录所需的原值；`(chat_id, source_root)` 唯一；不挂外键：永久删除会话的清理在会话行删掉之后才运行，仍要靠它知道该清哪个目录；由 `create_all` 建表） | ✅ |
| `artifact.py` | 域模块 | Artifact（含所跟踪的工作区文件路径 `source_path`）, ArtifactVersion, ArtifactAuditLog（企业协作 Vault） | ✅ |
| `artifact_publication.py` | 域模块 | ArtifactPublication（按 hosting target 的逐目标发布状态 ORM） | ✅ |
| `artifact_share.py` | 域模块 | ArtifactShareRecord（分享链接生命周期登记：fingerprint/过期/撤销时间戳） | ✅ |
| `artifact_app.py` | 域模块 | ArtifactApp（已安装为应用的工件）· ArtifactAppGrant（每个能力的最近一次决定：decision / 声明范围 / 决定时的版本哈希，`(artifact_id, capability)` 唯一）· ArtifactAppActivity（桥调用的元数据记录：能力 / 结果 / 简短标签，不含请求体、响应体、通知正文与提示词）· ArtifactAppAiUsage（`ai` 能力每次模型调用的花费，调用前先按上界记一笔、完成后改记实际值；卸载应用时保留，超过 8 天的行在写入时清理） | ✅ |
| `fission.py` | 域模块 | FissionTaskRecord（高并发子代理执行图持久化，防刷新丢失） | ✅ |
| `vault_credential.py` | 域模块 | VaultCredential（填写绑定 `origin`、`desktop_app_id`，两者皆 NULL 即未绑定） | ✅ |
| `mobile_push_device.py` | 域模块 | MobilePushDevice（移动端 APNs/FCM 设备令牌：按 host_id、device_id、transport 复合主键隔离，记录登记凭据类别供撤销级联清理） | ✅ |
| `web_push_subscription.py` | 域模块 | WebPushSubscription（Web Push VAPID 订阅） | ✅ |
| `memory.py` | 域模块 | ProfileAttribute, PendingMemory, SharedContextModel, SharedContextBindingModel, SharedContextWriteProposalModel, MemoryOperationEventModel, MemoryHealthSnapshotModel, MemoryMigrationProvenanceModel, MemoryImportDryRunModel, MemoryImportBatchModel, MemoryImportItemModel, MemoryArchiveRestoreBatchModel, MemoryArchiveRestoreItemModel；导入审查和归档恢复模型持久化 dry-run、确认批次、回滚状态和清理所需时间字段 | ✅ |
| `config.py` | 域模块 | UserConfig | ✅ |
| `cron.py` | 域模块 | CronJobModel, CronRunModel, MonitorStateModel, CronInflightModel（在飞运行标记：每个任务一行，不挂外键，属于运行而不属于任务行；由 `create_all` 建表） | ✅ |
| `channel.py` | 域模块 | ChannelPairingModel（渠道配对持久化实体，含 role 权限角色与 daily_quota 每日限额，支撑所有者独占与成员特权隔离） | ✅ |
| `channel_message.py` | 域模块 | ChannelMessageModel（多渠道入站明细持久化实体，支撑凭据脱敏、打标与记忆候选） | ✅ |
| `media.py` | 域模块 | MediaLibrary | ✅ |
| `security.py` | 域模块 | UserToolAllowlist, RiskRule, RiskHit, SecurityProfile, SkillPermissionGrant, SkillPermissionUsageLog | ✅ |
| `skill.py` | 域模块 | PendingMigration, ExperienceLedgerEvent | ✅ |
| `approval.py` | 域模块 | ApprovalRecord（可空 `chat_id` 与独立可空带索引 `task_id`：看板任务权限审批固定 `chat_id=NULL, task_id=task.task_id`） | ✅ |
| `notification.py` | 域模块 | SystemNotification | ✅ |
| `assessment_import.py` | 域模块 | AssessmentImportLedger（评估导入幂等台账，`project_id+artifact_version_id` 唯一约束） | ✅ |
| `assessment_import_metric.py` | 域模块 | AssessmentImportMetricEvent（评估导入漏斗观测事件：attempt/success/fail/dropped，含 `surface`、`trigger`、`failure_reason` 口径） | ✅ |
| `project.py` | 域模块 | Project（会话项目分组及工作区，含 workspace_path/description/goal_summary/default_agent_id 字段） | ✅ |
| `milestone.py` | 域模块 | Milestone（项目里程碑，阶段性目标追踪和状态流转） | ✅ |
| `kanban.py` | 域模块 | KanbanBoardModel, KanbanTaskModel（看板/任务 ORM，含 project_id/milestone_id 关联和 attachment_ids_json；`external_agent` 是任务交给的外部 Agent 名，`external_permission_mode` 是人在创建任务时给这个 Agent 定下的放行档位（`safe` 或 `allow_all`，不可空，默认 `safe`），`external_cli_sessions` 是该 Agent 的 CLI 会话记录，只由 CLI 会话存储写） | ✅ |
| `widget_kv.py` | 域模块 | WidgetKVEntry（沙箱 widget iframe KV 持久化存储） | ✅ |
| `daily_wrap.py` | 域模块 | DailyWrapCache（AI 生成的每日战报缓存） | ✅ |
| `expert_summon_metric.py` | 域模块 | ExpertSummonMetricEvent（专家召唤漏斗观测事件：曝光/搜索/召唤尝试与结果/路由应用/首条发送/丢样，含 `surface`、`trigger`、`from_search`、`used_use_case` 口径字段） | ✅ |
| `turn_capability_metric.py` | 域模块 | TurnCapabilityMetricEvent（单轮 Skill/MCP 能力覆写观测事件：提交/生效/回退/排队/完成/失败/busy 重排队/丢样，含 selected/effective 规模口径与失败原因聚合） | ✅ |
| `wiki_evidence_metric.py` | 域模块 | WikiEvidenceMetricEvent（证据链观测事件：surface/open/close/query/dropped/quality_outcome_negative，含 `context_key` 口径隔离与 retention 查询索引） | ✅ |
| `wiki_source_ledger.py` | 域模块 | WikiSourceLedgerEntry（外部知识源逐条导入台账：`agent_scope+source+item_key` 主键，记录远端版本、导入状态、保真度与 raw 路径，支撑可续传回填、远端删除检测与导入报告） | ✅ |
| `faq.py` | 域模块 | FaqCorpus（per-agent FAQ 语料库配置）, FaqEntry（Q&A 条目）, FaqHitLog（命中/未命中追踪记录） | ✅ |
| `outbound_action_ledger.py` | 域模块 | OutboundActionLedgerModel（外发动作只追加台账：目标、渠道、会话/trace/agent 链接、结局 delivered/unconfirmed/failed/blocked、错误详情（失败记异常类名，拦截记规则名）；任何结局都不存正文：摘要与哈希等于留存正文，异常文字可能把正文回显在报错里）；提供 `record_outbound_action` 与 `schedule_outbound_ledger_write`（已接 `_deliver` 三态退出与出站风控门 `blocked`），目标与错误详情写前经 G3 脱敏，全文留在 channel_messages；账本目前没有读取方，用户可见的回看面待有调用方时再建 | ✅ |

## 模块依赖

- 内部：所有域模块 → `base.py` (Base 基类)
