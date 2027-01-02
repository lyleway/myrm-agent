# tests/support 模块架构

[INPUT]
- `--port`、`--server-root`、`--data-dir` 参数
- `myrm-agent-server/app/middleware/e2ee.py` 与 `app/remote_access/e2ee/` 真实模块

[OUTPUT]
- 仅绑定 `127.0.0.1` 的 FastAPI 服务：真实 `E2EEMiddleware`、真实 `E2EESessionStore`、真实 Noise/帧原语；打印 `READY <桌面公钥 b64url>` 后启动 uvicorn
- 测试路由：E2EE 握手（含 426 开关）、受密封保护的 sessions/echo/Unicode 路径/turn-state/SSE/普通 409/写重定向、语音票据、推送设备登记/注销与云端直连 multipart 上传（真实 FastAPI Form 解析），以及仅测试用的清空会话与 arm_426 控制端点

[POS]
跨语言互通测试的服务端夹具。跳过重型包初始化聚合文件（`app.middleware.__init__`、`app.remote_access.__init__`），从而只依赖 FastAPI、uvicorn、pydantic-settings、cryptography 与 PyNaCl；被执行的中间件、会话存储、密钥格式与线上响应均为服务端生产实现。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `e2ee_interop_server.py` | 轻型包根安装、静态密钥生成、真实握手路由、测试路由（含真实 FastAPI Form 的云端上传、推送登记/注销）与 SSE 延迟事件流、uvicorn 启动与 READY 输出 | ✅ |
| `multipart_fallback.py` | 最小 CI venv 缺可选 `python-multipart` 时向 FastAPI/Starlette 提供 API 兼容的低层解析器；已安装真实包时不启用 | ✅ |

## 约束

- 不写入用户主目录；`MYRM_DATA_DIR` 固定指向测试传入的临时目录。
- 测试控制端点只存在于本夹具，不进入服务端源码。
