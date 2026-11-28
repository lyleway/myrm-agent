# components/features/workbench/tabs/

多标签辅助工作台（`../MultiTabWorkbench.tsx`）的两个页签，都作用于当前会话的工作区：文件页从 `useChatStore.workspaceDir` 取工作区目录，终端的 `chatId` 由外壳传入。文件页的数据来自 `workspace-browser`；终端页签由服务端决定形态——提供终端时是真实 shell（会话与流在 `@/hooks/terminal/`，屏幕在 [`components/features/terminal/`](../../terminal/_ARCH.md)），否则是命令控制台（命令执行来自 `@/services/workbench`，历史来自 `@/store/useWorkbenchStore`）。外壳切到终端页签时只隐藏文件页、不卸载它，终端页签按需挂载。测试在上级 `../__tests__/`。

| 文件                        | 职责                                                                                                                                                                                                         |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `WorkbenchFiles.tsx`        | 会话工作区文件页：复用 `workspace-browser` 的目录树（`useWorkspaceFiles`）与文件预览；搜索框输入后在目录树上盖一层服务端文件名搜索结果，点击结果直接预览；挂载时若有保留的未保存文字，重新打开最近编辑的文件 |
| `useWorkspaceFileSearch.ts` | 文件页搜索 Hook：防抖后调用 `searchWorkspaceFiles` 搜整个工作区（不受目录树已加载层数限制），只采纳最新一次查询的结果，新查询进行时暂留上一批结果                                                            |
| `WorkbenchTerminal.tsx`     | 终端页签的选择：问服务端此连接是否提供终端（`useTerminalAvailability`），提供则 `ShellTerminalPanel`，否则 `CommandConsole`；回答前只显示转圈                                                               |
| `ShellTerminalPanel.tsx`    | 对话自己的真实 shell：`useShellTerminalSession` 找到或开启、`LazyTerminalView` 显示；空态、开启中、失败（可重试）的屏幕说明；结束终端、shell 退出后「新建终端」；把选中的输出围栏后追加到聊天输入框        |
| `CommandConsole.tsx`        | 命令控制台（不提供终端时）：命令历史、在会话工作区执行命令（`executeTerminalCommand`，静默请求）、把输出追加到聊天输入框、请求失败以用户语言入史                                                             |
| `terminalOutput.ts`         | 终端纯函数：`buildTerminalSnippet`（命令与输出）、`buildSelectionSnippet`（选中的文字；二者围栏随内容自适应、只留末尾）、`appendToComposer`、`classifyTerminalFailure`（命令请求按 HTTP 状态与超时错误分类） |
