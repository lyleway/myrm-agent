# api/security/ 模块架构

## 架构概述

Security Center 与 Agent 工具安全策略的 HTTP 层：供应链仪表盘、平台审计、紧急停止、安全 Profile CRUD、NL 策略生成、Vault 解锁与凭据 CRUD。合并逻辑与 CP 拉取见 [services/security/_ARCH.md](../../services/security/_ARCH.md)；WebUI 入口 `/security`。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 导出 `profiles_router` | — |
| `router.py` | 路由 | 仪表盘、setup-hints、rate-limits、alerts、audit、dependabot-prs | ✅ |
| `estop.py` | 路由 | `POST/GET /security/estop`：全局工具冻结 + activate 时 `CancellationRegistry.cancel_all`；状态 `<状态根>/.estop_state.json` | ✅ |
| `generate.py` | 路由 | `POST /security/generate-policy`：NL → SecurityConfig | ✅ |
| `profiles.py` | 路由 | `/security/profiles` CRUD、clone、activate（激活不存在的 key 返回 404，当前激活档案不变） | ✅ |
| `schemas.py` | 模块 | Profile API schema | — |
| `allowlist.py` | 路由 | `/security/allowlist` 工具 allowlist 查询与删除；`command_pattern` / `expires_at` 字段与 harness 四层匹配及时效自动撤销对齐 | ✅ |
| `allowlist_granularity.py` | 模块 | allowlist REST 粒度映射与 DB 空串归一化 | — |
| `test_fixtures.py` | 测试 | local-only：allowlist pattern seed/clear（种下的条目挂在引擎为 bash 工具解析出的权限类型下，匹配得上该工具的命令）、hitl-probe（`pending_interrupt_events`） | ✅ |
| `workspace_trust.py` | 路由 | `/security/workspace-trust`：文件夹信任的预览清单（带 `manifest_hash`）、决定、列表与撤销；列表里每个已信任文件夹带用户信任时看过的命令前缀 `disclosed_command_prefixes`（受限、已撤销的条目为空） | ✅ |
| `vault.py` | 路由 | `POST /security/vault/unlock`：本地主密钥派生 | ✅ |
| `vault_credentials.py` | 路由 | `/security/vault-credentials` CRUD；填写绑定（`origin`、`desktop_app_id`）在写入前经 harness `CredentialBinding` 规范化，非法值 400；改绑或删除时撤销该网站登录被无 DevTools 的浏览器（Camoufox）阻断则 409，凭据保持原样；请求里没有的位置保持原值，`null` 或空白清空 | ✅ |

## 路由（前缀 `/api/v1`）

### 仪表盘（`router.py`，`/security`）

| 方法 | 路径 | 职责 |
|------|------|------|
| GET | `/security/dashboard` | local：GitHub；sandbox：CP 告警 + 可选 GitHub PR/SBOM 合并 |
| GET | `/security/setup-hints` | SaaS webhook 与 env 配置提示 |
| GET | `/security/rate-limits` | sandbox：Control Plane 平台限流 |
| GET | `/security/alerts` | 按 severity/state 过滤近期告警 |
| GET | `/security/audit/logs` | sandbox→CP internal；local→auth JSONL |
| GET | `/security/audit/stats` | 审计统计聚合 |
| GET | `/security/audit/export` | CSV/JSON 导出 |
| GET | `/security/dependabot-prs` | 监控仓库 Dependabot PR（Omni-Config ≤3 仓） |

### 工具策略与 Vault

| 模块 | 路径 | 职责 |
|------|------|------|
| `estop.py` | `/security/estop` | 激活/解除全局 E-Stop |
| `generate.py` | `/security/generate-policy` | 自然语言生成安全策略 JSON |
| `profiles.py` | `/security/profiles` | 命名安全 Profile 列表/CRUD/clone/activate |
| `allowlist.py` | `/security/allowlist` | Agent 工具 allowlist 管理 |
| `vault.py` | `/security/vault/unlock` | 无预置密钥环境下的 Vault 解锁 |
| `vault_credentials.py` | `/security/vault-credentials` | Vault 标签凭据 CRUD |

## 模块依赖

- `app.services.security.merged_dashboard` — 仪表盘合并
- `app.services.security.platform_audit` — 审计读写
- `app.services.security.cp_rate_limit` — sandbox 限流
- `app.services.security.dashboard_settings` — `securityDashboardSettings.monitoredGithubRepos`
- `app.services.security.profile_manager` — Profile CRUD
- `myrm_agent_harness.agent.security` — E-Stop、NL policy generator
