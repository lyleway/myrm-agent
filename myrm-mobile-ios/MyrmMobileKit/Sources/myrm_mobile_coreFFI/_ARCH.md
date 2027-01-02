# myrm_mobile_coreFFI 模块架构

[INPUT]
- `scripts/build-core.sh` 生成的 `myrm_mobile_coreFFI.h`（gitignored）

[OUTPUT]
- SwiftPM C target `myrm_mobile_coreFFI` 的公开头文件目录（仅 `.gitkeep` 与本文档入库）

[POS]
Rust 静态库 C ABI 桥接目录；`Package.swift` 将其设为依赖目标并让生成 Swift 绑定可导入。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `myrm_mobile_coreFFI.c` | 仅包含生成头文件的最小翻译单元，确保 SwiftPM/Xcode 为 C target 产出对象文件供链接 |
| `myrm_mobile_coreFFI.h`（gitignored） | `scripts/build-core.sh` 生成的 UniFFI C ABI 声明 |
| `.gitkeep` | 空目录占位 |

## 约束

- 禁止提交生成的头文件；除最小翻译单元外不在此添加手写 C 逻辑。
