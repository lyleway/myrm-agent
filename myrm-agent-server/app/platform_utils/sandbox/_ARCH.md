# platform_utils/sandbox 模块架构


---

## 子模块

| 模块 | 职责 |
|------|------|
| `entitlements/` | Control Plane 配额客户端（cron/ingress/subagent/VNC entitlements + WU budget adapter） |

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `entitlements/entitlement_guard.py` | ✅ 核心 | CP `/api/internal/billing/entitlements` 客户端 | ✅ |
| `entitlements/platform_budget_adapter.py` | ✅ 核心 | CP Work Unit reserve/commit/release | ✅ |
| `tool_gateway.py` | ✅ 核心 | 沙箱 tool gateway 凭据 fetch + merge | ✅ |
| `saas_providers_seed.py` | ✅ 核心 | SaaS 首启种子 lite `defaultModelConfig`（平台 relay）；经配置服务写入，config cache 随 providers 的保存失效；providers 行因密钥丢失不可读（`ConfigRecord.unreadable`）时跳过，不覆盖仍可恢复的密文 | ✅ |
