# Settings 模块架构

[POS]
iOS 端设置、二级连接诊断与按需定时计划层；诊断术语严格收口于门禁白名单文件 `ConnectionDiagnosticsView.swift`。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `SettingsSheetView.swift` | 扫码主入口、已连电脑切换、外观/语言切换、诊断入口、关于版本号与断开确认 |
| `ConnectionDiagnosticsView.swift` | 二级连接诊断页（门禁白名单）：通道、核对码、存储说明与手动链接排障 |
| `SchedulesSheetView.swift` | 按需拉取定时计划；远程 401/403 温和引导回电脑端查看 |
