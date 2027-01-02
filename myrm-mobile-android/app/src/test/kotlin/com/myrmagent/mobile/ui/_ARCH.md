# test/ui 模块架构

[INPUT]
- `ui/` 纯逻辑函数：`HtmlPreviewDocument`、`MarkdownParser`、`Strings`、`MyrmTheme`、`ComposerSubmissionGuard`、`ApprovalGate`

[OUTPUT]
- JVM 单元测试验证 CSP 净化、GFM/流式 Markdown、双语键 1:1 完整、亮暗品牌色板与就地审批/发送防重门控

[POS]
Android UI 纯逻辑单元测试目录。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `HtmlPreviewDocumentTest.kt` | HTML 转义、CSP 头与危险标签/事件净化测试 |
| `MarkdownParserTest.kt` | GFM 表格、未闭合流式代码块、中文标点行内码与 HTML 片段检测测试 |
| `StringsAndThemeTest.kt` | 中英双语键 1:1 完整性、外观/语言覆盖解析与亮暗品牌色板校验 |
| `ChatUiStateAndGateTest.kt` | 未配对欢迎态门控、`submitComposer` 互斥防双发、显式发送失败草稿恢复守卫与前台 `ApprovalGate` 测试 |
