# Approvals 模块架构

[INPUT]
- UniFFI `ToolApprovalBatchDto`/`ToolApprovalItemDto`、`parseToolApprovalEvent`、`buildApprovalEditPayload`
- `SealedHTTPClient`（聊天审批查询与决议路由）

[OUTPUT]
- `ApprovalRiskFlag`、`ApprovalField`、`ApprovalItemView`、`ApprovalBatchView`、`ChatApprovalList`
- `ApprovalCoordinator`（SSE 批量入库、聊天审批加载、批准/拒绝/编辑后批准）

[POS]
移动审批模型与协调层。完整展示批量所有条目及风控标记；编辑后批准经共享 Rust 核校验类型并生成 `edited_args` 载荷；每项决议只移除对应卡片。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `ApprovalModels.swift` | DTO 展示视图：风险标记、花费摘要、字段文本与多行判断、`editOutcome(changedTexts:)` 调用 Rust `buildApprovalEditPayload`；批量视图携带 SSE `messageID`/`interruptID`；外部权限记录 `ChatApprovalRecord` 解码载荷并提取 agent/kind/command/paths/workspace/subject |
| `ApprovalCoordinator.swift` | 线程安全 pending 工具批次与外部权限存储；`ingest(eventBlock:)` 解析 `tool_approval_request` 与顶层 `messageId`；`loadChatApprovals` 保存外部 Agent 待办列表；`resolveExternalApproval` 仅向聊天审批路由发送 `{"decision": ...}` |
| `ToolApprovalDecisions.swift` | `ToolApprovalDecisionInput`、`AgentStreamRequestBuilder`（新回合/工具续跑/外部决议载荷构建）与 `resumeToolApproval`：工具审批按 `resumeApprovalStream.ts` 契约经 `POST /api/v1/agents/agent-stream` 发送 `resume_value`（`interruptId`、全部条目 `decisions`、`edit.args`、`extensions.allowAlways`、`action_digest`）并返回解密流 |

## 约束

- 字段类型无法写回原 JSON 类型时在联网前失败关闭（`ApprovalEditError.invalidFields`）。
- 锁定屏幕/非活跃场景由 App 与通知扩展禁用决策；协调器不提供任何自动批准路径。
- 两条审批通道严格分离：外部 Agent 权限（`GET/POST /api/v1/chats/{chat}/approvals`）只发严格 `{"decision": "approve" | "deny"}`，不携带编辑或额外字段；LangGraph 工具审批批次（`tool_approval_request`）必须经 `POST /api/v1/agents/agent-stream` 的 `resume_value.decisions` 续跑（支持 edit 携带 `args` 与动作摘要），禁止发往聊天审批路由。
