# myrm-mobile-android 模块架构

[INPUT]
- 同仓 `../myrm-mobile-core/`（共享 Rust 协议核与 UniFFI Kotlin 表面）
- 宿主下发的配对链接 `#e2ee=…&pair=…`（云端 / 自托管四通道 LAN、Tailscale、Public Tunnel、Self-Hosted Relay）
- 宿主已注册项目列表（仅 id 与名称）与 Android Keystore / SharedPreferences

[OUTPUT]
- Android 原生瘦客户端 APK（Application ID `com.myrmagent.mobile`，Jetpack Compose Material 3 五面）
- 宿主 JVM 测试与真机 arm64-v8a 的 `libmyrm_mobile_core.so` 构建路径（`scripts/build-mobile-core.sh`）
- 独立 GitHub Actions 门禁 `.github/workflows/mobile-android-ci.yml`（单测、真实 Python E2EE 互通、arm64-v8a `.so`、debug APK 与 `SHA256SUMS` artifact）

[POS]
双原生移动端的 Android 宿主工程。安全协议、E2EE 帧、配对与重试判定全部在 `myrm-mobile-core`（本目录不修改它）；本工程只负责 Android 传输（OkHttp）、Keystore 凭据、多宿主会话编排、批量审批与 Compose UI。构建产物（UniFFI 生成的 `.kt`、宿主/Android `.so`、APK）均由脚本与 CI 现生现编，不提交仓库。

父模块：[../_ARCH.md](../_ARCH.md)

## 架构概述

```
Compose UI (com.myrmagent.mobile.ui)
  ├─ MyrmViewModel：StateFlow 状态与动作（HostSessionManager）
  ├─ Hub / Chat / Approvals / Tasks & Cron / Settings 五面
  ▼
HostSessionManager / HostSession (session/)
  ├─ HostRoster：cloud + server 默认槽位、可新增自托管槽位、每宿主独立 profileId
  ├─ HandshakeCoordinator：协程单飞，消费 HandshakeTicket.isLeader()/attemptId()
  ├─ SecureApiClient：封请求/开响应、安全读 409 单次重握恢复、写操作绝不自动重放
  └─ ChatStreamController：SSE 增量消费、可见断线状态、审批事件进入队列
  ▼
CoreTransport (OkHttpTransport)：followRedirects=false / followSslRedirects=false / retryOnConnectionFailure=false
  ▼
myrm-mobile-core（UniFFI JNA Kotlin 绑定，JNI 共享库 libmyrm_mobile_core.so）
```

- 凭据：`data/EncryptedCredentialStore` 仅把 AES-256-GCM 密文写入 SharedPreferences，密钥由不可导出的 AndroidKeyStore key 保护；键由核心按 `myrm-mobile-core:<profile_id>:<field>` 命名空间化；JVM 单测使用 `InMemoryCredentialStore`。
- 多宿主切换：关闭旧 `MobileClient`、取消 SSE 任务、清空审批队列与聊天事件；每宿主独立 `MobileClient` 与凭据命名空间；撤销凭据删除该宿主两把凭据并重建未配对会话。
- 传输：OkHttp 强制禁用重定向与连接重试；请求 `followRedirects=false` 由核心逐项构造；写操作遇 409/超时/断流/5xx 不自动重发。
- 权限边界：仅保存宿主下发的项目 id/名称列表，不提供任意宿主机路径浏览；WebView 未集成，不暴露任何桌面 IPC 或桥命令。
- 明文 HTTP 仅用于核心默认接受的局域网 / Tailscale profile；Public Tunnel 与 Self-Hosted Relay 在核心侧强制 HTTPS。

## 文件清单

| 路径 | 职责 |
|------|------|
| `scripts/build-mobile-core.sh` | `host`：构建宿主 `libmyrm_mobile_core` 并生成 UniFFI Kotlin 绑定；`android`：用 `cargo-ndk` 编 arm64-v8a `.so`；`all`：两者 |
| `app/` | Android Gradle 应用模块（`com.myrmagent.mobile`） |
| `app/src/main/kotlin/com/myrmagent/mobile/core/` | 传输、OkHttp 适配、单飞握手协调器、安全 API 客户端、指纹 |
| `app/src/main/kotlin/com/myrmagent/mobile/data/` | 加密凭据存储、AndroidKeyStore cipher、宿主名册模型 |
| `app/src/main/kotlin/com/myrmagent/mobile/session/` | HostSession、宿主切换管理、SSE 控制器与解析、移动 API 端点 |
| `app/src/main/kotlin/com/myrmagent/mobile/approval/` | 审批参数初始文本、审批决策/批次 payload、风控徽标 |
| `app/src/main/kotlin/com/myrmagent/mobile/ui/` | Material 3 五面 UI、ViewModel、状态模型 |
| `app/src/test/kotlin/` | JVM 单测：真实 JNA/UniFFI + 真实 Python E2EE 服务端互通、共享向量、凭据与多宿主切换 |

## 构建与验证

- `bash scripts/build-mobile-core.sh host`：生成 `build/generated/uniffi/uniffi/myrm_mobile_core/myrm_mobile_core.kt` 与 `build/generated/jni/host/libmyrm_mobile_core.{so,dylib}`。
- `MYRM_MOBILE_PYTHON=<python> ./gradlew --no-daemon testDebugUnitTest`：JVM 单测通过 `uniffi.component.myrm_mobile_core.libraryOverride` 加载宿主库，并拉起 `myrm-mobile-core/tests/support/e2ee_interop_server.py`（真实 FastAPI `E2EEMiddleware`）验证握手、封 GET/POST、SSE、409 读写边界与批量审批。
- `bash scripts/build-mobile-core.sh android`：`cargo-ndk -t arm64-v8a` 产出 `app/src/main/jniLibs/arm64-v8a/libmyrm_mobile_core.so`（需 `aarch64-linux-android` target 与 Android NDK）。
- `./gradlew --no-daemon assembleDebug`：产出 `app/build/outputs/apk/debug/app-debug.apk`，CI 断言内含 `lib/arm64-v8a/libmyrm_mobile_core.so` 并写入 `SHA256SUMS`。

## 约束

- 单文件 ≤400 行，目录级 `_ARCH.md` 完整；严禁提交 `.so`、`.apk`、`.a`、生成的 UniFFI `.kt`、`build/`、`.gradle/` 等产物。
- 禁止改动 `../myrm-mobile-core/`、`../myrm-agent-server/`、`../myrm-agent-frontend/`、`../myrm-agent-desktop/` 与外层子模块指针；只新增本目录、独立工作流，并在根 `_ARCH.md` 与 `.github/workflows/_ARCH.md` 补索引。
- 不使用任何历史品牌域名；测试主机仅用 `.example` / `.local` / 回环地址。

## 依赖

- `myrm-mobile-core`（UniFFI 0.29.5 Kotlin 绑定与 JNA）：E2EE 协议、配对、审批 DTO、重试策略
- `net.java.dev.jna:jna:5.14.0`（Android `@aar`，JVM 测试另引 desktop jar 提供本机 `libjnidispatch`）
- `com.squareup.okhttp3:okhttp:4.12.0`：平台 HTTPS/HTTP 传输（禁重定向与连接重试）
- `kotlinx-coroutines`：单飞握手与 SSE/UI 并发
- `kotlinx-serialization-json`：SSE 事件解析、宿主名册与审批 payload
- Jetpack Compose Material 3（BOM `2024.12.01`）+ Activity Compose + Lifecycle
- Android Gradle Plugin 8.7.3 / Gradle 8.9 / Kotlin 2.0.21 / JDK 17
