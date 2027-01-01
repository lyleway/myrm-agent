# progress-steps/renderers/

进度步骤叶子内容渲染：终端、代码、文件路径、来源、查询项等。

| 文件                                                                       | 职责                                                                                                                                                                       |
| -------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `LiveTerminal.tsx`                                                         | 流式终端输出；evicted badge（行数/大小）+ View Full Output                                                                                                                 |
| `CodeRenderer.tsx` / `EnhancedSyntaxHighlighter.tsx`                       | 代码高亮；语法与语言判定来自 `lib/syntax/prism`（shell 命令步骤的 `bash` 因此真正上色），一行超过 10,000 字符或超过 50,000 字符总量时保持纯文本；由 `StepOutput` / `TextItemsRenderer` 按需动态加载，Prism 不进入聊天首屏闭包 |
| `FilePathRenderer.tsx` / `URLItemsRenderer.tsx`                            | 路径与链接；链接卡片只把 http(s) 地址画成「域名 + 路径」并给出让智能体浏览的入口，其他文本（没有协议的域名、`javascript:`、`file:` 等）原样显示、没有浏览入口也不会被打开；FilePathRenderer 的 DiffViewer 按需动态加载 |
| `SourcesRenderer.tsx` / `QueryItemsRenderer.tsx` / `TextItemsRenderer.tsx` | 检索与文本块                                                                                                                                                               |
| `SkillSelectRenderer.tsx`                                                  | 技能选择步骤                                                                                                                                                               |
| `EvictedOutputDrawer.tsx`                                                  | UECD 超长输出抽屉：分页 `GET /files/evicted?offset&limit=500`；404 → expired UX；`storageTruncated` prop 或 API `storage_truncated` → 顶栏 amber 警告；**当前页**搜索/复制 |
| `EvictedDrawerSuspenseFallback.tsx`                                        | EvictedOutputDrawer lazy 加载 Suspense 占位（LiveTerminal / BackgroundTasksPanel 共用）                                                                                    |
| `sizeFormatUtils.ts`                                                       | 共享字节大小格式化（`formatStoredSize`，LiveTerminal/EvictedOutputDrawer 共用）                                                                                            |
