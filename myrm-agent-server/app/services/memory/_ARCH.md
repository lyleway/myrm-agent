# services/memory 模块架构

## 架构概述

记忆服务层。按领域拆分为 11 个子目录：`backup/`（记忆数据备份与恢复、WebDAV/S3 远程备份策略与调度）、`archive/`（单用户 Memory Archive 导出与审查预检、安全合并恢复与回滚账本）、`behavioral/`（零模型成本确定性行为特征测量与 Profile 沉淀）、`command_center/`（个人大脑指挥中心聚合与洞察）、`diagnostics/`（独立 Memory Diagnostics 探针、质量治理、黄金召回基准与修复计划）、`evidence/`（证据回放、溯源审计与脱敏）、`extract_retry/`（记忆提取失败持久化重试队列与后台 worker、chat extraction LLM 解析）、`imports/`（导入 adapter 目录、导入审查会话、事务账本与崩溃安全回滚、已下线集成记忆同步的存量数据清除）、`ledger/`（单用户记忆操作账本与 Guardian 调度/摘要聚合）、`operations/`（记忆 CRUD 业务处理器与 crud 子模块聚合、实体→DTO 呈现转换）、`shared_context/`（Shared Context 产品层治理、健康、历史证据与物化）。根目录仅保留 MemoryManager 依赖工厂门面。

## 子目录清单

| 目录 | 职责 |
|------|------|
| `behavioral/` | 零模型成本确定性行为特征测量服务（滑动窗口事件收集、双轨作息直方图与协作者聚合、Profile 记忆沉淀）。见 `behavioral/_ARCH.md` |
| `backup/` | 完整可移植记忆快照（捕获/回放均核对数量，不完整即失败）、沙箱持久卷备份库与本地备份/恢复服务（覆盖式恢复先留底）；WebDAV/S3 远程备份 upload/download/list/delete 抽象（列表读不到即报错，不当作空）、按实例标记命名与轮转的备份文件、按用户所选间隔执行的云端定时备份（`remote_sync/`）与远程合并恢复。见 `backup/_ARCH.md` |
| `archive/` | 单用户 Memory Archive 服务（聚合普通记忆/Shared Context/会话/回放/审计账本，内容脱敏与结构校验）；恢复服务（dry-run、hash 强校验、安全预检、journaled safe-merge、回滚账本、profile 并发保护）。见 `archive/_ARCH.md` |
| `command_center/` | 个人大脑指挥中心聚合服务（单用户/单沙箱可观测快照、trace run 聚合、`vector_persistence` 揭示）与洞察服务（影响证据、瀑布流、eval checks、迁移来源聚合等）。见 `command_center/_ARCH.md` |
| `diagnostics/` | Memory Diagnostics 服务与静态检查构建器、probe 结果归一化、质量治理、黄金召回基准、修复计划/执行器、SLO 汇总。见 `diagnostics/_ARCH.md` |
| `evidence/` | 证据回放与溯源服务（对话上下文切片检索、敏感凭据脱敏）。见 `evidence/_ARCH.md` |
| `extract_retry/` | 记忆提取持久化重试队列（幂等入队、退避重试、重启恢复、终态账本）与后台 worker；对指定 chat 重新调度 `auto_extract_memories`（含隐私保护上下文重建）；chat→agent extraction LLM 解析（`resolve_chat_extraction_llm.py`）。见 `extract_retry/_ARCH.md` |
| `imports/` | 导入 adapter 目录与解析器、dry-run dispatcher、导入审查会话编排、item-level 事务账本与崩溃安全回滚 journal、已下线集成记忆同步的存量数据清除（`retired_integration_memory_purge.py`）。见 `imports/_ARCH.md` |
| `ledger/` | 单用户记忆操作账本（`record_event` 事件发布在持久化成功之后，杜绝 ghost event）、Guardian 调度策略（`guardian_policy.py`）与晨间摘要聚合。见 `ledger/_ARCH.md` |
| `operations/` | 记忆 CRUD 业务处理器（列表/创建/更新/回收站/归档导入/偏好），`crud_handlers.py` 作为门面聚合 `crud/` 子模块；实体→`MemoryItem` DTO 呈现（`presentation.py`）。见 `operations/_ARCH.md` |
| `shared_context/` | Shared Context 共享上下文服务（CRUD、绑定解析、写入提案生命周期与治理 policy）、记忆健康、历史证据、写入物化。见 `shared_context/_ARCH.md` |

## 根目录文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `manager_deps.py` | 门面 | MemoryManager FastAPI 依赖工厂（`get_memory_manager` / `get_crud_memory_manager` / `get_optional_memory_manager`），供 api 与 service handler 注入；embedding 未配置时返回关键词模式管理器，仅管理器创建本身失败才映射 503 | ✅ |
| `preference_radar_service.py` | 核心 | 会话级动态用户偏好雷达服务。内存状态自适应拟合、并发锁控制、锁定态阻尼、冷启动原子持久化落盘与检索有效信号权重推导 | ✅ |
| `reindex_run.py` | 核心 | 更换嵌入模型后的孤儿记忆迁移后台运行：进程内单飞（进行中再次触发直接加入同一轮，检查与占位之间没有 `await`，不需要锁；一轮写进启动时那个嵌入模型的集合，只有同一模型的请求可以加入，另一模型的请求抛 `ReindexBusyError`），实时 done/total 与最终 `ReindexResult`（migrated/skipped/failed）；失败标 FAILED 并 `logger.exception`，不吞错；状态只存进程内存（迁移幂等，重启后重跑即可）。由 `api/memory/operations/reindex.py` 触发与查询 | ✅ |
| `ephemeral_delta_volume.py` | 核心 | 将 harness shared store 绑定到 Volume `memory.db`（CC/API/agent 共用） | ✅ |
| `ephemeral_delta_hydration.py` | 核心 | Agent turn 前 rehydrate 会话 tail deltas | ✅ |
| `ephemeral_delta_service.py` | 核心 | 临时增量 API 的业务服务：经进程内共享 store 记录/列出/快照会话增量（API 的 `revoke` 对应 harness 的墓碑 RETRACT），预览增量追加到最后一条用户消息后的效果（系统提示词不变），只报告布局指标（不伪造 provider 缓存命中率） | ✅ |
| `private_notebook_service.py` | 核心 | 模型私有笔记本 API 的业务服务：包装一个以 `/tmp/myrm_sandbox_workspace` 为根（可传入其他工作目录）的 `ModelPrivateNotebookManager`，提供笔记增删改查与搜索、历史上下文列表与检索、切换到新上下文，并转换为 DTO；只有 Memory Labs 面板调用，仅在 `MYRM_MEMORY_LABS=1` 时经路由暴露 | ✅ |
| `profile_notes_service.py` | 核心 | 用户画像与工作笔记双层记忆治理服务：容量预算、临时噪声过滤与沙箱隔离的状态持久化；只有 Memory Labs 面板调用，仅在 `MYRM_MEMORY_LABS=1` 时经路由暴露 | ✅ |
| `two_layer_dialectic_service.py` | 核心 | 两层上下文注入与多轮辩证调和 API 的业务服务：把请求交给 harness 的注入器与多轮调和器，进程内共用一个注入器（按会话缓存基础上下文与节奏状态），结果转成 DTO；只有 Memory Labs 面板调用，仅在 `MYRM_MEMORY_LABS=1` 时经路由暴露 | ✅ |
