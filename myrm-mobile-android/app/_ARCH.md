# app 模块架构

[INPUT]
- 根工程 Gradle 插件（AGP 8.7.3、Kotlin 2.0.21、Compose 编译器插件、Serialization）
- `../build/generated/uniffi` 由根任务 `generateCoreBindings` 生成
- SDK 35、build-tools 35、JDK 17

[OUTPUT]
- `com.myrmagent.mobile` Debug APK（`app/build/outputs/apk/debug/app-debug.apk`）
- JVM 单测任务 `testDebugUnitTest`（系统属性注入宿主 core 库路径与仓库根）

[POS]
Android 应用模块配置与源码根。应用命名空间/Application ID 固定 `com.myrmagent.mobile`；`preBuild` 依赖根任务 `generateCoreBindings`；`sourceSets.main` 包含生成的 UniFFI Kotlin 目录；测试任务断言 `uniffi.component.myrm_mobile_core.libraryOverride` 指向宿主库并传递 `MYRM_MOBILE_PYTHON`。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `build.gradle.kts` | Android 模块配置、`buildConfig=true`、依赖（OkHttp、JNA AAR/测试 JAR、Coroutines、Serialization、Compose Material 3、Lifecycle、CameraX、ZXing）、生成绑定源集与测试系统属性 |
| `src/main/AndroidManifest.xml` | `INTERNET`/`CAMERA` 权限、可选相机 feature、`MainActivity` 启动入口与配对链接 VIEW/SEND Intent 入口、禁用备份（`allowBackup=false`）、`usesCleartextTraffic=true`（仅服务核心允许的 LAN/Tailscale HTTP profile） |
| `src/main/res/values/strings.xml` | 应用显示名 |
| `src/main/kotlin/` | 宿主 Kotlin 源码根，见 `src/main/_ARCH.md` |
| `src/test/kotlin/` | JVM 单测源码根，见 `src/test/_ARCH.md` |

## 约束

- 不修改生成的 UniFFI 绑定文件；不在仓库提交构建产物。
- 依赖版本固定；测试依赖不能进入 APK 打包（JNA desktop jar 仅 `testRuntimeOnly(files(jnaHost))`）。
