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
| `mcp_registry.py` | 核心 | MCP 注册中心代理服务，对接官方 MCP Registry（`registry.modelcontextprotocol.io/v0.1/servers`）：`search` 按游标分页（`limit`，可选 `search` 文本至少 3 个字符，更短的上游回 422），`get_detail` 取 `versions/latest`；一个条目畸形只跳过它，不拖垮整页；只指向已停服平台的条目（`is_retired_listing`）与注册中心标为 `deprecated` / `deleted` 的条目（`WireServerResponse.is_active`）不列出，后者的详情也不给安装方案；搜索与详情各一份 5 分钟 TTL + 100 条 LRU 缓存，所有用户共用；服务名先过 `is_valid_server_name`（`<命名空间>/<名称>`）才拼进上游路径；异步 httpx，客户端随事件循环重建；每个条目附带 `installable`，详情附带安装方案 |
| `mcp_registry_schema.py` | 辅助 | 官方 Registry `server.json` 的线上格式模型（pydantic，忽略未知字段，上游新增字段不会让解析失败）：`WireServer`（`remotes` / `packages` / `icons` / `repository`）、`WireServerList`（分页 `metadata.nextCursor`）、`WireServerResponse`（`server` 加 `_meta` 里的生命周期 `status`，缺省按 `active`）等；列表里的条目先按 `object` 收下，再逐条校验 |
| `mcp_registry_install.py` | 核心 | 安装方案构建（纯函数，无 I/O）：`build_install_plan` 取条目里第一个本应用能连的远端、否则第一个能启动的包，产出 `RegistryInstallPlan`（传输、命令与参数、环境变量、URL、请求头、待用户填写的 `RegistryInput`）；值里的 `{名称}` 占位符留给浏览器代入，用户输入的密钥不经过本服务；只认 https 远端，包只认公共源（npm → `npx -y`，PyPI → `uvx`），标识符与版本号按字符白名单校验，`npx` / `uvx` 的运行时参数只接受确认开关 `-y` / `--yes`（`--registry`、`--call`、`--package`、`--with`、排在包前面的位置参数都会改写取包来源或执行内容，整条方案拒绝）；oci、mcpb、自定义源、http 明文都没有方案，条目只列出、不可安装；停服平台（`smithery.ai`，其 `server.smithery.ai` 自 2026-10-31 起解析不到）上的远端不算可连，`is_retired_listing` 判定一个条目的所有运行方式都在这类端点上 |
| `search_verify.py` | 核心 | 统一搜索 provider 验证服务；`probe_search_config` 给出 `ProbeVerdict`（可用 / 凭据被拒 / 不可用：缺密钥或端点、或搜索所到之处的每个服务商都拒绝了凭据才是凭据被拒，等待与重试都无济于事；其余失败、超时、空结果都是不可用），`verify_search_config_live` 是它的布尔形式；二者基于 catalog manifest SSOT 校验凭证（链中至少一个成员可用，缺凭据的成员不否决整条链）+ 按智能体真实搜索方式探测整条 provider 链（含故障转移，单个成员失效不判不可用）；每条已配置的凭据都走真实探测，没有任何密钥值可豁免；探测自身有 25s 墙钟上限（`_PROBE_WALL_CLOCK_SECONDS`），接受连接却不回包的供应商不会让就绪门阻塞在它的重试预算上；`verify_search_config_cached` 以整条链（含网关端点与令牌）为键做 60s 判定缓存 |

## 依赖关系

- `myrm_agent_harness.toolkits.mcp.config_scan`：静态 + runtime surface MCP 扫描器
- `myrm_agent_harness.toolkits.mcp.security`：OSV 供应链检查
- `app/core/types.MCPServerConfig`：业务层 MCP 配置 DTO
- `httpx`：异步 HTTP 客户端（mcp_registry 访问官方 MCP Registry）
- `pydantic`：Registry 线上格式模型（mcp_registry_schema）
