# scripts 模块架构

[INPUT]
- `../myrm-mobile-core/` Rust crate、Cargo.lock 与 UniFFI bindgen
- Android NDK / `cargo-ndk` / `aarch64-linux-android` target

[OUTPUT]
- `build-mobile-core.sh host`：宿主 `libmyrm_mobile_core` 与 `build/generated/uniffi/.../myrm_mobile_core.kt`
- `build-mobile-core.sh android`：`app/src/main/jniLibs/arm64-v8a/libmyrm_mobile_core.so`
- `build-mobile-core.sh all`：两者

[POS]
构建脚本目录。脚本将 `CARGO_TARGET_DIR` 固定在本工程 `build/` 下，不在兄弟 `myrm-mobile-core/` 目录写入产物；产物路径与 Gradle 配置约定一致。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `build-mobile-core.sh` | 定位仓库与核心目录；`host` 构建带 `uniffi-cli` 的 core、生成绑定并复制宿主库到 `build/generated/jni/host`；`android` 校验 `cargo-ndk`/NDK 环境后用 `cargo ndk -t arm64-v8a -o app/src/main/jniLibs build --release` 产出 `.so` | ✅ |

## 约束

- 断言 Android 产出 `libmyrm_mobile_core.so` 非空；缺少 `cargo-ndk` 或 NDK 环境变量时给出明确错误并退出非零。
