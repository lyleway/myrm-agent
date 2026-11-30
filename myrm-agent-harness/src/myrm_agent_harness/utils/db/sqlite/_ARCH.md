# db/sqlite/

## 架构概述
统一的 SQLite 硬化工厂：每个 store 通过它打开连接，获得一致的持久化 / 隐私 /
并发 / 崩溃恢复保障（声明式 Profile + 连接硬化 + 文件级完整性守卫）。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 对外导出 Profile 预设、连接硬化、完整性原语、补列与 SchemaGate | ✅ |
| `profile.py` | 配置 | 冻结的 `SQLiteProfile` PRAGMA 规格与五档预设（`DEFAULT`/`DURABLE`/`SENSITIVE`/`CACHE`/`READONLY`） | ✅ |
| `integrity.py` | 叶子 | 文件级守卫与崩溃恢复：header magic 校验、`page_count` 截断不变量、孤儿 WAL 清理、有界 `quick_check_sync`、WAL `checkpoint_truncate`、`incremental_vacuum`、`prepare_database_file` | ✅ |
| `schema_columns.py` | 叶子 | `add_missing_columns`：给旧版本建的表补列。先读列清单，列齐全则不写、不取写锁；补列语句失败只放过“duplicate column name”（别的打开方在读取之后补了同一列），其余错误（含写锁被占）照常抛出 | ✅ |
| `schema_gate.py` | 叶子 | 存储能力契约 `StorageCapabilities` 与 Fail-Closed 启动门禁：`PRAGMA user_version` 防降级破坏、结构完整性校验 | ✅ |
| `hardening.py` | 核心 | `harden_connection_sync/async`（应用 Profile 与可选能力门禁，返回 journal 模式）、`connect_async` 上下文管理器（短连接）、`open_hardened_async`（长连接：连接 → 加固 → 调用方的 `prepare` 建表或迁移 → 返回；任一步失败或被取消都先关闭连接再重新抛出，持有者拿到的要么是完整连接，要么什么都没有）、`RollbackBeforeCloseConnection`（上面两种连接用的连接类：关闭前先回滚）、`should_fallback_to_delete`（WAL→DELETE 降级的唯一决策真源） | ✅ |

## 模块依赖
- `hardening.py` → `profile.py`、`integrity.py`（叶子，无内部反向依赖）
- 消费方：harness 内全部 SQLite store；业务层 `myrm-agent-server/app/database/factory.py`
  的 SQLAlchemy 监听复用 `should_fallback_to_delete`，使主库共享同一 EIO 安全回退契约；同一文件创建的引擎也用
  `RollbackBeforeCloseConnection` 作连接类，使主库与 harness 的 store 共享同一“关闭不留写锁”契约。

## 关键契约
- **EIO 安全回退**：仅当错误确定性地表明文件系统不支持 WAL 时才永久降级为 DELETE；
  当 on-disk header 证明数据库已是 WAL 时绝不降级（瞬时 I/O 错误保持 WAL）。
- **长连接不留半成品**：懒打开连接的 store 经 `open_hardened_async` 在自己的锁里打开，成功后才保存；打开失败或被取消时连接已被关闭，下一次调用从头再来。`close()` 拿同一把锁，与打开重叠的关闭会等它结束。
- **关闭不留写锁**：`connect_async` 与 `open_hardened_async` 的连接类是 `RollbackBeforeCloseConnection`，`close()` 先回滚再关闭。任务在语句执行与 `RETURNING` 取行之间被取消时，连接上还留着一条未完成的语句，而 SQLite 的 `sqlite3_close_v2` 会把这样的连接留作 zombie，连同写事务的 WAL 写锁一直保留到那个游标被垃圾回收；被取消任务的栈帧只要还被取消异常引用，游标就不会被回收，其它写入方都得等满 busy_timeout。先回滚就释放写锁（测试 `tests/utils/db/sqlite/test_rollback_before_close.py`，空闲队列的认领路径见 `tests/agent/background_worker/test_idle_registry.py`）。
- **补列不吞锁错误**：“列已存在”与“写锁被占”同为 `OperationalError`，只有报错文字能区分；`add_missing_columns` 只放过 “duplicate column name”，其余原样抛出，所以缺列的旧库遇到被占的写锁时是一次明确的失败，而不是一张少了列的表（测试 `tests/utils/db/sqlite/test_schema_columns.py`，`tests/toolkits/wiki/test_indexer_startup.py`）。
- **撕裂写守卫**：`cell_size_check=ON` 早检测 B-tree 撕裂；`page_count` 不变量检测物理截断。
- **隐私**：`SENSITIVE` 档 `secure_delete=ON`，删除即抹零（用于 PII 假名库）。

## 已决定不做（含重开条件）
- **不给 `close()` 加 `asyncio.shield`，也不让它绕开打开用的锁**：原型实测（未在实施版本上复跑）连续两次取消 0/240 泄漏，`shield` 解决的是不存在的问题，还会让取消的语义变复杂；关闭与打开竞争时泄漏的连接，改前的代码是 2/60，让 `close()` 不拿锁则升到 36/60。实施版本上 720 次随机竞争 0 次泄漏。出现真实的「被取消后连接泄漏」证据时重新评估。
- **不给 `harden_connection_*` 里的 WAL 切换加锁争用重试**：它被各个长连接 store 共用，改它的影响面远大于收益；记忆库在生产里只有一个创建者，经管理器接口的真实首次使用 1200 次试验 0 次报错，只有人为构造的「同一时刻并发打开同一个全新库文件」才碰撞（8–54%，不能外推），而 `open_hardened_async` 之后碰撞只让那一次调用失败、下一次从头再来。出现多个进程共用同一个库文件的真实部署时重议。
- **不给 `open_hardened_async` 里「关闭连接再重新抛出」的失败路径加日志**：关闭本身出错被吞掉、不遮住原因，没有观察到因此漏掉的事故；取消风暴里记 WARNING 会刷屏（推断，没有实测）。要加时先定级别。

## 已知局限
- 打开路径只在 macOS、本地磁盘、SQLite 3.50.4、aiosqlite 0.22.1、Python 3.13 上验证过：Windows、网络盘、只读目录、因不支持 WAL 而回退到 DELETE 的文件系统只读了代码、没有跑；回退到 DELETE 时 `journal_mode` 的健康值不是 `wal`，测试里的比较基线要按环境取。
- 先读列清单、再逐列 `ALTER TABLE … ADD COLUMN` 且不容错的写法仍有五处，两个打开方同时第一次打开同一个旧库时，慢的那个会因 `duplicate column name` 失败：图谱库的时间列步骤（`toolkits/memory/graph/sqlite_temporal.py`；两个或四个存储同时打开同一个没有时间列的旧库，60 次试验里 53 次有存储第一次调用失败，该存储的下一次调用成功、文件最终完整，单个存储 0/60；2026-11-30 实测）与 `agent/dynamic_workflow/store.py`、`agent/skills/evolution/db/_store_schema.py`、`toolkits/wiki/pipeline/resilience/circuit.py`、`toolkits/wiki/pipeline/queue.py`（后四处只读代码判断同形，没有复现）。暴露面只有加列之前建出、此后一直没被打开过的旧库，所以没有改成 `add_missing_columns` 那样的容错写法；出现真实的首次调用失败，或在这些位置新增加列步骤时再收。
