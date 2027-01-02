# tests 模块架构

[INPUT]
- `shared/config/` 四个共享向量文件
- `tests/support/e2ee_interop_server.py` 拉起的真实 Python FastAPI E2EE 服务端
- `tests/common/` 测试支撑（内存凭据库、HTTP/1.1 客户端、Python 进程管理、JSON 语义比较）

[OUTPUT]
- 纯 Rust 向量/协议测试（不依赖 Python）
- 真实 Python 服务端 <-> Rust 核心互通测试（需 `MYRM_MOBILE_PYTHON` 或 server venv）

[POS]
集成测试根。向量测试直接读取仓库共享文件，避免复制常量；互通测试只用真实 `E2EEMiddleware`/`E2EESessionStore` 与真实 Noise/帧原语，证明 Rust 发出的握手、密文、SSE 与恢复流程能被桌面服务端接受。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `e2ee_noise_vectors.rs` | 官方 Noise NK 向量、传输密钥/消息、握手异常与 AEAD 边界 |
| `e2ee_frames_vectors.rs` | 共享传输帧逐字节、重放窗口/乱序/篡改、AD 绑定、信封与 base64 |
| `protocol_requests.rs` | 请求上下文绑定（解码路径、query 排除）、体/pair 帧、头/目标/方法拒绝规则 |
| `protocol_responses.rs` | JSON/SSE 解封、明文边界、精确 409/426 分类、加密写重定向拒绝 |
| `pairing_links.rs` | 配对链接解析、四通道推断、relay 前缀拆分、fragment/claims 边界 |
| `pairing_profile_landing.rs` | 宿主档案校验、凭据注入键、relay landing 302/cookie 严格校验 |
| `approval_edit_vectors.rs` | `approval_edit_vectors.json` 全部 21 条 |
| `app_manifest_vectors.rs` | `app_manifest_vectors.json` 全部 10 条 |
| `relay_wire_vectors.rs` | `relay_wire_vectors.json` 8 帧逐字节与 10 条畸形拒绝 |
| `client_dtos.rs` | DTO 解析（含多工具批量审批全量与风控字段配对）与读写重试策略表（写操作连精确 session unknown 也不自动重放） |
| `client_guard_and_handshake.rs` | relay `/d/` 归一化/percent 解码/大小写守卫负向用例；8 线程并发 `begin_handshake` 单 leader 单测 |
| `ade_dto.rs` | ADE `file_diff` / `artifacts` SSE 解析：完整/最小载荷、非目标事件忽略、畸形与越界字段拒绝、不暴露宿主 file_path |
| `cloud_bearer.rs` | 云端 `CloudHostProfile` HTTPS origin/目标映射校验、Bearer 凭据命名空间与自托管配对隔离、请求头隔离与 token 校验/清除/重载 |
| `voice_ticket.rs` | 语音票据响应严格解析与 `prepare_voice_ticket_request` 的真实 Python E2EE 往返 |
| `cloud_attachment.rs` | `CloudClient::prepare_attachment_upload_request`：multipart 头/边界/字段、50 MiB 上限与真实 FastAPI `Form(...)` 解析互通（含无 multipart 头的 422 反证） |
| `mobile_push.rs` | 推送外层密文载荷闭集解析（类型/chatId/envelope、拒绝明文附加键）与 `prepare_push_register_request`/`prepare_push_unregister_request` 校验及真实 Python E2EE 互通 |
| `python_interop.rs` | 真实 Python 后端握手（ticket 单飞 leader）、封 GET/POST、Unicode 路径、turn-state、SSE 流式、426 |
| `python_interop_policy.rs` | 真实后端会话清空后安全读单次恢复与重试上限、写操作拒绝自动重放、普通 409 与写重定向边界 |

## 约束

- 每个测试文件 ≤400 行；Python 测试脚本必须用真实服务端模块且不写用户主目录（数据目录在临时目录内）。测试服务端提供 `/api/v1/remote-access/pairing-token/ws-ticket`、`/api/v1/remote-access/mobile/push/{register,unregister}` 与 `/proxy/me/api/v1/files/upload`（真实 FastAPI `files: list[UploadFile] = Form(...)` + `chat_id: str | None = Form(default=None)`）回环路由，验证语音票据、推送请求的真实 E2EE 往返与云端直连 multipart 上传；最小 CI venv 缺可选 `python-multipart` 时测试夹具用 `multipart_fallback.py` 提供兼容解析器，不改变 FastAPI Form 校验路径。
- 互通测试找不到可用 Python 依赖时明确失败并提示设置 `MYRM_MOBILE_PYTHON`，不静默跳过。
