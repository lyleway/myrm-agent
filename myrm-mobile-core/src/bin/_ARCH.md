# bin 模块架构

[INPUT]
- `uniffi-cli` feature 启用时编译的 `uniffi` crate CLI 入口

[OUTPUT]
- `uniffi-bindgen` 可执行文件：`generate --library <cdylib/staticlib> --language swift|kotlin --out-dir <dir>`

[POS]
绑定生成二进制入口，仅用于本地/CI 产出 Swift 与 Kotlin 绑定，不随移动端库发布。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `uniffi_bindgen.rs` | 调用 `uniffi::uniffi_bindgen_main()`，由 `Cargo.toml` 的 `required-features=["uniffi-cli"]` 门控 | ✅ |
