# protocol 模块架构

[INPUT]
- 宿主传入的 method、origin-relative target、可选明文 body、附加 headers、配对令牌与 relay cookie
- 服务端/中继返回的 `HttpResponse`（status、headers、完整 body 或流式 chunk）与 `PreparedRequest` 会话状态

[OUTPUT]
- `HttpRequestSpec`（method、url、headers、body、`follow_redirects=false`）
- `OpenedResponse`（`Json` / `Plain` / `EventStream` / `SessionUnknown` / `UpgradeRequired`）
- `SealedEventStream` 与 `SseParser` / `SseBlock`
- 握手请求构造与回复验证、`FrameContext` 绑定路径推导

[POS]
HTTP 级 E2EE 协议层。负责把应用请求绑定到解码路径并封成密文，把响应严格解封并区分明文错误、精确会话丢失、升级要求与重定向；不持有客户端状态机，不做网络 I/O。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `mod.rs` | 聚合协议导出 | — |
| `constants.rs` | 协议版本、prologue、握手路径、首领/内容类型/事件名、状态与请求方法判定 | — |
| `http.rs` | `HttpHeader`/`HttpRequestSpec`/`HttpResponse` 记录、禁止请求头名单、媒体类型与错误码识别 | — |
| `request.rs` | origin 归一化、target 同源校验、严格 percent 解码（UTF-8）、`build_sealed_request`（体/pair 帧、Cookie、Content-Type 替换） | ✅ |
| `response.rs` | 封 JSON 解封与头部清理、完整 SSE 解封、明文接受规则（非 2xx/204/205/304/空 2xx）、301/302/303/307/308 写方法（含 DELETE）拒绝、409/426 分类 | ✅ |
| `sse.rs` | 增量 SSE 行/块解析（LF/CRLF、跨 chunk UTF-8 字节、单行/单事件 16 MiB 缓冲上限 fail-closed）与 `event: e2ee_frame` 严格解封，注释与心跳忽略，注入事件/损坏帧失败关闭 | ✅ |
| `handshake.rs` | `e2ee_hello` 请求体与 `e2ee_ready` 回复校验（426/拒绝状态/Retry-After/会话 ID 解密），创建已钉静态公钥的 `E2EESession` | ✅ |

## 约束

- 请求目标必须是单个 `/` 前缀的同源相对路径；拒绝 `//`、反斜杠、fragment、控制字符、非法 percent 转义与变换主机的目标。
- 封密文书写的 `X-E2EE-Session`、`X-E2EE-Pair-Token`、`Cookie`、`Host`、`Content-Length` 等头由核心全权管理，宿主传入同名头即拒绝。
- 2xx 却未加密且有 body 的响应返回 `UnsealedResponse`；事件流出现非 `e2ee_frame` 事件返回 `UnsealedEvent` 并使流不可继续使用。
