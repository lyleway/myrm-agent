# api/approvals/ 模块架构

## 架构概述

统一拦截审批 HTTP 入口：列出需全局 Drawer recovery 的 pending 项，解析单条或批量决策并广播 `APPROVAL_RESOLVED` 事件恢复 Agent。注册表与过滤契约见 [services/approvals/_ARCH.md](../../services/approvals/_ARCH.md)；前端 resume 编排见 [myrm-agent-frontend/src/lib/approval/_ARCH.md](../../../../myrm-agent-frontend/src/lib/approval/_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包导出 | — |
| `router.py` | 路由 | 统一审批入口：`GET /approvals`、`POST /{id}/resolve`、挂载 `test_routes` / `batch` / `credentials` 子路由 | ✅ |
| `batch.py` | 路由 | `POST /batch-resolve`：批准一批待审记录前先双保险分级——每条待处理记录以自己的 `action_type`（同作 `tool_name`）、`severity`、`reason` 与载荷交 harness `classify_batch_approval_risk`；批准且含高危项时，请求既没带 `confirm_high_risk` 也没要 `safe_only` 就以 409 `BATCH_HIGH_RISK_CONFIRMATION_REQUIRED` 拒绝整批，`safe_only` 只批安全项（全是高危则 409 `NO_SAFE_ITEMS_TO_APPROVE`）；拒绝不受此限 | ✅ |
| `schemas.py` | 模型 | `ApprovalRecordResponse`：一条审批在接口上的呈现（含可选 `task_id`），全局路由与配对手机的按会话路由（`api/chats/chat/approvals.py`）共用同一组字段 | ✅ |
| `rule_offer.py` | 辅助 | `takes_rule_offer(request, record, decision, allow_always)`：批准外部 Agent 的权限请求时附带 `allow_always`，即采纳该请求提议的常驻规则；只有受信连接（`zone_trusts_host_tools(trust_zone_of(request))`）可以，其余连接在决定该请求之前就以 409（`BusinessCode.RESOURCE_CONFLICT`，详情 `field=reason` / `issue=remote`）被拒，请求保持待答，人仍可「仅此一次」放行；不回 403，因为前端把任何 403 当作登录失效。不是该类型、不是批准、没带 `allow_always` 时返回 `False` | ✅ |
| `credentials.py` | 路由 | `POST /credentials`、`POST /credentials/wipe`：为审批卡所示的一条命令（`chat_id` + `command`）内存暂存一次性凭据，摘要与会话键与执行器侧同源，无密文落地与回显 | ✅ |
| `test_routes.py` | 路由 | local/test-only 调试与 E2E 辅助端点：`POST /test/seed-mock`、`/test/seed-hardened-mock`、`/test/cleanup-hardened-mock`（cleanup 不带 `approval_id` 时驳回最新 100 条待处理审批里由 `seed-hardened-mock` 种下的（`chat_id` 以 `e2ehardened` 开头或 `agent_id` 为 `e2e-hardened-automode`）；`is_local_mode()` 守卫，非 local 返回 404） | ✅ |
| `knowledge_patch.py` | 辅助 | 知识补丁审批通过后的 Wiki/Procedural 规则写入处理 | ✅ |
## 路由（前缀 `/api/v1/approvals`）

| 方法 | 路径 | 职责 |
|------|------|------|
| GET | `` | 分页列出 pending（`limit` 1–100，`offset`）；排除无 `thread_id` 的后台 growth draft |
| POST | `/credentials` | 按 `chat_id` + `command` 内存暂存一次性执行凭据（会话键 `chat_session_id(chat_id)`，绑定 `command_digest(command)`，TTL 上限 600 秒，任一键非法则整体拒绝），返回 handle_id 引用，无密文落地与回显 |
| POST | `/credentials/wipe` | 按 `chat_id` + `handle_ids` 立即销毁用户撤回或被拒绝/改写的审批所暂存的凭据 |
| POST | `/{approval_id}/resolve` | 单条决策：`decision`（`approve`/`deny`/`reject`→`deny`）、`edited_payload`、`comment`（外部 Agent 权限请求的拒绝理由会交还给 Agent）、`allow_always`（bool 或 `{tool,args,pattern,duration,ttl_seconds}`；对外部 Agent 权限请求，批准时带 `allow_always` 表示采纳它提议的常驻规则，只有受信连接可以，其余 409 `reason=remote`，见 `rule_offer.py`）；有 `thread_id` 时发布 `APPROVAL_RESOLVED`；`outbound_draft`、`external_agent_permission` 在 `resolve_approval` 之后直接返回（无 Agent 运行可恢复，不发「空闲」） |
| POST | `/batch-resolve` | 批量 `approval_ids` + `decision`；逐条 resolve 并对有 `thread_id` 项发事件；`external_agent_permission` 项只 resolve（唤醒等它的回合），不发事件、不发「空闲」；其中 `execute` / `delete` / `move`（severity `high`）与破坏性命令按既有规则要求高危确认 |
| POST | `/test/seed-mock` | local/test only（`test_routes.py`）：创建 chat + inline pending approval，返回 `push_url`（Chrome push deeplink E2E） |

## 契约要点

- **全局 Drawer recovery**：仅 `ApprovalRegistry.list_pending` 过滤后的项；growth inbox 走 `GET /api/v1/skills/drafts`。
- **Web `subagent_approval`**：子智能体的审批以聊天流的 `tool_approval_request` 送达（待审调用只在载荷的 `actionRequests` 里，没有派生副本），在聊天页对话框作答，不建 `ApprovalRegistry` 记录；只有已进抽屉的记录（`approval_required` 事件、开发样例）才由前端 `resumeDrawerApprovalStream` **先于**本接口 resolve。
- **一次性凭据与审批决策解耦**：暂存发生在批准之前、绑定的是用户所见的命令文本；`resolve` 不携带也不处理凭据 handle。命令被改写后不再匹配摘要，凭据不会送达，由前端在编辑/拒绝时调用 wipe 销毁。
- **IM 渠道**：审批回调由 `channels/routing` 下发 `Command(resume=...)`，不经本 REST 路径。
- **配对手机**：按会话的入口在 `api/chats/chat/approvals.py`（`/api/v1/chats/{chat_id}/approvals…`，移动闸门把它绑定到令牌所属的会话），只开放外部 Agent 权限请求的列出与决定；全局的 `/api/v1/approvals` 不对配对令牌开放。

## 模块依赖

- `app.services.approvals.registry` — `ApprovalRegistry`
- `app.services.agent.streaming_support.multiplexer` — `WorkspaceMultiplexer`（resolve 后发布 `idle` 清除侧边栏 `awaiting_approval` 状态）
- `myrm_agent_harness.agent.types` — `Command`（渠道 resume 路径）
