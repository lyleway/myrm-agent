# markdown-render-tools/

## 架构概述

Markdown 渲染扩展与工具块展示。

## 文件清单

| 文件                             | 地位 | 职责                                                                                                                           | I/O/P |
| -------------------------------- | ---- | ------------------------------------------------------------------------------------------------------------------------------ | ----- |
| `CodeBlock.tsx`                  | 核心 | fenced code block：语法高亮（语法来自 `lib/syntax/prism`，含 bash 与 diff；diff 块按行加增删底色，并去掉主题给删除行加的删除线、给新增行加的下划线）、复制按钮、语言标签                                                                                | ✅    |
| `InlineDiffViewer.tsx`           | 核心 | 行内 unified diff 预览（薄包装 `lib/diff/DiffViewer`）                                                                         | ✅    |
| `InlineHtmlWidget.tsx`           | 核心 | 沙箱化 inline HTML widget iframe 渲染（预览渲染器按需动态加载，DOMPurify/MediaPreview 不随聊天首屏）                                                                                          | ✅    |
| `LinkPopover.tsx`                | 辅助 | 链接 hover 预览卡片（HTTP/HTTPS 白名单防御/标题/摘要/favicon/siteName/authority badge/相对时间/Agent浏览入口）                 | ✅    |
| `MarkdownImage.tsx`              | 核心 | Markdown 图片：原生按钮包裹（键盘可达）、lazy load、Lightbox、尺寸约束                                                                                   | ✅    |
| `MermaidChart.tsx`               | 核心 | Pele 图表交互式渲染（lazy 按图类型加载、错误降级、pinch/wheel/button 缩放、拖拽平移、全屏、图例过滤）                                 | ✅    |
| `MermaidLegendPanel.tsx`         | 辅助 | Mermaid 图例/节点说明侧栏                                                                                                      | ✅    |
| `ThinkBox.tsx`                   | 核心 | 模型思考链折叠展示容器                                                                                                         | ✅    |
| `ThinkTagProcessor.tsx`          | 辅助 | `` 标签预处理与分段                                                                                                            | ✅    |
| `mermaid-theme.ts`               | 辅助 | Pele 明暗主题 CSS 变量映射（buildPeleThemeStyle）与 SVG DOM 深度净化（sanitizeMermaidSvg） | ✅    |
| `mermaidRenderQueue.ts`          | 辅助 | 通用图表串行渲染排队调度器与 10s 看门狗超时熔断自愈机制（适配 Pele adapter）                                    | ✅    |
| `ResponsiveTable.tsx`            | 核心 | Markdown 表格响应式渲染：宿主 DOM 所有权保留与滚动锁定、流式 Delta 追加防抖动、宽表格全景 Lightbox 展开、多列卡片视图、零原生 emoji | ✅    |
| `rehypeHeadingIds.ts`            | 辅助 | rehype 插件：为 heading 注入 anchor id                                                                                         | ✅    |
| `__tests__/LinkPopover.test.tsx` | 测试 | 链接 hover 预览卡片、相对时间格式化与 anchor/span 状态单测                                                                     | ✅    |
| `__tests__/MarkdownImage.test.tsx` | 测试 | 图片按钮化：点击打开 Lightbox、空 alt 回退本地化名称、预览弹窗按钮用本地化名称 | ✅    |
| `__tests__/ThinkBox.test.tsx` | 测试 | 折叠块标题走翻译、点击后展开内容 | ✅    |

## 依赖

- `@/lib/diff/DiffViewer`（共享 Diff 可视化组件，InlineDiffViewer 为薄包装层）
- `@/store/*`、`@/services/*`、`@/components/primitives/*`
- 父模块 [`features/_ARCH.md`](../_ARCH.md)
