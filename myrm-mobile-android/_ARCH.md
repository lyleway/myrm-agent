# myrm-mobile-android 模块架构

[INPUT]
- 同仓 `../myrm-mobile-core/`（共享 Rust 协议核与 UniFFI Kotlin 表面）
- 宿主下发的配对链接 `#e2ee=…&pair=…`（云端 / 自托管四通道 LAN、Tailscale、Public Tunnel、Self-Hosted Relay）
- 宿主已注册项目列表（仅 id 与名称）、`spawn-options`、chat 历史/消息分页、chat 级外部 Agent 审批、中继 landing 与 takeover 浏览器快照

[OUTPUT]
- Android 原生瘦客户端 APK（Application ID `com.myrmagent.mobile`，Jetpack Compose Material 3 五面）
- 原生扫码配对与 Intent 配对链接入口、中继 302 + `myrm_device` Cookie 落地校验
- 历史/流式气泡（角色气泡、增量合并、工具进度、待审批直达横幅）、takeover 快照与零特权只读 WebView 预览、About/远程控制面声明
- 宿主 JVM 测试与真机 arm64-v8a 的 `libmyrm_mobile_core.so` 构建路径（`scripts/build-mobile-core.sh`）
- 独立 GitHub Actions 门禁 `.github/workflows/mobile-android-ci.yml`（单测、真实 Python E2EE 互通、arm64-v8a `.so`、debug APK 与 `SHA256SUMS` artifact）

[POS]
双原生移动端的 Android 宿主工程。安全协议、E2EE 帧、配对与重试判定全部在 `myrm-mobile-core`（本目录不修改它）；本工程只负责 Android 传输（OkHttp）、Keystore 凭据、双槽令牌、多宿主会话编排、批量/外部审批、聊天历史/流式气泡、原生扫码/Intent 配对、takeover 只读快照与受限 WebView、Compose UI。构建产物（UniFFI 生成的 `.kt`、宿主/Android `.so`、APK）均由脚本与 CI 现生现编，不提交仓库。

父模块：[../_ARCH.md](../_ARCH.md)

## 架构概述

```
Compose UI (com.myrmagent.mobile.ui)
  ├─ MyrmViewModel + 域扩展：StateFlow 状态与动作（HostSessionManager）
  ├─ Hub（spawn-options/spawn/可点击会话卡）/ Chat（历史气泡/工具进度/审批横幅/takeover 快照与受限只读 WebView）/ Approvals / Tasks & Cron / Settings（扫码/Intent 配对/About）五面
  ▼
HostSessionManager / HostSession (session/)
  ├─ HostRoster：默认自托管 server 槽位、可新增自托管槽位、每宿主独立 profileId
  ├─ HostTokenVault / HostTokenController：每宿主分离持久化 hub-list 令牌与按 chatId 缓存的控制令牌
  ├─ HandshakeCoordinator：协程单飞，消费 HandshakeTicket.isLeader()/attemptId()
  ├─ SecureApiClient：封请求/开响应、token 角色门控、安全读 retryDecision 单次瞬态重试与 409 单次重握、写操作绝不自动重放
  ├─ ChatStreamController/ChatHistoryController/ChatStreamActions：进入 chat 先取 detail 与历史消息分页、catchup_snapshot 只更新 streaming 气泡、message_end/cancelled 收尾、steer/cancel/审批续跑
  ├─ ChatEndpoints/TakeoverEndpoints：chat detail/messages 分页、chat 级 takeover snapshot（404 优雅降级）
  └─ MobileEndpoints：Hub、spawn、turn-state、cancel/steer、chat 级外部审批、Cron 规范路径与字段
  ▼
CoreTransport (OkHttpTransport)：REST/SSE 双 client、followRedirects=false / followSslRedirects=false / retryOnConnectionFailure=false、响应体/错误体上限
  ▼
myrm-mobile-core（UniFFI JNA Kotlin 绑定，JNI 共享库 libmyrm_mobile_core.so）
```

- 凭据：`EncryptedCredentialStore` 仅把 AES-256-GCM 密文写入 SharedPreferences，密钥由不可导出的 AndroidKeyStore key 保护（`secretKey()` 同步建钥）；核心键 `myrm-mobile-core:<profile_id>:*` 与 UI 令牌槽 `myrm-mobile-ui:<host_id>:hub_list_token` / `chat_tokens` 均加密存储；JVM 单测使用 `InMemoryCredentialStore`。
- 双槽令牌：Hub 请求经 `TokenScope.HUB` 恢复 `mobile_hub_list` 令牌；Chat/审批/cancel/steer 经 `TokenScope.CHAT` 从 Hub 令牌调用 `/pairing-token` 升权并按 chatId 缓存控制令牌；`/pairing-token/refresh` 按 claims 更新对应槽位，绝不覆盖 Hub 槽。
- 多宿主切换：关闭旧 `MobileClient` 与 OkHttp 连接池、取消 SSE、清空审批/外部审批/聊天状态；每宿主独立凭据命名空间与令牌槽；撤销删除核心凭据与令牌槽后重建未配对会话。
- 传输与重试：OkHttp 强制禁用重定向与连接重试；REST/SSE 分离 client，SSE `readTimeout=0`；响应体 32 MiB、错误体 1 MiB 上限；`SecureApiClient` 调用 Rust 核 `retryDecision`：安全读 timeout/disconnect/5xx 各重试一次，写操作绝不重放；409 `e2ee_session_unknown` 仅安全读经 `prepareRetry` 重放一次。
- 权限边界：仅保存宿主下发的项目 id/名称列表，不提供任意宿主机路径浏览；长消息只读 WebView 仅加载经 `HtmlPreviewDocument` 生成/净化并带 CSP 的自包含 HTML（禁 `allowFileAccess`/`allowContentAccess`/JavaScript，不挂任何 JS 桥，外链取消导航并交系统浏览器 `ACTION_VIEW`，SSL 错误直接取消）；审批按钮仅在 Lifecycle `RESUMED` 且无在途提交时可用。
- 配对边界：`HostSessionManager.pairHost` 对 `SELF_HOSTED_RELAY` 先以临时凭据/临时 transport 执行非重定向 GET 并经核心 `validateRelayLanding` 校验 302 + `myrm_device` Cookie（Path=/, HttpOnly, SameSite=Lax, HTTPS 需 Secure），失败不写宿主名册/令牌槽/凭据并关闭临时 transport；扫码/Intent 链接仅预填并解析配对链接，不持久化原始链接；无相机或拒绝 CAMERA 权限时回退手动粘贴。
- Chat 边界：进入聊天自动读取 `GET /api/v1/chats/{id}`（`actionMode`/`agent_id` 供 agent-stream）与 `GET /api/v1/chats/{id}/messages?limit=50`，`before=next_cursor` 加载更早历史；`catchup_snapshot` 只追加或更新 `streaming=true` 助手气泡，绝不覆盖已完成历史；`message_end`/`cancelled`/`agent_cancelled` 结束流式状态。
- 关于信息：Settings 展示 `BuildConfig.VERSION_NAME/VERSION_CODE`、发布通道与“手机仅作远程控制面，模型运行在你的电脑或云主机”声明（无 emoji）。
- 指纹：桌面静态公钥按 Web/iOS 同口径显示为 SHA-512 前 8 字节、4 组 4 位小写 hex。
- 明文 HTTP 仅用于核心默认接受的局域网 / Tailscale profile；Public Tunnel 与 Self-Hosted Relay 在核心侧强制 HTTPS。

## 文件清单

| 路径 | 职责 |
|------|------|
| `scripts/build-mobile-core.sh` | `host`：构建宿主 `libmyrm_mobile_core` 并生成 UniFFI Kotlin 绑定；`android`：用 `cargo-ndk` 编 arm64-v8a `.so`；`all`：两者 |
| `scripts/e2ee_android_interop_server.py` 等 | Android 测试用回环 Python 服务端：真实 E2EE 中间件、严格令牌用途、spawn/Cron/外部审批/attach 错误状态、chat 历史分页、takeover 快照与中继 landing 302/200 夹具 |
| `app/` | Android Gradle 应用模块（`com.myrmagent.mobile`） |
| `app/src/main/kotlin/com/myrmagent/mobile/core/` | 传输、OkHttp 适配、单飞握手协调器、安全 API 客户端、token 角色、响应上限、SHA-512 指纹 |
| `app/src/main/kotlin/com/myrmagent/mobile/data/` | 加密凭据存储、AndroidKeyStore cipher、宿主名册、双槽令牌保管库 |
| `app/src/main/kotlin/com/myrmagent/mobile/session/` | HostSession、宿主切换管理、令牌控制器、历史/SSE 控制器与动作、聊天/接管端点与解析、中继 landing 校验 |
| `app/src/main/kotlin/com/myrmagent/mobile/approval/` | 审批参数初始文本、审批决策/批次 payload、风控徽标、前台/提交门控 |
| `app/src/main/kotlin/com/myrmagent/mobile/ui/` | Material 3 五面 UI、ViewModel 及域动作扩展、角色气泡/工具进度/审批横幅、takeover 快照与受限只读 WebView、扫码与 About |
| `app/src/test/kotlin/` | JVM 单测：真实 JNA/UniFFI + 真实 Python E2EE 服务端互通、共享向量、双槽令牌、spawn/外部审批/Cron、历史分页/catchup/takeover 快照、中继 landing、重试与边界、多宿主切换 |

## 构建与验证

- `bash scripts/build-mobile-core.sh host`：生成 `build/generated/uniffi/uniffi/myrm_mobile_core/myrm_mobile_core.kt` 与 `build/generated/jni/host/libmyrm_mobile_core.{so,dylib}`。
- `MYRM_MOBILE_PYTHON=<python> ./gradlew --no-daemon testDebugUnitTest`：JVM 单测通过 `uniffi.component.myrm_mobile_core.libraryOverride` 加载宿主库，并拉起 `myrm-mobile-android/scripts/e2ee_android_interop_server.py`（真实 FastAPI `E2EEMiddleware`）验证握手、封 GET/POST、SSE、重试/409 读写边界、双槽令牌与严格用途、spawn、外部审批、Cron 规范路径、批量审批、历史分页/catchup/takeover 快照与中继 landing 302/200。
- `bash scripts/build-mobile-core.sh android`：`cargo-ndk -t arm64-v8a` 产出 `app/src/main/jniLibs/arm64-v8a/libmyrm_mobile_core.so`（需 `aarch64-linux-android` target 与 Android NDK）。
- `./gradlew --no-daemon assembleDebug`：产出 `app/build/outputs/apk/debug/app-debug.apk`，CI 断言内含 `lib/arm64-v8a/libmyrm_mobile_core.so` 并写入 `SHA256SUMS`。

## 约束

- 单文件 ≤400 行，目录级 `_ARCH.md` 完整；严禁提交 `.so`、`.apk`、`.a`、生成的 UniFFI `.kt`、`build/`、`.gradle/` 等产物。
- 禁止改动 `../myrm-mobile-core/`、`../myrm-agent-server/`、`../myrm-agent-frontend/`、`../myrm-agent-desktop/` 与外层子模块指针；只新增本目录、独立工作流，并在根 `_ARCH.md` 与 `.github/workflows/_ARCH.md` 补索引。
- 不使用任何历史品牌域名；测试主机仅用 `.example` / `.local` / 回环地址。

## 依赖

- `myrm-mobile-core`（UniFFI 0.29.5 Kotlin 绑定与 JNA）：E2EE 协议、配对、审批 DTO、重试策略
- `net.java.dev.jna:jna:5.14.0`（Android `@aar`，JVM 测试另引 desktop jar 提供本机 `libjnidispatch`）
- `com.squareup.okhttp3:okhttp:4.12.0`：平台 HTTPS/HTTP 传输（禁重定向与连接重试，REST/SSE 分离）
- `kotlinx-coroutines`：单飞握手与 SSE/UI 并发
- `kotlinx-serialization-json`：SSE 事件解析、宿主名册、令牌槽与审批/端点 payload
- Jetpack Compose Material 3（BOM `2024.12.01`）+ Activity Compose + Lifecycle
- `androidx.camera`（core/camera2/lifecycle/view `1.4.1`）+ `com.google.zxing:core:3.5.3`：原生相机扫码配对
- Android Gradle Plugin 8.7.3 / Gradle 8.9 / Kotlin 2.0.21 / JDK 17
