# tests/common 模块架构

[INPUT]
- Rust 测试二进制需要共享的支撑逻辑
- `myrm-mobile-core` 公开的 `CredentialStore` 与协议记录

[OUTPUT]
- `MemoryCredentialStore`（Arc 共享、可回读）
- `http_client`：阻塞 HTTP/1.1 发送、chunked 流式读取、无自动重定向
- `python_server`：定位 Python 解释器、在临时目录拉起互通服务、写出端口与桌面公钥、Drop 清理
- `interop`：互通测试共用的配对标、客户端构造与握手
- `json`：按 JS 数字语义比较 JSON（整数/浮点按 double 等值）

[POS]
`tests/common/mod.rs` 作为集成测试共享模块，被各 `tests/*.rs` 以 `mod common;` 引入；不生产任何业务逻辑。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `mod.rs` | 模块聚合与 `MemoryCredentialStore` | — |
| `http_client.rs` | 手写 HTTP/1.1 请求、响应头解析、Content-Length/Chunked/EOF 读取、流式 `read_some`、不发 Cookie/不改方法 | ✅ |
| `python_server.rs` | 解释器发现（`MYRM_MOBILE_PYTHON`、venv、PATH）与依赖检查、临时数据目录、READY 行读取、端口等待与清理 | ✅ |
| `interop.rs` | 配对令牌构造、客户端/宿主档案创建、握手流程、header 查找 | ✅ |
| `json.rs` | `json_equivalent` 递归比较（数字按 f64） | — |
