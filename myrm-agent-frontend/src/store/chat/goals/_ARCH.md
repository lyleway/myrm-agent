# store/chat/goals/ 模块架构

## 架构概述

对话内 Goal 与 Plan 步骤状态。与 `components/features/chat-window/goals/` UI 配对；REST 经 `fetchWithTimeout` 直调 `/goals/*`。

## 文件清单

| 文件                   | 职责                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `useGoalStore.ts`      | 活跃 goal、队列、git 分支、预算/目标更新；`refreshActiveGoal` 供 bg finish / goal_needs_review / goal_usage_limit 通知同步 Card；`updateGoalStatus(chatId, goalId, status)` 只把服务端回执里的状态写到回执所指的那个目标上，屏幕上是另一个目标则重读而不写；`updateGoalBudget(chatId, goalId, tokens)` 为点名的目标追加预算并按 `GoalWriteFailure` 分类结果；`GoalState.usageLimit`（来自 `metadata.wait_kind\|pause_kind=usage_limit`+`wait_resume_at`）驱动额度等待行，手动改状态时清除 |
| `goalControls.ts`      | 目标控制表：读 `@shared/config/goal_controls.json`（服务端路由、IM 命令与这里共用，服务端契约测试对 63 个「控制 × 状态」逐一核对）；`canControlGoal` / `restartActionFor` 决定卡片给出哪些按钮，服务端会拒绝的按钮不显示；`GOAL_REFUSAL_CODES` 是服务端拒绝的 `detail.code`                                                                                                                                                                                                               |
| `goalWriteOutcome.ts`  | 改动目标的请求共有的几种结局 `GoalWriteFailure`：`busy`（上一回合还在收尾）/ `stale`（目标已被换掉或状态已变，服务端 409 `goal_state_conflict` 或 404 `goal_not_found`）/ `held`（文字被风控拦下，提示已展示）/ `failed` / `unconfirmed`（没有收到答复，不知道服务端有没有执行）；`goalWriteFailureOf` 只认服务端自己的拒绝码，没有码的 409 / 404 一律是普通失败；`needsReread` 标出需要重读目标的两种（`stale`、`unconfirmed`）                                                          |
| `goalActionClient.ts`  | 目标控制（暂停/恢复/取消/批准/驳回/结束等待）的唯一请求：`postGoalAction(chatId, goalId, action, note?)` 点名目标；成功返回回执 `{ outcome: 'done', goalId, status }`（状态取自服务端回执，不取「预期会到的状态」），回执读不懂视为 `unconfirmed`；从不抛错；卡片、后台任务面板与 `/goal` 命令共用，各自按结果出文案                                                                                                                                                                      |
| `goalSubgoalClient.ts` | 子目标增删请求：新增点名目标；删除点名目标 + 序号 + 卡片上看到的 `created_at`（用 `URLSearchParams` 编码，时间里的 `+` 不会被读成空格），别处改过列表则被拒为 `stale`，不会删错；从不抛错                                                                                                                                                                                                                                                                                                 |
| `usePlanStore.ts`      | Plan 步骤树与取数：只存服务端提供的那份计划，`fetchPlan` 只收最新一次请求的回复（序号在读完正文后才比较，头先到、正文晚到的旧回复同样丢弃），不比较修订号；一次成功的取数只写一次 store，不设加载标志，订阅整个 store 的组件不会多渲染                                                                                                                                                                                                                                                    |
| `__tests__/`           | goal/plan store、目标控制表、改动结局分类、控制与子目标请求回归                                                                                                                                                                                                                                                                                                                                                                                                                           |

## 依赖

- `@/components/features/chat-window/goals/GoalStatusCard` — `GoalState` 类型 SSOT
- `@/lib/api` — `fetchWithTimeout`
- `@shared/config/goal_controls.json` — 目标控制表与服务端拒绝码（跨层契约，见 `shared/config/_ARCH.md`）

## 约束

- Goal UI 类型定义留在 feature 组件；store 仅引用，不重复声明
- `useGoalStore` 只描述打开的那个聊天：`chatId` 是槽位所属的聊天，`bindChat(chatId)` 在换聊天时清空 `activeGoal` / `gitBranch` / `queuedGoals`（同一聊天重复绑定不动）。所有写入都带发起它的聊天 id，在 `set` 内与当前 `chatId` 比对，已不是打开的聊天则丢弃，所以慢响应与后台通知不会把别的聊天的目标写进当前聊天；无法确定聊天的写入（空 id）不属于任何聊天，一律丢弃。`reorderQueue` 先乐观排序，服务端拒绝或网络失败时重新拉取队列，回到服务端的顺序。绑定与首次加载由 `chat-window/goals/useGoalSync` 完成（`GoalStatusCard` 与移动端 `MobileStatusBoard` 各自挂载）
- 改动目标的请求都点名它面向的目标（`goal_id`）：服务端对不上（目标被换掉、状态已变）就拒绝，客户端得到 `stale` 并重读目标，不会把操作落到另一个目标上；没有收到答复的请求是 `unconfirmed`，既不报成功也不报失败，提示「未能确认」并重读目标，让屏幕回到服务端的真实状态。控制成功后写入 store 的状态来自服务端回执
- `usePlanStore.clearPlan` 清空计划的同时让仍在途的 `fetchPlan` 失效，所以清空之后才返回的响应（含头先到、正文清空后才读完的）不会把旧计划写回，不必依赖调用方随后再发起一次请求
- `usePlanStore` 的 plan 槽同样只描述打开的那个聊天（`GoalControlPlane` 读 `useChatStore.chatId` 并挂 `useGoalPlanSync(chatId)`）。计划只经 `fetchPlan` 写入：换聊天与事件流重连时由 `useGoalPlanSync` 取，历史改动（回退、重新生成、切换回答版本、Focus & Flush）成功后由各自的调用方取一次，回合内由 `plan_update` 事件经 `handlerDeps.refreshPlanForOpenChat` 取，后者先用 `isStreamForOpenChat(state)` 判定该 stream 属于打开聊天，否则后台聊天的信号会换掉屏幕上另一聊天的计划；回合结束、出错、取消都不清计划，因为计划比回合活得久，agent 下一轮读的是同一份
- 目标文案被服务端风控拦下（HTTP 400 `risk_held`）时，`updateObjective` 抛 `RiskHeldRefusalError`，提示已由 `services/riskHeldToast.ts` 展示一次，调用方用 `isRiskHeldError` 判断后跳过自己的失败提示
