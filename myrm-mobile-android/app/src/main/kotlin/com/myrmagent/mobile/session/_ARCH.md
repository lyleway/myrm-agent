# session 包架构

[INPUT]
- `core/` 的 `SecureApiClient` / `OkHttpTransport` / `HandshakeCoordinator` / `TokenScope`
- `data/` 的 `HostRoster`、`HostTokenVault` 与 `CredentialStore`
- 宿主下发的配对链接、SSE 事件解密块、移动控制面 API

[OUTPUT]
- `HostSession`：单宿主客户端、传输、协调器、令牌控制器、审批队列、聊天流与移动 API 动作；`stopChat` 先立即本地停流再异步远端 `/cancel` 并回传失败
- `HostTokenController`：按角色激活 hub/chat 令牌、`/pairing-token` 升权与 `/pairing-token/refresh` 续期；所有令牌槽写入均在 `SecureApiClient.withTokenLock` 互斥锁内执行
- `HostSessionManager`：名册切换、配对（`SELF_HOSTED_RELAY` 先做 302 + `myrm_device` Cookie 校验）、撤销、spawn-options 项目同步、关闭活动会话并清空 SSE/审批
- `ChatStreamController` / `ChatHistoryController` / `ChatStreamActions`：进入 chat 自动取 detail 与最新 50 条历史（`before=next_cursor` 加载更早页）、attach/发送/steer/审批续跑、`catchup_snapshot` 合并/追加 streaming 气泡、`message_end`/`cancelled`/`agent_cancelled` 收尾、工具进度与角色气泡状态；每个回调与状态更新校验当前 job/chatId，取消不会串写或复活 STOPPED；审批续跑在 200 流建立即 `onOpened`，409 映射为 `ALREADY_RESOLVED`，续跑沿用原 SSE 顶层 `messageId`
- `ChatEndpoints` / `TakeoverEndpoints`：chat detail（`actionMode`/`agent_id`）、消息分页与 chat 级 takeover snapshot（404 返回 null 优雅降级）
- `MobileEndpoints` / `MobileApiModels`：Hub、spawn-options/spawn、turn-state、cancel/steer、外部 Agent 审批、Cron 规范路径与字段解析
- `SseEventParser`：事件摘要、`ToolApprovalBatchDto`、`catchup_snapshot`、文本增量、工具进度、`message_end`、`cancelled`/`agent_cancelled` 与错误解析

[POS]
宿主会话编排层。切换/撤销宿主立即取消旧 SSE、清空审批与聊天状态并关闭旧 `MobileClient`/OkHttp；配对时以核心 `parsePairingLink` 与 `adoptPairingLink` 校验原/通道/设备并写宿主凭据命名空间；双槽令牌通过核心单 pair_token 槽原子切换，Hub 请求始终恢复 `mobile_hub_list` 令牌，Chat 请求使用 scoped 控制令牌。`resolveApproval`、`sendMessage` 与 `steer` 走真实写路径且不自动重放；`attach` 为安全读，仅在服务端仍有运行/待审批回合时有界重连。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `HostSession.kt` | 单宿主对象生命周期、令牌门控装配、spawn/外部审批/cancel/steer 动作、`stopChat` 本地先停再异步远端取消、审批队列与 `messageId` 映射、`close()` 清空并回收 client/transport |
| `HostSessionManager.kt` | 多宿主切换/配对/原子新增配对（`addAndPairHost` 校验失败零副作用且不留空槽）/撤销、令牌槽清理、spawn-options 项目同步；`SELF_HOSTED_RELAY` 用临时 client/transport 校验 landing 302 + Cookie 后落库；关闭旧会话并同步名册 flows |
| `HostTokenController.kt` | Hub/chat 令牌激活、升权、刷新、过期处理与 `TokenActivator` 实现；`*Locked` 方法由 `SecureApiClient.withTokenLock` 或令牌门控在锁内调用 |
| `ChatStreamController.kt` | 状态与 attach stream/事件归约/line 追加/工具进度/job/chatId 守卫；`sendMessage` 暴露显式 `onAccepted`/`onFailed` 回调；`stop` 与 `reportStopFailure` |
| `ChatHistoryController.kt` | 进入 chat 自动加载 detail 与最新消息页、`before=next_cursor` 向前分页、错误降级 |
| `ChatStreamActions.kt` | 发送/steer/审批续跑动作；`/steer` 接受调 `onAccepted`、拒收或异常调 `onFailed`；`agent-stream` 开流即调 `onAccepted`，仅开流前失败删气泡并调 `onFailed`（开流后断流绝不触发防重发）；审批 409/`messageId` 保持 |
| `ChatModels.kt` | `ChatRole`、`ChatLine`、`ChatToolProgress`、`StreamStatus`、`ChatUiState`（历史/分页/流式/进度/turn 标记） |
| `ChatEndpoints.kt` | `GET /api/v1/chats/{id}` 与 `/messages` 分页解析 |
| `TakeoverEndpoints.kt` | `GET /api/v1/remote-access/mobile/takeover/{id}/snapshot`（`TokenScope.CHAT`，404 返回 null） |
| `SseEventParser.kt` | 解密事件块解析（文本增量、catchup snapshot、工具进度、终止事件、错误、审批批转交） |
| `MobileEndpoints.kt` | `/remote-access/mobile/sessions`、spawn-options/spawn、turn-state、cancel/steer、外部审批、`/cron/` 列表与触发请求及解析 |
| `MobileApiModels.kt` | Spawn/外部审批/Steer 模型、决策枚举、path segment 编码与 JSON 字段辅助 |

## 约束

- 写操作绝不因超时/断流/普通 409/明文 `e2ee_session_unknown` 自动重发；审批续跑由显式批次提交触发。
- 切换宿主必须同步清理审批队列、外部审批、聊天/SSE 状态；Hub 与 chat 控制令牌互不覆盖。
- 所有 chat/approval/agent 路径段统一 percent-encode；Cron 列表必须使用规范尾斜杠路径 `/api/v1/cron/`（E2EE AAD 绑定路径）。
