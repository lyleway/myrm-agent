# e2ee/

## 架构概述

远程访问（手机经 Quick Tunnel 或中继访问桌面）的端到端加密客户端。协议是 `Noise_NK_25519_ChaChaPoly_SHA256`（prologue `myrm-remote-e2ee/2`）：手机持有桌面静态公钥（来自扫码链接的 `#e2ee=` 片段），一次握手得到两个方向的传输密钥；之后每个请求与响应都是 `LE64(计数器)‖ChaCha20-Poly1305` 帧，计数器同时是随机数，接收端用 65536 位的滑动窗口拒绝重放。会话只存在页面内存里，每次载入页面重新握手，不留可被取走的会话密钥。

调用方不感知加密：`remoteFetch`（`@/lib/mobileRemote`）在握手后把请求交给 `sealedFetch`，拿回的是明文的 JSON `Response` 或明文的事件流。握手失败不降级成明文：有桌面公钥的页面握手不成功就拒绝请求，配对令牌因此不会在未加密的链路上出现；没有桌面公钥的页面发出的明文请求不带配对令牌。

协议细节（帧格式、关联数据、426 版本握手、已知限制）以服务端 `myrm-agent-server/app/remote_access/e2ee/_ARCH.md` 为准；两端靠 `shared/config/e2ee_noise_vectors.json`（官方 cacophony NK 向量 + 服务端生成的传输帧）互证。

## 文件清单

| 文件                                        | 职责                                                                                                                                                                                                                                                                         |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `protocol.ts`                               | 协议常量：版本、算法标识 `E2EE_ALGORITHM`（界面展示用）、prologue、握手路径、会话与配对令牌请求头、密文内容类型、`e2ee_session_unknown` 业务码、事件名                                                                                                                       |
| `errors.ts`                                 | 错误类型：`E2EECryptoError`（密码学层）、`E2EEHandshakeError`（`failed` / `upgrade_required`，后者来自 HTTP 426）、`E2EEUnsupportedRequestError`（无法加密的请求形态，如流式请求体）                                                                                         |
| `curve.ts` | `@noble/curves` X25519 与 `@noble/hashes` 随机数薄封装，屏蔽 WebCrypto X25519 跨 WebView 差异，替代 tweetnacl |
| `base64.ts`                                 | 无填充的 URL 安全 base64：编码按 0x8000 字节分片避免展开参数溢出，解码两种字母表与有无填充都收，失败统一为 `E2EECryptoError`                                                                                                                                                 |
| `noise.ts`                                  | Noise NK 的发起方（`e, es` / `e, ee`）、`split()` 得到传输密钥；ChaCha20-Poly1305 封装 `aeadSeal` / `aeadOpen`；拒绝全零共享密钥（低阶点）；X25519 与随机数走 `curve.ts` 的 `@noble/curves` / `@noble/hashes`，AEAD 与 SHA-256 / HMAC（HKDF 由 HMAC 组成）来自 `@noble`                                                |
| `frames.ts`                                 | 传输帧：`associatedData`（帧类别 + 方法 + 解码后的路径，使一个请求的密文不能挪到另一个路径）、`FrameSender`（计数器耗尽即停）、`FrameReceiver` 与 `ReplayWindow`（先校验、再验 MAC、最后才提交窗口：伪造帧不会推进窗口）                                                     |
| `session.ts`                                | `E2EESession`：握手结果（会话 ID、桌面公钥、两个方向的传输密钥），`seal` / `open` 按帧类别加解密，`parseEnvelope` 解 `{"v":2,"c":…}` 信封                                                                                                                                    |
| `handshake.ts`                              | `performHandshake`：发 `e2ee_hello`、校验 `e2ee_ready`，会话 ID 在第二条握手消息的加密载荷里；426 → `upgrade_required`；任何不合法的答复（版本、类型、MAC）→ `failed`，网络错误保留 `cause`                                                                                  |
| `sessionManager.ts`                         | 页面内会话生命周期：读取并记住桌面公钥（片段 → 会话存储；存储被拒时留内存）、`ensureE2EESession`（单飞建立，公钥变化重新握手）、`renewE2EESession`（桌面重启后各请求合并成一次重握手）                                                                                       |
| `sealedFetch.ts`                            | 透明加解密的 `fetch`：请求加密（会话头、加密的配对令牌帧、仅 POST / PUT / PATCH 的文本体）；响应只认密文——JSON 解开，事件流逐事件解开且任何非 `e2ee_frame` 事件即失败关闭，2xx 却未加密的响应拒绝，非 2xx 与 204 / 205 / 304 原样放行；未知会话（409）由调用方续握手重试一次 |
| `fingerprint.ts`                            | 公钥指纹计算纯函数（SHA-512 via `@noble/hashes`），支持 raw bytes 和 base64 输入                                                                                                                                                                                                 |
| `useE2EEStatus.ts`                          | React Hook：封装握手状态、指纹、算法、会话 ID 前缀与类型化的失败原因，供 UI 组件消费                                                                                                                                                                                         |
| `offlineE2EECryptoBridge.ts`                | 移动离线端到端信封加解密桥：基于 Web Crypto API (SubtleCrypto)，采用 AES-GCM-256 + PBKDF2 (100,000 次 SHA-256 哈希迭代) 实现客户端零知识信封加密与本地设备根密钥管理                                                                                                         |
| `__tests__/noise.test.ts`                   | 官方 cacophony 向量逐消息复现（含握手哈希）与传输密钥、与独立响应方替身互证、每次握手新鲜的临时密钥、固定公钥才读得出第一条消息、回复与 prologue 不符 / 被翻转 / 过短 / 低阶点一律拒绝、消息顺序、计数器边界与关联数据绑定                                                   |
| `__tests__/frames.test.ts`                  | 服务端生成的传输帧向量逐帧打开并逐字节重新封出、乱序与重放、窗口边沿、窗口宽于持续事件流所需、伪造帧不推进窗口也不烧计数器、逐字节翻转、过短与非整数计数器、计数器耗尽、两个方向隔离、方法大小写与路径 UTF-8、对随机序列与朴素参考实现一致                                   |
| `__tests__/handshake.test.ts`               | 握手成功与第一条消息只含密钥、标签与版本、每页独立会话、426、各种拒绝状态、网络错误保留 `cause`、公钥不符、不是桌面密钥封的答复、非 JSON、无会话 ID                                                                                                                          |
| `__tests__/sessionManager.test.ts`          | 公钥来源（片段、会话存储、百分号解码、存储被拒、无公钥）与无公钥不发任何请求、单飞建立、失败后可重试、换钥重握手、桌面遗忘会话后的续握手（合并、后到的请求复用）、握手报文里不出现桌面的公钥与私钥                                                                           |
| `__tests__/sealedFetch.test.ts`             | 请求加密、响应解密、篡改 / 重放 / 跨路径、事件流分块、注入的明文事件、未加密的响应、409 续握手                                                                                                                                                                               |
| `__tests__/base64.test.ts`                  | 两种字母表、有无填充、超长输入分片、非法输入                                                                                                                                                                                                                                 |
| `__tests__/useE2EEStatus.test.ts`           | Hook 的状态迁移、握手失败原因（`failed` / `upgrade_required`）、页面卸载后不再更新状态                                                                                                                                                                                       |
| `__tests__/fingerprint.test.ts`             | 指纹计算                                                                                                                                                                                                                                                                     |
| `__tests__/offlineE2EECryptoBridge.test.ts` | 单元测试：覆盖信封加解密数据完整性、自定义口令隔离性、派生密钥确定性与设备根凭据生成机制                                                                                                                                                                                     |
| `__tests__/e2eeVectors.ts`                  | 测试支撑：读取 `shared/config/e2ee_noise_vectors.json`                                                                                                                                                                                                                       |
| `__tests__/noiseResponderDouble.ts`         | 测试支撑：独立写成的 Noise NK 响应方，只共用密码学原语库、不共用被测的协议代码                                                                                                                                                                                               |
| `__tests__/fakeDaemon.ts`                   | 测试支撑：一台用真实密码学完成自己那一半的桌面（握手、帧、会话遗忘、事件流分块、明文应答），其余测试经它走完整链路                                                                                                                                                           |

## 依赖

- `@noble/ciphers`、`@noble/hashes` — ChaCha20-Poly1305、SHA-256 / HMAC（精确钉版 2.2.0）
- `@noble/curves` / `@noble/hashes` — X25519 与指纹的 SHA-512（`curve.ts` 封装）
- `@shared/config/e2ee_noise_vectors.json` — 仅测试使用
- `@/lib/mobileRemote` — 调用方：`remoteFetch` 在握手后经 `sealedFetch` 发请求，`ensureMobileE2EE` 是握手入口
