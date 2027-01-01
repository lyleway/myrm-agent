# Sources 模块架构

[INPUT]
- `MyrmMobileKit` 库源码、UniFFI 生成绑定与 `myrm_mobile_coreFFI` C 头

[OUTPUT]
- SwiftPM `MyrmMobileKit` 目标及 `myrm_mobile_coreFFI` 系统库桥接目标

[POS]
SwiftPM 源码根。`MyrmMobileKit/` 为目标源码目录，`myrm_mobile_coreFFI/` 仅承载生成头文件并由 `.gitkeep` 占位。

父模块：[../_ARCH.md](../_ARCH.md)

## 子目录

| 目录 | 职责 |
|------|------|
| `MyrmMobileKit/` | 库实现，含 Generated 生成绑定目录 |
| `myrm_mobile_coreFFI/` | C modulemap 指向的生成头文件目录 |
