# middleware 模块架构


---

## 架构概述

FastAPI 全局 HTTP 中间件。提供文本清洗、认证、缓存控制和凭据撤销守卫。
执行顺序见 `app/server/middlewares.py`（LIFO）：TextSanitizer → HostAllowlist → SessionIdle → **Auth（内层注册）→ E2EE（外层注册）→ …**  
**实际请求顺序**：… → **E2EE → Auth** → SessionIdle → …（E2EE 必须先解密 pair/body，Auth 才能读取 `e2ee_pair_token`）

**连接撤销**：`RevocationGuardMiddleware` 最后注册，是 `register_middlewares` 所注册中间件里最外层的一个（其外只有不碰 `send` 的尾斜杠别名），纯 ASGI、只包 `send`：认证中间件跑完后按 `scope["state"]` 里的 `auth_source` / `admission_path` 判出凭据类，把已建立的 WebSocket 与 `text/event-stream` 响应登记到 `connection_registry`，凭据被撤销时断开该类连接（见 `revocation_guard.py` 行）。

**请求体边界**：改写请求体的中间件（E2EE 解密、文本清洗）一律是纯 ASGI，改写在 `receive` 通道上完成（`asgi_body.py`），下面的每一层（含 BaseHTTPMiddleware）与路由读到的都是改写后的正文；`BaseHTTPMiddleware` 子类不得读取或替换请求体、不得触碰 `receive`、不得处理 websocket，由 `tests/architecture/test_middleware_body_boundary.py` 守住。其余 BaseHTTPMiddleware（HostAllowlist、SessionIdle、Auth、CacheControl、Tracing）不碰请求体，保持原样。

在 Agent-in-Sandbox 架构下，Server 层作为沙箱内的单用户服务实例运行，
安全防护（防重放、限流等）由控制平台或反向代理在网络层处理。

---

## 文件清单

| 文件 | 地位 | 职责 |
|------|------|------|
| `max_body_size.py` | ✅ 核心 | 全局 ASGI 熔断器：包装底层 `receive` 函数，在 ASGI 层面限制请求体总大小（`MAX_REQUEST_BODY_BYTES`，15MB），防止超大文件上传导致的 OOM 和磁盘耗尽攻击；该常量同时是 wiki clip 表单文本字段的解析上限。 |
| `asgi_body.py` | ✅ 核心 | 纯 ASGI 请求体改写原语：`read_request_body`（从 `receive` 收齐整个请求体，客户端中途离开抛 `ClientDisconnect`，由最外层的 `MaxBodySizeMiddleware` 结束请求）、`replay_request_body`（先把替换后的正文作为整个请求体交出，之后交还真实的 `receive`，使断连探测与流式响应的断连监听保持真实）、`describe_replaced_body`（返回头部与替换正文一致的 scope 副本：长度、去掉分块、必要时换内容类型；调用方的 scope 不被改动）。 | ✅ |
| `text_sanitizer_middleware.py` | ✅ 核心 | 纯 ASGI；入站用户文本清洗：对 query 参数、JSON body（`application/json` 与 `application/*+json`，含参数/大小写变体，任意嵌套）、urlencoded 表单调用 harness `strip_control_chars`，仅移除 C0/C1 控制字符、孤立 surrogate、U+FFFD 与模型控制 token `<\|…\|>`；`<think>`、`<function_calls>` 等标记属于用户内容，原样保留（推理/工具协议标签过滤属于模型输出管线）。无法解析的 JSON（截断、超长整数、过深嵌套）原样放行交由路由校验。query 的清洗落在 scope 副本上，外层看到的 scope 保持原样。 |
| `webhook_security.py` | ✅ 核心 | Webhook 安全加固中间件（原始字节防线）：在反序列化 JSON 之前强制校验请求体大小（默认 1MB），防止超大 Payload 导致单机沙箱 OOM 崩溃。 |
| `ingress.py` | ✅ 核心 | Public Ingress 强制代理纠偏中间件：监听 `/api/` 路由，将 Scheme/Host 覆写为 `get_public_ingress_base_url()`；loopback 与 RFC1918 私有 LAN Host 跳过覆写，避免本地/内网 WebUI 被 stale 公网 URL 劫持。 |
| `host_allowlist.py` | ✅ 核心 | WebUI 远程暴露时 Host 头 allowlist（DNS rebinding 防护）；公网 Ingress、在线隧道与自托管中继的主机在名单里 | ✅ |
| `session_idle.py` | ✅ 核心 | 远程暴露路径滑动刷新 WebUI session cookie（30min idle）。只续仍然有效的会话：续期前用请求开头同一个解析函数（`resolve_webui_session_username`）按当前密钥重新校验请求带来的 cookie，撤销（会话密钥轮换）时恰好在途的请求不会把已撤销的会话重新签成有效；空闲窗口只在放行时判一次，不在响应时重判 | ✅ |
| `e2ee.py` | ✅ 核心 | 纯 ASGI；对携带 `X-E2EE-Session` 的每个请求打开配对令牌帧与 JSON 体信封（只收已封的体，明文体拒绝），解密后的正文经 `receive` 交给下游，内容类型改为 `application/json`、长度与明文一致，并在 `send` 上以 `SealedResponse` 封住响应（JSON 整体、事件流逐事件，路由无须知道 E2EE）；会话与配对令牌放入 `scope["state"]`（路由里读作 `request.state`）；未知会话在到达任何处理器前 409 `e2ee_session_unknown`；解密失败 400；活跃请求 sliding refresh session TTL | ✅ |
| `auth.py` | ✅ 核心 | HTTP 单租户认证；local loopback 跳过 ingress DB；注入 admission_path/trust_zone/`auth_source`/`pair_bound_chat_id`；pair token 只取 E2EE 会话里密封的那一个（`resolve_request_pair_token`），头与 query 里的不算 | ✅ |
| `ws_auth.py` | ✅ 核心 | WebSocket ASGI 握手鉴权：远程暴露时握手地址只认语音票据（`ticket` 参数，purpose `mobile_ws`），注入 `scope.state.user_id`、`auth_source`（Origin 守卫据此识别凭票据放行的握手）与 pair 绑定 | ✅ |
| `revocation_guard.py` | ✅ 核心 | 纯 ASGI 撤销守卫，只包 `send`（不碰 `receive`，不取消处理器任务）。登记：WebSocket 在 `websocket.accept` 发出时、事件流在 `http.response.start` 的 `content-type` 为 `text/event-stream` 时，按 `credential_class_of(state)` 归类（`webui_session`→浏览器；`pair_token`→配对；`loopback`/`tailscale` 且 `admission_path` 不是 `loopback_direct`→开放网络；其余不登记）。竞态：进入守卫时先取各类代际快照，登记前复核，认证期间被撤销的连接在 accept 之前就拒绝（客户端见 HTTP 403），accept 之后才发现的以 4401 关闭。撤销：先把连接标记为已撤销，再发真实关闭（WebSocket 4401，事件流以空终结块结束），此后应用的 `send` 抛 `OSError`（服务器对端断开时的同一异常，Starlette 据此转成 `WebSocketDisconnect` / `ClientDisconnect`，只发不收的处理器也随之结束）；对被撤销的连接吞掉处理器因此抛出的 `Exception`（不吞 `CancelledError`；这是预期的结局，只在 DEBUG 记异常类型，不留错误栈），`finally` 注销；被撤销连接的调用要等它自己的关闭发出（或对端已走）才返回，因为服务器在应用返回时就关闭传输层，对端不读而滞留的关闭帧就永远发不出去，对端恢复读取后只见 1006。不持锁发送，对端不读的 `send` 不被取消。撤销只断传输：不终止终端进程、不中止智能体回合、不删除数据（重新附着要重新鉴权），撤销前已送达的字节追不回，文案与审计不承诺「立即完全隔离」；普通请求不登记，撤销时在途的普通请求照常返回（把已执行的写请求改成 401 会让客户端重试）。「等自己的关闭发出才返回」只在 uvicorn 默认的 websockets-sansio 实现上验证过：换 WebSocket 实现或服务器（含 granian）前，先在它上面跑 `tests/remote_access/test_credential_revocation_live.py`，读到的 4401 或等到关闭发出的行为不一致再改守卫 | ✅ |
| `auth_audit.py` | ✅ 核心 | Auth 审计 JSONL（`auth.py` 在非回环认证时写入；`session_revoked` 由 `services/audit/revocation_events.py` 写入）；建目录、轮转、写入（轮转与追加在同一把文件锁下完成）任一步失败只记 ERROR 日志、从不抛出（审计故障不得改变认证结果，也不得把锁定上报变成 500） | ✅ |
| `auth_alert.py` | ✅ 核心 | Auth 告警引擎（WebUI Remote / Sandbox） | ✅ |
| `observability.py` | ✅ 核心 | 请求 Tracing 中间件：一次请求只有一个身份（`X-Trace-Id` 响应头 = 错误信封 `error.trace_id` = 日志 id = OpenTelemetry 根 span 的 trace id）。只采纳入站 `X-Trace-Id` / W3C `traceparent` 里合法的 32 位十六进制 trace id（统一小写；16/64 位、全零、含注入字符的一律弃用并换成新生成的 UUID4 hex）。从 URL 提取 session_id，注入 TracingContext（ContextVar），同时写入 `request.state.trace_id`：最外层的未捕获异常处理器运行在本中间件之外，ContextVar 已复位，只能从 `request.state` 取回（`request_trace_id`）。云托管场景下确保反代/APM 注入的 trace-id 在 Server 入口不断链。 |
| `cache.py` | ✅ 辅助 | 缓存中间件（路径级 Cache-Control，仅 GET 请求，不覆盖响应已带的缓存头）。`/api/v1/user-agents*`（列表/详情/密钥/历史）与 `/api/v1/chats` 一律 `no-cache, no-store, must-revalidate`：写操作落在不同 URL 上，浏览器不会淘汰已缓存的读结果，缓存会让回读拿到旧值；技能存储路径保留短时 `private, max-age`。策略由 `tests/middleware/test_cache_control.py` 锁定。 |
| `trailing_slash_alias.py` | ✅ 核心 | 去斜杠别名中间件：按已注册路由树采集 `/x/` 集合端点，在路由匹配前把 `/x` 原地改写为 `/x/`。桌面/WebUI 经本地开发/静态代理时尾斜杠会被吃掉，否则 FastAPI 会回 `307` 到 `127.0.0.1:8080`，浏览器跨源跟随因缺 `Access-Control-Allow-Origin` 失败（会话/项目列表加载失败、输入框发送被锁）。 |

---

## 认证模式

| 功能 | Local | Sandbox / Remote |
|------|------|------------------|
| TextSanitizer | 启用 | 启用 |
| Auth | 本机/容器回环→`local-user` | CP HMAC 验签 → `SANDBOX_API_KEY` → 回环 |
| Security (anti-replay) | 不 register | 不 register（CP 网络层） |
| Cache | 启用 | 启用 |
| RevocationGuard | 启用 | 启用 |

---

## 依赖关系

### 内部依赖
- `app/config/settings`：`SANDBOX_API_KEY`
- `app/core/security/auth/public_paths`：公开路径规则（按路径 + 方法；认证与 Host/Origin 白名单共用）
- `app/platform_utils/deployment_capabilities`：部署能力位
- `app/middleware/auth_audit`：审计 JSONL

### 被依赖方
- `app/main.py`：中间件注册
