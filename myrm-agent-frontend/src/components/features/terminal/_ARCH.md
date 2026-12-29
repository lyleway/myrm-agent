# components/features/terminal/

真实终端的屏幕与键盘：把服务端上的一个终端（工作台里对话自己的 shell、设置里某个智能体 CLI 的官方登录）接到浏览器里的终端模拟器上。终端会话的创建、列出、结束在 `@/services/terminal` 与 `@/hooks/terminal/`，本目录只负责屏幕与按键。两处使用方：工作台终端页签（`workbench/tabs/ShellTerminalPanel`）与外部智能体登录对话框（`settings/sections/integration/ExternalAgentLoginTerminal`）。

## 设计要点

- **进程在服务端，视图只是一扇窗**：卸载视图只脱离、不结束进程；每次挂上都先清屏再由服务端回放屏幕，所以断线重连、切页签再回来看到的是同一个终端。
- **模拟器按需加载**：`LazyTerminalView` 是唯一入口（`@/lib/dynamic`，`ssr: false`），模拟器几百 KB 且只在浏览器里绘制，不进宿主页面的主 chunk；`TerminalView` 不得被直接引用。
- **终端按视图的尺寸开**：视图首次适配后上报尺寸，宿主据此创建终端，之后每次尺寸变化同步给服务端；容器尺寸变化、网页字体到达、主题切换都会触发重新适配。
- **颜色取自应用主题**：`terminalTheme.ts` 读 `--card` / `--foreground` / `--primary` 三个变量，探测元素用 `var(--x, transparent)`，变量未设置时落到明暗两套默认值，而不是继承文字颜色；调色板按浅色 / 深色各一套，对比度有测试守住（七个常规色 ≥ 4.5:1，其余除黑色外 ≥ 3:1）。主题切换时只在颜色真的变了才整屏重绘。
- **终端输出不可信**：终端里打印的链接走 `requestUntrustedLink`，和应用里的其他不可信链接一样先询问。
- **Ctrl+C 两用**：有选中文字时复制，否则照常是中断；Cmd+C 留给浏览器；页面没有剪贴板权限时一律是中断。
- **触屏辅助键**：只在粗指针设备上显示（Esc、Tab、Ctrl+C、Ctrl+D、方向键）；按下不抢走模拟器的焦点，否则软键盘会收起；方向键的序列随程序是否切到应用光标模式而变。
- **连接状态只用一个胶囊说话**：`TerminalStatusBanner` 浮在屏幕上方、不占行，只在连接中、重连中、进程结束、永久关闭时出现；只有「重试次数用尽」给出重试按钮。

## 文件

| 文件                       | 职责                                                                                                                                     |
| -------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `LazyTerminalView.tsx`     | 唯一入口：按需加载 `TerminalView`，加载中显示居中的转圈                                                                                  |
| `TerminalView.tsx`         | 终端视图：创建一次模拟器（适配、链接、主题、复制、尺寸上报），经 `useTerminalConnection` 挂到服务端终端；`focusOnMount` 让它一出现就取得键盘焦点；对外暴露 `focus` / `getSelection` |
| `TerminalStatusBanner.tsx` | 连接状态胶囊（连接中 / 重连中 / 已结束与退出码 / 永久关闭的原因），用户语言                                                              |
| `TerminalHelperKeys.tsx`   | 触屏辅助键行（按下不夺焦点）                                                                                                             |
| `TerminalOverlay.tsx`      | 屏幕上的居中提示：忙碌、标题、说明、一个动作；底下的屏幕保持原尺寸，仍可测量                                                             |
| `terminalKeys.ts`          | 辅助键表与按键序列（方向键随应用光标模式变化）                                                                                           |
| `terminalTheme.ts`         | 从应用主题变量生成终端配色：颜色解析（十六进制、rgb()、color(srgb)；全透明视为未设置）、明暗两套调色板与基色、读取宿主主题、监听主题变化（颜色真的变了才回调）             |
| `__tests__/`               | 单元测试；`xtermFakes.ts` 是模拟器与 ResizeObserver 的替身（jsdom 没有排版）                                                              |
