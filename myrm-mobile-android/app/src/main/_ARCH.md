# app/src/main 模块架构

[INPUT]
- `AndroidManifest.xml`、`res/` 资源
- `kotlin/com/myrmagent/mobile/` 主源码树

[OUTPUT]
- 可被 Android Gradle 打包的应用清单、资源与 Kotlin 类

[POS]
应用主源码集根目录。`MainActivity` 通过 `viewModels` 创建 `MyrmViewModel` 并挂载 `MyrmApp`（Material 3 五面底栏导航）。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `AndroidManifest.xml` | 应用清单：`CAMERA` 权限与可选相机 feature、`MainActivity`（`singleTop`）启动与 https/http `/mobile`、`/d/` 配对链接 VIEW 及 text/plain SEND Intent 入口 |
| `res/values/strings.xml` | 应用名称字符串资源 |
| `kotlin/com/myrmagent/mobile/MainActivity.kt` | 唯一 Activity 入口，设置 Compose 内容与主题，并从 VIEW/SEND Intent 提取配对链接交给 ViewModel 预填 |
| `kotlin/com/myrmagent/mobile/` | 核心传输、凭据、会话、审批与 UI 源码包，详见各子目录 `_ARCH.md` |
