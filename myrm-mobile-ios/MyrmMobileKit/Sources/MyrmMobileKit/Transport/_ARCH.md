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
| `URLSessionTransport.swift` | `URLSessionConfiguration.ephemeral` + `RedirectBlocker` 拒绝 3xx 跳转；禁止 cookie/缓存；`send` 限制响应上限；`openStream` 使用 `URLSession.AsyncBytes` 按 SSE 块或 8 KiB 刷新投递，超限/取消映射为 `TransportError` |

## 约束

- 不实现 E2EE 或重试策略，只做原始 HTTP 字节传输；重试由 `SealedHTTPClient` 依 Rust `retryDecision` 判定。
- 响应体超过内存上限即失败关闭，避免流未定界导致扩展被杀。
