# ui 包架构

[INPUT]
- `MyrmViewModel` 通过 `HostSessionManager` 获取的宿主/会话状态与动作
- `androidx.lifecycle` `StateFlow` 状态流

[OUTPUT]
- Material 3 五面：Hub（会话/槽位/帷幕/多宿主胶囊）、Chat（SSE 事件/断线状态条/发送）、Approvals（完整批次与编辑后批准）、Tasks & Cron（调度概览与触发）、Settings（宿主名册/配对链接解析/公钥指纹/撤销凭据）
- `MyrmApp` 底栏导航与 `MyrmTheme` 深色 Material 3 主题

[POS]
展示与交互层。`MyrmViewModel` 创建 `EncryptedCredentialStore` + `HostRoster` + `HostSessionManager`，收集活动会话的 `chatState` 与 `approvals` flow；切换宿主/配对/撤销时清理 UI 状态；不会展示或持久化明文 pair token，只在 Settings 显示脱敏 URL、origin/channel 与 SHA-256 公钥指纹。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `UiModels.kt` | `HubUiState`、`TasksUiState` |
| `MyrmViewModel.kt` | 宿主切换、配对/撤销、Hub/Chat/审批/Cron 动作与状态流 |
| `MyrmApp.kt` | Scaffold + NavigationBar 五面路由 |
| `HubScreen.kt` | Hub 面 |
| `ChatScreen.kt` | Chat 面（SSE 事件、断线状态条、消息发送） |
| `ApprovalsScreen.kt` / `ApprovalItemCard.kt` | 批量审批卡片完整条目、风控徽标、字段编辑与批次提交 |
| `TasksScreen.kt` | Cron/任务概览与触发 |
| `SettingsScreen.kt` | 多宿主名册、配对链接检查/应用、公钥指纹、撤销凭据 |
| `MyrmTheme.kt` | Material 3 深色主题配色 |
