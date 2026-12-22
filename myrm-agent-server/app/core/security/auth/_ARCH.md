# core/security/auth 模块架构

---

## 架构概述

单租户 HTTP/WebSocket 认证辅助：公开路径规则（按路径 + 方法）+ 共享 identity 解析。HTTP 在 `auth.py`，WS 在 `ws_auth.py`。手机凭 mobile pair token 入场：远程暴露来源一律如此，设了登录密码的主机上，局域网与 Tailscale 来源（凡非本机）也如此。令牌只认密封的：HTTP 取 E2EE 会话里的令牌（`resolve_request_pair_token`），WebSocket 握手取地址里 purpose 为 `mobile_ws` 的 `ticket`（`ws_ticket_from_query`，仅 `/api/v1/ws/stt/*` 放行）；头与 query 里的令牌不算令牌；E2EE 握手本身不要凭据（令牌要靠它建起的会话才送得进来）。令牌与握手的放行判断只有 `mobile_gate.resolve_pair_identity` 一处。局域网或 Tailscale 来源拿不出可用令牌时落到后面的分支（API Key），远程暴露来源只认 session 与令牌；本机不看令牌；没设登录密码的主机上，网络来源凭网络信任放行，令牌不参与。scoped control token 与语音票据解析为 `ResolvedIdentity.pair_bound_chat_id` 供 handler 绑定 chat_id。Sandbox 模式下 CP 反代流量优先经 `cp_proxy.py` HMAC 验签，再 fallback API Key / 回环。

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `public_paths.py` | ✅ 核心 | 无需 API Key 的路径规则 `is_public_path(path, method)`：任意方法开放的前缀与精确路径（`/webui/auth/` 浏览器登录、工件与对话两种分享链接——收链接的人在本机没有账号；放行清单与 `share_links` 能构造的每种链接由 `tests/architecture/test_public_share_admission.py` 对着装配后的路由表钉住）；GET/HEAD 只对存活与就绪探针开放（`/api/v1/health`、`/liveness`、`/ready` 三个精确路径），其余健康端点（诊断、指标、资源与浏览器状态）和变更类运维动作（重置、清空、修复、探测）都走正常准入与 Host 白名单 | ✅ |
| `identity.py` | ✅ 核心 | HTTP/WS 共享身份解析；远程暴露来源，以及设了登录密码的主机上非本机的局域网/Tailscale 来源，凭密封的 pair token（WS 为语音票据）或 WebUI session 入场，令牌与握手的放行判断取自 `mobile_gate.resolve_pair_identity` | ✅ |
| `cp_proxy.py` | ✅ 核心 | CP 反代 HMAC-SHA256 验签（`INTERNAL_SERVICE_KEY`） | ✅ |
| `failed_attempt_guard.py` | ✅ 核心 | 凭证校验的暴力破解节流：按 key 统计失败次数，窗口内达到上限即锁定并返回剩余秒数，失败登记同时报告「这一次刚好触发锁定」（供上报一次），成功后清零；key 集合有上限（key 可能来自未认证输入），仅进程内存，供 WebUI 管理员密码校验（登录、改密码、关闭保护共用一份预算）、分享密码门与 E2EE 握手来源限流共用（握手没有凭证可错，把每次握手记作一次「失败」来数窗口内的次数） | ✅ |
| `connection_registry.py` | ✅ 核心 | 凭据撤销时要断开的已建立连接的登记簿。凭据分三类：浏览器会话、配对令牌、开放网络（设登录密码前凭来源放行的局域网与 Tailscale）。每类一个代际计数：守卫在认证之前取快照、登记之前复核，撤销与登记之间没有会漏掉连接的空隙（同一事件循环线程上，撤销的「递增代际并取走」与登记的「复核并登记」两段之内都不 await）。`revoke(classes)` 先递增代际、取走该类的全部连接并标记已撤销，再并发发出各自的真实关闭，总等待不超过 1 秒，关不动（对端不读）的连接不取消、也不拖住撤销；每个连接的 `closed` 事件在它的关闭发出或失败（对端已走）后置位，守卫据此等到关闭发出才让被撤销连接的调用返回；只在进程内存：多进程部署（granian，仅无嵌入式数据库的场景）里登记表与登录的失败预算都是每个进程一份，一个进程里的撤销断不了别的进程里的连接，新请求的鉴权靠共享的密钥文件、立即失效；带本地登录的 WebUI 要在多进程下运行时，先做跨进程撤销广播 | ✅ |

---

## 依赖

- 被 `app/middleware/auth.py`、`app/middleware/ws_auth.py`、`app/middleware/host_allowlist.py` 引用
- `connection_registry.py` 被 `app/middleware/revocation_guard.py`（登记与断开）和 `app/services/webui/auth_service.py`（唯一的撤销出口 `_revoke_credentials`）引用；调用点由 `tests/architecture/test_credential_revocation_single_exit.py` 固定
- `identity.py` 依赖 `app/config/`（`settings`、`deploy_mode`）、`app/platform_utils/deployment_capabilities`、`app/remote_access/`（`trust_zone`、`mobile_gate`）与 `app/services/webui/`（`access_policy`、`session`）
- `trust_zone.py` 在模块级导入 `identity.py` 的 IP 判定函数，`mobile_gate.py` 又依赖 `trust_zone.py`：`identity.py` 因此在 `resolve_identity` 内惰性导入 `trust_zone` 与 `mobile_gate`，避免导入环
- 公开前缀会连同其下所有变更类路由一起放行：每条对外开放的变更类路由必须在 handler 内自行认证，并登记在 `tests/architecture/test_public_mutating_routes.py`
