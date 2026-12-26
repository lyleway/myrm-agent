# chat/ 模块架构

## 架构概述

`@/services/chat` 分片实现：会话 REST / SSE 客户端按关注点拆成七个模块，`chat.ts` 是 facade：自己保留会话列表与历史的请求函数、详情与会话设置（标签、技能、MOA 预设、工作目录）、消息分页读取、建议、标题 / 删除 / 导出、压缩归档与摘要、追赶简报与已读、置顶，并 `export *` 全部分片，所有调用方与测试仍从 `@/services/chat` 导入与 mock。分片之间只有类型依赖（`stream.ts` → `references.ts`），分片不反向依赖 `chat.ts`。

## 文件清单

| 文件            | 职责                                                                                                                                                                                                                                                                             |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `trajectory.ts` | 会话轮次大纲（`getChatOutline` / `TurnOutlineItem`）                                                                                                                                                                                                                                                           |
| `workspace.ts`  | 会话访问根授予 / 撤销、目录浏览、工作区文件树 / 搜索 / 监听 / 内容地址、上传 / 新建 / 重命名 / 移动 / 删除                                                                                                                                                                       |
| `references.ts` | 输入框 `@` 引用候选（`suggestReferences`）与引用载荷类型                                                                                                                                                                                                                         |
| `stream.ts`     | 发起回合的请求体 `StreamRequestBody`、`createAISearchStream`、取消（按消息 / 按会话）、回合预热、计划确认 / 人工闸门作答、`resumePlanConfirmStream`（请求体不带智能体，无会话 / 无模型时抛错，HTTP 409 抛 `ApprovalAlreadyResolvedError`，续流结束后 `finalizeAgentStreamTurn`） |
| `branching.ts`  | 上下文固定文件、上下文分支（列出 / 创建 / 派生）、聚焦清空、重新生成、兄弟版本、截断与回退                                                                                                                                                                                       |
| `types.ts`      | 会话列表契约类型：`ChatItem`、`PaginationInfo`、`ChatHistoryResponse`（纯类型，不依赖任何分片）                                                                                                                                                                                  |
| `sharing.ts`    | 会话交接、裂变拓扑、会话分享                                                                                                                                                                                                                                                                                     |

## 依赖

- `@/lib/api`、`@/lib/utils/requestManager`
- `@/store/chat/types`（类型）
- `stream.ts` 只在调用时才动态加载：`@/lib/mobileRemote`（按会话取消、回合预热）；`@/store/useChatStore`、`@/store/chat/`（消息请求、流错误、流处理、自适应调度、会话恢复）与 `@/lib/utils/messageUtils`（`resumePlanConfirmStream`）
- 父模块 [services/_ARCH.md](../_ARCH.md)
