# app/api/integrations/llms 子包架构

LLM 集成的探测类端点。按探测区域分模块，共用一个 `APIRouter`，`__init__.py` 作为聚合出口（路由与测试只依赖它）。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 聚合 `router` 与全部端点/模型/内部 helper（保持 `app.api.integrations.llms` 导入路径） | — |
| `common.py` | 辅助 | `router` / `logger`、本地免密 marker、`_apply_local_no_auth_marker_transport_overrides` | ✅ |
| `discovery.py` | 核心 | `discover-models`：地址解析复用 transport 的 `endpoint_of`（与对话调用同一语法，query 随探测请求发送，无 scheme 的地址拒绝而不猜 `http://`）、可配置墙钟总超时预算 `timeout_seconds`（默认 8s，clamp 至 `[3, 60]`，外层统一 `asyncio.timeout` 防止多候选串行放大耗时）、4 MiB 响应体上限保护、候选端点推导、SSRF 白名单（loopback / RFC1918 / Tailscale CGNAT / `.local` 分机）；同一次 `/v1/models` 响应提取 `model_metadata`，并在本机模式按需补充有界 Ollama `/api/show` 与 llama.cpp `/props?autoload=false` 真实硬上限元数据 | ✅ |
| `discovery_metadata.py` | 核心 | OpenAI 兼容 `/v1/models` 与 LM Studio `/api/v1/models`（`loaded_instances[].config.context_length`）元数据纯提取器（`DiscoveredModelMetadata` / `extract_models_metadata`）：严格区分总上下文窗、最大输入、最大输出与理论上下文，不互换、不捏造未声明能力 | ✅ |
| `llamacpp_probe.py` | 辅助 | 本地 llama.cpp 只读 `/props?model=...&autoload=false` 上下文探测（提取 `default_generation_settings.n_ctx` 为硬上限，404/501 静默跳过，绝不自动加载模型） | ✅ |
| `verify.py` | 核心 | `verify` 与 `check-reachability`：真实上游探针（每次直接问提供方，传输层不保存应答）、OAuth marker、可达性缓存（30 秒，键含模型/端点/Key 摘要） | ✅ |
| `model_info.py` | 核心 | `model-info/batch`：优先查严格目录 `model_info`，缺失时仅对已识别内置云提供商做安全能力/窗口隔离推断（绝不捏造价格/缓存/搜索）；本地与未映射自定义端点返回空能力 | ✅ |
| `speed_test.py` | 核心 | `speed-test`：批量测速与首字延迟排序 | ✅ |
| `preflight.py` | 核心 | `model-switch-preflight`：目标模型上下文窗口解析（前端传入值优先，其次三态目录 `resolve_catalog_window`，未知跳过预警）与动态阈值 / anti-thrash 压缩估算 | ✅ |

## 依赖关系

- 上游：harness `secure_request` / `create_httpx_client` / SSRF guard、`app.core.utils.chat_utils`、`app.core.utils.errors`、`app.schemas.responses`
- 下游：`app.api.integrations.router`（挂载 `router`）、设置页前端、`tests/api/integrations`
