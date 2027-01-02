# core 测试包架构

[INPUT]
- 真实核心绑定 `buildApprovalEditPayload`/`parseToolApprovalEvent`/`parsePairingLink`/`retryDecision`/`MobileClient`
- `support/InteropServer` 与 `support/RecordingTransport`

[OUTPUT]
- `CoreVectorsTest.kt`：轮廓解析/SHA-512 指纹、重试策略矩阵、多工具批量审批、计划器、21 条编辑向量
- `HandshakeTransportTest.kt`：OkHttp 禁重定向/禁连接重试与 SSE 超时配置、8 并发单飞握手、426、封 GET/POST/Unicode 路径/SSE 增量时序、读 409 单次恢复、写 409 不重放、普通 409 与 307 写重定向拒绝
- `RetryAndBoundsTest.kt`：安全读 timeout/5xx 单次重试与写不重放、并发 409 共享一次重握、响应上限拒绝

[POS]
核心与传输域单测；全部通过真实 JNA/UniFFI 与真实 Python 服务端运行。

父模块：[../_ARCH.md](../_ARCH.md)
