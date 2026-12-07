# memory/_internal/search_service/

## 架构概述

记忆检索编排：收集、排序、编排与纯函数助手分层，`__init__.py` 是唯一门面。上级：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 导出 `MemorySearchService` | ✅ |
| `base.py` | 基础 | 实例状态、`FTS5SearcherFunc` 与跨阶段方法声明 | ✅ |
| `helpers.py` | 辅助 | 时间窗 metadata、告警码、后台任务失败日志与耗时格式化 | ✅ |
| `collection.py` | 核心 | 按类型扇出检索、并发收集、失败降级与结果过滤；精确标识符流只在调用方命名空间内检索，索引命中仅用于定位，随后由向量库里的存量记忆整体替换（已不存在的索引行丢弃） | ✅ |
| `ranking.py` | 核心 | RRF 排序与 raw exchange 裁剪 | ✅ |
| `orchestrator.py` | 核心 | 对外 `search()`、deadline 预算、图增强与 trace；trace 顶层的 `degraded` 与 `warning_codes` 记录三处降级：查询嵌入超时或出错（改用本地通道）、候选收集里某个存储流超时或出错（保留已完成的流）、图增强超时或出错（跳过图结果）；降级不向调用方抛错，取消除外 | ✅ |

## 依赖关系

- `collection.py` → `base.py`
- `collection.py` → `helpers.py`
- `orchestrator.py` → `base.py`
- `orchestrator.py` → `collection.py`
- `orchestrator.py` → `helpers.py`
- `orchestrator.py` → `ranking.py`
- `ranking.py` → `base.py`

## 已知限度

- 召回条数默认 10 的答案级依据只来自一个语料（LoCoMo）和一个读者模型：相对默认 5 条，同一读者模型上的答案级分数 +4.7 至 +7.7 点（产品分数渲染口径 +4.7，按对话分簇后的区间含 0）；无答案类提问（n=100）的编造由 15 升到 19，差异不显著（精确 McNemar p=0.289）。换读者模型、换语料与真实流量上的净收益没有测（2026-12-06 实测）。
- 评测库里的图基本为空，图增强对答案的影响没有测，见 [../../graph/_ARCH.md](../../graph/_ARCH.md) 的 Known limits。
