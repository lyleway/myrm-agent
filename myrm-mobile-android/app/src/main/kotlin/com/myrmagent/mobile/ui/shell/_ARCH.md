# ui/shell 模块架构

[INPUT]
- `MyrmViewModel` 宿主配对态、会话列表、审批计数与导航叠加层状态

[OUTPUT]
- `MyrmShell`：未配对欢迎页与已配对 `ModalNavigationDrawer` 主界面门控
- `OnboardingScreen`、`SidebarDrawer`

[POS]
Android 端顶层导航骨架，彻底替代旧 5-Tab 底部导航。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `MyrmShell.kt` | 以 `activeHost?.paired == true` 门控欢迎态 vs 主对话，托管原生 `ModalNavigationDrawer`、扫码/设置/诊断/计划叠加层与使用双语 `pairing.channel_*` 标签的深链确认弹窗 |
| `OnboardingScreen.kt` | 品牌青橙几何标欢迎页、3 步指引、暖橙扫码主按钮与折叠手动粘贴回退 |
| `SidebarDrawer.kt` | 高频 4 块侧栏抽屉：设备胶囊、动态「待你拍板」、精简「正在进行/最近对话」、定时计划与设置入口 |
