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
| `AppModel+HubChat.swift` | Hub 会话加载（恢复 hub-list 令牌）、spawn 选项同步项目到宿主记录、新建会话（携带首条消息）、进入聊天领取 control 令牌、SSE 事件处理（含 `catchup_snapshot` / `message_end` / `cancelled`）与陈旧事件过滤、运行中 steer/停止与 turn-state 刷新 |
| `AppModel+ChatTurn.swift` | 加载聊天详情/历史消息与审批；空闲时经 `POST /api/v1/agents/agent-stream` 启动回合；attach/turn/resume 流消费；工具审批批次收齐后生成 `resume_value` 并经 agent-stream 续跑 |
| `AppModel+Approvals.swift` | 两条通道：外部权限严格批准/拒绝；工具批次逐项记录（含编辑后 args）并在齐备后提交 resume；错误映射 |
| `AppModel+Tasks.swift` | 任务与 Cron 只读加载及分面错误汇总 |
| `MobileAPIModels.swift` | spawn（含 projects）、聊天详情/历史消息、任务/Cron 解码模型、`ChatLine`、`SSEEventParser` 与 `JSONValue` 辅助 |
| `Components.swift` | 状态横幅、风险徽章与无宿主机占位视图 |
| `HubView.swift` | 活跃/最近会话、容量状态与新建会话表单（项目仅来自已注册项目） |
| `ChatView.swift` | 对话流气泡、增量滚动、流式状态、发送与停止按钮 |
| `ApprovalsView.swift` | 外部权限卡与工具批量审批卡、全部条目/风险标记/已选决策展示、非活跃场景禁用、编辑后批准 sheet 与无效字段提示 |
| `ExternalApprovalCard.swift` | 外部 Agent 权限记录卡：标题/理由/风险与安全字段，仅发送 approve/deny |
| `TasksView.swift` | 运行会话、后台任务与 Cron 计划列表 |
| `SettingsView.swift` | 粘贴配对链接（自托管中继先经 `addHostValidatingRelay` 校验 landing）、多宿主切换/撤销、与桌面一致的 16 位公钥指纹、令牌刷新、已注册项目与通知安全说明 |
| `Info.plist` | Bundle 元数据、后台远程通知模式、仅允许本地网络 ATS 例外 |

## 约束

- 不直接实例化加密原语或拼接封密头；不持久化配对链接；不向日志/界面输出配对令牌。
- 审批按钮在 `scenePhase != .active` 时禁用；不存在自动批准入口；外部权限与 LangGraph 工具批次按各自服务端契约分流。
