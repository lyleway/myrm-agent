# core/kanban/ 模块架构

## 架构概述

Kanban 持久化适配器层 + 完成验证器。实现 Harness `KanbanStore` 和 `CompletionVerifier` Protocol。
使用 SQLAlchemy ORM 将看板、任务、运行记录、事件、依赖边(TaskEdge)持久化到 SQLite。

## 文件清单

| 文件/目录 | 地位 | 职责 | I/O/P |
|----------|------|------|-------|
| `__init__.py` | 入口 | 空模块标记 | ❌ |
| `criteria.py` | ✅ 核心 | `completion_criteria` 严格共享校验：`None` 未配置；显式 `""`/`[]`/空白/混合坏项整组抛 `CriteriaValidationError`；拒绝通过 metadata / metadata_patch 覆写条件；创建、更新、执行期与 DTO 共用 | ✅ |
| `judge_verdict.py` | ✅ 核心 | 判官回复严格单对象 JSON 解析（`json.loads` + 拒重复键 + 拒 `NaN`/`Infinity`/`-Infinity`，禁正文夹带/多对象/尾逗号/json_repair；`done` 原生 bool、`reason` str、`comments` 对象列表） | ✅ |
| `verification_target.py` | ✅ 核心 | 解析任务候选目录（含分支 worktree 目录回退）并读取实际仓根/分支/提交；目录不存在或不可读返回 `readable=False` 供核验器 fail-closed | ✅ |
| `verifier.py` | ✅ 核心 | CompletionVerifier 实现 — fail-closed 核验器：三层结局（unconfigured / quality_failed / judge_unavailable），shell 条件绑定候选目录与仓/版本/提交证据（自身 `timeout_seconds` 独立于判官 60s 超时），已通过结果仅在单次 `verification_cycle` 内缓存（判官重试不重跑、新一轮 Worker 运行必重验），Shell infra 故障映射 judge_unavailable 不重派 Worker，semantic judge 的 LLM 调用单独 `asyncio.wait_for(VERIFICATION_TIMEOUT_SECONDS)` 约束超时并映射 judge_unavailable，严格解析（共享宽松解析器保持原样），结果截断/不可读/判官故障/无效裁决全拒并记录仓、版本、提交、目录、条件与结果 | ✅ |
| `verifier_support.py` | ✅ 辅助 | 核验器纯 helper：`_trim_result_for_judge` 预算截断（保留给解析契约测试）、`_target_record` 证据记录、`_criteria_evidence` 准则证据归一、`_shell_cache_key` 缓存键、`_judge_unavailable_result` 判官不可用结果构造 | ✅ |
| `adapters/` | ✅ 核心 | 持久化适配器子包 | — |
| `adapters/__init__.py` | 入口 | 导出 SqlAlchemyKanbanStore | ✅ |
| `adapters/sqlalchemy_store/` | ✅ 核心 | KanbanStore 的 SQLAlchemy 实现，按实体拆 7 个 mixin：Board/Task/Run/Event/Edge CRUD、claim、heartbeat、zombie、DFS cycle detection、`batch_task_stats`、`list_board_edges`、`count_tasks_by_agent`、`oldest_ready_age_seconds`、`reset_stale_running_tasks`、`earliest_scheduled_until`；类无实例状态，每个方法独立 session。见 [adapters/sqlalchemy_store/_ARCH.md](adapters/sqlalchemy_store/_ARCH.md) | ✅ |
| `adapters/sqlalchemy_mapping.py` | ✅ 辅助 | ORM Model ↔ Domain Entity 双向映射函数（含 `specify_max_tokens` / `auto_specify_on_create` / `default_workdir` / `block_recurrence_limit` 看板设置字段，`workspace_path` / `branch` 任务字段，`get_attachment_ids` / `set_attachment_ids` 附件 ID 读写） | ✅ |

## 依赖关系

### 内部依赖
- `myrm_agent_harness/toolkits/kanban/types`：域类型定义（含 `VerificationOutcome`、带 evidence 的 `VerificationResult`）
- `myrm_agent_harness/agent/goals/verification/base`：VerificationResult / VerificationEvidence 类型
- `myrm_agent_harness/agent/goals/verification/shell`：ShellCriterion（sandbox 命令验证，显式接收候选目录与版本上下文）
- `myrm_agent_harness/api.git_workspace`：`repository_status` 读取实际仓根/分支/HEAD
- `app/database/models/kanban`：ORM 模型
- `app/database/connection`：数据库会话管理
- `app/services/agent/platform_config`：`load_platform_llm` semantic judge

### 被依赖方
- `app/services/kanban/`：KanbanService 使用 SqlAlchemyKanbanStore + KanbanCompletionVerifier

## completion_criteria 格式

支持两种格式（`None` 表示未配置，显式空值与混合坏项整组拒绝）：

1. **纯文本**：`"确保报表文件已生成"` → 仅 LLM semantic judge
2. **结构化列表**：`[{"type": "shell", "command": "test -f /output.csv"}, {"type": "semantic", "criteria": "报表包含完整数据"}]` → shell 先验（零 LLM 成本，绑定候选目录与仓/版本/提交）+ semantic 后验；判官超时/异常/无效裁决归 `judge_unavailable`，证据截断/不可读或质量不达标归 `quality_failed`
