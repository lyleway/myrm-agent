# MyrmMobileApp 源码架构

[INPUT]
- `MyrmMobileKit` 的 `HostRegistry`/`HostSession`/`SealedHTTPClient`/`ApprovalCoordinator`
- 桌面 `/api/v1/remote-access/*`、`/api/v1/agents/*`、`/api/v1/chats/*`、`/api/v1/tasks`、`/api/v1/cron/`

[OUTPUT]
- `MyrmMobileApp` @main SwiftUI 应用，含 Hub、Chat、Approvals、Tasks、Settings 五个标签面

[POS]
界面与视图模型层。所有网络经封密客户端；配对链接不落盘；审批卡完整渲染批量条目并提供编辑后批准；任务/Cron 只读展示并在令牌无权时降级提示。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `MyrmMobileApp.swift` | `@main` App；初始化注册 `MYRM_APPROVAL`（仅前台 Review 动作）与 `MYRM_GENERAL` 通知类别 |
| `RootView.swift` | 五标签 TabView、启动 `bootstrap()` 与顶部状态横幅 |
| `AppModel.swift` | `@MainActor ObservableObject` 状态根；宿主配对/切换/撤销/刷新令牌（同步更新过期时间）；每宿主重置 UI 状态、取消加载任务并关闭 SSE |
| `AppModel+HubChat.swift` | Hub 会话加载（恢复 hub-list 令牌）、spawn 选项与新建会话、进入聊天领取 control 令牌、SSE 流处理与陈旧事件过滤、发送/停止指令与 turn-state 刷新 |
| `AppModel+Approvals.swift` | 批准/拒绝/编辑后批准；404 视为已处理；错误映射 |
| `AppModel+Tasks.swift` | 任务与 Cron 只读加载及分面错误汇总 |
| `MobileAPIModels.swift` | spawn/任务/Cron 解码模型、`ChatLine`、`SSEEventParser` 与 `JSONValue` 辅助 |
| `Components.swift` | 状态横幅、风险徽章与无宿主机占位视图 |
| `HubView.swift` | 活跃/最近会话、容量状态与新建会话表单（项目仅来自已注册项目） |
| `ChatView.swift` | 对话流气泡、增量滚动、流式状态、发送与停止按钮 |
| `ApprovalsView.swift` | 批量审批卡、全部条目与风险标记、非活跃场景禁用、编辑后批准 sheet 与无效字段提示 |
| `TasksView.swift` | 运行会话、后台任务与 Cron 计划列表 |
| `SettingsView.swift` | 粘贴配对链接、多宿主切换/撤销、公钥指纹、令牌刷新、已注册项目与通知安全说明 |
| `Info.plist` | Bundle 元数据、后台远程通知模式、仅允许本地网络 ATS 例外 |

## 约束

- 不直接实例化加密原语或拼接封密头；不持久化配对链接；不向日志/界面输出配对令牌。
- 审批按钮在 `scenePhase != .active` 时禁用；不存在自动批准入口。
