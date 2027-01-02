# approval 包架构

[INPUT]
- 核心解析出的 `ToolApprovalBatchDto` / `ToolApprovalItemDto`
- 编辑视图字段文本与用户选择的 Approve / Edit & approve / Reject
- 前台 Lifecycle 与在途提交集合

[OUTPUT]
- `ApprovalArgTexts`：与核心 `stringifyEntryValue` 同口径的初始字段文本与 edits JSON
- `ApprovalPlanner`：调用真实核心 `buildApprovalEditPayload` 校验编辑并生成有序 `resume_value` JSON（1:1 全批次 decisions）
- `ApprovalPlanner.riskBadges`：`HELD FOR PERSON` / `SPEND` / `IRREVERSIBLE` / `SOCIALLY IRREVERSIBLE` / `DUAL INSURANCE` 等醒目徽标
- `ApprovalGate`：审批按钮的 `RESUMED` + 无在途提交统一门控

[POS]
移动批量审批域。完整保留批次全部条目，不截断；编辑字段类型不合法时经真实核心返回 `invalidFields` 阻塞提交；审批消费/编辑标记与 `shared/config/approval_edit_vectors.json` 对齐（JVM 单测全量 21 条）。写操作只走用户显式批次提交，不自动重放；外部 Agent 审批使用独立双态通道。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `ApprovalArgTexts.kt` | JSON 参数转字段初始文本、edits JSON 编码、变更字段筛选、美化显示 |
| `ApprovalPlanner.kt` | 草稿状态、`planDecision`、`validateBatch`、`buildResumeValueJson`、风控徽标、格式化显示 |
| `ApprovalGate.kt` | 前台活跃且该条目无在途提交时允许审批操作的统一判定 |
