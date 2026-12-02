# services/agent/backends/

## 架构概述

Agent Profile/Secret 持久化后端。上级文档：[../../_ARCH.md](../../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 公共导出（MCP OAuth / secret backends；Agent profile CRUD 经 `AgentRepository`） | ✅ |
| `mcp_oauth_store.py` | 核心 | MCP OAuth token 加密持久化；跨 server 原子写（全局 persist lock）+ 断开防复活守卫（save_token 写回前校验 server 仍存在，in-flight 刷新不复活已断开 server）；`get_all_statuses` 返回 `{connected, reauth_required, scope}`，令牌已过期且无刷新令牌才算需要重新授权（有刷新令牌的过期令牌会在使用时续期）；`refresh_token_exchange` 返回新令牌或带类型的 `MCPOAuthRefreshFailure`（`classify_refresh_failure` 判终态或瞬时，网络异常、超时、5xx、429、无 OAuth 错误体的 4xx、缺 `access_token` 的成功响应都按瞬时），瞬时失败后按服务器名冷却 30 s（与 `oauth_refresher` 共用 `TRANSIENT_REFRESH_COOLDOWN_S`，冷却在服务器刷新锁内判断，故冷却内零次请求令牌端点且并发调用共用一次请求，重新授权或断开即清除），存储从不自行删令牌，删不删由提供者决定；令牌带授权时所属服务器的 origin（`server_origin`），刷新后沿用，`bind_server_origin` 在持久化锁内只给无 origin 的旧令牌补写 origin（不动其余字段、不覆盖已有 origin、不复活已断开的服务器） | ✅ |
| `mcp_secret_auth.py` | 核心 | MCP secret-aware 认证 Provider：harness 在池化会话的每个请求发出时来取 header，模板里的 `{{secret:KEY}}` 当场读密钥库解析（单趟替换，密钥值里的引用文本不会被再展开；不留存密钥值），所以轮换或新建的密钥无需重连即用于下一个请求；引用的密钥不存在时整条 header 不发（不会把占位符或半截值交给服务端），同一处缺失只告警一次，补齐后再缺失会重新告警；`credential_owner` 即所属 agent，连接池据此让每个 agent 各用一条会话，互不借用对方的密钥 | ✅ |
| `secret_backend.py` | 核心 | Database-backed `AgentSecretBackend`（AES-256-GCM 加密存取；外部 `op://`、`bw://` 引用动态解算与降级回退；`list_secret_keys` 只读键名列表供 readiness 密钥预检） | ✅ |
| `mcp_elicitation_handler.py` | 核心 | MCP Elicitation (MRTR) → ApprovalRegistry 桥接。`build_mcp_elicitation_handler` 工厂返回符合 harness 协议的 async handler，通过 `ApprovalRegistry` 创建审批记录并推送 SSE 事件到前端，`asyncio.Event` 挂起等待用户决策；`resolve_pending_elicitation` 由 approval resolve API 调用以唤醒挂起的 handler。 | ✅ |

## 已知局限

令牌与密钥的存取同 harness 连接池共用一组已知局限，集中写在 `myrm-agent-harness/src/myrm_agent_harness/toolkits/mcp/_ARCH.md` 的 Before You Change 与 Known Limits：一个服务器名只存一份令牌；旧令牌的 origin 补记是首次使用即绑定；刷新失败后先重读再删令牌，读与删之间有一个窗口；真实签发方的行为没有观察过；引用的密钥缺失时服务端回 401，用户和模型看到的只有通用的重新授权提示。改 `mcp_oauth_store.py` 或 `mcp_secret_auth.py` 之前先看那两节。
