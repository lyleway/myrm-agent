# Generated 模块架构

[INPUT]
- `scripts/build-core.sh` 调用 `uniffi-bindgen` 生成的 `myrm_mobile_core.swift`

[OUTPUT]
- 编译期 Swift 绑定文件（gitignored，仅 `.gitkeep` 与本文档入库）

[POS]
生成绑定占位目录。CI 与本地构建先运行 `scripts/build-core.sh` 生成此文件再编译 `MyrmMobileKit`。

父模块：[../_ARCH.md](../_ARCH.md)

## 约束

- 禁止提交生成的 `.swift` 绑定；禁止手工修改生成文件。
