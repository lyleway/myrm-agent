# MyrmMobileKit 源码架构

[INPUT]
- UniFFI 生成的 `MobileClient`/`HandshakeTicket`/`PreparedRequest`/`EventStreamDecoder` API 与 DTO
- 宿主平台 Foundation/URLSession/Security/CryptoKit

[OUTPUT]
- 可供 App 与 NSE 使用的 Swift 库模块

[POS]
按协议职责分目录的 Swift 源码根；Core 管理宿主生命周期，E2EE 封装封密请求，Approvals/Notifications 提供界面决策模型。

父模块：[../../_ARCH.md](../../_ARCH.md)

## 子模块

| 目录 | 职责 |
|------|------|
| `Core/` | 宿主身份/指纹、持久化记录、单飞握手协调器、每宿主会话与多宿主注册表 |
| `Credentials/` | `CredentialStore` 抽象、内存/命名空间实现与 Keychain 适配器 |
| `Transport/` | `HTTPTransport` 契约与 `URLSessionTransport`（禁重定向/禁 cookie/流式字节） |
| `E2EE/` | `SealedHTTPClient`、`SealedResponse`、`JSONValue` 与 409/写重放策略 |
| `Approvals/` | 完整批量审批 DTO 视图、风险标记、Rust 编辑后批准与决策协调 |
| `Notifications/` | 通知载荷大小红线、脱敏与锁屏 reviewRequired 策略 |
| `Chat/` | 聊天详情/历史分页/浏览器接管快照 DTO、工具与状态事件紧凑进度、只读 HTML 预览文档（CSP/转义/清理） |
| `Generated/` | `myrm_mobile_core.swift` 生成目录（gitignored，仅 `.gitkeep` 与 `_ARCH.md` 入库） |
| `myrm_mobile_coreFFI/`（同级） | `myrm_mobile_coreFFI.h` 生成目录（gitignored） |

## 约束

- 业务层不得自写加密、重试判定或审批编辑逻辑，必须委托 Rust 核。
- 禁止记录或持久化配对链接、令牌、桌面公钥明文与工具参数原文到日志/通知。
