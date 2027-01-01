# myrm_mobile_coreFFI 模块架构

[INPUT]
- `scripts/build-core.sh` 生成的 `myrm_mobile_coreFFI.h`（gitignored）

[OUTPUT]
- SwiftPM C target `myrm_mobile_coreFFI` 的公开头文件目录（仅 `.gitkeep` 与本文档入库）

[POS]
Rust 静态库 C ABI 桥接目录；`Package.swift` 将其设为依赖目标并让生成 Swift 绑定可导入。

父模块：[../_ARCH.md](../_ARCH.md)

## 约束

- 禁止提交生成的头文件；不在此添加手写 C 代码。
