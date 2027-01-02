# myrm-mobile-ios 模块架构

[INPUT]
- 共享 Rust 协议核 `../myrm-mobile-core/` 与 UniFFI 生成的 Swift 绑定
- 宿主 Keychain/内存凭据后端、配对链接、`HTTPTransport` 平台网络能力

[OUTPUT]
- SwiftPM 包 `MyrmMobileKit`（Keychain 凭据、单飞握手、封密 HTTP/SSE、审批、通知策略）
- SwiftUI 五面 App `MyrmMobile`（Hub、对话/SSE、审批、任务/计划/Cron、设置）
- 通知服务扩展 `MyrmNotificationService`、构建脚本与独立 CI 门禁

[POS]
iOS 原生瘦客户端（含 Phase 2A 可用性增强：相机扫码/URL 确认配对、聊天历史分页与工具进度、浏览器接管快照、只读 Web 预览、About 与控制面声明）。加密、配对解析、重试策略与审批编辑由共享 Rust 核统一实现；Swift 仅负责平台 I/O、Keychain、单飞协调、界面与通知处理。Bundle ID `com.myrmagent.mobile`，扩展 `com.myrmagent.mobile.notification-service`。

父模块：[../_ARCH.md](../_ARCH.md)

## 目录清单

| 路径 | 职责 |
|------|------|
| `scripts/` | `build-core.sh` 构建 host/模拟器 Rust 静态库与 UniFFI 绑定；`check_docs.py` 分形文档与 400 行上限门禁 |
| `MyrmMobileKit/` | SwiftPM 库与 XCTest；链接 `build/current` 下的 Rust 静态库，不提交编译产物 |
| `MyrmMobileApp/` | XcodeGen 工程配置、SwiftUI App 源码与 Info.plist |
| `MyrmNotificationService/` | UNNotificationServiceExtension 与 Info.plist |
| `project.yml` | XcodeGen 工程定义 |
| `.gitignore` | 忽略 `build/`、`.build/`、生成绑定、XcodeGen 工程与 DerivedData |

## 约束

- 仅修改 `myrm-mobile-ios/**`、独立 CI 与仓根/工作流 `_ARCH.md` 索引行；不触碰其他模块或子模块指针。
- 单文件 ≤400 行；每个目录保留 `_ARCH.md` 与 `[POS]` 头注释；`scripts/check_docs.py` 在 CI 门禁。
- 生成的 UniFFI `.swift`/`.h` 与静态库由 `scripts/build-core.sh` 现生现编并被 `.gitignore` 忽略，禁止提交。
- 历史品牌域名零出现；测试主机只用 `.example` / `.local`；不记录/持久化配对链接、配对令牌或桌面公钥明文。
