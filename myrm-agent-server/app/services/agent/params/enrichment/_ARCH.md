# app/services/agent/params/enrichment 子包架构

用户消息富化域。把原始 query 变成最终发给模型的那一份：@ 引用、上传文件、归档恢复动作、@专家指令、/learn 重写、超长文本溢出。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 聚合导出 `enrich_query` 与 archive restore / upload sync 的公共 API | — |
| `pipeline.py` | 核心 | `enrich_query()`：按固定顺序注入 archive restore、@mention（`web_fetch_enabled` 由转换器给出，`@url` 引用据此指向 `web_fetch_tool` 或报未读）、上传文件（`@` 引用里正文没能进入 `<mentioned_files>` 的存储文件排在附件之前、不论大小一并同步，让模型凭路径读到；没拷成的文件由同步按名称收集，查询里写明它们没有工作区路径）、@agent 委派、/learn 重写，最后过 ContextBomb 溢出；每一步都追加到 query 的副本，`request.query` 本身永不被改动（首轮草稿消息以同一对象作原始输入）；`EnrichedQuery` 返回最终 query + `ContextReferenceWarning` 告警（工作区不可用时追加 `workspace_unavailable`）+ restore 结果 + JIT 子 Agent | ✅ |
| `archive_restore.py` | 核心 | Typed archive restore 校验与 prompt 物化（`prevalidate_archive_restore_actions`、XML 注入） | ✅ |
| `upload_sync.py` | 辅助 | 上传文件 workspace 同步：>100KB 的文件、所有图片（不论大小：模型只能凭工作区路径引用附件图去编辑）与调用方点名的文件（`always_sync_ids`，不论大小）复制到 `{workspace}/_uploaded/`，每个文件以同一种 `<uploaded_files_in_workspace>` 条目（名称与工作区路径）追加到用户消息，不按类型或大小分流；写盘在工作线程里做，大文件不占住事件循环；目录里已有同样字节的副本就复用它的路径、不再拷一份，同名但内容不同才加 `_N` 后缀；该拷而没拷成的文件（本次调用的字节预算用完、存储里已没有它、读不到内容、写盘失败）由调用方传入的 `not_copied` 按（名称，原因）收集（存储描述不出的文件，调用方点名的按编号报，其余无从判断是否该拷，不报），以 `<uploaded_files_not_in_workspace>` 块（一句英文说明加每个文件的名称与原因）追加在路径块之后，模型不会去找一个从未生成的路径、已在消息里的内容（如附件图）仍可用；文件数上限（20）之后的编号不逐个查，只汇成一条「N more files」，请求不能借此让服务器读任意多的文件 | ✅ |

## 依赖关系

- 上游：`params/converter.py`（唯一调用方）、`params/mention/`（引用展开）、`params/reference_warnings.py`（告警的线上形状）、`params/helpers.py`（`_append_text_to_query`，追加文本而不改入参）、`params/conversion/chat_context.py`（workspace 与共享库）
- 下游：`app.services.chat.context_bomb_guard`、`app.core.channel_bridge.learn_handler`、`app.services.agent.agent_service`（@专家）
