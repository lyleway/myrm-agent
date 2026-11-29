# mobile/

## 架构概述

移动端 Command Center 交互层：专为移动触控与窄屏场景优化的命令中心视图、审批控制、长按确认、操作 Sheet、以及指挥条输入面（多行草稿 + 语音先校对后下发 + 提示词历史漫游）。

## 边界

指挥条只负责**接收与确认用户意图**（短指令原地直达）；长文写作职责归属主 Chat 的完整 composer，由常驻「查看完整对话」入口承接。刻意不在此处堆叠全屏编辑器、模板体系或工具栏，避免与 `MessageInput` 形成第二套输入实现而漂移。

## 文件清单

| 文件                                                    | 地位      | 职责                                                                                                                                                                                                                                                                              | I/O/P |
| ------------------------------------------------------- | --------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----- |
| `MobileStatusBoard.tsx`                                 | 核心      | 移动端 Command Center 壳层（审批/预览/进度 + Co-Pilot chip/Advisor；常驻「查看完整对话」→ 主 Chat 复用 QuoteToolbar 划词）；指令未被接收（运行中无可接收的轮次、服务端忙碌）时 toast 提示并交还文本；服务端自启回合（后台任务完成后的唤醒）运行时同样显示「停止任务」；会话历史载入期间没有回合可停，不显示「停止任务」（`useTurnStoppable`）             | ✅    |
| `MobileQuickCommandComposer.tsx`                        | 核心      | 指挥条输入面：受限多行 TextareaAutosize（回车沿用原生换行，提交只走常驻发送按钮）、chatId 隔离草稿持久化、语音转写先入草稿再确认下发、领域热词偏置、历史漫游单键向旧回溯并交还草稿、`/ask` `/side` 旁路问答路由、未被接收的指令回填输入框（用户已开始写新内容或已切会话时不覆盖） | ✅    |
| `MobileQuickControlAccessoryToolbar.tsx`                | 组件      | 移动端软键盘上方高频控制辅助栏：历史漫游、剪贴板无损粘贴、一键呼出顾问面板、一键清空                                                                                                                                                                                              | ✅    |
| `useMobilePromptHistory.ts`                             | 核心 Hook | 移动端会话隔离提示词历史漫游状态机：LRU 历史栈 + 单向向旧回溯游标（草稿由 `MobileQuickCommandComposer` 自身状态与持久化承担）                                                                                                                                                     | ✅    |
| `HoldToApproveButton.tsx`                               | 组件      | 移动端高危审批长按确认按钮（700ms 动态环形进度条与触觉振动反馈防误触）                                                                                                                                                                                                            | ✅    |
| `MobileActionSheet.tsx`                                 | 组件      | 移动端底部动作 Sheet（`useMobileSheetEntries` 驱动）                                                                                                                                                                                                                              | ✅    |
| `MobilePushDiscoveryBanner.tsx`                         | 组件      | 移动端 Web Push 发现与一键授权引导横幅（PWA 离线任务与审批通知）                                                                                                                                                                                                                  | ✅    |
| `MobileStatusApprovalsSection.tsx`                      | 组件      | 移动端待审批队列区块                                                                                                                                                                                                                                                              | ✅    |
| `MobileStatusLivePreview.tsx`                           | 组件      | 浏览器/桌面 Live Preview 与 Lightbox 查看器                                                                                                                                                                                                                                       | ✅    |
| `MobileStatusMessageBody.tsx`                           | 组件      | 进度/验证/思考/结果/Artifact 交付物列表与 Plan 步骤                                                                                                                                                                                                                               | ✅    |
| `useMobileSheetEntries.tsx`                             | 辅助 Hook | 移动端动作 Sheet 条目定义与路由分发；分支入口请求静默，失败（含请求抛错）由它用用户语言提示                                                                                                                                                                                                                                               | ✅    |
| `__tests__/MobileQuickCommandComposer.test.tsx`         | 测试      | 指挥条输入面回归：多行草稿、语音转写入草稿、跨会话草稿隔离与历史漫游、`/ask` `/side` 路由、录音预览限宽、未被接收的指令回填                                                                                                                                                       | ✅    |
| `__tests__/MobileQuickControlAccessoryToolbar.test.tsx` | 测试      | 辅助栏回归：历史漫游游标、剪贴板多行粘贴、顾问呼出与清空                                                                                                                                                                                                                          | ✅    |
| `__tests__/useMobilePromptHistory.test.ts`              | 测试      | 提示词历史状态机回归：LRU 上限、会话隔离、草稿交还与空串不入栈                                                                                                                                                                                                                    | ✅    |
| `__tests__/useMobileSheetEntries.fork.test.tsx`         | 测试      | 分支入口：出现条件（有对话、有消息、无回复进行中）、从最后一条消息派生并打开新窗格、请求失败与应答里没有新对话时的失败提示                                                                                                                         |
| `__tests__/MobilePushDiscoveryBanner.test.tsx`          | 测试      | Web Push 发现横幅回归：授权引导与已授权态                                                                                                                                                                                                                                         | ✅    |

## 依赖

- `@/store/*`（会话与 Agent 状态）
- `@/components/dev/localDevHost::isLocalDevHost`：`MobileStatusBoard` 的 E2E 钩子 `window.__MYRM_E2E_MOBILE_CC__` 只在非生产构建的本地开发主机上挂
- `@/services/*`（实时通信与接口交互）
- `@/hooks/shared/useDraftPersistence`（与桌面 composer 共用的草稿持久化）
- `../speechKeyterms`（桌面与移动端共用的 STT 热词提取）
- `lucide-react`（统一语义图标）
- 父模块 [`../_ARCH.md`](../_ARCH.md)
