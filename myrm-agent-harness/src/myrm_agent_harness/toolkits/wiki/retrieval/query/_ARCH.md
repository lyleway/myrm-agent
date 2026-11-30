# wiki/retrieval/query/

## 架构概述

Wiki 查询引擎：检索、加载、答案三个阶段与编排入口分层，`__init__.py` 是唯一门面。上级：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 导出 `WikiQueryEngine` | ✅ |
| `base.py` | 基础 | 实例状态与跨阶段方法声明 | ✅ |
| `retrieval.py` | 核心 | 概念搜索、检索种子、索引命中与 sidecar 目录：候选只来自 index.md、侧车索引、页面索引与图扩展，不枚举库、不为找候选读页，一次提问的代价随命中数增长、不随库的大小增长；页面已入索引才会被找到 | ✅ |
| `loading.py` | 核心 | 文章/目录 sidecar 加载、claim/asset 片段与截断；篇数上限、字符预算或读不出而没读入的检索页，连同已读页数作为 `WikiQueryCoverage` 返回，由 engine 放进 `QueryResult.coverage`，答案文本里不写，同时计入日志 | ✅ |
| `answering.py` | 核心 | 拒答判定、答案组装、置信度与检索追踪 | ✅ |
| `engine.py` | 核心 | 组合三阶段并暴露 `query()` | ✅ |

## 依赖关系

- `answering.py` → `base.py`
- `engine.py` → `answering.py`
- `engine.py` → `base.py`
- `engine.py` → `loading.py`
- `engine.py` → `retrieval.py`
- `loading.py` → `base.py`
- `retrieval.py` → `base.py`

## 已知边界

拒答位对非空检索几乎不触发：置信度从 0.45 起算（`answering.py::WikiAnsweringMixin._derive_query_confidence`），拒答线是 0.35（`config.py::WikiQueryConfig.min_answer_confidence`），只有断言质量折扣（证据过期或缺失、有争议、无依据）能把它压到线下，所以问库里没有的词，只要检索到沾边的页就会作答。

词法下限（对非空检索检查查询词是否被排名前几页覆盖，不过则拒答）没有做：原型在自然写法的有关问题上只保留 20/24（83%），低于自定的 90% 门槛；一个阈值服务不了所有写法（冗长、错字、长句写法上，要么把有关问题几乎全拒，要么区分不开，错字与库外词在覆盖度上无法区分）；它要解的危害，无关问题被模型当依据，没有量化：英文端到端对照里，无关问题只有 1/32 在答案里写出库里的值。读数取自 2026-11-18 至 19 的自写查询集与由原文档生成的库，用到前重测。

重开条件，须同时满足：① 补测端到端危害：中文与同领域近邻问题没有按危害判定（近邻问题 63/64 写出同领域页的值，计分过严），阈值由用户定；② 候选规则在 `tests/toolkits/wiki/retrieval_gate/` 的每个写法族、中英分别报，有关问题保留不低于 90%，无关问题接收不高于基线的一半，错字族单列报告、是否接受由用户裁决；③ 对有语义臂的引擎不生效，并有桩 embedding 加同义词的用例守卫；④ 共享词项函数收敛后，server 的选择器（`myrm-agent-server/app/services/wiki/knowledge_pack/query_terms.py`）行为对等。已知风险：误拒、九词以上的长句下限失效、中文虚词表敏感。不新增配置字段。

改检索排序、匹配方式或拒答口径，先过 `tests/toolkits/wiki/retrieval_gate/`；改闸门的规则写在该包的 `__init__.py`。
