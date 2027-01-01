# Notifications 模块架构

[INPUT]
- APNs 通知 userInfo 序列化后的 JSON `Data` 与锁屏/解锁上下文（由宿主传入）

[OUTPUT]
- `NotificationPayloadProcessor`、`NotificationRedactor`、`NotificationDecision` 与错误/枚举类型

[POS]
通知服务扩展策略层。解析前拒绝超过约 24 MB 的载荷；只消费白名单字段；对标题/正文做令牌与长不透明串脱敏；审批通知始终 `reviewRequired` 且 `canAutoApprove == false`，锁屏要求解锁后才能操作。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `NotificationPayloadProcessor.swift` | 载荷大小上限（默认 24 MiB）；APS/自定义字段类型化解码；密钥模式脱敏与控制字符清理；标题/正文截断；按 `NotificationContext` 决定 `NotificationDisposition`、是否需解锁与是否允许直接批准（始终不自动批准） |

## 约束

- 超大/畸形/空载荷抛出错误，由扩展回退为不含原始内容的通用通知，绝不透传原始载荷。
- 不读取网络、不写磁盘、不记录任何载荷内容。
