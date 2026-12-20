# channels/providers/qq/

## 架构概述

QQ 渠道 Provider 实现（入站/出站、凭证、路由）。上级文档：[../../_ARCH.md](../../_ARCH.md)。

出站回复按入站消息登记的被动回复窗口与回复额度出票（`passive.py`），`reply.py` 经 `deliver_chunks` 逐段发送：额度内为被动回复，窗口或额度用尽、或平台拒绝被动凭证时改发主动消息。渲染在 `channel.py`、投递在 `reply.py`，所以 `tests/channels/providers/test_chunk_delivery_contract.py` 的 `_HANDED_TO_DELIVERY_FILE` 登记了这一对：`reply.py` 不再调用 `deliver_chunks` 该测试即红。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | QQ channel provider package. | ✅ |
| `api.py` | 模块 | QQ HTTP layer. Called by channel.py (health, token, typing) and reply.py (messages) via QQClient. | ✅ |
| `channel.py` | 模块 | QQ Official Bot channel. WebSocket real-time event reception, inbound booking in the passive-reply ledger, REST API message sending through ReplySender, typing indicator. | ✅ |
| `helpers.py` | 模块 | app.channels.providers.qq.helpers — Pure helper functions for QQ channel. | ✅ |
| `passive.py` | 模块 | Pure bookkeeping without I/O; the clock is injectable. channel.py records inbound messages and claims the typing slot, reply.py claims one ticket per reply part. | ✅ |
| `reply.py` | 模块 | Outbound core of the QQ provider. channel.py renders the message and hands the chunks over. | ✅ |
