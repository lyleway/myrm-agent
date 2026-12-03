# toolkits/filesystem_suggest


## 架构概述

通用 **本地路径建议** 工具包（聊天 `@` 引用补全与 browse 搜索的后端原语）。只负责单机文件系统枚举、路径安全过滤和模糊排序；不包含 HTTP、chat_id、GUI 状态、多租户或业务存储语义。

`WorkspacePathIndexer` 是 workspace 文件列表的 **SSOT**（单一事实来源）：`GET /files/suggest` 与 `GET /files/browse/search` 共用同一枚举器和 `rank_basename` 排序。

枚举有固定的文件数上限，取值只在 `indexer.py` 内定义。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 导出 path suggestion 公共 API | ✅ |
| `indexer.py` | 核心 | 有界文件枚举。优先 `git ls-files --cached --others --exclude-standard`（只列工作区子树，目录名按字面量 pathspec 处理，不读整个仓库），降级 `os.walk`，带短 TTL 缓存 | ✅ |
| `models.py` | 核心 | Workspace suggestion DTO 与选项模型 | ✅ |
| `suggest.py` | 核心 | GUI 友好的文件/目录建议排序；支持 basename 模糊匹配和 slash/path 目录模式。先排序、后按名次逐个做安全判定，凑满 `limit` 即停：一次查询的判定次数是返回条数加名次靠前被拒的条数，不随命中总数增长；文件大小只对返回的文件读取 | ✅ |

## 消费方

| 层 | 位置 | 用途 |
|----|------|------|
| Server REST | `myrm-agent-server/app/api/files/suggest.py` | `GET /api/v1/files/suggest` — 聊天框 `@` 引用补全 |
| Server REST | `myrm-agent-server/app/api/files/browse/` | `GET /api/v1/files/browse/search` — 文件浏览搜索 |
| Frontend | `services/chat/references.ts`（`@` 引用候选）、`services/chat/workspace.ts`（文件浏览搜索） | 调用上述 API |

**非 Agent 工具**：无 `*_agent_tools.py`，不进 tool registry，零 LLM token 占用。
