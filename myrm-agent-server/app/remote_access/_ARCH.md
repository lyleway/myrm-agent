# remote_access 模块架构

---

## 架构概述

远程访问安全与穿透：按 **Admission Path** 标记请求信任域（非 IP），驱动会话 idle 超时、
外网 Tool 策略与 Host allowlist。提供 CF quick tunnel 生命周期（含 watchdog）、PairingToken
与 Mobile Hub API。

同机反向代理或隧道（连接来自 127.0.0.1）在请求带公网 Host、Cloudflare 头，或代理在 `X-Forwarded-For`
里转发了真实客户端地址时判为外网（uvicorn 对 `FORWARDED_ALLOW_IPS`（默认 127.0.0.1）内的对端据此改写客户端地址，
不再是回环）；什么转发头都不带、Host 为本地值的同机代理与本机客户端无法区分，会被判为本机，这类代理必须保留公网 Host
或转发客户端地址（`--webui --remote` 的启动横幅在建议反向代理处向运维者说明了同一要求）。

另一台主机上的反向代理不在 `FORWARDED_ALLOW_IPS` 里，uvicorn 不会跳过它：`X-Forwarded-For` 链至少两跳、且来源（非回环）就是
链尾时，来源是一个替别人转发却没有被声明的上游，它报告的访客无从核实，判 `REMOTE_BIND`（外网），不论访客是谁；把该代理写进
`FORWARDED_ALLOW_IPS`，uvicorn 就跳过它，改按访客自己的地址判。同机代理、隧道与 Tailscale Serve 的链尾是回环，不命中这条。

设了登录密码的主机上，同一局域网或 Tailscale 里的手机没有会话，凭扫码拿到的配对令牌入场，规则与远程暴露来源相同：令牌只认 E2EE
会话里密封的那一份，语音 WebSocket 只认票据，E2EE 握手对所有来源开放（令牌要靠它建起的会话才送得进来）。拿不出可用令牌的局域网
来源继续按 API Key 判，本机不需要令牌；没设登录密码的主机上，网络来源凭网络信任放行，令牌不参与。

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
| --- | --- | --- | --- |
| `trust_zone.py` | 核心 | AdmissionPath / TrustZone 解析（桌面自己的中继连接器转发的请求带标记头 `x-myrm-ingress: relay`，仅当连接来自回环时在所有 Host 与转发头判断之前判为 `RELAY`，远程暴露；非回环来源若同时是两跳以上 `X-Forwarded-For` 链的链尾，即未声明的转发者，判 `REMOTE_BIND`）；入站 platform webhook 仅匹配 `/api/channels/{provider}/webhook`，排除 manage API 渠道名 `webhook` 与 shared-context binding target | ✅ |
| `mobile_gate.py` | 核心 | scoped pair token 校验；`resolve_request_pair_token`（只认 E2EE 会话里密封的令牌，头与 query 里的都不算令牌）；`ws_ticket_from_query`（语音 WebSocket 握手只认地址里 purpose 为 `mobile_ws` 的 `ticket`）；`resolve_pair_identity`（身份层的放行判断：E2EE 握手不要凭据，其余手机控制面路径要令牌授权该路径与 HTTP 方法并带出绑定的 chat；远程暴露来源与设了登录密码的主机上非本机的局域网/Tailscale 来源共用，本机与没设密码的主机不经它）；统一远程门禁 `require_remote_access_gate`（trust zone 强制 + 全域 pair 有效性）；HTTP（含 `/agents/chat/<id>/attach` 与 `/agents/chat/<id>/turn-state`）mobile 控制面路径；`WEB_PUSH_PATHS`（`vapid-key`、`subscribe`、`unsubscribe` 三条，`/test` 不放）只对 Hub 列表令牌放行，控制令牌仍拒；Cron/Tasks 只对 Hub 列表令牌开放精确操作（`GET /api/v1/cron/`、`GET /api/v1/tasks`、`POST /api/v1/cron/<id>/{trigger,pause,resume}`、`POST /api/v1/tasks/<id>/{cancel,retry}`），按 HTTP 方法区分读写，前缀不整体放行；`MOBILE_PUSH_DEVICE_PATHS`（`/api/v1/remote-access/mobile/push/{register,unregister}`，仅 POST）同样只对 Hub 列表令牌放行；`/api/v1/ws/stt/*` 只放行语音票据，控制令牌不能直接开 WebSocket；`admitted_by_pair_token`（身份层是否凭配对令牌或语音票据放行，WebSocket Origin 守卫据此让票据握手跳过静态白名单：手机页面的源是它自己的隧道地址，白名单写不出来，而票据是只有该页面持有的显式凭据） | ✅ |
| `mobile_hub_payload.py` | 核心 | Hub sessions 响应组装：agent 显示名解析与注入、recentSessions（≤10，repo 排除回收站与隐身）、`count_pending_task_approvals`（只读提示「有后台任务权限待电脑端处理」的待办计数，不授予手机写权限）| ✅ |
| `web_deep_link.py` | 核心 | Channel → 前端 deep link：`/{chatId}`（IM 回复上的 WebUI 续聊按钮）只指名页面、不带令牌与密钥，读到消息的人不会因此获得访问；base 取 `core.infra.ingress::resolve_public_link_base`（在线隧道优先，其次公网 Ingress；不指向中继，中继只服务移动面） | ✅ |
| `tool_policy.py` | 核心 | 远程暴露时 harness `SecurityConfig.remote_exposed()` 的权限键，经 `with_restriction` 作为一个限制层追加到已保存的配置上，并关闭 YOLO、写入 `requestTrustContext`：已保存的拒绝与询问不会被它放宽，它只在点名某个权限的地方把裁决抬得更严 | ✅ |
| `pairing.py` | 核心 | HMAC 签名 token；`mobile_hub_list`（Hub 列表）、`mobile_hub`（scoped 控制）、`browser_takeover`（takeover 最小权限）、`mobile_ws`（语音票据：60 秒、只放行 `/api/v1/ws/stt/*`、不可续期，继承换取它的控制令牌的 chat）；改密时 `rotate_pairing_key` 一并作废全部令牌与票据 | ✅ |
| `pairing_links.py` | 核心 | 手机要打开的配对链接：`mobile_path_for_pairing_token` 给出 `/mobile`、`/mobile/status/{chatId}` 或 `/mobile/takeover/{chatId}` 加上 `#e2ee=<桌面公钥>&pair=<令牌>` 片段（`pairing_fragment`；片段不会被发给服务器、隧道或中继，公钥顺带钉住手机要对话的桌面），`mobile_url_for_path` 把它接在手机够得着的地址上（`resolve_mobile_link_base`：中继 > 隧道 > Ingress > 前端对局域网开放时的本机局域网地址） | ✅ |
| `e2ee/` | 子包 | Mobile remote E2EE（Noise NK 握手 + 计数器帧 + 重放窗口）：crypto / noise / frames / keystore / session / sealed_response（见 `e2ee/_ARCH.md`） | ✅ |
| `relay/` | 子包 | 自托管中继的桌面一端：桌面主动拨出 WebSocket 到用户自己的中继，手机经它访问移动控制面；只放行移动面且 API 必须是 E2EE 密文（见 `relay/_ARCH.md`） | ✅ |
| `tunnel_manager.py` | 核心 | cloudflared quick tunnel 子进程：启动最多等 45 s 拿公网地址，再等边缘连接注册才算运行（地址先于连接打印，注册前访问它得到 Cloudflare 1033；地址打印后 15 s 仍未注册则改用 HTTP/2 重启一次，仍不注册报错；失败行里 cloudflared 自己的 API 主机 `api.trycloudflare.com` 不当作隧道地址），日志读到进程结束（不堵住管道），启动失败与运行中退出的信息都带最后一行日志，启动请求被取消时停掉已拉起的进程；5s watchdog + shutdown hook | ✅ |
| `tailscale_service.py` | 核心 | Tailscale 节点异步探测、MagicDNS FQDN / IP 发现、serve 状态探测、15s TTL 缓存与超时防护 | ✅ |

---

## API 入口

`app/api/remote_access/router.py` — `/api/v1/remote-access/*`

- `GET /tailscale/status`：Tailscale 守护进程状态、IP、MagicDNS FQDN 与 HTTPS Serve 状态
- `GET /mobile/sessions`：远程暴露来源，或设了登录密码的主机上非本机的局域网/Tailscale 来源，需有效 `mobile_hub_list` pair（E2EE 会话里密封的令牌）或 WebUI session；返回进行中会话（含 agentName）、最近完成会话与并行额度
- `POST /pairing-token`：WebUI session 签发 Hub QR / takeover deep link；`mobile_hub_list` pair 可 upgrade **存在 chat**（运行中或已完成，repo 排除回收站）的 scoped token；`mobile_hub` scoped token 只能签发**自己那个 chat** 的 `browser_takeover` token（别的 purpose 或别的 chat 返回 403，泄露的控制令牌因此换不出列表令牌或别的 chat 的令牌）；调用者的令牌与门禁用同一个 `resolve_request_pair_token` 取（只认 E2EE 密封头）；`browser_takeover` token 定向 `/mobile/takeover/{chatId}` 并最小权限放行 agent-stream + refresh + chat-scoped takeover snapshot
- `GET /mobile/takeover/{chatId}/snapshot`：移动 takeover 页面实时预览（pair token 需 chat 绑定一致；返回浏览器截图 + 页面元信息）
- scoped control token 经 `request.state.pair_bound_chat_id` 绑定 attach/steer/agent-stream/**chat cancel**（不含 `/agents/agent/{message_id}/cancel`）
- `POST /agents/chats/{chat_id}/cancel`（`general_agent/streaming.py`）：Mobile Stop → `gateway.interrupt_session` + `CancellationRegistry.cancel`（`ActiveSessionInfo.current_message_id`）
- `POST /pairing-token/refresh`：`mobile_hub_list` / scoped pair 续期（令牌取法同上）
- `POST /pairing-token/ws-ticket`：scoped 控制令牌换同一 chat 的语音票据（Hub list、takeover、无令牌 403）；手机在开语音 WebSocket 前于密封通道里换取，票据放进握手地址的 `ticket` 参数
- `POST /node/events`：外部节点（移动设备/IoT/Shortcuts/Tasker）上报系统事件；`mobile_hub_list` pair 或 WebUI session 鉴权；内部路由至 `CronScheduler.dispatch_system_event`（60/min 限流）
- `GET|POST /tunnel/*`：CF quick tunnel 控制
- `GET|PUT|DELETE /relay`：自托管中继的地址与令牌（令牌只收不回显）；仅桌面主人（本机信任域或 WebUI session）可用，托管沙箱没有中继；中继转发来的请求同样被拒
- `POST /e2ee/handshake`：`e2ee_hello`（Noise 第一条消息）→ `e2ee_ready`（第二条消息，会话 ID 在其加密载荷里）；版本不符 426；同一来源超过 30 次/分钟 429（`Retry-After`）

---

## 中间件集成

- `app/middleware/auth.py` — 解析 admission_path / trust_zone，pair token bypass
- `app/middleware/e2ee.py` — mobile remote E2EE：打开请求（配对令牌帧与 JSON 体信封）、封住响应（JSON 整体、事件流逐事件）；活跃 E2EE 请求 sliding refresh session TTL
- `app/middleware/host_allowlist.py` — DNS rebinding 防护（中继主机在放行名单里）
- `app/middleware/session_idle.py` — 远程 30min sliding WebUI session，只续仍然有效的会话（撤销时在途的请求不会把它重新签活）
- `app/core/security/auth/identity.py` — identity SSOT（含 pair_token auth_source）

---

## 依赖关系

- `app/services/agent/params/converter.py` — 装配 `SecurityOverlaySpec`（preset / trust_zone / admission_path）叠加 remote tool deny
- `app/channels/routing/pipeline/delivery.py` — IM 回复附加 WebUI 续聊 deep link 按钮
- `app/core/channel_bridge/btw_notifier.py` — BTW 完成通知附加 WebUI 续聊 deep link 按钮
- `myrm_agent_harness.agent.security.config.remote_exposed_permissions` — deny key SSOT

---

## 被依赖方

- `app/api/remote_access/router.py`
- `app/server/lifespan/` — 启动时 `get_relay_manager().restore()` 恢复中继连接；shutdown 时 `tunnel_manager.shutdown()` 与 `get_relay_manager().shutdown()`
- `tests/remote_access/` — trust_zone / pairing / mobile_gate / auth / sessions / pairing upgrade / pairing token scope（隧道明文、隧道密封、中继转发三条路径，应用挂的是服务器实际运行的中间件链：明文头与 query 里的令牌一律不认）/ voice ticket（换取资格、WebSocket 握手只认票据、过期与轮换）/ 设了登录密码的主机上局域网与 Tailscale 手机的入场（身份层矩阵：令牌范围与绑定的 chat、握手、语音票据、API Key 兜底、本机与没设密码的主机不受影响、远程来源不被 API Key 放行；端到端走服务器实际运行的中间件链，手机是对着自己的局域网地址直连的客户端）/ relay pairing e2e（真中继上手机从 Hub 走到接管链接；`-m e2e` 时手机一侧是 Web 端自己的手机端代码，在真实 Chromium 里走同一条路）
