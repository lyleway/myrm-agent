# app/database/repositories/chat_repo 子包架构

Chat / Message 仓储。类不持有实例状态：44 个方法全部是 `@staticmethod`，`db: AsyncSession` 由调用方传入；按实体拆成 4 个 mixin。`app.database.repositories.chat_repo` 导入路径不变，测试里 25 处 `patch("...chat_repo.ChatRepository.<method>")` 仍然命中同一个类对象。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 导出 `ChatRepository` 与 `SiblingDetail`（原模块对外面） | — |
| `common.py` | 辅助 | logger、`_DTO_COMPUTED_FIELDS` / `_INCOGNITO_BLANKED_FIELDS`、`_answers_of_turn` 过滤条件 | — |
| `chats.py` | 核心 | 聊天列表（侧边栏关键词按键入文本匹配标题、首条消息与消息正文：`%`、`_` 不是通配符；标题与首条消息保留键入的引号，消息正文去掉引号；只有空白的关键词不过滤）/详情、创建/更新、置顶、回收站生命周期、`folder_paths`（每个聊天的工作文件夹与额外文件夹路径，含回收站，一次查询供整批沙箱判断是否仍在用） | ✅ |
| `messages.py` | 核心 | 消息 CRUD、分页、FTS 搜索、extra-data 读写、FTS 命中 chat 解析；按位置（`(created_at, id)` 顺序）删除某条之后的消息，可只删给定 id 集合（`only_ids`），`message_ids_from` 取锚点及其后全部行（含不活跃的兄弟行）的 id | ✅ |
| `siblings.py` | 核心 | assistant sibling 选择/计数/详情（`SiblingDetail`、`_SiblingGroupInfo`） | ✅ |
| `routing.py` | 核心 | turn routing-tier 读取（`routingTier` 历史与动量窗口） | ✅ |
| `store.py` | 核心 | `ChatRepository(ChatsMixin, MessagesMixin, SiblingsMixin, RoutingMixin)`，无 `__init__`、无实例状态 | — |

## 说明

- 跨模块调用使用 mixin 限定：`MessagesMixin._fts_matching_chat_ids` / `MessagesMixin.get_last_user_message` / `SiblingsMixin._batch_sibling_counts`（均为同一 staticmethod，原实现不依赖多态）。
- `_answers_of_turn` 同时被 siblings 与 routing 使用，收敛到 `common.py`，避免两个业务模块互相 import。
- 消息级 FTS5 SQL 仍委托 `app/database/repositories/chat_message_search_repo.py`（既有边界）。

## 依赖关系

- 上游：`app.database.dto`、`app.database.models`、`app.database.repositories.chat_message_search_repo`
- 下游：`app/api/chats/chat/**`、`app/api/agent/**`、`app/services/chat/**`
