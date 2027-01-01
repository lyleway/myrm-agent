# approval 模块架构

[INPUT]
- `shown_json`：审批卡展示的入参 JSON 对象（键顺序即调用顺序）
- `edits_json`：用户改过的字段文本 JSON 对象（值为字符串）

[OUTPUT]
- `ApprovalEditOutcome`：`payload_json`（需要回传的整份 `edited_args`，无改动或存在无效字段时为 `None`）与 `invalid_fields`

[POS]
移动审批卡「编辑后批准」的客户端半边。把未改字段按原值与类型保留、只把改过的文本按原字段 JSON 类型还原：字符串永远是字符串，数字/布尔/对象/数组必须写成同类型 JSON，null 能解析成 JSON 就取 JSON 否则当文本；空改动不发编辑。合法性由 `shared/config/approval_edit_vectors.json` 全部 21 条守卫；桌面 harness 的还原半边负责把卡片遮蔽的凭据换回真实入参。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `mod.rs` | 聚合导出 `build_approval_edit_payload` 与 `ApprovalEditOutcome` | — |
| `edit.rs` | 字段初始文本生成（字符串原样、null 为空、其余 2 空格缩进 JSON）、类型还原、整份 payload 决策与 UniFFI 导出 | ✅ |

## 约束

- 只遍历原调用已有的键，不添加编辑视图额外键；保持原键顺序（`serde_json` 开启 `preserve_order`）。
- 原生 JSON 解析保留超过 2^53 的整数而不主动丢失精度；与共享向量比较按契约的 double 语义进行，桌面还原对精确整数与四舍五入整数均按 double 等值处理。
