# ui 包架构

[INPUT]
- `MyrmViewModel` 通过 `HostSessionManager` 获取的宿主/会话状态与动作
- `androidx.lifecycle` `StateFlow` 状态流与 Lifecycle 状态

[OUTPUT]
- Material 3 五面：Hub（会话/槽位/帷幕/多宿主胶囊/新建任务/可点击会话卡）、Chat（历史分页/用户与助手气泡/增量流式/工具进度/待审批直达横幅/takeover 快照与受限只读 WebView/发送/steer/远端停止）、Approvals（完整批次编辑批准、外部 Agent 审批、前台门控）、Tasks & Cron（调度概览与触发）、Settings（宿主名册/扫码+Intent 配对链接/链接解析/SHA-512 指纹/刷新令牌/撤销凭据/About 与控制面声明）
- `MyrmApp` 底栏导航与 `MyrmTheme` 深色 Material 3 主题

[POS]
展示与交互层。`MyrmViewModel` 创建 `EncryptedCredentialStore` + `HostRoster` + `HostSessionManager`，收集活动会话的 `chatState`/`approvals` flow 与 takeover 快照状态；切换宿主/配对/撤销时清理 UI 状态；不会展示或持久化明文 pair token，只在 Settings/Hub 显示脱敏 URL、origin/channel 与 SHA-512 公钥指纹（SHA-512 前 8 字节 4 组 4 位小写 hex）。`selectedChatId`/`chatInput`/配对输入/外部审批/在途提交/takeover 状态由 ViewModel 托管，支撑 Hub 点击进入 Chat、前台审批门控与扫码/Intent 配对。受限只读 WebView 仅加载经 `HtmlPreviewDocument` 生成/净化并带 CSP 的 HTML，禁用文件/内容访问与脚本，不挂 JS 桥，导航到 http/https/mailto 外链时取消并交系统浏览器 `ACTION_VIEW`。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `UiModels.kt` | `HubUiState`、`TasksUiState`、`SpawnUiState`、`ChatApprovalsUiState`、`TakeoverUiState` |
| `MyrmViewModel.kt` | 核心状态流、宿主切换、配对/撤销、Intent/扫码配对输入、Hub/Cron 刷新入口、令牌刷新 |
| `MyrmViewModelChat.kt` | 聊天选中/输入、openChat（历史+审批+takeover 快照）/attach/loadOlder/stop/send、spawn 选项与新建任务动作 |
| `MyrmViewModelApprovals.kt` | 工具审批编辑/提交与在途防重、外部审批加载/决议 |
| `MyrmViewModelTakeover.kt` | takeover 快照加载/刷新与 404 降级状态 |
| `MyrmViewModelTasks.kt` | Cron 列表刷新与触发动作 |
| `MyrmApp.kt` | Scaffold + NavigationBar 五面路由与 Hub→Chat 切换、Chat→Approvals 直达 |
| `HubScreen.kt` | Hub 面与可点击会话卡 |
| `HubSpawnSection.kt` | 已注册项目/agent 展示与新建任务表单 |
| `ChatScreen.kt` | Chat 面（chatId、历史分页、角色气泡、工具进度、待审批横幅、takeover 预览、发送/steer/Stop） |
| `ChatComponents.kt` | 用户/助手气泡、流式标记、长消息只读预览开关、待审批横幅与工具进度卡片 |
| `TakeoverPreviewCard.kt` | takeover 快照标题/URL/视口/截图、刷新、404 降级与系统浏览器打开 |
| `ReadOnlyWebViewPreview.kt` | 零特权只读 WebView（`loadDataWithBaseURL`、禁文件/内容访问与脚本、无 JS 桥、外链 `ACTION_VIEW`、SSL 取消） |
| `HtmlPreviewDocument.kt` | 纯 Kotlin 预览 HTML/CSP 生成与脚本/iframe/事件属性/`javascript:` 净化 |
| `PairingQrScanner.kt` | CameraX + ZXing 原生相机 QR 扫码组件 |
| `ApprovalsScreen.kt` / `ApprovalItemCard.kt` / `ExternalApprovalCard.kt` | 工具审批与外部 Agent 审批卡片、Lifecycle 门控与在途提交禁用 |
| `LifecycleResumed.kt` | 组合函数 `rememberIsResumed()` 观察前台 RESUMED |
| `TasksScreen.kt` | Cron/任务概览与触发 |
| `SettingsScreen.kt` | 多宿主名册、相机扫码/权限回退、配对链接检查/应用、公钥指纹、刷新令牌、撤销凭据、About/控制面声明 |
| `MyrmTheme.kt` | Material 3 深色主题配色 |
