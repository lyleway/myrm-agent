# session-import/

## 架构概述

「导入会话」对话框的内部件：把别的编程 Agent（Claude Code、Codex、Gemini CLI 等）里的对话接过来，并在原处继续。

对话框打开时先问服务端「这台电脑上哪些 Agent 保存了会话」（`useSessionAgents`），问完才画页签，页签不会在用户手下变化：有 Agent 时第一个页签是「本机会话」（`AgentSessionsPanel`：选 Agent，按文件夹保存会话的 Agent 先选文件夹，再从它自己保存的会话里挑一个导入），否则只有「上传文件」与「粘贴文本」（`TranscriptImportPanel`，仅限 Claude Code / Hermes 的会话文件）。托管部署、远程连接这类不允许读取本机会话的连接，服务端答「不可用」，界面里就没有「本机会话」，也不会去调被拒绝的接口。

导入完成后由 `ImportDoneCard` 说明做了什么，并把下一步交给用户：「打开对话」只打开聊天，「用 {agent} 继续」把后续消息直接交给保存了这段会话的 Agent（沿用聊天里既有的「直连外部 Agent」开关，卡片里写明）。Agent 无法接着聊（当时的文件夹已不在）时只给「打开对话」。

失败只按原因用用户的语言说明（`useSessionFailureText`）；服务端自己的英文消息不展示。

## 文件清单

| 文件                                       | 地位 | 职责                                                                                                                                                                                                    | I/O/P |
| ------------------------------------------ | ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----- |
| `AgentSessionsPanel.tsx`                   | 核心 | 「本机会话」页签：Agent 选择（只有一个时不画）、按文件夹保存会话的 Agent 先要文件夹、骨架 / 空 / 失败 / 列表四种状态、导入一条并把结果交给调用方；导入中其余行等待，换 Agent 时清掉上一次导入的失败说明 | ✅    |
| `SavedSessionList.tsx`                     | 组件 | 会话列表：每行只给一个可做的事——「导入」、已在 Myrm 里的「打开」、被看板任务接着的「任务使用中」（只说明不提供）；末尾「显示更多」与翻页失败的重试                                                      | ✅    |
| `AgentFolderField.tsx`                     | 组件 | 项目文件夹输入：整条路径输入框（回车确认）、桌面端原生选择器、最近用过的文件夹（与工作目录选择器共用记录）                                                                                              | ✅    |
| `ImportDoneCard.tsx`                       | 组件 | 导入结果卡：做了什么（轮数 / 已在 Myrm 里 / Agent 能否接着聊 / 已移除密钥）与「打开对话」「用 {agent} 继续」「再导入一个」；两条路都不替用户选                                                          | ✅    |
| `TranscriptImportPanel.tsx`                | 组件 | 「上传文件」「粘贴文本」页签：拖入或选择 `.json` / `.jsonl`、粘贴文本、导入按钮；文件与文本在两个页签之间各自保留                                                                                       | ✅    |
| `useSessionAgents.ts`                      | Hook | 对话框打开时问一次服务端有哪些 Agent 保存了会话；不可用、无 Agent、请求失败都等于没有 Agent                                                                                                             | ✅    |
| `useSavedSessions.ts`                      | Hook | 某个 Agent（及文件夹）的会话分页：问题完整就读第一页、按需读后续页并去重、失败可重试；对已离开的问题的迟到答复一律丢弃                                                                                  | ✅    |
| `useSessionFailureText.ts`                 | Hook | 失败原因 → 用户语言的一句话（服务端的原因枚举，静态键；未识别的原因给通用一句）                                                                                                                         | ✅    |
| `__tests__/AgentSessionsPanel.test.tsx`    | 测试 | 面板：骨架与列表、空 / 失败与重试、翻页与列表过期后从头重读、多 Agent 切换、按文件夹保存会话的 Agent 先问文件夹、导入成功交出的结果与各种拒绝的说法、导入中其余行等待                                   | ✅    |
| `__tests__/SavedSessionList.test.tsx`      | 测试 | 行：标题 / 时间 / 文件夹、每行唯一可做的事（导入 / 打开 / 任务使用中）、导入中的禁用与转圈、「显示更多」与失败重试                                                                                      | ✅    |
| `__tests__/AgentFolderField.test.tsx`      | 测试 | 文件夹输入：去空格确认、回车、记住并展示最近文件夹、桌面选择器的确认与取消                                                                                                                              | ✅    |
| `__tests__/ImportDoneCard.test.tsx`        | 测试 | 结果卡：可继续 / 只有历史 / 本就已在 Myrm 里 / 文件导入四种说法与按钮、三个回调、中文                                                                                                                   | ✅    |
| `__tests__/TranscriptImportPanel.test.tsx` | 测试 | 文件与文本导入：选择 / 拖入（扩展名大小写）/ 拒绝、成功交出的结果、失败的提示、导入中禁用、页签间保留                                                                                                   | ✅    |
| `__tests__/useSavedSessions.test.tsx`      | 测试 | 分页 hook：何时读第一页、翻页去重与单次请求、失败保留已读内容并可重试、对已离开的问题（换 Agent / 文件夹 / 重读）迟到答复被丢弃                                                                         | ✅    |
| `__tests__/useSessionAgents.test.tsx`      | 测试 | 问一次；不可用 / 请求失败都没有 Agent                                                                                                                                                                   | ✅    |
| `__tests__/useSessionFailureText.test.tsx` | 测试 | 真实语言包：每个原因都有自己的句子、都不是裸键、中英文各一份                                                                                                                                            | ✅    |

## 依赖

- `@/services/agentSessions`（本机会话三个请求与失败分类）、`@/services/sessionImport`（文件 / 文本导入）
- `@/store/useChatStore`（「用 {agent} 继续」写入 `forceExternalAgent`，由上层 `../SessionImportModal.tsx` 完成）
- 父模块 [`sidebar/_ARCH.md`](../_ARCH.md)
