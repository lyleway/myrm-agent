# MyrmMobileApp 模块架构

[INPUT]
- `../MyrmMobileKit/` 本地 SwiftPM 包与 `MyrmNotificationService` 扩展目标

[OUTPUT]
- SwiftUI App 源码目录 `MyrmMobileApp/` 与 Info.plist

[POS]
iOS App 容器目录；工程由 `../project.yml`（XcodeGen）生成，不提交 `.xcodeproj`。

父模块：[../_ARCH.md](../_ARCH.md)

## 子目录

| 目录 | 职责 |
|------|------|
| `MyrmMobileApp/` | SwiftUI 五面界面、`AppModel`、通知类别注册与 Info.plist |

## 约束

- Bundle ID 固定 `com.myrmagent.mobile`；`CODE_SIGNING_ALLOWED=NO` 可在 CI 无签名编译。
