# ui/i18n 模块架构

[INPUT]
- 系统区域语言设置或用户手动覆盖的 `AppLanguage`

[OUTPUT]
- `Strings.zh` / `Strings.en` 1:1 对齐键表、`ProvideAppLanguage` 与 `str(key)` 读取函数

[POS]
Android 端中英双语本地化层；键集合与 iOS `L10n.swift` 保持严格 1:1 对应并受 ToC 净度门禁校验。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `Strings.kt` | 中英双语词表（零原生 emoji、零一级技术术语）与 `CompositionLocal` 切换注入 |
