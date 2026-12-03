# app/services/agent/params/enrichment 子包架构

用户消息富化域。把原始 query 变成最终发给模型的那一份：@ 引用、上传文件、归档恢复动作、@专家指令、/learn 重写、超长文本溢出。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 聚合导出 `enrich_query` 与 archive restore / upload sync 的公共 API | — |
| `pipeline.py` | 核心 | `enrich_query()`：按固定顺序注入 archive restore、@mention（`web_fetch_enabled` 由转换器给出，`@url` 引用据此指向 `web_fetch_tool` 或报未读）、上传文件（`@` 引用里正文没能进入 `<mentioned_files>` 的存储文件排在附件之前、不论大小一并同步，让模型凭路径读到）、@agent 委派、/learn 重写，最后过 ContextBomb 溢出；每一步都追加到 query 的副本，`request.query` 本身永不被改动（首轮草稿消息以同一对象作原始输入）；`EnrichedQuery` 返回最终 query + `ContextReferenceWarning` 告警（工作区不可用时追加 `workspace_unavailable`）+ restore 结果 + JIT 子 Agent | ✅ |
| `archive_restore.py` | 核心 | Typed archive restore 校验与 prompt 物化（`prevalidate_archive_restore_actions`、XML 注入） | ✅ |
| `upload_sync.py` | 辅助 | 上传文件 workspace 同步：>100KB 的文件、所有图片（不论大小：模型只能凭工作区路径引用附件图去编辑）与调用方点名的文件（`always_sync_ids`，不论大小）复制到 `{workspace}/_uploaded/`，每个文件以同一种 `<uploaded_files_in_workspace>` 条目（名称与工作区路径）追加到用户消息，不按类型或大小分流；写盘在工作线程里做，大文件不占住事件循环；目录里已有同样字节的副本就复用它的路径、不再拷一份，同名但内容不同才加 `_N` 后缀 | ✅ |

## 依赖关系

- 上游：`params/converter.py`（唯一调用方）、`params/mention/`（引用展开）、`params/reference_warnings.py`（告警的线上形状）、`params/helpers.py`（`_append_text_to_query`，追加文本而不改入参）、`params/conversion/chat_context.py`（workspace 与共享库）
- 下游：`app.services.chat.context_bomb_guard`、`app.core.channel_bridge.learn_handler`、`app.services.agent.agent_service`（@专家）
