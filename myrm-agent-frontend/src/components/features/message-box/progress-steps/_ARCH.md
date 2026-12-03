# progress-steps/

## 架构概述

Agent 执行进度步骤 UI：折叠/展开 Task Steps 树、多态 step 渲染。

## 文件清单

| 文件                           | 地位 | 职责                                                                                     | I/O/P                          |
| ------------------------------ | ---- | ---------------------------------------------------------------------------------------- | ------------------------------ |
| `ProgressSteps.tsx`            | 核心 | 进度步骤面板外壳：展开 / 折叠状态、面板与动画（`slide-up`、`animate-rotate-step` 用 `:global` 声明，子组件共用）、加载中滚动到底、带被 evict 输出的步骤自动展开、详情弹窗（`data-testid=progress-steps-toggle/panel` 供 Chrome E2E 稳定定位）；撤销提示卡发出的展开事件在撤销入口落在被折叠的中段时一并展开中段；渲染前先套用 `interruptedTools`（回合结束后没有结果的委派工具调用按「已中断」呈现）；折叠摘要与步骤树由下列组件渲染 | ✅                             |
| `CollapsedStepSummary.tsx`     | 组件 | 折叠摘要：最新步骤（有图像分析时取最近一次）的宏观阶段、错误分类徽标与进度；进行中时附带终端最后一行；有被 evict 输出的步骤时保留完整输出入口 | ✅                             |
| `StepTreeList.tsx`             | 组件 | 展开面板的顶层步骤列表：按 `foldRoots` 折叠中段，给出「展开 N 个中间步骤」与「收起」入口，入口旁的徽标写步骤总数（折叠的是中段，与完成与否无关，所以不写「已完成」） | ✅                             |
| `ProgressStepNode.tsx`         | 组件 | 步骤树节点（递归）：状态圆点、头部、正文（原因、错误框、产出、归档恢复与撤销入口、压缩丢弃清单、终端）与子节点；`StepNodeContext` 是整棵树共享的渲染上下文 | ✅                             |
| `StepNodeHeader.tsx`           | 组件 | 节点头部行：图标、标题（MCP 工具步骤的标题经 `serverName` 显示用户给服务器起的名字）、错误分类与责任方徽标、耗时、详情入口、进度百分比与进度条 | ✅                             |
| `StepErrorPanel.tsx`           | 组件 | 节点错误框：错误原文（链接化）、诊断建议与恢复操作；被拒绝的调用按警告配色 | ✅                             |
| `StepOutput.tsx`               | 组件 | 节点产出：`StepItemsView` 按 items 形态选择渲染器（委派工具行不重复渲染），`StepTerminal` 输出终端与被 evict 的完整输出入口 | ✅                             |
| `StepHeading.tsx`              | 组件 | 步骤图标与标题行（agent 徽标、智能降级徽标），展开节点与折叠摘要共用 | ✅                             |
| `StepTimeline.tsx`             | 组件 | 时间线构件：随状态变色的圆点（进行中旋转）与竖向连接线 | ✅                             |
| `stepTone.ts`                  | 辅助 | 步骤「状态 → 颜色」的唯一来源：视觉状态判定与文字色；文字一律用 `text-destructive-text`，填充令牌 `destructive` 只用于背景与边框 | ✅                             |
| `interruptedTools.ts`          | 辅助 | `settleInterruptedTools`：委派的工具调用先以无状态步骤出现、结果到达才带状态；回合不再进行（`loading` 为假）而仍没有状态的调用是被 Stop、失败或连接中断截断的，按被取消的工具调用同样的警告样式（`status: warning` + 「在返回结果前被中断」）展示，不画成「已完成」；回合进行中不动（调用只是在途）。`ProgressSteps` 在渲染前统一套用，实时流与重载的历史同一规则 | ✅                             |
| `utils.ts`                     | 辅助 | 步骤标题（`@/lib/humanize` SSOT；`tool_name` 按 MCP 工具名的 64 个字符上限判定，MCP 工具行显示用户给服务器起的名字）；外部 agent 委派步骤 `delegation_<agent>_<status\|tool\|session_expired\|session_workspace_changed\|history_relayed\|images_not_sent\|roots_not_attached\|mcp_not_attached\|mcp_not_connected\|turn_limit\|max_tokens\|refusal>`：状态行与「上一轮对话未能延续」「此前的对话内容交给了该 agent」「图片没有直接交给该 agent」「该 agent 没有拿到这个对话的额外文件夹」「没有把记忆交给该 agent / 该 agent 没有连上记忆」「已达回合上限」「回复已达长度上限」「该 agent 拒绝继续」提示由 step_key 本地化，单次工具调用以自身文本行作标题（`isDelegationToolLine` 让 `StepItemsView` 不再把同一行再渲染一遍）；`getDisplayStatus`：步骤的展示状态，被拒绝的调用中「用户拒绝 / 审批超时 / 已达调用上限」没有谁出了故障（是一次决定，或本轮自己的工具调用预算花完了），按警告（琥珀色）展示，策略拦截等仍为错误，实时流与重载历史同一规则；`getStatusLabelKey`：步骤结果的措辞（拒绝类写「用户已拒绝 / 审批超时 / 已达调用上限」，其余取 `progressSteps.statusLabels`，中英双语，不向用户显示状态码）；`WARNING_NOTICE`：警告色的提示框、文字、分隔线与徽标样式。三者由步骤树各组件、`StepDetailModal`、`EvidenceStageHUD` 共用；`handleLinkClick`：在新标签页打开链接，`StepItemsView` 的文本与链接项点击由它处理 | ✅                             |
| `treeUtils.ts`                 | 辅助 | progressSteps 树构建；`foldRoots` 是折叠规则 SSOT（顶层步骤超过 8 个时保留前 2 个与后 3 个，中段折叠；渲染与展开事件共用） | ✅                             |
| `toolIcons.tsx`                | 辅助 | 步骤图标与 agent 主题色                                                                  | ✅                             |
| `ArchiveRestoreStepAction.tsx` | 组件 | 归档恢复步骤操作                                                                         | ✅                             |
| `ArchiveRestoreResultChip.tsx` | 组件 | 归档恢复结果 chip                                                                        | ✅                             |
| `SkillManageBatchRollbackAction.tsx` | 组件 | skill_manage 成功批次撤销（调用 `/skill-optimization/mutations/{id}/rollback`）；服务端 409 的 `detail.code` 各有专属提示（`batch_already_consumed` 已撤销、`batch_superseded` 同一技能之后又被修改、`skill_missing` 技能已删除、`compensation_failed` 补偿失败），其余失败给通用提示，不暴露服务端英文 | ✅                             |
| `skillManageBatch.ts`          | 辅助 | 读取 step `skill_mutation_batch_id`（server SSE enrich）；`nodeHasSkillManageUndo` 判断步骤或其子步骤是否带撤销入口 | ✅                             |
| `useScrollbarStyles.ts`        | 辅助 | 展开面板滚动条样式                                                                       | ✅                             |
| `StepDetailModal.tsx`          | 组件 | 步骤详情下钻弹窗（查看出入参、诊断建议、stdout 终端流与 Raw JSON）；结果徽标与诊断框随展示状态着色并用界面语言措辞，被拒绝的调用与步骤列表同为琥珀色 | ✅                             |
| `renderers/`                   | 目录 | 步骤叶子渲染（终端、代码、evicted drawer 等）                                            | [_ARCH.md](renderers/_ARCH.md) |
| `__tests__/`                   | 测试 | 回合结束后没有结果的委派工具调用按「已中断」呈现（`interruptedTools.test.ts`；`ProgressSteps.delegation.test.tsx`：回合进行中不显示中断、结束后显示中断、折叠摘要变琥珀色）、loop guard 步骤标题（`loop_guard_warn*` / `loop_guard_break` 在中英双语里都取自语言包、不回落成原始 key，`loop_guard_break` 与它的 toast 在中英双语里都不声称运行已停止，`tool_stuck_paused` 暂停标题同样取自语言包，`utils.loopGuardTitle.test.ts`；真实 `ProgressSteps` 展开后显示这两类步骤的目录文案而不是原始 key，`ProgressSteps.loopGuardSteps.test.tsx`）、`context_compaction` 步骤的收尾 phase（预回复压缩收在 `completed` / `ineffective` / `skipped` / `failed`，回合内压缩另有 `timeout` / `circuit_open`：替换进行中的那一步而不新增第二步，只有 `timeout` / `circuit_open` / `failed` 画成警告（回合内压缩的事件不带 `status`，测试按这个形状喂 `timeout` / `circuit_open`），标题在中英双语里都取自语言包，`utils.compactionPhases.test.ts`）、ProgressSteps guardrail_blocked Badge、拒绝类调用的语气（ProgressSteps.refusalTone：徽标、原因与诊断提示同色；utils.displayStatus：展示状态与结果措辞；StepDetailModal：结果徽标与诊断框）、utils linkify、ArchiveRestore、SkillManageBatchRollbackAction（成功刷新与计数提示、按 `detail.code` 选择的 5 类错误提示（已撤销 / 补偿失败 / 被较新批次覆盖 / 技能已删除 / 通用）× 中英、重复确认只发一次请求、取消不请求）、ProgressSteps.undoReveal（撤销提示展开事件：折叠中段与嵌套子步骤的撤销入口被展开，已在末尾可见的长回合不展开，短回合与其他消息不受影响）、MCP 服务器名（utils.humanize：`getStepTitle` 经 `serverName` 显示用户起的名字，64 个字符以内的 MCP 工具名都按工具行处理；`ProgressSteps.mcpServerName`：真实 `ProgressSteps` 的步骤标题显示设置里的服务器名、设置后来变化时跟随、未知服务器显示通用称呼而不是内部标识）、外部 agent 委派步骤（utils.delegation：状态行 / 连续性提示 / 工具行标题与含下划线的 agent 名；ProgressSteps.delegation：工具行只出现一次、状态行正文保留、失败原因仍显示）、步骤各组件（`stepTone`：状态判定与文字色；`StepTimeline` / `StepHeading` / `StepNodeHeader` / `StepErrorPanel` / `StepOutput` / `CollapsedStepSummary` / `ProgressStepNode` / `StepTreeList`：各自的取舍、文字色令牌与交互；`ProgressSteps.shell`：展开收起、折叠摘要选取、滚动、evict 自动展开、折叠入口、详情弹窗与全局动画类声明；`progressStepsKit` / `progressStepsStubs` 为共用夹具；`utils.handleLinkClick`）单测 | —                              |

## 依赖

- `@/store/useChatStore` — `updateMessages`（immer updater，禁止误用 `setMessages`）
- `@/lib/humanize` — ProgressSteps 步骤标题 SSOT（`getStepTitle` 第四参 `tHumanize`，第五参 `serverName`：把 MCP 工具名里的服务器标识还原成用户起的名字，由 `ProgressSteps` 经 `StepNodeContext.serverName` 逐层交给 `StepNodeHeader`）
- `@/hooks/shared/useMcpServerNameResolver` — `ProgressSteps` 取得服务器名查询（设置里的 MCP 服务器）
- `@/store/chat/messageStream/handlers/statusStreamProgressSteps.ts` — STATUS progress step reducer

## 约束

- 可变 store 更新必须使用 `updateMessages`，与 stream handlers 一致。
