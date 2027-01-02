# ui 包架构

[INPUT]
- `MyrmViewModel` 通过 `HostSessionManager` 获取的宿主/会话状态与动作
- `androidx.lifecycle` `StateFlow` 状态流与 Lifecycle 状态

[OUTPUT]
- Material 3 五面：Hub（会话/槽位/帷幕/多宿主胶囊/新建任务/可点击会话卡）、Chat（SSE 事件/断线状态条/发送/steer/远端停止）、Approvals（完整批次编辑批准、外部 Agent 审批、前台门控）、Tasks & Cron（调度概览与触发）、Settings（宿主名册/配对链接解析/SHA-512 指纹/刷新令牌/撤销凭据）
- `MyrmApp` 底栏导航与 `MyrmTheme` 深色 Material 3 主题

[POS]
展示与交互层。`MyrmViewModel` 创建 `EncryptedCredentialStore` + `HostRoster` + `HostSessionManager`，收集活动会话的 `chatState`/`approvals` flow；切换宿主/配对/撤销时清理 UI 状态；不会展示或持久化明文 pair token，只在 Settings/Hub 显示脱敏 URL、origin/channel 与 SHA-512 公钥指纹（SHA-512 前 8 字节 4 组 4 位小写 hex）。`selectedChatId`/`chatInput`/外部审批/在途提交状态由 ViewModel 托管，支撑 Hub 点击进入 Chat 与前台审批门控。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `UiModels.kt` | `HubUiState`、`TasksUiState`、`SpawnUiState`、`ChatApprovalsUiState` |
| `MyrmViewModel.kt` | 核心状态流、宿主切换、配对/撤销、Hub/Cron 刷新入口、令牌刷新 |
| `MyrmViewModelChat.kt` | 聊天选中/输入、openChat/attach/stop/send、spawn 选项与新建任务动作 |
| `MyrmViewModelApprovals.kt` | 工具审批编辑/提交与在途防重、外部审批加载/决议 |
| `MyrmViewModelTasks.kt` | Cron 列表刷新与触发动作 |
| `MyrmApp.kt` | Scaffold + NavigationBar 五面路由与 Hub→Chat 切换 |
| `HubScreen.kt` | Hub 面与可点击会话卡 |
| `HubSpawnSection.kt` | 已注册项目/agent 展示与新建任务表单 |
| `ChatScreen.kt` | Chat 面（选中 chatId、SSE 事件、turn 状态、发送/steer、Stop） |
| `ApprovalsScreen.kt` / `ApprovalItemCard.kt` / `ExternalApprovalCard.kt` | 工具审批与外部 Agent 审批卡片、Lifecycle 门控与在途提交禁用 |
| `LifecycleResumed.kt` | 组合函数 `rememberIsResumed()` 观察前台 RESUMED |
| `TasksScreen.kt` | Cron/任务概览与触发 |
| `SettingsScreen.kt` | 多宿主名册、配对链接检查/应用、公钥指纹、刷新令牌、撤销凭据 |
| `MyrmTheme.kt` | Material 3 深色主题配色 |
