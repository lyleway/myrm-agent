# crypto 模块架构

[INPUT]
- 32 字节 X25519 密钥、prologue、Noise 握手消息、帧计数器、明文与关联数据
- `shared/config/e2ee_noise_vectors.json`（测试基线）

[OUTPUT]
- `Handshake`：`Noise_NK_25519_ChaChaPoly_SHA256` 发起方/响应方，`split()` 给出 `TransportKeys`
- `aead_seal` / `aead_open`：nonce = 4 零字节 + LE64 计数器，计数器 `< 2^53`
- `FrameSender` / `FrameReceiver` / `ReplayWindow` / `FrameContext` / `FrameKind`
- `E2EESession`：双向帧状态共享、URL-safe base64 线格式、`{"v":2,"c":…}` 信封
- `b64url_encode` / `b64url_decode`（兼容标准字母表与 padding）

[POS]
纯密码学与传输帧状态，无 I/O、无磁盘状态。握手遵循 Noise rev. 34 公开模式，官方 cacophony 向量逐字节可通过；帧状态是跨请求/响应共享的 `Arc`，并发由内部互斥锁保证先验窗口、再验 MAC、最后提交窗口。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `mod.rs` | 聚合导出 crypto 公共 API | — |
| `noise.rs` | Noise 常量、HKDF-HMAC-SHA256、X25519（拒绝全零共享密钥）、ChaCha20-Poly1305、计数器范围、随机密钥生成与 `TransportKeys`（Debug 脱敏、Drop 清零） | ✅ |
| `handshake.rs` | NK 发起方/响应方状态机、读写出错毒化、`Handshake` Debug 脱敏与 Drop 清零、`split()` | ✅ |
| `replay.rs` | 65536 位滑动重放窗口（`accepts`/`commit` 分离，支持自定义窗口尺寸） | ✅ |
| `frames.rs` | 帧类别与关联数据、`FrameSender`/`FrameReceiver`（互斥锁跨校验-解密-提交、内部密钥 Drop 清零）、计数器耗尽止损 | ✅ |
| `session.rs` | 会话状态（`session_id`、服务端公钥、双向帧）、信封封包与严格解析 | ✅ |
| `encoding.rs` | 无填充 URL-safe base64 编解码与非法输入拒绝 | ✅ |

## 约束

- 关联数据固定为 `myrm-e2ee/2\0<kind>\0<METHOD>\0<decoded_path>`；方法统一 ASCII 大写，查询串不参与认证。
- 握手单条消息长度 48..=65535 字节；加密载荷超限在写消息前拒绝。
- 任何握手读写失败后状态毒化，后续调用返回 `InvalidHandshake`；密钥结构 Drop 时用 `zeroize` 清零，Debug 不打印密钥材料。
- 测试向量的官方握手 prologue 是 `John Galt`，真实会话 prologue 是 `myrm-remote-e2ee/2`，两者都不得混用。
