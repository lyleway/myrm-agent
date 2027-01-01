# MyrmMobileKit 模块架构

[INPUT]
- 共享 Rust 协议核 `../../myrm-mobile-core/` 经 UniFFI 导出的对象与 DTO
- `../build/current/libmyrm_mobile_core.a` 静态库（由 `scripts/build-core.sh` 生成）
- Apple `Security` / `CryptoKit` / `URLSession` 平台能力

[OUTPUT]
- SwiftPM 库产品 `MyrmMobileKit`（iOS 17 / macOS 14）
- 生成的 `Sources/MyrmMobileKit/Generated/myrm_mobile_core.swift` 与 `Sources/myrm_mobile_coreFFI/myrm_mobile_coreFFI.h`（gitignored）

[POS]
iOS 宿主协议与平台适配层。Rust 核决定 E2EE、重试与审批语义；Swift 层提供 Keychain、URLSession、单飞协调、多宿主生命周期、UI 模型与通知策略。

父模块：[../_ARCH.md](../_ARCH.md)

## 目录清单

| 路径 | 职责 |
|------|------|
| `Sources/MyrmMobileKit/` | 库源码，按 Core / Credentials / Transport / E2EE / Approvals / Notifications 分目录 |
| `Sources/myrm_mobile_coreFFI/` | 生成 C 头文件占位目录，SwiftPM C target `myrm_mobile_coreFFI` |
| `Tests/MyrmMobileKitTests/` | XCTest 与真实 Python E2EE 服务互通测试，Support 提供测试替身与进程工具 |

## 约束

- `Package.swift` 以 `swift-tools-version: 6.0` 声明、Swift 5 语言模式；通过 `../build/current` 链接 Rust 静态库，避免依赖 manifest 环境变量。
- 生成文件不提交；每次构建/CI 由 `scripts/build-core.sh` 生成。
- 单文件 ≤400 行、每个目录 `_ARCH.md` 与 `[POS]` 头注释。
