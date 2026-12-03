# services/checkpoint/

## 架构概述

工作区快照拦截器：每个智能体回合建一个恢复点，通过 harness 层 FileSnapshotProtocol 工厂存储。回合开始时由流水线在后台启动，没有经过它的回合在第一个动作之前补建；命令文字看不出会不会改文件，所以不再按命令判断。负责 per-turn 去重（有界 LRU 缓存）、SSE 事件发射（纯数据 payload，UI 本地化文案）、多智能体元数据绑定。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `snapshot_service.py` | `SnapshotInterceptor` — 业务编排层，委托 harness 工厂进行实际存储；每个（工作区，回合）一个恢复点：`begin_turn` 在回合开始时于后台建（与模型的第一个请求并行，任务由集合持有直到完成），没有经过它的回合由 `before_action`（shell 命令、Python 运行、文件写入、文件删除都会上报，不按命令文字判断）在第一个动作之前补建，动作最多等 3 秒，超时后快照仍在后台完成；两条路径共用同一把工作区锁与同一个回合标记，所以一个回合只建一次。`get_snapshot_interceptor()` 提供进程级单例，保证回合标记跨 agent 创建存活；标记缓存上限 `_MAX_CACHED_TURNS=512` 防长进程内存增长。收到的 `payload` 是 harness 的 `ActionPayload`，快照前的隐私阶梯按它的目标路径（`path`，缺省为工作区根）与工作区范围评估，不看写入内容：违规的目标（越界、危险系统路径、设备等）只写 WARNING、不拍还原点，不拦动作（harness 的钩子把拦截器抛出的异常只记成警告，动作照常进行；文件写入的写保护在钩子之前），`begin_turn` 同样只跳过。`snapshot_created` 事件在快照存好之后发出，且只在 `take_snapshot` 返回新 id 时发（工作区自上一个恢复点以来没变，存储返回同一个 id，不算新消息；每个工作区最近的 id 记在上限 `_MAX_CACHED_WORKSPACES=512` 的 LRU 里）。存储拒绝该工作区（`ValueError`：不存在、根目录或家目录、文件过多）时回合照样记为已处理，同一回合不再重试。动作上报的外部影响每次都记到会话的 task airbag，因为只建一次快照的回合仍可能多次触达工作区之外；同时记到恢复点的影响账本：恢复点在回合开始时存下、之后才有动作上报影响，所以影响按恢复点 id 记进账本（`_turn_snapshot_ids` 给出本回合的 id），动作等满 3 秒而恢复点尚未落盘时先在 `_pending_effects` 里按（工作区，回合）暂存，落盘时写入，存储拒绝该工作区时丢弃 | ✅ |
| `snapshot_effects.py` | `SnapshotEffectLedger` — 每个恢复点的外部影响账本：内存中按恢复点 id 保存、新影响并入时按首次出现的顺序去重，持久化到数据目录下的 `checkpoint/snapshot_effects.json`（只在有新影响时写，写锁内取当前全量原子落盘，写失败只记警告），读取时丢弃格式不符的条目，容量 `_MAX_ENTRIES=1000`，超出丢最久未写入的恢复点；`get_snapshot_effect_ledger()` 提供进程级单例。快照列表的外部影响标记与还原通知都读它，影响不再写进快照元数据 | ✅ |
| `task_airbag_service.py` | `TaskAirbagService` — 业务编排与 WAL 磁盘持久化，集成 Harness TaskAirbagManager，支持进程崩溃水合恢复与外部副作用审计；`arm_airbag` 按 task+workspace 幂等（已 ARMED 的基线复用，回滚/确认后才重新武装），循环重启与等待恢复不会挪动回滚起点；磁盘 manifest 只有 `task_id` 与 `workspace_path`（解析符号链接后）都与请求一致才会被水合，文件夹里带来的清单无法把回滚指向别处 | ✅ |
