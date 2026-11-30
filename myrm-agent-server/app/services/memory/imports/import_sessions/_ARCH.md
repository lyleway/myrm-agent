# memory/imports/import_sessions/

## 架构概述

记忆导入审查会话：查询、dry-run/confirm、回滚与就绪诊断分层，`__init__.py` 是唯一门面。上级：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 导出服务、异常、就绪事实与 dry-run 常量 | ✅ |
| `base.py` | 基础 | 异常、`ImportReadinessRecheckFacts`、常量、纯函数与共享状态 | ✅ |
| `queries.py` | 核心 | 批次/会话查询、过期清理与指标 | ✅ |
| `dry_run.py` | 核心 | 创建 dry-run 会话与确认导入 | ✅ |
| `rollback.py` | 核心 | 回滚预览、执行与不完整回滚恢复 | ✅ |
| `readiness.py` | 核心 | 诊断、就绪复核与首轮结果保存 | ✅ |
| `service.py` | 核心 | 组合四个阶段并建立 db/ledger 状态 | ✅ |

## 已知局限

- 预览数与导入数可以不同：预览数的是解析出的条目，确认返回的是 `import_memories` 实际写入的条数；重复导入时重复的规则被去掉，缺触发条件或动作的规则被 `import_memories` 丢弃并记一条警告，所以会出现「预览 1、导入 0」（原生 JSON 经记忆页导入向导重复导入时在真实浏览器里看到：对话框仍写「可导入 1」，并带重复会被合并或跳过的提示）。PLUR、粘贴文本、粘贴模型、归档恢复四条通道的重复导入没有经界面走过；确认对话框共用同一个确认接口与同一个前端服务，去重参数在每条界面路径上都是打开的。
- 确认不是原子认领：`confirm_import` 先读待确认行、导入、最后才把状态改成已确认，同一会话被并发确认两次时两次都会导入（先读后写的重复规则检查也不挡同时到达的两次导入）。界面的确认按钮在请求期间禁用，挡得住双击，挡不住重试或非界面调用；这是所有记忆类型共有的行为。要关上需要给导入会话加状态机（先认领再导入），回归面大于收益，所以不做；出现真实的并发重复导入时重开。

## 依赖关系

- `dry_run.py` → `base.py`
- `queries.py` → `base.py`
- `readiness.py` → `base.py`
- `rollback.py` → `base.py`
- `service.py` → `base.py`
- `service.py` → `dry_run.py`
- `service.py` → `queries.py`
- `service.py` → `readiness.py`
- `service.py` → `rollback.py`
