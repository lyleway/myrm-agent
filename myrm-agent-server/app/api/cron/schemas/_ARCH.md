# app/api/cron/schemas 子包架构

定时任务 API 的请求/响应契约。按 API 区域分模块，`__init__.py` 聚合全部 39 个模型，`app.api.cron.schemas` 导入路径不变。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 聚合 re-export 全部 cron 模型 | — |
| `delivery.py` | 核心 | 交付目标与其测试请求/响应 | ✅ |
| `triggers.py` | 核心 | 调度、监控、失败告警与各类触发器（事件/系统事件/Webhook）的创建与响应，含事件派发请求 | ✅ |
| `jobs.py` | 核心 | 任务创建/更新、任务与运行响应（任务响应带 `paused_reason`：调度器自行暂停的原因，可空）、列表响应（含字段校验）；`MobileCronJobSummary` / `MobileCronJobsListResponse` 为配对手机显式白名单摘要模型，只含调度与状态标识字段（id/name/job_type/status/schedule/next_run_at/last_run_at/last_status/last_error/consecutive_failures/paused_reason/created_at/updated_at），不含投递密钥、触发器、提示词或命令 | ✅ |
| `usage.py` | 核心 | 用量统计（总览 / 按天 / 按任务 / 按模型） | ✅ |
| `operations.py` | 核心 | 心跳开关与状态（状态带 `paused_reason`，开关关着又不是用户关的时候说明原因）、前置条件检查与任务的投递健康度（`DeliveryHealthResponse`） | ✅ |

## 依赖关系

- 上游：`pydantic`
- 下游：`app/api/cron/*` 路由、`app/core/cron/*`（构造响应）
