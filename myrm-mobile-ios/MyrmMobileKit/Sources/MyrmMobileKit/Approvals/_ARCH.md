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
| `ApprovalModels.swift` | DTO 展示视图：风险标记、花费摘要、字段文本与多行判断、`editOutcome(changedTexts:)` 调用 Rust `buildApprovalEditPayload`；批量视图与聊天审批列表解码类型、决议枚举 |
| `ApprovalCoordinator.swift` | 线程安全 pending 批次存储；`ingest(eventBlock:)` 解析 `tool_approval_request`；`loadChatApprovals`；`resolveApproval`/`approveWithEdits`；404 视为已处理；按项移除并保持多条目批次其余项可见 |

## 约束

- 字段类型无法写回原 JSON 类型时在联网前失败关闭（`ApprovalEditError.invalidFields`）。
- 锁定屏幕/非活跃场景由 App 与通知扩展禁用决策；协调器不提供任何自动批准路径。
- 服务端手机路由只接受 decision；若编辑载荷被路由拒绝（422），错误按普通请求失败呈现。
