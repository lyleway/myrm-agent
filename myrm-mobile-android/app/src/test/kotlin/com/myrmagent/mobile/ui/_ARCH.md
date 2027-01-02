# ui 测试包架构

[INPUT]
- `ui/HtmlPreviewDocument` 纯 Kotlin HTML 预览文档与净化逻辑

[OUTPUT]
- `HtmlPreviewDocumentTest.kt`：纯文本转义与 CSP 头、净化脚本/iframe/事件属性/`javascript:` 链接

[POS]
UI 域纯 JVM 逻辑单测；不依赖 Android WebView 运行时。

父模块：[../_ARCH.md](../_ARCH.md)
