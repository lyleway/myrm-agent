# app/core/channel_bridge/model_resolver 子包架构

模型配置解析、调用期自定义定价与能力/上下文窗口增强。纯函数、无模块级可变状态；按解析阶段拆成 4 个模块，`app.core.channel_bridge.model_resolver` 导入路径不变（含被外部直接引用的私有 helper）。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 导出公共解析/增强函数 + 现有调用方/测试直接引用的 helper（`_build_platform_headers`、`_normalize_model_name`、`_resolve_override` 等） | — |
| `common.py` | 辅助 | 平台/传输 header 构建、API key 提取（含 loopback / platform-managed 判定；没有存储密钥时 `_extract_all_active_keys` 退到 OAuth 令牌与无鉴权标记，`_extract_stored_api_key` 只取用户存下的第一个非空启用密钥、不退，供把密钥发往某个供应商地址的调用方用）、`provider/model` 名称转换、重复前缀折叠与模型名归一、provider 类型映射、常量 | — |
| `resolve.py` | 核心 | `resolve_model_config`（用户默认回退 + 两段式精确优先 override 解析，兼容匹配出现歧义时拒绝猜测）、`validate_model_override`、`_fallback_model_from_providers`、`_resolve_override`（构造 `ModelConfig` 时保留不可变 `ModelIdentity` 与调用期 `ModelPricing`） | — |
| `pricing.py` | 核心 | `resolve_custom_model_pricing` / `enrich_model_pricing`：无状态调用期定价解析（支持合法 `$0/$0`，自动导入 `source='api'` 平面价不覆盖目录阶梯价，零全局 `_REGISTERED` 写入） | — |
| `enrich.py` | 核心 | `enrich_model_capabilities` / `enrich_model_context_window` 及其按精确 `provider_id/raw_model` 查询 `customModelInfo` / 模型目录（`model_facts`）的 helper（不跨厂商遍历裸名，窗口与视觉能力不虚构默认值） | — |

## 依赖方向

`common`（叶子）← `enrich` ← `pricing` ← `resolve`；`__init__` 只做聚合导出。

## 依赖关系

- 上游：harness `api.config`（`ModelIdentity` / `ModelPricing`）、`agent.config.parsers`（`to_route_model_id` / `parse_route_model_id`）、`toolkits.llms.catalog`（`model_facts` / `cost_per_token`）、`app.core.wire.enrich`
- 下游：`app/services/agent/params/**`、`app/core/channel_bridge/config_*`、`app/api/agents/**`、`app/services/chat/**`、`app/services/kanban/**`
