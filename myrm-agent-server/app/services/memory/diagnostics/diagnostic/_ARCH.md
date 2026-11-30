# services/memory/diagnostics/diagnostic 子目录

## 架构概述

`diagnostic/` 是 Memory Doctor 诊断模块的**纯逻辑聚合子目录**：probe 构建、结果归一化、修复计划、质量治理与 SLO 汇总等无业务内容的检查逻辑都收在这里，由上层 `diagnostics.py`（`diagnostics/__init__.py`）统一编排为可执行的诊断探针序列。

## 文件清单

| 文件 | 类型 | 职责 | 状态 |
| --- | --- | --- | --- |
| `__init__.py` | 门面 | `diagnostic/` 子包入口，re-export 对外模块 | ✅ |
| `diagnostic_live_probes.py` | 辅助 | 运行期探针：`run_embedding_live_probe` 发起真实 embedding 请求，把「从未配置 embedding」（`EMBEDDING_NOT_CONFIGURED_REASON`）判为 `missing`（关键词召回为默认模式，语义召回是可选能力），把「已配置但不可用」（占位/缺失密钥、探测失败）保持为 `critical`；`run_retrieval_pipeline_probe` 不要求稠密向量（关键词模式同样执行），消费 `last_retrieval_trace.degraded`，降级时置 warning 并注明原因；`run_sparse_cjk_recall_probe` 对带稠密向量的运行时发起一次 CJK 关键词 + RRF 融合查询，只确认搜索调用不报错，不写入记忆、也不核对命中了哪些记忆，无稠密向量（关键词模式）时判 `missing`。检索类探针都以 `track_access=False` 发起，探针命中的记忆不会被记为「最近使用」 | ✅ |
| `diagnostic_migration_integrity.py` | 辅助 | 迁移完整性检查：对比已应用迁移校验和与当前迁移清单，识别 drifted / pending / unknown，既供静态快照（`inspect_migration_integrity`）也供可执行探针（`run_migration_integrity_probe`）使用；校验和的读法与迁移引擎共用 `ledger_checksum_matches`：基线行不比对，按「已在位」跳过的语句带 `idempotent:` 前缀记着自己的校验和，照常比对 | ✅ |
| `diagnostic_probe_results.py` | 辅助 | probe 结果归一化：探针状态类型 `DiagnosticStatus`（各诊断模块共用）、两个 embedding 探针共用的关键词模式文案、rollup、action 状态映射、impact/next action/auto-fix/retry 字段、repair plan 传递、静态检查到可执行探针转换 | ✅ |
| `diagnostic_quality_governance.py` | 辅助 | 质量治理探针：读取框架层 health score，返回新鲜度/覆盖率/保留健康/一致性证据（不含内容） | ✅ |
| `diagnostic_recall_benchmark.py` | 辅助 | 黄金召回基准：20 个合成 case（10 类别，中英双语，含长文档 Head/Tail 深层穿透与分块折叠去重验证；每条检索 `track_access=False`，命中的记忆不计入「最近使用」），返回 recall@5/ndcg@5/mrr/precision@5/duplicate_rate/distinct_sources 与 latency；无稠密向量（关键词模式）时判 `missing` | ✅ |
| `diagnostic_repair_executor.py` | 核心 | 修复执行器：白名单执行 `run_diagnostics`/`run_health_refresh`/`restore_disciplined_defaults`，配置类修复返回 blocked/manual。`restore_disciplined_defaults` 分层捕获：list 与逐条 archive 各自计失败并 `logger.warning(exc_info=True)`，失败数追加进用户可见消息（不静默谎报成功），单条失败不中断整轮清扫 | ✅ |
| `diagnostic_repair_plans.py` | 辅助 | 修复计划目录：compact action id → 风险等级/dry-run/预期效果/可执行性（含 `restore_disciplined_defaults`） | ✅ |
| `diagnostic_slo.py` | 辅助 | 诊断 SLO 汇总：最近诊断审计事件窗口通过率、失败次数、平均耗时；汇总状态为 `ready` 或 `missing`（可选能力未开启，如纯关键词召回）的运行不计失败 | ✅ |
| `diagnostic_static_checks.py` | 辅助 | 静态检查构建器：relational store/memory path/vector index/knowledge graph/embedding provider（关键词召回模式判为 `missing`，不是故障）/event ledger/health snapshot/deployment boundary 以及 capacity_theater 容量剧场与记忆纪律快照检查 | ✅ |

## 依赖边界

- 不修改本地配置，不读取业务记忆内容（探针只产出证据与修复指引）。
- 仅供 `diagnostics.py` 编排调用，禁止业务层直接依赖本子目录内部实现。
