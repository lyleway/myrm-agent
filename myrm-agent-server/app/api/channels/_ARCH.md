# api/channels/

## 架构概述

渠道管理、Webhook 入站与连接测试 HTTP 层（local）。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | Channel webhook API routes. | ✅ |
| `bitable_copilot_router.py` | 路由 | Bitable 与电子表格侧边栏数据加工交互式 CoPilot REST 路由，提供批量字段推断与单元格变更提案。 | ✅ |
| `data_plane.py` | 模块 | 渠道数据平面管理端点：提供明细消息统计、手动滚动修剪与 GDPR 遗忘权一键清空 | ✅ |
| `channel_ingress.py` | 模块 | Control Plane 沙箱内部入站：仅 `_handle_inbound` 入队；cron event dispatch 由 AgentRouter 统一处理 | ✅ |
| `feishu_register.py` | 模块 | 飞书/Lark QR 扫码注册路由。提供注册会话管理（TTL）、轮询与凭据落库；多应用场景下 provision 新实例，失败自动回滚持久化凭据；布尔凭据统一转小写字符串。`display_name` 空白归一化为 None（无标签视为刷新默认实例）；成功分支以 `consumed` 原子标志（检查与置位间无 `await`）保证并发 poll 只创建一次实例，已消费的并发请求保持 pending 等待首个请求真实结果；provision 失败即丢弃会话，后续 poll 404 而非假成功。poll 成功时以 `probe_bot` 校验凭据（无法确认 bot 身份返回 502 并丢弃会话），不再持久化 `botName`/`botOpenId`。 | ✅ |
| `instances.py` | 模块 | 频道实例管理路由。提供多实例 CRUD、显示名更新与 `GET /instances/meta` 容量元数据（透出后端每类型实例上限，前端不再镜像硬编码常量）；实例凭证/配置端点位于 `instances_credentials.py`，由 `app/api/router.py` 直接挂载。 | ✅ |
| `instances_credentials.py` | 模块 | 频道实例凭证与配置端点（`GET/POST /{channel_name}/credentials`、`GET/PATCH /{channel_name}/config`）。`save_channel_credentials` 按 merge 语义落库（仅覆盖提交字段，保留 verificationToken 等未提交值）；已注册实例按其 instance_id 重建 channel 对象（**先 factory_create 成功后**再经 `ChannelGateway.swap_channel` 原子替换，构造失败不影响在跑实例；替换失败自动恢复旧实例，保证多实例重建路径不会静默丢频道；channel_name 与智能体绑定保留）使新凭据即时生效，默认实例复用 `reload_channel_credentials`（`services/channels/credential_reload.py`） 热重载（未注册时也发起热注册尝试），未注册实例于下次启动生效。读取凭据与重建 channel 均经 `flatten_credential_strings` 统一为字符串（布尔转小写，`useLark` 稳定为 `"true"/"false"`）。 | ✅ |
| `login.py` | 模块 | Business layer API router. | ✅ |
| `router/` | 路由 | Channel 管理核心路由，按资源分 3 个模块（channels / pairings / groups）+ `common`：状态查询、依赖安装、启用切换、账号绑定 CRUD（含 `today_usage`）、群组管理；`channel_credentials_key` 与 `_CHANNEL_CONFIG_KEYS` 由出口继续导出。见 [router/_ARCH.md](router/_ARCH.md) | ✅ |
| `schemas.py` | 模块 | Channel 管理 API 数据模型。定义 Channel 状态查询、账号绑定（含 `PairingResponse.today_usage`）的 schema；`ReasonedTestResponse` 在失败时可带 `reason`（Telegram 的 `TelegramFailureReason` 编码、邮件的 `EMAIL_CERT_REJECTED`），WebUI 据此换成本地化说明，成功响应不带该字段。 | ✅ |
| `external_agent_schemas.py` | 模型 | 外部智能体检测接口的请求与响应模型：`ExternalAgentTestRequest` 接收设置表单保存的一条登记项（检测要读的字段：名称、命令、类型、参数、环境变量、账号、权限、询问模式与鉴权方式，其余字段忽略），`ExternalAgentTestResponse` 在 `ReasonedTestResponse` 之上加 `agentVersion` 与 `loginCommand`。 | ✅ |
| `test_connections.py` | 测试 | 频道连接测试路由入口。用设置表单里的凭据真实探测各渠道，供前端配置时实时测试；挂载 `connection_probes/` 里的消息平台探测，自己保留邮件（IMAP，证书校验、10 秒超时；证书被拒时响应带 `reason=EMAIL_CERT_REJECTED`）、Twilio 语音与短信、Signal、BlueBubbles、IRC 的探测，以及模拟入站消息端点；外部智能体检测（`POST /channels/manage/external-agents/test`）返回结构化结论：被部署拦截或保存的配置不可用的直接给结论码，CLI 与 app-server 类只查 PATH 与 `--version`，ACP 类经真实握手的 `preflight` 判断能否跑回合，并给出登录命令（只显示、不执行）。 | ✅ |
| `connection_probes/` | 子包 | 消息平台（飞书、钉钉、Slack、Discord、企业微信、Teams、Matrix、Telegram、Google Chat、QQ、LINE、Zalo、Mattermost）的凭据探测与探测失败文本的凭据脱敏 `safe_err_msg`；Telegram 的失败响应带 `reason`，区分令牌被拒与无法连接，成功响应不带该字段。见 [connection_probes/_ARCH.md](connection_probes/_ARCH.md) | ✅ |
| `topics.py` | 模块 | 频道 Topic 路由。提供 Topic 列表查询、Agent 绑定和频道级默认 Agent 设置功能。 | ✅ |
| `wechat.py` | 模块 | WeChat/WhatsApp 专用路由。提供扫码登录、QR 码获取、连接状态查询和登出操作；默认 WeChat 实例尚未加载时，登录端点先按需热注册渠道再继续。 | ✅ |
| `wechat_official.py` | 模块 | WeChat Official Account 凭证测试、出口 IP 查询与 HITL 草稿推送 API（uploadimg + draft/add）；路径校验 `relative_to` + workspace 未知 fail-closed (503)；合规 scan（title + resolved digest + HTML 可见正文）高危 422 hits、非高危 200 `complianceWarnings`；502 返回 locale-aware 微信 errcode 可操作提示；author ≤8；WebUI 推稿面板含 author/digest/title/cover；文内首图封面预填。 | ✅ |
