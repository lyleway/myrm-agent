# api/kanban/ 模块架构

## 架构概述

Kanban 看板 REST API：Board/Task CRUD、状态迁移、依赖边、Specify/Decompose TRIAGE 编排、批量操作、诊断与 Pipeline 模板实例化。业务编排见 [services/kanban/_ARCH.md](../../services/kanban/_ARCH.md)；持久化见 [core/kanban/_ARCH.md](../../core/kanban/_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 导出 `router` | — |
| `http_common.py` | 核心 | 共享 `APIRouter(prefix=/kanban)`、DTO 转换、附件装配 | ✅ |
| `extra_repos.py` | 核心 | `resolve_extra_repos`：创建任务时校验请求里的其余仓库——每个都过与工作目录同一道工作区闸门且必须已存在，彼此与工作目录都不重复、不互相包含（一个任务一个仓库一份 worktree、一个分支名），至多 `MAX_EXTRA_REPOS`（8）个，任务得有工作目录（自己的或看板默认的）可依；失败返回 400，`extra_repos` 字段上给出原因（`too_many` / `needs_working_folder` / `overlapping_repos`，或工作区闸门的 `too_broad` / `dangerous` / `not_a_directory` / `not_absolute`） | ✅ |
| `risk_text.py` | 辅助 | 风控文本提取：`criteria_texts`（字符串或 semantic 项文字；shell 命令不过闸，畸形值留给严格校验器拒绝）与 `metadata_texts`（嵌套移交元数据里的全部字符串） | ✅ |
| `router.py` | 入口 | 聚合 `routes/*` 到 `http_common.router` | ✅ |
| `schemas/` | 子包 | Kanban API Pydantic 模型，按 API 区域分 10 个模块、`__init__` 统一 re-export（`BoardCreate`/`BoardUpdate` 含全部 9 个 `BoardSettings` 字段，含 `block_recurrence_limit`；Race / Pipeline / PlanRevision / Spec / Decompose 各一模块）。见 [schemas/_ARCH.md](schemas/_ARCH.md) | ✅ |
| `pipeline_router.py` | 路由 | Pipeline 模板列表/详情/实例化（独立 router） | ✅ |
| `routes/` | 路由 | 分域端点注册 | [routes/_ARCH.md](routes/_ARCH.md) |

## 挂载（`app/api/router.py`）

- `kanban_router` → `/api/v1` + `http_common` 的 `/kanban` 前缀
- `kanban_pipeline_router` → 同上（`pipeline_router` 自带 `/kanban` 前缀）

## 路由总览（前缀 `/api/v1/kanban`）

| 域 | 端点摘要 |
|----|----------|
| Boards | `GET/POST /boards`（GET 支持 `project_id` 过滤；POST 支持 `project_id` / `milestone_id` 作用域绑定与全部看板设置（含 `block_recurrence_limit`））；`GET/PATCH/DELETE /boards/{id}`（PATCH 支持 settings 部分更新，settings 变更时热刷新运行中 dispatcher）；`GET .../summary`；`GET .../events` |
| Tasks | `GET/POST /boards/{id}/tasks`（GET 可选 `source_chat_id` 按来源会话过滤；POST/PATCH 的 `completion_criteria` 经共享严格校验（`null` 清除、`[]`/空白/混合坏项整组拒绝，`metadata`/`metadata_patch` 不得覆写）；POST body 可选 `metadata` 合并入 task.metadata，如 `source_chat_id`；可选 `workspace_path`（任务自己的工作目录）、`branch` 与 `extra_repos`（任务横跨的其余仓库，创建时定下、之后不改，列表与详情都带这三项））；`GET/PATCH/DELETE /tasks/{id}`（`external_agent` 把任务交给用户的外部 Agent，与 `agent_id` / `model_override` / `goal_mode` 互斥；POST 可选 `external_permission_mode`（`safe` 默认，或 `allow_all`：人在创建这张任务时让这个 Agent 无人询问地做事，需要同时指定 `external_agent`，只能在创建时定，PATCH 不接受它，换一个外部 Agent 或交还 worker 会退回 `safe`，创建它与指定外部 Agent 同走 `require_host_trust`，列表与详情都带这一项）；指派它、以及改变已在外部 Agent 上的任务所收到的指令（PATCH、评论、加依赖）要求本机或托管连接，见 `routes/_ARCH.md`）；`POST .../move`（IN_REVIEW 进出守卫：手动 move 出入均 409）；`.../approve`（IN_REVIEW→COMPLETED，非 IN_REVIEW 幂等 200）、`.../reject`（IN_REVIEW→READY，reason 必填回写 error + retry_count 重置，非 IN_REVIEW 幂等 200）；`.../retry`（FAILED→READY，无请求体，重置重试预算，非 FAILED 幂等 200）；`.../promote`、`.../reclaim` |
| Bulk | `POST /boards/{id}/tasks/bulk-action`（move/archive/reassign/delete，单次 `task_ids` 1–100 个、前端按每段 25 个顺序发送，逐条返回结果、允许部分成功；move 不接受 force——依赖未满足的任务在自己那一行失败，强制晋升只存在于单任务 move 接口；reclaim 会中止运行中的 agent，只提供单任务入口） |
| Meta | runs/events/comments/diagnostics；board/task 依赖边 CRUD |
| Specify | `POST /tasks/{id}/specify`；`.../apply-spec`；`POST /boards/{id}/specify-all` |
| Decompose | `POST /tasks/{id}/decompose`；`.../apply-decompose`（扇出时子任务标题过风控闸门，与 `create_task` 一致，被拦返回 400 `risk_held`、不建任何子任务；正文是模型生成、界面只读，不过闸） |
| External agents | `GET /external-agents/availability`：此连接能否把任务交给外部 Agent（本机与托管部署为 true；远程暴露的连接与无法判定的连接为 false，判定与指派任务时的闸门是同一个函数 `may_direct_external_agents`）。前端据此决定是否提供「由谁执行」选项，不向会被拒绝的写请求发出请求；被拒绝的写请求回 409 而不是 403——前端把任何 403 当作登录失效并登出，而这个连接仍然登录着 |
| Race | `GET /boards/{id}/tasks/{task}/race/estimate?lanes=N`；`POST .../race`（2-5 lane，需 `confirm_cost`）；`GET .../race`（lane 状态+token）；`POST .../race/decide`（winner 合并+loser 归档）；`GET .../race/winner` |
| Pipeline | `GET /pipelines`；`GET /pipelines/{skill_id}`；`POST /boards/{id}/pipeline/instantiate` |

## 模块依赖

- `app.services.kanban.KanbanService` — 业务编排
- `app.services.kanban.diagnostics` — 任务诊断引擎
- `app.services.kanban.pipeline.instantiator` — Pipeline 确定性实例化
- `app.services.risk.refusal` — 任务标题 / 描述 / 评论 / 结果 / 驳回与回收理由 / 拆解子任务标题的风控拒绝
- `myrm_agent_harness.toolkits.kanban.types` — 域类型与状态枚举
