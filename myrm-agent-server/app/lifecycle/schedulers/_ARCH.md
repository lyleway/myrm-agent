# app/lifecycle/schedulers 子包架构

进程生命周期里的后台调度器。按被调度的对象分模块，`__init__.py` 聚合全部 start/stop 钩子，`app.lifecycle.schedulers` 导入路径不变。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 聚合 re-export 全部 `start_*` / `stop_*` 与 job 函数（测试与 lifespan 共用） | — |
| `common.py` | 辅助 | 共享 logger 与 monitor 批量常量（冷启动清洗批次） | ✅ |
| `cron.py` | 核心 | Cron Scheduler 启动 | ✅ |
| `context.py` | 核心 | 上下文文件每日清理 + 三个遥测 dispatcher（压缩 / memory brief / guardian）起停 | ✅ |
| `maintenance.py` | 核心 | 数据库维护（6 小时，首次在启动后 3 分钟，不与首屏请求抢事件循环与 SQLite 写锁；整库备份在工作线程执行）：WAL、共享库 GC、浏览器会话 GC、无痕清理、checkpoint 裁剪、实例备份；另有独立任务 `browser_profile_gc`（6 小时，首次在启动后 15 分钟，在工作线程内回收 driver 被硬杀后遗留的过期 Playwright 临时 profile 目录，仍被运行中浏览器使用的目录一律保留）；含 monitor 批量清洗 | ✅ |
| `security.py` | 核心 | 审批 TTL（每 5 分钟一轮；带审批记录的审批只由这一轮定案，到期后的处理含渠道话题的自动发送，所以最多晚约 5 分钟，读码推出、没有实测；不改成按条计时，等用户要求缩短延迟，或实测证实延迟影响自动发送的回复；调度器启动时先关闭上一个服务进程遗留的外部 Agent 权限请求：它们的回合已随进程消亡，没有人会收到答复）、取消令牌、登录会话、认证日志清理 | ✅ |
| `kanban.py` | 核心 | Kanban 派发准备（`prepare_kanban_dispatch`：Boot Recovery + runner/specifier/decomposer，HTTP bind 之前）、dispatcher 后台启动（`start_kanban_dispatchers`：bind 之后延后 `BOOT_DISPATCH_DELAY_SECONDS`）与停止（`stop_kanban_dispatchers`：先结束后台启动，再并发协作式停止各 dispatcher） | ✅ |
| `backup.py` | 核心 | 远程记忆备份的小时级检查 | ✅ |

## 依赖关系

- 上游：`app.core.infra.background_task`、APScheduler、各业务服务（清理 / 备份 / 遥测）
- 下游：`app/server/lifespan/`（起停编排）、`tests/lifecycle/*`
