# core/channel_bridge/agent_executor/

## 架构概述

渠道入站消息 → GeneralAgent 执行桥。上级文档：[../../_ARCH.md](../../_ARCH.md)。
根目录保留门面与单文件域；多文件域位于 `deliverable/` 与 `execute_preamble/` 子包。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | Business-layer AgentExecutor for channel inbound messages. | ✅ |
| `executor.py` | 核心 | ChannelAgentExecutor orchestration（每次 `process_stream` 打开经 `track_background_agent_run` 计入 liveness `busy`，云托管空闲回收器据此不在 IM 对话中途暂停沙箱）：FAQ 语义拦截 → preamble 调度 → stream → finally。停在审批处的运行只把请求（含等待时长 `ApprovalExpiry`）交给路由器，审批超时的计时与续跑都由路由器的 `PendingApprovals` 负责，执行器不起计时器。topic_context.agent_id 存在且非 resume 时，先尝试 `_try_faq_intercept`，命中则直接 yield OutboundMessage 并跳过 Agent 管线（这条回答不写入任何聊天，不带 `METADATA_STORED_CHAT_KEY`，路由器不给它挂网页接力按钮）。回合已有聊天（`prep.chat_id`）之后抛出的失败（配置不全、LLM 错误、通用异常）经 `execute_errors.in_stored_chat` 回成带该聊天 id 的失败回复；回合在有聊天之前就失败的，没有聊天可指，原样发出。回复附件的临时文件不在此清理（`ephemeral` 附件由消息总线在送达终态后删除，避免上传前被删）。 | ✅ |
| `execute_finalize.py` | 模块 | 流结束后 persist + metadata + media + artifact 深链 reply 组装；回复的 `metadata[METADATA_STORED_CHAT_KEY]` 是它写入的聊天 id（`persist_assistant_message` 的目标；失败与空回合的回复也带），路由器据此给回复挂「在浏览器继续」按钮（别名路由与续跑的回合所在的会话由执行器按路由和续跑决定）；超限交付物压缩/提示拼接（线程池执行路径扫描）；深链按钮只是附加，附件与超限提示照常发送（链接能否打开取决于实例怎样从外部访问，发送方无从核实，链接失效时文件不会丢）；空内容但存在交付物（按钮/附件）时回退交付文案；截图与压缩图附件标记 `ephemeral`，由消息总线在送达终态后删除；失败回合的回复是错误类型对应的成员安全文案加参考编号（`friendly_errors`，随成员语言，写入会话历史），提供方原始错误文本只按同一参考编号进运维日志；文字已流出后才失败时保留该文字，其后附同一条成员安全文案并带失败标记，半截回答不会被当成完整回答；loop guard 暂停的回合（累积器 `tool_stuck_paused`）没有文字时回复「这一步连续失败、已停下」（目录键 `placeholder_tool_stuck_paused`，随成员语言）而不是「未生成回复」，已有文字时保留文字并附同一条文案，错误类型为 `tool_stuck`（仍是失败回合标记，委派任务不会被当成完成）；同时有致命错误时以错误文案为准；暂停与失败回合、空回合一样，记一条带发送者的 WARNING。 | ✅ |
| `execute_errors.py` | 模块 | ConfigIncomplete / MyrmLLM / 通用异常 → OutboundMessage 回复；失败回复的 `metadata[error_type]` 是失败回合标记；`build_early_failure_reply` 给预检阶段提前结束回合的回复（预算用尽、搜索不可用、工作区不可用）打同一个标记，空回合（`execute_finalize` 的 `empty_response`）也一样，后台委托任务因此不会把这些回合当成完成；这类回复发出时回合还没有聊天，不带聊天 id。`in_stored_chat(reply, chat_id)` 给回合有了聊天之后的失败回复带上 `METADATA_STORED_CHAT_KEY`（`chat_id` 为空即回合在有聊天之前失败，原样返回）。通用异常走 `build_generic_error_reply`：只回成员安全文案加参考编号（可信所有者私聊才附账户指引），原始异常按同一参考编号进日志。`MyrmLLMError` 异常只有可信所有者私聊走 `build_llm_error_reply`（诊断文案加恢复按钮），访客、配对成员与群聊同样走成员安全文案；harness 目前在 `agent_runtime.py` 吞掉该异常改发 error 事件，这条分支实际由流式失败回复（`execute_finalize`）覆盖。 | ✅ |
| `approval_card.py` | 模块 | `build_approval_card`：harness `tool_approval_request` 负载 + locale → `ProgressUpdate`。卡片的句式、超时行（等待秒数与超时自动批准/拒绝）、安全审查建议拒绝的前缀与回答按钮（批准/拒绝，批量时加「全部」与逐项 `/batch`）都取自渠道目录（`i18n/locales` 的 `approval_*`），工具名原样显示；harness 给了调用摘要（`callSummary`，`en`/`zh` 两句）时，摘要按发送者语言居前，理由接在后面；harness 给了稳定理由码（`reasonCode`，主体 `reasonSubject`）且目录里有该码的句子（`approval_reason_<code>`）时，理由按发送者语言出句，否则显示 harness 写的原文；等待时长与超时决定同时放进 `ProgressUpdate.expiry`，路由器按卡片上写的同一个数计时；提问回合的渠道会话键（`session_key`，必填）放进 `ProgressUpdate.session_key`，答复据此接回同一个聊天。 | ✅ |
| `stream_events.py` | 模块 | harness `process_stream` 事件 → ProgressUpdate/StreamingText 映射；`capability_gap` + `web_search` + `not_configured`/`unreachable` → ProgressUpdate(display_message)；审批请求事件交给 `approval_card.build_approval_card` 并按发送者 locale（`locale` 关键字参数）与本回合的会话键（`session_key` 关键字参数）生成卡片；回复文本经 `acc.draft`（`AnswerDraft`）累积，模型切换等恢复重放时只丢在途段落、不把半截文字与重发的整段拼在一起；致命 `error` 事件把原始文本（运维日志用）与 `error_kind`（成员文案用，未知值按 UNKNOWN）记到累积器；`approval_required` 若是 loop guard 暂停（`is_tool_stuck_pause`，无人可答）不出卡片，只在累积器记 `tool_stuck_paused`。 | ✅ |
| `helpers.py` | 模块 | 入站 query 组装：`build_channel_inbound_query`（含 reply context、group context、document blocks、contact cards、forwarded email context、multimodal images）、memory identity 解析、delivery provenance banner。 | ✅ |
| `session.py` | 模块 | Build a structured session key (base, without epoch). Exports `build_channel_budget_key(msg)`, the channel budget key of a group message (its session key without epoch, topic or agent, built by `services.budget.channel_budget_key.group_budget_key`; `_resolve_peer` is the single source of truth for peer resolution) and `build_channel_session_key(msg)`, the base key (channel + peer_kind + peer + topic + agent, no epoch) that a conversation opened on request extends. `resolve_session_key` first looks for the conversation the person opened on request (`/new`, `/handoff`; key base + `:e=s<UTC stamp>`, `channel_key_started`): the newest one is the peer's conversation while the reset policy lets it continue (`_current_started_key`: persistent until another is opened, daily until the next reset hour, idle until that chat itself, by its own `updated_at`, has been idle for `idle_minutes`); otherwise the policy's epoch applies. Idle reset (`_resolve_idle_key`) continues only the conversation's own chat (its key and every `:e=` key under it, reset epochs and conversations opened on request, `channel_key_epochs`); the chat of another peer, topic or agent that shares the key's leading characters is never continued. | ✅ |
| `execute_preamble/` | 子包 | InboundMessage → GeneralAgent 执行前置编排。门面 `__init__.py` 聚合导出。 | [execute_preamble/_ARCH.md](execute_preamble/_ARCH.md) |
| `deliverable/` | 子包 | IM 渠道超限交付物统一处理（附件上限/压缩/路径扫描/深链）。门面 `__init__.py` 聚合导出。 | [deliverable/_ARCH.md](deliverable/_ARCH.md) |

## 测试

- `tests/core/channel_bridge/test_deliverable_collect.py` — artifact 收集（可分享追踪、超限深链/压缩/提示三态、多交付物、空文件跳过）
- `tests/core/channel_bridge/test_deliverable_deep_links.py` — 深链按钮构建（单个与多个 artifact 的标签与 URL、没有版本的 artifact 不出按钮、经分享服务登记、无会话工作区时回落到运行根、数量上限；含：返回的行能通过出站管线的组件降级）
- `tests/core/channel_bridge/test_deliverable_deep_links_degradation.py` — 链接建不成时的失败兜底：无 artifact、无入口地址、无版本、某个 artifact 缺 version_id、数据库不可用、分享创建失败，都只丢链接（返回空或少一行）、不抛错；缺入口地址、无版本、缺 version_id、数据库不可用与单个分享创建失败还断言 WARNING 日志
- `tests/core/channel_bridge/test_deliverable_artifact_versions.py` — 最新版本号批量查询
- `tests/core/channel_bridge/test_execute_finalize.py` — finalize 有深链按钮时附件与超限提示照常保留 / 无按钮同样保留 / 压缩提示恒保留 / 空内容交付文案回退 / 截图与按钮旁的临时附件文件留给消息总线删除 / 回复（含空回合）带上它写入的聊天 id
- `tests/core/channel_bridge/test_execute_finalize_errors.py` — 失败回合按错误类型回复成员安全文案加参考编号、不泄露提供方原文与账单状态、随成员语言、原文按同一参考编号进日志、已流出的文字保留并附失败文案与标记（复用 `test_execute_finalize._finalize`）；失败回复带失败回合标记、账户指引只在传入时替换文案
- `tests/core/channel_bridge/test_executor_error_replies.py` — 通用异常只回成员安全文案加参考编号并带失败标记、原始异常按同一参考编号进日志；可信所有者私聊得到账户指引，访客、配对成员与群聊只得通用文案（含 BYOK 与托管计费措辞的区别）；`MyrmLLMError` 诊断只到所有者私聊；回合有聊天之后失败的回复（配置不全、所有者与访客的 LLM 错误、通用异常四条分支）带上该聊天 id，回合在有聊天之前失败的不带
- `tests/core/channel_bridge/test_executor_faq_reply.py` — FAQ 命中的回答原样回到提问的会话（回复关联到原消息），不属于任何聊天、不带聊天 id
- `tests/core/channel_bridge/test_executor_faq_intercept.py` — FAQ 查询本身：命中则返回答案并按条目记一次命中；在已搜索的语料里未命中记一次未命中且不给答案；没有语料不记数；没有拦截器直接交给智能体；拦截器建不起来或查询抛错一律当作没有答案、不回错误
- `tests/core/channel_bridge/test_deliverable_scanner.py` — 路径扫描、超限压缩/提示与文本剥离
- `tests/core/channel_bridge/test_deliverable_media.py` — 附件大小上限格式化与渐进压缩（透明保留、失败回退）
- `tests/core/channel_bridge/test_stream_events.py` — harness 流事件映射；致命错误事件的原始文本与错误类型记录（后一条错误覆盖前一条、缺失或未知的类型按 UNKNOWN）；模型切换重放替换半截回答、工具步骤之前的文字保留；loop guard 暂停只记 `tool_stuck_paused` 不出卡片，真实审批与其他事件不会被当成暂停
- `tests/core/channel_bridge/test_execute_finalize_paused.py` — harness 的真实中断翻译器生成的暂停事件经真实事件映射接真实 finalize：暂停的回合无文字时回复「已停下」文案（不是「未生成回复」）、已有文字时保留并附文案、随成员语言、文案不含工具名与调用编号、带失败回合标记、留一条带发送者的日志（无文字、有文字各一种）、同时有致命错误时报错误、真空回合与真实审批请求不受影响
- `tests/core/channel_bridge/test_approval_card.py` — 审批卡按发送者语言（en/zh-CN）出句式、超时行、安全审查前缀与按钮，工具名与未编码的理由原样、编码的理由按码出句（harness 的每个理由码在两种语言都有句子，不认识的码回退原文，批量里各请求各自出句）、调用摘要按语言居前且与理由并存、畸形摘要忽略；批量按钮、无理由不带悬空冒号、超时自动批准/拒绝的措辞、长时限不带千分位、时限缺失或不可读回退默认 300 秒/拒绝、无目录的语言读英文
- `tests/core/channel_bridge/test_executor_approval_card_locale.py` — 真实执行器停在审批请求处，卡片按发送者的 locale 出，并带 `expiry` 与本回合的会话键
- `tests/core/channel_bridge/test_execute_preamble_early_exit.py` — preamble 早退（resume timeout、search unavailable、Outcome XOR）
- `tests/core/channel_bridge/test_execute_preamble_replay_notice.py` — 重启后重放的消息在 live turn 带一句重放提示，其余消息与审批答复不带
- `tests/core/channel_bridge/test_enrich_preamble_instructions.py` — IM Persona 注入触发/非触发验证
- `tests/core/channel_bridge/test_channel_inbound_user_text.py` — 入站 query 组装（banner、reply context、group context、multimodal、forwarded email context）
