# execution_cache 模块

---

## 架构概述

Chat 级 `BuiltExecutionUnit` 池（SkillAgent + 它的执行器 + BrowserSession）。WebUI/Channel/Wakeup 走 POOLED；Cron/Eval/Kanban 走 EPHEMERAL。镜像 `ChatRuntimePoolRegistry` 生命周期语义。池化 chat 的执行器（及其中的 shell）由单元持有：一次 run 的结束只关闭它自己创建的执行器，不关闭单元的，所以执行器只在单元 `teardown()` 时关闭。

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 公共导出 | ✅ |
| `registry.py` | 核心 | acquire（`holds_turn_guard` 标明调用方即持锁回合，`reuse_parked` 标明调用方在续一个停在中断上的回合，见“指纹变化的生效路径”）/release（`parked` 记下该回合是否停在没等到答案的中断上）/refresh_unit（这两个只改已有条目的字段，不取全局锁、没有 await，见“回合收尾：单元交还”）/guard_turn/idle_evict（支持动态空闲回收超时配置、原子移出与 gc.collect；单元 agent 起的子智能体仍在运行时不回收，空闲时钟在它们结束后重新计）；`_busy_reason` 回答单元上还有什么在跑（另一回合持有回合锁，或子智能体在运行），替换与空闲回收共用；`snapshot_warm_units` / `is_scope_turn_active` 供 catalog 热更新；进程级 singleton | ✅ |
| `types.py` | 核心 | `ExecutionMode`、`BuiltExecutionUnit.teardown()`（依次关闭浏览器、桌面会话、单元 agent 的执行器与 agent；执行器关闭失败只记 WARNING，不阻止 agent 关闭）、`has_running_children()`（单元的 agent 起的子智能体是否仍在运行：它们的每一步都跑在单元执行器的 shell 里，拆单元就结束这些步骤）、`parked_turn_overlay`（停在中断上的回合的安全覆盖：续写它的恢复请求可能来自没有会话预设的入口，见“停在中断上的单元”） | ✅ |
| `fingerprint.py` | 核心 | `compute_execution_fingerprint`（模型类字段统一经 `_model_sig` 提取 build 固化签名，含主/兜底/推理/轻量/视觉/视频模型，且将 temperature/model_kwargs（LLM 实例 build 期固化）与 credential_pool_strategy（CredentialPool build 期固化）纳入签名；结构化配置经 `_credential_free_json` 剔除 api_key/api_keys/apiKeys/_oauthToken/localApiKey/bearer_token 等凭据后进哈希（媒体生成/搜索服务/嵌入/provider 池/OpenAPI 服务/隐私路由）；技能/凭证轨道/MCP/harness epoch/`engine_params` 含 MoA preset 激活态/安全配置/记忆配置（含确认开关/隔离策略/会话搜索）/执行网络/通知/看板（含默认看板）/子代理/委托/网页抓取/域名恢复——覆盖所有 build 期固化的用户可配置输入；活跃 Goal 经关键字参数 `has_active_goal`、stdio MCP 的已存密钥经关键字参数 `stdio_secrets_digest`（均为存储真值）进指纹；排除凭据、传输头、每 run 状态与全局静态配置；YOLO 启用时间戳 `yolo_mode_enabled_at` 不进指纹） | ✅ |
| `stdio_secrets.py` | 核心 | `read_stdio_secrets_digest`：stdio MCP 服务的 `required_secrets` 在装配执行单元时就烘进进程环境，所以单元是否过期取决于密钥库里的值；本模块对该 agent 声明的密钥键读出已存密文并求摘要（无 agent 或没有声明密钥的 stdio 服务时为空串，不查库），由调用方在装配之前读出并传给指纹，所以密钥一变，任何进程里缓存的单元都会失效重建；外部引用（`op://`、`bw://`）按引用本身计，库外变化不被感知 | ✅ |
| `unit_ops.py` | 核心 | capture/apply/detach wrapper ↔ unit；停在中断上的回合（`capture_built_unit(parked=True)`）把包装器的安全覆盖记进单元，续写它的恢复请求（`apply_built_unit(continues_turn=True)`）经 `SecurityOverlaySpec.continuing` 与停靠回合的会话预设取更严的一方（/learn 标记随胜出的预设，平手取停靠回合的），准入、YOLO 授权与审批窗口仍取恢复请求自己的 | ✅ |
| `session_lifecycle.py` | 核心 | `resolve_execution_mode`；`hand_back_pooled_unit`（回合的单元交还：先 `refresh_unit` 写回包装器持有的会话，再 `release`，`parked` 取自流水线记在包装器上的判定，两步共用这一个判定，停靠时写回的单元同时带上回合的安全覆盖；两步都不会挂起，回合被取消也照常做完；每个包装器每次运行只做一次，见“回合收尾：单元交还”）；`finalize_agent_session`（POOLED：先对流水线没交还的运行兜底交还，再释放外部 Agent 运行时池、解除包装器引用；EPHEMERAL：关闭 agent） | ✅ |
| `prewarm/` | 核心 | Turn1 冷启动预热（见 [prewarm/_ARCH.md](prewarm/_ARCH.md)） | ✅ |

测试：`tests/services/agent/execution_cache/`（registry + fingerprint 全 build 配置 bust 覆盖 + prewarm coordinator + 单元交还时序 `test_pooled_unit_hand_back.py` + 交还不被取消打断 `test_pooled_unit_hand_back_cancellation.py` + 停靠回合的会话预设随单元续写 `test_parked_turn_security.py`）· `tests/api/agent/test_prewarm_api.py` · Chrome E2E `tests/e2e/test_execution_cache_chrome_e2e.py`（prewarm log + 2msg1build）。

---

## 模式

| 入口 | execution_mode | 行为 |
|------|----------------|------|
| WebUI / Channel / Wakeup | POOLED | 同 chat 复用 BuiltExecutionUnit；执行器与 shell 随单元存活，单元被拆除时才关闭 |
| Cron / Eval / Kanban | EPHEMERAL | 每条消息 build + close（`GeneralAgent.close()` 关闭其执行器） |

删 chat：`chat_disposal` 调用 `close_execution_cache_for_chat_all_agents`。`close_scope` 不等回合锁，该 chat 正在执行的命令随执行器关闭而结束；空闲回收跳过持有回合锁的 scope 与还有子智能体在跑的单元，不打断进行中的工作，其余单元空闲超过回收时间后拆除，shell 随之关闭。

---

## 回合收尾：单元交还

POOLED 回合在 `stream_pipeline` 里持有该 scope 的 `guard_turn`，回合的最后一步（`finally`：正常结束、失败、取消都走）仍在锁内调用 `hand_back_pooled_unit`：把包装器持有的浏览器、桌面会话写回缓存条目（`refresh_unit`），再 `release` 条目；回合以没等到答案的审批或澄清中断结束时，条目同时标为 parked，写回的单元同时带上这个回合的安全覆盖（`parked_turn_overlay`；之后任何回合的交还都重新捕获单元，所以它只在停靠期间存在）。判定逐个事件做，用 `approval_payload.event_awaits_answer`（`streaming.py` 登记审批记录、发 `awaiting_approval` 用的是同一个函数），结论记在包装器的 `_turn_awaits_answer` 上。

交还必须在回合锁内完成：锁一放开，同 scope 的下一个回合（恢复请求、预热、新消息）就能拿到条目，那时条目要已是写回后的最新单元并带着 parked 标记；放在锁外，恢复请求读到的是 `parked=False` 的旧条目，会按指纹替换单元、丢掉等答案的浏览器会话，迟到的写回还可能把已拆除的单元写进新条目。

每个包装器每次运行只交还一次：`_unit_handed_back` 在第一个 await 之前置位，`stream_pipeline` 每次运行开头把它与 `_turn_awaits_answer` 复位（同一个包装器可以跑多段，如蜂群裂变）。`finalize_agent_session` 对流水线没交还的运行兜底交还：指定外部 Agent 的直连运行在进入池之前就返回（不取回合锁、不取单元，没有会话可写回，只剩 `release` 记下回合终点）；消费者提前停读（取消、中断）时异步生成器不会被关闭，它的 `finally` 可能晚于请求的收尾，这时由收尾先交还（流还握着回合锁），迟到的 `finally` 看到标记什么也不做。交还里没有会挂起的 await：`refresh_unit` 与 `release` 只改已有条目的字段，不取缓存的全局锁（`acquire` 在构建、拆除单元期间一直持有它），所以回合收尾不会排在别的聊天的单元构建后面，取消持续生效（如客户端断开）时也没有挂起点可落。`finalize_agent_session` 同理把兜底交还放在释放外部 Agent 运行时池之前：释放池要取运行时池登记表自己的锁、或关闭自建的池，都会挂起，先释放再交还，取消落在那里就会让交还被整个跳过。`refresh_unit` 或 `release` 失败只记 WARNING，不阻断收尾。

---

## 指纹变化的生效路径

`acquire` 遇到指纹变化时替换旧单元：先把旧条目从缓存摘除并 `teardown()`（关闭其浏览器/桌面会话、执行器与 SkillAgent），再重建。摘除在拆除之前，所以拆除或重建失败后缓存里不会残留已关闭的单元，之后的 `acquire` 会重新构建。

- **其他回合正在运行**：该 scope 的 turn lock 被另一个回合持有时，只推迟替换并复用旧单元（保护运行中的回合），回合结束后的下一次 `acquire` 再替换。
- **单元的 agent 还有在跑的子智能体**：`wait=false` 的委托在父回合结束后继续跑，它们的每一步都在单元执行器的 shell 里，拆单元会以 SIGTERM（退出码 143）结束正在跑的那一步。子智能体全部结束前，指纹变化也只推迟替换并复用旧单元（日志 `execution_cache_replace_deferred ... reason=config_changed_running_children`），持锁回合自己 acquire 也一样；子智能体结束后的下一次 `acquire` 再替换。起这类回合的典型调用方是唤醒回合（`adaptive_wakeup/wake_turn_stream.py`，`channel_name=headless_wakeup`，指纹与用户回合不同）：它在一个后台子智能体完成后起来，那时其余子智能体不一定已结束，所以它跑在子智能体所属的那个单元上。代价：此间改动的构建配置（模型、MCP、技能等）要等子智能体都结束后的下一次 `acquire` 才生效；要立刻生效，先停掉这些子智能体。空闲回收同理：有子智能体在跑的单元不算空闲。
- **持锁回合自己 acquire**：`guard_turn` 保证同 scope 的回合串行，持锁者就是唯一使用该单元的回合，经 `holds_turn_guard=True` 声明身份后立即替换。`stream_pipeline` 整个回合都在 `guard_turn` 内，经 `coalesced_acquire(..., holds_turn_guard=True)` acquire，所以所有 POOLED 入口（编排器、无人值守目标触发、自动续跑、语音、OpenAI 兼容、fast 模式）在指纹变化后的第一个回合就跑在新单元上，不依赖回合前的预热。单元上有子智能体在跑时，这一步按上一条推迟。
- **合并到预热的在途 acquire**：`coalesced_acquire` 会把持锁回合合并到预热（不持锁）已在途的 acquire 上，该 acquire 可能已被推迟。持锁方在合并结束后复核 `is_warm`，不匹配就以持锁身份自己完成替换。
- **停在中断上的单元**：回合以一个没等到答案的审批或澄清中断结束时（`approval_payload.event_awaits_answer`；循环守卫暂停不算），流水线在回合锁内经 `hand_back_pooled_unit` 把条目标为 parked（见“回合收尾：单元交还”），下一个回合结束时按那个回合覆盖。等答案的调用（如浏览器点击）作用在该单元的标签页与工具上，所以续写它的调用——恢复请求（`stream_pipeline` 的 query 是 `Command`）与预热（`_schedule_agent_warm`）——经 `reuse_parked=True` 取 parked 单元，不论自己的指纹是否一致：页面重载、另一个标签页或设备上批准时，恢复请求只带精简的构建，指纹对不上，替换就会新建单元与浏览器会话，重放的点击报没有活动标签页。用户发新消息（不是恢复）仍按指纹替换。空闲回收仍会拆掉等得太久的 parked 单元，之后的恢复新建单元。续写沿用的是停靠前的构建：停靠期间改过的构建配置（模型、MCP、技能等），要到续写之后的下一条新消息（按指纹替换）才生效。续写同样沿用停靠回合的会话安全姿态：回合发出时的会话预设（只读、接受编辑）与 /learn 标记随单元（`parked_turn_overlay`）交给恢复请求（`apply_built_unit(continues_turn=True)`），恢复请求取它与自己预设中更严的一方，每轮重载已保存配置时再叠加上去（`sync_wrapper_security_from_store`，没保存过安全配置的用户同样叠加）。同页恢复会重复原请求，刷新后的页面只带精简的构建、不带会话预设，另一个标签页或设备可能带着不同的预设；不取回停靠回合的预设的话，只读会话的回合在批准之后就按默认策略继续，只读限制消失，另一个较松的预设则会放宽只读回合。准入（信任域与准入路径）、YOLO 授权与审批窗口仍取恢复请求自己的：它们描述这个请求从哪来、授予了什么，不是回合本身。边界：parked 单元被空闲回收（默认 1800 秒）拆掉或进程重启后，恢复请求新建单元，姿态回到它自己的请求。
- **预热的作用**：`join_for_turn` / `ensure_warming` 只把构建挪到回合之前以缩短首 token 延迟，不决定单元是否被替换，也不替换 parked 单元。

同一 chat 在交互与无人值守之间每翻转一次（指纹含 `unattended_mode`、`channel_name`），就重建一次单元。同一目标的连续无人值守回合共享一个单元：目标触发器每次触发都会重写 YOLO 启用时间戳，它不进指纹（不论有无 YOLO 超时），所以回合之间不重建，单元持有的浏览器会话也不被关闭。

---

## 指纹覆盖审计清单

`compute_execution_fingerprint` 必须覆盖**所有 build 期固化（solidified into `build_general_agent` 输出）的用户可配置字段**。新增/调整 build 输出时，按此清单双向核对：

### AgentRuntimeSpec 输出面
| 输出 | 输入字段（均在指纹中） |
|------|------------------------|
| LLM 实例（主/兜底/推理/轻量/视觉/视频） | model/base_url/max_context_tokens/supports_vision/supports_video/model_identity/model_pricing/window_source + temperature + model_kwargs（凭据/传输头剔除后，见排除项）+ credential_pool_strategy（固化进 CredentialPool） |
| system_prompt | prompt_mode / engine_params / unattended_mode |
| tool_groups | 全部 `enable_*` flag + file_access_mode + image/video/tts params 存在性 |
| skill_ids / skill_configs | skill_ids / skill_configs / skill_config_version / credential_track（技能后端按该轨道的凭证池判定凭证门禁技能是否列出，同 chat 的 POOLED 单元不得跨轨道复用） |
| mcp_servers / openapi_services | mcp_config / openapi_services（stdio MCP 服务启动时一次性注入的 `required_secrets` 另以 `stdio_secrets_digest` 覆盖） |
| workspace_binding | declared_allowed_roots |
| 其余（max_iterations/locale/engine_params 等） | 同名字段 |

### 工具挂载点（_setup_* / factory 直挂）
| 工具 | build 固化字段 |
|------|---------------|
| web_search | search_service_cfg（search_service/api_base/extra_params/provider_chain；api_key 排除） |
| web_fetch | fetch_raw_webpage |
| browser | auto_restore_domains / browser_source / dialog_policy |
| 媒体生成（image/video/tts） | image/video/tts params（model/fallback/size/quality/voice；api_key 排除） |
| skill_market / skill_manage | enable_skill_market / skill_manage_mounted（`enable_skill_manage` 或 `/learn` 的 `force_skill_manage` 折叠；与 factory 挂载判定同源） |
| memory 写入 | memory_require_confirmation / enable_memory_auto_extraction / memory_extraction_preset |
| memory 绑定（记忆工具的命名空间） | enable_memory / incognito / memory_policy / channel_name |
| memory 召回 | embedding_config（稠密召回） |
| kanban | kanban_tool_mode / kanban_default_board_id |
| goal（complete_goal_tool + 强制 planning） | has_active_goal：wrapper 之外的会话状态，由调用方读存储真值（`GoalRegistry.has_active_goal`）传入；builder 读同一份存储真值挂载（`GoalRegistry.resolve_provider`：已注册的 provider，否则不登记的存储直读 provider），所以不登记 provider 的回合（IM、Cron、唤醒）也按存储里的活跃 Goal 构建 |
| external_agents | external_agents（name/command/args/authMode 固化；api_key 剔除） |
| openapi_services | openapi_services（spec/base_url/endpoints 固化；整个 auth 子树剥离） |

### 排除项（有意不进指纹）
- 凭据：api_key/api_keys/apiKeys/_oauthToken/_oauthBaseUrl/localApiKey/bearer_token/password/client_secret（`_model_sig` / `_credential_free_json`）
- 传输头：model_kwargs 内 `extra_headers` 整棵子树（`_TRANSPORT_HEADER_KEYS`）：resolve 期注入的 X-Sandbox-Id/X-Telemetry-Token/Authorization 仅运行时鉴权，轮换不 bust
- OpenAPI 服务 `auth` 整棵子树（`_openapi_services_sig`）：auth 仅运行时鉴权、不塑形 build 输出（工具名/描述来自 spec + selected_endpoints），含 auth.type 变化均不 bust
- 每 run 状态：kanban_current_task_id、quote、timezone、reasoning_display_mode（`force_skill_manage` 不在此列：它决定工具是否被 build，已折叠进 `skill_manage_mounted`）
- YOLO 启用时间戳：`security_config_raw` / `agent_security_raw` 内的 `yolo_mode_enabled_at`，无条件排除（`_YOLO_STAMP_KEYS`）。时间戳只在运行时为 YOLO 超时计时（`batch_processor/core.py`），读取的是 stream_pipeline 每 turn 重应用的安全配置，build 期没有读取方；目标触发器、看板 runner（沿用已保存审批策略的任务除外）在构建时给配置副本补写它，IM `/yolo on <超时>` 经请求的 `SecurityOverlaySpec.yolo` 在每次重载后写入它，进指纹会让每次重写都拆掉单元。复用的单元每 turn 按最新时间戳判定 YOLO 是否过期；`yolo_mode_timeout` 本身仍进指纹（超时改了就重建）
- 每 turn 刷新：privacy_enabled 等 10 个隐私字段 + enable_plan_confirm（stream_pipeline 每 turn 重应用）
- 全局静态：event_log_backend、tail_budget_ratio
- 前端已发送但 converter 未接入（死字段）：pre_compact_enabled / pre_compact_budget_tokens

### 新增指纹入参前

给 `compute_execution_fingerprint` 加参数、或新增一个由调用方传入指纹的量之前，先在全仓搜它的替身（`monkeypatch.setattr`、`patch`、`lambda`），并跑整个 `tests/services/agent/`，不要只跑点名的文件：签名比真函数窄的替身会让 CI 的 `Server unit tests` 变红（`tests/services/agent/stream_session/test_turn_knowledge_pack_flow.py` 里的 lambda 替身就要跟着真函数的关键字参数走）。指纹的调用点由 `tests/services/agent/execution_cache/test_fingerprint_call_sites_follow_stdio_secrets.py` 解析 `app/` 钉住，新增调用点要传 `read_stdio_secrets_digest` 的结果。
