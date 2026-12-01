# memory/ 模块架构

## 架构概述

`@/services/memory` 分片实现：记忆 CRUD 核心、Memory Guardian、归档、Personal Brain Command Center、偏好、Shared Context、健康探测。`memory.ts`（根）为 facade re-export。

## 文件清单

| 文件                      | 职责                                                                                                                                                                                                                                                                                             |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `core.ts`                 | Memory API DTO 与 CRUD/export/rating/status/taste/trash/working-state helper                                                                                                                                                                                                                     |
| `guardian.ts`             | Memory Guardian 客户端：健康评分/守护状态/策略 DTO、手动触发维护、晨报与总览（总览请求静默并携带时区偏移）                                                                                                                                                                                       |
| `pendingTargetChanged.ts` | 判定批准失败是否因建议所针对的记忆在入队后已变化（HTTP 409），供 UI 展示本地化「已过期」提示                                                                                                                                                                                                     |
| `archive.ts`              | Typed Memory Archive export/restore 与 server-bound memory import 请求（dry-run/confirm + post-import readiness）；`MEMORY_IMPORT_SOURCE_IDS` 为导入源词汇表（对齐服务端 `app/schemas/memory/import_sources.py`）；`dryRunImportMemories` 支持 `useModelExtraction` 让粘贴通道用模型整理自由文本 |
| `migratedConfigReload.ts` | 迁移导入与回滚在后端写了配置行（providers / mcpServers / personalSettings）后，经 `ConfigSyncManager.reloadKeys` 换上后端当前值，设置页显示的是后端现有的值、下一次保存带的是后端当前版本；失败只告警（导入本身已成功）。调用方：迁移向导、命令中心导入回滚 |
| `commandCenter.ts`        | Personal Brain Command Center：GUI 治理动作、可执行诊断、迁移完整性状态、导入清理指标                                                                                                                                                                                                            |
| `consolidationUndo.ts`    | 记忆自动整理撤销客户端：读取可撤销的最近一次整理（`GET /memory/command-center/consolidation/undo`），按用户所见的 `cycle_id` 撤销（`POST` 同路径；该次已被撤销或被更新的整理取代时服务端返回 409）                                                                                               |
| `externalTranscripts.ts`  | 外部 Agent 转录增量同步 API：状态查询与增量同步触发（本地/上传）                                                                                                                                                                                                                                 |
| `preferences.ts`          | Memory preference facet：生命周期 DTO 与列表 API；偏好雷达客户端——`getPreferenceRadarState` 静默读取，`tunePreferenceRadar` 微调/锁定/重置（`reset_to_neutral`），请求与响应都是与服务端 `app/schemas/memory/radar.py` 一致的扁平字段（服务端拒绝未知字段；线上格式由 `src/services/__tests__/preferenceRadar.test.ts` 钉住） |
| `sharedContexts.ts`       | Shared Context：状态/提案 DTO、目标绑定、CRUD                                                                                                                                                                                                                                                    |
| `health.ts`               | Shared Context 记忆依赖健康探测                                                                                                                                                                                                                                                                  |
| `cognitiveClock.ts`       | 嵌套多频认知时钟客户端：时钟调度状态查询、用户活跃通知上报与 T1 会话防抖手动提炼触发                                                                                                                                                                                                             |
| `reindex.ts`              | 更换嵌入模型后的孤儿记忆迁移客户端：估算（`GET /memory/reindex/estimate`）、202 启动（`POST /memory/reindex`，同一嵌入模型已有进行中则加入同一轮，另一模型的进行中为 409）与进度/结果轮询（`GET /memory/reindex/status`）；全部 `silent`，错误由 `useRetrievalStore` 归一成界面状态              |

## 依赖

- `@/lib/api`
- `memory/core.ts`（commandCenter 复用 `MemoryType`；archive 复用 `MemoryImportSource`）
- 父模块 [services/_ARCH.md](../_ARCH.md)
