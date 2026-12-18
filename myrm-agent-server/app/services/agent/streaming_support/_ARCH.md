# streaming_support 模块架构

Agent 流式传输辅助工具层，供 orchestrator、reconnect、API 流式路由与网关（出站事件脱敏）复用。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `sse_helpers.py` | 核心 | SSE 格式化与解析：错误 chunk 生成、压缩耗尽检测、审批超时 / 澄清中断帧识别（纯解析，无调度副作用） | ✅ |
| `hitl_timeout.py` | 核心 | HITL 中断超时的武装与恢复 SSOT：`arm_interrupt_timeout`（审批 300s / 澄清 900s，优先级 clarify > approval；澄清计时器按卡片所属那次挂起的 `interruptId` 寻址，到点以只带该 id 的空答案跳过这张卡，没有可用 id 的卡片不武装计时器；已停在中断但未武装的流（如计划确认、浏览器接管、没有 id 的澄清卡）立即 `reopen` 调度键，使其后的 resume 不被误判为已被超时处理）；两类超时回调共用 `_resume_after_timeout`：在 `server_turn_lease` 下运行（先抢占会话并注册取消令牌，用户同时新开回合时放弃本次恢复并 `reopen`；聊天「停止」与 E-Stop 能到达该回合，回合结束归还）→ 以 `Command(resume=…)` 经 gateway 运行续写 → 澄清把已落库的卡片标记已答复并写入 `answerRecord`（`HitlAnswerRecord`：`by: user|timeout` + 答案，由 `hitl_answer_record` 构造并去掉用来寻址的 `interruptId`；先于持久化续写，续写里的新卡片保持未答复；标记落库失败只记警告，不丢续写）→ 持久化续写（与请求回合共用公开的 `assistant_turn_payload` 构造存库形态：citation 标签抽成 `citations`、memory 元数据、用户时区；回合有可存内容就存，含只带澄清卡、没有正文的回合）→ 武装下一个中断（审批照常武装；续写停在澄清卡上时不为它武装计时器，只重开调度键等人工答复，计时器因此不会接连跳过下一个问题）；拿到会话后续写的 collector 用 `take_over_chat` 顶替该 chat 的登记（与页面发起的 resume 一致）：期间重载的页面接上的是这一轮的快照与实时事件，续写停在新卡片上时这张卡由这一轮的 collector 握着（`turn-state` 的 `awaitingApproval` 为真，重载能取回），被答复的卡片随停着的那一轮一起退出登记，不再需要摘卡；续写结束后 `_end_turn` 与请求回合的 finalize 对齐：`schedule_compaction_drain`、压缩遥测与任务指标释放（停在新卡片时同样释放）；没有新中断时再 `commit_run_history_sync` 记录线程与存储对话一致（让下一轮沿用线程而不是重建）、`close_run_digest` 收尾 run digest 并发布 `session_completed` / `session_failed`（出站 Webhook 与推送通知的来源）、`cleanup` 自己的登记（期间用户新开的回合已顶替它则不动；回合被取消时同样结束）；运行抛错时重开调度键并 `hand_chat_back` 把登记还给停着的那一轮（它的卡片原样还在：答案没有被消费，人工回答要有卡片可点） | ✅ |
| `sse_failover_emitter.py` | 核心 | harness `FailoverEmitter` 协议的 SSE 适配器：把模型故障转移/恢复事件桥接成 `model_failover` / `model_recovery` SSE chunk，并通过 race-style merge 与主 chunk 流交错输出；主流每一步共用同一个 `contextvars.Context`，运行在某一步设下的 ContextVar（工作区信任、执行器）后续步骤仍可见 | ✅ |
| `stream_collector/` | 核心 | 流内容收集器子包：`core.py` 负责事件分发与公开生命周期，`handlers.py` 每个 `_on_<事件类型>` 处理一类事件，`state.py` 负责快照/草稿/指标更新，`constants.py` 存放限制与事件映射；门面导出 `StreamContentCollector` / `ACTIVE_COLLECTORS` / `settle_tool_approvals_of`（答复被受理后摘掉停着的那一轮的已答工具审批卡）/ `release_parked_hitl`（对话翻篇后让停着的卡退役）/ `_MAX_REASONING_CHARS`。详见 [stream_collector/_ARCH.md](stream_collector/_ARCH.md) | ✅ |
| `stream_collector_helpers.py` | 辅助 | `StreamContentCollector` 纯函数：tool 结果解析、HITL clarification/planConfirm 持久化 payload 构建（澄清卡片带上事件的 `interruptId`，前端据此把答复发往那一次挂起）、string-keyed dict 规范化、`collect_tool_stuck_pause`（loop guard 暂停的 progress step）、`merge_tasks_step`（`tasks_steps` 按 `tool_call_id` merge 并注入 `skill_mutation_batch_id`）、迭代上限停止原因的提示文案（`iteration_limit_message`） | ✅ |
| `media_generated.py` | 辅助 | `collect_media_generated`：从 `image_tool` / `video_tool` / `tts_generate` 的 `tool_end` 结构化结果登记本条消息产出的媒体（异步 `{kind: image 或 video, task_id}`，同步 `{kind: image 或 tts, media, model?, duration_seconds?}`），写入 `extra_data.media_generated`；不依赖模型正文，`status` / `list` 不登记，结果里的 `workspace_files` / `workspace_files_error` 不读；前端 `recordMediaGenerated` 与之同契约（`shared/config/media_generation_contract.json`）；这些 `tool_end` 事件由三个媒体工具自己经进度通道宣告（harness 的 `announce_tool_result`），harness 不输出工具结果 | ✅ |
| `evicted_output.py` | 辅助 | evicted 工具输出引用的纯函数：载荷规范化（`stdout` / `stderr` 分 stream，预览截断到 8000 字符）、按 `tool_call_id` 优先匹配 progress step（其次同名未认领步骤，最后落到 `bash_code_execute_tool`）、把引用/预览/存储指标写入步骤（无预览时只有 shell 步骤补截断提示作终端文本，其他工具的步骤不补，重载后与实时流一样显示已存副本卡片）、判定先于步骤到达的 pending 载荷由哪个步骤认领 | ✅ |
| `citation_persistence.py` | 辅助 | finalize 阶段 citation fallback：当 collector 未写入 `citedMemoryIds` 时，从 harness `MemoryManager.last_cited_memory_ids` 回填 | ✅ |
| `takeover_live_assist.py` | 辅助 | browser takeover 事件的签名 live-assist 链接注入：`inject_takeover_live_assist_url` 给 `browser_takeover_requested` 与 `browser_takeover` 类 `approval_required` 事件写入手机端可打开的 `live_assist_url`（相同请求复用上一条链接，托管浏览器不签发），其余事件原样放行；`TakeoverLiveAssistCache` 由单条流携带 | ✅ |
| `outbound_scrub.py` | 核心 | `scrub_outbound_event`：网关放出每个事件前，遮蔽其中每个字符串里的主机路径（`/Users/x`→`<HOME>`、`/tmp`、`/var` 等→`<ABS_PATH>`）与凭据；审批请求里每个动作请求的两处是数据、不是文字，主机路径原样放行：`grantDirectories`（审批卡提供的授权文件夹，含卡片显示用的 `displayPath`）的 `path` 由客户端原样回传、服务端照它打开，否则勾选授权后授下的是一个不存在的 `<HOME>/x`；`args`（这次调用的参数）在编辑后批准时整份回传并成为要执行的调用，shell 卡的命令高亮 `command_spans` 又按字符偏移指向 `args.command`，改写路径会让回传的路径落空、让高亮错位，`args` 里的凭据仍被遮蔽；动作请求的其余字符串与别的事件里的同名键照常脱敏；以 base64（或 `data:image/…;base64,` 数据 URL）承载的 JPEG、PNG、GIF、WebP 图片按魔数整串放行：图里没有文字可遮，而凭据规则会把 base64 字符里的 `eyJ…` 一类串当成令牌、从图里剜走一段，浏览器端就解不开这张图；图片旁边的文字与不是图片的 base64 照常脱敏 | ✅ |
| `multiplexer.py` | 核心 | `WorkspaceMultiplexer` — 全局 SSE 事件总线，单连接把所有会话的状态变化（`session_status`：generating / awaiting_approval / idle）广播给每个标签页，绕过浏览器 6 连接限制；回合正文不经此总线 | ✅ |

## 依赖关系

- `app/schemas/streaming.py` — SSE 信封类型
- `app/core/agent/stop_reason.py` — 停止原因的存储形态与取舍（`stream_collector/` 用）
- `app/services/agent/params/` — Agent 参数类型
- `myrm_agent_harness.toolkits.llms.fallback` — `FailoverEmitter` Protocol / `with_failover_emitter` 上下文管理器
- `myrm_agent_harness.toolkits.code_execution.executors.models` — `outbound_scrub.py` 用 `scrub_sensitive_info` 遮蔽事件字符串里的主机路径与凭据
- `myrm_agent_harness.core.events.types` — `outbound_scrub.py` 用 `AgentEventType` 认出审批请求事件
- `app/services/agent/streaming.py` — `PhaseWaiter`（Dynamic Workflow 的计划确认与 human ask 等它）
- `app/remote_access/pairing*.py` — `takeover_live_assist.py` 签发手机端接管链接
