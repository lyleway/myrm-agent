# api/voice/

## 架构概述

实时语音 WebSocket 与 REST 会话控制。上级文档：[../_ARCH.md](../_ARCH.md)。

**Memory read-plane**：OpenAI Realtime 与 Gemini Live 通过 `voice_memory_context.py` 读取与 Chat 相同的 Settings ACL，经 `tool_catalog.py` 动态裁剪 `memory_search_tool` 的 corpus enum；`realtime-tool-exec` 与 `agent_bridge` 共用同一 flags 组装 `GeneralAgentParams`。已加载 profile 与 settings 的路径须调用 `voice_memory_context_from`，禁止重复 resolver I/O。

**Agent Security net_fetch**：`agent_bridge/` 与 `realtime.py`（tool-exec 代理）均通过 `resolve_enable_web_fetch(profile.security_overrides)` 设置 `enable_web_fetch`，与 Web/Channel/Cron 入口一致。

**Background work & Reminders**：`run_background_task` / `cancel_background_task` / `get_background_tasks_status` / `steer_background_task` 四个后台任务工具，以及 `set_reminder` / `cancel_reminder` / `list_reminders` 三个提醒工具在 OpenAI Realtime 和 Gemini Live 中均注册为 always-available；`set_reminder` 的 `schedule_time` 在两份目录里的说明逐字相同，只写格式 `YYYY-MM-DDTHH:MM:SSZ`、不写日期（`tests/api/voice/test_reminder_time_example.py`）。工具执行统一经 `realtime-tool-exec` 端点短路处理，分别委托 `ChannelBackgroundTaskHandler` 操作 Kanban 及 `CronManager`（JobType.REMINDER）操作 Cron SSOT；`run_background_task` 要求 `chat_id` 非空，否则返回 error；完成/到期通知：后台任务由 `webui_voice_work_notifier.py`（没有渠道对端的聊天）与 `btw_notifier.py`（有渠道对端的 IM 聊天）分摊，提醒由 `core/cron/notifier.py`（运行结果以 `voice_background_task_done` 发布）闭环。`set_reminder` 读不出时间时不替模型挑一个：只认正数的 `minutes_later` 与带 UTC 偏移（或 `Z`）的 `schedule_time`，两者都缺、读不出或 `schedule_time` 不带偏移时返回带原因与可接受写法的 error，由模型重问；`minutes_later` 不是正数而 `schedule_time` 可读时用后者。

**会话时钟**：OpenAI Realtime 与 Gemini Live 的会话指令只在创建会话时下发一次，实时模型自己没有时钟；两个令牌请求带可选 `timezone`（前端取设置里选的时区，没选则取浏览器时区，与聊天消息同一取法），`session_clock.with_session_clock` 据此在指令后追加用户当前的本地时间（ISO 8601，含偏移与时区名，并要求 `schedule_time` 带 UTC 偏移）。没带或不认识的时区不追加：错时区的时钟比没有时钟更糟，模型此时只剩 `minutes_later` 可用。

**测试**：`tests/api/voice/test_voice_session_clock.py`（会话时钟与两个令牌端点）、`tests/api/voice/test_voice_reminder_tools.py`（提醒工具与时间解析）、`tests/api/voice/test_voice_memory_context.py`（SSOT 矩阵）、`tests/api/voice/test_voice_memory_acl_api_integration.py`（HTTP token/tool-exec）、`tests/e2e/test_voice_memory_acl_chrome_e2e.py`（Settings UI → `personalSettings` READ E2E）。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包入口与导出 | — |
| `voice_memory_context.py` | 核心 | Voice memory ACL SSOT（settings + profile → flags） | ✅ |
| `session_clock.py` | 核心 | 会话时钟：`with_session_clock` 把用户当前本地时间（按客户端上报的 IANA 时区）追加进实时语音会话指令；时区缺失或不认识时指令原样返回 | ✅ |
| `tool_catalog.py` | 核心 | Realtime 工具声明唯一归属：通用工具 catalog / always-available 集（后台任务 + 提醒工具） + `build_realtime_tools` 聚合（内置 catalog + always-available + memory ACL）；共享 `memory_search_tool` 声明（Realtime + Gemini）；Gemini 自身 catalog 留在 `gemini_live.py`（`GeminiFunctionDeclaration` schema） | ✅ |
| `agent_bridge/` | 子包 | Voice STT→Agent 桥，`VoiceAgentBridge`（dataclass）按职责分 4 个 mixin（turn / streams / params / tts）+ `common`（常量与会话语言判定）+ `host`（mixin 共享状态与互调方法的唯一类型声明）：Fast-Lane 直出、15s Supervisor 超时移交后台（只对绑定了聊天的会话；以移交提示结束本轮，派发失败才播一次失败提示）、审批与 TTS 打断、语音专用 `GeneralAgentParams`。见 [agent_bridge/_ARCH.md](agent_bridge/_ARCH.md) | ✅ |
| `gemini_live.py` | 模块 | Gemini Live token/WS；session `instructions` 含 profile `system_prompt` 与用户当前本地时间（`session_clock.py`）；always-available 包含后台任务 + 原生提醒工具 | ✅ |
| `realtime.py` | 模块 | OpenAI Realtime token；session `instructions` 含 profile `system_prompt` 与用户当前本地时间（`session_clock.py`）；工具声明 import 自 `tool_catalog`；tool-exec 路由入口 `is_safe_session_id` 白名单拒绝非法 `chat_id`（400，防路径穿越，统一覆盖 background lifecycle / reminder 委托与 Agent 代理）；tool-exec Agent 代理注入 `build_agent_runtime_context`（`execution_mode` + `disabled_skill_roots`）；代理的构建参数带用户保存的安全配置 `security_config_raw`：新建的智能体第一次运行会再应用构建时的策略，缺了它，这次工具调用按默认策略判审批（默认的倒计时秒数，保存的规则与 YOLO 不生效） | ✅ |
| `realtime_background.py` | 模块 | Background task lifecycle handlers（run/cancel/status/steer）短路 Kanban，Reminder handlers（set/cancel/list）短路 CronManager SSOT（`JobType.REMINDER`），`set_reminder` 的时间读不出就报错、不设默认时刻；`run_background_task` 建任务时没有会话语言，任务的聊天通知按用户在应用里选的语言说出（`resolve_user_locale`）；由 `realtime.py` tool-exec 路由调用（Realtime 与 Gemini Live 共用该路由） | ✅ |
| `ws_session.py` | 模块 | Full-duplex voice session WebSocket endpoint；首条消息与控制消息经 `ws_frames` 校验（不是 JSON 对象或字段类型不对的首条消息以 `Invalid config` 拒绝，控制消息忽略）；type:config 用 `is_safe_session_id` 校验 `chat_id`，非法拒绝连接；语音设置经 `load_voice_config_only` 读取，没有默认模型（未配置任何 LLM 提供方）也能建立会话；Deepgram 实时转写与 TTS 在此，无实时流的提供方走 `ws_session_batch` | ✅ |
| `ws_session_batch.py` | 模块 | `BatchSttMixin`：无实时流提供方的批量转写循环（`_run_batch_stt` 逐句收集音频、`end_utterance` 后整体转写一次，交给 Agent bridge 或回给浏览器；没有音频的空句直接跳过，但它同样是一帧，空闲超时从它重新计时——安静的浏览器就靠空句当心跳；`_batch_transcribe` 写临时文件、转写、总是删除）；`_VoiceSession` 的 mixin，持有空闲超时常量 `_SESSION_IDLE_TIMEOUT` | ✅ |
| `ws_frames.py` | 模块 | 语音会话 WebSocket 的浏览器文本帧：`SessionFrame` 以一个全可选 schema 覆盖 config 与控制帧，`parse_session_frame` 对乱码、非 JSON 对象、字段类型错误一律返回 `None`，处理器据此分支而不探测无类型的 dict | ✅ |
