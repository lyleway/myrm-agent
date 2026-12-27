# app/services/agent/params/mention 子包架构

`@` 引用子域。把 GUI 传来的结构化引用展开成一段注入用户消息的 XML 上下文。

调度顺序、单条消息的引用上限与 token 预算告警由 `pipeline.py` 持有；单文件与总量的字节预算由各处理器按 `xml._can_inline` 自行判定；各类引用的读取实现放在 `references/`，每个 `ref.type` 一个模块，互不编排。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 聚合导出公开 API（`_build_mention_reference_context`、`_inject_mentioned_files_into_query` 等）与测试直接使用的处理器、片段与预算函数 | — |
| `pipeline.py` | 核心 | 调度 `HANDLERS`：单条消息最多展开 `_MENTION_MAX_FILES`（10）条，超出的引用不读取，以 `<omitted_references>` 点名并让模型告诉用户哪些没读（正文最多列 20 个名字，列不全时说明句写出总数与已列个数；工作区文件与文件夹引用点名用校验过的工作区相对路径，不同文件夹里的同名文件才分得开，其余类型用标签），另只发一条聚合告警（`reference_limit`，带上限、总数与跳过个数）；展开后的体量超过窗口的 25% / 50% 时发 `injection_over_budget`（带 token 数、阈值与百分比），只陈述体量，不声称内容被截断；告警都是 `ContextReferenceWarning`（code + 数字，没有句子）；组装 `<mentioned_files>`；`_inject_mentioned_files_into_query()` 把上下文追加到 query 的副本，不改入参；可选的 `unread_stored_file_ids` 收下正文没能进入块的存储文件 id，调用方据此把它们放进工作区 | ✅ |
| `context.py` | 辅助 | `MentionContext`：一次展开的可变累加状态（workspace、agent、该智能体能否抓网页、fragments、已用字节、`ContextReferenceWarning` 告警、正文没能进入 `<mentioned_files>` 的存储文件 id） | — |
| `xml.py` | 辅助 | `<mentioned_file>` 三种片段形态、`<omitted_references>` 片段（首行是给模型的说明：这些引用没读，要告诉用户，不要当作已读来回答；标签多于列出上限时，说明句写出总数与只列了前多少个，模型才不会把看得见的当成全部）、大小格式化、内联预算判定与 `100KB/500KB` 常量、超限文本的续读提示句 `_LINE_RANGE_HINT` | ✅ |
| `documents.py` | 辅助 | Office/PDF 解析、文档与二进制扩展名分类、正文前 8000 字节（git 同一窗口）的 NUL 探测 `_is_binary_content`，以及两条读取路径共用的二进制提示句 `_BINARY_CONTENT_HINT`（工作区文件与存储上传共用） | ✅ |
| `workspace_path.py` | 辅助 | `resolve_workspace_path()`：把请求路径拼进工作区（越界、绝对路径、空字节与符号链接逃逸抛 `ValueError`），同时给出模型读到的名字，即工作区相对 POSIX 路径（根为 `.`）；文件与文件夹两个处理器和超限点名清单都从这里取名，块与清单不会给同一个文件两个名字，同基名的两个文件也不会同名 | ✅ |
| `references/` | 子包 | 每类引用一个处理器，聚合出口见 `references/_ARCH.md` | ✅ |

## 依赖关系

- 上游：`params/models.py`（`MentionReferenceRequest` / `MultimodalQuery`）、`params/helpers.py`（`_append_text_to_query`，追加文本而不改入参）、`params/reference_warnings.py`（告警的线上形状）、`params/enrichment/pipeline.py`（调用方）
- 下游：harness 路径安全 / 文档解析 / `WikiStructure`、`app.core.storage`（上传）、`app.services.chat`（历史会话召回）
