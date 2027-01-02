# app/src/test 模块架构

[INPUT]
- 宿主 JVM 上的 `libmyrm_mobile_core`（经 `uniffi.component.myrm_mobile_core.libraryOverride` 注入）
- `myrm-mobile-android/scripts/e2ee_android_interop_server.py` 拉起的真实 Python FastAPI E2EE 服务端（可选严格令牌用途）
- 仓库共享 `shared/config/approval_edit_vectors.json`

[OUTPUT]
- JUnit4 JVM 单测（`testDebugUnitTest`）：真实 JNA/UniFFI 调用、并发单飞握手、OkHttp 传输/超时/5xx 重试边界、409 读写差异、SSE 流式解封与增量时序、双槽令牌升权/刷新/隔离、spawn/外部审批/Cron 规范路径、attach 终止逻辑、聊天历史分页/catchup/takeover 快照、中继 landing 302/200 校验、批量审批与全量编辑向量、凭据加密与多宿主切换隔离

[POS]
JVM 单测源码根。`MYRM_MOBILE_PYTHON` 指定可导入 fastapi/uvicorn/pydantic-settings/cryptography/PyNaCl 的解释器；Gradle 将仓库根与宿主库路径作为系统属性注入测试 JVM。互通测试直接 spawn 真实服务端脚本，不 mock E2EE 协议层。

父模块：[../_ARCH.md](../_ARCH.md)

## 约束

- `support/InteropServer.kt` 创建的临时目录与子进程在 `close()` 清理；不留后台进程。
- 测试中动态生成配对密钥/令牌，不硬编码真实凭据；仅使用 `.example` / `.local` / 回环主机。
