# api/background_tasks/

## 架构概述

后台任务 HTTP 层：查询/取消/恢复离线 Agent 任务，以及 **Shell 进程**（harness registry + BSDL Store）活动视图。
上级文档：[../_ARCH.md](../_ARCH.md)。

`BackgroundTasksPanel` 通过本路由同时展示：
- **Agent 任务** — Kanban 持久化（`/btw`、语音转后台、子 Agent）；Kanban `BLOCKED`（等用户放行或处理）列表与单任务视图都报 `blocked`，面板以琥珀色告警图标与「等你处理」提示展示，不当作失败或运行中
- **耗时任务（Shell 执行层）** — 内存 registry 与 Volume 上 `BackgroundJobStore` 合并列表（Web 聊天 `run_in_background`）；GUI 分区标题见 `backgroundTasks.shellSection`

耗时任务：`task_id=shell:{job_id}`（32 位 hex）；服务重启后 Store 中 running 行 reconcile 为 **orphaned**（启动时先停掉比服务活得更久的任务进程组）；已结束任务启动的程序仍在运行时，行带 `leftover_processes`，`POST /{task_id}/cancel` 停的就是这些程序；shell 任务的 cancel 响应带 `leftover_processes`，为停止之后仍活着的程序数（信号发出去不等于程序已停）；这些程序只记在内存里，服务以绕过 `atexit` 的方式退出（崩溃、被强杀）后，重启既不会列出也不会停止它们；`registry_ephemeral=false` 当 Store 已 configure。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | Background tasks API — manage /background (/btw /bg) session tasks. | ✅ |
| `router.py` | 路由 | 合并 Kanban + shell；Agent 任务直查 KanbanService + `is_persistent_background()` 过滤（含 `chat_id` 字段供 panel 导航）；暴露 `job_id` / `vault_log_ref` / `waiting_for_input` / `stdin_closed` / `interactive_prompt` / `leftover_processes`；shell cancel 走 harness kill，停完再读一次行，响应带仍存活的 `leftover_processes`；`POST /{task_id}/stdin` GUI 手动 stdin；结构化选项一律经现有 stdin 通道提交；`POST /{task_id}/steer` 的指令先过风险闸门（`reject_if_risky`，命中 400 `risk_held`，不送达任务） | ✅ |
| `test_fixtures.py` | 测试 | local-only Chrome E2E seed（`POST /background-tasks/test/seed-shell-fixture`；`mode=running` / **`running_stdin`** / **`running_stdin_waiting`** / failed / success / completed_with_vault（任务打印 85 行，日志由后台任务自己的输出日志写出，`vault_log_ref` 取自注册表；日志没有写出时接口返回 500，不另造文件）/ **`leftover`**（任务结束但它启动的程序仍在运行，该程序忽略 SIGHUP、与 `nohup` 起的守护进程一致，不随后台任务的伪终端挂断退出；响应带 `leftover_marker` 供测试按命令行查找）） | ✅ |
| `test_seed_voice_done.py` | 测试 | local-only voice 完成 seed（`POST /background-tasks/test/seed-voice-done`；构造内存 Kanban voice 任务并发布 `BACKGROUND_TASK_DONE`，驱动 `WebuiVoiceWorkNotifier` → SSE `voice_background_task_done`；`?blocked_first=true` 先以「等审批」阻塞结局通知一次再完成，对应「允许后继续」的任务）；**`POST /background-tasks/test/seed-voice-blocked`** 在系统看板上存一条停在审批的 voice 任务（带转后台任务的 metadata 与阻塞原因，调度器不会认领），面板列表能列出它，用 `DELETE /kanban/tasks/{id}` 清理 | ✅ |

## 依赖

- `app.core.channel_bridge.background_task_handler::ChannelBackgroundTaskHandler` — Kanban agent 任务
- `app.core.channel_bridge.persistent_background::is_persistent_background` — metadata SSOT
- `app.services.agent.shell_background_tasks` — registry + Store 门面
- `app.services.kanban::KanbanService` — Agent 任务持久化（直查 list；`test_seed_voice_done.py` 用它存阻塞的 voice 任务）
- `myrm_agent_harness.api::set_workspace_root` — 绑定运行的工作区根（`test_fixtures.py` 里任务的输出日志写在它之下）
