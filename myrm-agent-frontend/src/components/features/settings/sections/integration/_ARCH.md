# settings/sections/integration 模块架构

## 架构概述

设置页「集成」域 Section 组件：凭证、外部 Agent 连接、浏览器扩展桥、集成目录与通信渠道容器。`CommunicationSection` 以 Tab 聚合 `channels/` 子目录。

## 文件清单

| 文件                                                         | 地位                                                                           | 职责                                          | I/O/P |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------ | --------------------------------------------- | ----- |
| `ConnectSection.tsx`                                         | 核心                                                                           | Connect Wizard                                | ✅    |
| `ExtensionBridgeSection.tsx`                                 | 核心                                                                           | 浏览器扩展桥 UI                               | ✅    |
| `extension/ExtensionClipAgentField.tsx`                      | 组件                                                                           | Wiki 剪藏目标 Agent 下拉                      | ✅    |
| `extension/`                                                 | 子模块                                                                         | 见 [`extension/_ARCH.md`](extension/_ARCH.md) | ✅    |
| `CredentialsSection.tsx`                                     | re-export                                                                      | 凭证管理                                      | —     |
| `credentials/`                                               | Vault / 文件 / OAuth 凭证子模块 · [credentials/_ARCH.md](credentials/_ARCH.md) |
| `ExternalAgentsConfig.tsx`                                   | 外部 Agent 列表：启停、删除、持久化（`externalAgents` 配置键；已存列表读到（`useStoredConfig`）之前只显示加载骨架、不能新增，避免把未读到的已存 Agent 覆盖）；保存前校验名称、命令与环境变量；命令恰好是已知 Agent 时，图标与保存的类型取服务端目录（`useExternalAgentCatalog`）里该 Agent 的契约通道；部署不运行的 Agent 不能启用、不能保存，列表上方说明原因；读取命名账号（`useExternalAgentAccounts`），把每行 Agent 所用账号及服务端报告的该账号登录态交给单行控件；账号被删除时，从所有以它运行的 Agent 上摘掉 |
| `ExternalAgentForm.tsx`                                      | 外部 Agent 编辑表单（预设来自服务端目录，只给部署运行的那些；类型、命令、权限、鉴权方式、环境变量、测试）；已知 Agent 的类型只读显示并附一句说明；托管部署只给 API 密钥一个选项并换成对应说明；权限说明随命令与生效的类型变化（会询问 / 只能读取 / 无法限制；契约之外的 ACP 命令要求填「会先询问的模式」，没填就说明「先询问」会拒绝运行它，填了就说明会话会被切到该模式）；契约之外的 ACP 命令多一个「会先询问的模式」输入（已知 Agent 与其它类型不出现，`askMode`）；已知 Agent 走订阅登录时给出账号选择；每个 Agent 一个「让它使用我的记忆」开关（默认关，旁边写明给出的是什么、只读、读到的内容会发给该 Agent 背后的服务商）|
| `ExternalAgentAccountField.tsx`                              | 账号选择：本机默认登录、该 Agent 的命名账号、新建；新建先在服务端建好再选中（重名与格式错误就地说明），删除先确认，服务端会先退掉该账号的登录、退不掉就保留账号并说明原因，已不存在的账号按已删除处理；设置同步来的、本机尚未建过的账号名保持可选 |
| `useExternalAgentAccounts.ts`                                | 读取服务端的命名账号及其登录态；读取失败时保留上一份列表，不阻塞设置页 |
| `useExternalAgentCatalog.ts`                                 | 读取服务端的已知 Agent 目录（名称、默认名、描述、契约通道、是否只在受信任文件夹里才连 MCP、部署是否运行）；目录是静态契约，立即返回，不等安装与登录探测；读取失败时保持为空，设置页照常可用，只是没有预设、不认已知命令 |
| `ExternalAgentEnvEditor.tsx`                                 | 环境变量逐行编辑：值默认掩码、可显示；行内提示名称缺失/非法/重复；随鉴权方式给出说明          |
| `externalAgentModel.ts`                                      | 纯规则（已知 Agent 清单一律由调用方传入服务端目录，本文件不存任何 Agent 名单）：预设与 `availablePresets`（部署运行的那些）、权限模式（只有 `safe` 与 `allow_all`，其余取值一律归为 `safe`）与权限说明 `permissionHintKey`（Claude Code、已知的 ACP Agent 与走 app server 的 Codex 会逐条询问；契约之外的 ACP 命令要用户声明会先询问的模式（`needsAskMode`），声明了才会询问；未知的命令行命令没有可设的参数）、`autonomyLimit`（完全自主对一个 Agent 意味着什么：ACP Agent 的每个请求被自动批准，app server 的 Codex 仍在自己的工作区范围内、超出即失败，已知的命令行 Agent 没有我们设的限制；无法限制的命令返回 null；设置页之外，看板新增任务表单也用它决定是否提供这个选择）、`knownBackendOfCommand`（命令恰好是哪个已知 Agent，认可执行文件名本身）、`isValidAccountName`（与服务端同一条账号名规则）、`accountBackend`（账号只对已知 Agent 的订阅登录有意义）、`detachAccount`（账号删除后摘掉所有以它运行的 Agent 的账号）与 `contractTransport`（该 Agent 的契约通道，取自服务端目录）、预设（Gemini、Qwen 为 ACP、Codex 为 app server，都不带参数）、`toDraft`/`cleanAgent`（环境变量 ↔ 编辑行；部署不允许订阅登录时存为 API 密钥；契约通道优先于已存的值；账号只留在能选账号的 Agent 上；`askMode` 只留在需要它的契约之外的 ACP 命令上；`shareMemory` 只存显式的 `true`，关掉就从配置里去掉）、`effectiveAuthMode`、`envRowProblems` |
| `ExternalAgentAuthControls.tsx`                              | 外部 Agent 单行控件：部署不运行的 Agent 没有安装与登录入口，只标明「此部署不可用」，遗留的登录仍可退出；CLI 缺失时给出安装入口（服务端能代装时打开安装对话框；不能代装的主机，如 Windows，打开手动安装对话框，给出该 Agent 的 npm 安装命令），已安装时给出登录状态徽标（取 CLI 自述的登录态）与登录 / 退出登录，登录一律打开终端登录对话框；以命名账号运行的 Agent 显示账号名，徽标取该账号自己的登录态，登录与退出登录都落在该账号上；退出登录以 CLI 自报的登录态为准，仍有登录就如实说没退成；安装对话框常驻挂载，状态翻转为已安装也不打断成功提示 |
| `ExternalAgentManualInstallDialog.tsx` | 手动安装对话框：服务端不能代装的主机上，显示该 Agent 的 npm 安装命令（`ExternalAgentCommandBox`，可一键复制）与步骤（装 Node.js、在本机终端运行、回来重新检测）；「重新检测」让页面重新读取状态再关闭，装好的 CLI 随即被认出 |
| `ExternalAgentCommandBox.tsx` | 命令块：等宽显示一条要贴进终端的命令，带一键复制与已复制反馈（登录命令与手动安装命令共用） |
| `ExternalAgentInstallDialog.tsx`                             | 安装对话框：打开即安装并流式显示安装日志；成功即刷新状态再自行关闭；失败可重试；取消 / 关闭 / 卸载都会中止请求，服务端随之停掉 npm |
| `ExternalAgentTerminalLoginDialog.tsx` | 终端登录对话框（四个 CLI 的登录都在这里）：此连接提供终端时，登录在对话框里的终端中运行（`ExternalAgentLoginTerminal`，宽对话框，Escape 留给终端里的程序、只能用按钮关闭），用户也可改用自己的终端，此时按其所在的 shell 展示服务端给的、该账号专属的官方登录命令并可一键复制（浏览器与 CLI 不在同一台机器时给的是在任何浏览器上都能完成的那一种，如 Codex 的设备码登录）（`ExternalAgentLoginCommand`，默认取服务端报告的 `defaultShell`，只列能拼出该命令的 shell）；此连接不提供终端时直接是命令形态，没有切换入口；弹窗打开期间每隔几秒自行重新检测，终端里的程序退出时立即检测一次，也可手动重新检测，CLI 自述已登录就提示成功、刷新状态并自行关闭；关闭对话框即结束其中的终端，再次打开仍从对话框里的终端开始；命名账号在 PowerShell / cmd 里提示该窗口此后仍作用于这个账号；取不到命令（如 CLI 没装）如实说明并可重试；宿主不经手凭据 |
| `ExternalAgentLoginTerminal.tsx` | 对话框里的登录终端：为该智能体与账号开登录终端（`useLoginTerminalSession`）、接上终端视图、打开中 / 失败时在屏幕上说明（失败可重试）；终端里的程序退出时通知上层去检测登录结果，并给出「重新登录」；终端的生命期等于本视图 |
| `ExternalAgentLoginCommand.tsx` | 自己终端形态的展示件：shell 切换、命令块（`ExternalAgentCommandBox`）、步骤说明、窗口持续生效的提示（纯展示，状态在对话框） |
| `OpenAIApiSection.tsx`                                       | Agent API 设置（OpenAI 兼容端点，仅 Agent 执行）                               |
| `CommunicationSection.tsx`                                   | 渠道 Tab 容器（聚合 `channels/`）                                              |
| `integrations/`                                              | Integration Catalog、Lifecycle Webhooks、连接对话框、记忆绑定                  |
| `channels/`                                                  | 各 IM 渠道配置卡片与路由                                                       | [channels/_ARCH.md](channels/_ARCH.md)        |

## 路由 SSOT（Settings Tab）

`extensionBridge` / `connect` 等 Tab 须在三处登记，缺一即 404、编译报错或被 i18n 校验拦截：

| 登记点                                                                      | 文件                                                                        |
| --------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| Tab id `SETTINGS_TABS`（page、Layout、Menu、脏状态 store 共读，缺失即 404） | `settingsRoutes.ts`                                                         |
| 布局 `SECTION_COMPONENTS`（对 `SettingsTab` 穷尽，缺失即编译报错）          | `SettingsLayout.tsx`                                                        |
| 侧栏 `SettingsMenu` + `locales/*` 的 `metadata.settingsTabs` / `settings.menu` | `SettingsMenu.tsx` · `scripts/verify-i18n.mjs`（从 `settingsRoutes.ts` 读取） |

## SettingsMenu 映射（integration 组）

| Tab id                                  | 组件                                        |
| --------------------------------------- | ------------------------------------------- |
| `connect`                               | `ConnectSection`                            |
| `extensionBridge`                       | `ExtensionBridgeSection`                    |
| `integrationCatalog`                    | `integrations/IntegrationCatalogSection`    |
| `channels` / `channelRouting` / `voice` | `CommunicationSection`（Tauri：`channels`） |
| `openaiApi`                             | `OpenAIApiSection`                          |

`CredentialsSection` 由 `credentials` Tab 路由；`ExternalAgentsConfig` 嵌入 `system/DeveloperSection`。

## 依赖

- `@/hooks/extension/useExtensionWebUiOriginSeed` — App mount 写入 clip `web_ui_origin`
- `@/services/connect` — Connect Wizard REST
- `@/services/extension` — 扩展桥 REST
- `@/services/channels` — 渠道配置
- `../SettingsSection.tsx`
- 父模块 [sections/_ARCH.md](../_ARCH.md)
