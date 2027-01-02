# Transport 模块架构

[INPUT]
- UniFFI `HttpRequestSpec`/`HttpResponse`/`HttpHeader` 记录与 Foundation `URLSession`

[OUTPUT]
- `TransportError`、`TransportLimits`、`HTTPStreamResponse`、`HTTPTransport`、`URLSessionTransport`

[POS]
平台网络 I/O 层。传输层始终阻止重定向、禁用 cookie/缓存、限制响应缓冲大小，并按 SSE 块边界增量投递字节。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `HTTPTransport.swift` | `HTTPTransport` 异步发送/开流契约；`HTTPStreamResponse`（状态/头/字节流）；统一错误分类与大小常量；`HttpHeader`/`HttpResponse` 辅助查询 |
| `URLSessionTransport.swift` | 分离 REST 与 SSE 两个 ephemeral `URLSession`（均独立 `RedirectBlocker`、禁 cookie/缓存）：REST 限制响应大小；SSE 会话使用 60s 空闲超时与 7 天资源预算，`openStream` 使用 `URLSession.AsyncBytes` 按 SSE 块或 8 KiB 刷新投递，不做整条流累计上限（单事件 16 MiB 由 Rust 解码器守门）；`mapError` 原样透传 `TransportError`（含 `responseTooLarge`），再分类 URLError/取消 |

## 约束

- 不实现 E2EE 或重试策略，只做原始 HTTP 字节传输；重试由 `SealedHTTPClient` 依 Rust `retryDecision` 判定。
- 响应体超过内存上限即失败关闭，避免流未定界导致扩展被杀。
