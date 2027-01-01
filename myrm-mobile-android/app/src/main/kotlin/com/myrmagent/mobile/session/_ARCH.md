# session 包架构

[INPUT]
- `core/` 的 `SecureApiClient` / `OkHttpTransport` / `HandshakeCoordinator`
- `data/` 的 `HostRoster` 与 `CredentialStore`
- 宿主下发的配对链接、SSE 事件解密块

[OUTPUT]
- `HostSession`：单宿主客户端、传输、协调器、审批队列与聊天流
- `HostSessionManager`：名册切换、配对、撤销、关闭活动会话并清空 SSE/审批
- `ChatStreamController`：`EventStreamDecoder` 增量消费、连接状态；`SseEventParser`：事件摘要与 `ToolApprovalBatchDto` 解析
- `MobileEndpoints`：Hub、Cron 列表与触发写操作的真实端点封装

[POS]
宿主会话编排层。切换/撤销宿主立即取消旧 SSE、清空审批与聊天状态并关闭旧 `MobileClient`；配对时以核心 `parsePairingLink` 与 `adoptPairingLink` 校验原/通道/设备并写宿主凭据命名空间；`resolveApproval` 与 `sendMessage` 走真实 `/api/v1/agents/agent-stream` 写流且不自动重放；`attach` 为安全读，断线显示 `RECONNECTING` 状态并按上限 15 秒退避。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `HostSession.kt` | 单宿主对象生命周期、审批队列 `StateFlow`、`close()` 清空与关闭 client |
| `HostSessionManager.kt` | 多宿主切换/配对/撤销/添加槽位；关闭旧会话并同步名册 flows |
| `ChatStreamController.kt` | 附件流、发送消息、审批续跑；SSE 分块喂给核心 decoder |
| `SseEventParser.kt` | 解密事件块解析（文本摘要、评论忽略、审批批转交） |
| `ChatModels.kt` | `ChatEvent`、`StreamStatus`、`ChatUiState` |
| `MobileEndpoints.kt` | `/remote-access/mobile/sessions`、`/cron` 列表与触发请求及 JSON 摘要解析 |

## 约束

- 写操作绝不因超时/断流/普通 409/明文 `e2ee_session_unknown` 自动重发；审批续跑由显式批次提交触发。
- 切换宿主必须同步清理审批队列和聊天/SSE 状态。
