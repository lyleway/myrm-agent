# components/approval/

## 架构概述

工具审批（HITL）的 React UI 壳层：全局 Drawer 与多态审批卡片。决策逻辑、resume payload、visual 上下文在 `lib/approval/`；队列状态在 `@/store`。

## 文件清单

| 文件                                | 地位 | 职责                                                                                                                                                                                                                                                                       |
| ----------------------------------- | ---- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ApprovalDrawer.tsx`                | 核心 | 全局审批抽屉（subagent 批量 decisions）；外部 Agent 权限请求用自己的标题（不露内部类型名），只走 `POST /approvals/{id}/resolve`（拒绝理由随 `comment` 送出；采纳常驻规则时随 `allow_always: true` 送出，服务端以 409 `reason=remote` 拒绝时提示「常驻授权只能在运行本应用的设备上设置」并让请求保持待答，人仍可仅此一次放行），没有可恢复的流；被风控拦下的理由让抽屉与卡片留着，不叠加失败提示                                             |
| `BatchHighRiskConfirmDialog.tsx`    | UI   | 批量审批高危破坏操作二次确认弹窗                                                                                                                                                                                                                                           |
| `PolymorphicApprovalCard.tsx`       | 核心 | 单条审批卡片入口（shell/MCP/视觉/`knowledge_patch` 等形态）：串联元信息条、评审正文、风险横幅、评论与决定按钮；单条 shell 调用可进入编辑视图，subagent 审批可「始终允许」，外部 Agent 的权限请求带着服务端提议的常驻规则（`ruleOffer`）时也有「始终允许」，先经 `ExternalAgentRuleDialog` 说明会放行什么、放行多久再以 `allow_always: true` 批准；不可逆破坏操作时嵌入确认横幅与执行后撤销卡，升级原因标签取自 `toolApproval.escalationReasons.*` |
| `polymorphic-card/`                 | 目录 | 卡片的组成部分：评审正文分发与各内容组件、风险标记派生、横幅、决定按钮、倒计时、shell 编辑与「始终允许」的状态 Hook，详见 [polymorphic-card/_ARCH.md](polymorphic-card/_ARCH.md)                                                                                           |
| `DestructiveConfirmationBanner.tsx` | UI   | 不可逆破坏操作确认横幅：展示影响范围、涉及目标与快照状态，输入 `CONFIRM` 后才经 `onConfirmationChange` 放行批准；文案取自 `toolApproval.irreversibleDestructive`（`__tests__/DestructiveConfirmationBanner.test.tsx`）                                                     |
| `DestructiveUndoCard.tsx`           | UI   | 破坏操作执行后的撤销卡：10 分钟倒计时内可经 `POST /api/v1/approvals/{id}/rollback` 回滚到快照，回滚成功后显示完成态，超时后隐藏；文案取自 `toolApproval.destructiveUndo`（`__tests__/DestructiveUndoCard.test.tsx`）                                                       |
| `OutboundDraftApprovalBody.tsx`     | UI   | 渠道回复审核（`outbound_draft`）卡片主体：对方来信、待发回复及其附件、渠道/收件人                                                                                                                                                                                          |
| `HighRiskEvidenceScreenshot.tsx`    | UI   | 高危 UI 动作证据截图卡（百分比定位红色圆圈标注目标，响应式、桌面/浏览器双通道）                                                                                                                                                                                            |
| `CompactFileWriteApprovalRow.tsx`   | UI   | Subagent 本地文件写 compact 行 + 折叠 Monaco 预览                                                                                                                                                                                                                          |
| `SaveSkillApprovalPreview.tsx`      | UI   | save_skill / skill_manage save 审批 bundle 预览（#8）                                                                                                                                                                                                                      |
| `MaskedCredentialInputCard.tsx`     | UI   | 命令审批卡内的一次性密码/密钥录入表单（受控：暂存状态由 `useStagedCredentials` 持有；倒计时、受保护变量名预检、可撤回；仅 `SingleApprovalCard` 的 bash 命令入口使用）                                                                                                      |
| `ApprovalScopeNoteLine.tsx`         | UI   | `resolveScopeNote` 单行展示（Drawer / CLI 审批）                                                                                                                                                                                                                           |
| `PtcHintBadges.tsx`                 | UI   | 一个工具的风险徽章：MCP 工具提供方声明的 destructive/open-world（标为「声明」，只提示更小心；自称只读不出徽章，卡片在决策点不拿未经验证的自述劝人放心）与宿主自己判断的「可能涉及付款」（`spends`，措辞不带「声明」）；审批卡标题行与 `PtcTraceSummary` 的每个工具行共用（`__tests__/PtcHintBadges.test.tsx`）                                                                                               |
| `PtcTraceSummary.tsx`               | UI   | 多工具脚本审批卡的折叠概览（`ApprovalDetails` 在理由之后渲染）：收起时一行读完「调用 N 个工具（共 M 次）」，最高风险是付款时在这一行亮出并给卡片描边，清单不完整时标「清单不完整」；展开按 harness 给的顺序（最危险的在前）逐个列工具：服务器名按用户给连接器起的名字、调用次数（没有直接调用点时写「未直接调用」）、风险徽章与点名的文件，没列出的工具有计数与「读脚本本身」的提示；概览只是运行前照脚本文本读出的预览，不代替服务端逐个调用的判断；折叠根、概览行、每个工具行的名称、服务器与调用次数带 `ptc-trace*` 测试标识，供 Chrome E2E 读取（`__tests__/PtcTraceSummary.test.tsx`） |
| `__tests__/`                        | 测试 | 组件级测试                                                                                                                                                                                                                                                                 |

## 依赖

- `@/lib/approval/*` — 见 [lib/approval/_ARCH.md](../../lib/approval/_ARCH.md)
- `@/hooks/approval/useToolApprovalResolve.ts` 等
- `@/store` 审批队列

## 与 lib/approval 边界

- **本目录**：React 组件与交互
- **lib/approval**：纯函数、resume 构建、visual 解析
