# services/config 模块架构


---

## 架构概述

用户配置业务逻辑层。提供配置 CRUD（含加密）、首次 onboarding 引导、健康监控、加密策略管理等业务服务。

---

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `service.py` | 核心 | 配置 CRUD：set/get/get_all/sync/delete，含加密/解密管道和版本冲突检测；`set` 起手取写锁（版本检查读行后写行与审计，读与写之间别的写入方提交会让写入以 `database is locked` 失败、`/config/sync` 回 500）；`create_initial_version` / `increment_version` 是版本号的唯一生成处，启动迁移同用 | ✅ |
| `runtime_effects.py` | 核心 | 配置落库后的进程级生效：`set` / `delete` 在提交并释放会话后调用（`sync` 经 `set` 同样覆盖，所以 PUT、`/config/sync`、回滚、删除与内部写入方——竞品密钥导入、向导的模型迁移、启动种子——一视同仁）。`personalSettings` → 重新发布 harness 进程级隐私策略（发布失败照常抛出，隐私没生效的保存不能看起来成功）；`providers` → 按固定顺序丢弃按旧供应商建成的状态：先配置缓存（重建出的管理器才不会读到旧配置），再平台去重 LLM 单例，最后关闭缓存的记忆管理器（嵌入式向量库与级联管理器不动），失败只记日志不抛出（配置已落库，抛出会把已生效的保存报成失败、或中断导入向导） | ✅ |
| `encryption.py` | 核心 | 业务层加密策略：密钥注入、敏感配置判定、encrypt/decrypt 委托到 harness ConfigCrypto | ✅ |
| `migration.py` | 核心 | 配置加密迁移：明文→密文自动升级；`seal_stored_configs` 是启动时的整体入口（一个会话里先封配置行、再封审计历史、最后迁移本地模型密钥） | ✅ |
| `key_consolidation.py` | 核心 | 合并分裂的 providers 子键（defaultModelConfig/customModelInfo）到 providers bundle；providers 行因密钥丢失读不出（`unreadable`）时整体跳过，不覆盖也不删子键 | ✅ |
| `retired_audio_settings.py` | 核心 | 启动迁移：把仍保存着已停用音频选项的行改写掉——`voice` 行里 `ttsProvider=openai` 改为 `edge` 并去掉该提供商专属的模型/音色/密钥/Base URL（音色名 Edge 不认），`sttModel=whisper-1` 去掉，让 `channels/voice/stt/models.py` 里各提供商的默认模型接管（只有 OpenAI 兼容服务器认这个名字）；`personalSettings` 里 `webTtsProvider=openai` 改为 `browser`。幂等（没有停用值的行不写），读不出（`unreadable`）的行不碰，写入带 `expected_version` | ✅ |
| `web_fetch_escalation_keys.py` | 核心 | 启动迁移：`webFetchEscalation` 行若按字段名存（`jina_api_key`、`session_cap`、`firecrawl.inherit_from_search` 等），改写成设置页读写的别名（`jinaApiKey`、`sessionCap`、`firecrawl.inheritFromSearch` 等），值原样保留——否则设置页读不到、下一次编辑把空值写回。幂等（已按别名存的行不写），读不出（`unreadable`）或模型不接受的行不碰，写入带 `expected_version` | ✅ |
| `onboarding.py` | 核心 | 首次配置 onboarding：检查状态、标记完成、推荐 provider、probe 本地模型与搜索（SearXNG） | ✅ |
| `searxng_setup.py` | 辅助 | 本地 SearXNG 启动（Docker Compose，local/tauri deploy only）+ 启动后轮询探测可用性 | ✅ |

---

## 核心功能

### 1. 配置 CRUD (`service.py`)

**职责**：配置存取、同步、版本控制（乐观锁）。

**核心函数**：
- `set_config()`：写入配置（自动加密敏感字段）
- `get_config()` / `get_all_configs()`：读取配置（自动解密）
- `sync_configs()`：批量同步（含版本冲突检测；内容相同则幂等接受）
- `apply_runtime_effects()`（`runtime_effects.py`）：提交后让配置的运行时副作用生效（`personalSettings` → 重新发布 harness 进程级隐私策略；`providers` → 重建按旧供应商建成的平台去重 LLM 与记忆管理器；`set` / `delete` / `sync` 共用写入口，因此 PUT、`/config/sync`、回滚与内部写入方都覆盖）
- `_encrypt_if_sensitive()`：写入前条件加密（含双重加密防护）
- `_decrypt_with_status()`：读取后解密，返回 `(值, unreadable)`（含旧 key fallback 迁移 + 双重加密修复）；`_decrypt_if_needed()` 是只取值的薄封装

**解密 fallback 机制**：
1. 当前 key 解密 → 成功则返回
2. 如果失败，尝试 legacy device-fingerprint key → 成功则记录 WARNING 日志
3. 双重加密检测：解密后如果仍是 `{"_cipher": "..."}` 结构，自动再解密一层
4. 全部失败（封存它的密钥已丢失）→ 值为 `{}`，`ConfigRecord.unreadable = True`。`{}` 与「从未保存」「保存的就是空」无法区分，所以靠这个显式标志：前端据此不把默认值回写覆盖该行并提示用户，远程备份调度据此不把它当成未配置，启动期的 providers 子键合并据此跳过

### 2. 加密策略 (`encryption.py`)

**职责**：业务层加密决策（何时加密、用什么 key）。

**密钥来源**：
- **Sandbox 模式**：`settings.config_encryption_key`（控制平面提供）
- **Local 模式**：`resolve_local_encryption_key(state_dir)` → 优先 env var `CONFIG_ENCRYPTION_KEY` → 文件 `{state_dir}/.encryption_key` → 自动生成

**敏感配置范围**：
```
providers, retrieval, searchServices, mcpServers, backupSync, voice, privacyRoutingSecret, externalAgents, egress_proxy, llm_proxy,
feishuCredentials, dingtalkCredentials, slackCredentials, ...
```

名单之外还按键族判定：所有以 `Credentials` 结尾的键（渠道实例）与 `hostingTargetCredentials:<目标 id>`（托管目标凭据，一目标一行）都按敏感处理，由 `is_credentials_row` 统一判定；归档策略（`table_policy.config_row_policy`）与「需要重新录入」提示（`config_needs_reentry`）共用这个判定，三处不会各认各的。

名单是手写的：`tests/services/config/test_config_key_classification.py` 要求每个 `ConfigKey` 要么在名单里、要么在该测试的「不含密钥」清单里，新增配置键而不表态会让测试失败。用户自己的本地模型端点的密钥单独存放在 `privacyRoutingSecret` 行（`{localApiKey}`，封存，口令归档下携带），不放进 `personalSettings`：偏好行因此不含任何密钥，是普通数据，它的审计历史与不带口令的归档都不会带出密钥。

静态分类测试只枚举 `ConfigKey` 字面量，看不到动态键族：`<渠道>Credentials` 与 `hostingTargetCredentials:<目标 id>` 靠 `is_credentials_row` 判为敏感。新增任何会存密钥的动态键族，必须同时纳入这个判定，并补一条像 `test_hosting_targets_row_holds_no_secret_while_both_credential_families_are_sealed_and_stay_with_their_host` 那样逐族钉住「封存、归档按宿主绑定、需重新录入」的用例，否则密钥行会以明文落库，并作为普通数据随不带口令的归档带出。

### 3. 配置迁移 (`migration.py`)

**职责**：自动迁移明文配置到加密格式。

**执行时机**：应用启动时，`lifespan` 在 Local、Tauri、沙箱模式下都调用 `seal_stored_configs`（沙箱写入同样封存，库里仍是明文的行也要过这一遍；不加密配置的模式没有可封存的行）。幂等操作；失败只记警告，不阻塞启动。

**审计历史同样封存**：`config_audit_logs` 逐次重复保存过的值（`ConfigService.set` 写入时与主行同形，敏感键为 `{"_cipher": ...}`）。键在被列为敏感之前留下的明文旧值，由 `migrate_config_history_to_encrypted` 在同一时机补封；已封的值与非敏感键的历史原样保留，第二次运行不改任何行。

**本地模型密钥迁移**：`move_privacy_routing_key` 把仍存在 `personalSettings.privacyRouting.localApiKey` 的密钥搬进封存的 `privacyRoutingSecret` 行（该行已存在时以它为准），并从当前偏好与每条 `personalSettings` 审计快照里移除该字段。偏好行换新版本号，仍持有旧值的客户端会走冲突解决而不是把密钥写回。整个迁移是一个事务：失败不改任何行，第二次运行无事可做。

**不变量**：
- `migrate_configs_to_encrypted` 写入密文的同时置 `is_encrypted`——读取按这个标志而不是按值的形状判断是否解密，漏置时读回的是 `{}`。
- 已封的行不再封第二次：裸密文字符串与 `ConfigService` 写入的 `{"_cipher": ...}` 信封都原样跳过，否则值会被埋进第二层（读取侧与整实例归档仍能解开，但第二层是无谓的嵌套）。

### 4. Onboarding (`onboarding.py`)

**职责**：首次配置引导流程、Ollama 端点解析与本地搜索后端探测。

**核心函数**：
- `get_ollama_base_url()`：Ollama 基础端点解析 SSOT（支持 `OLLAMA_BASE_URL` / `OLLAMA_HOST` / `OLLAMA_HOST_URL`，自动协议补全，NAS 容器内打通宿主机）
- `check_onboarding_status()`：检查用户是否已完成首次配置
- `complete_onboarding()`：标记首次配置完成
- `probe_local_search()`：探测本地 SearXNG 是否可达，供 Settings 一键启用搜索使用

---

## 依赖关系

### 内部依赖
- `app/database/models/`：UserConfig 模型
- `app/platform_utils`：数据库 session 工厂等平台单例入口
- `app/api/config/schemas`：API 请求/响应模型

### 外部依赖
- `myrm_agent_harness.utils.crypto`：ConfigCrypto（AES-256-GCM 原语）、DecryptionError
- `myrm_agent_harness.utils`：resolve_local_encryption_key、get_device_fingerprint（legacy）

### 被依赖方
- `app/api/config/router.py`：API 层调用配置服务
- `app/main.py`：启动时执行迁移和健康监控
