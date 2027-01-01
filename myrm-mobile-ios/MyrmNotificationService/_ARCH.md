# MyrmNotificationService 模块架构

[INPUT]
- APNs `UNNotificationRequest.userInfo` 与 `MyrmMobileKit.NotificationPayloadProcessor`

[OUTPUT]
- `NotificationService`（UNNotificationServiceExtension）与 Info.plist

[POS]
通知服务扩展目标（Bundle ID `com.myrmagent.mobile.notification-service`）。在约 24 MB 内存红线内解析载荷、脱敏标题/正文、只写入白名单 userInfo，并始终以锁屏 reviewRequired 策略投递；超大/畸形载荷回退为不含原始内容的通用通知。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `NotificationService.swift` | 序列化 userInfo；保守传入 `isDeviceLocked: true`、`allowsDirectApproval: false`；设置脱敏标题/正文、清空副标题与附件、设置审批/通用类别与线程；超时兜底同样覆盖全部原始字段 |
| `Info.plist` | NSExtension 配置（`com.apple.usernotifications.service`，主类 `$(PRODUCT_MODULE_NAME).NotificationService`） |

## 约束

- 扩展只依赖 `MyrmMobileKit` 与系统框架，不做网络请求或磁盘写入，不记录载荷。
- 任何失败/超时分支都不得把原始用户载荷透传给系统展示。
