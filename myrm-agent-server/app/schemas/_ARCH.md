# app/schemas 模块架构

共享 Pydantic DTO 层。API 与 services 均从此导入，禁止 services 反向依赖 app.api。

## 文件清单

| 文件 | 职责 |
|------|------|
| `streaming.py` | SSE envelope 与标准响应头（`Cache-Control: no-cache, no-transform`：转发 `/api/v1` 的 Vite/Caddy 代理层会 gzip 它能压的响应，安静的 attach 流会被缓冲到空闲超时才出数据，`no-transform` 让它不压） |
| `config.py` | 配置同步 API 模型：`ConfigKey`、请求与记录信封（`ConfigSetRequest`、`ConfigRecord`、`ConfigSyncRequest` 等）、搜索服务、安全看板、云浏览器、代理、验证码、网页抓取升级的值模型，以及把配置键对应到值模型的 `OMNI_CONFIG_MODELS` 注册表（`personalSettings` 的值模型在 `personal_settings.py`） |
| `personal_settings.py` | `personalSettings` 的值模型 `PersonalSettingsConfigValue` 与表单元数据（`x-ui-section`：`preferences`、`notifications` 两节由设置页的 Schema 表单渲染，其余节各有自己的控件或暂无控件）：没声明的键保存时不会存下来，设置页要持久化的键必须声明在这里（`tests/architecture/test_config_value_keys_parity.py` 逐个核对）；含 `personalSettings.reasoningDisplayMode`：off/collapsed/inline、`autoContinueInterruptedTurns`：崩溃自动续跑开关、`themeProfiles` Theme Recipe 校验、`imageGeneration` / `videoGeneration`：用户在设置页选的图像、视频工具（缺省为空，不补默认模型）、记忆压缩前召回的开关与预算、空闲审批提醒与提示音、`privacyRouting`：隐私路由偏好（不收 `localApiKey`：密钥只存封存行 `privacyRoutingSecret`）、`sessionPolicy`：IM 渠道的默认会话重置策略（渠道桥读它，没有设置页入口，只能经配置路由写入） |
| `mcp_registry.py` | MCP 注册中心搜索的响应契约：`RegistrySearchResult`（一页服务器 + 下一页游标）、`RegistryServer`、`RegistryInstallOption`（远程端点或 `npx` / `uvx` 启动一个固定版本的包）、`RegistryInput`（用户要填的值或要声明的机密） |
| `theme_profile.py` | Theme Engine Recipe Pydantic 模型（`file:` assetRef、`themeProfiles` 校验） |
| `control_plane/` | 子包 | Server↔CP 遥测契约，按数据族分 4 个模块（context_events / context_snapshot / coercion / telemetry）：上下文压缩/重取/归档恢复快照、Memory Brief 与 Guardian 遥测信封。见 [control_plane/_ARCH.md](control_plane/_ARCH.md) | ✅ |
| `memory/command_center/` | Memory Command Center 响应模型 |
| `responses.py` | 标准化 API 响应信封模型（`StandardSuccessResponse`/`StandardErrorResponse`）、业务码枚举 `BusinessCode`、工厂函数 `create_success_response`/`create_list_response`/`create_error_response`。错误信封的 `error.trace_id` 默认取当前请求的 trace id（`resolve_current_trace_id`：OpenTelemetry 优先，其次 TracingContext，请求之外才新生成）；带 `details`、显式 `trace_id` 或业务码 ≥ 50000（服务端故障）时才返回 `error` 块，普通 4xx 仍只有 message |
| `security/dashboard.py` | 安全仪表盘 DTO（API + services 共用） |
| `desktop_recorder.py` | 桌面工作流录制请求/响应 DTO（`Start/Stop/Synthesize/Analyze/Compile/Publish` 契约 + `WorkflowIntentPlanSchema`）。运行时会话状态归 services 层，故本 DTO 层不依赖 services |
| `compounding_playbook.py` | 复利剧本（compounding playbook）状态 API 的响应模型 |
| `ephemeral_delta.py` | 临时增量记忆 API 的 DTO：动作词表 `override` / `add_fact` / `revoke`（`revoke` 是墓碑增量在 API 上的名字）、记录请求、会话快照、布局指标与注入预览 |
| `inbound_quarantine.py` | 入站凭据隔离与物理隔离区的服务端 DTO 契约 |
| `onboarding_insight.py` | 外部 Agent 历史接入的 DTO：来源探测、初见报告生成与确认写入记忆 |
| `ops.py` | `GET /api/v1/ops/snapshot` 运维聚合快照的数据契约：一次请求给出控制面、WebUI/桌面端与 CLI 所需的全景可观测数据 |
| `private_notebook.py` | 模型私有笔记本 API 的 DTO：笔记元数据、正文、追加与改写请求、搜索命中，历史上下文与条目，新上下文切换请求与响应 |
| `profile_notes.py` | 用户画像与工作笔记两层记忆的 DTO：写入噪声过滤结果与容量水位指标 |
| `score_honesty.py` | 检索分数诚实度 API 的请求/响应模型：把原始物理相似度与综合排序分数分开 |
| `two_layer_dialectic.py` | 两层上下文注入与多轮辩证调和 API 的 DTO |
| `workflow_templates.py` | 工作流模板库 API 的 DTO：摘要、列表与详情，保存与从运行保存请求，主干准入请求与响应 |
