# client 模块架构

[INPUT]
- `HostProfile`、宿主注入 `CredentialStore`
- 宿主驱动的手工 HTTP 流程：`HandshakeAttempt`、`PreparedRequest`、`HttpResponse`、流式 chunk
- 服务端 JSON 响应（turn-state、mobile sessions、SSE 明文事件块）

[OUTPUT]
- UniFFI 对象 `MobileClient`、`HandshakeAttempt`、`PreparedRequest`、`EventStreamDecoder`
- 单飞握手（`begin_handshake` 复用未消费尝试，`complete` 单次消费）、Generation 递增的会话槽
- 单次 `e2ee_session_unknown` 恢复：`open_response` 标记，宿主重握手，`prepare_retry` 生成新会话请求；恢复标记限制为一次
- 重试策略 `retry_decision` 与 DTO 解析（`TurnStateDto`、`MobileHubSessionsDto`、`ToolApprovalRequestDto`）

[POS]
宿主状态机边界。核心不做网络 I/O；宿主从 `request()` 取请求，经平台传输发送且不跟随重定向，再把响应交回 `open_response` 或流式 decoder。凭据读写只发生在构造/接纳配对链接/更新令牌时，并通过回调接口委托宿主安全存储。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `mod.rs` | 聚合导出 client 类型与函数 | — |
| `core.rs` | `ClientCore`/`ClientState`：凭据加载与保存、配对链接接纳（origin/通道/设备一致性校验）、会话安装与代际、请求准备与一次性重试、relay landing 写入 cookie jar | ✅ |
| `objects.rs` | UniFFI 对象实现与生命周期：客户端构造、单飞握手对象、请求响应开启（单次）、流式解封器 | ✅ |
| `dto.rs` | 会话/轮次/移动 Hub 会话与工具审批 DTO 及严格 JSON 解析；审批事件数据行合并 | ✅ |
| `retry.rs` | 写操作与幂等读的失败分类：精确 session unknown 单次恢复；超时/断流/5xx 仅读可重试；普通 409 与升级要求永不重试 | — |

## 约束

- 写操作（审批解决、发送消息、切 Cron，即 POST/PUT/PATCH/DELETE 等非安全读）严禁因超时、断流、5xx 或普通 409 自动重发。
- 自托管中继 profile 的 `prepare_request` 拒绝 `/d` 或 `/d/...` 目标，要求使用 landing 后的无设备前缀路径。
- 只有 `409` 且 JSON `code == "e2ee_session_unknown"`（明文，中间件在路由前返回）允许重握手后重发一次；第二次仍未知返回 `RetryAlreadyUsed`。
- 会话槽每次握手安装递增 `generation`；`prepare_retry` 要求新代际已建立，否则返回 `RetryNotAllowed`。
- 对外 `SessionStateDto` 只暴露会话 ID 前 8 字符前缀，不跨 FFI 泄漏完整会话 ID。
