# api/integrations/

## 架构概述

集成目录、MCP 检查、OAuth 凭证与本机 Ollama 探测 HTTP 层。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | External integrations API module | ✅ |
| `catalog.py` | 模块 | Integration Catalog API endpoints；透传 registry 归一化后的显式 `deployment_scope`（`local_tauri_only` / `all_modes`），透传 `post_connect_guide`。 | ✅ |
| `credential_pool.py` | 模块 | 密钥池运行时观测与外部凭证（1Password / Bitwarden）安全验证端点 | ✅ |
| `llms/` | 子包 | LLM 探测端点：`discover-models`（SSRF 保护 + 环境自适应白名单，本地/桌面模式放行 loopback、RFC1918 私网、Tailscale CGNAT 与 .local mDNS 分机免密探测，显式阻断 169.254.0.0/16 Link-Local 与每个具名云元数据端点（含落在 CGNAT 与私网段内的 `100.100.100.200`、`fd00:ec2::254`）；SaaS 模式严格隔离）、`verify` / `check-reachability`（真实上游探针、OAuth marker、可达性缓存）、`model-info/batch`（模型目录批量查询）、`speed-test`（首字延迟）、`model-switch-preflight`（上下文窗口与压缩估算）。见 [llms/_ARCH.md](llms/_ARCH.md) | ✅ |
| `mcp/` | 子包 | MCP verify / scan / options / resource 端点，以及并入同一路由的 Registry 搜索 / 详情代理与本地连通性探测 `/probe`；详见 [mcp/_ARCH.md](mcp/_ARCH.md) | ✅ |
| `models_dev.py` | 模块 | models.dev 模型目录 SWR 代理与热刷新（`GET /models-dev`、`POST /models-dev/refresh`）：4h TTL、按 URL 独立 ETag 304、5 分钟失败退避、原子落盘与损坏隔离、只读 FS 降级内存、无网随包 320 KB 兜底、`asyncio.to_thread` 字段投影 + gzip 响应，并原子叠加刷新 Harness 运行时目录 | ✅ |
| `oauth/` | 子包 | OAuth 连接的 HTTP 层：个人凭证存取、MCP 与 Google Workspace 授权码 + PKCE、xAI 设备码登录、模型供应商订阅登录的状态与断开、授权码流程的回调入口判断与授权结束后的结果页；详见 [oauth/_ARCH.md](oauth/_ARCH.md) | ✅ |
| `ollama.py` | 模块 | 本机 Ollama 探测、一键连接与有界元数据提取：`GET /ollama/chat-model` 读取 `/api/tags`，用 `/api/show` 的 capabilities 排除 embedding 模型、无工具调用能力的模型与云端转发模型，为首个能对话且支持工具调用的已装模型给出连接地址；另提供 `parse_ollama_show_metadata` / `probe_ollama_models_metadata` 供发现端点有界读取运行期 `num_ctx`（多行 `Modelfile` 继承时取末行正整数）与理论 `model_info.<arch>.context_length`（严格区分、不混淆，跳过远端转发模型） | ✅ |
| `retrieval.py` | 模块 | 检索服务配置验证：`POST /embedding` 嵌入一段短文本，经产品运行时同一个工厂（`get_embedding_service`）真实调用上游；每次探测的文本都不同，按文本命中的缓存（嵌入服务自带的、网关上的）因此答不了探测；失败仍返回 HTTP 200 + `success=false`，`message` 写明原因（Key 被拒 / 模型或端点未知 / 限流 / 额度耗尽 / 端点不可达 / TLS 证书被拒；没有自有原因的失败按上游自己的话回显，上游没说话则报状态码，非上游失败报失败自身的文字），`message` 与 `error` 里请求的 Key 都被抹掉；设置页的 Next 代理 `app/api/retrieval/validate/*` 指向此处 | ✅ |
| `router.py` | 路由 | Integrations API router | ✅ |
| `search.py` | 模块 | Search provider manifest (`GET /providers`) 与 live probe 验证 (`POST /verify`)；manifest 驱动 Settings 下拉：条目就是 catalog 的 `SearchProviderManifestEntry`，按 camelCase 序列化（含 `acceptsNewConfig`，为 `false` 的服务商只对已有配置保留）；`POST /verify` 在凭据被拒时返回 502 与业务码 52004（`SEARCH_CREDENTIALS_REJECTED`），其余失败仍是 52001 | ✅ |
| `web_fetch.py` | 模块 | Web fetch escalation verify API；`POST /verify` 校验 Jina/Firecrawl 凭据（含 `inherit_from_search` 继承 / 自托管 `api_base`） | ✅ |
