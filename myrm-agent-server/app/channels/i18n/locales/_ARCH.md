# channels/i18n/locales/

## 架构概述

渠道 i18n 本地化资源（JSON + Fluent）。上级文档：[../../_ARCH.md](../../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `en.ftl` | 数据 | 英文 Fluent 翻译（渠道命令回复、系统消息、WebUI 后台 bash 完成通知 `bash_bg_finish_*`、后台任务结束通知 `background_*`（`background_blocked_voice_hint` 是阻塞结局的一句提示，附在标题行后：语音播报只读标题，靠它告诉用户任务在等他）、阻塞通知里服务端自有原因句的译文 `blocked_reason_*`（十句，英文条目与任务运行器里的常量逐字相同，由 `core/channel_bridge/blocked_reason_text.py` 取用）、Goal stream 失败通知 `goal_stream_failed_*`、知识转正审批原因 `knowledge_patch_review_reason`、Agent picker 提示、预算拦截消息、附件降级/失败提示 `attachment_*_note`、异步委派（`/delegate`）的 `delegation_*`：四条流程回复（缺少任务、并发上限、已收到回执（附 `/stop` 取消提示）、补充指引已注入）与任务结束时的页眉和通知（`delegation_done` / `delegation_failed` / `delegation_timed_out` / `delegation_no_output` / `delegation_duration_minutes` / `delegation_duration_seconds`）、失败回合的成员安全错误文案 `error_*` 及仅可信所有者私聊使用的账户指引 `error_billing_owner` / `error_billing_owner_platform` / `error_auth_owner` / `error_model_not_found_owner`、loop guard 暂停回合的回复 `placeholder_tool_stuck_paused`、停机取消了正在运行的回合时发给该聊天的 `turn_interrupted_by_restart`（该回合不会重放，请对方重新发送）、Discord `/voice` 命令的全部回复 `voice_*`（无权限、仅所有者、语音未启用、仅限服务器、需指定频道、加入成功与失败、离开、不在语音频道、已连接与未连接，按调用者的 Discord 语言渲染）、`/compact` 的回复（成功附聚焦主题 `compact_topic_hint`；没压缩按缘由分 `compact_skipped_nothing` / `compact_skipped_busy` / `compact_skipped_paused` / `compact_failed`，均不含异常原文）、外部 Agent 权限请求的审批卡页眉 `approval_permission_title`，`zh-CN.ftl` 同步） | — |
| `zh-CN.ftl` | 数据 | 简体中文 Fluent 翻译（含 `bash_bg_finish_*`、`goal_stream_failed_*`、`blocked_reason_*`） | — |
| `en.json` | 数据 | 英文 JSON 翻译（错误提示） | — |
| `zh-CN.json` | 数据 | 简体中文 JSON 翻译（错误提示） | — |
