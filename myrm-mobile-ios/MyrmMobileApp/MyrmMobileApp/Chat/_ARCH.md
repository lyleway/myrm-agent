# Chat 模块架构

[POS]
iOS 端主对话画布与就地审批层；保留 `scenePhase == .active` 前台门控与零特权 `ReadOnlyWebPreview`（仅 HTML 片段触发）。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `ChatCanvasView.swift` | 极简顶栏（预留 `WORKBENCH R4` 执行者徽标）、消息滚动流与实时画面/HTML 预览弹层 |
| `ChatMessageListView.swift` | 空画布智能体/项目胶囊、用户气泡与无框 Markdown 助手流 |
| `ComposerBarView.swift` | 圆角输入栏、青绿发送/停止切换与防连点禁用态 |
| `InlineApprovalSheet.swift` | 输入框上方就地滑出审批卡（`scenePhase` 门控、风险语义标签、参数编辑与 `WORKBENCH R12` 收据态） |
| `ToolProgressPillView.swift` | 可折叠执行步骤胶囊 |
