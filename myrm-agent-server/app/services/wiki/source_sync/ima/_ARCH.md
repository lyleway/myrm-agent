# source_sync/ima/

## 架构概述

腾讯 ima 知识库与笔记的**只读**导入连接器：ima OpenAPI → 台账（逐条状态）→ 转 Markdown → `publish_raw` → wiki `raw/ima/`。零 LLM；不写、不删用户的 ima 数据。凭证账号级加密存储，同步按 agent scope 隔离。

同步走 Cron 原生通道：每个 agent 一个 INTERVAL router job（命令 `__wiki_ima_sync__`），每次执行一个**时间盒切片**（约 5 分钟），未完成时用 `JobResult.retry_at` 自续跑，限流/故障退避同样经 `retry_at`，不计失败。重启、暂停、切片超时都从持久化游标继续。

上级文档：[../_ARCH.md](../_ARCH.md)

## 数据流

`inventory`（BFS 遍历文件夹树 + 笔记，写台账，标记 generation，远端消失只标 `remote_deleted`）→ `fetch`（`pending` 行并发导入，每条落到唯一终态）→ 一轮结束 `backfill_complete`。首轮回填完成前不自动编译；之后仅新增/变更条目按用户的 `auto_compile` 入队，且发布时只暂扣（`../deferred_enqueue.py`，持久账本），切片内先做增量 dedup 扫描再放行：落入待审 EXACT/NORMALIZED 重复组的条目留在 Duplicate Review，用户处理后幸存文档自动入队编译，避免同一文档被编译两次。变更用户选择的库（`ImaSyncConfig.fingerprint()` 变化）会重启 inventory。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 对外导出 cron 入口、用户操作、状态读取与错误类 | ✅ |
| `errors.py` | 类型 | `ImaError` 层级；`kind` 是持久化与 UI 文案映射的稳定键，引擎仅凭 `kind` 决定重试/暂停/放弃。`ImaAuthError` 只代表「这次请求被拒」（ima 对密钥失效与「密钥有效但无权读这一项」同样答复）；`ImaPermissionError`（`kind="permission"`，`ImaPermanentError` 子类）是 ima 文档化的「密钥有效但不能读这条」业务码；`ImaPageUnavailableError`（`kind="page_unavailable"`）是网页打不开的条目级失败，其子类 `ImaNeedsLoginError`（`kind="needs_login"`）表示网页要登录才读得到，导入器对两者一视同仁（该条失败、整遍继续），差别只在 `kind`，UI 才能说「需要登录」而不是「打不开」 | ✅ |
| `models.py` | 类型 | ima 松散响应的类型化视图与解析器（唯一知道字段拼写的位置）；媒体类型常量；笔记条目两种拼写都读（嵌套 `basic_info.docid` 与扁平 `note_id` + `note_ext_info`）；笔记页里一条都读不出来时抛 `ImaPermanentError`（形状变了，不当成「账号没有笔记」） | ✅ |
| `transport.py` | 传输 | `POST https://ima.qq.com/<prefix>/<method>`、凭证头、信封解包、错误分类、瞬时失败退避；origin 为常量。业务码分类：20004/200002/110030 → auth；20002/110021/200001/20005 → rate_limit（后两个来自第三方 Obsidian 插件的限流码集合，其中 `20005` 是用户报告、插件作者未能验证，厂商文档未列）；110010/100003/210003 → transient；100005/210005/210011/210034 → permission；其余 → permanent。`Retry-After` 只认 ASCII 数字秒数，日期等其余形态回落默认 60 秒；HTTP 429 的错误消息带状态码和截断到 32 字符的原始 `Retry-After`，引擎的暂停日志据此看到服务端真正发了什么。错误消息始终带状态码或数字码，日志里能定位未知故障 | ✅ |
| `client.py` | 客户端 | 知识库/笔记方法表（只读）：`verify`/`list_knowledge_bases`/`list_knowledge_page`/`get_media_info`/`get_note_text`/`list_notes_page`（笔记走 `list_note_by_folder_id` 游标列表，空 `folder_id` = 全部笔记，每页 ≤20；`get_note_text` 的请求同时带 `note_id` 与 `doc_id`，因为 ima 公开的两份笔记接口文档对该 id 的叫法不一致，一份写 `note_id`、一份写 `doc_id`） | ✅ |
| `media.py` | 下载 | 签名 COS URL 的受限下载：仅 https + 腾讯域白名单（`myqcloud.com` 及其子域，加 ima 自有资源主机 `res-pkb` / `res-skb` 的精确匹配）、禁重定向、不带 ima 凭证、流式字节上限 | ✅ |
| `identity.py` | 标识 | 条目 key（`(kb, 父目录, 标题)`，`media_id` 仅作版本信号；同目录同标题的后到条目改用含 `media_id` 的 fallback key）与 `raw/ima/...` 路径（受 raw gate 路径预算约束；Windows 设备名如 `CON`/`NUL` 的目录段加 `_` 前缀） | ✅ |
| `ledger.py` | 台账 | `ImaLedger`：状态机唯一属主（pending/synced/failed/unsupported/too_large/blocked/dismissed/remote_deleted/duplicate）；用户删除的 raw 视为 `dismissed` 永不复活；同 key 冲突时已拥有行的条目保持原行（列表顺序不会让文档换行），其余先到者占 key、后到者落到 fallback key；计数/报告/重试/编译只读当前所选范围（容器），已取消选择的库行原样保留 | ✅ |
| `state.py` | 状态 | `wikiImaSync`（所选库/笔记开关）与 `wikiImaSyncState`（可续跑 inventory 游标、generation、`backfill_complete`、`needs_reauth`、`config_fingerprint`）的 scoped UserConfig 读写；游标是不透明 token，原样持久化、不设长度上限（上限会让一个超长游标使整份状态无法重载而重置同步） | ✅ |
| `credentials.py` | 凭证 | `imaCredentials`（加密，**不在** `ConfigKey` 中，通用 config 端点读不到）；只暴露掩码后的 client id | ✅ |
| `context.py` | 上下文 | 单切片共享上下文：时间预算 + 停止信号 `stop`（同步被撤回时置位：job 暂停/删除或所选范围变了；置位后 `time_left()` 归零：盘点与导入循环都在下一条处收尾，已认领的在途条目照常写完，其余行留在台账里由下一片续跑）+ 节流的 state 持久化（15s）+ 切片内密钥核验 `require_valid_key`（被拒请求是「密钥失效」还是「密钥有效但无权读这一项」靠一次轻量 `verify` 区分，每片至多一次、各 worker 共用；核验自身限流则上抛、核验自身失败则按瞬时失败重试）+ 条目失败汇总（供切片末尾的单行日志） | ✅ |
| `inventory.py` | 阶段 | 可续跑盘点：库文件夹树 BFS（持久化队列）+ 笔记（持久化游标 `notes_cursor`）；仅对干净完成的容器标 `remote_deleted`；列表只在服务端 `is_end` 时算完成（笔记页内全已删不终止），游标缺失/重复而未到 `is_end` 记为该容器失败（不标删）；某个库或笔记通道被拒时先核验密钥——失效则整片停止并要求重连，有效则只丢弃该容器（`failed_containers`，不标删），其余库照常导入；每页写入（`_record`）起手 `acquire_write_lock`：先读该页已有台账行再写，被并发提交打断会以 SQLITE_BUSY_SNAPSHOT 失败并让整片内部退避 | ✅ |
| `content.py` | 转换 | 单条解析为 Markdown + 保真度标注（`images_remote`/`body_truncated`/`layout_flattened`；笔记纯文本是厂商文档推荐的读取格式，作基线，不计为有损）；复用 `bytes_to_wiki_markdown` 与 `web_fetch`；网页抓取失败时向抓取引擎问失败原因（`get_failure_reason`）：原因是需要登录（401 或被重定向到登录页）就抛 `ImaNeedsLoginError`，其余原因与「页面打开了但正文为空」（此时没有失败原因可问）都抛 `ImaPageUnavailableError`；标题/目录/来源链接等远端文本在写入 frontmatter 前压成单行，换行不能结束或伪造字段 | ✅ |
| `importer.py` | 阶段 | 有界并发导入（3 worker、单条 150s 超时、节流）；每行恰好一个终态；仅「经核验确认密钥失效」的鉴权失败、限流与连续的连接级瞬时失败会停止整池，失效网页只记为该条的失败。密钥有效但被拒的条目记为 `failed`（`permission` / 笔记通道 `notes_permission`，终局，获得授权后可由用户重试）；`ImaPermissionError`（如他人笔记）记为 `unsupported` / `not_owner`（跳过而非失败）；核验本身失败按瞬时失败重试。台账读写失败（认领行或记录结果）同样停池：其余 worker 收尾后才上报 `internal`，切片返回后不留在写台账的后台 worker。每片末尾只写一条 WARNING 汇总（类别计数 + 首个已知原因，含 ima 数字码，不含标题与正文） | ✅ |
| `engine.py` | 引擎 | `run_slice`：idle→inventory→fetch 的相位推进，把失败映射为调度建议（`retry_after_s`）；限流暂停取服务端提示、夹在 30 秒到 1 小时之间（与失败退避同一上限），写 WARNING（暂停时长 + ima 数字码）；未预期异常记 `internal` 并退避重试，细节只进日志 | ✅ |
| `job_runner.py` | 入口 | cron 入口 `run_ima_sync_job`：单飞锁；开跑前取未暂停的 job（`find_active_job`，已暂停/已删除就不启动切片）；切片运行期间一个看护任务每 `_MANDATE_POLL_S`（1 秒）问一次「同步是否仍被需要」——job 仍存在且 ACTIVE（`is_job_active`，按 id 单行读），且所选范围与切片开始时一致（`ImaSyncConfig.fingerprint()`）——不再需要就置位 `ctx.stop`，切片在下一条处收尾，而不是跑完时间盒。看护是拉取式、不登记任何东西：暂停落在 job 触发与切片启动之间、卡片暂停、断开、改选库、通用 cron 列表/API、agent 自己的 cron 工具都走同一条路径；读失败不算答案（切片继续，每片只记一条 WARNING，下一秒再问）；看护任务随切片结束（`finally` 里取消并等待）。收尾仍以 `retry_at` 结束，已暂停/已删除的 job 不会因此复活，见 harness `engine/job_freshness.py`；凭证/archiver 装配、延迟入队装配（仅 `backfill_complete` 且 `auto_compile` 时）；顺序固定为 切片 → 增量 dedup（`run_post_sync_dedup_scan`，有未被扫描覆盖的暂扣文件或一轮结束时）→ `await` 放行（`finally`；切片抛错或扫描失败时放行本轮文件）→ ingest 快照 | ✅ |
| `job.py` | Cron | 每 agent 同步 job 的创建/恢复/暂停/批量删除与 `trigger_now`（按 command + agent_id 查找），`find_active_job` 按 agent 取未暂停的 job、`is_job_active` 按 id 单行读 job 是否仍存在且未暂停（看护任务每秒问一次）；创建时带一句面向用户的中/英说明（cron 列表里名字下的那一行；cron 管理器要求非 shell 任务必须有，router 任务不会把它交给模型，措辞不暴露实现细节） | ✅ |
| `operations.py` | 操作 | 连接（先校验再存）、断开（先删各 agent 的 job，再清凭证；运行中的切片发现 job 不在了就收尾）、选库（名称取自 ima 列表；运行中的切片发现所选范围变了就收尾）、启动/暂停（运行中的切片发现 job 已暂停就收尾）/恢复、重试失败、仅编译 ima 已导入文档 | ✅ |
| `report.py` | 读取 | 聚合状态与条目报告（只给原因码，不给原始报错；仅统计当前所选范围，并带上共享的自动编译开关与本轮未能完整读取的所选库名 / 笔记通道 `unreadable`） | ✅ |
| `schemas.py` | 类型 | API 响应契约（`ImaStatus`/`ImaItemView`/`ImaUnreadable`/…） | ✅ |

## 测试

目录 `tests/services/wiki/source_sync/ima/`（夹具契约，用 `httpx.MockTransport`，不碰真实 ima），外加目录外的两个文件。

| 文件 | 类型 | 覆盖 |
|---|---|---|
| `conftest.py` | 夹具 | 隔离的文件库（不用 `:memory:`：导入器并发 worker 各开短会话，内存库会让它们共用一个连接而互相回滚）；cron 入口的 `harness` 夹具；`loopback_web` 夹具（回环站点，加上允许访问回环的真实抓取引擎，`content` 里的 `web_fetch_tools` 换成它：登录墙与状态码由引擎自己判定，不是脚本替身替它回答） |
| `support.py` | 替身 | 脚本化的 ima API、脚本化下载，以及引擎级测试的构造器 |
| `job_runner_support.py` | 替身 | cron 入口测试用的替身：切片运行器接线到什么、它们记录了什么 |
| `test_transport.py` | 测试 | 信封的各种拼写、业务码分类与消息带数字码、重试策略、固定 origin 与凭证头、非纯秒数的 `Retry-After` 回落默认暂停、429 消息带状态码与截断后的原始 `Retry-After` |
| `test_models_and_client.py` | 测试 | 对照手写的载荷：列表页里目录与文档的各种拼写、缺 id 或名称的库被跳过、笔记页跳过已删笔记并剥掉任意层嵌套、扁平形状从扩展块读笔记 id 与笔记本、没有任何一条能读时抛错而不是当作空页、媒体信息、两个端点的库合并去重并排序、游标重复即停、笔记列表与纯文本正文的请求形状（正文请求同时带 `doc_id` 与 `note_id`） |
| `test_media_and_identity.py` | 测试 | 下载：不可信 URL 拒绝、可信放行、只转发安全头、不跟随重定向、状态码分类、上限按声明长度与流式累计两处执行；标识：条目 key 确定且按范围区分、改名或移动换 key、不同目录同名不冲突、路径在门禁预算内（超长 CJK 标题与深目录）、Windows 设备名不成目录名、已知文档后缀从标题里去掉 |
| `test_content.py` | 测试 | 条目解析：渲染确定且带出处、不重复已有标题、远端标题留在 frontmatter 字段内；未知类型、音视频、无下载地址（含没有笔记编号的笔记）、空笔记、转换后为空都判不支持；已被笔记通道覆盖的是重复；网页走 web fetch 并标注截断，不可达是可重试而非不支持（类型恰为 `ImaPageUnavailableError`）；经真实抓取引擎读回环站点：重定向到登录页与 HTTP 401 记为需要登录（`ImaNeedsLoginError`，消息带引擎给出的原因），404 仍是打不开；页面打开了但正文为空、或抓取一直不结束而超时时，即使引擎记着该地址需要登录也不算需要登录；带签名头的网页快照按 HTML 下载；保存的 HTML 文件读成 Markdown，没有文字则判不支持；PDF 标注排版被展平 |
| `test_credentials.py` | 测试 | 凭证静态加密且不是公开配置键、往返与清除、只存了一半视为未连接、client id 掩码 |
| `test_ledger.py` | 测试 | 台账状态机：新条目 pending 并计数、版本变化重新入队、用户删掉 raw 文件即永久跳过、认领顺序与重试预算、`retry_failed` 恢复预算、远端删除只动干净容器里没见到的行、改名与替换与重现、保真度与字符计数、范围隔离、只统计与重试所选范围；同标题条目（同批、跨页、下一遍、列表换序）各占一行且 key 稳定，同一远端条目同批出现两次只算一行 |
| `test_report.py` | 测试 | 状态聚合与条目分桶，只给计数与原因码：新装为未连接且为空、聚合计数与 job 状态并掩码账号、「读不全」只针对所选范围、桶不含原始报错、状态与分桶只覆盖所选库、共享的自动编译开关、下次检查只在仍在未来时显示 |
| `test_sync_engine.py` | 测试 | 真实台账、状态存储与 raw 门之上的端到端切片：首遍导入文档、文件夹与笔记；未变的第二遍不下载不发布；替换文件被取代；远端删除只记录且保留本地副本；不完整的盘点与停滞的库列表都不判远端删除；关闭笔记通道则整条跳过，已被笔记通道覆盖的链接笔记不重复导入；超时从持久游标续跑，游标任意长度可重载；停止请求让导入在条目边界收尾并由下一片续跑；换选择重启盘点并暂扣自动编译；含凭证的笔记脱敏并标部分保真；同名文档各自导入且稳定；状态跨重启 |
| `test_notes_lane.py` | 测试 | 笔记通道：游标分页、已删页不终止、跨切片续跑、限流后从游标续跑；停滞、形状异常与无笔记权限都不判远端删除；笔记游标同样在停止后续跑 |
| `test_sync_engine_failures.py` | 测试 | 鉴权、限流（暂停在下限与上限之间：低于下限、区间内、缺失、毫秒误写、无穷大）、瞬时与永久失败、未知异常的内部退避，取消不被吞；每个条目失败各有终态且不中止整遍（含打不开的网页，以及需要登录的网页：它们在台账里各有自己的原因码 `needs_login` 与 `page_unavailable`，整遍照常完成）；库条目凭证被拒停池且行保持 pending；无笔记权限只让笔记失败而整遍照常完成；认领或记录结果时台账失败都等在途条目收尾再停池 |
| `test_permission_gate.py` | 测试 | 权限语义：被拒请求先核验密钥（库、笔记、条目三个层级）、密钥失效仍要求重连、多条被拒共用一次核验、核验自身限流或失败、授权后重试、200001 等限流码暂停而非判失败、限流与失败汇总的日志内容，无已知原因时汇总不带原因标签 |
| `test_job.py` | 测试 | 真实 `CronManager` + 内存存储（不用假 cron：创建校验、暂停、恢复、删除、触发都是真实语义）：创建一个 INTERVAL router 任务并立即触发、说明文案随 locale 且不含实现术语、重复启动复用并恢复已暂停任务、按 agent 隔离且忽略其他 command、批量删除只动 ima 任务、`is_job_active`（按 id）随暂停、恢复、删除变化、`find_active_job` 按 agent 区分且跳过已暂停的 job；另有真实调度器的契约（调度器约 2 秒后才取走任务，测试里用一个挂起的运行器）：运行中的任务读到的仍是 ACTIVE、运行结束后仍 ACTIVE 且下一次在 6 小时之后，运行中被暂停或删除立刻被 `is_job_active` 与 `find_active_job` 看到。切片收尾的看护全靠这个答案，调度器若在运行期间改了任务状态，每个切片都会立刻收尾 |
| `test_job_runner.py` | 测试 | cron 入口：单飞、入队装配、扫描 → 放行 → 快照的顺序，切片抛错、扫描失败、扫描被跳过仍放行，以及切片结果到调度建议的映射 |
| `test_job_runner_mandate.py` | 测试 | 切片运行中 job 被暂停或删除、所选范围变了即收尾；只改库名或重复保存同一选择不收尾；撤回只影响该 agent 的切片且各读各自的选择；暂停落在读 job 之后仍被发现；读不到答案不收尾且只记一条 WARNING、之后仍会再问；看护任务随切片结束（含抛错与被取消）；job 已暂停或删除时不启动切片 |
| `test_operations.py` | 测试 | 用户操作：连接先校验再存、被拒的凭证不落盘、空白凭证不发网络请求、重连清掉该 agent 的重连标记、断开先删 job 再清凭证；选库名取自 ima、丢未知 id、去重、封顶；开始需要凭证与所选内容；暂停只动该 agent 的 job；`retry_failed` 只在有条目被重置时触发 job 且不碰未选库；按范围的 compile（只排队 ima 导入的文档、跳过编译器正在处理的、没有文件时不动作、等重复审阅、忽略未选库） |
| `test_inventory_write_contention.py` | 测试 | 库存页的写入在另一个写者持写锁时先等锁再读，写者提交后落库（真实事务策略的文件库，夹具 `tests/support/policy_sqlite.py`） |
| `test_live_probe.py` | 探针 | 只读地探测真实 ima 账号的响应形状，不写 ima 也不写 vault；没有 `IMA_CLIENT_ID` 与 `IMA_API_KEY` 时跳过。运行：`IMA_CLIENT_ID=... IMA_API_KEY=... ./myrm-dev test myrm-agent/myrm-agent-server/tests/services/wiki/source_sync/ima/test_live_probe.py -s` |
| `tests/api/wiki/test_wiki_ima_routes.py` | 测试 | ima 端点、凭证掩码、通用 config 端点读不到 `imaCredentials`、cron 拒绝（`ValueError`）映射为 `sync_unavailable` 并把原因记为 WARNING |
| `tests/core/cron/test_wiki_router_job_runner.py` | 测试 | `__wiki_ima_sync__` 分发：一个切片通过 `retry_at` 重新排期且不投递 |

## 依赖

- `app/services/wiki/source_sync/publish_helpers.py` — `publish_source_markdown`（SUPERSEDE，`caller="settings"`）
- `app/services/wiki/source_sync/deferred_enqueue.py` — 暂扣到 dedup 扫描之后的 compile 入队（持久账本）
- `app/services/wiki/source_sync/content_convert.py` — 文档转换
- `app/services/wiki/_userconfig_scoped.py` — scoped UserConfig 持久化
- `app/services/config/service.py` — 凭证加密存储
- `app/database/models/wiki_source_ledger.py` — 台账表
- `app/core/cron/adapters/{setup,wiki_router_job_runner}.py` — cron 管理器与 `__wiki_ima_sync__` 分发
- `app/api/wiki/routes/ima.py` — REST
