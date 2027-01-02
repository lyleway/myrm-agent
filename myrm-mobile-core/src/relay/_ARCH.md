# relay 模块架构

[INPUT]
- 二进制帧（`kind u8 | stream u32 BE | payload`）与控制载荷 JSON
- `shared/config/relay_wire_vectors.json`（8 个正常帧 + 10 条畸形输入）

[OUTPUT]
- `Frame`、`OpenRequest`、`ResponseHead`、`Reset` 编解码
- ASCII 转义、按键排序的紧凑 JSON，与向量逐字节一致

[POS]
`myrm-relay.v1` 线格式的 Rust 端契约实现。手机浏览器经 HTTPS 访问中继并使用 `/d/<device>` 路由，不直接说这条 WebSocket 二进制协议；保留该编解码并用共享向量全量验证，确保未来原生诊断/中继检查器与桌面连接器、Python 中继端不漂移。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `mod.rs` | 聚合导出 wire 类型与常量 | — |
| `wire.rs` | 帧头（5 字节）与 DATA/END 原样载荷；OPEN/HEAD/RESET 紧凑 ASCII JSON；CREDIT 大端 u32；状态码范围与布尔拒绝、header `[name,value]` 校验 | ✅ |

## 约束

- JSON 键顺序固定为 `headers` 开头、Python `sort_keys=True` 顺序，非 ASCII 字符按 `\uXXXX`（含代理对）转义，与 Python `json.dumps(..., ensure_ascii=True, separators=(",", ":"), sort_keys=True)` 逐字节一致。
- 常量必须与共享文件一致：`max_chunk=65536`、`window=262144`、`max_control_bytes=65536`、`subprotocol="myrm-relay.v1"`。
