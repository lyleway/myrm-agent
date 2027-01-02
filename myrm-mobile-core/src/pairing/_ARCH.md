# pairing 模块架构

[INPUT]
- 扫描到的配对链接（fragment 含 `e2ee`/`pair`，可能带 `/d/<device>` 中继前缀）
- 宿主声明的 `HostProfile`（profile_id、origin、通道、relay device id、已注册项目列表）
- 云端 SaaS `CloudHostProfile`（profile_id + HTTPS 控制平面 origin）
- 宿主实现的 `CredentialStore`；relay 302 响应

[OUTPUT]
- `PairingLinkInfo`：origin、通道、relay 设备、landing 请求 URL、落地后无前缀路径与脱敏 URL、桌面公钥、配对令牌及其未验签 claims
- `HostProfile` 校验与 `NormalizedProfile`
- `CloudHostProfile` 校验与 `/proxy/me/api/v1` 目标映射（拒绝 HTTP、路径/查询/用户信息、解码后路径越界）
- `RoutingCookieJar` 与 `RelayLandingResult`：仅接受同源单斜杠 Location、`myrm_device` host-only cookie（Path=/、HttpOnly、SameSite=Lax、HTTPS 必带 Secure）

[POS]
配对与宿主档案域。建立在浏览器与中继语义之上：URL fragment 永不发往服务器；自托管中继识别 `/d/<device_id>` 并在 landing 302 后把 API 请求发往无设备前缀路径；cookie 以宿主主机名为键隔离，Secure cookie 不通过 HTTP 发送；项目列表模型只有 id 与名称，不接受或构造宿主机路径。云端 SaaS 档案独立于 E2EE 配对，其 Bearer 令牌使用 `myrm-mobile-core:cloud:<profile_id>:bearer_token` 命名空间，绝不与自托管 `pair_token` / `desktop_public_key` 共用键。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 | I/O/P |
|------|------|-------|
| `mod.rs` | 聚合导出公开类型 | — |
| `credentials.rs` | UniFFI 回调接口 `CredentialStore`、自托管命名空间键与独立的 `myrm-mobile-core:cloud:<profile_id>:<field>` | — |
| `profile.rs` | `HostProfile`/`MobileChannel`/`RegisteredProject` 校验、origin 归一化、主机类型推断 LAN/Tailscale/PublicTunnel | — |
| `cloud.rs` | `CloudHostProfile` 校验（HTTPS origin）、API base URL 派生与 `/proxy/me/api/v1` 目标逃逸防护 | ✅ |
| `link.rs` | URL fragment 解析、percent 解码、relay `/d/<device>` 拆分与目标路径归一化、配对令牌 claims 解码（不验签） | ✅ |
| `relay_landing.rs` | 302 Location/Set-Cookie 严格校验、`RoutingCookieJar` 宿主隔离与 Secure 约束 | ✅ |

## 约束

- 中继链接必须 HTTPS 且设备 id 为 22–64 位 `[A-Za-z0-9_-]`；公共隧道非 HTTPS 拒绝；链路中出现反斜杠或控制字符拒绝。
- `sanitized_url` 只移除 fragment 中的 `pair` 参数，保留 `e2ee` 与其他参数；`original_url` 含令牌，不得记录日志或持久化。
- 中继 profile 的 `relay_device_id` 在客户端初始化时只为本宿主播种 `myrm_device` cookie（Secure 按 HTTPS 要求），不跨宿主注入；landing 302 校验成功后再以响应 cookie 确认/更新。
- `pair_token` 只是不透明字符串；客户端不验签，桌面每次请求校验 HMAC 签名与作用域。
