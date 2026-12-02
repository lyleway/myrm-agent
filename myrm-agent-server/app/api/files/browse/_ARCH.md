# app/api/files/browse 子包架构

Workspace 浏览 API。按端点域分模块，共享一个 `APIRouter` 与路径安全 helper；对外的导入路径是 `app.api.files.browse`。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 先 import 端点模块注册路由，再导出 `router` | — |
| `common.py` | 辅助 | `router`、logger、`_MAX_*` / `_IGNORED_DIRS` / `_TEXT_EXTENSIONS` 常量、响应模型、`_is_within_boundary`（`content.py` 用，入参来路不明所以两侧都重新解析）/ `_is_text_file` | ✅ |
| `listing.py` | 核心 | `_scan_tree`、`/browse`（只看目录）、`/browse/files`（文件+目录+元数据）；两个端点的文件系统工作分别是同步函数 `_list_directories`、`_list_tree`，处理器经 `scan_slot.run_scan` 在工作线程里执行它们；`_scan_tree` 的边界判定用 `is_canonical_subpath`，按文本比较两个已解析的路径（`_list_tree` 先 `realpath` 出边界，每个条目也先 `realpath`），比较本身不碰文件系统 | ✅ |
| `content.py` | 核心 | `/browse/content`：预览/下载，含 workspace 与 chat_id 边界校验；文件系统工作（工作区与路径解析、边界与敏感文件判定、至多 1 MiB 的文本读取）整体是同步函数 `_read_preview`，处理器经 `scan_slot.run_scan` 在工作线程里执行它；二进制文件在槽内只做判定，`FileResponse` 在槽外构造与发送 | ✅ |
| `search.py` | 核心 | `/browse/search`：harness `filesystem_suggest` SSOT 的文件名模糊搜索；先排序、后按名次逐个做安全判定，凑满 `limit` 即停，`stat` 只对返回的文件做；校验加搜索整段是同步函数 `_search_workspace`，处理器经 `scan_slot.run_scan` 在工作线程里执行 | ✅ |

## 依赖关系

- 上游：harness `path_security` / `core.security.path` / `filesystem_suggest`、`app.api.files.scan_slot`（扫描离开事件循环并排队）、`app.core.utils.errors`、`app.core.utils.response_utils`
- 下游：前端 WorkspaceDirPicker / WorkspaceFileBrowser
