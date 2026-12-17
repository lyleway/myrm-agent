# unattended/

## 架构概述

服务端为目标自己开的无人值守回合：队列 dequeue / 后台任务结束后的 WAIT 恢复 / loop_restart / 恢复与解除等待后的续跑，统一经这里启动无头 agent 流；启动失败后目标的去向也只在这里决定。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | ✅ 门面 | 对外入口：`trigger_goal_stream` / `trigger_goal_stream_with_failure_policy`、失败策略与通知函数 | ✅ |
| `trigger.py` | ✅ 核心 | 无头 stream 触发；从 chat 绑定 profile 注入 `agent_id` + `user_instructions`（team protocol + output suffixes + `subagent_ids` + `agent_skill_ids` + `enabled_builtin_tools` → `resolve_agent_mount(WEB_CHAT)` + `agent_security_raw`/`enable_web_fetch`，与 Web turn1 对齐）；`GeneralAgentParams` 显式注入 `enable_memory=resolve_memory_enabled(...)`（与 cron/kanban 一致），并走 `build_agent_runtime_context` 注入 `goal_provider`（会话 GoalProvider，使 goal 生命周期「受保护路径/终态回调/dequeue」在 unattended 运行中保持激活）+ `execution_mode` + `disabled_skill_roots`（与其余入口对齐）；回合在构建 agent 之前先取 `turn_lease.server_turn_lease`（预留会话 + 注册取消令牌，与聊天回合同一组原语），因此暂停、聊天「停止」与 E-Stop 能真正中断它，Stop 后续跑守卫也能把目标置为暂停；刚结束目标的回合还在收尾、会话尚未归还时，启动先在触发器自己的后台任务里有界等待会话（`_wait_for_free_session`：会话空闲时不等待也不读目标；最多等 30 s、每 0.5 s 复查一次，每次复查重读目标；应用排空、E-Stop 开启、目标不再 ACTIVE 即放弃，记 info；等满时限会话仍被占用也放弃，记 warning（目标仍是 ACTIVE 而没有回合在跑，生产日志级别下要看得见）；放弃时目标状态都不动；会话空闲后紧接着取租约，两者之间没有 await，调用方不被阻塞）；会话仍被另一回合占用（`AgentBusyError`）或应用正在排空（`AgentDrainingError`）不是目标失败——记 info 后让位，目标状态不动；回合以任何方式结束租约都归还令牌与自己的预留（不会释放期间抢到会话的消息回合的预留）；租约内再经 `GoalRegistry.turn_provider` 登记会话的 provider（agent 构建期经 `resolve_provider` 取到它，并按存储里的活跃目标挂目标工具，与聊天回合一致；入口不接收 provider 形参，也不会在会话被占用时登记任何东西），以任何方式结束都按自己登记的那个 provider 归还，且先于租约归还（紧接着抢到会话的消息回合登记的 provider 不会被误注销）；失败处理委托 `failure.py` | ✅ |
| `failure.py` | ✅ 核心 | 无人值守目标流失败后的目标去向 SSOT：`handle_unattended_goal_stream_failure`（setup + runtime → NEEDS_HUMAN_REVIEW + SSE，没有别的东西会再跑一个启动失败的目标；仅升级仍为 ACTIVE 的目标，已被 run 停放/暂停/完成的目标保持原状态；目标经 `GoalRegistry.resolve_provider` 读写，因为失败的回合已归还自己的 provider；把状态改为 NEEDS_HUMAN_REVIEW 本身失败时，目标留在 ACTIVE、没有回合再跑它，按 error 记录并带堆栈、不发通知）；`resolve_user_locale` 供通知复用；`publish_goal_needs_review_notification` 供 orphan WAIT 恢复复用 | ✅ |

## 边界

- 调用方（`goal_controls.continue_resumed_goal`、`usage_limit_resume.daemon` / `notify`、`goal_wait_background_resume`、`goal_wait_orphan_recovery`、`goal_learnings`）只从包门面导入；`trigger.py` 与 `failure.py` 之间直接互引，不经门面。
- 服务端自启的回合没有 HTTP 流，取消只能经会话占用与 `CancellationRegistry` 令牌到达；三处自启入口（本包、`streaming_support/hitl_timeout.py`、`lifecycle/auto_continue.py`）共用 `turn_lease`，调用点由 `tests/services/agent/turn_lease/test_server_started_turns_guard.py` 钉死。
- 无人值守回合的 YOLO 只是构建期兜底：`trigger.py` 对 `load_user_configs` 返回的配置取副本（该对象由所有读者共用，不能原地改）并在没开 YOLO 时补上 `yolo_mode_enabled`；`stream_pipeline` 每轮经 `sync_wrapper_security_from_store` 重载已保存的 `securityConfig` 并整体替换 `security_config_raw`，只叠加请求自带的 `security_overlay`（本入口不带），所以已保存过安全配置的用户以保存值为准，补上的 YOLO 只对没保存过安全配置的用户生效。

## 依赖

- 父模块 [`goals/_ARCH.md`](../_ARCH.md)
- `app/services/agent/gateway.py`（`AgentBusyError` / `AgentDrainingError`）、`app/services/agent/turn_lease/`（会话占用 + 取消令牌）、`app/services/agent/streaming.py`（`ai_agent_service_stream`）、harness `agent/security/guards/estop.py`（`check_estop`：等待会话期间的急停判定）
