# settings/sections/knowledge/wiki/

## Overview

Settings Wiki 词条管理 UI：目录树 CRUD、拖拽排序、Markdown 预览；**四标签窄写编辑**（Compiled Truth / Timeline / Metadata / Advanced）；**分屏实时预览编辑器**（CodeMirror 源码 + MarkdownContent 渲染）；SaveToWiki 复用文件夹选择树。

## File Index

| File                                                 | Role | Description                                                                                                                                                                                                                                                           | I/O/P |
| ---------------------------------------------------- | ---- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----- |
| useWikiConceptsList.ts                               | Core | 词条树状态 + **apply 窄写** 保存编排；`if_match` 来自 `content_hash`；save/delete 后 `onVaultMutated` 刷新 Overview stats；词条选择只认最后一次发起的请求（快速连点、切换 Agent 范围时较早的响应与失败提示一律丢弃）；保存、声明操作返回时详情已换成别的词条（`shownConceptNameRef`）则不再改写选中词条与编辑区，删除按详情当前展示的词条判断是否清空                                                                                                                                             | ✅    |
| useWikiConceptClaimActions.ts                        | Core | 词条 Claim 状态更新与证据修复操作 Handler；经 `shownConceptNameRef` 判断刷新结果是否仍属于当前详情，迟到的刷新不覆盖新选择                                                                                                                                                                                                                             | ✅    |
| useConceptHeadingFocus.ts                            | Core | 详情面板的小节锚点聚焦 Hook：多帧渐进重试（两段式精确优先防劫持）、平滑滚动与高亮、瞬态消费复位与生命周期清理；同词条内跳转立即定位，跨词条先切换词条再定位                                                                                                                                                                                                                | ✅    |
| useWikiTreeActions.ts                                | Core | 词条树节点拖拽移动、新建文件夹、重命名与弹窗处理 Handler                                                                                                                                                                                                              | ✅    |
| VirtualWikiTree.tsx | UI | @tanstack/react-virtual 扁平虚拟树：展开/收起、方向键导航、空格/Enter 激活、原生拖放到文件夹，替代 react-arborist Tree |
| wikiTreeModel.ts | Core | WikiTreeApi 类型与 flattenWikiTree/flattenFolderTree 纯函数 |
| WikiConceptTree.tsx                                  | UI   | VirtualWikiTree（react-virtual 扁平虚拟树）管理树；`ingest_status` amber 点标示关联源过期                                                                                                                                                                                                         | ✅    |
| WikiConceptDetailPanel.tsx                           | UI   | 预览 + 视频笔记内嵌播放（`VideoKnowledgePlayer`）+ 反向链接卡片点击后的小节锚点聚焦委托 `useConceptHeadingFocus` + 头部放不下时整块换行（词条名独占一行，来源徽标、来源链接与操作按钮依次换到下一行，词条名不会被挤到 0 宽）+ 头部「链接与上下文」快捷按钮（滚动到链接面板；头部容器较窄时（容器查询，不随视口）收成纯图标，始终可达；文案与无障碍名取自 `links.title`）+ **四标签编辑**（truth/advanced 用分屏实时预览编辑器）；来源对话消息级/会话级跳转                               | ✅    |
| WikiConceptClaimsSection.tsx                         | UI   | 词条结构化声明（Claims）列表、证据链凭证下钻及治愈/验证治理操作组件                                                                                                                                                                                                   | ✅    |
| markdownToolbarEdit.ts                               | Core | 工具栏动作的纯文本规则：选区包裹或插入占位词，并按占位词本身的长度算出插入后要选中的区间，任何语言的占位词都能直接覆盖输入 | ✅ |
| WikiEditorToolbar.tsx                                | UI   | **Wiki Markdown 格式工具栏**：加粗/斜体/二级标题/代码块/引用/无序列表/待办任务/Wiki双链（`[[]]`）/表格模板；矢量图标；深浅主题自适应；按钮与工具栏标签取自 `settings.wiki.toolbar.*`，按钮 id 即键名                                                                                                                                  | ✅    |
| WikiMarkdownEditor.tsx                               | UI   | **分屏实时预览编辑器**：CodeMirror 源码（懒加载）+ MarkdownContent 实时渲染；WikiEditorToolbar 挂载与原生 executeEdits 执行（占位词取自 `settings.wiki.editor.snippets`）；Cmd/Ctrl+B/I/K 原生快捷键绑定与空选区智能占位高亮；onDidScrollChange 平滑滚动比例同步；unmount 内存释放清理；Cmd/Ctrl+S、移动端编辑/预览 Tab | ✅    |
| WikiRawSourceTree.tsx                                | UI   | Overview raw 目录树；三色 ingest 点；Settings 侧 forget raw（reason dialog）                                                                                                                                                                                          | ✅    |
| WikiFolderSelectTree.tsx                             | UI   | 仅文件夹的选择树（Create/SaveToWiki 复用；每行是原生按钮，扁平虚拟滚动）                                                                                                                                                                                                                            | ✅    |
| ../WikiHealthIssuesSection.tsx                       | UI   | Overview 健康报告：lint issues + duplicate/synthesis 快捷入口                                                                                                                                                                                                         | ✅    |
| WikiImportConflictDialog.tsx                         | UI   | Batch import raw 冲突：保留现有 vs 填写 reason 后 supersede                                                                                                                                                                                                           | ✅    |
| WikiImportSecurityDialog.tsx                         | UI   | Batch import 安全拦截/脱敏摘要（`security_blocked_paths` / `security_redacted_paths`）                                                                                                                                                                                | ✅    |
| WikiUrlImportDialog.tsx                              | UI   | 网页链接批量导入 Dialog（多行 URL 解析、去重校验、上限 50、入队提示）；读不出内容的链接与超出上限未发送的链接留在输入框，失败列表展示链接、按服务端 error_code 本地化的失败原因（不显示服务端英文诊断文本）与一条本地化提示，链接被编辑或删除后对应失败项随之消失；全部处理完才关闭 | ✅    |
| WikiVideoImportDialog.tsx                            | UI   | 在线音视频导入 Dialog（链接校验接受服务端读得了字幕的形式：YouTube 的 watch、shorts、live、embed 与 youtu.be；目标目录与滑动窗口配置、入库提示；同名来源已存在时提示已保留、不报成功；失败原因按服务端 `error_code` 与状态本地化，不显示服务端英文诊断文本）                                                                      | ✅    |
| VideoKnowledgePlayer.tsx                             | UI   | 视频知识播放器（Bilibili/YouTube/原生视频自适应内嵌、秒级时间戳 seek、章节列表导航、Frontmatter 视频元数据与章节解析）                                                                                                                                                | ✅    |
| WikiConceptLinksPanel.tsx                            | UI   | 词条双向链接与脉络导航面板：反向引用列表（含所在小节徽章与按小节穿透跳转）、前置引用列表（含缺失页状态）；外层持有标签页选择，内层按「Agent 范围 + 词条」为 key 挂载，切换词条即丢弃旧数据与在途请求；加载失败统一展示本地化文案；某个方向的链接被服务端按上限截断时，该方向的计数显示为「N+」，另一方向照常；两个方向以 Radix `Tabs` 原语切换（`tablist` / `tab` / `tabpanel`、方向键、列表以标题命名），首次加载失败没有数据时不渲染页签；全部文案取自 settings.wiki.concepts.links 中英双语命名空间                                                                                                                   | ✅    |
| WikiGovernanceWorkbench.tsx                          | UI   | 知识生命周期治理工作台：四队列看板（待审核草稿/即将过期/知识盲区/已归档；可点的卡片是原生按钮，两张切换列表的卡片带 `aria-pressed`）、90 天老化延期、原子隔离归档、30s 撤销（与服务端同一时钟，到点撤回入口）与一键复活；全部文字取自中英双语 `settings.wiki.*`，操作结果用本地文案而不是服务端返回的英文消息；服务端回 `success: false` 按失败处理 | ✅    |
| `WikiLayersLedgerPanel.tsx`                          | UI   | 五层知识资产全局态势看板（L1-L5）；支持层级卡片交互选中、微观条目下钻列表抽屉，全响应式适配；全部文案（层级标题/徽章/说明、条目抽屉）取自 `settings.wiki.ledger` 中英双语命名空间                                                                                                                                                       | ✅    |
| `WikiLayerItemPreviewModal.tsx`                      | UI   | 分层资产微观文档条目只读 Markdown 摘要与元数据在线预览弹窗；文案取自 `settings.wiki.ledger.preview`，图标按钮带本地化 `aria-label`                                                                                                                                                                                                            | ✅    |
| wikiTreeUtils.ts                                     | Util | 树过滤、子项计数、API 错误解析、`extractSourceChatIdFromFrontmatter`、`extractSourceMessageIdFromFrontmatter`、父目录推断                                                                                                                                             | ✅    |
| wikiSectionUtils.ts                                  | Util | Metadata comma-split + health issue navigation + maintain→healthReport mapper + `resolveMaintainToast`（维护结果→唯一 toast 的纯函数，优先级：移除敏感 raw > 待处理动作 > 新发现链接 > 已修复 > 完成）+ `resolveMaintainProgressLabel`（运行中的按钮文案键与计数）+ `resolveMaintainFailureToastKey`                                                                                                                                                                                         | ✅    |
| **tests**/wikiSectionUtils.test.ts                   | Test | navigation + maintain overlay + `resolveMaintainToast` 优先级表与中英双语 locale 契约（键存在、ICU 参数名与传入值一致）单测                                                                                                                                                                                                                                    | ✅    |
| **tests**/wikiTreeUtils.test.ts                      | Test | 树工具 + 溯源 frontmatter 解析（source_chat/source_message）单测                                                                                                                                                                                                      | ✅    |
| **tests**/WikiConceptDetailPanel.sourceJump.test.tsx | Test | 概念详情来源对话跳转（消息级/会话级/无来源）、小节锚点聚焦，以及链接面板快捷按钮（本地化标签、任何断点不隐藏、点击滚动到链接面板）                                                                                                                                                                                                                          | ✅    |
| **tests**/VideoKnowledgePlayer.render.test.tsx       | Test | 章节导航标题在真实 en/zh 文案下的渲染，无章节时不显示导航
| **tests**/VideoKnowledgePlayer.test.ts               | Test | 视频播放器嵌入、时间戳解析、Frontmatter 元数据抽取与 URL 校验单测                                                                                                                                                                                                     | ✅    |
| **tests**/WikiEditorToolbar.test.tsx                 | Test | WikiEditorToolbar 按钮渲染、格式操作分发与 disabled 状态保护单测                                                                                                                                                                                                      | ✅    |
| **tests**/WikiConceptLinksPanel.test.tsx             | Test | WikiConceptLinksPanel 在真实 en/zh 文案下的双向引用渲染、上下文片段、Tab 切换、缺失页禁用、本地化错误兜底与重试、切换词条时不残留旧数据且保留标签页、迟到响应丢弃、被截断方向显示「N+」单测                                                                                                                                                                                                     | ✅    |
| **tests**/WikiLayersLedgerPanel.test.tsx             | Test | 五层看板文案取自翻译键（层级标题/副标题/徽章/说明）、层级下钻抽屉与条目预览弹窗（计数、无摘要、刚刚、存储分层）单测                                                                                                                                                                                                                     | ✅    |
| **tests**/useWikiConceptsList.selection.test.ts      | Test | useWikiConceptsList 词条选择只认最后一次发起请求的单测：乱序响应、被取代请求的失败静默、最新请求失败提示、切换 Agent 范围丢弃在途选择                                                                                                                                                                                                                        | ✅    |

## Dependencies

- `services/wikiService.ts` (POS: Wiki REST 客户端，含 `applyWiki` + `Concept.content_hash` + `editor_sections`)
- `hooks/ui/useMediaQuery.ts` (POS: 响应式断点检测)
- `hooks/settings/useSettingsSubTabUrl.ts` (POS: Settings 子 Tab URL 同步守卫)
- `components/features/message-box/MarkdownContent.tsx` (POS: Markdown 渲染)
- `lib/wiki/claimStatusDisplay.ts` (POS: Wiki claim 状态展示纯函数)

## API Surface

- Settings → Wiki → 词条管理：`WikiConceptsList`（父级编排于 `../WikiConceptsList.tsx`）
- Chat→Wiki 写入三入口（均传 `useChatStore.agentConfig.agentId`）：
  - `message-actions/SaveToWikiButton.tsx` → `POST /wiki/compound` 待审核沉淀（禁止 chat `create_note` 直发）
  - `artifacts/ArtifactCard.tsx` → artifact ingest
  - `research/ResearchOutputPanel.tsx` → artifact ingest

## Safety UX

- 删除 folder：展示 path + 子项 count（`deleteFolderConfirmDetail`）
- 新建 folder：Dialog 内显式父目录树选择
- SaveToWiki：提交 Pending 待审核；同名 pending 草稿由 harness 覆盖；chat caller 禁止直发 publish
- Settings 保存：并发冲突 `pageConflict` toast；Timeline duplicate `timelineDuplicateSkipped`
- Settings 编辑：切换词条/取消编辑时若有未保存修改，弹「放弃未保存更改」确认（`discardUnsaved*`），避免静默丢稿
- Settings 编辑：切换词条/取消编辑时若有未保存修改，弹「放弃未保存更改」确认（`discardUnsaved*`），避免静默丢稿
- Settings Advanced：整页 replace 前内联警告文案（settings caller only）
- Batch import：首次默认 skip 冲突；`conflict_paths` 非空时弹出 `WikiImportConflictDialog` 可 supersede 重试
- Batch import 安全：`security_blocked_paths` / `security_redacted_paths` 非空时弹出 `WikiImportSecurityDialog`
- Raw forget：Overview raw 树删除 → reason → `DELETE /wiki/raw/{path}`；删除按钮用 `REVEAL_ON_HOVER`（触屏常显，桌面悬停或键盘聚焦显示）
- Maintain：结果 toast 由 `resolveMaintainToast` 决定；若移除 blocked raw，展示 `raw_security_removed` 与路径列表；本轮新发现链接（`connections_discovered`）在无待处理动作时随 found/fixed 一并展示
- Maintain（Full）：每页一次 LLM、整轮要数分钟，所以点击只发起后台运行（`POST /wiki/maintain` 立即 202），`useWikiMaintainRun` 在 0.5 秒后首次读取状态，之后每 2 秒一次；按钮在整个运行期间禁用，文案显示「核对内容准确性 / 发现关联 n/m」；刷新或重新打开页面会接上进行中的运行；服务端同一知识库同时只跑一轮，第二次点击加入同一轮；没有取消入口
- Maintain（Full）：POST 响应 issues overlay 健康列表；GET 合并 vault 快照 drift（刷新仍可见）
