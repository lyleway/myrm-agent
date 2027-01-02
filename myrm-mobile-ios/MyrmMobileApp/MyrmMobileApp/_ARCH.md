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
| `MyrmMobileApp.swift` | `@main` App；注册通知类别并接入 `onOpenURL` 接收配对链接预览 |
| `RootView.swift` | 五标签 TabView、启动 `bootstrap()`、顶部状态横幅与配对确认 sheet |
| `AppModel.swift` | `@MainActor ObservableObject` 状态根；历史分页/进度/接管快照/配对预览状态；宿主切换/撤销/刷新令牌与流关闭 |
| `AppModel+Pairing.swift` | 粘贴配对、扫码直接配对（`addHostValidatingRelay`）、`onOpenURL` 预览确认（仅内存保留链接，确认页展示 origin/channel/SHA-512 指纹） |
| `AppModel+HubChat.swift` | Hub 会话加载（恢复 hub-list 令牌）、spawn 选项同步项目到宿主记录、新建会话（携带首条消息）、进入聊天领取 control 令牌、SSE 事件处理（`catchup_snapshot`/`message_end`/`cancelled`/工具与状态进度归并）与陈旧事件过滤、运行中 steer/停止与 turn-state 刷新 |
| `AppModel+ChatTurn.swift` | 加载聊天详情/历史首屏（记录 `has_more`/`next_cursor`）与审批；空闲时经 `POST /api/v1/agents/agent-stream` 启动回合；attach/turn/resume 流消费；工具审批批次收齐后续跑 |
| `AppModel+ChatExtras.swift` | 历史消息 `before=<next_cursor>` 取更早分页；接管快照 GET 与 404 静默降级；请求结果按宿主/chat 身份守卫 |
| `AppModel+Approvals.swift` | 两条通道：外部权限严格批准/拒绝；工具批次逐项记录（含编辑后 args）并在齐备后提交 resume；错误映射 |
| `AppModel+Tasks.swift` | 任务与 Cron 只读加载及分面错误汇总 |
| `MobileAPIModels.swift` | spawn（含 projects）、聊天详情/历史消息、任务/Cron 解码模型、`ChatLine`、`SSEEventParser` 与 `JSONValue` 辅助 |
| `Components.swift` | 状态横幅、风险徽章与无宿主机占位视图 |
| `HubView.swift` | 活跃/最近会话、容量状态与新建会话表单（项目仅来自已注册项目） |
| `ChatView.swift` | 对话流气泡、历史加载按钮、紧凑工具进度条、待审批直达横幅、接管快照入口、长文本只读预览、发送与停止按钮 |
| `PairingConfirmationView.swift` | 扫码/URL 配对确认页：仅展示 origin/channel/桌面公钥指纹，不展示原始链接 |
| `QRScannerView.swift` | AVFoundation QR 扫码 sheet 与控制器；无相机/拒绝权限时优雅回退手动粘贴提示 |
| `TakeoverSnapshotSheet.swift` | 浏览器接管实时快照只读卡片与手动刷新；404 静默空状态 |
| `ReadOnlyWebPreview.swift` | 零特权只读 WKWebView：非持久化数据存储、禁用 JS、空 UserContentController、外链交系统浏览器 |
| `ApprovalsView.swift` | 外部权限卡与工具批量审批卡、全部条目/风险标记/已选决策展示、非活跃场景禁用、编辑后批准 sheet 与无效字段提示 |
| `ExternalApprovalCard.swift` | 外部 Agent 权限记录卡：标题/理由/风险与安全字段，仅发送 approve/deny |
| `TasksView.swift` | 运行会话、后台任务与 Cron 计划列表 |
| `SettingsView.swift` | 粘贴/扫码配对、多宿主切换/撤销、公钥指纹、令牌刷新、已注册项目、About（版本/构建/发布通道）与远程控制面声明、通知安全说明 |
| `Info.plist` | Bundle 元数据、相机用途说明、后台远程通知模式、仅允许本地网络 ATS 例外 |

## 约束

- 不直接实例化加密原语或拼接封密头；不持久化配对链接；不向日志/界面输出配对令牌。
- 审批按钮在 `scenePhase != .active` 时禁用；不存在自动批准入口；外部权限与 LangGraph 工具批次按各自服务端契约分流。
- 只读 Web 预览禁用 JS、无消息桥、非持久化并拦截外链到系统浏览器；配对链接仅在内存中等待确认，不落盘。
