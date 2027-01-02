# security 模块架构


---

## 架构概述

业务层安全模块，专注于单租户业务配置加密和安全存储。设计理念：简单优于复杂，专注核心威胁，避免过度设计。

**职责分层**：
- **框架层** (`myrm-agent-harness`): 通用权限策略引擎、6层安全防御、SSRF防护、Nonce防重放、HMAC签名验证、凭证加密存储
- **业务层** (本模块): MasterKey 派生、业务配置加密策略、浏览器Session加密

在 Agent-in-Sandbox 架构下，Server 层是单用户服务：
- Nonce 管理和 HMAC 签名验证由框架层 `myrm_agent_harness.infra.security` 提供

---

## 目录结构

```
security/
├── __init__.py          # 模块入口，导出 MasterKeyProvider
├── _ARCH.md             # 本文档
├── master_key.py        # MasterKeyProvider（零落盘密钥管理）
├── keyring_gate.py      # KeyringGate：OS 钥匙串调用的限时执行器（守护线程）
├── browser_vault.py     # SessionVault 实例管理（全局 + agent 级隔离）与全保险库过期清理
├── llm_reviewer.py      # 动态 LLM 适配器（Transcript Classifier；temperature 0，失败向上抛出）
├── pii_actions.py       # PII action 字符串安全解析（非法/缺失值回退默认，防崩溃）
├── privacy_settings.py  # 持久化隐私设置 → 无 web 请求入口（渠道/定时/语音/目标/看板/唤醒）的 agent 隐私参数，与进程级隐私策略的构造
├── privacy_policy_sync.py  # 把已保存的隐私设置发布为 harness 进程级策略（启动时 + 每次个人设置保存后）
├── session_overlay.py   # 请求级安全覆盖：会话预设（限制层；只读预设的权限键由框架层 read_only_permissions 给出）+ 会话授权（YOLO、审批窗口）+ 远程准入（限制层）+ /learn 标记，每轮重载已保存配置后重放
├── client_address.py    # client_ip：限流、锁定与 IP 名单共用的客户端地址，不读 X-Forwarded-For
├── host_trust.py        # 连接能否被交给本机自己的工具（交互终端、会话工作区的 setup 命令与交付）：与 agent 自己的 shell 工具同一条规则
├── integration_write_patterns.py # 业务层 shell 命令分析集成写模式（委托框架层注册）
├── third_party_visible_tools.py  # 服务端第三方可见工具登记：自有外发工具与按目录连接器名加包内工具名成对列出的发送类工具（启动时注册进框架层）
├── auth/                # 认证原语子包（identity、public paths、session helpers）
└── share/               # 分享链接安全子包（HMAC 签名、隐私头、失效页、解锁 cookie、密码门）
```

**注意**：
- 权限策略引擎在框架层 `myrm_agent_harness.agent.security`
- Nonce/Signature/Timestamp 验证在框架层 `myrm_agent_harness.infra.security`
- 凭证加密存储在框架层 `app.channels.storage`
- 配置加密服务在 `app/services/config/encryption.py`（业务层策略注入）

---

## 文件清单

| 文件 | 职责 |
|------|------|
| `master_key.py` | MasterKeyProvider，3 级获取 Master Key：环境变量 (SaaS) → OS Keyring (Local/Tauri) → VaultLockedError (需用户解锁)。零落盘 (Zero-Disk) 架构，绝不向硬盘写明文密钥。钥匙串读写经 `KeyringGate` 限时 10 秒：超时按金库锁定处理，迟到的答复在金库仍未解锁时被采用。 |
| `keyring_gate.py` | `KeyringGate`：在守护线程里执行 OS 钥匙串调用并限时。macOS 上读钥匙串会等 `securityd`，二进制身份变化后可能挂在授权弹窗上，同步调用会卡死事件循环与服务启动。超时的调用留在后台，期间后来的调用立即返回（不排队），答复迟到时交给回调；守护线程不阻止进程退出。 |
| `browser_vault.py` | SessionVault 实例管理：全局单例（默认智能体的浏览器会话、设置页的已保存会话列表与删除）+ 按 agent_id 物理隔离的自定义智能体 vault（设置页的列表读不到）；`all_session_vaults()` 给出全局 vault 与磁盘上每个 agent 目录的 vault（撤销某网站的登录时遍历它们）；`cleanup_all_vaults` 一次清理全局 + 全部 agent vault 的过期会话（API 与 DB 维护定时任务共用）；每个目录只缓存一个 `SessionVault` 实例（`_agent_vault_in_dir`），清扫与会话写回共用它的锁，两者不会对同一份文件各持一把锁 |
| `llm_reviewer.py` | 动态 Transcript Classifier 适配器：每次审核都取用户当前的 LLM 实例，并以 temperature 0 构造（把同一条命令在不同次审核间的裁决波动压到服务商允许的最小）。它没有自己的时钟和失败策略：模型构造失败或作答失败都向上抛出，由框架层审批层按会话的 `auto_review_timeout_seconds` 限时，并把没有裁决的调用交给人工确认 |
| `pii_actions.py` | 持久化 PII action 字符串安全解析：缺失/非法值回退默认枚举，杜绝非法配置导致 agent 初始化或记忆提取崩溃（retry 与 security extension 共用） |
| `privacy_settings.py` | 读取持久化个人设置里的隐私设置（privacyEnabled / S2 / S3 / deep scan / 自定义关键词·正则·敏感工具）：`privacy_agent_params` 供所有服务端自建的 `GeneralAgentParams`（渠道、定时、语音×2、目标、看板、唤醒）；`resolve_privacy_params` 供 web 对话——请求写明的优先，请求没说的跟随已保存设置；`privacy_policy_from_params` 把一组完整的隐私字段构造成 `PrivacyPolicy`（`privacy_policy_from_settings` 用它构造进程级策略，设置页「试一试」预览用它构造草稿策略）。本地路由（privacy_routing）仍仅随请求 |
| `privacy_policy_sync.py` | `sync_privacy_policy` / `apply_privacy_policy_from_db`：把已保存的设置发布给 harness（`set_process_privacy_policy`），使标题/建议/离线压缩/会议纪要等不经过 agent 主循环的模型调用由 harness 出站闸门统一脱敏。启动时调用一次，`ConfigService` 每次写入 `personalSettings` 后再调用，无需逐调用点脱敏 |
| `session_overlay.py` | 请求级安全覆盖：`SESSION_PRESETS` / `apply_session_preset`（会话预设 hitl / accept_edits / explore；预设的权限键作为一个限制层追加到已保存配置的 `restrictions`（框架层 `with_restriction`），与已保存的权限各自裁决、取更严的那个：已保存的拒绝与询问不会被预设放宽，已保存的白名单也不会被预设变宽；accept_edits 的限制层是一组询问与拒绝（shell、代码执行、浏览器脚本 / 上传 / 下载 / 填表、技能与定时任务管理、MCP、外部 Agent），并打开自动审核模式；explore 的权限键就是框架层 `read_only_permissions()`，这里不另抄一份，`/learn` 回合里它去掉 `skill_manage`，交由已保存配置裁决）与 `SecurityOverlaySpec`（预设、会话授权、远程准入、/learn 标记的可序列化数据，随 `GeneralAgentParams` 下发到 `GeneralAgent`；会话授权是渠道里 `/yolo on [秒]` 的 `YoloGrant`（开启时刻 + 时限，写入后以服务端的 `yolo_mode_*` 键取代已保存的 YOLO 计时）与委派任务的审批窗口 `approval_window_seconds`；叠加顺序为预设 → 会话授权 → 远程准入，远程准入关闭 YOLO 的优先级高于授权）。渠道回合与 converter 请求时 `apply` 一次；每轮 `sync_wrapper_security_from_store` 重载已保存的 securityConfig 后再 `apply` 一次，限制层只追加在重载出来的副本上，每轮只有一份；已保存配置因此不会放宽、也不会冲掉本次请求的覆盖。恢复停在中断上的回合时，`SecurityOverlaySpec.continuing` 取该回合的预设与恢复请求自己的预设中更严的一方（/learn 标记随胜出的预设；恢复请求可能来自刷新后的页面、另一个标签页或设备，不带预设或带着不同的预设），准入、YOLO 授权与审批窗口仍取恢复请求自己的（回合的覆盖随执行单元保存，见 `services/agent/execution_cache`） |
| `client_address.py` | `client_ip(connection)`：限流、锁定与 IP 名单共用的唯一客户端地址来源，取 ASGI 服务器解析后的 `client`，传输层没有对端时为 `unknown`。`X-Forwarded-For` / `X-Real-IP` 是访客可写的文本，应用代码一律不读；uvicorn 只对 `FORWARDED_ALLOW_IPS`（默认 `127.0.0.1`，禁填 `*`）里的对端应用 `X-Forwarded-For` 并改写 `client`，所以配置过的反代被采信、伪造的头被忽略。反代没有列入时所有访客共用反代地址，限流变严而不是被绕过；`tests/architecture/test_client_ip_single_source.py` 禁止其余应用代码读这些头 |
| `host_trust.py` | `zone_trusts_host_tools(trust_zone)`：连接能否被交给本机自己的工具（交互终端、会话工作区的 setup 命令、用用户 git 账号交付）的唯一判据，与 agent 自己的 shell 工具遵守同一条规则：区域缺失、未知或框架层 `RequestTrustContext` 判为不给 shell 工具的一律拒绝（上下文类型把缺失读作本机，所以缺失要在询问之前拒绝）；`trust_zone_of(connection)`：认证中间件记在请求或 WebSocket `state` 上的区域，没记则为 `None`，一个功能因此不可能对 agent 自己的工具已关闭的连接开放。 |
| `auth/`（子包） | 认证原语子包，含 `control_plane_guard.py`（CP 鉴权、内部端点 Origin/Host 门禁、Fail-Closed 本地回环检查）等 |
| `share/`（子包） | 分享链接安全子域，含 8 个模块：`share_hmac.py`（HMAC-SHA256 签名层 + token_fingerprint / token_log_id）、`share_links.py`（分享链接形态的唯一定义）、`share_attempt_guard.py`（密码门暴力破解锁定）、`share_locale.py`（访客语言协商）、`share_headers.py`（隐私头常量）、`share_status_page.py`（失效页/JSON 404 分流）、`share_unlock.py`（解锁 cookie 机制）、`share_password_page.py`（密码门页面）。`share/__init__.py` 为聚合门面，统一 re-export。 |
| `integration_write_patterns.py` | 业务层 shell 命令分析的集成写模式：委托框架层 `register_integration_write_patterns` 注册。含 Google Workspace（`google_api.py` 写子命令、注入 token 的 curl、方法与 URL 两种词序的 POST/PUT/PATCH/DELETE 交替）与预置技能（`email_manager.py` send/reply、`xurl` 写子命令与 `-X` 形态；只读命令不上列）；注册时另把分析器的判定接入框架层社交不可逆谓词（`register_integration_write_social_check`），已登记的集成写在 YOLO 下仍挂起、allow-always 不放行 |
| `third_party_visible_tools.py` | 服务端第三方可见工具登记：`SERVER_OWNED_THIRD_PARTY_VISIBLE_TOOLS`（服务端自有外发工具）与 `CONNECTOR_SEND_TOOLS`（目录连接器名 → 该连接器包内发送类工具名及入列理由，口径：执行即把模型拟定的内容送到他人面前且收不回，即消息、通知、邀请、共享；待办、表格、项目这类共享协作数据的写入不入列，走通用写入审批）；运行时名字由 `connector_send_tool_names()` 经 `mcp_tool_name` 按配对现算，不手写整串（装配把含连字符的服务名折叠成下划线，注册表按整串全等比较）；`register_server_third_party_visible_tools()` 在启动时幂等注册进框架层注册表；名字读自目录所启动的已发布包，登记用例钉住目录里的启动参数，目录换包或改参数即红；厂商/工具名单只住在业务层（与 `integration_write_patterns.py` 同分层），框架层只持机制，装配时不补登记 |

---

## 安全原语分布

| 安全原语 | 所在层 | 具体位置 |
|----------|--------|----------|
| AES-256-GCM 配置加密 | 框架层 | `myrm_agent_harness.utils.crypto.config_crypto` |
| Fernet 凭证加密 | 框架层 | `app.channels.storage.credentials_store` |
| Nonce 防重放 | 框架层 | `myrm_agent_harness.infra.security.nonce` |
| HMAC-SHA256 签名 | 框架层 | `myrm_agent_harness.infra.security.signature` |
| Timestamp 窗口验证 | 框架层 | `myrm_agent_harness.infra.security.signature` |
| SSRF 防护 | 框架层 | `myrm_agent_harness.toolkits.mcp.security` |
| 权限策略引擎 | 框架层 | `myrm_agent_harness.agent.security` |
| MasterKey 管理 | 业务层 | `app/core/security/master_key.py` |
| 加密策略决策 | 业务层 | `app/services/config/encryption.py` |
| 分享链接 HMAC + 密码门 | 业务层 | `app/core/security/share/share_hmac.py` |
| 分享解锁 cookie 机制 | 业务层 | `app/core/security/share/share_unlock.py` |
| 内部服务认证 | 业务层 | `app/api/dependencies.py` |

---

## 依赖关系

### 外部依赖
- `keyring`: OS 原生密钥链（macOS Keychain / Linux secret-service / Windows Credential Manager）
- `myrm_agent_harness.infra.security`: 框架层 Nonce/Signature/Timestamp
- `myrm_agent_harness.utils.crypto`: 框架层 AES-256-GCM 加密工具
- `myrm_agent_harness.agent.security`: 框架层权限策略引擎

### 被依赖
- `app/services/config/encryption.py`: 配置存储透明加解密
- `app/core/channel_bridge/config_loader.py`: 频道配置加载解密
- `app/api/dependencies.py`: 内部服务密钥验证
