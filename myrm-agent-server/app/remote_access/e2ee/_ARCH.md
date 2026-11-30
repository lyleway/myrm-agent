# e2ee 子包架构

## 架构概述

Mobile remote E2EE 域：手机经 Quick Tunnel 等公网入口访问桌面时，路径上的隧道与中继看不到请求与响应的内容。协议是 `Noise_NK_25519_ChaChaPoly_SHA256`（prologue `myrm-remote-e2ee/2`），按公开发布的模式实现，官方测试向量直接适用：手机持有桌面静态公钥（扫码链接的 `#e2ee=` 片段），一次握手得到两个方向的传输密钥。NK 里发起方不带静态密钥，桌面不知道谁在连，会话由它携带的配对令牌授权；第二条握手消息的 `ee` 使每个会话对「桌面静态密钥日后泄漏」前向保密。

握手之后，请求与响应都是帧：`LE64(计数器) ‖ ChaCha20-Poly1305(计数器, 关联数据, 明文)`，计数器同时是随机数，上限 2^53（浏览器里仍是精确整数）。HTTP 请求会重叠、会乱序，所以计数器随帧走，接收端用 65536 位的滑动窗口判重放，而不是数位置；窗口比 WireGuard 的 8192 宽，是为了让慢响应不会落到持续事件流推进的计数器后面。先判窗口、再验 MAC、最后才提交窗口，伪造的帧推不动窗口。关联数据是 `myrm-e2ee/2 \0 帧类别 \0 方法 \0 解码后的路径`：拿到一帧的中间人既不能重放（计数器），也不能把它指向另一个接口或当成另一类消息（上下文）。查询串不在关联数据里。

加密只落在两个端点：`app/middleware/e2ee.py` 在路由之下打开请求（`X-E2EE-Pair-Token` 帧与 JSON 请求体信封），`sealed_response.py` 在 `send` 上封住响应（JSON 整体封一帧，`text/event-stream` 逐事件封一帧，事件名 `e2ee_frame`）。路由不必知道 E2EE，也就无从忘记。携带 `X-E2EE-Session` 的会话不放任何明文通过：非 JSON 也非事件流的响应换成一条已封的 500，不放行。未知会话（过期、被挤出、桌面重启）在到达任何处理器前得到明文 409 `e2ee_session_unknown`，页面重握手后原样重发。

版本握手：握手请求缺版本或版本不符得到 HTTP 426（`Upgrade: myrm-e2ee/2`，详情 `e2ee_upgrade_required`，`supported: [2]`），旧页面据此提示重新载入。会话只在内存里，TTL 1 小时（活跃请求续期），最多 256 个，满了挤掉最久未用的；桌面重启即终止全部会话。

两端靠 `shared/config/e2ee_noise_vectors.json`（官方 cacophony NK 向量 + 本实现生成的传输帧向量，含超过 2^32 与 2^53 − 1 的计数器、小写方法名、非 ASCII 路径）互证；浏览器一侧见 `myrm-agent-frontend/src/lib/e2ee/_ARCH.md`。

## 已知限制

- URL 的路径与查询串、状态码与响应头对路径上的中继可见；只有请求体与响应体是密文。查询串不被认证。
- 带重定向的 POST 会失败：浏览器把同一帧重发到新路径，路径与已用过的计数器都对不上。
- WebSocket 语音输入（`/ws/stt/*`）不在 E2EE 之内，其配对令牌仍在连接地址里；经自托管中继时它不被转发。
- 经自托管中继访问时中继同样只看得到密文，但它提供页面脚本：运营者若改动脚本就能让页面不做 E2EE，所以中继要由用户自己信任（见 `../relay/_ARCH.md`）。
- 握手洪泛可以挤掉别人的会话（握手接口有 30 次/分钟限流）。
- 空响应（204 等）没有可封的体，不被认证；流被路径上的一方截断，除了回合终止事件的看门狗之外无法察觉。
- 不带桌面公钥的页面（例如从主屏幕图标重新打开的 PWA，地址里没有 `#e2ee=` 片段）按明文运行。
- 配对令牌在页面首次载入的地址查询串里，载入后即从地址栏抹掉。

## 实测开销

`tests/benchmarks/bench_e2ee_push.py` 用真实的 `E2EEMiddleware` 与真实握手，比较同一个事件流有无 E2EE 的代价：同一个应用，区别只在请求是否带 `X-E2EE-Session`（`uv run python -m tests.benchmarks.bench_e2ee_push`，输出 JSON，只报告不设阈值）。每个封好的流都要用浏览器的密钥打开、与发出的事件逐条相等，事件里的标记在明文模式的线上处处可见、在 E2EE 模式的线上一处也没有，否则不出数字；冒烟测试 `tests/remote_access/test_e2ee_push_benchmark.py` 守这些，并核对线上大小。

macOS 26.5（arm64，12 核）、Python 3.13、cryptography 50.0.2；跑的时候负载均值约 50（这台机器同时在跑别的会话，时间是上界，CPU 时间不随负载变）。延迟是路由交出事件到它的字节离开应用的时间，事件按 10 毫秒一个发出、不相互排队；CPU 是整条管线（路由、流式响应、封帧）上一个事件的花费，由连发 1000 个事件量得：

| 事件大小 | 推送延迟中位数（明文 / E2EE） | 一个事件的 CPU（明文 / E2EE） | 线上大小（明文 / E2EE） |
|------|------|------|------|
| 128 B | 0.014 / 0.104 ms | 1.4 / 7.4 µs | 128 / 243 B（1.90 倍） |
| 4 KiB | 0.016 / 0.145 ms | 2.5 / 30.2 µs | 4096 / 5534 B（1.35 倍） |
| 32 KiB | 0.038 / 0.430 ms | 12.6 / 205.5 µs | 32768 / 43763 B（1.34 倍） |

封好的事件是 `event: e2ee_frame\ndata: {"v":2,"c":"<帧>"}\n\n`：40 字节信封加 base64url(8 字节计数器 + 密文 + 16 字节标签)，即 40 + ceil(4 × (n + 24) / 3) 字节，所以小事件按固定开销、大事件按 4/3 增长。作为对照，同一份基准在 libsodium 的 AEAD（PyNaCl 自带，负载约 70）下量到一个事件的额外 CPU 是 13.5 / 121.6 / 886.6 µs，延迟中位数多出 0.13 / 0.31 / 1.40 ms，这是 AEAD 用 OpenSSL 的依据之一。

没有量的：套接字、隧道或中继、浏览器自己的解密（这里的客户端是 Python）；手机上的真实推送延迟需要真机与真隧道，不在这份基准里。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `crypto.py` | 核心 | X25519 密钥对、URL 安全 base64、会话 ID；`E2EECryptoError` 是本子包对非法密钥或密文唯一抛出的错误 | ✅ |
| `noise.py` | 核心 | `Noise_NK_25519_ChaChaPoly_SHA256` 的两个角色（`-> e, es`、`<- e, ee`）、`split` 得到两个方向的 `TransportKeys`、`aead_seal` / `aead_open`（随机数 = 4 个零字节 + 小端 64 位计数器）；拒绝低阶公钥（共享密钥全零）；纯原语，无 I/O | ✅ |
| `frames.py` | 核心 | 传输帧：`FrameSender`（计数器耗尽即停）、`FrameReceiver` 与 `ReplayWindow`、`FrameContext` / `FrameKind`（`body` / `pair` / `json` / `event`）；纯状态，无 I/O | ✅ |
| `keystore.py` | 核心 | daemon 持久 X25519 密钥对（0600） | ✅ |
| `session.py` | 核心 | `E2EESession`（两个方向的帧、封装与打开、`{"v":2,"c":…}` 信封）、`E2EESessionStore`（由握手第一条消息建会话，会话 ID 放在第二条消息的加密载荷里；TTL、上限与续期）、中间件与路由共用的头、内容类型与版本常量 | ✅ |
| `sealed_response.py` | 核心 | `SealedResponse`：封住一次 E2EE 请求的响应；JSON 整体缓冲后封一帧，事件流逐事件封帧，空体放行，其余内容类型换成已封的错误；响应头里描述明文的几项去掉并加 `Cache-Control: no-store` | ✅ |
| `__init__.py` | 门面 | 对外 re-export 公共 API | ✅ |

## 模块依赖

- 依赖 `app.config.settings`：keystore 持久化路径
- 依赖 `PyNaCl`（libsodium 绑定）：X25519 与随机数
- 依赖 `cryptography`（OpenSSL）：ChaCha20-Poly1305，握手载荷与传输帧同用。不用 libsodium 的实现，是因为 PyNaCl 自带的那份在 arm64（桌面 daemon 常在 Apple Silicon 上）只有约 45 MB/s，OpenSSL 的约 1.3 GB/s（32 KiB 数据 30 倍，1 MiB 36 倍，同一进程里先后实测），同样的密钥、随机数、关联数据与明文得到逐字节相同的密文，官方与共享向量照旧通过
- 被 `app/middleware/e2ee.py` 消费（HTTP 层的打开与封装，留于 middleware 根）
- 被 `app/api/remote_access/router.py` 与 `app/api/agents/general_agent/active_sessions.py` 消费

## API 入口

- `POST /api/v1/remote-access/e2ee/handshake`：`e2ee_hello`（`version: 2`、`msg`）→ `e2ee_ready`（`msg`）；版本不符 426
