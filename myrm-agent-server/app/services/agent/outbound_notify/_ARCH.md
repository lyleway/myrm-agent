# outbound_notify 模块架构

## 架构概述

Agent 点名投递的出站 Channel 通知：把 `notify_targets` 规范化成封闭的 `destination` 集合、会话级 rate limit、`ChannelGateway.bus.send_now` 同步投递并返回结果、媒体附件，以及可选 `channel_notify_tool` LangChain 适配器。

上级文档：[../_ARCH.md](../_ARCH.md)。

Agents 经 `app.ai_agents.general_agent.factory` → `factory_wiring.append_channel_notify_tool`（Turn1，`notify_targets` 里有可用的行时）挂载。投递失败经 `send_now` 结算（DLQ + `channel_bridge.handle_dead_letter`）后抛出，工具把原因回给模型。持久化 dedupe 见 `SqliteDeliveryNotifyLedger`（`state_dir/delivery_notify_ledger.db`）。子 Agent 不可继承 notify 工具（`register_leaf_blocked_tools`）。挂载不看安全预设：只读会话预设（explore）在权限层拒绝 `channel_notify_tool` 的调用（`tests/core/security/test_overlay_verdicts.py`）。

前端 recipient 选择：`GET /channels/manage/status`、`GET /channels/manage/pairings`。

## 目的地契约

- 工具只有一个必填选择：`destination`，是 `notify_targets` 规范化后的封闭枚举，写在工具参数模式里。名字是 `渠道:标签`；标签为空时取 `渠道#序号`（序号是该行在配置里的位置，从 1 起）；重名追加 `-2`、`-3`。
- 规范化在 `sender.create_notification_sender`：`channel` 或 `recipient_id` 缺失、为空或不是文本的行被丢弃（每行一条 WARNING，只写行序号，不写收件人）；标签去控制字符、合并连续空白、截 32 字；没有可用的行则不装载工具。
- 集合外的值、缺 `destination` 的调用（含只带 `channel`、`target` 的）由工具的参数校验拒绝，不发送；校验在审批之后执行，审批卡先显示模型给的原值。
- 审批卡里的参数就是 `destination`，所批即所发。聊天里每次发送都需人批准、没有「始终允许」，YOLO 会话同样暂停（`tests/services/agent/outbound_notify/test_channel_notify_approval_graph.py`）。
- 正文与有效附件同时为空时拒绝；超过 `NotifyToolConfig.max_body_length`（默认 4000 字）的正文被截断并追加可见的 `[...truncated]`，工具回执仍写成功。
- 使用条件只写在工具说明里（含「点名的收件人不在目的地里、或对应多个目的地时先问用户」），系统提示不追加段落。这段英文措辞是实测定下的：在两个小模型上，点名了已配置目的地的请求 20/20 调用；守卫句把「不该调用却调用」从 2/20、12/20 压到 0/20 与约 20%。改任何一个字都要用真实工具代码在实际使用的模型上复测，正例必须保持 20/20。更强的模型、以及目的地有歧义的说法（含重排后的配置）没有测过；歧义时弱模型仍会选错，兜底是审批卡显示目的地、人能拒绝。
- `notify_targets` 只有点名投递这一个读取方。系统驱动的推送（如批处理完成）一律发布 `SYSTEM_NOTIFICATION` 事件，由 `NotificationDispatcher` 按用户的「通知投递」送达，不读这些目的地，也不经 `ChannelNotificationSender` 直发。

## 发送上限

- 上限按工具实例计数：`NotifyToolConfig.rate_limit_per_session`，默认 10，应用不提供配置入口（`create_notification_sender` 只传 `destinations`）。超出的调用返回错误，不发送。
- 名额在发送前占用，上限检查与占用之间没有 `await`，所以同一轮并行的调用也受限；失败的发送同样占用名额（`tests/services/agent/outbound_notify/test_channel_notify_session_limit.py`）。

## 已知限制

- 云托管沙箱里的点名投递与系统驱动推送是否真能送达，没有在真实云环境验证过：出站租户是占位值（`system`、`local-user`、`default`），要控制平面按沙箱身份派生租户才对得上收件人。

## 已定的取舍与重开条件

- 保留这个工具：它是唯一的「点名目的地、有人在场时逐次批准」的外发通道（定时作业里由作业声明代批）。使用量近零不能当作没有需求的证据：默认内置智能体与语音入口配不出 `notify_targets`，所以装不上它。重开：出现比它更严的点名外发通道，或装载障碍消除后使用量仍为零。
- 系统驱动推送不读 `notify_targets`：它可以含团队群，借用会让每次完成都不经批准发给每个目标。重开：点名白名单与通知投递合并成一份配置。
- `destination` 必填、无默认值：「可省略加默认」会重新引入两份目的地来源。
- 不提供「同一目的地本会话内免再批」：社交不可逆类刻意没有「始终允许」；执行器会重放超时的调用，而本工具有外部副作用，重放会重复送达，免批会放大重放与误投的代价；无人值守的送达由系统通知承担。这比同类产品更严也更不方便，对外只说「更严」，不说「更安全」。重开：重放问题解决后出现批准疲劳的真实反馈。
- 不照搬别家的跨上下文开关与多动作消息工具（默认全放开等于没有策略），封闭集合加逐次批准已覆盖。重开：出现用户对跨上下文发送或多动作消息工具的真实需求。
- 不在配置保存处拒绝空行与缺字段行：界面「添加」默认产生空收件人行，保存会失败，所以改由规范化丢弃畸形行。重开：界面不再默认产生空收件人行。
- 失败的发送不退还名额：上限封顶的是尝试次数，退还会让持续失败的渠道被无限次尝试。有人的会话里每个调用都要批准；定时作业每次运行新建工具实例、计数从 0 开始，所以上限封顶的是一次运行，不是一个作业的全部运行。另有 harness 的循环守卫兜底：一批并行调用到 15 个及以上时，有人的会话暂停询问，定时作业抛出 `RunawayCircuitBreakException`（实测，送达仍是 10 条）；模型逐次重试的串行路径上，限额拒绝、循环守卫与熔断如何相互作用没有测过。重开：出现真实的失败刷屏，或定时作业的无人批准发送被收窄后仍可无人批准地发。
- 超长正文截断而不是拒绝：拒绝发生在批准之后，会让已批准的发送白白失败；改成删掉截断、交给渠道层按各渠道限长拆分，要先核对各提供方的拆分行为与洪泛上限。重开：出现超过 4000 字的真实外发需求。
- 云托管上附件降级不改回执：控制平面出站只传正文（`outbound_dispatch.py` 注释写明纯文本），附件降级为一条文字说明（`Attachment not sent: …`），工具回执仍写「with N attachment(s)」；消息里有可见说明，不会误投。如实回执要让 `send_now` 返回送达明细，要先有控制平面的附件协议。重开：做附件协议时回执一并改。
- 后端社交不可逆名单里的 `channel_notify` 没有对应工具：它是 harness 的防御性条目（harness 是库，别的接入方可能用这个名字），只读预设的拒绝规则也引用它，不删。重开：该名字造成问题，或名单整体重构。
- 不做模型可调用的「通知我」工具（只发给用户自己绑定的渠道、不逐次批准）：通知投递里可以含团队群，模型自拟正文发往群且不经人批准，等于绕开社交不可逆门禁；确定性事件应走事件管道，不靠模型提示。重开：出现「离开后收不到完成提醒」的真实反馈，评估「普通对话回合结束时发布一个系统通知事件」，而不是新增模型工具。
- 不给 `notify_targets` 设条数上限，也不改成「先发现再发送」两步：清单直接放进参数枚举，1、3、6 个目标的工具参数模式分别约 249、263、283 个 token，每多一个约 7 个；没有大清单的真实配置。重开：出现 20 个以上目标的真实配置。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `types.py` | 核心 | NotifyTarget、NotifyToolConfig（`destinations` 封闭集合）、NotifyResult、NotifySessionState | ✅ |
| `constants.py` | 辅助 | `NOTIFY_SOURCE_AGENT`、`METADATA_KEY_NOTIFY_SOURCE` 元数据 SSOT | ✅ |
| `protocols.py` | 核心 | NotificationSender 协议（含 media） | ✅ |
| `sender.py` | 核心 | ChannelNotificationSender（`bus.send_now`）+ `create_notification_sender`（行规范化与目的地命名） | ✅ |
| `factory_wiring.py` | 核心 | `append_channel_notify_tool` — GeneralAgent Turn1 挂载 SSOT | ✅ |
| `attachment_path_policy.py` | 核心 | 本地附件路径守卫（agent `declared_allowed_roots`） | ✅ |
| `channel_notify_tool.py` | 适配器 | `create_channel_notify_tool` LangChain 工厂：`destination` 枚举入参、工具说明与守卫句 | ✅ |
| `__init__.py` | 入口 | 公共导出 | ✅ |

## 依赖关系

- `app.channels` — ChannelGateway、OutboundMessage、MediaAttachment
- `app.core.channel_bridge` — gateway 单例
