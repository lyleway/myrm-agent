# Channel System 设计文档

> 多平台消息通道系统的技术方案与架构设计

---

## 1. 设计目标

1. **平台无关**：统一抽象 24+ 个 IM/通信平台，业务层零感知渠道差异
2. **双向实时**：支持出站推送和入站 Agent 对话两种模式
3. **声明式扩展**：新增渠道仅需 3 步（实现 Provider → 声明 Spec → 添加 Binding）
4. **生产级可靠**：错误隔离、自动重连、速率限制、健康检查、结构化诊断
5. **Protocol-first**：渠道框架定义协议接口，业务层通过依赖注入提供存储和 Agent 实现

---

## 2. 系统架构

```
┌─────────────────────────────────────────────────────────────────────┐
│                        业务层 (myrm-agent-server)                   │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────────────────┐  │
│  │ channel_     │  │ credential_  │  │ agent_executor /         │  │
│  │ factory.py   │  │ spec.py      │  │ pairing_store /          │  │
│  │ (22 bindings)│  │ (20 SPECs)   │  │ channel_policy           │  │
│  └──────┬───────┘  └──────┬───────┘  └──────────────────────────┘  │
│         │                 │                                         │
├─────────┼─────────────────┼─────────────────────────────────────────┤
│         ▼                 ▼           渠道框架 (app/channels/)      │
│  ┌─────────────────────────────────────────────────────────────┐    │
│  │                    ChannelGateway                            │    │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌───────────┐  │    │
│  │  │ 生命周期  │  │ 健康检查  │  │ 启用/禁用 │  │ 事件发布  │  │    │
│  │  └──────────┘  └──────────┘  └──────────┘  └───────────┘  │    │
│  └─────────────────────┬───────────────────────────────────────┘    │
│                        │                                            │
│  ┌─────────────────────▼───────────────────────────────────────┐    │
│  │                    MessageBus                                │    │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌───────────┐  │    │
│  │  │ 入站队列  │  │ 出站分发  │  │ 组件降级  │  │ DISABLED  │  │    │
│  │  │          │  │          │  │          │  │ 拦截      │  │    │
│  │  └──────────┘  └──────────┘  └──────────┘  └───────────┘  │    │
│  └─────────────────────┬───────────────────────────────────────┘    │
│                        │                                            │
│  ┌─────────────────────▼───────────────────────────────────────┐    │
│  │                   AgentRouter                                │    │
│  │  去重 → 命令检测 → 策略解析 → Debounce → Agent 执行 → 回复  │    │
│  └─────────────────────┬───────────────────────────────────────┘    │
│                        │                                            │
│  ┌─────────────────────▼───────────────────────────────────────┐    │
│  │                   Providers (24 个渠道实现)                   │    │
│  │  Telegram │ Discord │ WhatsApp │ Slack │ Feishu │ WeChat │  │    │
│  │  WeChatOfficial │ WeCom │ Teams │ Matrix │ DingTalk │ QQ │  │    │
│  │  GoogleChat │ Signal │ LINE │ IRC │ Email │ Voice │ SMS │  │    │
│  │  Zalo │ Mattermost │ iMessage │ Webhook │ Chat (业务层)      │    │
│  └─────────────────────────────────────────────────────────────┘    │
│                                                                     │
│  ┌──────────────────┐  ┌──────────────────┐  ┌─────────────────┐   │
│  │ types/           │  │ rendering/       │  │ reliability/    │   │
│  │ 消息/组件/会话/   │  │ 渲染管道/分割    │  │ 速率限制/重试   │   │
│  │ 状态类型         │  │                  │  │                 │   │
│  └──────────────────┘  └──────────────────┘  └─────────────────┘   │
│                                                                     │
│  ┌──────────────────┐  ┌──────────────────┐  ┌─────────────────┐   │
│  │ protocols/       │  │ voice/           │  │ routing/        │   │
│  │ AgentExecutor    │  │ STT/TTS          │  │ 流式/命令/策略  │   │
│  │ PairingStore     │  │                  │  │ 会话/降级       │   │
│  │ PolicyProvider   │  │                  │  │                 │   │
│  └──────────────────┘  └──────────────────┘  └─────────────────┘   │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 3. 核心组件

### 3.1 BaseChannel

所有渠道 Provider 的抽象基类，继承 `EventEmitter`。生命周期、状态、能力与重试在 `core/base.py`；入站管道在 `core/inbound_pipeline.py`（`InboundPipelineMixin`），`respond()` / `broadcast()` 在 `core/reply_shortcuts.py`（`ReplyShortcutsMixin`），路由、登录、OAuth2 回调、历史与上下文文档等可选钩子在 `core/provider_hooks.py`（`ProviderHooksMixin`），三者都由 `BaseChannel` 继承。

**职责**：
- 定义渠道生命周期（`start()` / `stop()`）
- 声明渠道能力（`capabilities: ChannelCapabilities`）
- 提供消息收发接口（`send()` / `_emit_inbound()`）
- **便捷方法**（`respond()` / `broadcast()`）：语法糖提升开发体验，自动推断参数
- 健康追踪（`health: ChannelHealth`）
- 活动追踪（`activity: ChannelActivity`）
- 结构化诊断（`collect_issues()`）
- 交互组件（`send_placeholder()` / `edit_message()` / `react_to_message()`）；平台没有采纳的编辑由渠道抛出 `ChannelSendError`，路由器与总线只在收到该异常时改发新消息

**便捷方法（Convenience Methods）**：

```python
# respond() - 回复消息（所有参数自动推断：channel/recipient_id/user_id/reply_to_id）
await channel.respond(incoming_msg, "Hello!")

# broadcast() - 主动发送（Cron/通知场景，需要user_id）
await channel.broadcast("channel_id", "Alert!", user_id=user_id)

# send() - 底层统一接口（显式构造 OutboundMessage）
await channel.send(OutboundMessage(...))
```

**入站管道**（`_emit_inbound` 内置，所有 Provider 共享）：

```
平台消息 → _emit_inbound()
    ├── 1. Bot 自消息过滤 (_bot_id)
    ├── 2. 消息去重 (_dedup_ttl, OrderedDict LRU, 键为 dedup_id)
    ├── 3. 访问控制 (AllowPolicy, 可注入白名单/黑名单)
    ├── 4. Debounce (_debounce_seconds, per-chat_id)
    └── 5. Dispatch → MessageBus 入站队列
```

> 此管道与 Router 层的去重/策略是不同层级的防护：BaseChannel 层防平台重发和未授权访问，Router 层防跨渠道 ID 碰撞和业务策略。

**启动模式（StartMode）**：

| Mode | 行为 | 典型渠道 |
|------|------|---------|
| `AUTO` | Gateway.start() 时立即启动 | Telegram, Slack, Discord 等轻量渠道 |
| `ON_DEMAND` | 跳过自动启动，用户登录时才启动 | WhatsApp（需要 Node.js Bridge） |

`should_auto_start()` 方法决定 Gateway 是否在启动时调用 `start()`：
- AUTO 模式：始终返回 True
- ON_DEMAND 模式：仅当存在已持久化的会话凭证时返回 True（如 WhatsApp 检查 `creds.json`）

**状态机**：

```
IDLE ──start()──→ RUNNING ──error──→ DEGRADED ──recover──→ RUNNING
  │                  │                                        │
  │                  ├──stop()──→ STOPPED                     │
  │                  │                                        │
  └──disable──→ DISABLED ──enable──→ RUNNING                  │
                                                              │
                     ERROR ←──fatal──────────────────────────┘
```

### 3.2 ChannelGateway

渠道生命周期管理器。

**职责**：
- 注册和管理所有渠道实例
- 并行启动/停止渠道（每个渠道独立 asyncio.Task，错误隔离）
- **StartMode 感知**：`_run_channel()` 在调用 `start()` 前检查 `channel.should_auto_start()`，ON_DEMAND 渠道在无已存会话时跳过启动
- 60s 周期健康检查（跳过 DISABLED / STOPPED 渠道）
- 运行时启用/禁用（`enable_channel()` / `disable_channel()`）
- 运行时热添加/移除（`add_channel()` / `remove_channel()`）
- 状态聚合（`get_status()` / `collect_all_issues()`）
- 事件订阅（`status_change` / `groups_change`）

**公网 Ingress 需求（与 `protocols/inbound_profile.py` 联动）**：

- 每个内置渠道在 `inbound_profile.CHANNEL_INBOUND_SPECS` 声明 `outbound` / `inbound` / `conditional` 传输模式（spec 清单与内置渠道全集的一致性由 `tests/channels/test_inbound_profile.py` 清单覆盖测试保障；spec 的 `configured_field` 与渠道 `credential_spec` 真实凭证字段的一致性由同文件的字段对齐断言保障）
- `core/infra/ingress_requirement.resolve_ingress_requirement()` 读取 UserConfig 凭证 + Cron Webhook + SaaS 已注册 CP 渠道，输出 `GET /api/v1/system/ingress-requirement`
- `list_channel_status` 对 inbound 且未配置 Ingress 的渠道补充 CONFIG issue（fix 指向 Settings → System）

**多实例支持**：

同一渠道类型可注册多个实例（如多个微信账号），命名约定为 `{type}_{instance_id}`：

```
wechat          ← 默认实例
wechat_a1b2c3   ← 额外实例 1
wechat_d4e5f6   ← 额外实例 2
```

- `add_channel(channel)` — 运行时注册新实例，自动启动和健康监控
- `remove_channel(name)` — 运行时停止并注销实例
- `list_instances(type)` — 列出某类型所有实例
- 每种类型最多 `_MAX_INSTANCES_PER_TYPE`（默认 5）个实例
- 类型识别使用 `BaseChannel.channel_type` 正式属性（由工厂设置），回退到 `__class__.name`
- `BaseChannel.display_name` 提供用户友好的实例名称，`BaseChannel.instance_id` property 从 name 和 channel_type 自动派生
- **配置持久化**：实例元数据（channelType / instanceId / displayName）存储在 `UserConfig` 表中（key=`channel-instances`），服务重启后自动恢复
- **实例级登录**：每个实例通过 `/{channel_name}/wechat-status` 和 `/{channel_name}/wechat-login` 独立完成 QR 扫码登录，实例登录凭据存储在 `UserConfig.config_key` 列（key 形如 `{channel_name}Credentials`，如 `wechat_a1b2c3Credentials`），读取/删除统一经 `channel_credentials_key()` 解析（默认实例走 `_CHANNEL_CONFIG_KEYS` 映射，额外实例回退 `{channel_name}Credentials`）。凭据经 `ConfigService` 加密落库：凡以 `Credentials` 结尾的 key 均按敏感配置加密存储（`is_sensitive_config` 后缀匹配），读取时透明解密
- **飞书多应用 QR 注册（`app/api/channels/feishu_register.py`）**：`display_name` 空白归一化为 `None`（无标签 = 刷新默认实例，防止多应用区空标签静默覆盖默认凭据）；`poll` 成功分支以 `_RegistrationSession.consumed` 原子标志（检查与置位间无 `await`）保证并发轮询只创建一次实例——已消费的并发请求保持 pending（等待首个请求的真实结果，避免假成功）；provision 失败即丢弃会话，后续 poll 404。poll 成功时以 `probe_bot` 校验凭据（拿不到 `bot_open_id` 即无法确认 bot 身份，返回 502 并丢弃会话），bot 身份信息只用于校验，不随凭据持久化
- **实例凭据更新（`app/api/channels/instances_credentials.py` `save_channel_credentials`）**：密钥轮换/重置场景下，前端在实例卡片「编辑凭据」提交新 App Secret（留空保留旧值，按 merge 语义落库）；已注册实例按其 `instance_id` 重建 channel 对象（**先 `factory_create` 同 id 成功后再经 `ChannelGateway.swap_channel` 原子替换**，构造失败不影响在跑实例；替换失败自动恢复旧实例，保证重建路径不会静默丢频道；channel_name（`{type}_{id}`）与智能体绑定保持不变）；默认实例复用 `reload_channel_credentials`（`app/services/channels/credential_reload.py`） 热重载（未注册时也发起热注册尝试，使首次配置凭据即生效，失败则下次启动生效；热重载同为 `swap_channel` 原子交换：先解析新凭据并确认启用状态，再移除旧实例，替换失败时恢复旧实例，重建保留 `display_name`）；未注册实例凭据落库后于下次启动生效。实例容量上限经 `GET /channels/manage/instances/meta` 透出（`maxInstancesPerType`），前端不再镜像硬编码常量

### 3.3 MessageBus

异步消息队列，连接渠道和 Router。集成底层 `DeadLetterQueue` 提供持久化死信队列与自动重试引擎。

**职责**：
- 入站：`_emit_inbound()` → 入站队列 → `AgentRouter.consume()`
- 出站：`OutboundMessage` → 目标渠道 `send()`
- **Rich Message 组件降级**：不支持原生组件的渠道自动降级为文本（支持国际化）
- DISABLED 拦截：三道防线（`_emit_inbound` / `_dispatch_loop` / `send_now`）

**Rich Message System 自动降级机制**：

`downgrade_components()` 在发送前自动转换渠道不支持的交互组件与媒体为纯文本 fallback：

1. **能力检测**：读取 `ChannelCapabilities`（`buttons` / `quick_replies` / `select_menus` / `media` / `file_upload` / `spoken`）
2. **按行降级**：
   - `ActionButton` → 有 `url` 时为 `"• {label} → {url}"`；只有 `action_id` 的按钮没有文字等价物（没有任何处理器会解析由回调 id 推出的命令），整个按钮省略；要给文字渠道留可输入的替代，用显式的 `QuickReply(required=True)`。正文被朗读的渠道（`spoken`，语音通话）也不写链接：链接会被逐字符念出来，链接按钮按没有文字等价物处理，整个省略，也不记系统链接；同一行里的选择菜单照常写成选项行
   - `SelectMenu` → `"• {placeholder}: option1, option2, ..."`
   - `QuickReply` (required=True) → `"1 {label}\n2 {label2}\n\n↩ 回复数字选择"`（英文说明为 `↩ Reply with a number to select`）
   - `QuickReply` (required=False) → 静默丢弃（避免杂乱）
   - 媒体（渠道不支持 `media`）与文档（渠道不支持 `file_upload`）→ 有 `url` 时追加 `"[Image: {url}]"` 形式的文字行（类型名取 `MediaType` 的值并首字母大写），只有本地路径时追加「未发送附件」提示（`attachment_omitted_note`），两者都没有的直接去掉；正文被朗读的渠道（`spoken`）连媒体的地址也不写，有 `url` 的媒体同样只追加「未发送附件」提示，提示里的名称取文件名，没有文件名则取类型名，不取 `url`
3. **国际化**：通过 `get_locale_from_metadata()` 归一化 locale（中文区分 `zh-CN` 与 `zh-TW`），catalog 渲染按引擎回退链取文案（`zh-TW` → `zh` → `zh-Hant` → `zh-CN` → `en`，随捆绑目录落到 `zh-CN`；默认 en，业务层经 `metadata["locale"]` 注入）
4. **日志记录**：INFO级别记录降级事件，格式：`Downgrading components/media for channel 'whatsapp': buttons, quick_replies(2) → text fallback`（被降级的媒体计为 `media(N)`）
5. **文本追加**：将 fallback 文本追加到 `msg.content` 末尾，用 `\n\n` 分隔；写进正文的链接按钮的链接（选择菜单与按钮同行时，也记其中按钮的链接）另记在出站元数据 `metadata[METADATA_SYSTEM_LINKS_KEY]`（`types/components.py`；此前已记的保留并合并）。它们是系统自己的链接而不是回复引用的出处，出站内容门（§7.5）据此不探测，「在网页继续」按钮降成的文字链接因此不会被标成死链

**示例**：

```
原始消息：
content: "报告已生成："
components: [[ActionButton(label="打开报告", action_id="report:open", url="https://example.com/r/1")]]

降级后（WhatsApp）：
content: "报告已生成：\n\n• 打开报告 → https://example.com/r/1"
components: []
```

**Channel Command i18n（slash 命令静态回复）**：

渠道 slash 命令的系统静态回复（非 Agent LLM 输出）通过 `app/channels/i18n/` 包提供 en / zh-CN 两语 catalog（`.ftl` 文件）。

| 组件 | 职责 |
|------|------|
| `myrm_agent_harness.utils.locale::resolve_locale` | BCP-47 归一化、locale 解析优先级链；中文标签归一为 `zh-CN`（简体）或 `zh-TW`（脚本为 Hant，无脚本时地区为 TW/HK/MO），`zh-Hans-TW` 仍是简体 |
| `i18n/engine.py::I18nEngine` | Fluent + JSON 双引擎：`format_value`、BCP 47 fallback 链、`add_locale_root`；请求的 locale 先收敛到「回退链里第一个有 catalog 的语言」，区域变体共用该语言的缓存，不对应任何 catalog 的字符串不会成为文件路径 |
| `i18n/locales/*.ftl` | 渠道静态消息 catalog（slash 命令、风险门禁、预算拦截等） |
| `i18n/__init__.py` | `channel_t` / `get_text` / `resolve_message_locale` / `add_locale_root` 导出 |
| `protocols/locale.py` | `LocaleProvider` 协议（业务层注入） |
| `routing/pipeline/inbound.py` | ingress 时 `_enrich_message_locale()` 写入 `metadata.locale` |

**Locale 解析优先级**：`metadata.locale` → `platform_locale` / `language_code`（Telegram ingress）→ `LocaleProvider`（server：`UserConfigLocaleProvider` 读 `personalSettings.locale`）→ 平台默认（feishu/dingtalk 等 → zh-CN）→ `en`；发送者的 `zh-hant`、`zh_HK` 等平台标签与 GUI 的 `zh-TW` 偏好都归一为 `zh-TW`，由 `zh-CN.ftl` 回复。

**测试**：`tests/channels/i18n/test_locale_key_parity.py` 断言两语 key 集合一致、placeholder 一致、Fluent 引用合法、消息可渲染、无死 key；`test_engine.py` 覆盖引擎 fallback 与格式化；`test_locale_resolution.py` 覆盖请求 locale 收敛到已有 catalog 的语言；`tests/channels/test_router_locale_i18n.py` 与 `tests/core/channel_bridge/test_locale_provider_e2e.py` 覆盖发送者标签、GUI 偏好到 catalog 文案的整条链（含繁体 `zh-TW` 读 `zh-CN` 文案）。

**前端联动**：设置 → 偏好 → 语言区块说明「同步应用于 Web 界面与 IM 渠道命令」；与 `personalSettings.locale` 写入链路一致。

### 3.4 AgentRouter

入站消息处理管道。

**处理流程**：
1. **去重**：`channel:dedup_id` + TTL 防重复（`dedup_id` 是消息 id，反应另带反应者与表情）
2. **命令检测**：`/stop` / `/new` / `/compact` / `/topic` / `/agent` / `/draft` / 审批命令；系统命令默认仅 owner 可用，只有限定在发送者自己会话内的命令（`CommandDef.any_sender`，如 `/stop`、`/new`、`/help`）对所有发送者开放（见 `routing/_ARCH.md`）
3. **策略解析**：DM/群聊策略 + 身份解析 + 群组启用检查
4. **Debounce**：同一发送者的连发消息合并（SessionGate，默认 300ms 窗口）；群里不同发送者的文字各自成回合（回合以首条消息的发送者身份与权限运行），按到达顺序依次执行；审批答复（`resume_value`）不参与合并，单独、先于同时排队的文字运行，排队满时也不被丢弃；群里回合进行中到达、没有点名机器人的纯文字不排队、不回复「已排队」，与空闲时一样先过入站风险闸门（被拦则通知发送者、不留记录），否则记入账本，只作为之后被点名的回合的上下文（只取 1 小时内、此前回合没取走过、没点名机器人的消息；被点名的消息不会再出现在别人的上下文里，被拒的发送者的文字也不会流入别人的回合），被点名的消息、带附件的消息与审批答复照常排队；回合运行中要改写它只有显式的 `/steer <新指令>`（群里仅发起该次运行的人可用，其他人会得到说明），其余文字都排成自己的回合，排队确认里附带这条提示
5. **入站附件增强**（`_handle_merged` 的 `_enrich_attachments` 步骤，在 Agent 执行前）：语音转写 → 贴纸描述 → 视频元数据 → 图片 base64（`image_data_list`）→ **PDF/Office 文本**（`document_text_blocks`，受 `personalSettings.extractDocumentText` 控制，默认开启；解析复用 `services/files/content_extraction`）。该步骤只处理访问策略放行的发送者的附件：被拒绝的发送者（陌生人、未启用群聊的成员）的语音不转写、图片不下载、文档不解析，消息原样交给后续的准入解析；准入判定本身出错时照常处理，不把已放行发送者的语音丢成空消息
6. **并发控制**：`asyncio.Semaphore` 限制同时执行的 Agent 任务数
7. **Agent 执行**：`AgentExecutor.execute_stream()` + CancellationToken；`build_channel_inbound_query` 将文档块拼入 user 正文
8. **流式回复**：Placeholder 编辑 + 自适应节流 + 智能分块

**Cron 事件触发**：命令检测之后、进入会话队列之前，入站文本会匹配 Cron 事件触发器（`core/cron/adapters/inbound_event_dispatch.py`）。事件触发会以所有者身份无人值守地启动任务，因此只对访问策略会放行的发送者生效：所有者与控制面转发始终放行；陌生人（ALLOWLIST/PAIRING 策略下）、已拉黑或待审批的配对、未启用的群聊（访客模式下直接 @ 机器人的消息除外，它按一次性请求放行）不会触发。判定由只读的 `routing/sender_admission.py` 完成（不绑定、不记账、不回复），查询失败即拒绝并记 WARNING。所有者以外的发送者（已配对成员、访客、没有有效管理员配对的发送者）触发的任务，按与其聊天回合相同的不受信栅栏运行：只读研究租约、不带记忆与所有者聊天历史、不进入目标队列、不运行工作流模板任务；该判定同样由只读的 `is_untrusted_event_sender` 完成，查询失败按不受信处理并记 WARNING（详见 `routing/_ARCH.md` 的 Event-Trigger Admission）。

**前端联动**：设置 → 偏好 → **提取附件文本**（`extractDocumentText`）同步影响 Web 聊天、IM 渠道与看板任务附件。

**状态表情（处理中 / 完成 / 失败）**：

`ReactionFunnel.react` 是唯一出口（`routing/reactions/funnel.py`，由 `MessageEffects.reactions` 持有；平台 30 秒没有应答就放弃并按失败记录，所以不应答的平台拖不住回合），一个回合在用户消息上的状态表情由回合自己持有（`routing/reactions/status.py` 的 `StatusReaction`，`pipeline/turn.py` 是唯一负责人）：运行开始时发起一次标记（请求与运行并行，回合不等平台回应；结束时先等标记落定再撤，所以撤标记不会先于加标记），再撤标记并显示结果一次，所以一个回合对平台只有三次表情请求；被 `/stop` 停止的回合只撤标记、不显示结果；失败的回合先发出错误文本，再撤标记并显示失败表情。每个渠道只接受自己的表情词表：固定词表的渠道在 `ChannelCapabilities.reaction_glyphs` 声明（Telegram 官方 73 个、Teams 官方反应 ID 子集、iMessage 6 种 Tapback、飞书官方 emoji_type 子集），其余渠道（Slack / Mattermost / Discord / Matrix / Signal / WhatsApp / DingTalk）不设限。路由按角色取第一个被接受的表情：处理中 配置值→👀→🤔，成功 配置值→✅→👍→🎉，失败 配置值→❌→😢（失败不用 👎：那是对用户消息的评价，不是对回合的），都不被接受就不发。传空串表示撤销自己加的那个：Slack / Discord / Mattermost / 飞书 / 钉钉 / iMessage / Teams / Signal / Matrix 用 `core/reaction_ledger.py` 记住「加了什么」（Matrix 记的是反应事件 id，撤销就是 redact 它），空串只撤销它，没加过就不发请求；Telegram 与 WhatsApp 用平台自带的空值清除。各渠道按平台真实协议发送：iMessage 走 BlueBubbles 的 Tapback 名称、Teams 走 `PUT/DELETE …/reactions/{反应 ID}`、Signal 走 signal-cli-rest-api 的扁平 `reaction` 字符串（群聊 id 先转成 `group.` 形式并带上被回应消息的作者）；各渠道的 `react_to_message` 都不吞异常，平台拒绝时由 `MessageEffects` 统一告警（`BaseChannel.react_to_message` 的约定：拒绝必须抛异常，空串只撤销本渠道自己加的）；WhatsApp 例外：反应交给本地桥进程发出，结果不回传，平台拒绝时没有告警；入站消息的 Baileys key（含群聊里的发送者 `participant`、LID 聊天的原始 `remoteJid`）由 `providers/whatsapp/message_keys.py` 记住，反应原样带给桥进程，没见过的消息仍只按聊天与消息 id 定位。表情失败不影响回合；同一渠道同类错误 10 分钟内只告警一次，因此 Slack 缺 `reactions:write` 范围、飞书缺反应权限会在日志里可见。

**审批命令（emoji reaction）**：

具备 `capabilities.reactions=True` 的渠道（Slack / Telegram / WhatsApp /
Discord / Signal / Feishu / iMessage / **Mattermost** / **Matrix**）会把
`reaction_added` / `m.reaction` / Tapback 等事件转换为
`InboundMessage(metadata={"reaction": True, "target_message_id": ...})`，由
`routing.commands.parsers.parse_approval_command` 统一识别。

| 决策档位        | 输入示例                                       | 透传给 harness 的 payload                                |
|-----------------|------------------------------------------------|----------------------------------------------------------|
| `allow_once`    | 👍 / ✅ / `/approve` / `1` / `y` / 同意         | `{"type": "approve"}`                                    |
| `allow_always`  | ♾️ / ⭐ / `/approve-always` / `aa` / 永远允许    | `{"type": "approve", "extensions": {"allowAlways": True}}` |
| `deny`          | 👎 / ❌ / `/deny` / `2` / `n` / 拒绝            | `{"type": "reject", "feedback": "Denied via ..."}`       |
| `deny` + reason | `/deny <reason>`（≤280 字符）                   | `{"type": "reject", "feedback": "...", "guidance": "<reason>"}` |

谁能作答由一条规则 `may_decide`（`routing/commands/router_commands/approval_policy.py`）统一裁定，文字回答（`/approve`、`1`、同意等）、emoji
反应与按钮点击都走它，并且都对照聊天里正在等待的那条审批请求（`PendingApproval`）：私聊里谁发的
都算（对话只有一个人），群聊里只有发起这次审批的成员——发送者必须有名字且与请求登记的发起者
（`PendingApproval.message.sender_id`）一致，消息没有发送者、或审批的发起者未知，都无人可答。
请求或回答任一方说是群聊，就按群聊判断：群聊标志只在说「是」时才算证据，无法判断的渠道一律报成私聊，
所以回答群聊请求的那条消息不会把群聊变成私聊。按钮点击所在聊天的种类因渠道而异：Telegram 取自按钮所在消息的聊天类型
（群组与超级群是群聊），Feishu 的卡片回调只带聊天 ID、不带种类，取自该聊天里文字消息报过的群聊
（`providers/feishu/group_chats.py` 的有界记忆），不在这份记忆里（没见过消息，或已被挤出）的聊天按私聊报；Slack 取自会话 ID（每种负载都带；只有私信的 ID 以 `D` 开头，负载没说是哪个会话就按群聊算），文字消息、反应、点击都这样判断；
Teams 的卡片点击与文字消息一样报所在会话的 `isGroup`；LINE 如实报 `is_group` 但不算提及。报为群聊的点击按群聊消息对待：与同一群的文字消息共用会话和准入策略，
并且（LINE 除外）与群聊提及一样视为在对机器人说话（`mentioned=True`），由点击发起的审批因此也登记为群聊请求，别的成员无法领走。
聊天里恰好在跑的回合的发起人（`_ActiveTask.requester_id`）也不参与判断（委派运行提问时，登记项可能属于别的成员）。
判断紧挨着取走审批的那一步：文字回答与反应由 `_handle_approval_command` 在最后一个 `await` 之后、
取走审批之前判断；按钮点击在 `resolve_approval` 之后，只有聊天里等待的仍是判断时的那条请求才恢复运行，
期间已结束或被取代的请求不会被碰。被拒的回答仍被认领、不会当成聊天内容交给
Agent，只记一条 INFO 日志、不回复，审批保持待答，所以群里别人发的 `ok`、`1` 这类裸词在审批待答时
也被吞掉。`_is_reaction_approval_valid` 只核对聊天正在等审批、反应指向的就是审批卡片。各渠道的反应事件都把被回应消息的 id 当作自己的 `message_id`，所以去重键 `dedup_id`（渠道入站去重与路由器去重共用）在卡片 id 之外还带上反应者与表情，旁观者先点的反应、或提问成员自己先点的别的表情，都不会让提问成员之后的反应被当成重复投递丢掉；几位成员的反应同时到达时，请求被其中一条取走，其余反应静默丢弃、不回复（文字回答则得到「没有待审批的请求」的回复）。
`_handle_approval_command` 在 `set_approval_user_id`
绑定下游用户身份后，把 `allowAlways` 透传给 harness，触发
`add_to_allowlist_if_needed` 完成永久允许。永久允许记在作答成员的账号上，之后该账号的每条同类请求都直接放行，在群里和群外都一样；群聊是混合信任的场合（其他成员的消息会作为上下文进入 Agent），所以只有私聊作答才保存：
按上面的规则判为群聊时（`is_group_chat`：请求或回答任一方说是群聊），文字回答、反应、批量里的永久允许一律按「允许一次」处理（`without_standing_grant`），请求照常被批准，审批卡在状态行下注明没有保存（`approval_always_group_note`；渠道没有返回卡片 id 或平台没有应用编辑时，同一句作为对该回答的回复发出），并记一条 WARNING 日志；群聊里提出的请求不会因为回答被标成私聊而被保存。审批提示里的反应提示同理：私聊三档齐全（`approval_reaction_hint`），群聊的不含 ♾️（`approval_reaction_hint_group`），两条都是目录消息、随聊天语言。按钮只有批准与拒绝，不带永久允许。

**审批按钮（ActionButton）**：审批请求以 `approval:{approve|deny}:{record_id}` 按钮发往 IM。
目前只有 Telegram 入站解析器会把点击转成 `callback_prefix="act"` 的消息并交给
`_handle_action_button_approval`，其他渠道的按钮点击不会进入该处理器，因此审批卡只在 Telegram 且发送留在本机时附带按钮
（云端沙箱走控制面出口，出站只带纯文本，托管渠道上的 Telegram 卡片同样没有按钮），其余路由提示打开应用审核；
`ApprovalRegistry` 推给会话对端的是同一张卡（不带请求载荷；被拦截的回复不推，只由通知分发器发给 owner）；被拦截的回复还会附上 `/draft approve <code>` /
`/draft reject <code>`（`<code>` 为审批 ID 前 8 位，命令接受 6 位及以上），owner 可直接在聊天里决定。
按钮点击同样对照聊天正在等待的审批请求；聊天没有等待中的请求时（审批在网页端发起，或是外部 Agent 的权限请求），
没有任何成员被登记为发起者，只有 owner 能决定，私聊群聊一样；已经定案的审批没有决定可做，不校验点击者，
谁点旧卡片，卡片都被改成「已处理」；被拒的点击不回复，审批保持待答。
被拦截的回复（`outbound_draft`）只有 owner
（控制面转发或 ADMIN 配对）可批准/拒绝，详见 `routing/_ARCH.md` 的 *ActionButton Callback Approval*
与 *Owner Check*。无论由 WebUI、IM 按钮、批量审批还是 TTL 到期定案，发送或释放、关闭对话方会话里的
“待审核”占位消息、发不出去时告知 owner，都由 `services/approvals/outbound_draft.py` 统一收尾。

---

## 4. 渠道绑定机制

### 4.1 声明式凭证规格

每个渠道类在自身声明 `credential_spec`（`app/channels/core/credentials.py` 的 `ChannelCredentialSpec`），定义凭证字段与数据源的映射：

```
ChannelCredentialSpec
├── config_key: str              # DB 中的配置键（如 "telegramCredentials"）
└── fields: tuple[               # 凭证字段列表
        (param_name, CredentialField(db_key, env_var, default)),
        ...
    ]
```

**解析链**：`resolve_credentials(spec, source)` 按 DB（业务层提供的 `CredentialSource`）→ 环境变量 → 默认值 优先级解析。

### 4.2 注册表与业务层数据源

- 渠道注册表（`app/channels/providers/registry.py`）用 `ChannelSpec`（模块路径 + 类名 + 展示名）登记每个内置渠道，首次请求时才 import，未配置的渠道不占内存；自定义渠道经 `register_custom_channel()` 登记。
- 渠道类用 `from_credentials(creds)` 把解析出的凭证构造成实例。
- 业务层 `app/core/channel_bridge/credential_spec.py` 提供 `load_from_db`（从 `UserConfig` 读取并透明解密的 `CredentialSource`）与 `is_channel_enabled`。

### 4.3 实例化流程

`create_all_channels()`（`app/core/channel_bridge/channel_factory.py`）依次产出内置的 `ChatChannel`、`WebhookChannel`，再把框架层 `create_channels(source=load_from_db, skip_empty=False)` 产出的渠道逐个交给 Gateway：

```
for name in sorted(registered_names()):               # 框架层 create_channels
    ├── cls.credential_spec → resolve_credentials(spec, source) → creds
    ├── cls.from_credentials(creds) → channel
    │   └── ValueError（凭证非法）→ WARNING 并跳过；其他异常 → WARNING（带堆栈）并跳过
    └── yield channel
for channel in channels:                              # 业务层 create_all_channels
    ├── is_channel_enabled(spec.config_key)?
    │   └── not enabled → channel._status = DISABLED
    └── yield channel
```

所有渠道（含 ON_DEMAND）均被实例化并注册到 Gateway。ON_DEMAND 渠道的启动由 Gateway 的 `should_auto_start()` 检查和业务层的登录触发共同控制。

**错误隔离**：单个渠道实例化失败时记录日志并跳过，不影响其他渠道。

**多实例**：`create_channel_instance(channel_type, instance_id, credentials)` 为同一渠道类型创建名为 `{channel_type}_{instance_id}` 的额外实例；新实例清除会话绑定类凭证（如 WeChat 的 `bot_token`），从未登录状态开始。

### 4.4 新增渠道步骤

1. 在 `providers/` 下实现 `XxxChannel(BaseChannel)`，声明 `name`、`capabilities` 与 `credential_spec`，并实现 `from_credentials`
2. 在 `providers/registry.py` 登记 `ChannelSpec`（模块路径、类名、展示名）

---

## 5. 渠道启用/禁用控制

### 5.1 四层架构

| 层 | 组件 | 职责 |
|---|------|------|
| 存储层 | UserConfig DB | `enabled` 字段持久化 |
| 框架层 | Gateway + MessageBus + BaseChannel | 运行时状态管理 + 三道消息拦截防线 |
| 业务层 | channel_factory + routes.py | 启动时 DISABLED 标记 + API Toggle 端点 |
| 前端层 | ChannelsSection Switch | 可视化开关 |

### 5.2 三道防线

1. **BaseChannel._emit_inbound**：DISABLED 渠道的入站消息直接丢弃
2. **MessageBus._dispatch_loop**：DISABLED 渠道的出站消息不分发
3. **MessageBus.send_now**（含其封装 `send_tracked`）：DISABLED 渠道的直发消息被拦截并抛错

### 5.3 启动时行为

所有已绑定的渠道（含 DISABLED 和 ON_DEMAND）都会被实例化并注册到 Gateway，确保前端 Switch 始终可见。`_run_channel()` 中的跳过逻辑：

1. **DISABLED** 渠道：直接跳过 `start()`，不建立任何网络连接
2. **ON_DEMAND** 渠道（`should_auto_start()` 返回 False）：跳过 `start()`，保持 IDLE 状态直到用户通过登录 API 显式触发
3. **ON_DEMAND** 渠道（`should_auto_start()` 返回 True，即存在已持久化会话）：正常执行 `start()`，实现服务重启后自动恢复连接

---

## 6. 消息处理管道

### 6.1 入站流程

**Webhook Payload Validation**: MSTeams、Telegram、Feishu 和 DingTalk 的 webhook 入站 payload 通过 Pydantic 模型
进行结构化验证（`msteams/models.py`、`telegram/models.py`、`feishu/models.py`、`dingtalk/models.py`），
将 `dict[str, object]` 转换为强类型模型，消除手动 `isinstance` 检查，实现早期失败和自文档化。
验证失败时 log warning 并跳过，不影响服务可用性。

```
平台 Webhook/WebSocket/Polling
    ↓ [Pydantic 验证 (MSTeams/Telegram/Feishu/DingTalk)]
    ↓ [Email: 转发邮件检测与结构化解析 → metadata.is_forwarded/forwarded_from/...]
BaseChannel._emit_inbound(InboundMessage)
    ↓ [DISABLED 检查]
MessageBus 入站队列
    ↓
AgentRouter.consume()
    ├── 去重 (channel:dedup_id + TTL)
    ├── 命令检测 (/stop, /new, /compact, /topic, /agent, 审批)
    ├── Debounce 合并 (SessionGate, 300ms)
    ├── 语音转写 (transcribe_inbound, 含音频时 STT → 文本)
    ├── 策略解析 (DM/群聊策略, 身份解析, 群组启用)
    ├── Topic 路由 (thread_id → agent_id)
    ├── 标记 (reaction 👀，回合持有，与运行并行)
    ├── 副作用 (placeholder 🤔, typing + keepalive)
    ├── Agent 执行 (execute_stream + CancellationToken)
    │   ├── ProgressUpdate → edit_placeholder (进度)
    │   └── OutboundMessage → maybe_tts (语音回复) → edit_placeholder (回复)
    ├── 清理 (typing, _active_tasks 清理)
    └── 结算 (撤标记 + 完成 / 失败表情；失败时错误文本先于表情)
```

**Email 转发邮件解析**：

`_parse_email` 在 body 提取后自动检测转发邮件并结构化解析：

1. **Subject 前缀检测**：`Fwd:`、`FW:`、`转发:`、`轉發:` 触发转发标记
2. **Body 分隔符检测**：识别 Gmail/Outlook/QQ 等邮件客户端的标准转发分隔符，提取用户批注和原始邮件内容
3. **MIME message/rfc822 解析**：处理以 MIME 附件方式转发的邮件，递归解析内嵌邮件头部
4. **结构化 metadata 输出**：`is_forwarded`、`forwarded_from`、`forwarded_subject`、`forwarded_date`、`forwarded_body`

非转发邮件完全走原有路径，零影响。

### 6.2 出站流程

```
Agent/Cron/通知 → OutboundMessage
    ↓
MessageBus 出站管线（队列 publish_outbound 与直发 send_now 共用同一套路由、准备与结算）
    ├── DurableOutboundGate.save (IM 渠道，web/chat 跳过)
    ├── 路由解析 (云托管 CP egress 优先，仅纯文本；否则本地渠道；DISABLED/STOPPED/未注册 → 队列保留 obligation，send_now 直接抛错)
    ├── prepare_outbound(msg, 路由能力) = withhold_sensitive_attachments (密钥/凭据附件拦截) → downgrade_components (组件/媒体降级) → 出站风险门
    ├── [仅队列分发] 内容门：死链仅注释，不拦截（系统链接不探测）
    └── Channel.send()  (send_with_retry 指数退避，partial delivery 不重试)
        ├── render(msg, render_style) → chunks
        ├── [平台限制] 超出单次 API 上限时分 batch 多次 send（如 LINE 每请求 ≤5 条 message）
        ├── [媒体附件] safe_download_media() → SSRF 验证 → 下载 → 上传到平台
        └── 返回平台 message_id
            ├── 成功 → ack_delivery (删除磁盘队列条目) + activity.record_outbound()
            └── 失败 → DLQ + 永久失败回调 + 释放磁盘 obligation
```

进程重启时 `DurableOutboundGate.recover_into_bus` 自动重注入未送达消息；`attempting` 阶段中断恢复时前缀 i18n 提示。

**送达判定契约**：
- 渠道 `send()` 只有正常返回才算送达，任何失败必须抛 `ChannelSendError`，不得吞错返回 `None`。
- 渠道能力 `message_ids`（默认 True）声明是否回传平台消息 id：True 的渠道对含文本的消息返回 `None` 视为未确认（`DeliveryUnconfirmedError`，进入 DLQ，不重试）；纯媒体消息豁免（Slack/Telegram/MSTeams 此时合法返回 `None`）；不回传 id 的渠道声明 `message_ids=False`，`None` 即成功。声明为 False 的有 DingTalk、IRC、VoiceCall、WeChat iLink、WeChat 公众号、企业微信智能机器人、企业微信应用、Webhook。
- 部分送达：平台已接收文本但附件失败时抛 `ChannelSendError(accepted=True, failed_attachments=(…))`；总线不重试、不整条重放，仅把失败附件落 DLQ（`undelivered_part`），并向收件人发一条本地化说明（`partial_failure_note`）。`send_now` 仍向调用方抛出该异常。
- 死信重投（`outbound_failure.py`）：DLQ 记录的 `retry_count` 是已经重投的次数。重投经 `_dlq_enqueue` 回到出站队列时，在消息 metadata 的 `_dlq_replays` 上加 1；重投再失败生成的新记录据此续数，所以默认依次等 5 分钟、1 小时、6 小时各重投一次（共 3 次，`max_retries`），仍失败即为永久失败：记 `retry_count=max_retries` 并触发一次 `on_permanent_failure`，此后不再自动重投。对永久失败记录手动重试只做一次尝试，再失败会重新通知。
- Provider 发送规则（完整表见 `providers/_ARCH.md`）：先发文本再逐个发附件，一个附件失败不阻塞其余（`attempt_attachments` / `deliver_attachments`，LINE 单次请求且媒体在前）；失败汇总为一次 `ChannelSendError.for_attachments`，已有内容送达则 `accepted=True` 并具名 `failed_attachments`，否则按失败性质决定重试。仅"重试不可能改变结果"的失败判永久（类型不支持、本地文件缺失或为空、无可用来源、平台校验拒绝；`ChannelSendError.from_http_status` 对 4xx 同理），URL 下载失败与网络错误按临时失败重试。附件不得静默丢弃；永久失败由总线剥离媒体并发本地化说明。`tests/channels/providers/test_send_contract.py` 以 AST 守卫 `message_ids` 声明与 `send()` 内不吞错。
- 多段文本：逐段单独成请求的 Provider 经 `deliver_chunks` 投递，首段失败由总线重试整条，后续段单独重试，仍失败则以 `ChannelSendError.for_text_chunks`（`accepted=True`）上报部分送达，已送达的段不会被重发；`tests/channels/providers/test_chunk_delivery_contract.py` 要求渲染出多段的 Provider 文件调用该函数（渲染与投递分在同包两个文件时，改由登记在测试 `_HANDED_TO_DELIVERY_FILE` 里的投递文件调用，如 QQ 的 `reply.py`），并禁止在遍历渲染或分片结果的循环里 `await`（不得另写手写投递路径），各发送路径的行为由 Provider 自己的投递测试固定。
- 渲染出口：`renderer._format` 在把文本交给各渠道转换器之前清洗一次（`text_utils.scrub_unsendable_chars`）：去掉 NUL（转换器用它分隔代码块占位符），相邻的高、低代理码点合成它们编码的字符，落单的代理码点换成 U+FFFD；落单的代理码点编码不成 UTF-8 或 UTF-16，会让按字节或按 UTF-16 度量长度的分片代码（Telegram、飞书）抛 `UnicodeEncodeError`。占位符策略在渲染之前度量回复，`utf16_len` 对代理码点同样容错。Telegram 富文本分片 `split_markdown_rich` 不产生纯空白段，空文本得到空列表，`_try_send_rich` 无段可发时返回 `None`，调用方走 HTML 路径；Slack 的 `md_to_slack_mrkdwn` 按 CommonMark 读围栏（3 到 10 个反引号开启，不短于开启长度的裸反引号行关闭，波浪线围栏不当作代码块），围栏内的文本原样保留。
- 已知局限：多段文本在后段失败时，其后的附件不再发送且不在错误中具名；WhatsApp 桥接对媒体无送达回执，仅能确认已交给桥接进程。
- `send_now` 是严格直发：成功返回平台 id（无 id 渠道返回 `None`），失败先按队列同一套规则结算（DLQ、永久失败回调、释放 obligation）再抛错；`send_tracked` 是其宽松封装（失败返回 `None`），用于只需要消息 id 的场景（如审批消息后续编辑）。cron、btw、目标终态通知、出站通知均走 `send_now`；cron 投递还会把产出里提到的工作区文件作为附件一并发出并附网页接力按钮（`core/cron/adapters/channel_deliverables.py`，纯文本路由降级为说明与链接）。
- 临时附件所有权：`MediaAttachment.ephemeral=True` 标记为送达而生成的临时文件（截图、压缩图、TTS 音频）；交给总线后由总线在终态统一删除，生产方不得先删。删除时机：送达 ack 之后；部分送达时删除已送达者、保留失败者；被能力降级或被路由丢弃的附件；无磁盘记录可重放的丢弃（队列满、渠道不可用且无 durable 记录，`DurableOutboundGate.retains`）。其余失败路径保留文件，供 DLQ 手动重试引用。仅删除系统临时目录内的文件（`discard_ephemeral_media`）。
- 占位符编辑（`MessageEffects.edit_placeholder`）与普通出站同样先 `prepare_outbound`；回复只渲染一次，之后每个分片都用 `mark_rendered` 标记为「已渲染」（首片交给 `edit_placeholder_message`，其余经总线发出），`render()` 对带标记的消息原样返回其文本，所以渠道再调一次 `render()` 也不会把工具摘要、来源、标题再加一遍；编辑带首片正文，声明 `buttons` 的渠道（Slack、Telegram、飞书、Teams）把回复的按钮一并放进这次编辑（Slack 的 blocks、Telegram 的行内键盘、飞书的卡片、Teams 的 Adaptive Card），其余渠道的按钮已被 `prepare_outbound` 降成正文里的文字；附件随后以纯媒体消息经总线发送（带重试、持久化与部分送达处理），额外文本分片不携带附件/按钮；编辑失败（渠道抛出 `ChannelSendError`；声明 `capabilities.edit` 的渠道不得吞掉失败）时整条回复（含附件）改走正常发布，占位消息清理时先尝试编辑、失败再删除。


**出站媒体 SSRF 防护**：`MediaAttachment.url` 可能来自 Agent 生成内容（受 prompt injection 影响），
所有出站媒体下载通过 `channels.media.MediaDownloader` 执行（内置 `SSRFValidator`），
集成 `core.security.guards.ssrf.async_validate_url_for_ssrf`（scheme 白名单 + hostname 黑名单 + DNS 解析 + IP 网络黑名单）。
URL 指向的主机（及其重定向目标）对渠道而言都是陌生主机，渠道自己的 API 凭据不得发往那里：下载器拒绝带默认请求头的注入客户端（构造时 `ValueError`，只报请求头名、不报值），Slack、Mattermost、Zalo 的客户端带令牌，所以让下载器自建客户端；仍传入客户端的 Provider 由 `tests/architecture/test_media_downloader_client_injection.py` 限定。重定向的每一跳按前一跳判断，离开原来源的一跳只带无凭据头（`strip_sensitive_headers_on_redirect`），不论凭据头叫什么名字。

**出站敏感附件闸**：附件来源（交付物扫描、工具产物、Agent 回复）都不检查文件是什么，IM 聊天又没有确认环节，所以 `prepare_outbound` 的第一步 `withhold_sensitive_attachments`（`core/outbound_attachment_guard.py`）拒发密钥/凭据类本地文件：复用 harness `is_sensitive_file`（大小写不敏感、fail-closed），同时检查符号链接目标；`.key` 仅在文件是 ZIP（Keynote）时放行；系统生成的 `ephemeral` 临时文件与 URL 附件不检查。被拦附件从消息中移除，正文追加本地化说明（`attachment_withheld_note`，中英两语），WARNING 日志只记录文件名。它是安全带而非分类器：按文件名匹配，改名后的密钥会漏过；`config.json`、`*.db` 等误伤按 fail-closed 接受。闸在能力降级之前，收件人看到的是真实原因而非"不支持附件"。

**网页接力按钮（「在网页继续」）**：非 web 渠道的回复在送出前由路由器的投递段（`RouterDeliveryMixin._deliver_agent_result` → `_attach_web_handoff`）追加一个 `web:continue_chat` 链接按钮，指向这条回复所属的聊天（`{公网地址}/{聊天 id}`；公网地址取自 `resolve_public_link_base()`，在线隧道优先，其次公网 Ingress，两者都没有就不挂按钮；挂载出错只记 DEBUG，不阻塞回复）。聊天 id 只认回复自己带的 `metadata[METADATA_STORED_CHAT_KEY]`（`types/session.py`）：只有回合知道它跑在哪个会话（别名路由到的智能体、续跑审批所属的会话），路由器不推断。写入方是产出回复的一方：执行器的流式回复（`execute_finalize`）、回合有了聊天之后的失败回复（`execute_errors.in_stored_chat`）、没有消息问起的跟进回复（`deliver_followup`；唤醒回合的回复经 `ChannelWakeReplyReturner` 走它，回合先落库再交出回复，落库出错只记日志，回复照常送出，按钮仍指向该唤醒回合的聊天）。FAQ 命中的回答与回合在有聊天之前就失败的回复没有聊天可指，不带按钮，入站消息只决定按钮的语言。按钮与其他组件一样经 `prepare_outbound`：渠道不支持按钮就降成正文里的文字链接（记为系统链接，见 §3.3 与 §7.5），正文被朗读的语音通话渠道（`spoken`）则整个省略，不把链接念给来电者；占位消息被替换时按钮随编辑一起送出（见上文占位符编辑）。不经路由器的发送方——`/btw` 后台任务完成通知（`btw_notifier`）、目标终态通知（`goal_terminal_notifier`）、cron 交付物（`channel_deliverables`）——各自调用同一个 `resolve_web_handoff_components` 挂按钮。

### 6.3 流式输出

```
AgentExecutor.execute_stream()
    ↓ StreamingText events
StreamCoordinator
    ├── BlockChunker (代码块感知分块)
    ├── IncrementalEditor (变化追踪，最小化编辑)
    ├── AdaptiveThrottler (自适应节流，平衡延迟与 API 调用)
    ├── ProgressEstimator (进度估算，±30% 误差)
    └── GracefulDegradation (失败渐进减速，非完全停止)
        ↓
    edit_placeholder(chunk)
        ↓
    最终 edit_placeholder(full_reply，正文与按钮；附件随后以纯媒体消息送出)
```

---

## 7. 可靠性设计

### 7.1 错误隔离

- 每个渠道运行在独立 asyncio.Task 中，单个渠道崩溃不影响其他
- `create_all_channels()` 中单个渠道实例化失败时跳过
- EventEmitter 监听器异常自动捕获和隔离

### 7.2 自动重连

`reconnect_loop` 提供统一的指数退避重连：
- 默认初始退避 1s，最大 60s（各渠道可自定义）
- 适用于长连接/轮询渠道（Slack, DingTalk, QQ, Mattermost, IRC, Signal, Matrix, Email）

### 7.3 速率限制

- **出站**：`TokenBucket` per-channel 速率限制，防平台封禁
- **入站**：`InboundRateLimiter` per-IP/per-endpoint Token Bucket，防 DoS 攻击（框架提供内存实现，业务层可注入 Redis 实现）
- **重试**：`RetryConfig` + `send_with_retry` 指数退避；未被 Provider 翻译的原始传输错误按类型重试（`OSError`、`TimeoutError`、`httpx.ConnectError`），`httpx` 的读、写、连接超时不重试：前两者的请求可能已被平台收下，重发会让收件人看到两遍；Provider 自己把传输错误包成 `ChannelSendError` 时写 `raise ChannelSendError(...) from exc`，`ChannelSendError.retriable` 读取 `__cause__` 判（请求没发出去才可重试，等答复时的超时、重置、协议错误不重试；带附件的汇总同样不重发这类失败）
- **会话级**：`SessionRateLimiter` 单 session 60 次/分钟上限，防异常循环

### 7.4 健康检查

- Gateway 60s 周期调用 `channel.health_check()`
- `ChannelHealth` 追踪连续成功/失败次数
- `collect_issues()` 结构化诊断（kind/severity/message/fix）；缺 SDK 依赖为 ERROR + `uv sync --extra …`；WeChat 语音 SILK 解码缺 pilk 为 WARNING + `uv sync --extra wechat-silk`（不阻塞启用，Settings 可一键安装）
- `POST /channels/manage/{name}/install-dependencies` 在 server venv 内 lazy-install（harness `runtime.deps.lazy_deps`：`platform.discord` / `platform.feishu` / `platform.matrix` / `platform.wechat-silk`），成功后 **hot-register** 到 Gateway（无需重启进程）；响应 `registered: false` 表示 pip 成功但频道未上 bus（需配凭证或重启）
- Edge TTS（`voice-tts` extra，GPL-3.0）通过 `uv sync --extra voice-tts` 安装；Desktop PyInstaller 打包 **排除** GPL extras（`voice-tts` / `wechat-silk`）；Settings → Voice 会提示可用性，`GET /health/info` 返回 `edge_tts_available`（按包是否已安装判定，不导入）；Web 朗读 API 失败时前端 toast 提示
- 本地 STT（`local-stt` extra）通过 `uv sync --extra local-stt` 安装 faster-whisper；`GET /health/info` 返回 `local_stt_available`（按包是否已安装判定，不导入）；`POST /stt/transcribe` 与 WebSocket STT 在 local provider 未安装时返回 install hint（HTTP 503 / WS error JSON）；Web 聊天 `useSpeechInput` 503/WS 错误 toast（Settings 横幅 + 录音失败提示）
- `GET /channels/manage/status` 对未进 bus 的 SDK 频道返回 `status: unavailable` + `DEPENDENCY` issue（`registry.probe_sdk_channel_issues`），Settings 可一键安装
- `PATCH …/toggle` 启用前 **先** `ensure_channel_dependencies_ready`（仅 ERROR 级 SDK 依赖会阻塞/自动安装；WARNING 级可选能力依赖需用户在 Settings 手动安装）
- 可选 extra：`channels-sdk`（discord-py + lark-oapi）、`matrix`、`matrix-e2ee`、`wechat-silk`（pilk，GPLv3 SILK→WAV）、`wechat-formatter`（markdown+pygments，MIT，prebuilt `wechat-article-formatter` skill）、`voice-tts`（edge-tts）、`local-stt`（faster-whisper）；官方 Docker 镜像 `--all-extras` 含上述 optional；Desktop 商业包不含 GPL extras
- **WeChat Official 草稿（HITL）**：`GET /channels/manage/wechat-official/egress-ip`（沙箱同源出口 IP 探测，Settings 复制/刷新）；`POST /channels/manage/wechat-official/draft`（`htmlPath` + `title` + **author（必填 ≤8）** + 可选 `digest`/`coverPath` → WebUI `WeChatDraftPanel` 默认 author=Agent 名、文内首图封面预填 + workspace 图片 suggest → `relative_to` 路径校验 + workspace 未知 fail-closed → **推送前合规 scan（title + resolved digest + HTML 可见正文，script/style/pre/code 排除；高危 422 hits、非高危 200 complianceWarnings）** → formatter 块级 inline style + inline 图先于 thumb + **draft content 为 body 片段并内嵌 style** → uploadimg + draft/add；微信 API transient retry + locale-aware 502 提示）；Composer 检测 `mp.weixin.qq.com/s/` → skill 挂载引导 banner；凭证键 `wechatOfficialCredentials`；与 personal `wechat` iLink 独立；Agent 不持 draft tool

### 7.5 出站持久化（Durable Outbound Gate）

- IM 渠道（非 web/chat/silent）在 `MessageBus.publish_outbound` 前写入 harness `delivery-queue` 磁盘
- 发送成功 `ack_delivery`；永久失败移交 DLQ 后 ack 磁盘条目
- 进程重启 `recover_into_bus` 重注入内存队列；dispatch 空闲时亦自动 recover（QueueFull 后无需重启）；`attempting` 中断恢复带 i18n 前缀
- 渠道 DISABLED / STOPPED 或未注册（非 CP egress）时 **保留** 磁盘 obligation（不 ack）；`enable_channel` 触发 recover
- 空闲 recover 只重注入**当前可投递**的记录（`OutboundPublisher.can_deliver`，与路由解析同源）：渠道未注册/禁用/停止时记录留在磁盘，恢复在 `enable_channel`/重启时进行。否则重注入的记录只会被分发循环再次释放，空闲轮询每轮重注入同一记录形成约 1Hz 空转并反复刷 WARNING
- 队列分发对每条消息单独隔离（`_dispatch_one`）：准备阶段（路由解析、内容门、限速）抛出时把该条 **结算为失败**（ack 磁盘条目 + DLQ + 永久失败回调，正文保留供手动重试），而不是仅释放 obligation——释放会让磁盘条目留在 pending，空闲 recover 每轮重注入同一毒消息形成空转
- 出站内容门 `probe_url` **永不抛出**（除取消）：被 HTTP 客户端拒绝的 URL（如 `httpx.InvalidURL`、`StreamError`，均非 `RequestError` 子类）一律落为不可达，绝不中断消息投递
- 出站内容门不探测系统自己的链接：降级写进正文的链接按钮的链接记在 `metadata[METADATA_SYSTEM_LINKS_KEY]`（§3.3），`check_message` 从正文提取链接后先去掉这些再探测，所以它们不会被标成死链；回复自己引用的链接照常探测，旁边有系统链接也一样（`tests/channels/test_outbound_gate.py` 与 `test_outbound_system_link_dispatch.py` 守住）
- 分发循环与网关健康循环经 `spawn_observed_task` 创建（崩溃留带堆栈的 ERROR），网关按指数退避重启已死的分发循环（同 router 自愈）；健康巡检迭代渠道字典的**快照**，凭据热替换不会中断整轮
- `ChannelHealth.consecutive_failures` 累计到 2 次后，ERROR / DEGRADED 渠道由网关重启：这个计数由渠道自己在 `health_check` 里记失败（网关对已经记过的那次检查不再重复记，没记的才补记），出站发送失败也计入同一个计数；每个渠道有自己的退避窗口（随连续失败次数从 5 秒翻倍到 300 秒并带抖动），窗口在发出重启时开启，渠道恢复健康、被移除或被重载后清除；IDLE 渠道（未配置或按需启动）不重启，STOPPED / DISABLED 不巡检
- 网关停止渠道（健康重启、`disable_channel`、`remove_channel`、`reload_channel`、关闭网关）一律经 `stop_channel`：最多等 10 秒，超时或出错只记 WARNING 并继续后续步骤；`stop()` 对平台的请求在丢包网络里要等满客户端超时（Telegram 的 `stop()` 会清草稿、删命令，每次请求最多等 30 秒），不设上限会拖住整条巡检（其余渠道、router、分发循环）、凭据保存与关闭；被放弃的 `stop()` 停在原地，之后的步骤不会执行，所以渠道的 `stop()` 先释放自己的任务与连接并置为 STOPPED，网络善后（清草稿、结算流式卡片、删命令）放最后（`BaseChannel.stop` 的契约；Telegram、钉钉、飞书由 `tests/channels/providers/test_stop_releases_connection_contract.py` 守住）
- Discord 的语音离开要等网关确认（discord.py 每个语音连接最多等 30 秒，等待期间吞掉取消），所以 `stop()` 把离开放进单独的任务，最多等 4 秒，超时后取消它、不再等，把没离开完的语音连接直接摘除，再 `client.close()` 并结束网关会话；各公会并发离开（`VoiceManager.leave_all`），一个公会卡住不挡其余（`tests/channels/providers/discord/test_discord_stop_voice.py` 守住）
- Discord 的语音管理器与网关客户端同寿命：同一个客户端上重复的 READY 沿用它，新建客户端时丢掉上一个，再次加入时先释放 discord.py 已摘掉的旧会话、重连中的旧会话原样保留（`test_discord_voice_manager_lifetime.py`、`voice/test_join_stale_state.py` 守住）
- Discord 语音跟随的对账循环按 REST 补收错过的网关事件，每 10–13 秒轮询一遍各公会：跟随用户在语音频道里，就加入并像事件加入那样记录（之后错过的离开也补得上）；每个跟随用户都被确认不在（没有语音状态、没有频道、或在不允许的频道）才丢掉过期的记录，并与离开事件一样走接力或离开（公会级的「是否离开」检查照常问）；HTTP 错误、舞台频道、缓存里没有的频道这类没有确认的答案不改任何状态，轮询期间跟随用户换了频道（事件比答案新）则这一轮的答案全部作废，静音、推流这类不换频道的状态变化不算；有跟随状态（公会标志在，或记录里有这个公会）的公会里，REST 轮询答不出来（403、5xx 这类 HTTP 错误）时，每个公会和用户每 10 分钟记一条 WARNING，因为该公会的过期记录在它答复之前补不回来，其它公会与窗口内的重复只记 DEBUG；每次丢掉过期记录记一条以 `Reconciliation:` 开头的 INFO（默认日志级别是 WARNING，这条 INFO 要把级别开到 INFO 才看得到）；某个公会这一轮出错（REST 轮询遇到网络错误、加入抛错）只记 WARNING（带公会号与异常，不带堆栈）并留给下一轮，不结束循环、不跳过后面的公会，落在一轮里的取消仍会结束任务；已结束的对账任务在下次启动时重新拉起（`voice/test_follow_reconcile.py`、`voice/test_follow_presence.py` 守住）
- Discord 适配器的入站只填 `sender_id`，不预置 `user_id`（私聊、语音转写因此按 DM 策略与配对解析，未配对者不进入回合，`test_discord_sender_identity.py` 守住）
- Discord 的 `/voice` 命令不经入站管道，命令先应答（defer）再按调用者在该频道发消息时的访问策略判定（`BaseChannel.is_sender_admitted` → 总线 → 路由器的发送者准入，公会里所有者与已启用群聊的成员放行，群聊未启用或群聊策略为 DISABLED 则拒绝；拒绝时只给调用者回一条仅其可见的提示并记带频道的 WARNING，判定未接线同样拒绝；除只读的 `status` 外（`join`、`leave`，未列为只读的动作同样）准入之后还要所有者（`BaseChannel.is_sender_owner` → 总线 → 路由器的所有者判定，即系统命令用的那一个：有效的管理员配对或控制面转发，出错拒绝），被准入的非所有者收到专用提示、不加入不离开，`status` 按准入放行；`test_discord_voice_command_admission.py`、`tests/channels/core/test_sender_gate.py` 与 `routing/test_router_sender_gate.py` 守住）
- Discord `/voice` 命令的全部回复（无权限、仅所有者、语音未启用、仅限服务器、需指定频道、加入成功与失败、离开、状态）取自渠道目录的 `voice_*`，按 Discord 报告的调用者语言渲染（`en-US` / `en-GB` 为英文，`zh-CN` 与 `zh-TW` 为中文，其余回退英文）；没有会话时 `leave` 回复不在语音频道而不调用离开；加入另一语音频道的会话时，只有 VoiceClient 事后连接在目标频道才算加入（discord.py 的移动超时只记日志、正常返回），否则回复加入失败且会话与文字频道绑定不变；`test_discord_voice_command_replies.py` 与 `voice/test_join_move_outcome.py` 守住
- 语音说话人在转写之前先过同一判定（私聊口径，已配对者），被拒绝者的音频不进语音转写（`voice/test_speaker_gate.py` 守住）
- `channel.send` / CP egress 未证明送达（渠道声明回传 id 却返回 `None`、CP 无 `message_id`）时 **不得 ack**：队列分发与 `send_now` 一律结算为失败（DLQ + 永久失败回调 + 释放磁盘条目），`send_now` 另向调用方抛错
- `GET /api/v1/health/liveness` 暴露 `pendingOutboundCount` 供运维观测
- 与 `delivery_notify_ledger` 职责分离：后者仅 permanent-failure toast 去重
- 云托管 CP egress：`cp_egress_client` 仅在 CP 返回 `message_id` 时视为成功

---

## 8. 渠道覆盖

| 渠道 | 协议 | 入站 | 出站 | 流式 | 组件 | 诊断 |
|------|------|:----:|:----:|:----:|:----:|:----:|
| Telegram | Bot API (polling/webhook) | ✅ | ✅ | ✅ | ✅ | ✅ |
| Discord | Gateway WebSocket + REST | ✅ | ✅ | ✅ | ⬇️ | ✅ |
| WhatsApp | Baileys Node.js bridge | ✅ | ✅ | ✅ | ⬇️ | ✅ |
| Slack | Events API + Socket Mode | ✅ | ✅ | ✅ | ✅ | ✅ |
| Feishu/Lark | Webhook + Open API | ✅ | ✅ | ✅ | ✅ | ✅ |
| WeChat | iLink HTTP long-poll | ✅ | ✅ | ✅ | ⬇️ | ✅ |
| WeChat Official | Official Account XML callback | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| WeCom | Webhook + AES-CBC | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| MSTeams | Bot Framework REST | ✅ | ✅ | ✅ | ✅ | ✅ |
| Matrix | /sync long-polling | ✅ | ✅ | ✅ | ⬇️ | ✅ |
| DingTalk | Stream API WebSocket | ✅ | ✅ | ✅ | ⬇️ | ✅ |
| QQ | WebSocket + REST | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| GoogleChat | Webhook + Chat API v1 | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| Signal | REST API polling | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| LINE | Webhook + Messaging API | ✅ | ✅ | ⬇️ | ✅ | ✅ |
| IRC | Raw TCP + SSL/TLS | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| Email | IMAP polling + SMTP | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| Voice | Twilio ConversationRelay | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| SMS | Twilio REST + Webhook | ✅ | ✅ | — | ⬇️ | ✅ |
| Zalo | Webhook + OA API | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| Mattermost | WebSocket + REST v4 | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| iMessage | BlueBubbles Webhook | ✅ | ✅ | ⬇️ | ⬇️ | ✅ |
| Webhook | HTTP POST | — | ✅ | — | — | — |
| Chat | 内存队列 | ✅ | ✅ | ✅ | ✅ | — |

> ✅ = 原生支持, ⬇️ = 自动降级为文本；Voice 的文本被朗读（`spoken`），降级不写任何链接：链接按钮整个省略，媒体只留「未发送附件」提示

---

## 9. Custom Channel HTTP Routes Registration

### 9.1 架构设计

Framework 提供 Protocol-based 路由注册机制，实现框架独立性（不绑定特定 Web 框架；开箱即用实现为 FastAPI）。

**核心组件**：

1. **protocols/route_registrar.py**
   - `RouteRegistrar` Protocol：框架无关的路由注册接口
   - `RouteDefinition` / `RouteMetadata` / `RouteSecurityPolicy`：路由定义和元数据
   - `GenericRequest` / `GenericResponse` Protocols：框架无关的请求/响应接口
   - `HttpMethod` Enum：HTTP方法枚举

2. **protocols/adapters.py**
   - `RequestAdapter[TRequest]` Protocol：将框架特定请求转换为GenericRequest
   - `ResponseAdapter[TResponse]` Protocol：将GenericResponse转换为框架特定响应

3. **core/provider_hooks.py**
   - `BaseChannel.register_routes(registrar)` 可选方法：Channel声明自己的HTTP端点
   - `BaseChannel._get_route_prefix()` 默认实现：返回 `channels/{channel_name}/`

4. **testing/route_testing.py**
   - `MockRouteRegistrar`：测试用Mock实现
   - `RouteDefinitionValidator`：路由定义验证工具

### 9.2 设计原则

1. **框架独立性**：Protocol 抽象，不绑定特定 Web 框架
2. **Channel自治**：Channel定义自己的HTTP端点（webhooks、login、status）
3. **安全优先**：路径前缀强制、白名单、自动应用middleware
4. **类型安全**：完整的类型标注和适配器
5. **可测试性**：提供MockRouteRegistrar用于单元测试

### 9.3 使用示例

```python
from app.channels.protocols import (
    HttpMethod,
    RouteMetadata,
    RouteRegistrar,
)
from app.channels.core import BaseChannel
from app.channels.core.rate_limit import RateLimitConfig


class TelegramChannel(BaseChannel):
    def register_routes(self, registrar: object) -> None:
        if not isinstance(registrar, RouteRegistrar):
            return

        registrar.add_route(
            HttpMethod.POST,
            "webhook",
            self._handle_webhook,
            RouteMetadata(
                description="Receive Telegram webhook updates",
                requires_auth=False,
                rate_limit_policy=RateLimitConfig(max_requests=60, window_seconds=60),
            ),
        )
```

### 9.4 Framework 提供的开箱即用实现

**Framework 层已提供 FastAPI 实现**（位于 `implementations/fastapi/`）：

1. **FastAPIRouteRegistrar**: FastAPI 的 `RouteRegistrar` 实现
2. **FastAPIRequestAdapter / FastAPIResponseAdapter**: Request/Response 适配器
3. **ChannelRouteRegistry**: 路由收集和注册逻辑
4. **安全策略执行**: 路径前缀、白名单、middleware 自动应用

**依赖**:
channels 框架已内置于 `myrm-agent-server/app/channels/`，FastAPI 集成由 `app.channels.implementations.fastapi` 提供。

**业务层使用示例**:

FastAPI:
```python
from app.channels.implementations.fastapi import (
    ChannelRouteRegistry,
)
from fastapi import Depends, FastAPI


# 业务层实现：提供当前用户 ID 的依赖函数
def get_current_user_id() -> str: ...


app = FastAPI()
registry = ChannelRouteRegistry(
    channel_gateway,
    auth_dependency=Depends(get_current_user_id),
)
registry.register_all(app)
```

**已实现的框架**：FastAPI（可选依赖 `[fastapi]`）。其他 Web 框架可自行实现 `RouteRegistrar` / 适配器并注入。

### 9.5 Rate Limiting架构说明

**Agent-in-Sandbox架构下的Rate Limiting策略**：

#### 默认策略

| 层级 | Rate Limiting实现 | 架构原理 |
|------|------------------|---------|
| **渠道框架层** | `RateLimiterProtocol` + `NoOpRateLimiter` / `InMemoryRateLimiter` | 提供Protocol抽象和开箱即用实现 |
| **业务层（server）** | `NoOpRateLimiter`（默认注入） | Agent-in-Sandbox单用户环境，无需限流 |

#### 为什么Server层默认使用NoOpRateLimiter？

**Agent-in-Sandbox架构特点**：
- 每个用户独立sandbox
- 每个sandbox运行独立Server实例（单用户环境）
- Server层rate limiting对单个用户没有意义

#### RouteMetadata.rate_limit_policy的用途

1. **声明rate limiting策略**：类似OpenAPI spec中的rate limit声明，用于API文档
2. **业务层依赖注入**：业务层根据部署模式选择合适的RateLimiterProtocol实现：
   - Agent-in-Sandbox（默认）：`NoOpRateLimiter`
   - 多用户Server：`InMemoryRateLimiter`或自定义Redis实现

#### RateLimiterProtocol实现

**框架层提供**：
- `RateLimiterProtocol`：抽象接口（`check_limit`方法）
- `NoOpRateLimiter`：不执行限流（Agent-in-Sandbox默认）
- `InMemoryRateLimiter`：内存sliding window算法（单实例开发环境）

**业务层可选**：
- 自定义Redis实现（分布式多实例场景）

### 9.6 收益

- ✅ 框架可移植性：Protocol 抽象 + FastAPI 开箱即用实现
- ✅ Channel自包含：逻辑+HTTP端点在一起
- ✅ 新增渠道零侵入：不需要修改业务层routes.py
- ✅ 类型安全：编译时检查路径冲突
- ✅ 安全性：自动应用安全策略和middleware

---

## 10. External Channel Async Login

### 10.1 概述

**AsyncLoginProtocol** 提供统一的异步登录协议，支持多种外部渠道认证方式（QR扫码、OAuth2、API Token等），实现类型安全、事件驱动、Protocol抽象的登录系统。

### 10.2 架构层级

| 层级 | 组件 | 职责 |
|------|------|------|
| **框架层** | `AsyncLoginProtocol` | Protocol定义（`start_login()`, `cancel_login()`） |
| | `LoginMethod` / `LoginStatus` / `LoginState` / `LoginEvent` | 类型安全的枚举和dataclass |
| | `QRCodeLoginHelper` | 封装QR登录逻辑（fetch、poll、auto-refresh） |
| | `OAuth2LoginHelper` | 封装OAuth2 authorization code flow |
| | `BaseChannel` | 集成AsyncLoginProtocol接口（`supported_login_methods`、`handle_oauth2_callback()`） |
| | **`storage/`模块** | `LoginSessionStoreProtocol`+`InMemorySessionStore`+`CredentialsStore`（开箱即用） |
| **业务层（Server）** | RESTful API | `/api/channels/login/*` endpoints（已注册） |
| | SSE Stream | Server-Sent Events实时状态推送 |
| | Session清理 | 自动清理过期session（每5分钟） |
| **业务层（Frontend）** | Settings 渠道 Section | `settings/sections/integration/channels/*ConfigCard.tsx` — 各 Provider QR/OAuth/配对 UI |
| | API服务层 | `channels.ts` API调用封装 |
| | TypeScript类型 | 完整类型定义（100%匹配后端） |

### 10.3 Login Methods

支持的登录方式：

| Method | 描述 | 使用场景 | Helper |
|--------|------|---------|--------|
| `QR_CODE` | 二维码扫描 | WeChat、企微个人号、WhatsApp | `QRCodeLoginHelper`（WhatsApp 的 QR 由 Baileys 桥接事件推送，自行驱动，见 `providers/whatsapp/login.py`） |
| `OAUTH2` | OAuth2授权码流程 | Google Chat、Slack | `OAuth2LoginHelper` |
| `API_TOKEN` | API Token输入 | Telegram Bot、Discord Bot、GitHub（个人访问令牌） | 手动实现 |
| `PASSWORD` | 用户名密码 | SMTP、IMAP、内部系统 | 手动实现 |
| `SSO` | Single Sign-On | 企业集成 | 手动实现 |

### 10.4 State Machine

Login状态机流转：

```
IDLE → GENERATING → WAITING_USER_ACTION → VALIDATING → SUCCESS
                                         ↓
                                      TIMEOUT / FAILED / CANCELLED
```

| Status | 描述 | 前端UI |
|--------|------|--------|
| `IDLE` | 初始状态 | - |
| `GENERATING` | 生成QR码/OAuth URL | 加载动画 |
| `WAITING_USER_ACTION` | 等待用户扫码/授权 | 显示QR码/打开OAuth窗口 |
| `VALIDATING` | 验证凭证 | 加载动画 |
| `SUCCESS` | 登录成功 | 成功提示 + 关闭弹窗 |
| `FAILED` | 登录失败 | 错误提示 + 重试按钮 |
| `TIMEOUT` | 登录超时 | 超时提示 + 重试按钮 |
| `CANCELLED` | 用户取消 | 关闭弹窗 |

### 10.5 框架层实现

#### AsyncLoginProtocol定义

```python
@runtime_checkable
class AsyncLoginProtocol(Protocol):
    @property
    def supported_login_methods(self) -> list[LoginMethod]: ...

    async def start_login(
        self,
        method: LoginMethod,
        *,
        timeout: float = 300.0,
        callback_url: str | None = None,
    ) -> AsyncIterator[LoginEvent]: ...

    async def cancel_login(self) -> None: ...

    async def handle_oauth2_callback(
        self,
        code: str | None,
        state: str,
        error: str | None = None,
    ) -> None: ...
```

#### BaseChannel集成

```python
class WeChatILinkChannel(BaseChannel):
    supported_login_methods = [LoginMethod.QR_CODE]

    async def start_login(
        self,
        method: object,
        *,
        timeout: float = 300.0,
        callback_url: str | None = None,
    ) -> AsyncIterator[LoginEvent]:
        if method != LoginMethod.QR_CODE:
            raise ValueError("Only QR_CODE supported")

        helper = QRCodeLoginHelper(
            fetch_qr_fn=self._fetch_qr_code,
            poll_status_fn=self._poll_qr_status,
        )
        async for event in helper.run(timeout, self.name):
            yield event
```

#### Helper Classes

**QRCodeLoginHelper**：
- 封装QR码fetch、poll、auto-refresh逻辑
- 自动处理过期刷新（max_refresh=3）
- 支持取消（`cancel()`）

**OAuth2LoginHelper**：
- 生成authorization URL（含CSRF state）
- 等待callback（`handle_callback()`），使用 `secrets.compare_digest` 验证 CSRF state
- Token exchange
- CSRF state 不匹配时拒绝回调并报错

### 10.6 业务层实现

#### API Endpoints

| Method | Path | 功能 |
|--------|------|------|
| `GET` | `/api/channels` | 列出支持登录的channels |
| `POST` | `/api/channels/{id}/login/start` | 开始登录流程 |
| `GET` | `/api/channels/login/{session_id}/stream` | SSE状态流 |
| `DELETE` | `/api/channels/login/{session_id}` | 取消登录 |
| `GET` | `/api/channels/{id}/login/oauth2/callback` | OAuth2回调 |

#### 数据流

```
Frontend → POST /start → Server → channel.start_login()
                         ↓
Frontend ← SSE stream ← AsyncIterator[LoginEvent]
                         ↓
                   LoginEvent.credentials
                         ↓
                  CredentialsStore.save()
```

#### Storage架构

**框架层（开箱即用）**：
- `LoginSessionStoreProtocol` + `InMemorySessionStore`（临时会话）
- `CredentialsStore`（AES-256加密文件存储，单用户sandbox）

宿主可以注入自己的 `LoginSessionStoreProtocol` 实现（例如多实例部署用的共享存储）；框架不自带这类实现。

#### 默认部署

Agent-in-Sandbox（Local/Tauri）：`InMemorySessionStore` 保存临时会话，`CredentialsStore` 把凭证以 AES-256 加密写入状态目录下的 `credentials.json`。

### 10.7 安全性

1. **CSRF防护**：OAuth2使用 `secrets.token_urlsafe(32)` 生成 state token，callback 时通过 `secrets.compare_digest` 定时比较验证（防时序攻击）
2. **加密存储**：Credentials使用AES-256加密（PBKDF2派生密钥）
3. **Session TTL**：Login session默认5分钟过期
4. **HTTPS Only**：生产环境强制HTTPS（OAuth2 callback必须）

### 10.8 前端实现

#### 技术栈

- **框架**：React 19 + TypeScript（Vite 静态 SPA）
- **UI库**：Tailwind CSS + 项目组件库（Radix 原语）
- **国际化**：use-intl
- **实时通信**：EventSource (SSE)
- **状态管理**：React useState hooks

#### 组件架构

渠道登录与配置 UI 在 **Settings → 通信** 域，按 Provider 拆分配置卡（非统一 Dialog）：

| 路径 | 职责 |
|------|------|
| `myrm-agent-frontend/src/components/features/settings/sections/integration/channels/ChannelsSection.tsx` | 渠道总览、依赖安装、聚合各 Provider 卡 |
| `.../FeishuConfigCard.tsx` | 飞书 QR 注册（`/channels/manage/feishu/qr-register`） |
| `.../WeChatConfigCard.tsx` | 微信登录触发 |
| `.../TelegramConfigCard.tsx` 等 | 各平台 Token/OAuth/配对 |

详见 monorepo 内 `myrm-agent-frontend/src/components/features/settings/sections/integration/channels/_ARCH.md`。

**核心能力**（分布在各 ConfigCard 内）：
1. Provider 专属 QR / OAuth / Token 表单
2. SSE 或轮询订阅登录状态（如 Feishu QR poll）
3. 连接状态 Badge、配对管理（`PairingManager.tsx`）
4. 国际化：`locales/*.json` 中 `settings.channels.*` 键

#### API服务层

**channels.ts** (`myrm-agent-frontend/src/services/channels.ts`，对 `services/channels/` 下各分片的再导出；登录相关在 `login.ts`)：

- `startLogin()`: 启动登录流程
- `subscribeLoginStream()`: 订阅SSE状态流
- `cancelLogin()`: 取消登录

#### 类型定义

**channels.ts** (`myrm-agent-frontend/src/types/channels.ts`)：

完整TypeScript类型，与后端AsyncLoginProtocol 100%匹配：
- `LoginMethod` / `LoginStatus` Enums
- `LoginState` / `LoginEvent` / `ChannelInfo` Interfaces
- `StartLoginResponse` Response模型

#### 国际化支持

**locales/en.json** - channels模块（25个键）：
- 登录方法选择文案
- 状态提示文案（等待扫码、验证中、成功、失败等）
- 错误消息文案
- OAuth2授权引导文案

#### 集成方式

用户在 WebUI **Settings → 通信** 打开对应 Provider 配置卡完成登录；后端 REST/SSE 由 `app/api/channels/login.py` 等与各 ConfigCard 对接。无需额外页面级 Dialog 包装。

### 10.9 最佳实践

1. **Channel实现**：继承BaseChannel，设置`supported_login_methods`，实现`start_login()`
2. **使用Helper**：优先使用`QRCodeLoginHelper`和`OAuth2LoginHelper`
3. **错误处理**：区分`ChannelAuthError`（平台错误）和`TimeoutError`（超时）
4. **前端集成**：使用SSE订阅状态，自动更新UI
5. **生产部署**：多实例部署时注入共享存储实现（如 Redis），并启用HTTPS

---

## 11. Thread Auto-Reply (Slack)

Slack Thread自动响应机制：Bot在thread中参与后，后续回复无需@mention即可触发响应。

### 11.1 设计目标

**UX问题**：
- 用户在Slack thread中与Bot对话，每次回复都需要@bot很繁琐
- 打断对话流畅度，影响用户体验

**解决方案**：
- Bot参与thread后，自动跟踪thread ID
- 后续用户在该thread回复时，无需@mention即可触发Bot响应
- 可配置是否启用此功能（`require_thread_mention`）

### 11.2 ThreadTracker 设计

**核心类**：`ThreadTracker`（`providers/slack/thread_tracker.py`）

**特性**：
1. **LRU内存控制**：最多跟踪 `max_size` 个thread（默认1000，`SlackChannel` 以默认值构造），超过则淘汰最旧的；`add()` 与命中的 `contains()` 都把该thread提到最近使用
2. **同步操作**：`add()` / `contains()` 是普通方法，在渠道的事件循环里直接调用，没有锁，也没有基于时间的过期
3. **Metrics可观测性**：`ThreadTrackerMetrics` 提供 `hit_count`、`miss_count`、`current_size` 与 `get_hit_rate()`

**数据结构**：
```python
OrderedDict[str, bool]  # {thread_ts: True}，顺序即LRU顺序
```

### 11.3 配置参数

`SlackChannel` 与thread自动响应相关的初始化参数：

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `require_thread_mention` | `bool` | `False` | 为 `True` 时thread内每条消息都要@mention，关闭自动响应 |

`ThreadTracker` 的容量不是 `SlackChannel` 参数，固定为默认的1000。

**示例**：
```python
# 默认启用自动响应
slack = SlackChannel("xoxb-token")

# 禁用自动响应（传统行为）
slack = SlackChannel("xoxb-token", require_thread_mention=True)
```

### 11.4 工作流程

**Bot在thread中发送消息时**：`SlackChannel.send` 每个分片发送成功后，以实际的 `thread_ts` 调用 `self._thread_tracker.add(...)`；带 `thread_id` 的 `send_placeholder` 同样登记。

**用户回复消息时**（`providers/slack/inbound.py`）：
- 发送者不是bot、`require_thread_mention` 为 `False` 且 `self._thread_tracker.contains(thread_ts)` 为真时，消息视为已@mention
- 另一条路径按thread父消息判定：父消息由bot发出或含对bot的@mention，同样自动响应（父消息经5分钟 / 100条上限的小缓存读取）
- bot发来的消息从不触发自动响应

### 11.5 Metrics导出

`slack_channel.thread_tracker_metrics` 返回 `ThreadTrackerMetrics`，业务层决定如何导出：

- `hit_count`：命中次数
- `miss_count`：未命中次数
- `current_size`：当前跟踪的thread数
- `get_hit_rate()`：命中率（0.0-1.0）

```python
metrics = slack_channel.thread_tracker_metrics
logger.info("Thread tracker: size=%d hit_rate=%.2f%%", metrics.current_size, metrics.get_hit_rate() * 100)
```

### 11.6 性能特性

- `add()` / `contains()` 均为 O(1)
- `OrderedDict` 保证 LRU 顺序，容量上限即内存上限（默认1000条）
- 清理只有 LRU 一种：`add()` 新增条目后超过 `max_size` 就淘汰最旧的

---


## 12. 协议接口

框架层通过 Protocol 定义业务层需要实现的接口：

| Protocol | 职责 | 业务层实现 |
|----------|------|-----------|
| `AgentExecutor` | Agent 流式执行 | `ChannelAgentExecutor` |
| `PairingStore` | sender → user 身份绑定 | `SqlPairingStore` |
| `ChannelPolicyProvider` | DM/群聊策略 + 群组启用列表 | `SqlChannelPolicyProvider` |
| `TopicManager` | per-topic Agent 路由配置 | `SqlTopicManager` |
| `CompactHandler` | 会话压缩（没压缩时以 `CompactSkip` 类别回传，框架按语言措辞） | `ChannelCompactHandler`（以人工请求调用 `compact_chat()`） |
| `RouteRegistrar` | HTTP路由注册 | `FastAPIRouteRegistrar` |
| `RequestAdapter` / `ResponseAdapter` | 请求/响应适配 | `FastAPIRequestAdapter` / `FastAPIResponseAdapter` |
| `AsyncLoginProtocol` | 异步登录流程 | `QRCodeLoginHelper` / `OAuth2LoginHelper` |
| `LoginSessionStoreProtocol` | 登录会话管理 | `InMemorySessionStore`（宿主可注入自己的实现） |

---

## 13. 参考资料

- Rich Message 自动降级机制：[§ 3.3 MessageBus](#33-messagebus)
- 业务层架构：[channel_bridge](core/channel_bridge/_ARCH.md)
