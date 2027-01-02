# client 模块架构

[INPUT]
- `HostProfile`、`CloudHostProfile`、宿主注入 `CredentialStore`
- 宿主驱动的手工 HTTP 流程：`HandshakeAttempt`、`PreparedRequest`、`HttpResponse`、流式 chunk
- 服务端 JSON 响应（turn-state、mobile sessions、voice ticket）、SSE 明文事件块（审批、file_diff、artifacts）
- 云端控制平面 `https://<cp-host>` 与 Bearer 令牌

[OUTPUT]
- UniFFI 对象 `MobileClient`、`CloudClient`、`HandshakeAttempt`、`HandshakeTicket`、`PreparedRequest`、`EventStreamDecoder`
- 单飞握手（`begin_handshake` 返回 `HandshakeTicket` 的 `attempt_id`/`is_leader`；复用未消费尝试，`complete` 单次消费）、Generation 递增的会话槽
- 单次 `e2ee_session_unknown` 恢复：`open_response` 标记，宿主重握手，`prepare_retry` 仅对安全读生成新会话请求；写操作永不自动重放；恢复标记限制为一次
- 重试策略 `retry_decision` 与 DTO 解析（`TurnStateDto`、`MobileHubSessionsDto`、批量 `ToolApprovalBatchDto`/`ToolApprovalItemDto`、ADE `FileDiffDto`/`ArtifactDto`/`ArtifactsEventDto`、voice ticket、推送外层 `MobilePushPayloadDto`/`MobilePushType`）
- `MobileClient::prepare_voice_ticket_request`、`prepare_push_register_request` / `prepare_push_unregister_request`
- `CloudClient`：独立 `cloud:<profile_id>:bearer_token` 凭据、HTTPS origin 与 `/proxy/me/api/v1` 路径映射、无 E2EE/cookie 混发；`prepare_attachment_upload_request` 保留 `multipart/form-data` 头（50 MiB 上限）

[POS]
宿主状态机边界。核心不做网络 I/O；宿主从 `request()` 取请求，经平台传输发送且不跟随重定向，再把响应交回 `open_response` 或流式 decoder。凭据读写只发生在构造/接纳配对链接/更新令牌时，并通过回调接口委托宿主安全存储。`CloudClient` 与自托管 `MobileClient` 完全分离，云端请求直接返回 `HttpRequestSpec`（Bearer 头），自托管请求只走 Noise 封密；附件上传 multipart 仅走云端直连路径（E2EE 服务端解密后固定 JSON 内容类型，无法接收 multipart Form）。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `mod.rs` | 聚合导出 client 类型与函数 | — |
| `core.rs` | `ClientCore`/`ClientState`：凭据加载与保存、配对链接接纳（origin/通道/设备一致性校验）、会话安装与代际、单飞握手 ticket、relay landing 写入 cookie jar | ✅ |
| `requests.rs` | 封请求准备（先 URL 归一化/percent 解码再拦截 relay `/d` 前缀，含大小写变体）、同核校验与一次性安全读恢复重封 | ✅ |
| `objects.rs` | UniFFI 对象实现与生命周期：客户端构造、单飞 `HandshakeTicket`、请求响应开启（单次）、流式解封器、语音票据请求方法 | ✅ |
| `dto.rs` | 会话/轮次/移动 Hub 会话 DTO 及严格 JSON 解析 | ✅ |
| `approval_dto.rs` | 批量 `tool_approval_request` 解析：`actionRequests`/`reviewConfigs` 1:1 全量配对、`batch_size` 与 `domain_approval`/`irreversible_destructive`/`socially_irreversible` 等风控标记 | ✅ |
| `ade_dto.rs` | ADE `file_diff` 与 `artifacts` SSE 解析：代码 Diff 字段/行数/截断标记与交付物卡片字段（不暴露宿主 file_path） | ✅ |
| `attachments.rs` | 云端附件 multipart 构建：50 MiB/文件上限、文件名/MIME/chat_id 校验、随机 boundary 与字段编码 | ✅ |
| `voice_ticket.rs` | 语音 WebSocket 票据响应严格解析（仅 `data.ticket` 非空字符串） | ✅ |
| `mobile_push.rs` | 推送设备登记/注销封密请求构建（deviceId/transport/token/hostId 校验）与外层密文载荷闭集解析 | ✅ |
| `cloud.rs` | `CloudClient`：云端 profile 校验装配、独立 Bearer 凭据槽、`/proxy/me/api/v1` 直连请求与 multipart 上传构建、头隔离 | ✅ |
| `retry.rs` | 写操作与幂等读的失败分类：精确 session unknown 仅安全读单次恢复，写操作不自动重放；超时/断流/5xx 仅读可重试；普通 409 与升级要求永不重试 | — |

## 约束

- 写操作（审批解决、发送消息、切 Cron，即 POST/PUT/PATCH/DELETE 等非安全读）严禁因超时、断流、5xx、普通 409 或未经 Noise 认证的明文 `e2ee_session_unknown` 自动重发；收到任意 409 后需重握手并由宿主核对服务端状态，再显式发起新请求。
- 自托管中继 profile 的 `prepare_request` 在 URL 归一化与 percent 解码之后拒绝 `/d`、`/D`、`/d/...`、`/D/...` 目标，要求使用 landing 后的无设备前缀路径；拒绝发生在消耗 `FrameSender` 计数器之前。
- 只有安全读（GET/HEAD/OPTIONS）的精确 `409 e2ee_session_unknown` 允许重握手后重发一次；第二次仍未知返回 `RetryAlreadyUsed`，写操作返回 `RetryNotAllowed`。
- 会话槽每次握手安装递增 `generation`；`prepare_retry` 要求新代际已建立，否则返回 `RetryNotAllowed`。
- 并发 `begin_handshake` 只产出一个 `is_leader=true` 的 `HandshakeTicket`，其余调用拿到相同 `attempt_id` 的 follower ticket；`HandshakeAttempt::attempt_id` 与 ticket 一致。
- 对外 `SessionStateDto` 只暴露会话 ID 前 8 字符前缀，不跨 FFI 泄漏完整会话 ID。
