# services/hosting 模块架构

---

## 架构概述

Artifact 多目标发布业务层。封装 Vercel / HTTP Webhook 托管 API，负责静态文件打包、SPA 路由注入、发布状态轮询与 SSRF 防护。GUI Globe 发布 + Agent `artifact_publish` tool 双入口共用 `orchestrator.publish_artifact_to_target`。

---

## 文件清单

| 文件 | 地位 | 职责 |
|------|------|------|
| `orchestrator.py` | ✅ 核心 | `publish_artifact_to_target` — 预检、provider 调度、publication 持久化 |
| `registry.py` | ✅ 核心 | Provider 注册表 |
| `targets.py` | ✅ 核心 | UserConfig 中 hosting target CRUD；目标行不含密钥，按明文 JSON 存储（密钥在各自的凭据行里封存）；删除目标与其凭据行在同一事务里完成，不留孤儿密钥；`credential_config_key` 给出某个目标的凭据行键；`list_hosting_targets` 对「没有记录」与「JSON 解析失败」都返回 `[]`，据它枚举目标再清扫凭据行的代码会在读取失败时把有效凭据当孤儿删掉，要做清扫须先有能区分这两种情况的读取路径与测试 |
| `credentials.py` | ✅ 核心 | 按 target 存储凭证（`hostingTargetCredentials:<目标 id>` 一目标一行，按键前缀判为敏感，落盘即加密，换机不随归档携带、需重新录入）+ legacy Vercel 迁移；运营方平台令牌只在使用时从环境读取，不写进租户数据库，迁移函数还会一次性、幂等地清除历史上拷进来的副本，只清等于当前值的，轮换前的旧值与已进入备份、实例归档的副本不在清除范围；平台回退（`get_platform_vercel_token`、`resolve_target_credentials` 的回退分支、`platform_available`）与遗留键 `vercelDeployCredentials` 一层不得在没有线上租户盘点时删除：只有平台令牌的租户靠它们发布（他们的默认目标没有凭据行），删掉后发布立即失败，盘点证明没有租户依赖它们、且平台托管部署的去留已有结论之后才能删 |
| `publication_store.py` | ✅ 核心 | `artifact_publications` 表 CRUD |
| `packager.py` | ✅ 核心 | Vault 收集 + HTML 依赖解析 + 单 HTML 入口智能归一化 + 敏感目录排除 |
| `viewer_scaffold.py` | ✅ 核心 | 单文件文档（PDF/Excel/Word/Markdown/图片）自适应阅读器外壳生成与 `index.html` 脚手架 |
| `crypto_packager.py` | ✅ 核心 | 静态产物零知识密码加密封包（VFS 序列化 + PBKDF2 / AES-256-GCM 加密，密文交给 `decryptor_shell.py` 注入解锁页；PBKDF2 迭代 600k，取 OWASP 对 PBKDF2-HMAC-SHA256 的下限，迭代数写进每份载荷，旧页面照旧可解） |
| `decryptor_shell.py` | ✅ 核心 | 访客侧解锁页（口令卡片 + Web Crypto 解密并挂载的脚本，含两阶段 CSSOM 拓扑资源解析与安全上下文预检；输入去首尾空白后再派生密钥，因为发布方加密前已 `strip`；两条提示带 `role="alert"`，文案不出现机制名词；所有颜色都写在样式表里，脚本与行内样式不设颜色，由 `test_decryptor_shell_contrast.py` 守卫；`<title>` 经 `html.escape`） |
| `artifact_files.py` | ✅ 核心 | `resolve_artifact_deploy_files` — publish/share 共用；vault 对象从 artifact 所属会话的工作区读取；随入口文件发布的静态文件取自 `Artifact.source_path` 所指文件的同级目录（文件已不在则只发 vault 里的版本，不按文件名搜索）；没有 `source_path` 的行按文件名回退并记一条 WARNING；这条回退不得直接删：迁移前登记的行没有路径可回填，删掉会让发布弹窗与匿名分享包对这些工件失效，要等线上该 WARNING 的计数到零，或盘点证明库里没有没存路径的工件行，届时旧行改为报错并提示重新生成 |
| `preflight.py` | ✅ 核心 | 发布前门禁 |
| `ssrf_guard.py` | ✅ 核心 | Webhook URL SSRF 校验：协议、主机名、DNS 解析后的每个地址都交给框架唯一的 IP 黑名单 `is_blocked_ip` 判定（私网、环回、链路本地、云元数据、CGNAT、组播、IPv4 映射的私网地址一律拒；代理 fake-IP 使用的 `198.18.0.0/15` 放行，Clash / Surge 把公网域名都解析到这一段，拒了就等于这类机器上所有 webhook 都发不出去）；`validate_webhook_url` 在保存配置时同步校验，`pin_webhook_target` 在发送前解析一次并把请求钉在校验过的那个地址上（`Host` 头与 TLS 的 `sni_hostname` 仍用原主机名，URL 里的账号口令保留），校验到发出之间域名改解析也到不了内网 |
| `agent_publish_tool.py` | ✅ 核心 | Agent LangChain tool factory，按工作区路径发布一个文件：路径必须落在会话工作区内（符号链接与用户授权的工作区外目录都不放行），经 `LocalArtifactProcessor` 以当前会话的 chat id 登记为工件（一个文件一个工件，改动后再发布更新同一页面；被过滤的文件拒绝），再交给 `orchestrator.publish_artifact_to_target`；先确认有发布目标再登记，没有目标时不留工件；只有运营方平台令牌的租户在此获得默认 Vercel 目标；conditional mount（有托管目标、旧版 Vercel 令牌或平台令牌时加载） |
| `providers/*.py` | ✅ 核心 | Vercel 与 HTTP Webhook 两个 HostingProvider 实现（`vercel_client.py` 为 Vercel provider 私有客户端、`_archive.py` 为共享 ZIP 归档工具，均同域内） |

---

## 依赖关系

- `httpx`：异步 HTTP（webhook 禁用 follow_redirects）
- `app.core.artifacts`：`agent_publish_tool.py` 用 `LocalArtifactProcessor` 登记工件；harness `get_executor`：会话工作区与路径解析
- 调用方：`app/api/files/hosting_api.py`、`artifact_share_api.py`、`agent_publish_tool.py`（Agent tool）

---

## SSOT

- **唯一发布状态**：`artifact_publications`（UNIQUE artifact_id + hosting_target_id）
- API 响应区分 `provider_publication_ref`（平台 deployment id，WS 轮询用）与 `publication.id`（DB UUID）

---

## API

- `GET/POST/PUT/DELETE /artifacts/hosting/targets` — target CRUD
- `GET/PUT /artifacts/hosting/targets/{id}/credentials` — 凭据只写不读：`GET` 只返回 `configured` 与 `platform_available`，任何密钥值都不会回传
- `POST /artifacts/hosting/targets/{id}/make-default` — 事务性默认 target
- `POST /artifacts/{id}/publish` — 多目标发布
- `GET /artifacts/{id}/publications` — 各 target 发布状态
- `WS /artifacts/{id}/publish/status/{provider_publication_ref}` — 状态轮询

---

## Prompt Cache

`artifact_publish` tool 仅在用户有可发布的目标（托管目标、旧版 Vercel 令牌或运营方平台令牌）时 conditional mount（描述 94 tok，o200k_base）。其余用户零 token 开销。
