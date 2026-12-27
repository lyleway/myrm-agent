# app/services/agent/params/mention/references 子包架构

每类 `@` 引用一个处理器。处理器负责"读这一种引用、按 `../xml.py` 的内联预算判定能否内联、产出一段 XML 片段、报告自己的字节数"；调度顺序、单条消息的引用上限与 token 预算告警由 `../pipeline.py` 持有。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | `HANDLERS` 注册表：`ref.type` → async 处理器，顺序与调度链一致 | — |
| `git.py` | 核心 | `@staged` / `@diff`：读 git diff（`hardened_git_argv`），无改动时给明确占位 | ✅ |
| `folder.py` | 核心 | `@folder:`：工作区受限路径 + 200 条上限的目录树；块的 `path` 属性是校验过的工作区相对路径（根为 `.`），不取前端传来的标签 | ✅ |
| `url.py` | 核心 | `@url:`：不抓取页面，片段给出网址并指向 `web_fetch_tool`（用户的网络黑名单、`net_fetch` 能力、页面文本的不可信数据边界与污点追踪都在该工具里，消息构建时读页面就绕过了它们）；智能体没有该工具时给明确的未读错误片段，缺网址报 `missing url` | ✅ |
| `workspace_file.py` | 核心 | `@file`：路径越界/敏感文件拒绝、行区间读取、Office 文档解析、二进制判定（正文前 8000 字节含 NUL 即给元数据块，不论扩展名；Office 文档先解析、不做此判定）、内联预算；块的 `path` 属性是校验过的工作区相对路径，不取前端传来的标签；读取只读到单文件预算多一个字符（整文件一次读，行区间按片段读、起点前的行读过即弃），所以内存与文件大小、行长无关，超出的给 `Content too large to inline (over 100.0KB)` 并写明 `path:start-end` 续读；整个同步处理放进 `asyncio.to_thread`，大文件读取与文档解析都不占事件循环 | ✅ |
| `stored_file.py` | 核心 | 上传/生成文件：从 `files_service` 读内容，PDF/Office 解析，二进制（扩展名或正文前 8000 字节含 NUL）与超限降级；`StoredFileFragment` 带上片段、字节数与「正文不在片段里、只有工作区副本能让模型读到」的标记，处理器据此把文件 id 记进 `MentionContext`（读不到的文件、缺 id 与已内联的文件不记） | ✅ |
| `codebase.py` | 核心 | `@codebase`：有上限的 `os.walk` 统计（无索引），引导 Agent 用 grep/glob 工具 | ✅ |
| `wiki.py` | 核心 | `@wiki:` 概念页与原始文件：经 `WikiStructure` 读取，缺失/超限给明确片段 | ✅ |
| `prior_chat.py` | 核心 | `@chat:`：召回索引的 summary + snippet；无痕网页会话拒绝、索引缺失时重建一次 | ✅ |
| `artifact_range.py` | 核心 | 产物选区：前端直传文本，仅做内联预算与空选区判定 | ✅ |

## 依赖关系

- 上游：`../context.py`（累加状态）、`../xml.py`（片段与预算）、`../documents.py`（文档解析）
- 下游：harness（path security / file parsers / wiki / conversation search）、`app.core.storage`、`app.services.chat`
