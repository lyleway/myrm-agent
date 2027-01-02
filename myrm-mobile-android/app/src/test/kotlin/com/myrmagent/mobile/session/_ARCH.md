# session 测试包架构

[INPUT]
- `EncryptedCredentialStore`、`HostRoster`、`HostSessionManager`、真实 `MobileClient`
- `support/InteropServer` 真实配对桌面公钥与严格/兼容回环服务端

[OUTPUT]
- `HostSessionAndCredentialsTest.kt`：XOR 替身 cipher 证明密文存储无明文、损坏密文返回 null；`HostRoster` 默认仅自托管槽位、自定义槽位、链接落地、项目模型持久化；真实多宿主配对/切换/撤销，验证凭据命名空间隔离、旧会话审批与聊天/SSE 状态清空
- `TokenLifecycleInteropTest.kt`：Hub/chat 令牌槽分离与刷新路由、严格用途服务端上的升权/多 chat 往返、过期 Hub 令牌刷新
- `ChatApiInteropTest.kt`：严格令牌用途拒绝、外部 Agent 审批列表/严格决议、steer/cancel、Cron 规范斜杠路径与字段解析、401/403 降级
- `ChatStreamControllerInteropTest.kt`：attach 401/403 立即停止、404 查 turn-state 收尾、正常结束与运行中重连收尾、长阻塞流取消关闭 socket 且不跨聊/不复活 STOPPED、等待响应头阶段取消立即释放 Call、审批续跑早回调/409/原 `messageId`、Stop 本地立即停流且远端取消延迟/失败反馈、显式 `sendMessage` 四路径回调（开流前 409 失败清气泡、`steer` 拒收、`steer`/开流接受、开流后中途断流绝不触发 `onFailed`）
- `ChatHistoryAndTakeoverInteropTest.kt`：进入 chat 自动加载 detail/最新历史、`before=next_cursor` 加载更早页、turnBody 使用 detail 的 `action_mode`/`agent_id`、`catchup_snapshot` 只更新 streaming 气泡并保留已完成历史、`message_end`/`agent_cancelled` 收尾、工具进度；takeover 快照经 CHAT 令牌加载与 404 优雅降级
- `RelayLandingInteropTest.kt`：`SELF_HOSTED_RELAY` 经真实 Python landing 路由验证 200 拒绝（不写名册/凭据并关闭临时 transport）与 302 + `myrm_device` Cookie 落库
- `SseEventParserTest.kt`：catchup_snapshot/进度步骤、文本增量、工具进度与错误、`message_end` 与 `cancelled`/`agent_cancelled` 解析

[POS]
数据与会话编排域单测。

父模块：[../_ARCH.md](../_ARCH.md)
