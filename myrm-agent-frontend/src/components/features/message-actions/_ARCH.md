# message-actions/

## 架构概述

消息操作菜单（复制、分支、反馈等）与文件变更撤销。

## 文件清单

| 文件                       | 地位 | 职责                                                                                                                                                                                                                                                                                                                                        | I/O/P |
| -------------------------- | ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----- |
| `Copy.tsx`                 | 组件 | 复制消息 Markdown/纯文本；Markdown 末尾的来源段落与导出共用 `formatSourcesFootnotes`，段落标题与占位词取自界面语言，来源按引用编号列出（后几轮的来源从大于 1 起），网页取地址，其余取各自携带的名字（知识库取文件名与译成界面语言的章节，MCP 取技能名，会话取标题，都没有才用占位词，`__tests__/Copy.test.tsx`）                            | ✅    |
| `ExtractToSkillButton.tsx` | 组件 | 一键提炼 assistant 消息为可复用技能（发 raw `/learn`，由 server `rewrite_learn_query_if_needed` 接 SSOT）；Honest UX：`toast.info(started)` 表示已提交而非假成功，发送被拒时回到 idle 且不提示已开始                                                                                                                                        | ✅    |
| `ExportMenu.tsx`           | 组件 | 导出单条消息为 Markdown / Word / HTML / 图片，文件里的「思考过程」「来源」标签（经 `useMessageLabels`）与 HTML 页面语言跟随界面语言；超长消息导出为图片前应用内确认                                                                                                                                                                         | ✅    |
| `useMessageLabels.ts`      | Hook | 复制与导出共用的消息标签（思考过程、来源、未命名来源、章节译名 `sectionLabel`，译文在 `MessageSources` 命名空间）：取自界面翻译，语言不变时始终是同一个对象，依赖它的回调不会重建（`__tests__/useMessageLabels.test.ts`）                                                                                                                   | ✅    |
| `MemoryFeedback.tsx`       | 组件 | 记忆召回质量 thumbs up/down 反馈                                                                                                                                                                                                                                                                                                            | ✅    |
| `ReadAloud.tsx`            | 组件 | TTS 朗读 assistant 消息（browser 默认本地 SpeechSynthesis；API 模式走 `/tts`，受 `voice_interaction` feature gate 隐藏）；朗读中在 `useSpeakingRowStore` 登记所在的行，虚拟列表据此不卸载该行；结束、卸载或行换成别的内容（`content` 变化）时释放登记，换内容时同时终止语音（`__tests__/ReadAloud.test.tsx`）                               | ✅    |
| `RegenerateMenu.tsx`       | 组件 | 重新生成菜单：直接重试（路由回合由服务端自动升一档）、风格偏好预设及自定义重生成指令；`onRegenerate` 回传是否送出，自定义指令被拒（风控拦下等）时文字留在框里、框重新展开供修改，送出后才清空；Enter 先过输入法组合守卫 `isImeComposing`，候选词确认不会误提交                                                                              | ✅    |
| `SessionRevertButton.tsx`  | 组件 | 会话级撤销（ChatWindow chips）：Honest UX 分流 + Tooltip + 混合成功 toast                                                                                                                                                                                                                                                                   | ✅    |
| `RevertFiles.tsx`          | 组件 | 消息级文件撤销：空变更/不可撤销 toast 分流；混合变更 Popover 标注 skip_reason；部分成功 toast                                                                                                                                                                                                                                               | ✅    |
| `SaveEvalCase.tsx`         | 组件 | 保存为 Eval Lab 用例                                                                                                                                                                                                                                                                                                                        | ✅    |
| `SaveToMemoryButton.tsx`   | 组件 | 一键保存 assistant 消息到长期记忆（调用 createMemory API）                                                                                                                                                                                                                                                                                  | ✅    |
| `SaveToWikiButton.tsx`     | 组件 | Chat message ids → `POST /wiki/compound`（server DB hydrate Q&A/trust）→ Pending HITL（**agentConfig.agentId scoped**）；无痕模式隐藏；`message_not_found` / `incognito_forbidden` i18n toast；Vitest：`__tests__/SaveToWikiButton.scope.test.tsx`                                                                                          | ✅    |
| `SiblingNav.tsx`           | 组件 | 同 prompt 多分支 sibling 导航（←/→）                                                                                                                                                                                                                                                                                                        | ✅    |
| `SourceItem.tsx`           | 组件 | 单个来源的卡片行（web/mcp/knowledge/conversation），供证据面板的来源区 `message-box/EvidenceSourceList` 复用；类型判定与取名都来自 `@/lib/citations/sourceName`，知识库章节按界面语言译出，没有名字时显示本地化占位词；knowledge 含 wiki asset 缩略图（`__tests__/SourceItem.names.test.tsx`、`__tests__/SourceItem.mcpFallback.test.tsx`） | ✅    |

## 依赖

- `@/store/*`、`@/services/*`、`@/components/primitives/*`
- 父模块 [`features/_ARCH.md`](../_ARCH.md)

## 约束

- Chat→Wiki 写入 SSOT：与 `artifacts/ArtifactCard`、`research/ResearchOutputPanel` 一致，均传 `useChatStore.agentConfig.agentId`
