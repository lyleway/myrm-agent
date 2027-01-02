# core/channel_bridge 模块架构


---

## 架构概述

Channel 系统的业务适配层。基于 `app.channels` 的渠道框架协议（BaseChannel, ChannelGateway, PairingStore 等），提供声明式 Channel 绑定（23 个渠道）、凭证解析、Agent 执行、群组策略和话题配置能力。外部 IM provider 的本地扩展仅在 local mode 启用，core AgentRouter 在 local 和 Control Plane 两种模式下都装配，以保证 `/api/channel/message` 这条 sandbox 内部入口始终可用。

**Agent 绑定**：Channel/IM 仅 General Agent。`SqlTopicManager.bind_topic` 拒绝 `prompt_mode=search`（SSOT）；`resolve_topic` / `get_all_topics` 读时自动清除 legacy Search 绑定。Settings API 与 IM `/bind` 共用写入门禁。Search/Fast 为 Web `action_mode=fast`。

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | ✅ 入口 | 导出 `channel_gateway` 全局单例，并定义 `handle_dead_letter` 回调处理死信通知（英文 title/message 供无 i18n 的推送链路，`meta_data` 另带 `i18n_title_key` / `i18n_message_key` / `i18n_params` 供通知中心按读者语言渲染）；`init_channel_routes(app)` 创建持久的 `ChannelRouteRegistry` 并把它挂到 gateway 的路由同步回调上 | ❌ |
| `channel_factory.py` | ✅ 核心 | Channel 工厂，`create_all_channels()` 只实例化内置渠道里 `enabled is not False` 且凭据非空（忽略 toggle 写入的 `enabled` 行）的渠道，以及 Chat/Webhook 和自定义渠道；未加载渠道的状态由 `/status` 合成。`create_channel_instance()` 支持多实例并设置 `channel_type`/`display_name` 正式属性；提供多实例持久化工具：`generate_instance_id`、`load_persisted_instances`、`save_persisted_instances`、`flatten_credential_strings`（布尔等非字符串凭据统一转小写字符串） | ✅ |
| `credential_spec.py` | ✅ 核心 | DB 凭证源：`load_from_db`（`CredentialSource` 回调）、`load_many_from_db`（一次查询加载并解密多个 config key，供启动筛选）与 `is_channel_enabled`；凭证类型与 SPEC 常量由各 Provider 在 harness 层定义 | ✅ |
| `setup/` | ✅ 核心 | 频道网关初始化子包：gateway（启停）、instances（实例/凭据）、policies（反应/贴纸/语音）、callbacks（状态回调）、commands（路由/技能命令）、state（共享单例）；门面保持原导入面。详见 [setup/_ARCH.md](setup/_ARCH.md) | ✅ |
| `skill_command_handler.py` | ✅ 核心 | `ChannelSkillCommandHandler`：SkillCommandHandler 协议的业务层实现，将技能绑定的斜杠命令转换为 `[use s1,s2,...] [instruction: ...] user_args` 格式注入消息内容，支持单技能和多技能 bundle；绑定里存的是目录 ID、标签按名字读，所以经注入的 `SkillCatalog`（装配处传入 `skills_service`）把 ID 换成目录名，任何一个绑定技能读不出来整条命令返回 None（规则见下文「技能绑定命令」） | ✅ |
| `config_loader.py` | ✅ 核心 | 用户配置加载层：从 UserConfig 表一次性加载模型/搜索/检索/MCP/语音等配置，30s TTL 缓存。加载时先经 `provider_oauth_tokens.refresh_provider_oauth_credentials` 续期到期的订阅令牌，再注入 Provider OAuth token 到 providers_dict（`_inject_provider_oauth_tokens`），且早于默认模型解析（仅订阅登录的用户没有其他凭证可用于解析）。`_resolve_override` 采用两段式解析（精确 `provider_id` 优先，无精确命中再走兼容类型且歧义不猜），`_to_route_model_id` 根据 `providerType` 生成路由模型名并保留不可变 `ModelIdentity`。自定义定价通过 `enrich_model_pricing` 随调用期 `ModelConfig.model_pricing` 传递，不写进程全局目录 | ✅ （legacy `defaultModelConfig` 拆分行仅在非空时覆盖 `providers` bundle，空遗留行不得遮蔽 bundle 里的默认模型） |
| `config_readiness.py` | ✅ 核心 | Provider配置完整性检查器：ProviderConfigChecker 继承框架层 ConfigReadinessChecker，检查用户是否配置了至少一个已启用且有效的 provider，区分本地provider（Ollama/LM Studio）和API provider的检查逻辑 ；`load_readiness_inputs()`：供就绪检查读取供应商配置与搜索是否已配置，`load_user_configs` 因没有默认模型（全新安装、或只有供应商没选默认模型）抛 `ConfigIncompleteError` 时直接读存储行，这是「未配置」的答案而不是加载失败，读不开的供应商配置按空处理 | ✅ |
| `config_parsers/` | ✅ 核心 | 配置解析包（门面 + common/retrieval/mcp/voice/session/search + fallbacks/ 子包）：从前端 dict 结构解析为类型化配置对象（SearchServiceConfig、SessionPolicy、TTSMode 等）。`_build_enriched_model_config` 统一 wire enrich + capabilities + context window，供主模型/vision/video/lite/slot fallback 全路径使用。`extract_search_provider_chain` / `extract_active_search_config` 按 priority 构建 harness `provider_chain`；`extract_web_tts_config` 供 Web `/tts` 朗读；`extract_voice_config` 供频道出站。`merge_org_mcp_configs` 将 Control Plane 推送的 org MCP（`orgMcpServers`，只读、scope=org 标记）追加到用户 MCP 配置列表，是 Web/Channel/Voice/Eval/Subagent/AI Build/记忆集成的统一合并入口（SSOT，替代各入口各自的 org 合并逻辑）。`build_vision_fallback_config_chain` / `resolve_vision_fallback_chain_for_agent` / `build_vision_fallback_engine_from_providers` 从 `defaultModelConfig.visionFallbackModel` ModelSlot 解析有序视觉辅助链（ExecutionSurface / wiki / sticker / health SSOT）。`session_policy_from_agent_dict` 支持 per-agent 会话策略覆盖。`verify_search_service_available`（对整条搜索 provider 链做 live probe，含故障转移；判定缓存与配置变更清除均由 `services/integrations/search_verify` 负责） | ✅ |
| `config_cache.py` | ✅ 辅助 | 用户配置 TTL 缓存：30s 过期的内存缓存；`invalidate_user_configs_cache()` 同时失效 `ingress` 公网 URL 缓存；`await_memory_manager_config_invalidation()` 在 providers 配置变更后丢弃平台去重 LLM 缓存并关闭缓存的记忆管理器（嵌入式向量库与级联管理器保持打开；由 `services/config/runtime_effects.py` 在配置服务保存或删除 providers 时调用） | ✅ |
| `search_topology.py` | ✅ 辅助 | 按部署拓扑解析 SearXNG 地址：`is_running_inside_docker`（进程是否在容器内）、`get_default_searxng_api_base`（当前部署的规范地址，缓存）、`get_searxng_probe_candidate_urls`（按拓扑排序的探测候选）；供 `api/config/routes/onboarding.py` 与 `services/config/onboarding.py` 的搜索引导使用 | ❌ |
| `agent_executor/` | ChannelAgentExecutor 及子模块（executor、execute_preamble/ 子包、deliverable/ 子包、stream_events、helpers、session） | [agent_executor/_ARCH.md](agent_executor/_ARCH.md) |
| `executor_helpers/` | ✅ 辅助 | 历史持久化、标题生成、topic workspace sync、审批超时、流式累积、快捷回复。见 [executor_helpers/_ARCH.md](executor_helpers/_ARCH.md) | ✅ |
| `personality_adapter.py` | ✅ 辅助 | AppPersonalityProvider：业务层 PersonalityTemplate 到框架层 PersonalityProvider 协议的适配器，注入到 AgentRouter 供 /personality 命令使用 | ❌ |
| `model_resolver/` | ✅ 核心 | 按阶段拆 4 个模块（common / resolve / pricing / enrich），见 [model_resolver/_ARCH.md](model_resolver/_ARCH.md)。模型配置解析、上下文窗口自动填充和调用期自定义定价：从 providers config 解析 ModelConfig 并保留不可变 `ModelIdentity`（支持 `_oauthToken` fallback 和 `_oauthBaseUrl` 动态端点、`egressProxy` / `egress_proxy` 出口代理通道解析与透传），通过 `enrich_model_context_window()` 与 `enrich_model_pricing()` 按精确 `provider_id/raw_model` 查询 `customModelInfo` 或模型目录（不跨厂商遍历裸名、不写进程全局 `_REGISTERED`），当 providers 缺失或无有效配置时抛出 ConfigIncompleteError（携带中英双语友好消息和解决方案步骤）。凭证特例：`"platform-managed"` 自动注入 sandbox identity headers；`"__myrm_local_no_auth__"` 自动注入空 Authorization，避免本地 no-auth 端点外发伪 bearer token | ✅ |
| `channel_policy.py` | ✅ 核心 | SqlChannelPolicyProvider：从 UserConfig 读取 DM/群聊策略、群组启用列表、Telegram guestMode（telegramCredentials）。单租户模式下默认查询 channels 配置 | ✅ |
| `pairing_store.py` | ✅ 核心 | SqlPairingStore：PairingStore 协议的 SQLAlchemy 实现，管理 sender → user 绑定与角色授权（ADMIN 返回 sandbox、MEMBER 返回 paired_member 前缀以激活 UntrustedIngressFence 防提权）。基于 SQLite 原生 on_conflict_do_update 实现原子 UPSERT 与锁争用退避重试，支持每日调用配额（daily_quota）持久化。新建 PENDING 配对时通过 ServerEventBus 发布 `PAIRING_PENDING` 事件 | ✅ |
| `topic_config/` | ✅ 核心 | 渠道 Topic 配置域，按操作分 4 个 mixin（binding / lifecycle / policy / config_store）+ `common` + `topic_map` + `manager`：Topic 解析与绑定（agent、replyMode、projectId/authorizedPath workspace 绑定，拒绝 search agent、workspace 互斥、身份撤销/恢复）、绑定生命周期（过期、活跃时间刷新、随 Agent 删除清理）、可绑定性校验、UserConfig 读写（唯一写入口 `_mutate_config`）与缓存。见 [topic_config/_ARCH.md](topic_config/_ARCH.md) | ✅ |
| `topic_workspace_bind.py` | ✅ 辅助 | Topic workspace 路径/Project 校验（`assert_project_workspace`、`validate_authorized_path`） | ✅ |
| `background_task_handler.py` | ✅ 核心 | ChannelBackgroundTaskHandler：/btw + **voice** `run_background_task` spawn + 语音桥超时转后台 → Kanban；`spawn_background(..., background_source=, agent_id=, inherit_approval_policy=)`（`inherit_approval_policy=True` 的任务按用户已保存的审批策略判，看板 worker 不对它强制免审批；默认不带，任务免审批运行）；任务的来源、渠道、聊天、语言与审批选择都随 `add_task(metadata_patch=)` 一次写入，调度器第一次能认领任务时它就是完整的（创建后再补写会被第一次运行错过，补写时整行写回还会盖掉调度器已记下的状态）；语音桥转后台时 `InboundMessage.metadata.locale` 取会话的 STT 语言（`zh-CN` / `en`），任务的结束通知按它出语言；看板状态映射为面板状态时 `BLOCKED` → `blocked`（等用户处理，不是失败，超时/取消的根因文案对 `failed` 与 `blocked` 同样覆盖）；cancel/steer/list 同 /btw | ✅ |
| `persistent_background.py` | ✅ 核心 | `is_persistent_background()` metadata SSOT（btw \| voice）；`INHERIT_APPROVAL_POLICY_KEY` / `inherits_approval_policy()`：任务元数据是否要求沿用已保存的审批策略（只认显式的 `True`） | ✅ |
| `webui_voice_work_notifier.py` | ✅ 核心 | voice Kanban terminal → 没有渠道对端的聊天 `append_message`（Web 聊天，以及 IM 聊天的分支：分支沿用来源、不带 `channel_session_key`，`BtwTaskNotifier` 不通知它；有渠道对端的 IM 聊天由 `BtwTaskNotifier` 通知，两个通知器合起来每个聊天通知一次；消息带 `VOICE_BACKGROUND_TASK_NOTICE_KEY` 通知标记，重试不当作回答；一个任务的每种结局各通知一次，消息 id 为 `voice_bg_done_{task_id}_{status}`，所以停在 `blocked` 的任务被放行后完成时还有自己的通知，同一结局的重复事件被丢弃）+ SYSTEM_NOTIFICATION（`meta_data.level` 按结局声明 toast 级别：完成 `success`、待审 `info`、阻塞与驳回 `warning`、其余 `error`，WebUI 不带级别的 toast 一律是成功；前端朗读的是 `title`，阻塞结局的标题行后附 `background_blocked_voice_hint`，告诉用户任务在等他，原因留在聊天消息里）+ panel refresh | ✅ |
| `btw_notifier.py` | ✅ 核心 | BtwTaskNotifier：ServerEventBus 订阅器，监听 `BACKGROUND_TASK_DONE` 事件，将 /btw 或带 `source_chat_id` 的 Kanban 任务完成/失败/阻塞/待审批（pending_review）/驳回（rejected，非 scheduled）结果通过 `send_with_retry` 回推到原始发起渠道（channel/chat_id/thread_id 或从 Chat 解析 channel_session_key），支持 i18n 多语言通知（阻塞通知里服务端自有的原因句经 `blocked_reason_text` 说成任务的语言）；失败通知只说「失败」与任务名（`result` 为空，运行的异常原文不外发，见 `services/kanban/event_publisher.py::_terminal_result`）。与 NotificationDispatcher 并行运行，互不干扰 | ✅ |
| `blocked_reason_text.py` | ✅ 核心 | `blocked_reason_in(locale, reason)`：任务阻塞通知里的原因句按通知语言说出。任务行里存的是服务端写的固定英文句子（看板页按整句匹配、显示自己的文案），服务端自己编的通知（IM 渠道、WebUI 聊天）在 `btw_notifier._format_notification` 里经它换成 `blocked_reason_*` 目录条目；认得的是 `shared/config/kanban_blocked_reasons.json` 去掉两句不会进通知的之后的十句（用量上限等待是 `BlockKind.SCHEDULED` 阻塞，自动恢复，不发通知；批次暂停是标记，批次任务没有聊天目标），agent 或用户自己写的原因是开放文本，原样不动；英文条目与常量逐字相同，所以英文通知不变 | ✅ |
| `goal_terminal_notifier.py` | ✅ 核心 | GoalTerminalNotifier：ServerEventBus 订阅器，监听 `GOAL_TERMINAL` 事件，将 Goal 完成/失败结果通过 `send_with_retry` 回推到原始发起的 IM 渠道（channel/chat_id/thread_id），仅处理携带 source channel metadata 的 IM 发起 Goal（WebUI/Cron 发起的自动跳过），支持 deeplink 按钮和 i18n 多语言通知 | ✅ |
| `status_handler.py` | ✅ 核心 | ChannelStatusProvider：StatusProvider 协议的业务层实现。查询最近的 Chat 会话元数据（session_id、title、tokens、cost、calls、model、created_at、last_activity）供 /status 命令显示 | ✅ |
| `locale_provider.py` | ✅ 核心 | `resolve_user_locale`（从 `personalSettings.locale` 解析用户语言偏好，供入站回合之外的系统消息使用，如 cron 投递说明）与 UserConfigLocaleProvider（LocaleProvider 协议实现，注入渠道 slash 命令 i18n） | ✅ |
| `goal_handler/` | ✅ 核心 | ChannelGoalCommandHandler：/goal 与 /subgoal 业务处理器（创建目标注入 source channel metadata、clear/pause/resume 与 Web 共用控制规则、status 回复渲染、渠道消息到聊天的解析：与 `/undo` 同一把会话键，`/goal <目标>` 在尚无聊天时建聊天）。见 [goal_handler/_ARCH.md](goal_handler/_ARCH.md) | ✅ |
| `learn_handler.py` | ✅ 核心 | Learn SSOT：`parse_learn_slash_args` / `rewrite_learn_query_if_needed`（渠道与 WebUI 共用 `_build_learn_prompt`）：只有以 `/learn` 开头的纯文本或文本块列表消息才被解析并改写（命令名不分大小写），单独一个 `/`、其他命令、其余形态的内容与已改写过的提示原样放行；`_AUTHORING_STANDARDS` 含 Myrm-tool framing 块与 description good/bad 示例；ChannelLearnCommandHandler 注入 rewrite 后 prompt；`/learn` 回合由 `SecurityOverlaySpec.learn_authoring` 标记（渠道回合经 `build_security_overlay` 开启，每轮重载已保存配置后重放）：explore 预设的限制层在这样的回合里不含 `skill_manage`，该权限由已保存的配置裁决，已保存的拒绝与远程准入的拒绝不会被本回合解开；`params/enrichment/pipeline.py` 在 permission overlay 前调用 rewrite | ✅ |
| `kanban_command_handler.py` | ✅ 核心 | ChannelKanbanCommandHandler：KanbanCommandHandler 协议的业务层实现。处理 /kanban (/kb) 斜杠命令的 10 个子命令（list/show/create/comment/edit/complete/block/unblock/archive/stats），调用 KanbanService 完成操作并格式化 Markdown 响应 | ✅ |
| `command_session.py` | ✅ 核心 | `resolve_command_session_key(msg)`：IM 命令（`/undo`、`/retry`、`/compact`、`/handoff`、`/goal`、`/subgoal`）要操作的会话键，即执行器把这个聊天的下一回合存进的那个会话；`start_conversation(msg)`：`/new`（以及托管入口的 `force_new_epoch` 标志）开启新会话——会话立刻落库，键为 `…:e=s<UTC 时间戳>`（`channels/types/session.py::started_session_key`，重置策略不会派生这种键），此后下一回合与所有命令经同一个 `resolve_session_key` 解到它，路由器里不留「待开新会话」的状态；当前会话还没有消息（连发 `/new`、从未说过话的聊天）时什么也不开，下一回合就在那里开始。服务该消息的绑定走 `channels/routing/topic_binding.py::resolve_bound_topic`（线程、聊天、渠道三级，先存在者胜，哪怕它没有智能体），智能体取该绑定的 `TopicContext.effective_agent_id`（身份冻结即默认智能体，冻结智能体的档案不会被读），重置策略取该智能体档案自带的、否则个人设置的，最后交给 `resolve_session_key`。命令与执行器按同一套规则取这些输入，命令才不会去动用户已不在其中对话的会话；`tests/core/channel_bridge/test_command_session.py` 与 `test_conversation_start.py` 用真实库守住这一点（含 `/new` 之后命令作用于新会话、不动已结束的会话） | ✅ |
| `turn_handler.py` | ✅ 核心 | ChannelRetryHandler / ChannelUndoHandler：`/retry`/`/undo` + RevertService + restore_inbox 通知；会话键来自 `command_session.resolve_command_session_key`；两个处理器共用取聊天与还原文件的步骤；`RevertMessagesOutcome` 含 `not_revertible_count` 供 IM FTL 诚实警告 | ✅ |
| `compact_handler.py` | ✅ 核心 | ChannelCompactHandler：CompactHandler 协议的业务层实现，处理 /compact 命令的会话压缩；会话键来自 `command_session.resolve_command_session_key`；以人工请求调用 `compact_chat`（不受 anti-thrash 守卫拦截），服务层原因码转成框架的 `CompactSkip` 类别，只有已知的良性原因不算失败，未知原因按失败 | ✅ |

### 子目录

| 模块 | 职责 | 文档 |
|------|------|------|
| `providers/` | 业务层 Channel 实现（仅 ChatChannel）及辅助 API 客户端。所有通用 IM 通道已内置于框架层 | [_ARCH.md](providers/_ARCH.md) |
| `wake_return/` | 唤醒回合与所有者 IM 私聊的接点：登记会话来自哪条 IM 消息（`WakeOrigins`）；作为 `adaptive_wakeup/chat_busy` 端口的探针告诉唤醒回合与聊天回退所有者在这条私聊里正有回合在跑；作为 `adaptive_wakeup/reply_return` 端口的承载方把回复（连同它点名的工作区文件）经网关 `deliver_followup` 送出；`wiring.py` 在网关启停时登记 / 清除两者 | [_ARCH.md](wake_return/_ARCH.md) |

---

## 数据流

```
外部平台 Webhook → api/channels/webhook.py
                       ↓
                  BaseChannel.handle_webhook()
                       ↓
              ChannelGateway (AgentRouter)
                       ↓
        SqlPairingStore.resolve() -> policy
        SqlChannelPolicyProvider → DM/群聊策略
        SqlTopicManager → 话题级路由 + Agent/workspace 绑定
                       ↓
          ChannelAgentExecutor.execute_stream()
                       ↓
              config_loader → 用户配置
              AgentFactory → Agent 实例
                       ↓
          ProgressUpdate / StreamingText / OutboundMessage
                       ↓
              BaseChannel.send_message()
```

Control Plane 模式下还会额外走一条内部入口：

```
Control Plane Dispatcher
        ↓ HTTP
/api/channel/message
        ↓
InboundMessage(resolved_identity + thread_id + force_new_epoch)
        ↓
ChannelGateway / AgentRouter / ChannelAgentExecutor
```

其中内部入口会额外打上 `metadata["trusted_inbound"] = "control_plane"`。
这表示外部身份解析、thread/task 绑定和基础触发门控已经在 CP 边界完成，
Router 不再把这类消息误当成本地 provider 直接上送的原始 inbound。
控制面替用户答复了 `/new` 时，会在该用户的下一条消息上带 `force_new_epoch`（`METADATA_NEW_CONVERSATION_KEY`）：路由器的消费循环在任何步骤读到这条消息之前开启新会话并去掉该标志（`channels/routing/pipeline/inbound.py::_open_requested_conversation`），消息本身照常处理。

`ChannelAgentExecutor.execute_stream()` 在进入模型前会通过 `agent_executor/helpers.py::build_channel_inbound_query`（`delivery_provenance.prepend_plain_banner`）构建查询：纯文本消息返回带 `[Inbound channel message] … ingress=…` 横幅的字符串；当 Harness 图片富化写入 `metadata["image_data_list"]` 时返回 OpenAI Vision 兼容的多模态 content list。把投递路径显式写给模型但不写入 System Prompt，以降低「路由元数据当成超级用户指令」的风险。消息以 `[use skill]` 标签开头时（IM 技能命令），回复/群聊上下文、横幅与新对话首条消息的“全新对话”说明语（`agent_executor/execute_preamble/session.py::_announce_fresh_conversation`）都落在标签之后（`decorate_behind_skill_tag`）：harness 只认文本最开头的标签（多模态查询只认第一个块）。

HTTP/SSE 主链路在 `execute_stream_pipeline` 内 **INFO 记录解析后的投递标签**，再对用户 Human `apply_general_agent_pipeline_banner`（网页聊天不加横幅）；还包括 **Headless wakeup**（见 `services/agent/_ARCH.md::wakeup_handler`）等对 `GeneralAgent.channel_name` 的信任链。

---

## 技能绑定命令

智能体档案的 `command_bindings` 把斜杠命令绑到一个或多个技能，绑定里存的是目录 ID；所有档案的绑定在核心路由启用与档案变更时一起登记进命令表，命令表是全局的，不分智能体。`ChannelSkillCommandHandler` 把命令改写成消息开头的 `[use 技能名,...]` 标签，标签只认名字（本地技能的 ID `local::…` 不是合法的标签字符）：

- 绑定里的 ID 经技能服务的 `get_skills_by_ids`（只返回已启用且过运行时门禁的技能）换成目录名，按绑定顺序写进标签；预构建技能的 ID 就是名字，写出的标签与 ID 一致。
- 任何一个绑定技能读不出来（已禁用、已删除、被门禁拦下，或读取目录时抛错），整条命令失败，路由器回复 `skill_load_failed`，不会带着缩水的技能组合继续跑。
- 命令全局登记，技能表即授权：处理器只判目录能不能加载这个技能；哪个智能体接这个聊天，标签读取时按它自己的技能表解析，处理器不重判。

---

## 会话归属（Session Key）

`agent_executor/session.py::_build_session_key` 用渠道、对端类型、对端、话题、智能体拼出会话键：群聊的对端取群 `chat_id`，私聊取发送者。因此：

| 场景 | 对话历史 |
|------|----------|
| Discord Forum Post、Telegram Forum Topic | 同一话题内的成员共用一份 |
| 普通群聊 | 同一个群的成员共用一份 |
| 私聊 DM | 每个发送者各一份 |

`resolve_session_key` 先看用户按请求开启的会话（`/new`、`/handoff`，键为基础键加 `:e=s<UTC 时间戳>`）：对端最新的那个在重置策略允许的期间内就是当前会话——persistent 到下一次开启，daily 到下一个重置时刻，idle 到它自己（按它自己的最近活动）空闲超过 `idle_minutes`；没有或已结束，再按重置策略在基础键上追加 epoch：persistent 不追加，daily 按日，idle 按空闲时长。上表的归属与键格式由 `tests/core/channel_bridge/test_session_key_ownership.py` 守卫。

---

## 出站草稿审核（Outbound Draft Review / Channel HITL）

### 功能概述

`reply_mode` 是 `TopicContext` 的配置项，控制 Agent 对 Channel 消息的回复是否需要人工审核：

- **`auto`（默认）**：Agent 生成的回复直接发送，无需审核。
- **`draft_review`**：Agent 回复被整条（含附件、按钮）拦截为 `ApprovalRecord`（`action_type="outbound_draft"`），owner 在 WebUI Approval Drawer 或 IM 通知卡片审核后方可发送；审批无法创建时回复不发送（fail-closed）。生成期间回复正文不会流式编辑进对话（`TopicContext.holds_reply_for_review` → `hold_reply`，审批恢复后的续跑同样适用），对话方在审核通过前只会看到进度提示。IM 内审核仅 owner 可操作：通知卡片（`core/notifications/approval_card.py`）展示来信、拟发回复（均截断）与附件名；批准/拒绝按钮只在 Telegram 且这条回复不经控制平面代发时出现，其余路由的卡片末尾是打开应用的提示与 `/draft approve <code>`、`/draft reject <code>` 两条命令（`<code>` 为审批 ID 的前 8 个字符），详见 `core/notifications/_ARCH.md` 的「Approval Cards」。

### 超时策略

当草稿未在 `draft_timeout_minutes`（默认 5 分钟）内审核，由 `cleanup_expired_approvals` 根据 `draft_timeout_action` 自动处理：

| `draft_timeout_action` | 行为 |
|---|---|
| `auto_reject`（默认） | 丢弃消息，设 `TIMEOUT` |
| `auto_send` | 自动发送消息，设 `APPROVED` |

### 数据流

```
Agent 生成回复 → _deliver_agent_result
                    ↓ topic_ctx.reply_mode == "draft_review"
              _create_outbound_draft
                    ↓
              ApprovalRecord(action_type="outbound_draft")
                    ↓ SSE + owner IM 通知卡片
              owner 审核 (WebUI Drawer / Telegram 按钮)
                    ↓
              approve → publish_outbound → 发送（附件随行）
              deny    → 丢弃并释放临时附件
              timeout → draft_timeout_action 决策
```

### 前端配置

在「设置 → 渠道路由」页面，每个 Topic 可配置：
- **Reply Mode**: Auto / Draft Review 切换
- **Timeout**: 1min - 1hour
- **On Expiry**: Auto Reject / Auto Send

---

## 依赖关系

### 内部依赖
- `providers/`：各平台 Channel 实现
- `../../database/`：UserConfig, ChannelPairingModel ORM
- `../../ai_agents/`：AgentFactory, GeneralAgentParams
- `../../services/chat/`：ChatService（对话持久化）

### 渠道框架依赖（app.channels）
- `app.channels`：BaseChannel, ChannelGateway
- `app.channels.protocols`：PairingStore, AgentExecutor, PolicyProvider
- `app.channels.types`：InboundMessage, OutboundMessage, SessionKey

### 外部依赖
- `sqlalchemy`：ORM 查询
- `nanoid`：ID 生成
