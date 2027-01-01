# channels/providers/

## 架构概述

多平台 IM Provider 注册表与共享基础设施。上级文档：[../_ARCH.md](../_ARCH.md)。

## 命名约定

| 前缀 | 含义 | 示例 |
|------|------|------|
| `_` 开头目录/文件 | **共享库**（非独立渠道，供多个 Provider 复用） | `_ilink/`（WeChat iLink 协议）、`_http_timeout.py`、`_twilio_utils.py` |
| 小写目录名 | **独立渠道 Provider** 包 | `discord/`、`feishu/`、`telegram/` |

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | Channel providers — concrete channel implementations. | ✅ |
| `_http_timeout.py` | 模块 | app.channels.providers._http_timeout — Shared HTTP timeout resolution for channel API clients. | ✅ |
| `_emoji_shortnames.py` | 模块 | Shared by Slack and Mattermost: `to_shortname` turns a unicode reaction emoji (or `:name:`) into the short name their reaction APIs accept, because both reject a raw glyph; unknown values pass through. The table covers every glyph the reaction settings offer plus the router's fallback glyphs. | ✅ |
| `_twilio_utils.py` | 模块 | Internal utility module. Shared by Twilio-based channels (SMS, Voice) to avoid duplicating signature verification logic. | ✅ |
| `dingtalk/` | 包 | DingTalk channel via Stream API WebSocket + OpenAPI. Inbound mixin plus AI Card mixin (typewriter-style streaming replies). See `dingtalk/_ARCH.md`. | ✅ |
| `discord/` | 包 | Discord channel via Gateway WebSocket + REST. Inbound / outbound / voice-control mixins around `channel.py`; `voice/` holds the voice subsystem. See `discord/_ARCH.md`. | ✅ |
| `email/` | 包 | Email channel (IMAP inbound + SMTP outbound). Attachment/forwarded-mail parsing, HTML-to-Markdown cleaning, thread tracking. See `email/_ARCH.md`. | ✅ |
| `feishu/` | 包 | Feishu/Lark channel with dual transport (webhook / WebSocket). Inbound and outbound mixins, interactive cards, document comment handling, SDK wrappers. See `feishu/_ARCH.md`. | ✅ |
| `github/` | 包 | GitHub channel, outbound only: posts messages as issue/PR comments via REST API (personal access token). Receives nothing from GitHub. See `github/_ARCH.md`. | ✅ |
| `googlechat/` | 包 | Google Chat channel — Webhook inbound + Chat API v1 outbound. See `googlechat/_ARCH.md`. | ✅ |
| `imessage/` | 包 | iMessage channel via BlueBubbles API. Quoted replies, Tapback reactions, typing indicator, webhook auto-registration, read receipts, structured diagnostics; the Private API features follow the state BlueBubbles reports at every health check. See `imessage/_ARCH.md`. | ✅ |
| `irc.py` | 模块 | IRC channel implementation. Raw asyncio TCP connection, supports SSL/TLS, NickServ authentication, nick collision auto-recovery, control character filtering, ou | ✅ |
| `line/` | 包 | LINE channel via Webhook + Messaging API. Webhook event parsing lives in the inbound mixin. See `line/_ARCH.md`. | ✅ |
| `matrix/` | 包 | Matrix channel via the mautrix SDK with optional E2EE. The connection mixin builds and tears down the client. See `matrix/_ARCH.md`. | ✅ |
| `mattermost/` | 包 | Mattermost channel — WebSocket inbound (event parsing in the inbound mixin) + REST API v4 outbound. See `mattermost/_ARCH.md`. | ✅ |
| `msteams/` | 包 | Microsoft Teams channel via Bot Framework REST. The inbound mixin turns activities into inbound messages. See `msteams/_ARCH.md`. | ✅ |
| `onebot/` | 包 | OneBot v11 channel adapter running as a Reverse WebSocket server. See `onebot/_ARCH.md`. | ✅ |
| `qq/` | 包 | QQ Official Bot channel — WebSocket event reception + REST message sending. See `qq/_ARCH.md`. | ✅ |
| `registry.py` | 模块 | Channel provider registry — lazy-loading, thread-safe, zero overhead for unused channels. 每个内置渠道的 `ChannelSpec` 携带 `config_key`（UserConfig 凭证键，也是 API 状态/热重载表的来源）与 `sdk_module`/`sdk_required_at_import` 元数据；`probe_sdk_channel_issues()` 只用 `find_spec` 和已记录的导入失败给出依赖问题，不导入任何 provider 模块。 | ✅ |
| `signal/` | 包 | Signal channel via the Signal CLI REST API. The inbound mixin turns envelopes into inbound messages. See `signal/_ARCH.md`. | ✅ |
| `slack/` | 包 | Slack Bot channel — Events API + Web API + Socket Mode. Context and inbound/outbound mixins around `channel.py`. See `slack/_ARCH.md`. | ✅ |
| `sms.py` | 模块 | SMS channel provider. Sends/receives text messages via Twilio. Inbound via webhook, outbound via REST API. Pure text (no markdown). | ✅ |
| `telegram/` | 包 | Telegram Bot channel via Bot API (polling / webhook). See `telegram/_ARCH.md`. | ✅ |
| `voice_channel.py` | 模块 | Voice/phone call channel. Twilio ConversationRelay WebSocket protocol; its text is read aloud, so it declares `spoken` and the outbound downgrade writes no link into it. Framework layer is WebSocket-library-agnostic — business layer injects receive/send functions. | ✅ |
| `webhook.py` | 模块 | Generic webhook push channel. Converts OutboundMessage to JSON POST to user-specified URL. Suitable for third-party integrations like n8n, Zapier, or platforms. Reasoning payload is security-default OFF and requires explicit `metadata.webhook_include_reasoning=true` opt-in. | ✅ |
| `wechat/` | 包 | WeChat channel via iLink protocol. QR code login (AsyncLoginProtocol), bidirectional text/media messaging, typing indicator, multi-account support. See `wechat/_ARCH.md`. | ✅ |
| `wecom/` | 包 | WeCom channel — self-built application (Webhook + AES-CBC) and AI Bot (`aibot_channel.py`), each with its own inbound mixin. See `wecom/_ARCH.md`. | ✅ |
| `whatsapp/` | 包 | WhatsApp channel via the Baileys 7.x Node bridge. QR code pairing (AsyncLoginProtocol), bidirectional text/media/reaction messaging, presence sync. See `whatsapp/_ARCH.md`. | ✅ |
| `_ilink/` | 共享库 | WeChat iLink HTTP protocol client. QR code fetch/poll, message send/receive, media upload/download, silk audio conversion. Used by `wechat/`. See `_ilink/_ARCH.md`. | ✅ |
| `zalo.py` | 模块 | Zalo Official Account channel. Supports bidirectional text/image/file messaging, getoa health check, and collect_issues diagnostics. | ✅ |

## 出站契约（所有 Provider 的 `send()`）

| 规则 | 说明 |
|------|------|
| 成功才返回 | 只有平台确认接受后才正常返回平台消息 id；未连接、无收件人、平台拒绝一律抛 `ChannelSendError`，`except` 内不得 `return None`。 |
| id 声明 | 平台不回传消息 id 的渠道声明 `ChannelCapabilities.message_ids=False`：DingTalk、IRC、VoiceCall、WeChat iLink、WeChat 公众号、企业微信智能机器人、企业微信应用、Webhook。其余渠道返回 `None` 视为未确认（纯媒体消息豁免）。 |
| 多段文本 | 逐段单独成请求的 Provider 经 `../core/chunk_delivery.py` 的 `deliver_chunks` 投递：首段失败原样抛出，由总线重试整条（此时尚无内容送达）；后续各段单独重试（用渠道自己的 `retry_config` / `should_retry`），仍失败则抛 `ChannelSendError.for_text_chunks`（`accepted=True`、不可重试），总线不会重发收件人已收到的段。多段合并为一次请求的渠道（邮件、语音、WeChat iLink）不适用。 |
| 先文本后附件 | 附件逐个独立尝试（`../core/attachment_delivery.py` 的 `attempt_attachments` / `deliver_attachments`），一个失败不阻塞其余；LINE 例外：单次请求，媒体消息在前。 |
| 失败具名上报 | 附件失败汇总为一次 `ChannelSendError.for_attachments`：文本或其他附件已送达则 `accepted=True` 并列出 `failed_attachments`，由总线只重投未送达部分；否则按失败性质决定是否重试。 |
| 永久 vs 临时 | 仅"重试不可能改变结果"的失败判永久：类型不支持、本地文件缺失/不可读/为空、无可用来源、平台校验拒绝（`ChannelSendError.from_http_status` 对 4xx 同理，408/425/429/5xx 为临时）。URL 下载失败按临时失败重试。HTTP 调用抛出的传输错误：请求没发出去（拒绝或解析失败、连接超时、连接池超时、代理拒绝）可重试，等答复时的读写超时、连接被重置、协议错误不重试，因为平台可能已收下，重发会让收件人看到两遍。包成 `ChannelSendError` 的 Provider 只需 `raise ChannelSendError(...) from exc`，`ChannelSendError.retriable` 读取 `__cause__` 套用这条规则（`may_have_reached_platform`）；原样抛出 `httpx` 错误的 Provider（Slack、钉钉、Telegram）交给 `reliability/retry.py` 按类型判。 |
| 不静默丢弃 | 不支持的附件不得被悄悄略过；永久失败由总线剥离媒体并向收件人发本地化说明。 |
| 能力即行为 | `capabilities.media` / `file_upload` 必须与真实发送行为一致，`downgrade_components` 据此剥离。 |

守卫测试：`tests/channels/providers/test_send_contract.py`（`message_ids` 声明与 `send()` 内不吞错）、`test_chunk_delivery_contract.py`（渲染出多段的 Provider 文件必须调用 `deliver_chunks`；例外只有两类，都登记在测试里：不逐段发送的写进 `_NOT_POSTED_CHUNK_BY_CHUNK` 并写明理由，把分块交给同包投递文件的写进 `_HANDED_TO_DELIVERY_FILE`（QQ：`channel.py` 渲染、`reply.py` 投递），此时投递文件必须调用 `deliver_chunks`，渲染文件不再渲染或两个文件不同包即红；任何 Provider 文件都不得在遍历 `render` / `split…` 结果的循环里 `await`，即不得另写一条手写投递路径，检查按调用名识别分片，推导式与 `asyncio.gather` 不在其内；各发送路径的行为由 Provider 自己的投递测试固定）、`test_connect_failure_retry_contract.py`（Slack、钉钉、LINE、Telegram 经真实 Channel、真实 HTTP 客户端与总线：连接建立失败按重试策略重试，次数不取决于 Provider 把错误原样抛出还是包成 `ChannelSendError`）、`test_button_edit_contract.py`（声明了 `capabilities.buttons` 的渠道必须在 `_EDIT_COVERED` 里点名一个占位编辑丢按钮时会失败的测试，点名的测试文件必须存在；回复换掉占位之后没有任何环节再补发按钮）。已知局限：多段文本在后段失败时，其后的附件不再发送且不在错误中具名；WhatsApp 桥接对媒体无送达回执；`httpx` 的读、写、连接超时不被默认重试（请求可能已被平台收下），LINE、Zalo、Signal、短信这四个把所有 `httpx` 错误（含读超时）包成可重试 `ChannelSendError` 的 Provider 除外。
