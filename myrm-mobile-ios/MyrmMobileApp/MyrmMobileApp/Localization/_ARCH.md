# Localization 模块架构

[POS]
iOS 端中英双语本地化层；键集合与 Android `Strings.kt` 严格 1:1 对齐并受 CI ToC 净度门禁校验。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `L10n.swift` | 简体中文/English 词表与 `AppLanguage`（跟随系统/手动覆盖） |
