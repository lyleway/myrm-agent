# ui/settings 模块架构

[INPUT]
- `MyrmViewModel` 设备名册、外观/语言偏好、定时计划与诊断快照

[OUTPUT]
- `SettingsSheet`、`DiagnosticsScreen`、`SchedulesSheet`

[POS]
Android 端设置、二级连接诊断与按需定时计划页；工程诊断术语严格收口于白名单文件 `DiagnosticsScreen.kt`。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `SettingsSheet.kt` | 扫码添加、已连电脑切换、浅/深/跟随系统与中英切换、诊断页入口、关于版本号与断开确认 |
| `DiagnosticsScreen.kt` | 二级连接诊断页（门禁白名单）：通道、会话状态、安全核对码与手动链接检查 |
| `SchedulesSheet.kt` | 按需拉取定时计划；远程受限（401/403）显示温和只读回电脑引导 |
