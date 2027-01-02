# services/security/

## 架构概述

安全策略与审计相关业务服务。详见 [../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `cp_security_dashboard.py` | 核心 | Sandbox 部署时从 Control Plane internal API 拉供应链仪表盘 | ✅ |
| `cp_rate_limit.py` | 核心 | Sandbox 部署时从 Control Plane internal API 拉平台 rate limit | ✅ |
| `merged_dashboard.py` | 核心 | CP 告警 + GitHub PR/SBOM 合并；setup-hints | ✅ |
| `platform_audit.py` | 核心 | `/security/audit/*`：sandbox→CP internal，local→auth JSONL | ✅ |
| `dual_track_audit.py` | 核心 | `/security/audit/dual-track/*`：双轨合规审计日志聚合、状态统计与合规卷宗多格式导出 | ✅ |
| `github_supplement.py` | 核心 | 多仓库 Dependabot PR / SBOM 拉取 | ✅ |
| `github_full.py` | 核心 | Local 全量 GitHub 仪表盘（支持多仓 PR 补充） | ✅ |
| `dashboard_settings.py` | 核心 | Omni-Config `securityDashboardSettings` 读取 | ✅ |
| `profile_manager.py` | 核心 | Security Profile CRUD；builtin seed 与 SSOT 同步（Read Only 内置档的权限键取自框架层 `read_only_permissions()`，与聊天里的 explore 预设同源）；列出档案只在内置档缺失或与定义不一致时才写库（读路径上的写会让并发的激活以 `database is locked` 失败）；save/read API 路径均 fan-out 旧 `delegate_agent` 键 | ✅ |
| `workspace_trust_store.py` | 核心 | UserConfig 持久化 workspace trust registry（含 TRUSTED 时用户看过的 repo 命令前缀 `disclosed_command_prefixes`；旧条目无此字段 → 一次性重新确认）；启动时注入 harness `WorkspaceTrustLookup` | ✅ |
| `tenant_guardrail.py` | 核心 | SaaS tenant guardrail hook（预留；subagent 消费由 WU budget 门禁） | ✅ |
| `vault_credential_service.py` | 核心 | 凭据 CRUD：密码与 TOTP 种子加密落库，填写绑定随行存取并同步进全局金库；未绑定，或存储的绑定已无法规范化的凭据，不会被填写；删除凭据，或把它改绑到别的网站时，先清除原网站在存活浏览器与已保存会话中的登录（清除失败则凭据保留、可重试；无 DevTools 的浏览器阻断时抛 `SignOutBlockedError`），之后才改库 | ✅ |
