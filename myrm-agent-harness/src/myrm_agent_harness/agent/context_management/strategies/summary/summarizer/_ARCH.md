# context_management/strategies/summary/summarizer/

## 架构概述

结构化摘要策略：调用、守卫、生成、预算与审计分层；`__init__.py` 是唯一门面，保持原 `summarizer` 导入面。上级：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 导出公开与调用方依赖的摘要函数 | ✅ |
| `invocation.py` | 逻辑 | 结构化模型构造、调用、流式进度与消息前缀（缓存前缀消息去掉签名推理块：摘要提示词不是该会话的提示词，块在这里回放会被提供商拒绝）。进度：模型流出的每个块（推理块没有正文也算）都重置看门狗的无进展时钟；阻塞式的结构化调用本身只在结束时返回，靠回调逐块汇报，回调并入外层运行的回调而不是替换它们，否则无进展上限就成了整次调用的硬上限，慢但一直在输出的推理模型会被误判为卡死；没有流式输出的调用没有块可报，只在调用前后各报一次，单次调用超过调用方的无进展上限仍按无进展处理 | ✅ |
| `guard.py` | 逻辑 | 是否需要摘要、辅助模型上下文裁剪（支持 `max_context_override` 叠加运行期 clamp） | ✅ |
| `summary.py` | 逻辑 | `summarize_messages_chunk` 纯分片归约、`finalize_summarized_messages` 全量历史收尾与 `generate_structured_summary` 主流程 | ✅ |
| `budget.py` | 逻辑 | 预算提示与摘要长度裁剪 | ✅ |
| `audit.py` | 逻辑 | 全量/增量审计、合并质量、指标 | ✅ |

## 依赖关系

- `audit.py` → `budget.py`
- `audit.py` → `guard.py`
- `audit.py` → `invocation.py`
- `summary.py` → `audit.py`
- `summary.py` → `budget.py`
