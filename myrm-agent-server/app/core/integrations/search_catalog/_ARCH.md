# search_catalog/

## 架构概述

搜索服务商 Manifest SSOT。Settings UI 与 config 解析共用同一份 `manifest.json`，避免前后端 provider 列表漂移。

上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `manifest.json` | 数据 | Provider 条目（`slug`、`name`、`nameZh`、`deploymentScope`、`requiresApiKey`、`requiresApiBase`、`backendReady`、`acceptsNewConfig`）；当前包含 Keenable（`all_modes`、`requiresApiKey=true`、`requiresApiBase=false`、`backendReady=true`、可新建）；`acceptsNewConfig` 为 `false` = 已有配置照常读取、保存、搜索，设置页不再把该服务商提供给新配置，也不改 `backendReady`（`google_pse` 为 `false`：Google 的 Custom Search JSON API 已对新客户关闭） | — |
| `models.py` | 模型 | `SearchProviderManifestEntry` Pydantic 模型；它按 camelCase 别名序列化，`GET /providers` 把它原样作为响应项 | ✅ |
| `registry.py` | 注册表 | 加载 manifest、按 deploy mode 过滤、max chain size | ✅ |
| `migration.py` | 迁移 | legacy `role` primary/fallback → `priority` 整数 | ✅ |
| `__init__.py` | 入口 | 导出 registry 与 models | ✅ |

## 模块依赖

- `app/api/integrations/search.py` — `GET /providers`、`POST /verify`
- `app/core/channel_bridge/config_parsers/` — `extract_search_provider_chain`
- `app/api/config/router.py` — Omni-Config save 前 normalize
