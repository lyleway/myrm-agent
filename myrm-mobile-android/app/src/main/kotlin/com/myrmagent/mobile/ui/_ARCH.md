# ui 模块架构

[INPUT]
- `HostSessionManager` / `HostSession` / `ChatStreamController` 的 `StateFlow` 状态与用户交互事件
- `ApprovalGate` / `ApprovalPlanner` 与 Android 生命周期状态

[OUTPUT]
- 品牌双主题「对话即主屏 + 左滑抽屉 + 就地审批 + 二级诊断」完整 Compose UI
- `HtmlPreviewDocument` 与 `ReadOnlyWebViewPreview` 零特权沙箱预览

[POS]
Android UI 状态与基础视图层；子目录按职责划分为 `theme/`、`i18n/`、`markdown/`、`shell/`、`chat/`、`settings/`。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 / 子目录 | 职责 |
|---------------|------|
| `UiModels.kt` | Hub、定时计划、审批、接管快照、`ApprovalReceipt`、`UiNotice` 与 `ComposerSubmissionGuard` 纯函数 |
| `MyrmViewModel.kt` | 宿主名册、主题/语言持久化、配对与断开、令牌刷新与会话监听 |
| `MyrmViewModelChat.kt` | `submitComposer()` 原子互斥发送与基于显式 `onFailed` 的草稿恢复、开聊/新对话/停止与选项拉取 |
| `MyrmViewModelApprovals.kt` | 工具批次/外部审批提交、防重与 `WORKBENCH R12` 收据态更新 |
| `MyrmViewModelTakeover.kt` | 实时接管快照按需拉取与 404 静默降级 |
| `MyrmViewModelTasks.kt` | 定时计划按需拉取；`CronAccessException` 转温和受限状态 |
| `HtmlPreviewDocument.kt` | 纯 Kotlin HTML 预览构建、严格 CSP 与主动内容净化（原包原名供单测直连） |
| `ReadOnlyWebViewPreview.kt` | 零特权只读 `WebView` 沙箱与外部链接跳转保护 |
| `TakeoverPreviewCard.kt` | 接管快照卡片（含 2MB Base64 解码上限） |
| `PairingQrScanner.kt` | CameraX + ZXing 单次二维码扫描器 |
| `LifecycleResumed.kt` | 观察 `Lifecycle.State.RESUMED` 供就地审批门控使用 |
| `theme/` | 品牌双主题令牌与轻矢量图标 · [theme/_ARCH.md](theme/_ARCH.md) |
| `i18n/` | 中英双语词表与切换注入 · [i18n/_ARCH.md](i18n/_ARCH.md) |
| `markdown/` | `commonmark` 流式安全解析与渲染 · [markdown/_ARCH.md](markdown/_ARCH.md) |
| `shell/` | 欢迎页、原生抽屉与顶层壳 · [shell/_ARCH.md](shell/_ARCH.md) |
| `chat/` | 对话画布、输入栏、就地审批与工具进度胶囊 · [chat/_ARCH.md](chat/_ARCH.md) |
| `settings/` | 设置、二级连接诊断与定时计划 · [settings/_ARCH.md](settings/_ARCH.md) |
