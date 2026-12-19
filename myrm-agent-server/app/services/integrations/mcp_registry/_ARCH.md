# services/integrations/mcp_registry/

## 架构概述

MCP 注册中心客户端（设置 → MCP → 注册中心的服务端）：对任何实现 MCP Registry REST 协议（`GET /v0.1/servers`）的注册中心做只读搜索，上游由 `settings.mcp.registry_url` 决定（默认 GitHub MCP Registry，可切到官方 registry）。一次搜索经过三步，各占一个文件：`upstream` 宽容地解析第三方 JSON → `install` 把每份 `server.json` 转成可一键安装的选项 → `client` 取页、过滤、缓存并映射成 API 契约。包外只经门面 `__init__.py` 使用 `MCPRegistryService` / `MCPRegistryError` / `get_mcp_registry`；`upstream` 与 `install` 是包内部的步骤，测试直接引用它们来钉住各自的契约。

## 文件清单

| 文件 | 地位 | 职责 |
|------|------|------|
| `__init__.py` | 入口 | 包门面：只导出 `MCPRegistryError`、`MCPRegistryService`、`get_mcp_registry` |
| `client.py` | 核心 | MCP 注册中心客户端：对任何实现 MCP Registry REST 协议（`GET /v0.1/servers`）的注册中心做只读搜索，上游由 `settings.mcp.registry_url` 决定（默认 GitHub MCP Registry，可切到官方 registry）；游标分页、5 分钟 LRU 缓存、复用 keep-alive 连接；不列出 `status≠active` 的条目、被取代的旧版本（`isLatest=false`）与只能经已关停主机（`smithery.ai`）访问的条目（按端点主机判断，不按命名空间；另有可用入口的条目照常列出）；图标只取 `https` 且优先无 `theme` 的一张；不传 `version=latest`（GitHub registry 在该视图下用滞后的 star 数生成游标，随后拒绝自己给出的下一页），旧版本改由 `isLatest` 在客户端剔除；过滤后不足 `MIN_PAGE_SERVERS` 条时继续翻页（上限 `MAX_UPSTREAM_PAGES` 页），上游页整页消费、返回最后一页的游标；交出的游标先用一条 `limit=1` 的请求验证过（GitHub registry 按 star 数生成游标，条目的 star 数变动后会拒绝自己刚给出的游标，持续数分钟；被 4xx 拒绝时同一页缩短一条重读，让页尾落在别的条目上，最多重试 `BOUNDARY_RETRIES` 次，仍被拒则记 WARNING 并交出最后一页；超时 / 5xx / 429 不说明游标有问题，照常交出；官方 registry 不拒绝游标，验证只多一次小请求）；单个条目格式异常只跳过该条；上游失败统一为 `MCPRegistryError` |
| `upstream.py` | 核心 | Registry 协议的线上数据模型（宽容解析第三方 JSON：字段全有默认值、忽略未知字段）：`UpstreamEntry`（`server.json` + `_meta`）、`UpstreamServer`、`UpstreamTransport`、`UpstreamPackage`、`UpstreamKeyValue`、`UpstreamArgument`、`UpstreamPage`；只描述数据，不判断是否安全 |
| `install.py` | 核心 | 把一份 `server.json` 转成可一键安装的选项（纯函数，无 I/O）：远程端点（`streamable_http` / `sse`，部署要求 HTTPS 时只收 `https`）与 npm / PyPI 包（`npx -y` / `uvx`，必须是精确版本，属于公共仓库，无 `runtimeArguments` 与文件哈希）；模板、未填的必填参数、容器等无法安全落成配置的一律不出选项，只留详情链接；已关停主机上的端点不出选项（`is_retired_listing` 供客户端判断整条是否只剩死端点）；凭据（`isSecret`，或名字被 harness 静态扫描的凭据字段名规则判为凭据）永远只声明、不取值，由前端写成 `required_secrets` 或 `{{secret:NAME}}`；凭据名规则直接取自 harness（`is_credential_env_name` / `is_credential_header_name`），这里不另存一份（`tests/services/integrations/mcp_registry/test_install.py` 钉住两侧行为一致） |

## 依赖关系

- `app/schemas/mcp_registry.py`：注册中心搜索响应契约（`RegistryServer` / `RegistryInstallOption` / `RegistryInput`）
- `app/config/settings`：`settings.mcp.registry_url` 与 stdio / HTTPS 部署策略
- `httpx`：异步 HTTP 客户端（`client.py` 读取外部注册中心）
- `pydantic`：`upstream.py` 宽容解析第三方 JSON
- `myrm_agent_harness.toolkits.mcp.security`：`install.py` 复用静态扫描的凭据字段名规则（`is_credential_env_name` / `is_credential_header_name`），明文值会被扫描拦下的名字一律走密钥库引用
