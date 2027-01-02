# Shell 模块架构

[POS]
iOS 端顶层导航骨架，以「未配对品牌欢迎页 / 对话即主屏 + 左缘 24pt 85% 宽侧边抽屉（iPad 自动分栏）」彻底替代旧 5-Tab。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `RootShellView.swift` | 欢迎态门控、左缘滑动抽屉与 iPad 分栏，托管设置/定时计划/扫码/配对确认 Sheet |
| `OnboardingView.swift` | 品牌青橙几何标欢迎页、3 步轻指引、暖橙扫码主按钮与折叠手动粘贴 |
| `SidebarDrawerView.swift` | 高频 4 块侧栏：设备胶囊、动态「待你拍板」（含只读回电脑提示）、精简会话列表与底部入口 |
