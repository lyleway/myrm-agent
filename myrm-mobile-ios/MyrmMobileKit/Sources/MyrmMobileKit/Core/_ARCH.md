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
| `HostIdentity.swift` | 由 origin/channel/relayDeviceId 推导稳定 `profileId`；构造 `HostProfile`；`ProjectSummary` 仅消费 `RegisteredProject` 的 id/name；与桌面端一致的 SHA-512 前 8 字节（4 组 4 位小写 hex）公钥指纹；`HostRecord`/`HostStore` 及 UserDefaults/内存实现 |
| `HandshakeCoordinator.swift` | actor 单飞：并发首请求只创建一个 leader 发送 `e2ee_hello`， follower/其他调用等待同一结果；`reestablish(ifStillAt:)` 在代际已前进时复用新会话；失败清理后进行中的尝试 |
| `HostTokenVault.swift` | 在宿主命名空间内保存 hub-list 令牌与按 chat 索引的 control 令牌；`seedFromCoreStore` 从核心凭据播种、刷新令牌后同步更新、移除宿主时清理 |
| `HostSession.swift` | 每宿主运行时：`SealedHTTPClient`、`ApprovalCoordinator`、统一可取消 SSE 包装（GET/POST 均校验 active 并登记取消）、`activateHubToken`/`activateChatToken`/`refreshPairToken`/`spawnSession`（自动切回 Hub 令牌）/`postEventStream` 与 `close()` |
| `PairingLinkPreview.swift` | 即将配对链接经共享核解析为非敏感确认元数据（origin/channel/displayName/SHA-512 指纹），不落盘、不暴露原始链接或令牌 |
| `HostRegistry.swift` | 多宿主注册/选择/移除/恢复；每宿主 `NamespacedCredentialStore`；`addHostValidatingRelay` 对自托管中继链接先用非重定向 `HTTPTransport` 请求 `landingRequestUrl` 并调用 `validateRelayLanding` 校验 302 与 `myrm_device` Cookie 后再持久化（临时传输 defer `invalidate()`）；重配对活动宿主关闭旧会话；移除时清理含 UI 令牌键的命名空间凭据；`updateProjects`/`updatePairTokenExpiry` 校验并持久化 |

## 约束

- 禁止保存原始配对链接或 token 到 `HostStore`；桌面公钥、核心配对令牌与 UI 级 hub/chat 令牌都只写入宿主命名空间内的注入 `CredentialStore`。
- 宿主切换必须同步关闭上一会话的 SSE 注册并清空审批；`HostSession.close()` 负责取消流、清空审批与失效传输。
- 重新配对当前活动宿主会关闭旧会话并清空 `activeHostID`，随后选择宿主时按新凭据创建客户端，并清理旧 UI 级 chat token。
