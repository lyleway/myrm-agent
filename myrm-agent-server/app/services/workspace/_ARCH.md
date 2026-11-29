# workspace 服务模块

## 架构概述

Project vault 工作区辅助服务。Epic #1 P1：服务端目录变更检测，经 AppEvent SSE 推送 WebUI 文件树自动刷新。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `workspace_path_policy.py` | 核心 | 工作区路径的唯一闸门：`resolve_workspace_path`（绝对路径 / 危险目录 / 范围过大（含家目录、盘符根、`/` 与应用状态目录 `state_dir` 本身及其上级）/ 非目录四类拒绝，错误带 `issue`）、`is_workspace_root_grantable`（读侧：已存储的工作区是否仍可交给沙箱做写根；与闸门共用同一范围判据 `_is_too_broad`，含 `state_dir`，所以「能绑定」与「仍可用」不会不一致）、`workspace_path_http_error`（400 + `ErrorDetail(field, issue)`）、`resolve_optional_workspace_path`（可空字段：空串/None 原样放行）、`ensure_root_grantable`（定时任务的允许根：与绑定同判据，但根可以是文件或尚未存在的路径）、`require_grantable_roots`（运行时再判一遍已存的根，过宽则抛 `TOO_BROAD`）、`resolve_recorded_workspace`（转录自带的目录是不可信输入：能当工作区就规范化返回，否则丢弃并记 WARNING，不拒绝也不做沙箱写根；粘贴导入与本机会话导入共用）；项目创建/接纳/更新、会话工作区 PATCH、IM `/bind`、转录导入、看板任务 `workspace_path` 与看板 `default_workdir`、定时任务 `allowed_roots` 共用 | ✅ |
| `file_watch_service.py` | 核心 | refcounted watchdog；`WORKSPACE_FILE_CHANGED` SSE（载荷带单调递增 `seq`：总线会丢弃与上一条载荷相同的事件，没有它第二次起的文件树刷新都会被吞掉） | ✅ |
| `git_identity.py` | 核心 | `AGENT_IDENTITY`：应用替用户做提交、而仓库没配作者时的兜底作者（工具包从不覆盖已配置的作者），看板任务的自动提交与会话工作树的提交在 `git log` 里读起来一致 | ✅ |
| `session_worktree/` | 子包 | 每个会话在自己的 git worktree 里工作：为会话涉及的每个仓库切出副本并把会话的目录指过去、读改动、提交、推送与开 PR（只给本机可信连接）、删除副本，以及会话被删与启动时的清理。参见 [session_worktree/_ARCH.md](session_worktree/_ARCH.md) | ✅ |
| `promotion/` | 子包 | 便签草稿升格为正式工作区项目落盘服务。参见 [promotion/_ARCH.md](promotion/_ARCH.md) | ✅ |
## 依赖关系

### 内部依赖
- `watchdog` — 跨平台目录递归监听
- `app/services/event/app_event_bus` — SSE 事件总线
- `myrm_agent_harness.agent.security.path_security` — 危险路径校验（`is_dangerous_path` / `covers_dangerous_path`，与沙箱策略工厂同一判据）

### 被依赖方
- `app/services/project/workspace_path_resolve.py`、`app/api/chats/chat/core/`（PATCH `/chats/{id}/workspace`）、`app/api/chats/chat/import_session.py`、`app/services/chat/effective_workspace.py`、`app/core/channel_bridge/topic_workspace_bind.py` · `executor_helpers/topic_workspace_sync.py` — 工作区路径校验
- `app/api/files/browse_watch.py` — POST/DELETE `/files/browse/watch` 注册/释放监听
- `app/api/session_worktrees/`（会话工作树 REST）、`app/api/chats/chat/fork.py`（分支隔离）、`app/services/chat/chat_disposal.py`（删会话时的拆除）、`app/server/lifespan/startup_tasks.py`（启动清扫）、`app/services/kanban/task_runner/worktree/lifecycle.py`（`git_identity`）
