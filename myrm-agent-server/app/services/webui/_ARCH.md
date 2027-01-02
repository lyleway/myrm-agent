# webui 服务模块

## 架构概述

WebUI 辅助服务：二维码/URL 组装、Open Graph 链接预览抓取，以及**本地/远程单机**下的浏览器会话认证（admin 密码 + httpOnly Cookie）。

认证由控制平面处理的 **Sandbox 部署**不在此包实现。

## 文件清单

| 文件 | 职责 |
|------|------|
| `qrcode.py` | 二维码与访问 URL |
| `og_metadata.py` | Open Graph 元数据抓取，服务端代理绕过浏览器 CORS。经 harness `secure_get` 发起：只连被校验过的公网地址，重定向逐跳校验、最多 3 跳；运营方写进 `MYRM_ALLOWED_INTERNAL_HOSTS` 的主机是唯一例外，任何部署模式都一样（调用方与代理是不同的主体，局域网客户端也能打到这个端点）。响应流式读取，读满 64 KiB 即停；整个交换有 10 秒期限，因为读超时每收到一个字节就重新计时。任何失败（含被拒的地址）都只返回 `{"url": url}`，端点不区分「被拒」与「连不上」。结果（含失败）进 256 条、1 小时的 LRU 缓存 |
| `admin_store.py` | `~/.myrm/webui/admin.json` 管理员凭据 |
| `passwords.py` | scrypt 密码哈希 |
| `entry_link.py` | 一次性令牌链接在前端上的落点：`entry_path(token)` 按是否已有管理员选页——尚无管理员为设置页 `/auth/setup?token=`（唯一能创建管理员的页面），已有管理员为登录页 `/auth/login?token=`（用令牌换会话；设置页在已有管理员的实例上只会拒绝并烧掉令牌）。登录页顶替不了设置页：它只在主机报告尚未设置时才把访客转去设置页，而只有远程模式的主机会这样报告，本地主机报告已设置，且尚无管理员时令牌兑换会被拒。出现不经 `entry_path` 签发、却要落在登录页的无管理员入口（手工拼接或第三方生成的链接）时，重新评估让登录页的令牌分支按 `/webui/auth/protection` 的 `admin_configured`、而不是状态接口的 `is_setup_done` 分流。设置令牌的签发接口与启动横幅共用它，两处不会各拼各的 |
| `temp_token.py` | setup 临时令牌（内存 + 磁盘，含 `WEBUI_SETUP_TOKEN`，该变量只在尚无管理员时登记）。令牌只在签发时的凭据代际内有效：管理员创建前为空代际，之后为会话签名密钥指纹（`session_key_fingerprint`）；签发、校验、兑现前都先清掉过期与代际不符的令牌，所以创建管理员、改密、已有管理员时开启密码保护都会让未兑现的令牌立即失效；尚无管理员时轮换密钥与只轮换配对密钥都不动令牌 |
| `session.py` | 签名会话 Cookie `myrm_webui_session`；`rotate_session_signing_key` 改密后失效旧 Cookie；`session_key_fingerprint` 给出当前签名密钥的不保密标识，每次轮换都会变；会话与配对（`app/remote_access/pairing.py`）两把签名密钥的轮换与首次生成都是 `write_bytes` 再 `chmod`，不是原子写：安全前提是签发、验签与轮换的全部调用点都在事件循环线程上、且只有单进程，把鉴权或密钥读写移出事件循环线程、或让带本地登录的 WebUI 在多线程或多进程下运行之前，先改用 `myrm_agent_harness.infra.atomic_write.atomic_write`（否则读取方读到被截断的文件会重新生成密钥，全部会话或令牌无故失效） |
| `auth_service.py` | 认证状态解析、setup/login/logout；管理员密码的三处校验（登录、改密码、关闭保护）共用 `verify_admin_password` 与同一份失败预算：按客户端 IP 经 `FailedAttemptGuard` 节流（5 次/60 秒锁定），锁定期间先拒绝、不再计算哈希（`AdminPasswordLockedError`），锁定生效时经 `services/audit/lockout_events.py` 上报；凭据只经唯一出口 `_revoke_credentials` 撤销，顺序固定：先轮换密钥（session 签名键、`pairing.rotate_pairing_key`；已有管理员时未兑现的 setup 令牌随签名键轮换一并失效），再经 `connection_registry` 断开该类已建立的实时连接，再按被撤销的凭据类别清理本机原生推送设备登记（`core/web_push/native_push.py`），最后经 `services/audit/revocation_events.py` 上报；改密码撤销浏览器与配对两类，开启密码保护撤销三类（含开放网络），关闭保护不撤销；`change_password` 与 `update_protection_enabled` 因此是协程 |
| `access_policy.py` | API 是否要求 WebUI 会话 + Cookie 解析 |
| `protection_store.py` | `require_password` GUI 开关持久化 |
| `pending_setup_store.py` | 单槽 `pending_setup.json`，只存最近签发的一枚（兑现或清掉任何一枚都会删掉它，另一枚仍有效的令牌因此重启后不恢复，需重新签发）：磁盘上的 setup token 连同过期时间与签发时的凭据代际（`SetupToken`）；没有代际记录、字段类型不对、内容不是 JSON 对象或已损坏的文件不恢复（令牌服务在模块导入时读取它，读取失败一律返回空而不抛错） |

## HTTP 路由

见 `app/api/webui/auth_routes.py`（挂载在 `/webui` 前缀下）。

LAN 开启密码保护时，`access_policy.local_api_requires_session()` 同时约束 HTTP（`identity`）与 WebSocket（`WsAuthMiddleware`）；手机控制面是例外：局域网手机凭密封的配对令牌（语音 WebSocket 为票据）入场、不经登录，放行判断见 `app/remote_access/mobile_gate.py::resolve_pair_identity`。
