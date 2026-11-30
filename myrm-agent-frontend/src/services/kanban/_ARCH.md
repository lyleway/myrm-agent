# kanban/ 模块架构

## 架构概述

`@/services/kanban` 的分片实现：按接口域拆成类型、看板、任务、赛马、动态、依赖图、分诊、流水线八个文件，上一级的 `kanban.ts` 是门面，只做 `export *`。组件与测试只从 `@/services/kanban` 导入（测试用 `vi.mock('@/services/kanban')` 替换的就是门面）；分片之间只共享 `types.ts` 里的类型，没有循环引用。

## 文件清单

| 文件           | 职责                                                                                                                                                                                                                                                                                                                                                                                                   |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `types.ts`     | 领域类型：`TaskStatus` / `TaskPriority` / `BlockKind`，`ExternalPermissionMode`（`safe` 先询问，`allow_all` 让该 Agent 无人询问地做事），`BoardSettings`（9 个字段，含 `block_recurrence_limit`，与后端 `BoardCreate` / `BoardUpdate` schema 对齐），`KanbanBoard` / `BoardSummary`，`KanbanTask`（`external_agent` 是交给用户的外部 Agent，与 `agent_id` / `model_override` / `goal_mode` 互斥；`external_permission_mode` 只读），验收标准 `CompletionCriteria` 与 `completionCriteriaToText`，诊断类型，`TaskRun`，`TaskEvent` |
| `boards.ts`    | `/kanban/boards*`：`listBoards({ projectId })` 带项目 ID 时只列该项目的看板，`createBoard({ project_id, milestone_id })` 把看板挂到项目与里程碑，另有读取、更新、删除与摘要                                                                                                                                                                                                                                  |
| `tasks.ts`     | `/kanban/boards/{id}/tasks*` 与 `/kanban/tasks/{id}/*`：`listTasks`（按状态 / 智能体 / 来源聊天过滤，分页）、`createTask`、`getTask`、`updateTask`、`moveTask`、`promoteTask`、`reclaimTask`、`deleteTask`、`approveTask`、`rejectTask`、`retryTask`、`bulkAction`；`createTask` 的 `external_permission_mode` 只在创建时随 `external_agent` 提交，`updateTask` 不接收它；`getExternalAgentAvailability`（`GET /kanban/external-agents/availability`：服务端是否允许这个连接指挥外部 Agent，请求失败按不许可，前端据此不发会被 403 拒绝的请求）；任务元数据的两个约定键 `KANBAN_SOURCE_CHAT_METADATA_KEY` / `KANBAN_COMPLETION_INTENT_KEY` 与 `hasKanbanCompletionIntent` |
| `race.ts`      | 赛马（`/kanban/boards/{id}/tasks/{id}/race*`）：`raceEstimate` → `raceStart` → `raceLanes` → `raceDecide`，`raceLaneChanges` / `raceLaneFile` 查看某条 lane 的改动与文件；`RaceLaneSpec` / `RaceLane` 带 `external_agent`                                                                                                                                                                                  |
| `activity.ts`  | 任务与看板上发生过的事：`listRuns`、`listEvents`、`listBoardEvents`、`addComment`、`getTaskDiagnostics`                                                                                                                                                                                                                                                                                                  |
| `graph.ts`     | 依赖图：`listBoardEdges`、`listDependencies`、`listDependents`、`addDependency`、`removeDependency`；计划修订 `reviseBoardPlan`（`POST /kanban/boards/{id}/replan`）                                                                                                                                                                                                                                       |
| `triage.ts`    | 分诊（TRIAGE）：`specifyTask`（可只预演）→ `applySpec`、`specifyAllTriage`，`decomposeTask` → `applyDecompose`                                                                                                                                                                                                                                                                                              |
| `pipelines.ts` | 流水线模板：`listPipelines`、`getPipelineDetail`、`estimatePipeline`、`instantiatePipeline`                                                                                                                                                                                                                                                                                                                |

## 依赖

- `@/lib/api`（`apiRequest`）
- 父模块 [services/_ARCH.md](../_ARCH.md)
