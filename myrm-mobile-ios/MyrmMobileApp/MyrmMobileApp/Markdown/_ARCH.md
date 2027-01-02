# Markdown 模块架构

[POS]
iOS 端原生流式 Markdown 渲染视图层；底层解析复用 `MyrmMobileKit/Chat/MarkdownParser.swift`。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `MarkdownView.swift` | SwiftUI 原生 `AttributedString` 行内样式、引用竖线、列表、横向滚动表格与一键复制代码块卡片 |
