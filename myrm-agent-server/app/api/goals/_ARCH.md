# api/goals/

## 架构概述

长时 Goal 编排 HTTP 层。提供单会话 Goal 操作（暂停/恢复/取消/预算/subgoal/约束/计划进度/队列）和全局跨会话 Goal 聚合接口。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | Goal API exports. | [Pass] |
| `router.py` | 主路由 | Goal HTTP 聚合端点：`GET /goals/active`（某个会话的提供者抛出意外异常时跳过该会话、其余照常列出，并以 WARNING 点名它；会话在存储里的索引读不出来时，由 `GoalStorage` 点名（同一会话每 10 分钟一次），该会话按没有目标处理）；`POST /{session_id}/status` 的生命周期操作（暂停/恢复/取消/批准/驳回/等待/结束等待）与 `POST /{session_id}/budget` 都点名它所面向的目标（请求体 `goal_id`，即卡片显示的那一条）：经 `guards.load_named_goal` 取到该目标（不存在、别的会话的、白名单外的 id 一律 404 `Goal not found`），再由 `goal_controls.judge_control` 按目标当前状态裁决——可执行则交 `controls.apply_control` 落地，目标已处在该操作的终点则直接成功且不写入，其余一律 409 `goal_state_conflict` 且不写入；预算只给仍可运行的目标追加（已结束的目标 409，追加量必须为正）；同一会话的这类请求经 `guards.control_lock` 串行，同时到达的重复恢复只启动一个回合；写入时目标内核抛出的 `ValueError`/`IndexError` 是 409 而不是 500；子路由挂载（路由器级依赖先过特性门控，再由 `require_safe_path_ids` 把关：任一路径参数（会话 id、排队目标 id、子目标序号）在白名单外的请求，含子路由的端点一律 404、不触达存储）；各端点经 `GoalRegistry.resolve_provider` 取 provider：会话有运行中的回合就用已注册的，回合之间则读存储，不注册临时对象；草拟 `objective` 与复核驳回的 `note`（客户端随后把它作为反馈发给智能体）先过风控闸门（`reject_if_risky`，命中 400 `risk_held`，目标留在待复核），再存储或交给模型 | [Pass] |
| `plan.py` | 路由与重演 | `GET /{session_id}/plan`，聊天显示的计划：先读该 chat 在工作区里的清单，读不到再由活跃分支消息重演 | [Pass] |
| `schemas.py` | 模型 | 目标状态/草拟/预算/子目标端点的请求与响应体，与 `router.py` 的行为代码分开；状态、预算、子目标请求都带 `goal_id`，状态请求的 `action` 是 `GoalControl` 枚举（未知动作 422） | [Pass] |
| `guards.py` | 守卫 | 目标请求的共用守卫：`load_named_goal`（按 id 取本会话的目标）、`require_open_goal`（已结束的目标 409）、`state_conflict`/`goal_busy`（409 与结构化 `code`：`goal_state_conflict`/`goal_busy`，与 `shared/config/goal_controls.json` 的 `refusal_codes` 一致）、`goal_write_errors`（目标内核的 `ValueError`/`IndexError` → 409，其余记日志后 500）、`control_lock`（按会话串行的锁，只在请求持有或等待时存在；只排序本进程的 HTTP 请求，不阻塞智能体回合自己的写入） | [Pass] |
| `controls.py` | 落地 | `apply_control`：每个操作的写入——暂停/取消同时中断进行中的回合；恢复先有界等待被叫停的回合收尾（等不到 409 `goal_busy`）再回到 active 并启动继续运行的无人值守回合；驳回清空验证重试后回到 active；额度上限等待的结束经 `usage_limit_resume.resume_goal_after_usage_limit`；会话已有另一条运行中的目标时，任何让目标回到 active 的操作 409 | [Pass] |
| `subgoals.py` | 路由 | 子目标增/删/清空端点，点名目标（`goal_id`）；删除按序号加客户端所见的 `created_at` 定位，列表在此期间变了则 409 而不是删到别的子目标；已结束的目标不再接受子目标编辑；添加的文本先过风控闸门 | [Pass] |
| `queue.py` | 路由 | Goal 队列管理（查询、取消、重排）端点；provider 经 `GoalRegistry.resolve_provider` 解析 | [Pass] |
| `constraints.py` | 路由 | Goal 约束管理与目标动态热编辑端点；写入前文本经 `reject_if_risky` 过风险闸门（命中返回 400 `risk_held`，原文不落库）；provider 经 `GoalRegistry.resolve_provider` 解析 | [Pass] |

## 关键常量

- `NON_TERMINAL_GOAL_STATUSES`: 7 种非终态状态的 frozenset，定义在 `app/services/agent/goals/goal_controls.py`，本路由与 statistics/router/activity.py 复用
