# MyrmMobileApp 源码架构

[POS]
iOS App 主目标目录；状态层位于根目录 `AppModel*.swift`，视图层按 `Theme/`、`Localization/`、`Markdown/`、`Shell/`、`Chat/`、`Settings/` 高内聚拆分。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 / 子目录 | 职责 |
|---------------|------|
| `MyrmMobileApp.swift` | `@main` 入口，注入双主题色板、注册通知分类并启动 `RootShellView` |
| `AppModel.swift` 及 6 个扩展 | 宿主名册、主题/语言持久化、`submitComposer()` 原子互斥、移除冷启动 Cron 401、双通道审批与 `WORKBENCH R12` 收据态 |
| `MobileAPIModels.swift` | `SpawnOptions`、`TaskRecord` 与 `CronJobRecord` 解码模型 |
| `PairingConfirmationView.swift` | 入站配对链接确认页（仅内存预览，无原始链接展示） |
| `QRScannerView.swift` | AVFoundation 二维码扫码与拒权/无相机回退 |
| `ReadOnlyWebPreview.swift` | 零特权只读 `WKWebView` 沙箱（禁 JS、非持久化、外部链接交系统浏览器） |
| `TakeoverSnapshotSheet.swift` | 按需浏览实时快照预览（404 静默空态） |
| `ExternalApprovalCard.swift` | 外部任务权限就地审批卡 |
| `Theme/` | 品牌双主题设计令牌 · [Theme/_ARCH.md](Theme/_ARCH.md) |
| `Localization/` | 中英双语词表 · [Localization/_ARCH.md](Localization/_ARCH.md) |
| `Markdown/` | 原生流式 Markdown 视图 · [Markdown/_ARCH.md](Markdown/_ARCH.md) |
| `Shell/` | 欢迎页、抽屉与顶层壳 · [Shell/_ARCH.md](Shell/_ARCH.md) |
| `Chat/` | 主对话画布、输入栏与就地审批 · [Chat/_ARCH.md](Chat/_ARCH.md) |
| `Settings/` | 设置、二级诊断与定时计划 · [Settings/_ARCH.md](Settings/_ARCH.md) |
