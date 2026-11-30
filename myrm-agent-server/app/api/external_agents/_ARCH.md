# api/external_agents/

## 架构概述

外部 Agent 连接档案 HTTP 层。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | External delegated agent auth endpoints. | ✅ |
| `_deploy_capability.py` | 门控 | `require_subscription_login_capability()`：部署不允许订阅登录（托管沙箱）时返回 403；登录与终端登录两个入口共用，fail-closed；`require_backend_allowed()`：部署不运行的 Agent 的安装接口以 403 拒绝。 | ✅ |
| `_account_scope.py` | 解析 | `resolve_account(backend, account, create=…)`：请求指名的账号 → 账号对象（`None` = CLI 自己的 home）；`account_env` 在它之上给出能到达该账号目录的环境；名字或 Agent 不合法 400；账号不存在时登录与终端登录先建出它（别的机器同步来的配置指名的账号在本机还没有，账号在被用到时才存在），退出登录则 404（没有可登出的）；三个入口共用，对不可用的名字回答一致。 | ✅ |
| `accounts_router.py` | 路由 | 命名账号 HTTP API（`router.py` 把它挂在 `/accounts` 下）：`GET /accounts` 列出全部账号及登录态（经 `services/external_agents/login_state.py`：CLI 能自报登录态的以 CLI 在该账号目录里的自报为准，否则看凭据文件，各账号并发探测），`POST /accounts` 建空账号（受 `_deploy_capability` 门控；409 已存在，400 名字或 Agent 不合法），`DELETE /accounts/{backend}/{name}` 删除账号及其登录（始终可用，托管化之前遗留的账号能被看到和删掉；先让该账号的 CLI 自己登出，登录仍在则 409 并保留账号——放在钥匙串里的登录删目录够不着，删了就再没有任何东西能移除它；删目录在线程里做）。 | ✅ |
| `sessions_schemas.py` | 契约 | 本机会话导入 API 的数据契约：字段 snake_case；客户端要区分的原因都是枚举值（`Unavailable`），不让客户端解析文字；时间是 epoch 秒，Agent 不说时为 `null`。 | ✅ |
| `sessions_router.py` | 路由 | 外部 Agent 自己保存的会话（`router.py` 把它挂在 `/sessions` 下）：`GET /sessions/agents` 永远 200，回 `available` 与能读会话的 Agent（名称、种类、是否必须指定文件夹），前端据此决定要不要显示入口，不可用时不再请求其余接口；`GET /sessions?agent=&folder=&cursor=&limit=`（1–200，默认 50）按 Agent 自己的顺序与游标分页，每条带已持有它的 `chat_id` / `task_id`；`POST /sessions/import` 把一段会话落成聊天，或返回已持有它的聊天。会话是机主家目录里的文件，托管部署与远程连接都不开放：被拒回 **409** 并带 `reason`（`deployment` / `remote`），不回 403——前端把任何 403 当作登录失效而强制登出。其余失败也都带 `ErrorDetail(field=reason)`：404 `agent_not_found` / `session_not_found`，400 `folder_required` / `invalid_folder` / `invalid_cursor`，409 `unsupported` / `in_use_by_task` / `empty` / `too_large`，424 `source_unavailable`（Agent 的存储读不出来，不是用户的会话出了问题）。 | ✅ |
| `rules_router.py` | 路由 | 聊天里常驻权限规则的列出与收回（`router.py` 把它挂在 `/permission-rules` 下）：`GET ?chat_id=` 回该聊天仍有效的规则（最早的在前；字段 `id` / `agent` / `kind` / `label` / `created_at` / `expires_at`，不暴露规则的内部摘要与文件夹集合）、`DELETE /{rule_id}?chat_id=` 收回一条、`DELETE ?chat_id=` 收回该聊天的全部；三个接口都幂等，未知聊天与未知规则回空列表与原样的列表而不是 404，缺 `chat_id` 或为空 422。规则只在审批卡批准请求的同时创建（`POST /approvals/{id}/resolve` 带 `allow_always`，受信连接才行），这里只读与收回：收回只会收紧权限，所以任何已鉴权的连接都可以。 | ✅ |
| `router.py` | 路由 | 外部 Agent 订阅鉴权 HTTP API。`GET /catalog` 下发已知 Agent 的契约（来自 harness `drivers` 注册表：`backend`、`title`、`defaultName`、`description`、`transport`、`mcpNeedsTrustedFolder`，以及该部署是否运行它 `availableInDeployment`）：不探测、不等任何子进程，设置页的快速添加、已知命令判断、权限说明与受信任文件夹提示都由它派生，前端不另存 Agent 名单。`/auth/status` 强制 fresh detect（`refresh=True`）返回各 backend 安装/登录态、该 Agent 的契约通道（`transport`：`cli`、`acp` 或 `app_server`）与该部署是否允许订阅登录（`subscriptionLoginAllowed`，Settings badge 与表单据此取舍登录入口），并回填进程级探测缓存鲜度；不含 ephemeral RuntimePool health metrics。宿主从不经手凭据：没有导入凭据、回填验证码的接口，也不替用户跑登录，登录由 CLI 自己在用户的终端里完成，宿主只读出「谁登录了」。终端登录受 `_deploy_capability` 门控；退出登录始终可用，使托管化之前留下的凭据能被移除，它经 `services/external_agents/logout.py` 让 CLI 自己登出再清文件，返回的是 CLI 事后自报的登录态（登录仍在就照实报告）。`POST /auth/terminal-login`（请求 `backend`、可选 `account` 与 `remote`）给出该账号专属的官方登录命令（每种 shell 一条：POSIX、PowerShell、cmd，cmd 拼不出的写法该 shell 缺席；CLI 是工具链装的就带上它的 Node；账号 home 变量在命令里；`remote` 为真表示用户的浏览器与本服务不在同一台机器，命令换成在任何浏览器上都能完成的登录，Codex 走设备码 `login --device-auth`，其余 CLI 只有一种登录）、`defaultShell`，以及 CLI 自己对该 home 的登录态；用户跑完后再问一次就是「重新检测」。CLI 没装 409（不会为此建账号），Agent 不认识 400。终端登录、退出登录的请求体可带 `account`：作用于该账号目录里的登录，而不是 CLI 自己 home 里的；账号还不存在时终端登录先建出它，退出登录 404。 | ✅ |
