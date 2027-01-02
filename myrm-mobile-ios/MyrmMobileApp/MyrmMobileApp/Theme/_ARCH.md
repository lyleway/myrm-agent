# Theme 模块架构

[POS]
iOS 端统一品牌设计令牌层；常量 100% 镜像 `shared/config/design_tokens.json`，零运行时 JSON 解析。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `MyrmTheme.swift` | 浅色暖纸白与深色暖炭黑双色板、`MyrmRadii`、`AppearanceMode` 与 `EnvironmentValues.myrmPalette` |
