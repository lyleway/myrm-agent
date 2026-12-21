# hooks/message-input/

聊天输入域：输入框编排、附件上传、排队发送、流式渲染、@ 引用、Slash 命令、输入历史、Wiki 证据复问口径、单轮能力覆写可观测埋点。

## 文件清单

| 文件                                 | 职责                                                                                                                                                                                                                                                                                             |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `useMessageInput.ts`                 | 输入框状态、提交编排、草稿、与 queue/upload/wiki 组合；压缩确认、提交门禁、单轮能力覆写分别交给 `useCompactChat` / `useSubmitGate` / `useTurnCapabilitySelection`，提交前后的 store 读写在 `messageInputOutbound.ts`；agent 忙时的提交落点由 `resolveBusySubmitMode` 判定（带附件改走排队，redirect/steer 只带文本）；redirect/steer 未被运行中的轮次接收时转入队列（同一条已拼装文本，不丢、不插队）；直发被拒且未续写时还原输入；无痕模式不写草稿与输入历史；全局 `/` 聚焦输入框的快捷键在任何文字输入处（含 Monaco / CodeMirror）都不抢焦点，判定见 `lib/utils/textEntry.ts` |
| `useCompactChat.ts`                  | `/compact` 的输入框侧编排：`requestCompact` 按「不再提醒」偏好（localStorage `dontRemindCompact`）决定直接压缩还是先弹确认，`confirmCompact` 用暂存的聚焦主题压缩（用过即清）；无会话时只提示、不发请求；压缩与压缩后的 store 同步交给 `runManualCompaction`（压缩不改消息行，所以不重载消息）；成功提示里的聚焦主题取服务端留下的那一段（过长的主题发出前已被截断）；服务端没压缩时按 `describeCompactSkip` 给出本地化提示（无需 / 进行中 / 暂停 / 失败），原始原因不进界面 |
| `useSubmitGate.ts`                   | 提交门禁 `validateAndPrepare`，直发、steer、redirect、排队四条路径共用：没有文字、附件、待激活技能的提交不发；附件必须全部就绪才发：仍在上传的最长等 30 秒，上传失败（含此前已失败的，不等其余附件传完就提示）或等满仍未传完都提示并不发，输入与附件保持原样；最后过额度校验（动作模式读 store 的当前值，云端是一次网络往返）；同一时刻只放一次判定在跑，期间的再次提交直接拒绝（否则两次都放行，同一条消息发出两次），跑过一分钟还没结束的判定（如估算请求卡住）视为丢失，不再挡新的提交、自己也不再放行；判定期间切到别的会话的提交不放行，不会发进刚打开的会话 |
| `useTurnCapabilitySelection.ts`      | 输入区暂存的「仅本轮」能力覆写：只属于做出它的会话与 Agent 能力基线（会话 id、agentId、Skill / MCP 清单），其中任何一项变了，覆写在那次渲染里就作废（不经 effect：新会话不会闪现旧覆写，回到旧会话它也不会复活），已离开作用域的旧 setter 写入的值同样被丢弃；提交时 `consumeTurnCapabilitySelection` 取走一次 |
| `messageInputOutbound.ts`            | 提交前后对 store 的读写（与 React 状态无关）：`composeOutboundUserMessage` 并入显式技能与工件局部选区，`injectDirtyArtifacts` 附上未保存的工件编辑，`clearPendingExplicitSkillActivation`，复问口径埋点 `recordChatQueryMetric` / `confirmInstructionLanded` |
| `useLinkAtPrompt.ts`                 | 输入里出现没加 `@` 的链接时询问是否补上 `@`（让 Agent 读取该链接）：同一条消息只问一次（答「否」后继续编辑不再追问，消息里不再有链接——发送、清空、删掉——才重新计）；关闭对话框等同答「否」；「不再提醒」记在 localStorage `dontRemindLinkDialog`，挂载时同步读取；补 `@` 后光标落在链接末尾；`useMessageInput` 的 `handleInputChange` 调用它的 `detectLink` |
| `useMessageQueue.ts`                 | 排队消息的会话级薄 hook：绑定 `useMessageQueueStore` 当前会话切片，负责标签页级 sessionStorage 持久化与水合（无痕仅内存）；`enqueue` 返回真实队列位置；输入框与工件选区动作共享同一队列                                                                                                          |
| `useQueueDrain.ts`                   | 排队消息出队循环：单飞认领队首（编辑中的消息不出队）、Stop 后暂停、busy 阶梯退避用尽，或请求在轮次开始前被拒（本地校验未通过 / 非忙碌 HTTP 错误 / 工作区流未就绪）后转 stuck 交由用户重试（stuck 文案保持中性，不断言原因）；队首随自身附件（`queuedAttachments`）发送，不占用输入框当前附件     |
| `messageInputKeyRouter.ts`           | 聊天输入框双通道键盘交互路由核心：判定 Enter（提交）与 Alt+Enter（非中断排队跟进）、IME 组合态守卫与多行编辑换行；展开编辑器内 Enter 换行、Ctrl/⌘+Enter 发送；`resolveBusySubmitMode` 给出运行中提交的落点（redirect / steer / queue），`resolveBusyPlaceholderKey` 给出与之同源的占位提示文案键 |
| `turnCapabilityOverrideCore.ts`      | 本轮能力覆写核心：按 Agent 基线归一化 Skill/MCP 子集并构建 `agentConfigOverride`                                                                                                                                                                                                                 |
| `turnCapabilityTelemetry.ts`         | 单轮能力覆写埋点：`useTurnCapabilityTelemetry` 统一提交/入队/忙碌回队/终态埋点，`resolveTerminalTelemetry` 生成请求体终态遥测；直发与出队共用同一口径                                                                                                                                            |
| `useDesktopFolderDrop.ts`            | 桌面端原生文件夹拖拽监听、路径规范化（Windows 写法的判断用 `lib/utils/pathValidation` 的 `isWindowsFormPath`：只有以盘符或 UNC 前缀开头的 Windows 路径把反斜杠转正斜杠，POSIX 路径里的反斜杠是文件夹名的字符、原样保留；去掉尾部斜杠；文件夹名首尾的空白属于名字，原样授权，只有全空白的文本被丢弃）、会话目录即时预授权（授权失败提示走 i18n：`chat.folderDrop.grantFailed`）                                                                                                                                                                                                                                   |
| `useInputFileUpload.ts`              | 粘贴/拖拽上传、Office 文本优先智能识别、非阻塞乐观入队与异步进度流水线、SHA-256 去重、分级大小校验；服务端只收下部分文件时，返回项数量一致按位置、不一致按文件名（同名按先后）对回各个附件，没被收下的转为失败并提示，不停在上传中                                    |
| `useInputHistory.ts`                 | ArrowUp 空框输入历史（per-agent localStorage）；导出纯函数 `addInputHistory`，发送路径在文本无处可还原时记入（`userMessageResend`）                                                                                                                                                              |
| `useMessageInputWikiEvidenceCore.ts` | Wiki 证据复问口径与 steer success 挂起确认                                                                                                                                                                                                                                                       |
| `useReferenceMention.ts`             | `@` 引用 autocomplete（workspace/wiki/@chat: prior_chat 及 @Agent 数字员工；解耦本地数字员工检索与服务端 workspace 边界，彻底解决 EmptyChat @Agent 唤起 bug；键盘导航与文本替换；菜单在看到新文本的那次渲染里就按 `planMention` 的结果开合改形（渲染期有保护的状态更新，不经 effect），effect 只剩防抖后的服务端请求；`isSearching` 表示服务端结果还在路上，此时空列表不是最终答案）    |
| `useReferenceMentionUtils.ts`        | `@` 引用辅助纯工具集：`planMention` 由输入文本与光标位置一次算出提及计划（模式、发给服务端的查询——`@chat:` 查询空不发、超出 `HISTORY_SEARCH_MAX_LENGTH` 个字符截断、即时本地结果、是否会发起服务端搜索）、本地 Agent 多语言建议项构建 (`buildAgentSuggestions`)、Store 引用转换与输入框替换文本格式化                                                                          |
| `useSlashCommand.ts`                 | `/` Slash 命令面板；skill 选中写入 pendingExplicitSkillActivation + chip；执行时仅移除 `/命令` 保留前后文本（命令名 token 与技能命名规则一致——允许连字符，面板检测/命令移除/Esc 共用 `SLASH_COMMAND_SUFFIX_RE` 单一正则，语义一致）；命令执行抛错时提示「命令执行失败」（`commands.executeFailed`），自己返回 `success: false` 的命令已提示过，不重复                                                              |
| `useSmoothStream.ts`                 | 流式 markdown 平滑渲染（message-box 消费）                                                                                                                                                                                                                                                       |
| `useComposerContextChips.ts`         | 输入区上下文挂载项统一聚合 Hook：提取工作流模板、显式技能、单轮能力范围、会话级挂载知识库、@ 引用，配合 AttachList 进行动静分层并计算负载过载信息                                                                                                                                                |

## 依赖

- `@/store/useChatStore`、`@/store/chat/*` — 聊天状态与归档恢复
- `@/store/chat/useMessageQueueStore` — 排队消息内存状态源（`useMessageQueue` / `useQueueDrain` 共用，`stopMessage` 暂停）
- `@/hooks/billing/useQuotaGuard`、`@/hooks/shared/useDraftPersistence` — 跨域依赖
- 消费者：`components/features/chat-window/`、`message-box/MarkdownContent.tsx`、`artifacts/portal/useSelectionAction.ts`

## 约束

- 域内相对 import（`./useMessageQueue`）；域外 import 路径 `@/hooks/message-input/<file>`
