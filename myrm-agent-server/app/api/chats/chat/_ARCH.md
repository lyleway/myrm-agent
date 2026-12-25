# api/chats/chat/

## 架构概述

单会话消息与流式子路由。上级文档：[../../_ARCH.md](../../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 挂载子路由；**优先**挂载 `../test_fixtures`（E2E seed 路由） | ✅ |
| `catchup.py` | 模块 | Catchup inbox: `GET /catchup` lists non-trashed, non-incognito web chats holding something the user has not seen (`Chat.last_read_at` is the user's last presence; an active agent reply newer than it, a running turn, a pending approval, or a failed/cancelled turn from `RunDigestStore.terminal_failures()` newer than it). A chat whose `last_read_at` is NULL counts as read until a turn is running, blocked or failed. `status` priority: `waiting_for_approval` > `running` (`AgentGateway.active_session_ids`) > `error`/`stopped` > `completed`. Each brief is bounded (`catchup_brief`: prompt/reply previews, files, tool counts, `needs_from_user` code) and typed by `CatchupItem`. `updated_at` carries an explicit UTC offset (the stored naive UTC would be read as local time by a browser). `POST /{chat_id}/read` stamps presence with `utcnow` and pins `updated_at` so reading never reorders the sidebar; 404 for an unknown chat. | ✅ |
| `compaction.py` | 模块 | 手动压缩的受理与查询（`POST /{chat_id}/compact` 返回 202 与运行 id，压缩在后台运行，同聊天进行中的再来请求加入它（拿到同一个 id）；`GET /{chat_id}/compact/runs/{run_id}` 返回该运行的 `running` / `succeeded` / `failed`，登记里没有或属于别的聊天的 id 返回 404，运行登记见 `app/services/chat/compact/run.py`）、压缩摘要、归档只读、context pins/branches CRUD、snapshot bookmark fork | ✅ |
| `copilot.py` | 模块 | Co-Pilot API：run-digest GET、advisor ask/messages/clear（提问先过风控闸门，被拦返回 400 `risk_held`，既不入线程也不调模型） | ✅ |
| `core/` | 模块 | 会话核心路由，按资源拆 4 个子路由（crud / recall / pins / session）：列表（分页/来源/项目过滤）、创建/更新/删除、批量删除、`/recall/search`（@chat SSOT）、`/recall/entries`、recall exclusion、置顶与排序、Fission 拓扑、workspace、session-skills、active-MOA preset、delivery contracts、tags；出口仍只导出 `router`。见 [core/_ARCH.md](core/_ARCH.md) | — |
| `session_access_roots.py` | 路由 | 会话目录授权端点：`POST /{chat_id}/session-access-roots`（桌面拖拽授权；可写危险根、部署边界外的路径等被服务端拒绝的授权答 403）与 `PATCH`（撤销）；路径按原文使用、不去空白（名字以空格结尾的文件夹授予与撤销的是它本身），撤销只撤路径点名的那个根（已被删除的文件夹仍按原路径撤销，指向文件的路径不撤销装着它的文件夹），请求模型只拒绝全空白的路径（422） | ✅ |
| `fork.py` | 模块 | Fork conversation from specific message index；`full_clone` 且请求带 `isolate_workspace`（或父会话已在隔离副本里工作）时，分支按父会话已提交的状态切出自己的 git worktree 并在响应里返回 `isolation`；切不出全部副本则丢弃刚建的分支并 409（`fork-not-isolated`）；`acceptance_verifier` 分支不隔离，仍看父会话的目录；分叉落定工作区后写子会话清单（`seed_todos_in_workspace`，写失败只记 WARNING，分叉照常返回）。 | ✅ |
| `handoff.py` | 模块 | Web→Channel handoff API. | ✅ |
| `import_session.py` | 模块 | 粘贴或上传的转录本（JSONL 或纯文本）纯净导入与即刻续聊 API，支持文件上传与文本流解析，自动脱敏并保持静态 Prompt Cache 前缀；转录自带的 cwd 不可信，过宽或不存在时丢弃（回到会话自己的沙箱工作区；经 `resolve_recorded_workspace`，与本机会话导入同一闸门），显式 `target_workspace` 过宽则 400 | ✅ |
| `rewind.py` | 模块 | Rewind conversation to before a user message; optional `scope` (conversation/files/both) reverts file snapshots and returns reverted-file details. Answers 409 while a turn holds the chat, an IM turn is running in it, or the gateway is draining. | ✅ |
| `messages.py` | 模块 | Message search (FTS5), paginated loading, focus-flush, turn outline (`GET /{chat_id}/outline`), export (metadata + messages without the system's wake notices + agentInfo + toolCallDetails + usageSummary + toolSummary + full-structure secret redaction). `GET /{chat_id}/messages` 与导出里每条消息的 `createdAt` 带 UTC 偏移，守门测试 `tests/api/chats/test_messages_created_at_offset.py`；游标分页、reasoning 并入 `metadata.reasoning_content`、清空，以及搜索/读取/清空/导出失败的 500 应答见 `tests/api/chats/test_chat_messages_api.py`，大纲路由见 `tests/api/chats/test_chat_turn_outline_api.py`。 | — |
| `export_helpers.py` | 模块 | Chat export 数据载荷聚合（工具统计/工具详情/智能体元数据）与凭据脱敏：整个载荷（含字典键）按字段名遮蔽，超深容器换成标记而不是原样导出；工具参数在拼成一行摘要之前先按字段名遮蔽；工具详情的 `turnIndex` 是调用所属回复在被导出的 assistant 消息里的序号（重新生成后被丢弃的回复不导出、不占号），回复时间经 `as_utc` 取 epoch；守门测试 `tests/api/chats/test_export_chat_turn_attribution.py`；工具参数摘要截断、回复序号兜底、智能体身份块见 `tests/api/chats/test_export_helpers.py`。 | ✅ |
| `title.py` | 模块 | 会话标题：`PUT /{chat_id}/title`（手动改名）与 `POST /generate-title`（按内容生成标题） | ✅ |
| `trash.py` | 模块 | Chat trash (recycle bin) API endpoints. | ✅ |
| `share/` | 子包 | 会话分享（时间受限只读公开链接，支持可选密码）：`manage.py` 创建/撤销/状态、`public.py` 公开页与密码门；详见 [share/_ARCH.md](share/_ARCH.md) | ✅ |
| `turn.py` | 模块 | Turn lifecycle: regenerate（`instruction` 引导文本先过风控闸门，被拦返回 400 `risk_held`，上一轮回答保持活动；它随后作为 `regenerate_instruction` 进入聊天流，那里再单独过一次闸）, sibling switch/list, truncate-after (edit-resend). 无 HTTP retry/undo：WebUI 的回退走 `rewind.py`（按消息 id 定位 + 确认），IM `/retry`·`/undo` 与压缩耗尽回滚直接调用 `ChatService.retry_last_turn`/`undo_last_turn`。 | ✅ |
| `trajectory.py` | 模块 | `GET /{chat_id}/trajectory` — 抽取多轮执行轨迹（包含 tool_calls、参数、耗时、Token 与错误分类），供前端跨会话时序瀑布流与双轨 Diff 对比消费。 | ✅ |
| `replay.py` | 模块 | `POST /{chat_id}/replay` — 会话重放与确定性验证接口，计算工具调用序列对齐率、Jaccard指数与确定性得分（0.0 ~ 1.0）。 | ✅ |
| `export_pack.py` | 模块 | `HEAD & GET /{chat_id}/export-pack` — 会话事件日志、子Agent日志与工件文件的自包含 ZIP 导出管道：`redact_secrets`（默认开启）遮蔽事件日志里的凭据，工件按原样放入；ZIP 分块输出，但日志与工件整体读入内存；附 SHA256 清单。 | ✅ |
| `memory_extract.py` | 模块 | `POST /{chat_id}/memory/retry-extract` — 对最近一轮 user/assistant 重新调度 memory extract；incognito / 无效 turn → 400；chat 不存在 → 404；返回 `scheduled` / `already_in_flight` | ✅ |
| `thought_control.py` | 路由 | 思考链提前收敛与主动停止干预控制端点（`POST /{chat_id}/stop-thinking`），遏制长思考死循环与无限推理，强制提前作答 | ✅ |
| `command_matrix.py` | 路由 | 系统指令矩阵目录（`GET /commands/matrix`）与基于会话状态机的情境感知智能推荐芯片端点（`POST /{chat_id}/commands/suggest`） | ✅ |
| `approvals.py` | 路由 | 配对手机在本会话的审批：`GET /{chat_id}/approvals`（本会话待办的外部 Agent 权限请求，加上只报数量的其余待办 `desktop_only`）与 `POST /{chat_id}/approvals/{approval_id}/resolve`（只收 `decision`，理由、编辑、常驻规则一律 422；非本会话、非可决议类型或已定案答 404）；会话绑定由移动闸门 `app/remote_access/mobile_gate.py` 负责 | ✅ |

