# store/chat/goals/ 模块架构

## 架构概述

对话内 Goal 与 Plan 步骤状态。与 `components/features/chat-window/goals/` UI 配对；REST 经 `fetchWithTimeout` 直调 `/goals/*`。

## 文件清单

| 文件                  | 职责                                                                                                                                                                                                                                                                      |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `useGoalStore.ts`     | 活跃 goal、队列、git 分支、预算/目标更新；`refreshActiveGoal` 供 bg finish / goal_needs_review / goal_usage_limit 通知同步 Card；`GoalState.usageLimit`（来自 `metadata.wait_kind                                                                                         | pause_kind=usage_limit`+`wait_resume_at`）驱动额度等待行，手动改状态时清除 |
| `goalActionClient.ts` | 目标控制（暂停/恢复/取消/批准/驳回/结束等待）的唯一请求：`postGoalAction` 返回 `done` / `busy`（恢复或结束等待遇 409：上一回合还在收尾，目标保持原状）/ `held`（备注被风控拦下，提示已展示）/ `failed`，从不抛错；卡片、后台任务面板与 `/goal` 命令共用，各自按结果出文案 |
| `usePlanStore.ts`     | Plan 步骤树与加载：只存服务端提供的那份计划，`fetchPlan` 只收最新一次请求的回复，不比较修订号                                                                                                                                                                             |
| `__tests__/`          | goal/plan store 与目标控制请求回归                                                                                                                                                                                                                                        |

## 依赖

- `@/components/features/chat-window/goals/GoalStatusCard` — `GoalState` 类型 SSOT
- `@/lib/api` — `fetchWithTimeout`

## 约束

- Goal UI 类型定义留在 feature 组件；store 仅引用，不重复声明
- `useGoalStore` 只描述打开的那个聊天：`chatId` 是槽位所属的聊天，`bindChat(chatId)` 在换聊天时清空 `activeGoal` / `gitBranch` / `queuedGoals`（同一聊天重复绑定不动）。所有写入都带发起它的聊天 id，在 `set` 内与当前 `chatId` 比对，已不是打开的聊天则丢弃，所以慢响应与后台通知不会把别的聊天的目标写进当前聊天；无法确定聊天的写入（空 id）不属于任何聊天，一律丢弃。`reorderQueue` 先乐观排序，服务端拒绝或网络失败时重新拉取队列，回到服务端的顺序。绑定与首次加载由 `chat-window/goals/useGoalSync` 完成（`GoalStatusCard` 与移动端 `MobileStatusBoard` 各自挂载）
- `usePlanStore.clearPlan` 清空计划的同时让仍在途的 `fetchPlan` 失效（含 `isLoading` 复位），所以清空之后才返回的响应不会把旧计划写回，不必依赖调用方随后再发起一次请求
- `usePlanStore` 的 plan 槽同样只描述打开的那个聊天（`GoalControlPlane` 读 `useChatStore.chatId` 并挂 `useGoalPlanSync(chatId)`）。计划只经 `fetchPlan` 写入：换聊天与事件流重连时由 `useGoalPlanSync` 取，回合内由 `plan_update` 事件经 `handlerDeps.refreshPlanForOpenChat` 取，后者先用 `isStreamForOpenChat(state)` 判定该 stream 属于打开聊天，否则后台聊天的信号会换掉屏幕上另一聊天的计划；回合结束、出错、取消都不清计划，因为计划比回合活得久，agent 下一轮读的是同一份
- 目标文案被服务端风控拦下（HTTP 400 `risk_held`）时，`updateObjective` 抛 `RiskHeldRefusalError`，提示已由 `services/riskHeldToast.ts` 展示一次，调用方用 `isRiskHeldError` 判断后跳过自己的失败提示
