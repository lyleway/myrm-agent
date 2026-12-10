# services/commerce — 高风险外发动作执行凭证

## 架构概述

高风险外发动作（金融、交易类）的执行凭证与熔断判定服务层。凭证把一次外发绑定到外发台账（`database/models/outbound_action_ledger.py`）的一行上；熔断只在已记录的结局上判异常——数据先行，执法在后。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包入口 | — |
| `execution_receipts.py` | 核心 | `ExecutionReceipt`（绑定一条台账行的可验证执行凭证：动作摘要哈希、工具名、参数指纹、时间戳、外部确认状态码、净盈亏与滑点）、`build_receipt`（复用框架层 `compute_action_digest` 组装凭证，不新造密码学原语；成败以目标系统的外部确认状态码为准，不取智能体自己的断言）、`check_circuit_breaker`（熔断三态 `ACTIVE` / `PAUSED_CIRCUIT_BROKEN` / `RECOVERED`：任一滑点读数超阈值或净盈亏回撤超硬顶即熔断；阈值是保守初值，执法前须以真实数据校准） | ✅ |

## 模块依赖

- `myrm_agent_harness.core.security.spend_governance` -> `compute_action_digest`（既有金融审批摘要函数，凭证复用它）
- `app.database.models.outbound_action_ledger` -> `OutboundActionLedgerModel`（凭证绑定的台账行）
