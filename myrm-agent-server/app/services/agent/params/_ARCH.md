# app/services/agent/params 模块架构

Agent 参数转换层。将 HTTP 请求转换为 GeneralAgentParams，处理模型解析、API Key 查找、智能路由和配置组装。
转换按固定顺序分阶段执行：模型槽位 → 路由 → 数据源 → Agent profile → 模型补全 → 会话上下文 → query 富化 → 工具挂载，`converter.py` 只做编排与最终装配。
Web 前端的 `enable_memory` 会在这里进入 Server 业务参数，统一控制记忆工具、历史会话召回和自动记忆提取开关。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `workspace_resolve.py` | 辅助 | Chat 级 harness workspace JIT 解析、DB 回写与 Agent 模板物料（`template_workspace_files`，存储格式与释放逻辑见 `services/plugins/template_workspace.py`）安全解压；纯函数 `chat_session_id` / `chat_id_from_session_id`（chat 与 agent 运行会话键 `chat_<id>` 互转，后者只去掉一次前缀；审批、一次性凭据暂存与后台完成回流据此对齐）、`default_chat_workspace_path` / `default_workspaces_root` 不落盘，供 Context Guard 在新会话（尚无 DB 行）把超长提示词溢出到 Agent 实际所在 workspace，并作为 spillover 清扫根目录 | ✅ |
| `converter.py` | 核心 | HTTP 请求到 GeneralAgentParams 的主编排：按固定阶段调用 `conversion/`、`routing/` 与 `enrichment/` 并装配最终参数（返回 6 元组含 `routing_reason`）；`regenerate_instruction` 在 fast / agent 两种模式下都作为 `[Regeneration guidance: …]` 追加到 user_instructions；请求级安全覆盖（会话预设、远程准入、/learn 标记）装配为 `SecurityOverlaySpec` 随参数下发，在 learn 重写之后一次性 `apply` 到已保存的 securityConfig（实现见 `core/security/session_overlay.py`）；隐身会话在此统一关闭 `enable_wiki`；`enable_web_fetch` 在 query 富化之前由 `resolve_enable_web_fetch` 推导一次，同一个值既交给 `enrich_query`（决定 `@url` 引用片段指向 `web_fetch_tool` 还是报未读）又写入 `GeneralAgentParams`（决定该工具是否挂载），消息不会把模型指向它没有的工具。 | — |
| `conversion/` | 子包 | 六个装配阶段：模型槽位（`model_plan`）、数据源（`sources`）、Agent 能力包（`profile_apply`）、会话上下文（`chat_context`）、工具面（`tool_surface`）；阶段顺序由 `converter.py` 持有 | [conversion/_ARCH.md](conversion/_ARCH.md) |
| `routing/` | 子包 | 路由阶段（`turn_routing`）+ 跨请求路由记忆（`routing_memory`）：specialty / 复杂度 / 重试升档 / HITL resume 复用 | [routing/_ARCH.md](routing/_ARCH.md) |
| `routing_memory.py` | 门面 | 路由记忆的对外门面：re-export `routing/routing_memory.py` 的公共 API，供 `stream_session` / `chat_repo` 等包外调用方使用 | ✅ |
| `enrichment/` | 子包 | 消息富化：`pipeline`（archive restore / @mention / 上传同步 / @agent 委派 / /learn / 溢出）、`archive_restore`、`upload_sync` | [enrichment/_ARCH.md](enrichment/_ARCH.md) |
| `model_config/` | 子包 | 模型配置解析：`resolvers`（ModelSelection → ModelConfig）、`providers`（providerId 规范化与密钥查找，显式加载 shared remap） | [model_config/_ARCH.md](model_config/_ARCH.md) |
| `mention/` | 子包 | `@` 引用展开：`pipeline` 管调度顺序、单条消息引用上限（超出的以 `<omitted_references>` 点名并聚合成一条 `reference_limit` 告警）与 token 预算告警（`injection_over_budget`），`references/` 每类引用一个处理器，字节预算由各处理器按 `xml._can_inline` 判定 | [mention/_ARCH.md](mention/_ARCH.md) |
| `reference_warnings.py` | 核心 | `ContextReferenceWarning`：一回合 `@` 引用的用户提示，由 `code`（`reference_limit` / `workspace_unavailable` / `injection_over_budget`）加数字 `params` 构成；`to_stream_event()` 是 `context_reference_warning` 事件的线上形状。服务端只陈述发生了什么，事件里没有句子，句子由客户端按界面语言取 `chat.fileMention.warning.*` | ✅ |
| `models.py` | 核心 | Pydantic 请求模型（AgentRequest, ModelSelection, …），含 `use_workflow`、`workflow_template_id`、`workflow_template_args`（pinned DW rerun）、首轮一次性 `workspace_dir` 绑定、前端记忆开关、`reasoning_display_mode`、`active_moa_preset_id`、GUI @ 结构化引用、archive restore、`kanban_default_board_id`、`tool_gateway_config`、`turn_capability_telemetry`、`security_preset`；`user_instructions` 由客户端合成（全局指令、伙伴介绍），智能体人设由服务端追加，会话级改写走 `agent_config.system_prompt`。 | — |
| `mcp_selection.py` | 核心 | Per-agent MCP server+tool 过滤。`apply_agent_mcp_selection()` 按 `mcp_ids` 过滤服务器、按 `mcp_tool_selections` 注入 `tool_include`；`coerce_tool_selections()` 规范化原始元数据。被 converter（经 `conversion/profile_apply`）/executor/agent_bridge/eval/custom_agent_factory 五个入口统一调用 | ✅ |
| `helpers.py` | 辅助 | 文本提取与追加：`_extract_text_from_query` 取纯文本，`_append_text_to_query` 向 query 追加服务端上下文块并返回副本、不改入参（请求自带的 query 同时是首轮草稿消息的原始输入，原地改写会把 mention / 上传块写进持久化历史）；`_requested_privacy_params` 提取请求自带的隐私字段（converter 再与已保存设置合并：请求写明的优先，没说的跟随设置）；`_extract_code_execution_network` 读取个人设置里的代码执行联网偏好（非布尔值一律视为未设置，交给服务端默认）；`_declared_capabilities` 合并多份安全配置里声明的能力名 | — |
| `media.py` | 辅助 | 把用户保存的图像 / 视频 / 语音选择（`personalSettings` 的 `imageGeneration` / `videoGeneration`，语音设置的 `tts*`）解析成 provider 可用的生成参数，只处理智能体启用的媒体工具；没有选择、或选择已不在目录内时返回 None，不补默认模型；密钥优先取选择自带的，没有则取已配置 provider 的（xAI 再回退到会话凭据） | — |

## Uploaded File Workspace Sync

- 前端通过 `AgentRequest.uploaded_file_ids` 传递本次消息附带的文件 ID 列表。
- `enrichment/pipeline.py` 在 workspace 目录确定后调用 `sync_uploaded_files_to_workspace()`，将超过 100KB 的文件与所有图片从 StorageProvider 复制到 `{workspace}/_uploaded/`。
- `@` 引用的上传 / 生成文件，正文放不进 `<mentioned_files>`（超过单文件 100KB、合计 500KB 已用尽、文档超限或无可抽取文字、二进制）时，`mention/references/stored_file.py` 把文件 id 记在 `MentionContext.unread_stored_file_ids`，经 `_build_mention_reference_context(unread_stored_file_ids=…)` 交给 `enrichment/pipeline.py`；它把这些 id 排在附件 id 之前、去重后一并同步，且不论大小都复制（`always_sync_ids`），模型凭同一个 `<uploaded_files_in_workspace>` 条目的路径读取。放得进去的引用不复制、不列出；该拷而没拷成的（字节预算用完、存储里已没有它、读不到内容、写盘失败）改在 `<uploaded_files_not_in_workspace>` 块里按名称列出并写明没有路径，模型据此告诉用户读不到，不再到处找一个不存在的路径。
- 归档恢复：`enrichment/archive_restore.py` 校验 `archive_restore_actions` 并注入 XML；`enrichment/pipeline.py` 在参数转换期调用。
- 文件路径以 XML 标签注入 user message 的 query context，不影响 system prompt 和 tool definitions 的 prompt cache 前缀：
  - 所有文件（含大型 PDF/Office 文档）：同一个 `<uploaded_files_in_workspace>` 标签，Agent 用 `file_read` 读文档本身；不按类型或大小分流，也不引导入库
- 安全保障：文件名清洗（去除路径分隔符和空字节）、200MB/chat 总量限制、20 文件/请求限制、同名文件自动编号。

## @codebase Mention

- 前端 `@codebase` 经 `MentionReferenceRequest(type="codebase")` 进入 `mention/references/codebase.py::_codebase_overview_part`。
- Server 侧 **轻量 os.walk 扫描**（无 SQLite/FTS/向量索引），输出文件数与扩展名分布，并提示 Agent 使用 `grep_tool` / `glob_tool` 探索代码。
- 注入 XML 类型为 `codebase-overview`；扫描上限 10,000 文件，排除 `.git`、`node_modules`、`.myrm` 等目录。
- 工作区代码探索 SSOT 为 harness meta tools `grep_tool` / `glob_tool`（随运行的文件访问模式挂载），见 `app/services/context/_ARCH.md`。

## prior_chat (@chat:) Mention

- 前端 `@chat:` 经 `MentionReferenceRequest(type="prior_chat")` 进入 `mention/references/prior_chat.py::_prior_chat_part`，从 FTS recall 索引注入 summary+snippet。
- `@chat:` picker 走 `GET /chats/recall/search`（conversation_recall SSOT，与 inject 同索引）；Cmd+K 仍走 `/chats/search` 消息级发现。
- `mention/references/prior_chat.py::_prior_chat_part` 在 recall doc 缺失时 lazy `rebuild_chat`；错误码区分 unavailable / excluded / incognito；incognito 只拒绝网页无痕会话（`source == "web"`），外部转录导入的会话借用无痕标记只为不进侧栏，选择器会列出它，引用同样放行。
- `enrichment/pipeline.py` 在 workspace 尚未就绪时仍注入 `prior_chat`；file/workspace 引用跳过并写入 `workspace_unavailable` 告警。prior_chat 路径不使用 workspace 内容，fallback 见 `mention/references/prior_chat.py::_MENTION_PRIOR_CHAT_FALLBACK_WORKSPACE`。
- 注入 append 到 user query 的 `<mentioned_files>`，不修改 system prompt / tool schema（prompt cache 安全）。

## artifact_range Mention

- 前端表格/文档选区经 `MentionReferenceRequest(type="artifact_range")` 协议接受，`range`（范围标签）与 `content`（选区文本，字段级 500KB 上限）由前端产点直传。
- `mention/references/artifact_range.py` 消费分支：content 存在且满足 inline 预算（100KB 单条 + 500KB 总量）时以 `type="artifact-range"` XML 注入选区内容；content 缺失降级 `empty selection` error 标签；超预算输出 too-large 元数据标注。

## Typed Archive Restore

- `AgentRequest.archive_restore_actions` 接收前端结构化恢复动作，作为归档范围恢复的控制协议。
- `enrichment/archive_restore.py` 提供流式入口预校验；`enrichment/pipeline.py` 参数转换期物化并注入 query。单请求最多 3 个恢复范围；校验成功才把精确范围注入本轮 Agent 输入，并返回不含正文的 restore result 元数据供 SSE 结果卡片展示。
- 前端请求使用 snake_case `archive_restore_actions[].restore_arg`，Server Pydantic 模型接收后传入 harness 恢复上下文构建，不依赖 camelCase 边界字段。

## General Agent tool loading（非 fast Web、Channel/IM）

- **轨道**：默认 Saved Agent、Channel/IM/Cron/Kanban/Eval/Voice 等非 fast Web 入口。
- **CORE file/bash**：Harness `myrm-agent-harness/src/myrm_agent_harness/agent/tool_management/tool_layers.py` CORE 层 Turn1 eager；前端无开关。
- **Server 执行层**：`resolve_builtin_tool_flags()` 后调用 `tool_mount.resolve_agent_mount()`，再传入 harness `get_meta_tools`。
- **Web Search 挂载**：`conversion/tool_surface.py` 只看搜索配置与档案：有搜索配置，且档案的 `enabled_builtin_tools` 含 `web_search`，才挂载 `web_search_tool`；结果放在 `ToolSurface.enable_web_search`，`converter.py` 原样写入 `GeneralAgentParams.enable_web_search`。档案里取消勾选联网搜索，即使服务商健康也不挂载。转换期不探测搜索服务商：服务商连不上时由搜索自身在运行时报错，需要提前拒绝或告知的入口（如渠道）在各自的执行前置阶段探测。当档案含 `web_search` 且初始未拿到搜索配置时，主动触发 `invalidate_user_configs_cache()` 与 `reload_user_configs()` 刷新配置。
- **Channel/IM**：仅绑定 General Agent（`SqlTopicManager.bind_topic` 拒绝 `prompt_mode=search`；`resolve_topic` / `get_all_topics` 读时清除 legacy Search 绑定）；未绑定时 `DEFAULT_ENABLED_BUILTIN_TOOLS` + baseline。
- **persist 语义**：`enabled_builtin_tools` 不含 `file_ops` / `code_execute`；写入 DB 时 strip baseline ID。

## Search/Fast（Web `action_mode=fast`）

- **唯一不挂 bash 与文件写入类工具的入口**：`conversion/tool_surface.py` 在 `action_mode=fast` 时 `resolve_agent_mount(WEB_FAST, …)`，设 `prompt_mode=search`，并把 profile 覆盖为空 builtin 工具集：skills / MCP / subagents 置空，`max_iterations` 30、`engine_params.max_tool_calls` 8（两个数字与 Quick Search 预置体共用 `builtin_specs/search.py` 的 `FAST_SEARCH_MAX_ITERATIONS` / `FAST_SEARCH_MAX_TOOL_CALLS`），记忆策略重置为默认（已保存的智能体档案里的策略不带入这一轮）。仍挂载 **UECD 只读** `file_read_tool`（`.context/{chat_id}/evicted/` + `_uploaded/`），不挂载 write/edit/glob/grep/bash。媒体生成、外部 Agent、embedding 由 `converter.py` 在装配阶段按 fast 置空。
- **搜索开关**：`ToolSurface.enable_web_search` 取解析结果 `search_cfg is not None`，不看档案里的 `web_search`；没有搜索配置时记 warning 并按未启用处理，不会凭空打开搜索。
- **请求里的 `search_depth`**：旧客户端可能还带这个字段，`AgentRequest` 不再声明它，按未知字段忽略，快速模式只有一档预算（`ST/services/agent/test_tool_surface_fast_mount.py` 固定）。
- **Turn1 工具**：`web_search_tool`、`web_fetch_tool`；`file_read_tool`（UECD 只读，读 evicted spill + `_uploaded/`）。**不挂载记忆工具**：`ToolSurface.memory_recall_mode=RecallMode.CONTEXT`，用户记忆只通过注入的 `<user_memory_context>` 块到达模型（没有记忆保存/管理/搜索工具，历史会话搜索随之不可用），后台自动抽取不受影响。**不默认 bind browser**；browser 仅当用户选用带 `browser` 开关的 Agent profile 时加载。
- Browser 开启时，`browser-automation` peripheral skill 在 `AgentFactory.create_general_agent` 合并（非 `conversion/tool_surface.py`），保证 Cron/Channel/Kanban 与 Web 一致；`prompt_mode="search"` 跳过绑定。
- Quick Search 预置 Agent（`builtin_specs/search.py`）供 Web UI 选用；非 fast Web 聊天仍加载 General CORE，仅 prompt/skills 走 search 语义。
- SSOT：`myrm-agent-server/app/services/agent/builtin_specs/builtin_tool_ids.py`（全局默认 4 项开关）；Fast 模式运行时覆盖见 `conversion/tool_surface.py`。

## 隐身会话（incognito）

- `converter.py`（装配阶段）在 `incognito_mode` 下把 `enable_wiki` 置为 False，与会话检索、记忆自动提取的隐身归一在同一处完成。Wiki 工具、长回复自动归档、压缩后归档都以 `params.enable_wiki` 为开关，转换器是这几个开关在隐身下归一的唯一收口点。
- 隐身会话的消息与普通会话一样落本地库：标题与消息预览不存（`chat_repo/`），侧栏、搜索、召回、追赶收件箱与记忆导出都排除它，闲置满 1 小时由 `services/chat/chat_retention.py` 永久删除。

## Smart Routing（routing/turn_routing.py）

- 触发条件：`light_model_selection` / `reasoning_model_selection` 任一存在时调用 harness `route_task`，三档模型路由（SIMPLE / STANDARD / REASONING），产物覆盖 `model_cfg` / `fallback_model_cfg` 并返回 `routing_tier`。
- 两阶段判定（引擎语义 SSOT 见 `myrm-agent-harness/.../toolkits/llms/routing/_ARCH.md`）：规则评分优先；规则无法判定时走 **LLM judge**。judge 模型取自 `lite_model_selection` 解析出的 `lite_model_cfg`，经 `llm_manager.get_llm_from_config(lite_model_cfg.model_copy(update={"temperature": 0.0}))` 创建 —— 只传 config 一个位置参数，`api_keys` / `credential_pool_strategy` 由 manager 内部从 `ModelConfig` 字段自动提取；judge 是**确定性判定角色**，创建时固化低温 0.0（与 harness 评估器一致，保证分类稳定），`temperature` 走「顶层优先合并 model_kwargs」统一语义。
- 可观测：每次路由决策的 `Smart routing:` 日志含 `routing_ms`（`route_task` 耗时，含 judge 调用）。
- 降级策略：judge 创建失败仅回退规则路由（`logger.warning` 可观测，不阻断主流程）；整个路由块异常时回退默认模型并 `logger.warning`。
- 会话动量与纠偏：`chat_id` 历史档位供 momentum 与 complaint-up 升级（无指令的 regenerate 抬档；带指令的 regenerate 不升档）；重试只抬高本回合的档位下限，不向任何全局状态写入惩罚。抬档由 `routing/routing_memory.complaint_floor()` 决定：自动挑选的 light / reasoning 槽位不排除主模型，名义上的下一档可能就是刚答过的那个模型，所以从被重试回合的回答自己持久化的档位起（`routing/routing_memory.load_retry_baseline()` 取该回合最新一条记了档位的回答，回合末尾系统自己追加的行不算回答、会被跳过；该回合没有任何记档位的回答——fast 模式、固定模型——即跑的是主模型，按 STANDARD 起），跳到第一个模型配置（model / base_url / temperature / reasoning_effort / model_kwargs / wire_protocol，不含密钥与上下文窗口）与上一答案不同的档位；已无更强档位时下限停在上一档，原因由 `min_tier_escalation(...)` 改写为 `retry_floor_held`（前端对未知原因不展示，不会谎称“已升级”）；无历史时同样从 STANDARD 起。`routingTier` 列同时存放 complexity 档位与 specialty 槽位命中值，`routing/routing_memory.load_recent_routing()` 按枚举分流后分别传给 `route_task(recent_tiers=)` 与 `route_task_specialty(recent_specialties=)`。
- HITL resume 连续性：审批 / 计划确认的 resume 请求体只带主模型选择、不带路由槽位，若重新路由会让被中断回合在另一个模型上继续（provider 缓存按模型隔离，等于冷缓存）。`orchestrator_turn_body` 在每个非 resume 用户回合后调用 `remember_turn_routing()`；`routing/turn_routing.py` 遇到 `resume_value` 时经 `resolve_turn_routing()` 复用该回合的模型、fallback、档位与原因并跳过两段路由。记忆为进程内 LRU（与 `ApprovalTimeoutScheduler` 同一单进程假设），主模型选择变化、记忆缺失或槽位模型不可解析时退回重新路由。prewarm / wakeup / OpenAI 兼容入口不读写该记忆。
