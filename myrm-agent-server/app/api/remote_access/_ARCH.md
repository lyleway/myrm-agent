# api/remote_access/ 模块架构

## 架构概述

远程访问 HTTP 入口：CF quick tunnel 启停、Tailscale 状态探测、E2EE 握手、移动端 Pairing Token 签发（含语音票据）、Mobile Hub 会话查询、节点事件接收。业务与安全逻辑见 [app/remote_access/_ARCH.md](../../remote_access/_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
| --- | --- | --- | --- |
| `router.py` | 路由 | `/api/v1/remote-access/*` REST 核心端点与子路由挂载 | ✅ |
| `mobile_push.py` | 路由 | `/api/v1/remote-access/mobile/push/{register,unregister}` 原生推送设备令牌登记与注销；仅密封 Hub 列表令牌可调，按宿主/设备隔离并记录凭据类别，应答不回显令牌 | ✅ |
| `relay.py` | 路由 | `/api/v1/remote-access/relay` 自托管中继设置（查看、保存、清除）；仅桌面主人可用 | ✅ |
| `schemas.py` | 契约 | 远程访问请求/响应 Pydantic 模型（Pairing Token、E2EE 握手、tunnel 启动、中继设置、远程新建会话、节点事件、原生推送设备登记/注销） | ✅ |

## 端点

- `GET /tailscale/status` — Tailscale 守护进程探测、IP、MagicDNS 域名与一键配置状态
- `GET|POST /tunnel/*` — tunnel 状态与生命周期
- `GET|PUT|DELETE /relay` — 自托管中继：状态（连接状态、设备号、手机链接基址、失败原因）、保存地址与令牌（未提供的字段沿用已存的值，首次保存两者都要）、清除；令牌不回显
- `POST /e2ee/handshake` — `e2ee_hello`（Noise 第一条消息）→ `e2ee_ready`（第二条消息，会话 ID 在其加密载荷里）；版本不符 426；同一来源超过 30 次/分钟 429（`Retry-After`）
- `POST /pairing-token` — WebUI session 签发 Hub list token；list pair upgrade **存在 chat**（运行中或已完成，回收站排除）scoped token；支持 `browser_takeover` purpose 并返回 `mobilePath/mobileUrl`；`mobile_hub` scoped 控制 token 只能签发自己那个 chat 的 `browser_takeover` token（别的 purpose 或别的 chat 返回 403）；调用者令牌的取法与门禁一致（`resolve_request_pair_token`：只认 E2EE 会话里密封的令牌）
- `POST /pairing-token/refresh` — pair token 续期（Hub list / scoped 控制 / browser takeover；令牌取法同上；语音票据不可续期），返回续期后的 `mobilePath/mobileUrl`
- `POST /pairing-token/ws-ticket` — 语音票据：只有 scoped 控制令牌（`mobile_hub`，绑定 chat）能换，换到的是同一个 chat 的 `mobile_ws` 票据（60 秒、只放行 `/api/v1/ws/stt/*`）；Hub list、takeover、WebUI session、无令牌一律 403。WebSocket 的地址带不了密封头，手机因此在密封通道里换票据，再把票据放进语音握手的 `ticket` 参数
- `GET /mobile/sessions` — 进行中 Agent 会话（含 agentName）+ 最近完成会话（recentSessions ≤10，排除回收站与进行中重复）+ 并行额度（maxConcurrent/availableSlots）；远程暴露来源，或设了登录密码的主机上非本机的局域网/Tailscale 来源，需 E2EE 会话里密封的 pair token 或 WebUI session
- `GET /mobile/spawn-options` — 远程新建任务可选 agents/projects（pair token 需 mobile_hub_list purpose）
- `POST /mobile/spawn` — 远程创建会话（选择 agent/project + 初始消息 → 创建 chat → 签发 scoped token → 返回 mobilePath）
- `GET /mobile/takeover/{chatId}/snapshot` — takeover 实时预览截图（pair token 需 chat 绑定一致；E2EE 会话下响应由中间件封住）
- `POST /node/events` — 接收已配对移动节点或外部自动化上报的系统事件（pair token `mobile_hub_list` 范围或 WebUI session 鉴权），交给 Cron 调度器的 `dispatch_system_event` 匹配活跃的系统事件触发器，返回触发数
- `POST /mobile/push/register` — 已配对手机登记或更新 APNs/FCM 设备令牌（请求含 `deviceId`、`transport`、`token` 与可选 `hostId`；`hostId` 不是本机 409），按宿主/设备/通道隔离开销，记录访问凭据类别；应答只回 `hostId`/`deviceId`/`transport`/`registered`，不回显令牌
- `POST /mobile/push/unregister` — 已配对手机注销本机（可选单个通道）的设备令牌，返回 `hostId`/`deviceId`/`transport` 与是否删除到注册（`removed`）；与登记同权限（仅 Hub 列表令牌）

## 模块依赖

- `app.remote_access.tunnel_manager` — CF quick tunnel
- `app.remote_access.tailscale_service` — Tailscale 守护进程状态探测
- `app.remote_access.relay` — 自托管中继管理者（子包见 `relay/_ARCH.md`）
- `app.remote_access.pairing` — Pairing token
- `app.remote_access.e2ee` — Noise NK 握手与会话（子包见 `e2ee/_ARCH.md`）
- `app.remote_access.mobile_gate` — 远程路径鉴权（含 spawn-options/spawn 路径白名单与统一门禁 `require_remote_access_gate`）
- `app.remote_access.mobile_hub_payload` — Hub sessions 响应组装（agentName 注入 + recentSessions）
- `app.services.agent.gateway` — 活跃会话列表
- `app.services.agent.agent_service` — Agent 列表（spawn-options / sessions agentName）
- `app.services.project.project_service` — Project 列表与 move_chat（spawn-options/spawn）
- `app.services.chat.chat_service` — Chat 存在性检查（pairing upgrade）与列表（recentSessions）、Chat 创建（spawn）
- `app.services.agent.browser_snapshot` — 浏览器截图与页面元信息聚合
- `app.core.cron.adapters.setup` — `get_cron_scheduler`（节点事件分发）
