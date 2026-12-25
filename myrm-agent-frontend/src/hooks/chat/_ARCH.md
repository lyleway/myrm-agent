# hooks/chat 模块架构

会话级 UX Hook 子目录：首轮发送预热、跨会话 cite 拖拽投递、浏览器链接拖拽投递、Stop 能否到达回合的判定。

## 文件清单

| 文件                          | 地位 | 职责                                                                                                                                                                                                                                                                                                                                | I/O/P |
| ----------------------------- | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----- |
| `useChatTurnPrewarm.ts`       | 核心 | 空会话挂载 + 输入框聚焦 + 切 Agent 时的首轮 turn 预热触发/取消（幂等，模块级 inflight map 去重；`autoOnMount` 卸载不取消以保住 EmptyChat→Chat 首次发送的预热）                                                                                                                                                                      | ✅    |
| `usePriorChatComposerDrop.ts` | 核心 | 侧栏会话拖拽到 Composer 的 cite 投递，建在 `useDragKindZone` 的会话区上（`prior_chat` MIME 载荷解码、同会话拒绝、`addMentionReference` 注入 + `focusMessageInput` 聚焦）                                                                                                                                                                                                             | ✅    |
| `useLinkComposerDrop.ts`      | 核心 | 浏览器链接拖到 Composer 的 `url` 引用投递，建在 `useDragKindZone` 的链接区上：落下的每条合法 http(s) 链接（`@/lib/chat/linkReference` 归一，每次至多 10 条）经 `urlMentionReference` 加一条引用、重复静默去重，再 `focusMessageInput` 聚焦；不接 `disabled`，运行中与 Fast 模式下照常引用（`@` 菜单与手写令牌同样不受限）；落在不可编辑处而无人认领的链接由各区取消，浏览器不会新开标签页（合并与矩阵见 `composer/__tests__/useComposerDragDrop.test.tsx`） | ✅    |
| `usePresenceReadMark.ts`      | 核心 | 在用户在场时盖章当前会话（`markChatAsRead`，静默）：会话有内容时打开、窗口回到前台、该会话回合在用户注视下结束（`run-digest-updated` 终态）、用户停止注视（窗口失焦 / 页面隐藏 / 离开会话；失焦与隐藏按跨事件在场状态只盖一次，离开会话仅在页面仍在场时盖章）；`isUserPresent()` 为唯一在场判定；会话尚无内容（服务端未建行）不盖章 | ✅    |
| `useTurnStoppable.ts`         | 核心 | 当前会话是否有 Stop 能到达的回合：持有聊天级或所在窗格的取消控制器、或服务端报告该会话在生成。`loading` 也覆盖会话历史的载入（此时没有回合可停），提供 Stop 的控件（输入框、手机状态页）与计划步骤的转圈（`GoalPlanStepsList`）读它而不是 `loading`；与 `stopMessage` 的三个有效分支一一对应                                                                               | ✅    |

## 依赖

- `useChatTurnPrewarm` → `@/services/chat`（prewarm REST）、`@/store/useChatStore`
- `usePriorChatComposerDrop` → `@/lib/chat/priorChatDrag`、`@/lib/chat/focusMessageInput`、`@/store/useChatStore`、`@/hooks/ui/useDragKindZone`
- `useLinkComposerDrop` → `@/lib/chat/linkReference`、`@/lib/chat/focusMessageInput`、`@/store/useChatStore`、`@/hooks/ui/useDragKindZone`
- `useTurnStoppable` → `@/store/useChatStore`、`@/store/useWorkspaceStore`、`@/store/chat/serverTurn`

## 测试

| 位置         | 说明                                     |
| ------------ | ---------------------------------------- |
| `__tests__/` | hook 单元测试与实现同域共置（colocated） |
