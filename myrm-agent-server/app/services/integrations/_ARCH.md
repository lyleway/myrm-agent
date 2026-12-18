# services/integrations/

## 架构概述

集成服务业务编排层。将 Server DTO 转换为 Harness 能力调用，并在 API 层之前执行安全门禁。

## 文件清单

| 文件 | 地位 | 职责 |
|------|------|------|
| `oauth_store.py` | 核心 | oauthCredentials 加密读写；`is_oauth_issuer_connected`；`google_workspace_write_enabled` / `google_drive_read_enabled`；共享 `oauth_credentials_lock` 串行化该 row 的跨写者 read-modify-write（refresh/upsert/delete）；`persist_credentials_locked` 为加密写回原语（upsert/delete/refresh merge 与 MCP OAuth 存储共用），提交 oauthCredentials 后失效已加载的用户配置快照，登录/断开/续期不会在缓存 TTL 内读到旧令牌 |
| `credential_hosts.py` | 核心 | 已存凭据可出示给哪些主机（OpenAPI 凭证绑定的 server 一半）：`credential_allowed_hosts(issuer, entry)` 给出 `EphemeralUserCredential.allowed_hosts`——Google Workspace 绑 `*.googleapis.com`、xAI 绑条目 `base_url` 的主机、渠道平台（feishu、dingtalk）绑各自 API 主机、其余 issuer 只绑条目里 `allowed_hosts` 声明的主机（没声明就不绑任何主机）；`normalize_allowed_hosts` 校验并规范化声明（小写、至少两段的主机名或 `*.` 加域名，国际化域名须写 `xn--` 形式），非法项整体拒绝；条目里无法读取的声明按「不绑任何主机」处理 |
| `retired_provider_oauth_purge.py` | 辅助 | 启动期数据清理（幂等，每次启动执行）：`purge_retired_provider_credentials` 从 oauthCredentials 中移除不受支持的订阅 issuer（`RETIRED_PROVIDER_ISSUERS`：`provider_anthropic` / `provider_openai` / `provider_copilot`）；在共享行锁内读改写，无该类 issuer 时不写回，无法解析的 blob 不覆盖；由 `server/lifespan/startup.py` 的 Phase 1a 在 DB 就绪后调用 |
| `mcp_posture.py` | 核心 | MCP 静态/运行时安全姿态编排；posture block 抛结构化 `validation_error`（findings 在 error.details） |
| `mcp_registry.py` | 核心 | MCP 注册中心客户端：对任何实现 MCP Registry REST 协议（`GET /v0.1/servers`）的注册中心做只读搜索，上游由 `settings.mcp.registry_url` 决定（默认 GitHub MCP Registry，可切到官方 registry）；游标分页、5 分钟 LRU 缓存、复用 keep-alive 连接；不列出 `status≠active` 的条目、被取代的旧版本（`isLatest=false`）与只能经已关停主机（`smithery.ai`）访问的条目（按端点主机判断，不按命名空间；另有可用入口的条目照常列出）；图标只取 `https` 且优先无 `theme` 的一张；不传 `version=latest`（GitHub registry 在该视图下用滞后的 star 数生成游标，随后拒绝自己给出的下一页），旧版本改由 `isLatest` 在客户端剔除；过滤后不足 `MIN_PAGE_SERVERS` 条时继续翻页（上限 `MAX_UPSTREAM_PAGES` 页），上游页整页消费、返回最后一页的游标；交出的游标先用一条 `limit=1` 的请求验证过（GitHub registry 按 star 数生成游标，条目的 star 数变动后会拒绝自己刚给出的游标，持续数分钟；被 4xx 拒绝时同一页缩短一条重读，让页尾落在别的条目上，最多重试 `BOUNDARY_RETRIES` 次，仍被拒则记 WARNING 并交出最后一页；超时 / 5xx / 429 不说明游标有问题，照常交出；官方 registry 不拒绝游标，验证只多一次小请求）；单个条目格式异常只跳过该条；上游失败统一为 `MCPRegistryError` |
| `mcp_registry_upstream.py` | 核心 | Registry 协议的线上数据模型（宽容解析第三方 JSON：字段全有默认值、忽略未知字段）：`UpstreamEntry`（`server.json` + `_meta`）、`UpstreamServer`、`UpstreamTransport`、`UpstreamPackage`、`UpstreamKeyValue`、`UpstreamArgument`、`UpstreamPage`；只描述数据，不判断是否安全 |
| `mcp_registry_install.py` | 核心 | 把一份 `server.json` 转成可一键安装的选项（纯函数，无 I/O）：远程端点（`streamable_http` / `sse`，部署要求 HTTPS 时只收 `https`）与 npm / PyPI 包（`npx -y` / `uvx`，必须是精确版本，属于公共仓库，无 `runtimeArguments` 与文件哈希）；模板、未填的必填参数、容器等无法安全落成配置的一律不出选项，只留详情链接；已关停主机上的端点不出选项（`is_retired_listing` 供客户端判断整条是否只剩死端点）；凭据（`isSecret` 或名字含 key / token / secret / password / credential / authorization）永远只声明、不取值，由前端写成 `required_secrets` 或 `{{secret:NAME}}`；凭据名词表与 harness 静态扫描逐项对齐（`tests/services/integrations/test_mcp_registry_install.py` 钉住） |
| `search_verify.py` | 核心 | 统一搜索 provider 验证服务；`probe_search_config` 给出 `ProbeVerdict`（可用 / 凭据被拒 / 不可用：缺密钥或端点、或搜索所到之处的每个服务商都拒绝了凭据才是凭据被拒，等待与重试都无济于事；其余失败、超时、空结果都是不可用），`verify_search_config_live` 是它的布尔形式；二者基于 catalog manifest SSOT 校验凭证（链中至少一个成员可用，缺凭据的成员不否决整条链）+ 按智能体真实搜索方式探测整条 provider 链（含故障转移，单个成员失效不判不可用）；每条已配置的凭据都走真实探测，没有任何密钥值可豁免；探测自身有 25s 墙钟上限（`_PROBE_WALL_CLOCK_SECONDS`），接受连接却不回包的供应商不会让就绪门阻塞在它的重试预算上；`verify_search_config_cached` 以整条链（含网关端点与令牌）为键做 60s 判定缓存 |

## 依赖关系

- `myrm_agent_harness.toolkits.mcp.config_scan`：静态 + runtime surface MCP 扫描器
- `myrm_agent_harness.toolkits.mcp.security`：OSV 供应链检查
- `app/core/types.MCPServerConfig`：业务层 MCP 配置 DTO
- `httpx`：异步 HTTP 客户端（mcp_registry 读取外部注册中心）
- `app/schemas/mcp_registry.py`：注册中心搜索响应契约（`RegistryServer` / `RegistryInstallOption` / `RegistryInput`）
