# E2EE 模块架构

[INPUT]
- `MobileClient`、`HandshakeCoordinator`、`HTTPTransport`、UniFFI `retryDecision` 与响应分类

[OUTPUT]
- `SealedHTTPClient`：封密请求/响应、SSE 流、读恢复与写不重放
- `SealedResponse`/`SealedClientError`、`JSONValue`

[POS]
封密协议编排层。每次逻辑操作先确保会话；精确 `409 e2ee_session_unknown` 仅允许幂等读重握手后用 `prepareRetry` 重发一次，写操作重握手后抛出需核对状态的错误且绝不重放；普通 409/5xx/超时按 Rust 策略仅读可重试一次。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `SealedHTTPClient.swift` | 会话确保与代际感知重握手（`reestablish(ifStillAt:)`，并发 409 复用已建成的新会话）；`send` 封装准备/发送/openResponse 循环与瞬时只读重试；`mobileSessions`/`turnState`、JSON POST 辅助与路径组件编码 |
| `SealedHTTPClient+Stream.swift` | GET/POST 封密 SSE：`openEventStream(method:target:body:extraHeaders:)` 支持 `POST /api/v1/agents/agent-stream` 新回合与审批续跑；非 SSE 响应按 409/426/5xx/错误体规则处理，增量 `pushChunk`/`finish` 解密 |
| `SealedResponse.swift` | `SealedResponse` 值封装及 DTO 解析；`SealedClientError` 包含 upgradeRequired、写会话丢失需核对、重试耗尽、普通请求失败与传输/核心错误 |
| `JSONValue.swift` | 类型化 Codable JSON 值，替代非类型化字典用于请求体与审批参数 |

## 约束

- 写方法（POST/PUT/PATCH/DELETE 等，包括 POST agent-stream）在超时、断流、5xx、普通 409 与 `e2ee_session_unknown` 下都不得自动重发；写遇会话丢失仅重握手后抛出需核对状态错误。
- 并发安全读同时收到 409 时，`reestablish(ifStillAt:)` 依据会话代际复用已有新会话，避免多余握手。
- 流式解密器由流任务独占并在 `finish()` 收尾；消费方取消时通过 `onTermination` 取消上游字节任务。
