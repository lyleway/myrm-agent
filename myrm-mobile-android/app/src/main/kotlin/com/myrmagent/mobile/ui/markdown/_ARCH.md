# ui/markdown 模块架构

[INPUT]
- 助手消息与流式文本片段

[OUTPUT]
- `MarkdownParser`：基于 `org.commonmark` + `gfm-tables` 的流式安全块解析与 HTML 片段检测
- `MarkdownContent`：原生 Compose 编辑式渲染组件（含代码块一键复制与横向滚动表格）

[POS]
Android 端原生流式 Markdown 渲染层；不依赖 WebView 处理普通长文本。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `MarkdownParser.kt` | 流式未闭合围栏闭合补齐、AST 到语义块转换、HTML 片段检测与纯文本提取 |
| `MarkdownContent.kt` | 标题、段落、行内码、引用竖线、列表、GFM 表格与带语言头复制按钮的代码块渲染 |
