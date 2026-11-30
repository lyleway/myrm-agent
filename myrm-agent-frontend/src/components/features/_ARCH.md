# features/

## 架构概述

按产品域划分的客户端 UI：对话、设置、记忆、看板、技能等。页面 (`src/app/*`) 保持薄壳，主要逻辑在本目录子模块中。

## 子模块（目录）

| 目录                                          | 职责                                                                                                                      | 文档                                                                              |
| --------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| `app-shell/`                                  | 启动屏、认证/PWA 初始化器、全局对话框                                                                                     | [_ARCH.md](app-shell/_ARCH.md)                                                    |
| `chat-window/`                                | 主对话窗口、审批、Agent 配置、子代理与 Goal 控制面                                                                        | [_ARCH.md](chat-window/_ARCH.md)                                                  |
| `message-box/`                                | 消息渲染与进度                                                                                                            | [_ARCH.md](message-box/_ARCH.md)                                                  |
| `sidebar/`                                    | 会话侧栏                                                                                                                  | [_ARCH.md](sidebar/_ARCH.md)                                                      |
| `settings/`                                   | 设置页各 Section（含 Settings→通信→渠道 Provider 配置卡）                                                                 | [_ARCH.md](settings/_ARCH.md)                                                     |
| `memory/`                                     | 记忆中心                                                                                                                  | [_ARCH.md](memory/_ARCH.md)                                                       |
| `instance-archive/`                           | 整实例备份与恢复（导出、定时自动备份、导入向导、首次启动入口、撤销、重启提示、全局结果通知）                              | [_ARCH.md](instance-archive/_ARCH.md)                                             |
| `skills/`                                     | 技能管理、进化审核 Dashboard                                                                                              | [_ARCH.md](skills/_ARCH.md)                                                       |
| `plugins/`                                    | Agent Plugins 1.0.0 导入向导 + 专家导出                                                                                   | [_ARCH.md](plugins/_ARCH.md)                                                      |
| `redaction/`                                  | 导出前脱敏复核（技能导出与专家导出共用）                                                                                  | [_ARCH.md](redaction/_ARCH.md)                                                    |
| `kanban/`                                     | 看板                                                                                                                      | [_ARCH.md](kanban/_ARCH.md)                                                       |
| `projects/`                                   | 项目域仪表盘（Kanban/Cron/Artifacts 入口聚合）                                                                            | [_ARCH.md](projects/_ARCH.md)                                                     |
| `project-workspace/`                          | Project 级同步目录绑定 UI（Mount Wizard）                                                                                 | [_ARCH.md](project-workspace/_ARCH.md)                                            |
| `health/`                                     | System Doctor                                                                                                             | [_ARCH.md](health/_ARCH.md)                                                       |
| `onboarding/`                                 | 云沙箱首次启动向导（迁移 + 工具连接 + 首检 + 路由/守卫 + 选肤）                                                           | [_ARCH.md](onboarding/_ARCH.md)                                                   |
| `workspace/`                                  | 工作区与文件树                                                                                                            | [_ARCH.md](workspace/_ARCH.md)                                                    |
| `cron/`                                       | 定时任务 UI                                                                                                               | [_ARCH.md](cron/_ARCH.md)                                                         |
| `artifacts/`                                  | 工件与部署                                                                                                                | [_ARCH.md](artifacts/_ARCH.md)                                                    |
| `app-host/`                                   | 已安装应用的宿主页：逐项权限询问、最近活动、应用列表与打开入口                                                            | [_ARCH.md](app-host/_ARCH.md)                                                     |
| `companion/`                                  | 桌宠伴侣                                                                                                                  | [_ARCH.md](companion/_ARCH.md)                                                    |
| `copilot/`                                    | Lean Co-Pilot：Run Observer + Session Advisor（旁路只读问答）                                                             | [_ARCH.md](copilot/_ARCH.md)                                                      |
| `e2ee/`                                       | E2EE 安全状态 badge + Popover 面板                                                                                        | [_ARCH.md](e2ee/_ARCH.md)                                                         |
| `mobile/`                                     | Mobile Session Hub + 远程 HITL StatusBoard（`/mobile` 路由）                                                              | [_ARCH.md](mobile/_ARCH.md)                                                       |
| `browser-inspector/`                          | 浏览器检查器                                                                                                              | [_ARCH.md](browser-inspector/_ARCH.md)                                            |
| `desktop-inspector/`                          | 桌面检查器                                                                                                                | [_ARCH.md](desktop-inspector/_ARCH.md)                                            |
| `image-editor/`                               | 图片标注编辑器（Canvas API）                                                                                              | [_ARCH.md](image-editor/_ARCH.md)                                                 |
| `workspace-browser/`                          | 工作区内嵌文件浏览器与预览                                                                                                | [_ARCH.md](workspace-browser/_ARCH.md)                                            |
| `background-tasks/`                           | 后台任务面板                                                                                                              | [_ARCH.md](background-tasks/_ARCH.md)                                             |
| `browser-recording/`                          | 浏览器录制回放                                                                                                            | [_ARCH.md](browser-recording/_ARCH.md)                                            |
| `files/`                                      | 文件展示层共享组件（文件类型图标）                                                                                        | —                                                                                 |
| `checkpoint/`                                 | 会话检查点 UI                                                                                                             | [_ARCH.md](checkpoint/_ARCH.md)                                                   |
| `eval-lab/`                                   | 评测实验室                                                                                                                | [_ARCH.md](eval-lab/_ARCH.md)                                                     |
| `growth/`                                     | Growth 草稿与推广                                                                                                         | [_ARCH.md](growth/_ARCH.md)                                                       |
| `icons/`                                      | 功能域专用图标（非 Lucide 通用集）                                                                                        | [_ARCH.md](icons/_ARCH.md)                                                        |
| `image-gen/`                                  | 图片生成 UI                                                                                                               | [_ARCH.md](image-gen/_ARCH.md)                                                    |
| `markdown-render-tools/`                      | Markdown 渲染扩展（Mermaid、代码块等）                                                                                    | [_ARCH.md](markdown-render-tools/_ARCH.md)                                        |
| `message-actions/` / `message-input-actions/` | 消息操作与输入区动作                                                                                                      | [_ARCH.md](message-actions/_ARCH.md) · [_ARCH.md](message-input-actions/_ARCH.md) |
| `notifications/`                              | 通知中心                                                                                                                  | [_ARCH.md](notifications/_ARCH.md)                                                |
| `task-card/`                                  | 任务卡片组件                                                                                                              | [_ARCH.md](task-card/_ARCH.md)                                                    |
| `theme/`                                      | Theme Engine v2（预设、壁纸、Compiler runtime）                                                                           | [_ARCH.md](theme/_ARCH.md)                                                        |
| `theme-studio/`                               | Theme Studio：四步向导创建 ThemeProfileRecipe + 预览/导出 .myrmtheme                                                      | [_ARCH.md](theme-studio/_ARCH.md)                                                 |
| `voice/`                                      | 语音输入/会话 UI                                                                                                          | [_ARCH.md](voice/_ARCH.md)                                                        |
| `file-preview/`                               | 通用文件预览                                                                                                              | [_ARCH.md](file-preview/_ARCH.md)                                                 |
| `research/`                                   | Research 三栏研究工作台（资料池 + Chat + 工件输出）                                                                       | [_ARCH.md](research/_ARCH.md)                                                     |
| `runs/`                                       | Unified Runs Hub 聚合运行历史                                                                                             | [_ARCH.md](runs/_ARCH.md)                                                         |
| `loadout/`                                    | Agent Loadout 摘要 + Team Assets Hub（组合现有 API/面板）                                                                 | [_ARCH.md](loadout/_ARCH.md)                                                      |
| `embeds/`                                     | 外链 URL 富媒体嵌入（provider 匹配 + consent + iframe）                                                                   | [_ARCH.md](embeds/_ARCH.md)                                                       |
| `presentation/`                               | 演示文稿（PPT）生成弹窗、幻灯片渲染与预览下载                                                                             | [_ARCH.md](presentation/_ARCH.md)                                                 |
| `task-inspector/`                             | 任务执行实时透视镜与技能调用时序可视化看板（步骤树、瀑布流、毫秒级耗时、插嘴打断）                                        | [_ARCH.md](task-inspector/_ARCH.md)                                               |
| `commands/`                                   | 情境感知型渐进式能力即时推荐、交互式快捷指令全景面板（“鼠标垫视图”）与智能微引导引擎                                      | [_ARCH.md](commands/_ARCH.md)                                                     |
| `canvas/`                                     | Canvas 画布文件严格沙箱隔离与交互式脚本动态鉴权体系（Strict CSP、iframe sandbox、出网审批门禁）                           | [_ARCH.md](canvas/_ARCH.md)                                                       |
| `batch-directory/`                            | 批量目录并行项目：列表页（统计、项目表、创建向导与目录选择器）与详情页（概览、范围、任务表、动作栏）及其数据 / 动作 hooks | [_ARCH.md](batch-directory/_ARCH.md)                                              |
| `terminal/` | 真实终端的屏幕与键盘（终端模拟器按需加载、主题取自应用变量、触屏辅助键、连接状态胶囊）；工作台终端页签与智能体登录对话框共用 | [_ARCH.md](terminal/_ARCH.md) |
| `session-worktrees/` | 会话的独立副本（git worktree）面板：每个仓库一张卡片，只给下一步（提交 → 推送 → 拉取请求）、改动逐文件查看、新副本的准备方式；工作台「副本」页签与 `/sandbox` 命令使用 | [_ARCH.md](session-worktrees/_ARCH.md) |

上表覆盖当前全部 feature 子目录。新增目录须同步本表并添加目录级 `_ARCH.md`。

## 依赖

- `@/components/primitives/*`
- `@/services/*`、`@/store/*`、`@/hooks/*`
