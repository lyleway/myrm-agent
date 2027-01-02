# scripts 模块架构

[INPUT]
- 仓库根与 `myrm-mobile-core/` 的 Cargo 工程、UniFFI CLI、Rust iOS/macOS targets
- `myrm-mobile-ios/**` 的源码、`_ARCH.md` 与 XcodeGen 配置

[OUTPUT]
- `build-core.sh`：按 `macos` / `ios-simulator` 构建静态库、生成 Swift/头文件并切换 `build/current`
- `check_docs.py`：目录级 `_ARCH.md`、`[POS]` 头注释、单文件 ≤400 行门禁

[POS]
构建与质量门禁脚本目录；只写 `myrm-mobile-ios/build` 与 `.gitignore` 指定的生成路径，不提交任何产物。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `build-core.sh` | `macos` 模式构建 host 静态库与 `uniffi-bindgen` 绑定；`ios-simulator` 模式交叉编译 `aarch64-apple-ios-sim`/`x86_64-apple-ios` 并 lipo；结果放入 `build/<mode>` 并以 `build/current` 符号链接供 SwiftPM/Xcode 链接 |
| `check_docs.py` | 校验所有目录含 `_ARCH.md`、每个 `.swift/.sh/.py` 含 `[POS]` 头且不超过 400 行，并复用 `scripts/ci/check_mobile_design_tokens.py` 校验色值真源、一级 UI ToC 净度与双语键 1:1 完整性 |

## 约束

- 脚本幂等、失败即非零退出；禁止在仓库内留下未忽略构建产物。
- `build-core.sh` 生成的 `.swift`/`.h` 仅写入包内 ignored 路径，供 SwiftPM/Xcode 编译。
