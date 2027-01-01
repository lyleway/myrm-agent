# Core 模块架构

[INPUT]
- `PairingLinkInfo`/`HostProfile`/`MobileClient`/`CredentialBackend`/`HTTPTransport`

[OUTPUT]
- 稳定宿主标识与公钥指纹、`HostRecord`/`HostStore`、`HandshakeCoordinator`、`HostSession`、`HostRegistry`

[POS]
宿主生命周期层。把配对链接转成可持久化的非敏感宿主记录；每宿主独立凭据命名空间；切换宿主关闭旧会话并清空流/审批。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `HostIdentity.swift` | 由 origin/channel/relayDeviceId 推导稳定 `profileId`；构造 `HostProfile`；`ProjectSummary` 仅消费 `RegisteredProject` 的 id/name；桌面公钥 SHA-256 指纹格式化；`HostRecord`/`HostStore` 及 UserDefaults/内存实现 |
| `HandshakeCoordinator.swift` | actor 单飞：并发首请求只创建一个 leader 发送 `e2ee_hello`， follower/其他调用等待同一结果；失败清理后进行中的尝试 |
| `HostSession.swift` | 每宿主运行时：`SealedHTTPClient`、`ApprovalCoordinator`、可取消 SSE 包装、`refreshPairToken`/`adoptControlToken`/`spawnSession` 与 `close()` |
| `HostRegistry.swift` | 多宿主注册/选择/移除/恢复；每宿主 `NamespacedCredentialStore`；切换前创建新会话后关闭旧会话；移除时清理命名空间凭据；`updateProjects` 校验 |

## 约束

- 禁止保存原始配对链接或 token 到 `HostStore`；桌面公钥与配对令牌只经 Rust 核写入注入的 `CredentialStore`。
- 宿主切换必须同步关闭上一会话的 SSE 注册并清空审批；`HostSession.close()` 负责取消流、清空审批与失效传输。
