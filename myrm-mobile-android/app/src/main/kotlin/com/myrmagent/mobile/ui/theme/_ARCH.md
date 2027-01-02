# ui/theme 模块架构

[INPUT]
- `shared/config/design_tokens.json` 亮/暗双色板、品牌渐变起止色与圆角阶梯（经 CI 静态对账）

[OUTPUT]
- `MyrmTheme` / `MyrmThemeTokens` / `AppearanceMode`：浅色暖纸白与深色暖炭黑双主题
- `MyrmIcons`：精绘极简 24dp 描边矢量图标集合（零 `material-icons-extended`）

[POS]
Android 端统一品牌设计令牌与轻图标层；不引入运行时 JSON 解析与重图标库。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `MyrmTheme.kt` | 亮/暗双色板、圆角常量、`AppearanceMode`（跟随系统/浅色/深色）与 `MaterialTheme` 注入 |
| `MyrmIcons.kt` | ~18 个手绘极简 `ImageVector` 路径（替代字母占位并避免 ~20 MB DEX 膨胀） |
