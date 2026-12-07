# api/integrations/oauth/

## 架构概述

OAuth 连接的 HTTP 层：个人凭证的加密存取、MCP 与 Google Workspace 的授权码 + PKCE 流程、xAI 设备码登录、模型供应商订阅登录的状态与断开，以及授权码流程的回调入口判断和授权结束后回给浏览器的结果页。各模块各自导出一个 `router`，由 [../router.py](../router.py) 按下表的前缀挂载（挂载顺序决定同前缀下的匹配顺序，改动时保持不变）。上级文档：[../_ARCH.md](../_ARCH.md)。

## 路由前缀

| 模块 | 前缀（相对 `/integrations`） |
|------|------|
| `credentials.py` | `/oauth` |
| `mcp.py` | `/mcp/oauth` |
| `google_workspace.py` | `/google-workspace/oauth` |
| `xai.py` | `/xai/oauth` |
| `provider.py` | `/provider-oauth` |

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包标记，不重导出；路由在 `../router.py` 挂载 | ✅ |
| `credentials.py` | 模块 | OAuth 凭证管理 API。提供个人 SaaS 集成凭证的加密存储、查询和撤销；列表项带 `renewable`（访问令牌可自行续期）与 `needs_reauth`（供应商已永久拒绝刷新令牌），只读已存凭证与进程内失败记忆、不发起网络请求；`POST /oauth/{issuer}` 手动保存的令牌可带 `allowed_hosts`（经 `normalize_allowed_hosts` 校验，非法即 422），OpenAPI 服务只有在其 HTTPS 主机命中该列表时才会拿到这个令牌，不带则任何 HTTP 服务都拿不到。 | ✅ |
| `mcp.py` | 模块 | MCP OAuth 2.0 + PKCE authorization flow API；回调入口经 `callback_gate` 判断，回调结果页经 `result_page`；`code`、`state` 缺省为空，缺任一仍落到结果页而不是框架的 422；放行后令牌请求的每种结局（授权方拒绝、令牌响应无法使用、网络错误、取消）都落到结果页并释放该次授权，成功表先于释放写入；提供方回传的错误描述截到 300 字符并转义后显示，错误码只写日志。`GET /status` 把令牌库状态与连接池记下的凭据拒绝（服务器回 401）合并为 `reauth_required`，已无令牌的被拒服务器也会列出。`POST /start` 必须带 `server_url`（只接受 http(s) 地址，否则 422），其 origin 随 PKCE 状态存下，回调把令牌绑到该 origin；`redirect_uri` 也必须是绝对 http(s) 地址（否则 422，不写入待授权表），它原样进授权链接与令牌交换，服务商据此跳回，相对路径跳不回来。 | ✅ |
| `google_workspace.py` | 模块 | Google Workspace OAuth 2.0 + PKCE；readonly/write tier；写入 oauthCredentials（不含 client_secret）；回调入口经 `callback_gate` 判断，回调结果页经 `result_page`，换令牌的每种结局都落到结果页并释放该次授权；凭据写入后启用技能失败只记 warning，页面仍报成功 | ✅ |
| `google_workspace_flow.py` | 模块 | OAuth PKCE 会话态（成功记录附带 `skill_auto_enabled`、`skill_was_user_disabled` 两个标志，表过满回收时与该记录一起清掉）、scope tier、redirect 解析、Google userinfo 辅助，以及授权成功后自动启用 Google Workspace 技能（用户已禁用则不启用并回报 `skill_was_user_disabled`） | ✅ |
| `xai.py` | 模块 | xAI OAuth device-code 登录（仅 `/start`、`/poll`）；SuperGrok 订阅授权；`/poll` 把 RFC 8628 的 `slow_down` / `expired_token` / `access_denied` 映射为客户端据以行动的 `pending` / `expired` / `denied`；待完成的流程只存在于本进程内存，进程不持有该流程时 `/poll` 返回 404；复用 oauth_store 持久化 | ✅ |
| `provider.py` | 模块 | Provider OAuth 状态与断开（仅 xAI SuperGrok）：`/status/{provider}`、`/disconnect/{provider}` 供模型页、凭证页与启动期登录标记校准共用（设备码登录在 `xai.py`）；`/test/seed-oauth`、`/test/cleanup-oauth` 仅本地模式供 Chrome E2E；OAuth token 经 `config_loader` 注入 model_resolver 链路 | ✅ |
| `callback_gate.py` | 模块 | MCP 与 Google Workspace 回调的入口闸门：`admit_callback` 按固定顺序读一次回跳，返回该回的结果页或可以换令牌的待授权记录。`state` 已完成回成功页、未知回失效页；换令牌进行中的重复回跳最长等 30 秒，按结局回成功页或失效页；过期删记录回失效页；授权方回传错误删记录回拒绝页；缺 `code` 删记录回失败页；其余在记录里标「兑换中」并返回记录（读记录与写标记之间没有 await，并发回跳只放行一个）。放行后记录留在待授权表直到兑换结束，所以 `GET /status/{state}` 在兑换期间保持 `pending` | ✅ |
| `result_page.py` | 页面 | OAuth 回调结果页的唯一出口：`OAuthOutcome`（成功 / 被拒 / 失效 / 失败 / 连不上）对应一页中英双语内容与状态码（成功 200，被拒、失效、失败 400，连不上 500）；只有成功页带 3 秒后 `window.close()` 的脚本，应用为授权开出的窗口随之关闭，浏览器不允许脚本关闭的标签页忽略它并保留文字说明；提供方回传的错误描述截到 300 字符并转义后才显示，错误码、网络异常与内部错误只进日志；每页都带 `Cache-Control: no-store`（地址里有授权码与 `state`）、`X-Content-Type-Options: nosniff` 与 CSP：`default-src 'none'`、样式内联放行、唯一的关闭脚本按其 SHA-256 放行（哈希由脚本源码算出）、不列任何可加载来源、禁止被嵌入与提交表单，转义之外再多一道，漏过转义的标记也跑不了脚本；浅 / 深色对比度、响应头与策略由 `tests/api/integrations/oauth/test_result_page.py` 钉住 | ✅ |

## 模块依赖

- 凭证持久化：`app.services.integrations.oauth_store`（加密的 `oauthCredentials`）、`app.services.agent.oauth_refresher` 与 `oauth_token_policy`（续期与失败记忆）。
- 授权码流程的回调入口只经 `callback_gate` 判断，回调页只经 `result_page` 输出；`google_workspace_flow` 只被 `google_workspace` 使用。
- 待授权表与已完成表放在进程内存里（`mcp.py` 的 `_pending_auth`、`_successful_auth`，`google_workspace_flow.py` 的 `pending_auth`、`successful_auth`），`/start`、回跳与 `/status/{state}` 要由同一个进程处理：默认的 uvicorn 单进程满足；可选的 `SERVER_MODE=granian` 多进程模式下，回跳落到别的进程时回「已失效」页，`/status/{state}` 回 `expired_or_invalid`。
- 测试镜像在 `tests/api/integrations/oauth/`；回调页的对比度由 `tests/architecture/test_html_pages_contrast_gate.py` 登记。
