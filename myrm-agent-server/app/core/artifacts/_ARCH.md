# core/artifacts/

## 架构概述

产物存储读写原语。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包入口与导出 | — |
| `listener.py` | 模块 | Deploy DB upsert + sandbox path resolve；`Artifact.id` 等于 SSE 的 `file_id`；同一个 `file_id` 再次 upsert 只追加版本，字节与最新版本相同则不追加、返回那个版本（并发时输掉插入的一方并入已有行）；upsert 带 `source_path` 时写入或更新该列，不带则保持原值；预检阶段补建 artifact 时把文件写进来源会话的 vault | ✅ |
| `processor.py` | 模块 | 业务层工件处理器（LocalArtifactProcessor）；reference-only persist，文件身份按（会话, 真实路径）稳定；resolved_path SSOT；upsert 时把文件路径换算成 `source_path` 一并登记；upsert 成功才 emit | ✅ |
| `source_path.py` | 模块 | `Artifact.source_path` 的编码：工作区内存相对 POSIX 路径、工作区外存绝对路径（`to_source_path`），同一个文件的任何写法得到同一个值；`from_source_path` 还原成路径（同一个拼接表达式读两种形态） | ✅ |

## 不变量与禁区

- **软删除没有写入方，下一个写入方必须先定语义**：生产代码里没有任何地方把 `Artifact.is_deleted` 置为真，查询一律带 `.is_(False)`。`upsert_processor_artifact` 的查找与冲突后的重查也带这个过滤，而文件 id 按（会话, 真实路径）稳定、同一个文件永远得到同一个 id，所以第一次引入软删除写入的改动，会让下一次登记同一个文件在插入时撞主键（`IntegrityError` 后重查为空，抛出）。该改动必须同时决定复活旧行还是新建、版本留不留，并带用例。
- **按文件名定位不精确**：`resolve_sandbox_file_path` 的最后一步是按文件名遍历工作区、取第一个命中，同名文件（`site-a/index.html` 与 `site-b/index.html`）一律解析到先遍历到的那个目录。要精确定位一个工件的文件，读 `Artifact.source_path`（`from_source_path`），不要把 `Artifact.name` 交给它；没有路径的旧行是例外，回退见 `services/hosting/_ARCH.md` 的 `artifact_files.py`。

## 测试

- `tests/core/artifacts/test_processor_oversized_shareable.py` — Local 超大可分享 reference-only persist、非 shareable skip、processor→deliverable 集成（含 sandboxes/{chat_id}/ 路径矩阵）
- `tests/core/artifacts/test_processor_short_file_id.py` — short_file_id 透传
