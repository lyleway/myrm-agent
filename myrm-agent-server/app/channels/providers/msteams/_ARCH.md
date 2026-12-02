# channels/providers/msteams/

## 架构概述

Microsoft Teams 渠道 Provider 实现（入站/出站、凭证、路由）。上级文档：[../../_ARCH.md](../../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包入口与导出 | — |
| `api.py` | 模块 | Bot Framework HTTP layer. Wraps OAuth token management, serviceUrl caching, activity POST/PUT/DELETE and reaction PUT/DELETE, providing low-level API capabilities for MSTeamsChannel. " | ✅ |
| `auth.py` | 模块 | app.channels.providers.msteams.auth — Bot Framework JWT validator. Fetches public keys via OpenID Connect metadata, verifies JWT signature, issuer, audience, an | ✅ |
| `channel.py` | 模块 | MSTeams Bot channel implementation. Supports message edit/delete, Adaptive Card interactive components, file attachments, typing indicator, and placeholder streaming. `edit_placeholder_message` puts the first render chunk in the placeholder; a final reply with buttons replaces it as the Adaptive Card `send` makes of it (an edit of text alone would drop the buttons), one without stays a text edit. | ✅ |
| `helpers.py` | 模块 | Stateless helpers for MSTeamsChannel; channel.py stays focused on the Channel lifecycle and I/O. `EMOJI_TO_TEAMS_REACTION` maps the glyphs the status reactions can reach to Teams reaction IDs (Teams Emoji Reactions Reference); a glyph without an ID is not sent. | ✅ |
| `inbound.py` | 模块 | `MSTeamsInboundMixin`: Bot Framework activity parsing, JWT verification, invoke / conversationUpdate handling and the webhook route (`register_routes`, which registers nothing for an object that is no `RouteRegistrar`). A card click (`invoke`) reports the `isGroup` of its conversation like a typed message, and counts as addressed to the bot (`mentioned`) because it is made on the bot's own card. | ✅ |
| `models.py` | 模块 | Pydantic models for Microsoft Bot Framework activity payloads. | ✅ |
