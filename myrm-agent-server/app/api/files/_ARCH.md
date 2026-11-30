# api/files/

## 架构概述

文件上传、下载与 artifact 分享 HTTP 层。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | Files management API module | ✅ |
| `evicted.py` | 模块 | UECD evicted-file read API (`GET /evicted` paginated line-range); harness `read_evicted_line_range`; default `limit=500`; path traversal checks; missing file → HTTP 404 + `{"expired": true}` | ✅ |
| `artifact_api.py` | 模块 | List/retrieve/verify artifacts；`GET /files/artifacts` 支持可选 `limit`、`project_id` 与 `assessment_import_candidate` 查询参数（候选控量 + 项目相关候选过滤 + 评估导入资格语义探测：内容可解析性 + ledger 已导入检查，返回 `assessment_import_candidate.{status,reason}`，status 含 `importable/not_importable/already_imported/unknown`）；exposes `publications[]` per artifact；`POST /download-bundle` packages multiple artifacts into a single ZIP archive；每个 artifact 的 vault 对象按其所属会话的工作区（`resolve_chat_workspace_root`）读取，不看进程目录 | ✅ |
| `artifact_share_api.py` | 模块 | Lets GUI users share html/pdf/document artifacts without publication deploy；支持活跃链接列表（`GET /shares`，无密码链接按需重建 share_path，密码链接返回 register 时持久化的 share_path，两类链接均可复制/打开）、手动撤销（`DELETE /shares/{record_id}`，幂等 204/404，撤销写入审计日志）与撤销后公开入口 404（revoked_at 前置校验 + 拒绝重新 materialize），创建走 `services.artifacts.share.share_create`（签发 + bundle 快照 + 登记，与 IM 按钮同一路径），登记表为 `share.share_registry`；create/list 响应携带 `share_url`（基于 `resolve_public_link_base` 的绝对链接：在线隧道优先，其次公网 Ingress，分享、IM、手机配对共用，托管/隧道部署可达，二者都没有时为 `None`，由前端按 origin 组装）；创建经 `ShareSource.DIALOG` 标注后由 `share_create` 记一条 `share_created` | ✅ |
| `artifact_share_public.py` | 模块 | 免认证公开入口（`/public/artifact-share/{token}`）三路由（GET+POST）：入口/尾斜杠索引/静态资源；多文件 bundle GET 307 尾斜杠跳转；密码保护走 HMAC unlock cookie（credential 签发/解析共用 `core.security.share.share_unlock`，安全参数单点维护），密码门表单 **POST body 提交（CWE-598：密码不进 URL）**，解锁成功 **303 See Other PRG** 重定向到干净 GET URL（分享临近过期 <60s 无法签发 cookie 时 POST 直接返回内容，避免 303 回弹死循环），GET 也接受 `?p=` 查询参数；CSP（`core/security/share/share_csp.py`：自身源 + 与预览相同的 CDN 名单放行脚本/样式/字体，含 Chart.js 的工件分享出去与预览一致；图片只放自身，外连 `connect-src 'none'`）/nosniff/DENY 安全头（仅 HTML）；入口文件是 Markdown（`text/markdown`，含按文档类型判定的无后缀入口）时返回渲染后的页面（`services/artifacts/share/markdown_page.py`，与对话分享共用 markdown-it 管线，配不含脚本的 `MARKDOWN_SHARE_CSP`；超 256 KB 回落为原文），bundle 里作为资源被请求的 `.md` 仍按原文返回；所有文件统一共享隐私头 `X-Robots-Tag: noindex, nofollow` + `Cache-Control: no-store` + `Referrer-Policy: no-referrer`（`core.security.share.share_headers` 单点，防搜索引擎收录 + 撤销后即时生效 + token 型 URL 不泄露给三方）；**失效/过期/已撤销/内容不可用统一走 `core.security.share.share_status_page::share_not_found`：浏览器（Accept 含 text/html）返回自包含 HTML 失效页（按 `Accept-Language` 中英文），API 客户端返回 JSON 404**；撤销检查在认证前（已撤销链接包括密码链接直接 404，不展示密码框）；密码门暴力破解锁定：同一分享 + 客户端地址连续 5 次错误密码后 5 分钟内返回 429（含 `Retry-After`，锁定页在解锁时刻自动重载，期间正确密码也拒绝），持有解锁 cookie 的访客不受影响（`core.security.share.share_attempt_guard`）；锁定生效的那一次经 `services/audit/lockout_events.py` 上报一次；入口页放行与每次拒绝（已撤销 / 已过期 / 内容或文件不可用 / 错误密码）各经 `services/audit/share_events.py` 记一条 `share_access`（资源请求不计，`_refuse` 单点处理拒绝） | ✅ |
| `browse/` | 模块 | Workspace 浏览 API，按端点分 3 个模块（listing / content / search）+ `common`（router、常量、响应模型、路径安全 helper）：`/browse` 目录选择、`/browse/files` 文件浏览、`/browse/content` 预览/下载（workspace 与 chat_id 边界）、`/browse/search` 走 harness `filesystem_suggest` SSOT；三个端点的文件系统工作整段经 `scan_slot.run_scan` 离开事件循环。见 [browse/_ARCH.md](browse/_ARCH.md) | ✅ |
| `content_disposition.py` | 辅助 | `build_content_disposition(disposition, filename)`：下载响应头 `Content-Disposition` 的唯一构造点（`storage.py` 与 `browse/content.py` 共用）；丢弃控制字符（防 CR/LF 注入），普通 `filename` 给 ASCII 兜底（非 ASCII 记 `_`、引号反斜杠转义），RFC 5987 `filename*` 携带真名；孤立代理项（文件系统不可解码字节）记 `?`；输出恒可 latin-1 编码，客户端自带的中文等文件名不再让下载变成 500 | ✅ |
| `browse_watch.py` | 模块 | POST/DELETE `/browse/watch` — refcounted vault watch → `WORKSPACE_FILE_CHANGED` SSE. | ✅ |
| `hosting_api.py` | 模块 | Multi-target artifact publish, hosting targets CRUD, publications | ✅ |
| `document_extract.py` | 模块 | Document content extraction API. | ✅ |
| `local_actions.py` | 模块 | Local-only file reveal/open endpoints（单文件 `POST /files/{id}/reveal`、会话产物目录 `POST /files/chats/{chat_id}/reveal`，依赖 `reveal_utils`）；`sandboxes/<chat_id>/…` 路径与产物目录都落在该会话的工作区内，产物目录只在 vault 里真有最新版本对象时才算存在 | ✅ |
| `pdf_extract.py` | 模块 | PDF content extraction API endpoint；沙箱/云模式下页图落盘，来源标记取自 `core.storage.chat_bound.pdf_extract_source`，随绑定上传一起清理。响应统一走 camelCase：声明字段由 `alias_generator=to_camel` 负责，`image_trace` 是裸字典、由 `field_serializer` 逐键转换（含 `truncated`），`PDFImageItem` 自带同一 `model_config`，否则前端读 `mimeType` / `fileUrl` / `droppedCount` 会静默落空。三个投递缺口各有字段：`truncated` 表示「整页投递下内嵌图版被上限截断」，`parsedPages < pageCount` 表示投递窗口截断，`pagesWithoutText` 逐页列出文本层读不到的页（扫描/空白），三者不互相代替；`PDFImageItem.pageNumber` 让前端区分「哪些扫描页真被当图发出」与「超出图版上限而未发出的页」 | ✅ |
| `revert.py` | 模块 | File revert & review API — exposes `revertible`/`skip_reason` on changes; hydrate/cleanup via `revert_hydrate`; Agent notify via `revert_agent_notify`. | ✅ |
| `router.py` | 路由 | Files API router | ✅ |
| `scan_slot.py` | 辅助 | `run_scan`：读工作区文件系统的同步段（`/browse`、`/browse/files`、`/browse/search`、`/suggest` 的扫描体）统一在这里离开事件循环——放到工作线程执行，并且同一个事件循环上同一时刻只跑 1 个（每个循环一个容量为 1 的信号量）。扫描是 CPU 密集的 Python 加少量系统调用，线程之间抢解释器锁，并行只会让每一个都更慢，所以排队而不并行；排队中被取消的请求不占槽位，已在线程里跑的扫描取消不了，槽位在线程结束后才交给下一个，扫描永不重叠 | ✅ |
| `storage.py` | 模块 | 文件管理 API | ✅ |
| `suggest.py` | 模块 | `@` reference suggestion API — workspace via `effective_workspace` SSOT; uploaded/generated/wiki via harness + services；带 `source_chat_id` 的文件（会话内生成的、无痕会话上传的）只在该会话的建议里出现；工作区目录判定、工作区文件建议与知识库概念读取三段文件系统工作各自经 `scan_slot.run_scan` 离开事件循环 | ✅ |
| `upload.py` | 模块 | 文件上传 API；可选表单字段 `chat_id`（仅无痕会话由前端传入）把上传绑定到该会话，绑定的文件随会话清理、不进导出（见 `core/storage/_ARCH.md`） | ✅ |
| `vault_api.py` | 模块 | Retrieve the raw binary/text content of a vault object；对象所在工作区由可选 `chat_id` 指定，缺省时按指向它的 artifact 所属会话定位，都没有才回退进程工作区 | ✅ |
| `vault_proxy.py` | 模块 | Vault secure artifact proxy router. | ✅ |
| `workspace_ops.py` | 模块 | Workspace file write operations API（上传/mkdir/重命名/移动/删除）；`resolve_workspace` / `validate_target` / `dedup_filename` 是工作区边界、危险路径、敏感文件守卫与重名规则的唯一出处，`workspace_text.py` 复用 | ✅ |
| `workspace_text.py` | 模块 | 工作区文本编辑 API：`GET /browse/text`（内容 + sha256 版本 + 可编辑判定/只读原因；带 `if_version` 且文件仍是该版本时返回 `unchanged: true` 且不含正文，超大文件无版本故总是全量返回）、`PUT /browse/text`（`base_version` 比对后保存，冲突 409、无无条件写路径）、`POST /browse/text/copy`（排他创建同目录副本）；正文走 `content_b64`，避免请求文本净化改写文件内容；所有拒绝都带 `reason` 明细（`version_conflict` / `write_blocked` / `binary` / `not_utf8` / `mixed_line_endings` / `too_large` / …）供前端本地化，**不使用 403/423**（前端 api 层会据此跳登录/弹锁屏） | ✅ |
| `organize.py` | 模块 | Workspace organize HITL API — apply/rollback（含 `jobStatus`）/ latest-job | ✅ |
