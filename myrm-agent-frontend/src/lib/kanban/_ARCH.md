# lib/kanban/

## Overview

Frontend helpers for kanban chat activation: localStorage SSOT for target board id and request payload resolution.

## File Index

| File                                    | Role | Description                                                                                                             |
| --------------------------------------- | ---- | ----------------------------------------------------------------------------------------------------------------------- |
| `kanbanChatBoard.ts`                    | Core | `KANBAN_LAST_BOARD_ID_KEY`, read/write, request board id, send guard (stale id clear + `resolveKanbanSendBlockReason*`), `buildKanbanBoardDeepLink` (board id plus optional source chat and status column) |
| `kanbanDecisionFrame.ts`                | Core | 看板任务首屏决策帧要素推导纯函数与责任矩阵任务过滤 (`deriveTaskDecisionFrame`, `filterTasksByResponsibility`)；推荐动作只给 `kanban.decisionFrame.*` 的 i18n key，不带英文兜底串 |
| `kanbanBlockedReason.ts`                | Core | 阻塞原因的界面语言文案 (`blockedReasonText`，整句取自 shared/config/kanban_blocked_reasons.json，文案 key 为 `blockedReason.<JSON key>`，未知原因原样返回) |
| `kanbanRepos.ts`                        | Core | 新增任务表单的仓库输入：一行一个文件夹的文本拆成列表 (`parseRepoLines`)，服务端对文件夹的拒绝读回成 `kanban.repoIssue.*` 文案 key (`repoIssueMessageKey`)；文件夹是否合法一律由服务端判断 |
| `__tests__/kanbanChatBoard.test.ts`     | Test | SSOT, picker visibility, send-block rules, deep link shapes                                                             |
| `__tests__/kanbanRepos.test.ts`         | Test | 文本拆分（空行、CRLF、重复保留）与每种拒绝原因的文案映射，过宽与受保护文件夹留给通用文案                                |
| `__tests__/kanbanBlockedReason.test.ts` | Test | 已知原因译成界面语言、未知原因原样、继承属性名不被当成已知原因                                                          |
| `__tests__/kanbanBlockedCopy.test.ts`   | Test | 用真实 next-intl 翻译器核对中英两个语言包：共享表里每个原因、每种阻塞类型（`BlockKind` 穷尽）与定时到点提示都有文案，没有缺键错误 |
| `__tests__/kanbanDecisionFrame.test.ts` | Test | 决策帧推导单元测试（in_review/blocked/failed/running 状态映射与责任矩阵过滤）                                           |

## Dependencies

- `@/services/kanban` — board list types and API client (Settings + chat config sections)
