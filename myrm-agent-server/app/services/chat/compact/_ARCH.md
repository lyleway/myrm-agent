# compact/ — Chat context compaction implementation

## 架构概述

Server 业务层无损上下文压缩实现。`compact_service.py` 为对外 facade；本子包按职责拆分持久化、改写历史后的摘要结算、idle 估算、消息 IO、summarize 超时守卫、`compact_chat` 入口与手动压缩的运行登记。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
| --- | --- | --- | --- |
| `_constants.py` | 辅助 | 压缩/idle 阈值常量；停机等待手动压缩运行的上限 `COMPACT_RUN_DRAIN_TIMEOUT_S`；运行登记保留的条数 `COMPACT_RUN_HISTORY` | — |
| `_types.py` | 核心 | `CompactResult`、`CompactReason`（没压缩时的原因码闭集；Web 与 IM 按原码取文案，码值是线上契约） | ✅ |
| `_lock.py` | 辅助 | 每 chat 并发锁 | ✅ |
| `service.py` | 核心 | `compact_chat`（circuit + anti-thrash + idle stale；`request_tokens_for_guard` 对齐 gate 口径；人工请求 `explicit_request` 不经 anti-thrash 守卫，结果计入无效 streak 但至多计到守卫上限；省下的 token = 旧摘要 + 其后消息 − 新摘要，下限 0，这一口径由 `tokens_replaced_by_summary` 给出、空闲 drain 共用，累计统计不会把旧摘要已覆盖的行再记一遍；没压缩只回裸原因码，细节进日志；事务边界：先读、提交结束读快照、再调模型（秒到分钟级，期间不持有任何数据库快照，否则别处任一提交都会让随后的写以 `SQLITE_BUSY_SNAPSHOT` 失败、摘要白付）；落库交给 `persist.do_persist_to_db`，提交后会话不再有未提交的写（连续无效次数由守卫记录函数经存储自带的连接写入）；模型失败与超时的冷却立即提交，会话不提交就关闭会回滚它） | ✅ |
| `run.py` | 核心 | 手动压缩的运行登记（进程内，按运行 id 登记，只留最近 `COMPACT_RUN_HISTORY` 条）：压缩由模型摘要整段历史，耗时超过代理链上一个请求能活的时间，所以 `POST /compact` 只经 `start_compact_run` 受理并返回运行 id，压缩在后台任务里以人工请求（`explicit_request`）调 `compact_chat`，任务用 `get_session()` 自带会话；同聊天已有进行中的运行就加入它（返回同一个 id），否则开新的一次；页面按自己拿到的 id 询问，所以同聊天后来的另一次运行不会顶掉它的结果；超出条数时丢最早已结束的运行，进行中的从不丢；失败的运行记录状态、业务码与消息（`ValueError` 为 400 校验错误，其余为 500 内部错误，异常文本经脱敏），任务被取消或结束而没有结果也记为失败，登记从不停在 running；`get_compact_run(chat_id, run_id)` 供 `GET /compact/runs/{run_id}` 查询，登记里没有或属于别的聊天的 id 都当没有；`drain_compact_runs` 供停机时有界等待进行中的运行；每聊天一把的压缩锁在 `service.py`，撞上它的压缩（运行、IM `/compact`、回复前门禁、空闲压缩）得到 `concurrent_compaction_in_progress` | ✅ |
| `persist.py` | 核心 | DB 持久化 + failure cooldown；`do_persist_to_db` 先读压缩边界再写，起手取写锁（手动压缩、Pipeline 回调 `persist_compaction` 与空闲 drain 三条路径共用，否则读与写之间别处一次提交就让落库以 `SQLITE_BUSY_SNAPSHOT` 失败）；调用方在模型调用之前选定的边界必须仍是该聊天里的活跃消息（没给边界取最新一条活跃消息），被删除、或被重新生成 / 兄弟切换 / Focus & Flush 停用都抛 `ValueError`，不存指向已不在提示词里的消息的摘要 | ✅ |
| `history_change.py` | 核心 | `settle_compaction_after_history_change`：重试、重新生成、兄弟切换、撤销、截断与 rewind 在各自的事务里调用；摘要写入时间不早于变更点（或没有写入时间）就清空 `compacted_summary` / `compacted_before_id` / `compacted_at`，更早写入的摘要仍有效而保留；累计统计 `compacted_tokens_saved` 不清；删了行时重建会话召回索引（文档层只增不删，不重建就留着已删消息的原文） | ✅ |
| `compression_streak.py` | 核心 | Chat DB anti-thrash streak + harness store registration；写经存储自带的连接（守卫 `record_compression_effectiveness` 调 `set_streak`），异步 ORM 路径只读（`load_`/`hydrate_`），不在请求会话里留未提交的写 | ✅ |
| `idle_estimate.py` | 核心 | idle gate token 估算与 floor | ✅ |
| `message_io.py` | 辅助 | 消息加载/备份/LC 转换（压缩只读活动分支：被重新生成或兄弟切换停用的回复不进摘要）；`parse_existing_summary` 委托 harness `parse_structured_summary_json`（14 字段全量反序列化，失败 None） | ✅ |
| `summarize_guard.py` | 辅助 | `compact_chat` 调摘要模型的看门狗（手动压缩、IM `/compact`、回复前门禁与空闲压缩共用）：模型沉默超过 `COMPACT_INACTIVITY_TIMEOUT_S`（90 秒），或总耗时超过 `COMPACT_TOTAL_CEILING_S`（600 秒），就停掉模型调用并抛对应的超时异常。进展来自摘要调用逐块汇报的流式块（推理块也算），所以持续输出的慢模型不被无进展期限打断（总上限仍然生效）；没有流式输出的调用整个期间没有块可报，只在调用前后各报一次，单次调用超过无进展期限仍按无进展失败 | ✅ |
| `llm_config.py` | 辅助 | 用户模型 LLM 解析 | ✅ |
| `archive.py` | 辅助 | workspace 备份读取 | ✅ |

## 设计边界

手动压缩的请求形态是受理后轮询（`run.py`）。下面是本子包刻意不做的事，附上什么情况下该重新考虑。

| 刻意不做 | 为什么 | 重新考虑的条件 |
| --- | --- | --- |
| 同步请求靠心跳撑活（先发响应头，再周期性写空白字节，最后补 JSON） | 要新增仓库里没有的第二种长请求模式；页面直连后端的端到端测试验证不了代理路径；慢失败只能表现为 200 加体内错误信封；依赖链上每个中间层都不缓冲、不压缩响应 | 受理后轮询暴露出无法接受的复杂度，或出现必须保持单请求契约的外部调用方 |
| 调高 Next 代理的 `proxyTimeout` 或控制面的读超时 | 只救一条路：运营方自带的 Nginx（读超时）与负载均衡（空闲超时）默认都是 60 秒，我们改不了；也不改变「请求比中间层活得更久」的结构 | 别的长请求被确认会超过 30 秒，且各自的负责人要求统一抬高 |
| 用全局事件总线推送压缩结果 | 总线承载通知与刷新：新订阅者连上时只回放每个主题最近 100 条，尽力而为，没有「按运行取结果」的语义；压缩结果是请求范围的，调用方要在原位拿到并更新界面，以事件为主通道就得新增「等某个运行的事件」机制，处理领导者标签页转发、回放里的陈旧事件与丢事件，丢了还得靠状态查询兜底，等于两套；记忆重建与 Wiki 维护这两个同类长操作也不经总线 | 总线提供按运行的可靠投递，或出现第二个需要服务端主动推送的长操作 |
| 与记忆重建、Wiki 维护合并成通用的运行登记 | 三份登记的键与终态不同（记忆重建全局一条，Wiki 维护按范围一条，压缩按运行 id），合并要同时改动另外两份已上线的代码，收益没有量过 | 出现第四份同类登记 |
| 刷新页面后专门恢复进行中的压缩；取消进行中的压缩 | 刷新只是打断轮询，压缩照常完成并落库，刷新后再点压缩会加入进行中的运行，不需要专门的恢复逻辑；取消没有需求数据 | 用户反馈需要取消，或需要恢复 |
| 运行结束后保留的过期定时器 | 登记按运行 id 保存且只留最近 `COMPACT_RUN_HISTORY` 条，体量有界；记忆重建与 Wiki 维护两份登记也都不设定时器 | 被条数上限丢掉的运行被真实使用读到（用户看到「登记里没有这个运行」的失败提示），或结果里出现需要按时间清除的内容 |

## 依赖

- harness：`summarize_circuit_guard`、`compression_anti_thrash_guard`、`generate_structured_summary`、`summary_parser.parse_structured_summary_json`（compacted_summary 全字段反序列化）
- server：`Chat`/`Message` ORM、`database.connection::get_session`（运行自带的会话）、`core.utils.errors` 的错误工厂（失败运行的归类）、`ConversationRecallIndexService`、`core.utils.time_utils.as_utc`（SQLite 读回的时间补 UTC 后再比较）
