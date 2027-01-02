# myrm-mobile-core 模块架构

[INPUT]
- `shared/config/e2ee_noise_vectors.json`、`relay_wire_vectors.json`、`approval_edit_vectors.json`、`app_manifest_vectors.json`（跨运行时权威向量）
- `myrm-agent-server/app/remote_access/e2ee/`、`app/remote_access/{pairing,pairing_links,mobile_gate}.py`、`myrm-agent-relay/src/myrm_agent_relay/`、`myrm-agent-frontend/src/lib/{e2ee,mobileRemote.ts}`（协议与行为基线）
- 宿主注入的 `CredentialStore`（iOS Keychain / Android Keystore）与宿主下发的 `HostProfile`

[OUTPUT]
- Rust crate `myrm_mobile_core`（`rlib` / `cdylib` / `staticlib`）
- UniFFI 导出 API：`MobileClient`、`HandshakeAttempt`、`PreparedRequest`、`EventStreamDecoder`、`CredentialStore`、`parse_pairing_link`、`retry_decision` 及会话/审批/清单 DTO
- 独立 CI 门禁 `.github/workflows/mobile-core-ci.yml`

[POS]
双原生移动端（iOS Swift + Android Kotlin）共享的协议核。所有跨平台加密、配对链接解析、四通道接入、SSE 解封、会话恢复与读写重试策略都在这里以纯 Rust 实现；原生宿主只负责平台网络 I/O、Keychain/Keystore 实现和界面渲染。

父模块：[../_ARCH.md](../_ARCH.md)

## 架构概述

```
宿主（Swift / Kotlin）
  ├─ CredentialStore（Keychain / Keystore，注入）
  ├─ HttpTransport（URLSession / OkHttp，不自动跟随重定向）
  └─ MobileClient
       ├─ pairing/   配对链接、宿主档案、relay landing 与每宿主 cookie 隔离
       ├─ crypto/    Noise NK 握手、LE64 计数器帧、65536 位重放窗口、envelope
       ├─ protocol/  封请求（体/pair 帧、AAD、解码路径）、开响应（JSON/SSE/明文边界）、握手
       ├─ client/    会话状态机、安全读单次 e2ee_session_unknown 恢复、读写重试策略、批量审批 DTO
       ├─ approval/  审批卡「编辑后批准」移动端半边
       ├─ relay/     myrm-relay.v1 线格式编解码（共享向量守门）
       └─ app_manifest.rs  共享 app manifest 纯变换
```

- E2EE 协议严格对齐 `myrm-agent-server/app/remote_access/e2ee/`：prologue `myrm-remote-e2ee/2`、`Noise_NK_25519_ChaChaPoly_SHA256`、`LE64(counter) ‖ ChaCha20-Poly1305`、nonce 为 4 个零字节加 LE64 计数器、计数器上限 `< 2^53`、关联数据 `myrm-e2ee/2\0<kind>\0<METHOD>\0<decoded_path>`（不含 query）、帧类型 `body/pair/json/event`、外层 SSE `event: e2ee_frame` 与 `{"v":2,"c":…}` 信封。
- 加密请求由宿主发送：`PreparedRequest::request()` 给出 URL、headers、可选密文 body，`follow_redirects` 恒为 `false`；POST/PUT/PATCH/DELETE 遇到 301/302/303/307/308 由核直接返回 `RedirectForbidden`，不会重放密文帧；304 按无体明文归类。
- 手写 `HttpRequestSpec` 的 `Cookie`、`Host`、`Content-Length`、`Connection`、`X-E2EE-*` 头被拒绝；relay 路由 cookie 只由 `RoutingCookieJar` 按宿主 origin 主机名隔离注入，跨宿主不共享；自托管中继 profile 用其设备 id 预先播种本宿主 cookie，重启后无需重新经过 landing；封密请求目标先经 URL 点段归一化与 percent 解码，再拒绝 `/d`/`/d/...`（含大小写变体）前缀。
- 会话恢复只认精确的明文 `409` + `{"code":"e2ee_session_unknown"}`，且该明文 409 未经 Noise 认证：仅幂等读（GET/HEAD/OPTIONS）允许在重握手后由 `prepare_retry` 一次性重发；写操作（审批、发消息、切 Cron 等）永不自动重放，必须重握手后由宿主核对服务端状态再显式发起新请求。普通 409、超时、断流、5xx 同样仅读可重试，`retry_decision` 给出纯函数判定。
- 凭据仅通过宿主 `CredentialStore` 读写（键 `myrm-mobile-core:<profile_id>:<field>`），核心代码不写文件系统；会话只存在内存，`ServerPublicKey` 钉住握手对端，握手回复中的会话 ID 在 Noise 加密载荷内。`Handshake`、`TransportKeys` 与帧状态密钥在 Drop 时清零，`Handshake`/`TransportKeys` 的 Debug 输出脱敏为 `[REDACTED]`，握手读写出错后毒化状态拒绝复用。
- 跨 FFI 单飞握手：`begin_handshake` 返回 `HandshakeTicket`（`attempt_id`、`is_leader`、`attempt`），并发调用只产生一个 leader，其余调用共享同一 `attempt_id` 与 attempt。
- SSE 解析器对单行/单事件缓冲设 16 MiB 上限（对齐 relay 上限），超限返回 `StreamTooLarge` 并毒化流；`approval_dto` 完整解析批量 `actionRequests` 与 1:1 `reviewConfigs`，输出全部条目及 `batch_size` 与每项风控标记；`approval` 实现审批卡半边（`shown + edits -> payload/invalid`），与 `approval_edit_vectors.json` 全量 21 条对齐；桌面 harness 的还原半边仍在 harness。`app_manifest` 与 `app_manifest_vectors.json` 全量 10 条对齐。

## 文件清单

| 路径 | 职责 | I/O/P |
|------|------|-------|
| `src/lib.rs` | 模块门面、UniFFI scaffolding 与公开导出 | — |
| `src/error.rs` | 跨 FFI 错误 `CoreError`（不携带明文/令牌/会话 ID） | — |
| `src/crypto/` | Noise NK、帧状态、重放窗口、base64url、`E2EESession` | ✅ |
| `src/protocol/` | 常量、HTTP 记录、URL/解码路径、封请求、开响应、SSE、握手 | ✅ |
| `src/pairing/` | 配对链接、宿主档案、凭据接口、relay landing 与 cookie jar | ✅ |
| `src/client/` | `ClientCore`、UniFFI 对象、DTO 解析、重试策略 | ✅ |
| `src/approval/` | 审批卡编辑结果与共享向量契约 | ✅ |
| `src/relay/` | `myrm-relay.v1` 帧/控制载荷编解码 | ✅ |
| `src/app_manifest.rs` | app manifest 名称清洗与 JSON 输出 | ✅ |
| `src/bin/uniffi_bindgen.rs` | `uniffi-cli` feature 下的绑定生成入口 | ✅ |
| `tests/` | 共享向量、协议/状态机单测与真实 Python 后端互通测试 | ✅ |

## 导出 API 表面

- `parse_pairing_link(link) -> PairingLinkInfo`、`parse_pair_token_claims(token)`、`build_approval_edit_payload(shown_json, edits_json)`、`build_app_manifest_json(artifact_id, raw_name)`、`retry_decision(method, failure)`、`parse_turn_state_response`、`parse_mobile_sessions_response`、`parse_tool_approval_event`（返回 `ToolApprovalBatchDto`，含全部 `ToolApprovalItemDto` 与 `batch_size`）。
- `MobileClient(profile, credentials)`：`adopt_pairing_link`、`store_pair_token`、`pair_token_claims`、`session_state`、`begin_handshake`（返回 `HandshakeTicket { attempt, attempt_id, is_leader }`）、`prepare_request`、`open_response`、`prepare_retry`、`open_event_stream`、`validate_relay_landing`、`registered_projects`、`profile`。
- `HandshakeAttempt::attempt_id/request/complete`（单飞，单次消费）、`HandshakeTicket::attempt/attempt_id/is_leader`、`PreparedRequest::request/method/path/is_safe_read/is_session_recovery_attempt`、`EventStreamDecoder::push_chunk/finish`。

## 约束

- 单文件 ≤400 行（含测试与 Python 脚本），目录级 `_ARCH.md` 与 `[INPUT]/[OUTPUT]/[POS]` 分形文档完整。
- 禁止改动 `myrm-agent-server/`、`myrm-agent-frontend/`、`myrm-agent-desktop/` 与外层子模块指针；所有改动收敛在 `myrm-mobile-core/` 与独立 CI 工作流。
- 本地测试需要 Python 3.13 + `fastapi`、`uvicorn`、`pydantic-settings`、`cryptography`、`PyNaCl`；`MYRM_MOBILE_PYTHON` 指向解释器，或使用 `myrm-agent-server/.venv/bin/python`。互通测试拉起 `tests/support/e2ee_interop_server.py`，内部使用真实 `E2EEMiddleware`、`E2EESessionStore` 与服务端 e2ee 原语。
- 绑定生成：`cargo build --features uniffi-cli` 后执行 `target/debug/uniffi-bindgen generate --library <cdylib> --language swift|kotlin --no-format`，产出 Swift（`.swift`、`.h`、`.modulemap`）与 Kotlin（`.kt`）。

## 依赖

- `x25519-dalek`：X25519 与低阶公钥拒绝（全零共享密钥）
- `chacha20poly1305`：ChaCha20-Poly1305 AEAD
- `sha2` / `hmac`：Noise hash 与 HKDF-HMAC-SHA256
- `base64`：无填充 URL-safe base64
- `url`：origin 归一化、相对目标解析与 percent 解码基线
- `serde` / `serde_json`（`preserve_order`）：信封、DTO、共享向量
- `unicode-general-category`：app manifest 的 Cc/Cf 字符清洗
- `uniffi`：Swift/Kotlin 绑定与回调接口
