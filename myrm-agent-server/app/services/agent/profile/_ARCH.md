# profile/

## 架构概述

Agent Profile 业务域：统一配置解析、builtin 工具标志映射、写入侧收尾与配置快照回滚服务。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `profile_resolver.py` | ✅ 核心 | 统一智能体配置解析 — `ResolvedAgentProfile`（含 `is_sandbox_capable` 探测、`auto_restore_domains` 等运行时字段）；re-export `resolve_builtin_tool_flags` / `is_sandbox_capable_tools`；TTL 缓存 | ✅ |
| `profile_builtin_tools.py` | ✅ 核心 | `enabled_builtin_tools` → enable_xxx 标志映射唯一入口（`resolve_builtin_tool_flags(tools)`，strip deploy 不兼容工具）+ metadata 规范化 helper + `is_sandbox_capable_tools` 沙箱/代码能力探测 | ✅ |
| `profile_mutation.py` | ✅ 核心 | 写入侧支撑 — `memory_policy_from_request` / `command_bindings_from_request` 请求 DTO 转 harness 类型；`finalize_profile_mutation` 在创建/更新/删除/回滚之后统一发布 `AGENT_CONFIG_UPDATED`、失效 `AgentProfileResolver` 缓存并热重载 CommandRegistry 技能命令绑定。由 `AgentService` 与 `ProfileSnapshotService` 共用 | ✅ |
| `profile_snapshot_service.py` | ✅ 核心 | Agent 配置快照与回滚专用服务 — `save_profile_snapshot` / `list_profile_snapshots` / `count_profile_snapshots` / `rollback_profile` / `rollback_profile_to_snapshot`。含完整 mutable 字段 diff 检测（`has_mutable_diff`，含 `cron_post_run_verify` DB 列）、pre-rollback 保险快照、10 条 retention 裁剪；`updates_from_snapshot_data` 回滚时写回该列。由 `AgentService` 委托，供 WebUI 时光机 API 使用 | ✅ |
| `profile_recovery_service.py` | ✅ 核心 | Agent 启动期安全自愈恢复服务 — `probe_profile_health` 真实轻量并发探测组件可用性（350ms 熔断）、`rollback_to_last_known_good` 回滚快照与 `export_diagnostics` 导出诊断报告 | ✅ |

## 依赖

- 父模块 [`agent/_ARCH.md`](../_ARCH.md)
- `builtin_specs/builtin_tool_ids`（工具 ID 清单）
- `myrm_agent_harness.api::resolve_data_dir` — 状态根（`profile_recovery_service.py` 取用户技能目录）
