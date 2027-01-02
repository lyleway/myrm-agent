# Chat 模块架构

[INPUT]
- 桌面聊天详情/历史消息/浏览器接管快照响应，SSE 工具与状态事件
- 聊天文本与富文本预览内容

[OUTPUT]
- `ChatModels.swift`：聊天详情、历史消息分页、浏览器接管快照 DTO
- `TurnProgress.swift`：工具/状态事件紧凑进度状态机
- `HTMLPreviewDocument.swift`：受限只读 WebView 预览文档与安全转义/清理

[POS]
移动端聊天面纯数据与展示辅助层。分页 DTO 对齐服务端 `CursorPage`；进度状态只保留紧凑摘要；HTML 预览文档内置 CSP 并剥离脚本与事件属性。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `ChatModels.swift` | `ChatDetailInfo`/`ChatMessagesPage`（`has_more`、`next_cursor`）/`ChatMessageLine` 角色映射；`TakeoverSnapshot` 解码 `screenshot_base64`、`mime_type`、`page_url`、`page_title`、视口尺寸并提供 `imageData` |
| `TurnProgress.swift` | `TurnProgressState` 消费 `tool_start`/`tool_end`/`tool_failure`/`status` 事件，维护活动工具与状态摘要，`message_end`/`cancelled` 复位；输出单行紧凑摘要 |
| `HTMLPreviewDocument.swift` | `fromPlainText` 转义纯文本；`make(title:bodyHTML:)` 清理 script/iframe/object/embed/form/meta/link/base 标签、`on*` 事件属性与 `javascript:` 链接，并注入 `default-src 'none'` CSP 与 viewport |
| `MarkdownParser.swift` | 纯 Foundation 流式安全 Markdown 块解析（标题/段落/引用/列表/GFM 表格/未闭合围栏代码块）、HTML 片段检测与展示态守卫 |

## 约束

- 预览文档不得包含可执行脚本或外部资源加载；渲染由 App 层 `WKWebsiteDataStore.nonPersistent()` + 禁用 JavaScript + 零消息桥的只读容器承载。
- 进度摘要长度受限且不包含工具参数原文。
