# src 模块架构

[INPUT]
- crate 根 `Cargo.toml`、`lib.rs` 的模块声明
- 共享向量与协议基线（见父文档）

[OUTPUT]
- `myrm_mobile_core` 库源码与 `uniffi-bindgen` 二进制源码

[POS]
Rust 源码根。按协议域分目录，每个子目录以 `_ARCH.md` 说明职责、文件清单与边界。

父模块：[../_ARCH.md](../_ARCH.md)

## 子模块

| 模块 | 路径 | 职责 |
|------|------|------|
| crypto | `./crypto/` | Noise NK 握手、传输帧、重放窗口、会话信封、base64url |
| protocol | `./protocol/` | 常量、HTTP 记录、URL/路径绑定、封请求、开响应、SSE、握手校验、重试策略 |
| pairing | `./pairing/` | 配对链接、宿主档案与通道分类、云端 profile 校验、凭据注入接口与命名空间、relay landing 与 cookie 隔离 |
| client | `./client/` | 会话状态机、UniFFI 对象、DTO/ADE/推送解析、语音票据与推送请求 helper、云端附件 multipart helper、`CloudClient`、读写重试判定 |
| approval | `./approval/` | 审批卡编辑结果与共享向量契约 |
| relay | `./relay/` | `myrm-relay.v1` 线格式编解码 |
| app_manifest | `app_manifest.rs` | app manifest 纯变换 |
| bin | `./bin/` | UniFFI 绑定生成二进制入口 |

## 约束

- 每个目录保持单一协议职责；禁止在此目录引入宿主平台 API、文件系统密钥存取或网络 I/O。
- 单文件 ≤400 行，超限必须继续拆分并更新对应 `_ARCH.md`。
