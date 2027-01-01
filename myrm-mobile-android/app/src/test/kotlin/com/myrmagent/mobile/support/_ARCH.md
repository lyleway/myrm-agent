# support 测试支撑架构

[INPUT]
- `myrm-mobile-core/tests/support/e2ee_interop_server.py` 与 `myrm-agent-server`
- `MYRM_MOBILE_PYTHON`、系统属性 `myrm.mobile.repoRoot`

[OUTPUT]
- `InteropServer`：申请回环端口、临时数据目录、读取 READY 桌面公钥、等待监听、提供 forget_sessions/arm_426 控制调用、Drop 清理
- `TestSupport.kt`：动态测试配对令牌/链接构造、真实 `MobileClient` 配对夹具、`RecordingTransport` 录制传输
- `JsonAssertions.kt`：按 JS double 数字语义比较 JSON 向量

[POS]
测试夹具目录；不产生任何产品行为。

父模块：[../_ARCH.md](../_ARCH.md)
