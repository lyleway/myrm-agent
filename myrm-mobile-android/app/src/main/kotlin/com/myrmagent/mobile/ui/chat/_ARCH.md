# ui/chat 模块架构

[INPUT]
- `MyrmViewModel` 对话流、工具进度、审批批次/外部审批与 `Lifecycle.State.RESUMED` 前台态

[OUTPUT]
- `ChatCanvas`：虚拟化 `LazyColumn` 主对话画布与 HTML 片段按需预览
- `ComposerBar`、`InlineApprovalSheet`、`ToolProgressPill`

[POS]
Android 端对话即主屏与就地审批层；保留 `ApprovalGate` 与只读 `WebView` 沙箱，支持键盘 `imePadding()` 与智能吸底。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `ChatCanvas.kt` | 极简顶栏（预留 `WORKBENCH R4` 执行者徽标）、虚拟化消息流、空画布胶囊选人/项目、智能吸底与实时画面/HTML 预览弹层 |
| `ComposerBar.kt` | 圆角输入栏、青绿发送/停止切换与防连点禁用态 |
| `InlineApprovalSheet.kt` | 就地滑出审批卡容器（前台 `RESUMED` + `ApprovalGate` 防重、外部审批与 `WORKBENCH R12` 收据态） |
| `ApprovalBatchCard.kt` | 工具审批批次逐项编辑、语义风险胶囊与决定选择组件 |
| `ChatMessageList.kt` | 空画布智能体/项目胶囊、用户气泡与无框 Markdown 助手流（仅 HTML 片段触发预览） |
| `ToolProgressPill.kt` | 可折叠执行步骤胶囊（默认收起，展开显示最近 5 条） |
