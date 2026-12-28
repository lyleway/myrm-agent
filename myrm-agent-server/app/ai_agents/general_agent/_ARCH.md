# ai_agents/general_agent 模块架构


---

## 架构概述

通用对话 Agent。提供通用 AI 对话能力，包含专用中间件（引用规则）和业务工具集成。通过 `prompt_mode` 支持两种模式运行（full/search，由系统决定），其中 search 模式实现快速搜索功能，无需独立的 FastSearchAgent；Fast Turn1 为 web_search + web_fetch + UECD 只读 file_read（不挂载记忆工具），browser 仅 profile `browser` 开关 opt-in。
历史会话召回在 GeneralAgent、Custom 与 Ephemeral JIT 子 Agent 均通过 `memory_search_tool(corpus=sessions)` ACL 启用（用户设置 `memoryEnableConversationSearch`，默认关闭；无痕模式禁用 sessions corpus，其它会话的 sessions 检索也读不到网页无痕会话）。Harness 只消费 Protocol，不感知数据库或产品身份语义。
LLM 装配阶段尊重用户在 WebUI 选择的主模型；不支持工具调用或 provider 报错时，由 harness `stream_recovery` 在运行时切换至备用模型（需用户配置 fallback）。
当前实现会优先消费渠道入口已经解析好的正式身份契约：
- `memory_channel_id`
- `memory_conversation_id`
- `memory_task_id`
- `memory_shared_context_ids`

这些字段由 Control Plane / 渠道入口预先解析后再下传给记忆装配层，分别映射到
`channel/conversation/task/agent` 作用域；仅当入口未提供时，才回退到运行时本地值。
其中 `task_id` 可以直接表达 thread/topic 边界，因此群组 topic、论坛线程、reply thread
不会在 GeneralAgent 这里退化成普通会话。这样 GeneralAgent 负责消费 binding，而不是重新发明外部身份边界。
如果 AgentProfile 定义了正式的 `memory_policy`，GeneralAgent 会把该策略随 binding 一并下传，
由 Harness 统一决定 recall 可见 scope 和私有记忆写入目标，避免在 API、渠道入口、Agent 运行时多处重复拼装策略。
如果入口解析到 Shared Context 绑定，GeneralAgent 只消费 `memory_shared_context_ids`；
Server memory adapter 会将其追加为 `shared:<context_id>` recall namespace，私有写入仍保持在 agent/channel/conversation/task 边界内。
同时，GeneralAgent 会在 server 业务层基于当前 query 和最近的人类消息生成
`compression_intent`，并把 `engine_params`（如 `max_tool_calls`、`max_bash_calls`）随运行时 context 一并下传给 harness 的上下文压缩与工具调用限额策略。
这样可以把“当前用户真正关注哪些文件、模块、目标，以及哪些工具调用刚失败过”保留在业务侧，
不把聊天语义耦合进通用框架。

`_build_runtime_context` 同时将 `workspaces_storage_root` 设为规范化后的 **`database.harness_dir`**，供 Harness `setup_workspace` 与惰性 `WorkspaceService` 对齐同一聚合目录。
---

## 文件清单

| 文件 | 地位 | 职责| I/O/P |
|------|------|------|-------|
| `agent.py` | ✅ 核心 | GeneralAgent 门面：初始化与流式执行入口；持有本回合的凭证轨道 `credential_track`，技能后端据此判定集成技能可用性；资源释放继承自 `lifecycle.py` | ✅ |
| `lifecycle.py` | ✅ 核心 | GeneralAgent 资源生命周期 mixin：`release_pooled_session()` 释放 per-turn 资源（外部 Agent 运行时池）但不关闭池化 SkillAgent/Browser；`close()` 全量 teardown（浏览器、执行器、harness SkillAgent、自建 runtime pool）；会话录屏信息采集；每一步释放各自受保护，单步失败只记日志、不阻断后续步骤；聊天的上下文文件归聊天、不归恰好跑它的 agent（后续回合要从中还原），两条释放路径都不删，聊天被永久删除时由 `chat_disposal` 清除 | ✅ |
| `mount_resolver.py` | ✅ 核心 | 渠道与 Profile 工具物理挂载解析器（`resolve_agent_mount`）：对齐 IM 渠道安全边界，剥离 Browser/Desktop 物理实例化与桌面控制提示词，根除 Token 浪费与工具幻觉被拒。 | ✅ |
| `factory/` | ✅ 核心 | Agent 实例组装包：`builder.py` 编排（LLM → 技能 → 工具 → 沙箱 → 中间件 → 提示词 → MCP 配置与技能状态 → create_skill_agent），`llms.py`/`skills.py`/`mcp_configs.py`/`runtime.py`/`middlewares.py`/`prompt.py` 分阶段实现，`support.py` 放工具/Kanban/回调构造；详见 [factory/_ARCH.md](factory/_ARCH.md) |
| `active_tool_groups.py` | ✅ 核心 | GeneralAgent enable 标志 → harness `TOOL_GROUP_MAP` 组名列表（技能显隐 + `AgentRuntimeSpec.tool_groups`）。 | ❌ |
| `kanban_tool_mode.py` | ✅ 辅助 | 解析 `KanbanToolMode`：TaskRunner 强制 worker（6）；chat 默认 orchestrator（3）；board CRUD 仅 REST/GUI | ❌ |
| `stream_pipeline.py` | ✅ 核心 | 执行流水线：POOLED 路径整个回合在 `guard_turn` 内，经 `coalesced_acquire(holds_turn_guard=True)` 复用或按指纹替换 `BuiltExecutionUnit`（恢复请求，即 query 为 `Command` 时，另带 `reuse_parked=True`：取上一回合停在中断上的单元，不论自己的指纹；装配前经 `continue_parked_security_overlay` 让恢复请求与该聊天停靠时存下的会话预设取更严的一方，因为答复的入口不一定是发出该回合的页面，也可能是预设不同的另一个标签页）；acquire 后 emit `turn_prewarm_*_clear`（agent：`still_warming`；memory：`brief_pending` 时 dismiss waiting）；`guard_turn` 串行同 chat；回合的最后一步（`finally`：正常结束、失败、取消都走）仍在 `guard_turn` 内经 `hand_back_pooled_unit` 把单元写回缓存并 release，回合以没等到答案的中断结束（逐个事件用 `approval_payload.event_awaits_answer` 判定，结论记在包装器上）时同时标为 parked，先经 `commit_pending_session` 提交草稿聊天行（新会话的行要到第一次生成事件才提交，覆盖须附在行上），回合的安全覆盖再在事件离开服务端之前由 `park_security_overlay` 存进 `chat_parked_overlays`，所以锁一放开，同 chat 的下一个回合拿到的就是写回后的单元（见 [execution_cache/_ARCH.md](../../services/agent/execution_cache/_ARCH.md)）；指定外部 Agent 直连（`force_external_agent`）整段交给 `forced_delegate.stream_forced_delegate`（在 delivery banner 之前分流，外部 CLI 收到的是用户原话，不带给主 Agent 模型看的路由横幅）；其余按 `channel_name` 给用户消息加 delivery banner（网页聊天不加，原样交给 agent）→ `SkillAgent.run`（整轮持有 `SleepInhibitor`，挂载桌面会话时同时保持显示器常亮），调用前 `_begin_snapshot_turn` 在后台启动本回合的工作区快照（工作区取执行器绑定的根 `declared_allowed_roots[0]`，没有工作区的智能体不建），与模型的第一个请求并行；启动本身出错只记 WARNING、不中断回合，回合的第一个动作会补取快照。当 `context["goal_provider"]` 存在时注入 `on_goal_terminal`/`on_loop_restart`/`on_goal_hold` 回调与相关 learnings 充实（回调注入只依赖 goal_provider；`on_goal_hold` 在提供方额度窗口停靠目标时通知宿主唤醒守护进程；`on_goal_terminal` 传入 `privacy_deep_scan` 启用 learnings 深度 PII 扫描） | ✅ |
| `forced_delegate.py` | ✅ 核心 | 指定外部 Agent 直连（`force_external_agent`）的实现：`_denial`（先 `sync_wrapper_security_inputs` 像普通回合那样重载有效策略的组成，再用 `agent_wrapper._security_config_for` 在请求覆盖下求值，交给 `delegation.direct_turn_denial` 判；与模型发起的委派同一份策略，只有 deny 拒绝，ask 是用户的点名确认）→ 懒建 pool 与可用性检查 → 把聊天更早的消息经 `delegation.relay_history`（用户同意共享对话时带 `consented`，来自请求的 `external_history`）变成「会话从头开始时才来取」的提供者交给 `_direct_delegate_stream` 转发；被拦下（按拒因：远程连接 / 会话预设 / 策略）、不可用、中途出意外三条失败路径都以带处置指引的错误事件收尾（`services/external_agents/delegation/errors.py` 的 `denied*` / `unavailable` / `failed`，会话语言），策略引擎的原话与异常只进日志，不换成主 Agent 或别的 Agent 作答；日志记路由目标与 chat id，不记用户消息内容 | ✅ |
| `config_builders.py` | ✅ 核心 | 分离出的配置构建器，包含运行时执行、隐私路由、环境变量解析。 | ✅ |
| `callbacks.py` | ✅ 核心 | 会话清理与持久化回调：`make_commitment_extraction_callback`、`make_loaded_skills_persist_callback`（turn-end 写入 `Chat.session_loaded_skill_names`）、`make_notes_persist` / `make_notes_load`、`make_summary_persist_with_wiki_archive`（compaction persist 后 Wiki 归档，绑 `on_summary_persist`）、`make_skill_review_callback(memory_enabled=…)`（后台技能复盘就绪回调；记忆关闭时丢弃 `semantic_memory` 类发现，只保留技能草稿；隐身会话由工厂不挂载该回调）。 | ✅ |
| `correction_propagation.py` | ✅ 核心 | 隐式纠错传播：`make_correction_propagation_callback` 两阶段检测用户纠正信号 → 结构化纠错提案 → 双目标路由：个人记忆经 `MemoryManager.submit_pending` 入 Harness `pending_records`（`resolution_action` 分派 STORE/CORRECT/DELETE，目标由召回语义记忆解析）、共享上下文写入提案（仅 add/update 且为语义/情景类型；policy `correction_auto_approve` 控制自动物化）；`build_correction_proposal_source_id` 提供幂等 source_id。 | ✅ |
| `tool_setup/` | ✅ 核心 | 工具装配包：`mixin.py` 组合八个工具族 mixin（skill/search/media/cron/memory/browser/artifact/computer），`base.py` 声明宿主属性，`common.py` 放模块级判断/构造辅助；详见 [tool_setup/_ARCH.md](tool_setup/_ARCH.md) | ✅ |
| `ask_question_result.py` | ✅ 辅助 | `format_ask_question_result`：ask_question 中断恢复后交给模型的工具结果；无答案（跳过或超时）时普通澄清按最佳判断继续，但文案明说「沉默不等于同意」、不得执行等该答案的不可逆或对外可见动作；`requires_confirmation` 签收表单则明确「未获批准、不得执行、不再追问」；每次无答案记一条 INFO 日志（只含 `requires_confirmation`，不含问题与用户内容） | ✅ |
| `external_agents.py` | ✅ 核心 | 外部 Agent 委托层（ExternalAgentsMixin；模块函数 `build_runtime_pool` 是每个跑委托回合的入口——聊天、看板任务——共用的池构造：注册已解析的后端，并接上该聊天或任务的 CLI 会话存储）。RuntimePool 初始化、CLI/ACP 后端注册、本地自动检测（请求热路径 `detect(include_version=False)`）、直接委托流式转发（提示词、图片落盘、更早消息的接力、事件翻译与失败指引都在 `services/external_agents/delegation/` 子包；`_direct_delegate_stream` 把调用方给的 `history` 提供者原样交给回合；回合里的图片在回合期间暂存为 CLI 读得到的文件、回合流关闭后删除；把会话语言传给翻译层）。两个入口（模型发起的 `invoke_acp_agent_tool` 与用户直连）取同一个委派工作区 `_delegation_workspace()`（聊天声明的工作区根，没有声明时用进程工作区），回合启动目录只来自它，提示词里不再写目录；也取同一份额外文件夹 `_delegation_roots()`（聊天此刻持有的可写授权，去掉工作区本身；只读授权不交给 Agent，因为交给 Agent 的文件夹它就能写），每个回合开始时现取、从不缓存——工具挂载时只传这个函数，人在对话中途授权或收回文件夹，下一个回合就生效，在 LangGraph 节点的上下文副本里也读得到（授权写进的是整个运行共用的那个对象）；挂载 `invoke_acp_agent_tool` 时另注入 `session_scope=chat_id`；两个入口都把同一类权限裁决者 `ChatPermissionBroker`（聊天 + Agent + 委派工作区）交给回合，外部 Agent 要做事时由该聊天里的人逐条决定；broker 同时带着这个聊天的常驻规则（`_permission_rules()` 装出 `ChatPermissionRules`：要有聊天 id 与生效的安全配置、且不是无痕聊天；规则判断用的文件夹每次请求都现取，即工作文件夹加聊天此刻持有的额外文件夹），看板任务的 broker 从不带规则。`needs_runtime_pool()` / `should_mount_invoke_acp_agent_tool()` 门控；chat scope 经 `runtime_pool_registry` 复用 pool + Facade turn lock；池带 `ChatCliSessionStore`，CLI 会话 id 随 chat 落库，服务重启后续接。RuntimePool fingerprint 对齐 `RuntimeConfig` 关键字段（含 `env/timeout/maxResponseChars/permissionMode/maxTurns`）。`agent_runtime_configs(agent_cfgs)`：每个可用 Agent 按它被运行的方式（命令、账号、模式）得到的 `RuntimeConfig`，不带 MCP 服务器、不需要池（读 Agent 已保存会话的那一侧用）。 | ✅ |
| `external_agents_cfg_fields.py` | ✅ 核心 | 外部 Agent 配置条目的字段解析层。`_auth_mode`（部署不允许订阅登录时一律解析为 `api_key`，不论存储的配置怎么写）/ `_permission_mode`（只认 `safe` 与 `allow_all`，其他取值——包括存下来的 `ask`、`bypass`——回落 `safe` 并记 WARNING）/ `_ask_mode`（配置里的 `askMode`：用户对契约之外的 ACP 命令声明的「会先询问」的会话模式，去掉首尾空白、空白即没有；已知 Agent 与非 ACP 的条目存着也不传给运行时）/ `_share_memory`（只有显式 `true` 才算同意）/ `_cfg_int` / `_turn_timeout`（单回合上限默认 1800 s，非正数视为未设置，且不超过 Gateway 总时长上限减 60 s，让运行时先自行结束并给出可读的超时提示）/ `_normalized_env` / `_account`（名字不合法的账号抛 `ValueError`），供 `external_agents_runtime_config.py` 组装归一化条目。 | ✅ |
| `external_agents_runtime_config.py` | ✅ 核心 | 外部 Agent 配置归一化层。字段的解析（认证模式、权限模式、`askMode`、记忆同意、回合超时、账号名）在 `external_agents_cfg_fields.py`，这里据此归一化一条配置：`askMode` 入池指纹，换模式即换池；RuntimeConfig 对齐指纹（已知 Agent 的 `type` 取契约通道 `effective_transport`，存下来的值不影响指纹）、本地 auto-detect 配置解析（`type` 与基线参数取自契约）、RuntimePool backend 注册（Agent 配置的 `account` 经校验、入指纹，注册时解析成该账号的 home 交给 `RuntimeConfig.account_home`；托管部署一律用 api_key 目录；配置的 `shareMemory`（只有显式 `true` 才算同意）经 `memory_server_for` 给该 Agent 一枚池寿命的只读记忆凭据，指纹把池所属的 Myrm Agent 纳入，换 Agent 或换同意即换池），供 `external_agents.py` 复用。池注册与 `runtime_configs`（每个可用 Agent 的 `RuntimeConfig`，不挂 MCP 服务器）共用同一个 `_usable_agents` 生成器，所以「池会注册谁」与「会话导入能读谁」不会不一致。 | ✅ |
| `blueprint_materializer.py` | ✅ 核心 | JIT 虚拟子 Agent 即时物化器，将会话级 `ephemeral_subagents`（含 display_name/theme_color）转换为 `SubagentConfig`。 | ✅ |
| `compression_intent.py` | ✅ 核心 | 从 query + 最近 HumanMessage + 历史 ToolMessage 生成聚焦文件、模块、目标提示、失败工具调用 ID，供 harness 压缩策略消费。 | ✅ |
| `goal_learnings.py` | ✅ 核心 | Goal 终态回调工厂：`build_goal_terminal_callback` 在 Goal 终态时提取 learnings 存入 SemanticMemory（`memory_manager` 可选，memory 关闭时跳过提取但 dequeue 仍执行），`deep_scan=True` 时 learnings 经 LLM 深度 PII 假名化后入库（对齐会话记忆隐私承诺）；抽取输入只取各消息的可见文本（截图/附件不进入 prompt，无文本的消息不计入最少轮数）；发布 `GOAL_TERMINAL` ServerEventBus 事件（触发 IM 通知），并 dequeue 下一个排队 Goal（回调在产生终态的回合下最后裁决处被排期，该回合此时还在收尾、provider 可能还登记着也可能已归还，所以队列经 `GoalRegistry.resolve_provider` 从存储读，再触发无人值守回合；触发时会话若还被收尾中的回合占用，启动会有界等待）；`build_loop_restart_callback` 的重启同样触发无人值守回合，启动失败时与其他续跑入口一样进 NEEDS_HUMAN_REVIEW。`retrieve_relevant_learnings` 为新 Goal 检索历史经验。 | ✅ |
| `llm_factory.py` | ✅ 辅助 | LLM 实例工厂（main/lite/fallback/safety_fallback；ManagedLLM 包装 main/lite；**stream_fallback_llm** 供 StreamExecutor；保留独立 `lite_llm` 不按主窗比例整机换模，`apply_lite_managed_fallback` 包装 lite 回退） | ✅ |
| `mcp_vault_handler.py` | ✅ 辅助 | Server 层 MCP 大结果 vault spill handler 工厂。`build_mcp_vault_handler(workspace_root)` 返回 `OversizedResultHandler` 闭包，由 `factory/mcp_configs.py` 注入到 MCP 配置；harness 在每次调用时按调用方设置的 `oversized_handler_scope` 取用（直连工具包装与脚本路径各自设置，池化会话本身不持有），使 `_timeout_wrapper` 将该聊天的超量结果持久化至该聊天自己的 ArtifactVault 而非截断丢弃。 | ✅ |
| `agent_middlewares/citation_rules_middleware.py` | ✅ 辅助 | 引用规则中间件；search 模式跳过注入；full 在有 UNTRUSTED 来源时注入 |
| `tools/_tool_layer_bootstrap.py` | ✅ 核心 | Server 专属工具向 harness `_TOOL_LAYERS` 注册（channel_notify、image/video/tts media 工具、artifact_publish） |

---

## 依赖关系

- `myrm_agent_harness/agent/`：Agent 基础实现
- `app/ai_agents/prompts/`：共享提示词
- `app/ai_agents/agent_middlewares/`：共享中间件
- `app/services/chat/conversation_search_service.py`：当前 Agent 运行绑定的历史会话召回 Provider。

## 边界约束

- `compression_intent` 的生成属于 server 业务语义：依赖当前 query、最近用户轮次和产品对“任务重点”的理解。
- harness 只负责消费标准化的 `compression_intent` 并执行通用压缩，不负责推断业务目标。
- harness 的 `conversation_search/` 模块只定义 Protocol/DTO、formatter 与单元测试工厂；产品 Turn1 经 `memory_search_tool(corpus=sessions)` ACL。Server 负责 DB/FTS5/Agent 身份过滤与摘要读取。
- control plane 不生成语义型压缩意图，只负责调度、隔离、资源和运行基础设施。
