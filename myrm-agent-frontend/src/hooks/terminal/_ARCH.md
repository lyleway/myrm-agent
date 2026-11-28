# hooks/terminal/

真实终端的会话生命周期与连接。REST 与流地址在 `@/services/terminal`，屏幕在 [`components/features/terminal/`](../../components/features/terminal/_ARCH.md)。服务端把终端保活在无客户端的时候，所以这里的 hook 都按「终端比视图活得久」设计：视图离开只脱离，要不要结束由使用方的明确动作决定。

## 设计要点

- **连接**：`useTerminalConnection` 挂到一个终端的流，掉线（网络、笔记本休眠、读得太慢被服务端切断）后指数退避重新挂载（500 ms 起，封顶 8 s，最多 8 次，约四十秒），浏览器恢复在线时立即再试；挂载后服务端回放屏幕，所以每次挂载前先清屏。终端已不存在（4404）、此连接不提供终端（4403）、协议错误（1007）是终局，不重试。输入只在已挂载时发送——断线期间的按键事后重放会运行用户没看见的东西。进入已处于的状态不触发渲染，也不重复通知父组件。
- **可用性**：`useTerminalAvailability` 问服务端此连接是否提供终端；问不到按「不提供」处理——回退用的命令控制台总能用，起不来的终端不行。对话框之类只在打开时需要答案的使用方传 `enabled`，关着的不发请求。
- **工作台的 shell**：`useShellTerminalSession` 先找本对话仍在运行的最近一个 shell 接上，没有才按视图尺寸开新的（首次尺寸上报前不开）；为一个已被离开的视图开出来的终端立即结束，所以匆匆看一眼页签不会留下东西。`chatId` 在 hook 的生命周期内不变（工作台按对话重新挂载）。
- **登录终端**：`useLoginTerminalSession` 为一次登录开终端，不保留——离开界面（或重来）就结束，登录 CLI 不会无人值守地等一个没人输入的验证码；浏览器与服务端不在同一台机器时请求「远程」登录方式。
- **失败用语**：`useTerminalFailureText` 把失败种类翻成用户语言，服务端原文从不展示。

## 文件

| 文件                         | 职责                                                                                       |
| ---------------------------- | ------------------------------------------------------------------------------------------ |
| `useTerminalConnection.ts`   | 挂到终端的流：状态机、退避重连、清屏回放、输入与尺寸的发送；套接字与重试在文件内的 `openStream`（普通函数）里，hook 只把一条流接到一次渲染 |
| `useTerminalAvailability.ts` | 此连接是否提供终端（loading / available / unavailable 与原因）                             |
| `useShellTerminalSession.ts` | 工作台 shell 的找到、开启、重开与结束                                                      |
| `useLoginTerminalSession.ts` | 登录终端的开启、重来与离开时结束                                                           |
| `useTerminalFailureText.ts`  | 失败种类到用户语言句子                                                                     |
| `__tests__/`                 | 单元测试（假 WebSocket、假时钟，服务层以模块替身隔离）                                     |

## 依赖

- `@/services/terminal`（REST、流地址、关闭码、失败分类）
- `@/test-utils/fakeWebSocket`（仅测试）
