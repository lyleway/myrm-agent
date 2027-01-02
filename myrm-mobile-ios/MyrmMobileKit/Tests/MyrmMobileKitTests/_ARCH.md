# MyrmMobileKitTests 模块架构

[INPUT]
- `MyrmMobileKit` 公共 API、UniFFI 生成的 Rust 核与 `myrm-mobile-core/tests/support/e2ee_interop_server.py`

[OUTPUT]
- XCTest 测试用例与 Support 替身

[POS]
覆盖凭据隔离/Keychain 契约、通知脱敏与锁屏策略、批量审批与编辑、宿主多宿主隔离，以及 Swift→UniFFI→Rust→真实 Python 服务回环（单飞握手、封密 GET/POST、SSE 分块、409 读恢复与写不重放、426、切换宿主取消流）。

父模块：[../../_ARCH.md](../../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `CredentialStoreTests.swift` | 内存/命名空间隔离与 Keychain 适配器 service/account/accessibility 契约 |
| `NotificationPayloadProcessorTests.swift` | 24 MB 上限、空/畸形拒绝、密钥/长串脱敏、锁屏 reviewRequired 且永不自动批准 |
| `ApprovalCoordinatorTests.swift` | 批量全部条目、风险标记与 messageId；字段编辑经 Rust 生成载荷；外部决议仅含 decision；工具续跑 `resume_value` schema（interruptId、全部 decisions、edit args、allowAlways、action_digest）与缺失项校验 |
| `PairingPreviewTests.swift` | 配对链接预览的 origin/channel/桌面 SHA-512 指纹与非法/缺公钥链接拒绝 |
| `ChatFeatureTests.swift` | 历史消息分页 `has_more`/`next_cursor`/角色映射、聊天详情、接管快照解码、工具与状态事件进度归并、HTML 预览转义/清理/CSP |
| `TransportTests.swift` | `TransportError` 透传（含 `responseTooLarge`）、URLError/取消分类与 SSE 长连接超时常量契约 |
| `HostRegistryTests.swift` | 配对链接持久化不含秘密、凭据命名空间、多宿主切换/清理、撤销（含 UI 令牌键）、重配对关闭旧会话、令牌过期更新、项目校验与自托管中继 landing 302/Cookie 校验 |
| `HostTokenVaultTests.swift` | hub-list 与 chat control 令牌的命名空间持久化、恢复、刷新替换、隔离清理与关闭会话拒绝 POST SSE |
| `PythonInteropTests.swift` | 真实 Python E2EE 服务互通：并发单飞握手、leader/follower 票据、封密报文保密、只读单次重试、并发 409 共享一次重握、会话恢复边界与 426 |
| `PythonInteropStreamTests.swift` | SSE 增量解密时序、会话丢失后的流式只读恢复、传输记录与切换宿主取消流/清空审批 |
| `Support/` | 传输替身、测试夹具与 Python 服务进程工具 |

## 约束

- 互通测试通过 `MYRM_MOBILE_PYTHON`/`MYRM_MOBILE_SERVER_ROOT`/`MYRM_MOBILE_REPO_ROOT` 定位环境；不访问外网。
- 测试主机仅使用 `.example` / `.local` 与回环地址；不触碰真实钥匙串。
