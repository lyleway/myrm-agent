# core 包架构

[INPUT]
- `uniffi.myrm_mobile_core` 对象与记录（`HttpRequestSpec`、`HttpResponse`、`MobileClient`、`HandshakeTicket` 等）
- OkHttp 与 JVM 标准库 SHA-256/Base64

[OUTPUT]
- `CoreTransport` / `HttpStream` 传输边界与 `OkHttpTransport` 实现（禁重定向、禁连接重试）
- `HandshakeCoordinator`：协程单飞握手与 409 后重握
- `SecureApiClient`：封请求执行、安全读 409 单次恢复、写操作禁止自动重放、SSE 流式消费
- `KeyFingerprint`：桌面静态公钥 SHA-256 指纹

[POS]
传输与会话协议适配包。所有加密由 Rust 核心完成；本包只把 `HttpRequestSpec` 透传给 OkHttp、把响应原样交回核心，并强制 `followRedirects=false`、`followSslRedirects=false`、`retryOnConnectionFailure=false`。单飞协调器消费 `HandshakeTicket.isLeader()/attemptId()`：只有 leader 发送 `e2ee_hello`，follower 等待同一 deferred 结果；`409 e2ee_session_unknown` 仅安全读可重握后 `prepareRetry` 一次，写操作不重放。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `CoreTransport.kt` | `CoreTransport` 与流式 `HttpStream` 边界接口 |
| `OkHttpTransport.kt` | OkHttp 客户端（关闭重定向/连接重试）与请求/流响应映射 |
| `HandshakeCoordinator.kt` | 单飞握手/续握手、attemptId 去重与 leader 网络执行 |
| `SecureApiClient.kt` | `executeJson`/`streamEvents`、App 级异常与安全读单次恢复；写 409 续握但不重放并抛 `WriteSessionUnknownException` |
| `KeyFingerprint.kt` | URL-safe base64 公钥解码与 SHA-256 分组指纹 |
| `CloseableExt.kt` | `useNative` 原生句柄安全关闭扩展 |
