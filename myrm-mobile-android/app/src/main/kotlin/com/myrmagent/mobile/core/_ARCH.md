# core 包架构

[INPUT]
- `uniffi.myrm_mobile_core` 对象与记录（`HttpRequestSpec`、`HttpResponse`、`MobileClient`、`HandshakeTicket`、`retryDecision` 等）
- OkHttp 与 JVM 标准库 SHA-512/Base64

[OUTPUT]
- `CoreTransport` / `HttpStream` 传输边界与 `OkHttpTransport` 实现（REST/SSE 双 client、`openStream` 前置 `bindCancel` 绑定 `Call.cancel()`、禁重定向、禁连接重试、响应体/错误体上限、`AutoCloseable`）
- `HandshakeCoordinator`：协程单飞握手与 409 后重握
- `SecureApiClient`：封请求执行、token 角色门控与 `withTokenLock` 串行槽操作、`retryDecision` 安全读单次瞬态重试、安全读 409 单次恢复、写操作禁止自动重放、SSE 流式消费（取消时立即关闭 HttpStream、读取循环 `ensureActive`、200 流建立 `onOpened` 回调）
- `TokenScope` / `TokenActivator`：请求令牌角色（ACTIVE/HUB/CHAT）与准备阶段原子激活
- `KeyFingerprint`：桌面静态公钥 SHA-512 前 8 字节 4 组 4 位小写 hex 指纹
- `BoundedRead`：显式响应体上限读取与 `ResponseTooLargeException`

[POS]
传输与会话协议适配包。所有加密由 Rust 核心完成；本包只把 `HttpRequestSpec` 透传给 OkHttp、把响应原样交回核心，并强制 `followRedirects=false`、`followSslRedirects=false`、`retryOnConnectionFailure=false`。单飞协调器消费 `HandshakeTicket.isLeader()/attemptId()`：只有 leader 发送 `e2ee_hello`，follower 等待同一 deferred 结果；`retryDecision` 仅安全读重试一次，写操作绝不重放；`409 e2ee_session_unknown` 仅安全读可重握后 `prepareRetry` 一次，写操作不重放。非 ACTIVE 令牌角色在 `prepareRequest`/`prepareRetry` 前通过互斥锁原子激活并校验用途。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `CoreTransport.kt` | `CoreTransport` 与流式 `HttpStream` 边界接口；`openStream` 支持取消绑定回调 |
| `BoundedRead.kt` | `readBounded` 字节上限读取、`ResponseLimits` 与 `ResponseTooLargeException` |
| `StreamSupport.kt` | `StreamCancel` 将阻塞网络动作/HttpStream 绑定到协程取消（含 bind 前已取消），`classifyTransportFailure` 映射重试类别 |
| `TokenScope.kt` | `TokenScope` 枚举与 `TokenActivator` 接口 |
| `OkHttpTransport.kt` | REST/SSE 分离 OkHttp 客户端（关闭重定向/连接重试）、`readTimeout` 策略、`openStream` 在 `call.execute()` 前绑定 `call.cancel()`、幂等取消关闭流、上限读取、`close()` 回收连接池与 dispatcher |
| `HandshakeCoordinator.kt` | 单飞握手/续握手、attemptId 去重与 leader 网络执行 |
| `SecureApiClient.kt` | `executeJson`/`streamEvents`、`withTokenLock`、token 角色门控、安全读 timeout/disconnect/5xx 单次重试与 409 单次恢复；写 409 续握但不重放并抛 `WriteSessionUnknownException`；`openStream` 前绑定取消句柄并覆盖等待响应头阶段，读循环逐次 `ensureActive`；200 事件流建立时触发 `onOpened` |
| `KeyFingerprint.kt` | URL-safe base64 公钥解码与 SHA-512 前 8 字节指纹 |
| `CloseableExt.kt` | `useNative` 原生句柄安全关闭扩展 |
