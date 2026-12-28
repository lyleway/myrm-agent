# Streaming System Design

> BaseAgent 事件处理管道。将 LangGraph `astream` 原始 chunk 转换为前端/通道可消费的 SSE 业务事件，并承载流式恢复与 artifact 转发。

---

## 设计目标

1. **统一事件契约**：`streaming/types.py` 定义 AgentEventType 与 payload DTO
2. **流式清洗**：reasoning 标记跨 chunk 缓冲，不泄漏到用户可见输出
3. **多层恢复**：overflow、failover、truncation、steering、subagent、goal continuation
4. **Artifact 转发**：file/UI/inline artifact 与 multimodal tool output（TOOL_IMAGE_OUTPUT）

---

## 系统架构

```
BaseAgent.run() / astream()
        │
        ▼
┌───────────────────┐
│ stream_executor.py │  StreamExecutor — 生命周期编排
│  (mixins)         │
└─────────┬─────────┘
          │
    ┌─────┴─────┬─────────────┬──────────────┐
    ▼           ▼             ▼              ▼
stream_     event_        artifact_      stream_
dispatcher  handlers      events         recovery*
    │           │             │              │
    ▼           ▼             ▼              ▼
 output_queue  SSE DTO    registry/UI    failover/truncation/
 (asyncio)     转换        事件            oneshot/continuation
```

### Mixin 拆分（stream_executor 组合）

| Mixin / 模块 | 职责 |
|--------------|------|
| `stream_dispatcher.py` | chunk → output_queue；`custom` 分片里的事件只有点名的才会到 UI：`_dispatch_custom` 里有专门分支的事件（工具输出片段、UI 更新、任务步骤、状态、PTC 通知等）按各自的规则改写后转出，`_FORWARDED_UNCHANGED` 里的类型（含 `plan_update`）把字典载荷原样转出，既不在集合里、也没有专门分支的自定义事件被丢弃（只有经 `utils.event_utils` 写入运行的 StreamWriter 的事件才会出现在 `custom` 分片里）；`__interrupt__` 分片交 `interrupt_events.py` 逐中断转事件，卡片 id 即该中断的 LangGraph id（swarm_fission 专路由）；`_record_cancellation` 是 Stop 的统一收尾（标记 `was_cancelled` 并发出 `cancelled` 事件） |
| `recovery/stream_recovery.py` | 主恢复策略组合：overflow（解析供应商明确总窗并仅限本次运行当前路由降幅、有界重试 + `saved > 0` 进展门禁、Tier 1 摘要前按限幅裁剪）、failover（重建图并同步更新 `ctx.llm`）、安全拒答回退、瞬时重试，并混入下列各恢复 mixin |
| `recovery/stream_recovery_turn_end.py` | 一轮结束后的处理：迭代上限的无工具总结、空回复恢复（判断对象是本轮最后一次回复 `_latest_reply`，空回复不在 `collected_messages` 里；推理被输出上限截断的回复归截断恢复，放弃后不再当空回复重问） |
| `recovery/stream_recovery_redrive.py` | 「追加一条提示再跑一遍」的统一入口（新一轮重建输入，续跑轮从检查点续） |
| `recovery/stream_recovery_truncation.py` | max-token 续写、被截断或被扣留（参数不完整/无法解析）的 tool-call 重试 |
| `recovery/stream_recovery_oneshot.py` | THINKING_SIGNATURE / REASONING_MANDATORY / DUPLICATE_TOOL_USE_ID / IMAGE_TOO_LARGE / MEDIA_REJECTED / ALLOWED_TOOLS_TOOL_CHOICE_REJECTED / LONG_CONTEXT_TIER 等一次性恢复（支持单图超限收缩与多图累积超限历史轮次聚合降级保底，WebUI progress step: `thinking_signature_recovery`, `reasoning_mandatory_recovery`, `tool_history_recovery`, `image_shrink_recovery`, `long_context_tier_recovery`, `vision_fallback_recovery`, `media_rejected_recovery`, `allowed_tools_rejected_recovery`） |
| `recovery/stream_recovery_continuation.py` | steering（含收尾关闸 `_close_steering`：回合正常结束前原子地「交付或关闭」，关闸前已接收的消息一定被模型读到，关闸后的一律拒收；以错误、迭代上限（无目标）或供应商窗口挂起结束的回合不经过关闸，令牌持有者收尾时用 `close_and_drain` 把没被读到的消息交还发送方；被取消的回合连同指引一起结束，不交还）、subagent 完成、goal continuation |
| `recovery/stream_recovery_window.py` | `ProviderWindowRecoveryMixin`：限流 / 账单 / 过载错误在模型切换之后、盲目瞬时退避之前，按供应商声明的重试边界处理——≤300 秒的等待在本轮内睡满（每次运行最多 3 次），更久的把运行中的目标挂起到重置时刻；挂不起来或等也无济于事的（无目标、目标已被暂停、重置超出 24 小时）带真实重置时间立即结束本轮；没有声明边界时交给后续处理器 |
| `recovery/stream_recovery_budget.py` | `StreamOutputBudgetMixin`：截断恢复一次性放大的输出预算（基准的 2/3/4 倍，受上限与模型文档输出上限约束），由 `StreamTruncationRecoveryMixin` 继承 |
| `recovery/context_pressure_gate.py` | `PreflightGateMixin`：发送前的上下文压力闸门（逐字段合并配置覆盖、叠加运行期路由级限幅、小窗 15% 比例预留并结合模型输出上限）、确定性降载压缩，以及「推定溢出」恢复（400 里自述了模型自身输出上限的，不当作溢出） |
| `stream_fatal_error.py` | `StreamFatalErrorMixin`：致命错误上报——转成带诊断的 GUI 错误事件、脱敏后记入运行统计、写事件日志并抛出 `MyrmLLMError` |
| `stream_compactor.py` | 高频流式文本片段合并缓冲（容量/时间/事件类型变更/显式 flush，后台看门狗防幽灵延迟） |
| `stream_buffer.py` | SSE 断线重连回复缓冲：内存滑动窗口 + GlobalStreamRegistry（Last-Event-ID 短断连复连，无磁盘持久化；一次运行一个缓冲，同 id 的续跑用 `start_run` 换新缓冲） |

### Stop 与在途模型请求

取消令牌只在 `astream` 产出 chunk 时被执行器读取，在途请求静默（长 prefill、隐藏推理、限流等待）期间读不到。`middlewares/model_call_cancel.py` 是链上最外层的模型调用包装，用 `run_until_cancelled` 把请求与令牌竞速：令牌触发后一个轮询周期内取消请求并抛 `OperationCancelledError`。执行器在 `except OperationCancelledError` 中与循环内读到的 Stop 走同一收尾（`_record_cancellation`），不进入 failover/重试处理器（该异常是 `Exception`，否则会被当作模型故障）；其后的 goal continuation 照常给出 `cancelled` 判定。真实的模型错误不经此路径，仍走各恢复处理器。

### 并行中断与按卡片 id 作答

图可以同时在多个任务上挂起（并行子智能体各自等待审批）。LangGraph 给每一次挂起各分配一个中断 id：并行任务的 id 互不相同，同一任务连续 `interrupt()` 三次（委派在每一步前都要审批）也得到三个不同的 id。有多个待决中断时，不带 id 的 resume 会被 LangGraph 拒绝（`When there are multiple pending interrupts, you must specify the interrupt id when resuming`）；带着一个已不待决的中断 id 的 resume 却不会被拒绝，LangGraph 可能把答复交给该任务的下一次挂起（旧卡的再次作答因此会被当成下一张卡的答复）。

卡片 id（`interruptId`）因此直接取该中断的 LangGraph id：每次挂起各有各的卡片 id，同一任务的下一次挂起不会被客户端当作上一张卡的重复；上一张卡的答复由 resume 咽喉校验（见下文「作答」），不会落到它上面。

- 发出：`interrupt_events.interrupt_events` 把一个 `__interrupt__` 分片里的每个中断转换为一个流事件，事件顶层带卡片 id。部分作答后图重新挂起，仍待决的中断会作为新分片再次发出（id 不变），客户端按卡片 id 去重。没有可用 id 的中断不带卡片 id，客户端按无 id 处理。
- 作答：resume 载荷可携带 `interruptId`；`_internals/resume_addressing.address_resume_to_pending` 在 resume 咽喉读 `aget_state` 的待决中断，只在该 id 此刻仍待决时把它改写为 `Command(resume={中断 id: 载荷})`。其余一律（已处理、从未存在、不是中断 id 的形状）改写为一个无人持有的合法中断 id，LangGraph 忽略它：答复不会送给任何人，运行回到真正待决的挂起上重新宣告，而不是把答复当成纯值交给别的挂起。
- 不带 id 的答复：待决 ≤1 个时原样透传（既有调用方行为不变）；待决 ≥2 个时，只有全局驳回（`{"decision": "reject"}` 且无 `decisions`，超时计时器所用）会广播给全部待决中断，其余答复（含批准）原样交给 LangGraph 拒绝——批准从不广播。
- 提示缓存：只有流事件与 resume 载荷变化，提示词与工具 schema 不变；`interruptId` 在咽喉处从答复里剥掉，不进入工具收到的值。

### 被扣留的工具调用与断流

适配层不会执行参数被截断或无法解析的工具调用，只把它记录在最终 AIMessage 的 `additional_kwargs["tool_call_recovery"]`（该消息没有 `tool_calls`，LangGraph 会据此结束整轮）。因此：

- `event_handlers.process_updates_chunk` 保留只记录被扣留调用的消息，恢复处理器才能看到它；
- `recovery/stream_recovery_truncation.py` 最多重试 1 次：不再带上该消息，追加一条提示（提示缓存前缀不变），并一次性放大输出预算（有上限，不会低于已配置预算）；仍失败则上报 `tool_call_truncated`。审批后的续跑轮（`agent_input` 是已被 LangGraph 消费的 `Command`，再喂一次不推进任何工作）也走同一入口：输入只含这条提示，图从检查点接着跑，被扣留的调用由悬空调用中间件补一条「参数无效」的结果，重试的写入会再次请求审批。被扣留调用的原始参数只在内存里，重试前以 WARNING 记一行（工具、解析策略、长度、脱敏后的头尾）；
- 流在收到最终元数据块之前断开时，`finish_reason` 记为 `__stream_dropped__`，`map_to_completion_status` 将其映射为 `truncated`，并禁止“补全 JSON”式修复；
- 上游在没有 `finish_reason` 时干净关闭，流的块层与正常结束没有区别，因此不会被记为断流（`finish_reason` 与遥测口径不变）。适配器改读提供方流自己记录的结束标记（`ProviderStream.received_finish_reason`，只记录提供方真正发出的结束原因；`StreamAggregator.provider_finish`）：为空说明提供方没有结束这条流，工具参数不再补全，该调用按被扣留处理并走上面的重试；没有这个标记的流（Responses 线路）仍只看 `finish_reason`。停在字符串内部的参数无论如何都拒绝执行（`tool_argument_recovery.py` 的 `truncated_mid_value`）。

### 恢复重放与回复文本（重启契约）

恢复处理器（模型切换、溢出压缩、一次性恢复等）会让 `StreamExecutor` 重新驱动同一份 `agent_input`，并通过 STATUS 事件的顶层 `restart: true` 告知消费者“在途段落将被重新流式输出”。仅给出提示、不重放的 STATUS（如备用模型未配置）不带该标记。

- 执行图带检查点（`thread_id` = session_key 或 message_id）：已完成的工具步骤随检查点保留，重放时模型从其后续写，工具不会重复执行，工具步骤之前的文本也不会重发。因此重启只作废“最近一次 `tool_start` 之后”的在途段落，而不是整条回复。
- Python 侧统一用 `answer_draft.AnswerDraft` 实现该规则（WebUI 前端在 `tool_start` 重置累积缓冲、遇重启丢弃草稿，结果等价）：`feed(event)` 累积 `message` 文本、在 `tool_start` 处标记段落起点、遇重启事件丢弃在途段落并返回文本是否变化；`restart()` 供调用方在别的通道得知同一次切换时显式调用（幂等）。拼装最终回复的消费者（子智能体执行器、IM 通道、定时任务、看板、评测、自动续跑、WebUI 持久化、OpenAI 兼容接口的非流式响应）都使用它；子智能体与主智能体跑在同一个 `StreamExecutor` 上，其结果（及失败时的 `partial_output`）是主模型读到的工具结果；语音播报与逐段下发的流式响应不使用——已朗读的音频、已发出的 SSE 增量无法收回。

---

## 清洗与核心规则

| 模块 | 职责 |
|------|------|
| `reasoning_scrubber.py` | 非标准模型 thinking 标签 → 独立 THINKING 事件 |
| `repetition_scrubber.py` | Token/N-Gram 滑窗死循环监测与 Markdown 代码块语法感知自适应熔断 |
| `agent_core_rules.py` | 注入核心行为规则 prompt（所有模型共用） |
| `channel_output_hints.py` | 按通道（Telegram/WhatsApp/voice）输出格式提示 |

---

## 消息与步骤构建

| 模块 | 职责 |
|------|------|
| `message_builder.py` | 消息准备与时间戳注入 |
| `step_builder.py` | 前端步骤 UI 数据（tool name + args） |
| `tool_error_events.py` | 失败的工具结果 → 错误步骤事件与限额事件（`ENGINE_LIMIT_REACHED`）：用户可见文本只算一次（剪掉给模型的备注、先脱敏再截 500 字符），步骤的 `error` 与限额事件的 `message` 共用；限额类型只认 Replan 写在结果上的 `engine_limit` 字段和 LangChain 限额句的开头，工具错误文本里引用这些句子不算；被 LangChain 限额拒绝的那次调用，步骤事件带 `error_category=tool_call_limit`、`fault_side=unknown` |
| `utils.py` | 上下文校验、时间戳规则、tool name 规范化 |
| `source_tracker.py` | 来源引用转发：`event_handlers` 把工具结果 `ToolMessage.additional_kwargs["sources"]`（由 `tool_interceptor_middleware` 从 `{content, metadata}` 结果的 `metadata.sources` 取出）交给它，按本次运行去重编号后增量分发；要在结果文本里给来源编号的工具，用开跑时绑进 `source_indexer_var` 的 `SourceTracker.index_for` 取号，卡片沿用同一个编号 |
| `source_numbering.py` | 引用编号的线程内延续：每次运行（含审批续跑与同线程的下一轮）都有一个新的 `SourceTracker`，模型上下文里却还留着此前各次运行写下的编号标签。`tool_interceptor_middleware` 把模型读到的编号盖在每个提升出来的来源上（`stamp_source_indexes`，只写 `additional_kwargs`，模型读到的文本不变，不影响提示词前缀缓存），`StreamExecutor.execute` 开跑时经 `restore_source_numbering` 读线程检查点里的盖章，由 `SourceTracker.restore` 接上；于是同一线程里一个编号始终指同一个来源。边界：检查点读不到时这次运行从 1 起编；盖章只记录工具当时展示的链接拼写，一个页面先以追踪/跳转链接展示、后在另一次运行以最终链接展示时，不会被认回同一个编号；上线前已存在的线程没有盖章，不受影响也得不到续号 |

---

## 与 observability 边界

- **streaming/** — Agent 运行时事件转换与恢复（热路径）
- **streaming/broadcast/** — ToolCallBroadcaster→EventLogger→SSE（UI）；ToolBroadcastBus 供 server 侧订阅

streaming 产出的事件可被 observability 层订阅，但不反向依赖。

---

## 扩展指南

1. 新 SSE 事件类型 → `types.py` 枚举 + `event_handlers.py` 转换 + 前端契约
2. 新恢复策略 → 独立 mixin 模块，由 `recovery/stream_recovery.py` 组合；需要「追加消息再跑一遍」的策略一律走 `_redrive_with_messages`（追加运行时提示用 `_redrive_with_hint`），不要自己改写 `agent_input`：resume 轮的输入是已被消费的 `Command`，只有这个入口知道怎么从 thread 续跑
3. 禁止在 streaming 层写业务 channel 逻辑 → `myrm-agent-server/app/core/channel_bridge/` 或 Server

---

## 参考资料

- [streaming/_ARCH.md](_ARCH.md) — 完整文件清单
- [base_agent.py](../base_agent.py) — run/astream 入口
- [middlewares/MIDDLEWARE_SYSTEM.md](../middlewares/MIDDLEWARE_SYSTEM.md)
