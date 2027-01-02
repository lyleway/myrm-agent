# scripts 模块架构

[INPUT]
- `../myrm-mobile-core/` Rust crate、Cargo.lock 与 UniFFI bindgen
- Android NDK / `cargo-ndk` / `aarch64-linux-android` target
- 测试期 `../myrm-agent-server/app` 的真实 E2EE 中间件与 `MYRM_MOBILE_PYTHON`

[OUTPUT]
- `build-mobile-core.sh host`：宿主 `libmyrm_mobile_core` 与 `build/generated/uniffi/.../myrm_mobile_core.kt`
- `build-mobile-core.sh android`：`app/src/main/jniLibs/arm64-v8a/libmyrm_mobile_core.so`
- `build-mobile-core.sh all`：两者
- 测试用回环服务端 `e2ee_android_interop_server.py`（可选 `--strict` 严格令牌用途与扩展夹具）

[POS]
构建与测试服务端脚本目录。构建脚本将 `CARGO_TARGET_DIR` 固定在本工程 `build/` 下，不在兄弟 `myrm-mobile-core/` 目录写入产物；产物路径与 Gradle 配置约定一致。测试服务端只用于 JVM 互通测试，不进入 APK。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `build-mobile-core.sh` | 定位仓库与核心目录；`host` 构建带 `uniffi-cli` 的 core、生成绑定并复制宿主库到 `build/generated/jni/host`；`android` 在核心目录内校验 `cargo-ndk`/NDK 环境后用 `cargo ndk -t arm64-v8a -o app/src/main/jniLibs build --release` 产出 `.so` | ✅ |
| `check_structure.py` | Android 质量门禁：分形 `_ARCH.md`、400 行上限、无追踪产物、禁 `material-icons-extended`、`adjustResize`、`design_tokens.json` 字节级对账、一级 UI ToC 净度与中英双语键 1:1 校验 | ✅ |
| `e2ee_android_interop_server.py` | FastAPI 回环测试服务：真实 `E2EEMiddleware`/会话存储；注册握手/兼容/Phase 2A 端点、严格令牌用途（`mobile_hub_list`/`mobile_hub`）、spawn、turn-state、长阻塞/慢响应头/snapshot/cancel attach、agent-stream 慢流/409、cancel 慢速/500、steer、外部审批、Cron 规范路径与外层尾斜杠改写夹具 | ✅ |
| `android_interop_legacy.py` | 握手、echo、conflict、写重定向等协议/兼容路由 | ✅ |
| `android_interop_control.py` | `/__test/*` 控制端点：会话清理、426、令牌签发、chat 状态/长流/慢响应头、外部审批、Cron 状态、agent-stream 与 cancel 模式、统计/记录 | ✅ |
| `android_interop_phase2.py` | Phase 2A 路由/夹具：chat detail 与历史消息分页、takeover 快照（含 404）、中继 landing 302/200/Cookie 模式、snapshot/cancel SSE 场景与对应控制端点 | ✅ |
| `android_interop_support.py` | 测试令牌签发/解码、`READY` 公钥编码、轻量包根、`CronSlashAliasMiddleware` 与初始状态 | ✅ |

## 约束

- 断言 Android 产出 `libmyrm_mobile_core.so` 非空；缺少 `cargo-ndk` 或 NDK 环境变量时给出明确错误并退出非零。
- 测试服务端只监听 `127.0.0.1`，临时目录由测试进程清理。
