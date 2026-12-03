# api/checkpoint/

## 架构概述

LangGraph checkpoint 管理 HTTP 层。上级文档：[../_ARCH.md](../_ARCH.md)。

文件快照读写统一走 harness `create_file_snapshot_store()`（git 环境→ShadowGit bare repo、无 git→LocalFile fallback），与 `SnapshotInterceptor` 同源，避免"写 shadow git、读 local"断链。`POST /file-snapshot/create` 以 `SnapshotTrigger.MANUAL` 创建用户手动版本点（快照面板「创建版本」入口）；存储拒绝的工作区（目录不存在、根目录或主目录、文件过多）是调用方的输入问题，回 422 并带稳定码 `detail.code`（`workspace_missing` / `workspace_root_or_home` / `workspace_too_many_files`），前端按码给出本地化原因，存储自身故障仍回 500。快照列表卡片上的外部影响标记，以及还原成功后随通知交给 Agent 的外部影响，都读自服务层的影响账本（`app/services/checkpoint/snapshot_effects.py`）：恢复点在回合开始时存下、之后才有动作上报影响，所以影响按恢复点 id 记在账本里，不在快照元数据里。

损坏的 subagent checkpoint：`delete` 容错删除损坏文件（异常类型 `CheckpointCorruptedError` 由 harness `saver.load` 抛出，router 捕获映射），损坏文件不阻塞用户清理。

`GET /list` 暴露 `task_description` 字段：shutdown 保存的 checkpoint 同步状态提取无法恢复 LangGraph 消息，无法真正续跑，因此前端统一提供**「重新发起（Re-initiate）」**入口——用保存的任务描述填充聊天输入框，让用户重跑该任务；subagent 树与设置页两个入口行为一致。`CheckpointInfo` 不返回可恢复性字段（前端无消费者，UI 不区分可恢复性）。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | Checkpoint management API package. | ✅ |
| `schemas.py` | 模型 | Pydantic request/response schemas for checkpoint & file snapshot APIs. | ✅ |
| `router.py` | 路由 | Checkpoint and file snapshot management REST API（含 file-snapshot 手动 create/restore/diff/delete/cleanup/list）。 | ✅ |
| `airbag.py` | 路由 | Task safety airbag REST endpoints for unattended autonomous runs. | ✅ |
| `_snapshot_notify.py` | 辅助 | Agent rollback notification via restore_inbox（恢复后通知 Agent 上下文变化）。 | ✅ |
