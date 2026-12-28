# background_job/

## 架构概述

后台 bash 任务业务域：启动期 Store 配置与 orphan reconcile、任务 finish 的 WebUI 闭环通知。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `background_job_startup.py` | ✅ 核心 | 启动 configure `BackgroundJobStore`（harness_dir/.myrm/background_jobs.db）并 reconcile orphaned running 行（先停掉比服务活得更久的任务进程组，再把行标为 orphaned） | ✅ |
| `background_job_finish_handler.py` | ✅ 核心 | Harness 后台 bash 自然退出时的 WebUI 闭环：Store finish 幂等 → locale 双语完成消息 → `append_message`（带 `BACKGROUND_JOB_NOTICE_KEY` 通知标记，重试不当作回答）→ `goal_wait_background_resume` → 未恢复目标时交给 `AdaptiveWakeupService`（harness 会话键 `chat_<id>` 先换回会话 id；会话已被删则丢弃，不复活聊天）→ `SYSTEM_NOTIFICATION` SSE | ✅ |

## 边界

- 完成消息与唤醒通知只含作业号、状态、退出码、命令预览与错误类别，不带作业输出。输出不是可信的指令来源，要带进通知须先按不可信数据包裹；模型取输出用 `bash_process_tool` 的 `output` 动作。

## 依赖

- 父模块 [`agent/_ARCH.md`](../_ARCH.md)
- `goals/goal_wait_background_resume`（WAIT 恢复）
- harness `api.hooks::BackgroundJobFinishResult`
