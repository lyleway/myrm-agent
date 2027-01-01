# toolkits/kanban/types/

## 架构概述

看板领域值对象：枚举、metadata 约定、数据模型与运行记录分层，`__init__.py` 是唯一门面。上级：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 导出全部类型、枚举、派生集合与 metadata 助手 | ✅ |
| `enums.py` | 核心 | 任务状态、阻塞类型、优先级、运行/事件/执行结果/验证结局（`VerificationOutcome`：unconfigured/passed/quality_failed/judge_unavailable）枚举与派生集合 | ✅ |
| `metadata.py` | 辅助 | 来源会话与完成意图的 metadata 键与读写；运行用量交接：宿主在运行结束时把 token 用量与费用（`KANBAN_RUN_TOKEN_USAGE_KEY` / `KANBAN_RUN_COST_USD_KEY`）写到库里的任务上，派发器收尾时用 `take_run_usage` 取走并记入这次运行（派发器读回的是库里的任务，写在传给 runner 的那个对象上的值到不了这里） | ✅ |
| `models.py` | 类型 | 看板、任务、依赖边与附件；任务的 `external_agent` 是宿主按名字注册的运行时，设置后宿主在那里运行任务而不是自己的 worker（此时 `agent_id` 与 `model_override` 不适用），名字的含义归宿主，harness 只携带；`external_permission_mode`（`ExternalPermissionMode`：`safe` 或 `allow_all`，默认 `safe`）是这个任务的外部 Agent 无人询问时的放行档位，由人在创建这张任务时定下，每档的含义归宿主，harness 只携带；`set_external_agent` 换一个外部 Agent（或交还宿主自己的 worker）时把档位退回 `safe`，人对一个 Agent 的放行不会落到另一个上；任务的 `extra_repos` 是工作目录之外的其余仓库文件夹（创建时定下），同样只携带，含义归宿主 | ✅ |
| `records.py` | 类型 | 任务被认领、执行、留痕与收尾时产生的记录：声明（`TaskClaim`）、运行（`TaskRun`）、事件（`TaskEvent`）、校验与执行结果（`VerificationResult` 带 `outcome`/`evidence`/`retryable` 与 `resolved_outcome`、`TaskExecutionResult`）与超时异常 | ✅ |

## 依赖关系

- `models.py` → `enums.py`
- `records.py` → `enums.py`
