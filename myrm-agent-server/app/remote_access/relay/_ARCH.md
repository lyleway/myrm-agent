# relay 子包架构

## 架构概述

自托管中继的桌面一端：桌面主动拨出一条 WebSocket 到用户自己部署的中继（`myrm-agent-relay`），手机经中继访问桌面的移动控制面。桌面不监听任何入站端口，没有公网地址、不在 Cloudflare 后面也能被手机连上；和 Quick Tunnel 的区别是地址由用户掌握、重启不变、路径上只有用户自己的中继。

中继是一个桌面不信任的信使：它可能由别人运营，它报告的手机地址与 Host 都是不可信文本。所以每一条规则都在桌面一端执行，不靠中继过滤：

- **只放行移动面**（`policy.py`）：GET/HEAD 的页面与静态资源（`/mobile`、`/assets/`、`/icons/`、`/brand/`、`manifest.json`、`theme-init.js`、`sw.js`、`/api/i18n/deferred`），以及移动控制 API（沿用 `mobile_gate` 的路径判定与 E2EE 引导、配对路径；Cron/Tasks 与原生推送登记/注销同样按 `mobile_gate` 的精确路径与 HTTP 方法判定，前缀不整体放行）；桌面主人自己的设置（`/tunnel/`、`/tailscale/`、`/relay`）不可达；API 调用必须带非空 `X-E2EE-Session`（建立会话的两个引导接口除外），明文请求在这里就被拒，不依赖下游。
- **配对令牌不进网址**：配对链接把令牌和桌面公钥放在 `#` 之后（`../pairing_links.py::pairing_fragment`），浏览器不会把片段发给服务器、隧道或中继，手机只用片段里的公钥发起握手；查询串里出现 `pair` 键（任意大小写、百分号解码后）一律拒绝；目标超过 8192 字节、含控制字符、反斜杠、`#`、非法百分号、编码过的 `/ \ % NUL`、`//` 或点段（解码一次后）一律拒绝。
- **请求头是白名单**：`accept*`、`cache-control`、`content-*`、`if-*`、`range`、`origin`、`user-agent`、`x-e2ee-*`，`cookie` 只留合法的 `MYRM_LOCALE`；`host`、`x-forwarded-host`、`x-forwarded-proto` 由桌面按中继地址注入，`x-forwarded-for` 只在手机地址是合法 IP 时注入，否则手机能借转发头冒充本机客户端。
- **信任域由标记决定**：桌面给每个转发的请求加 `x-myrm-ingress: relay`，`trust_zone.resolve_admission_path` 在所有 Host 与转发头判断之前、仅当连接来自回环时认这个标记，得到 `AdmissionPath.RELAY`（远程暴露）。中继在内网、或报告手机地址为 127.0.0.1，都不会被当成本机。
- **端到端加密不变**：中继转发的是 E2EE 密文，页面与桌面之间的 Noise 会话不经中继解开（见 `../e2ee/_ARCH.md`）。

线上协议（二进制帧、64 KiB 单帧、256 KiB 信用窗口、`RESET` 码与 HTTP 状态的对应）与中继一端共用，由 `shared/config/relay_wire_vectors.json` 守同一组字节；协议细节见 `myrm-agent-relay/src/myrm_agent_relay/_ARCH.md`。

连接管理：一个读帧循环只解码并分发，每个手机请求在自己的任务里跑（同时最多 64 个），慢请求不拖慢别的请求；请求体由本地调用按自己的节奏拉取，信用在写进本地套接字之后才还给中继，响应只按中继给的信用发出，慢手机用背压拖住快桌面而不是在中继里堆数据。断线指数退避（1 到 60 秒，带抖动，连上 30 秒以上则重置）；被中继拒绝令牌、或同一设备号被另一台桌面顶掉（关闭码 4009）重试没有用，连接器停止并报 `failed`。停止连接器时以 1001 关闭套接字。

链接基址：手机要打开的链接（配对二维码、桌面端给出的手机控制页与接管链接）用 `core.infra.ingress.resolve_mobile_link_base`（已连上的中继 > 在线隧道 > 公网 Ingress > 同一 Wi-Fi 下可直达的本机局域网地址），中继形如 `{中继地址}/d/{设备号}`，只在连接成功时对外给出，未连上的中继会让二维码成为死链。分享与产物等任何人可能在别处打开的链接继续走 `resolve_public_link_base`，永远不会指向中继（中继只服务移动面，别的链接会打开一个拒绝页）。

## 已知限制

- 中继运营者若改动它提供的页面脚本，就能让页面不做 E2EE：自托管中继由用户自己信任；E2EE 防的是被动观察者与托管日志，不是恶意中继。
- 路径、查询串、状态码与响应头名对中继可见；只有请求体与响应体是密文。
- 语音输入 WebSocket（`/api/v1/ws/stt/*`）不支持经中继。
- 被截断的分块响应在手机一端看起来像正常结束。
- 中继对每个来源没有请求速率限制，只有流数与大小上限，外加守护进程鉴权失败的限流。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `protocol.py` | 核心 | 桌面一端的线上协议：帧、控制载荷的 JSON、信用窗口 `Window`；只实现桌面这一侧会收发的方向 | ✅ |
| `policy.py` | 核心 | 一个请求能否放行（`admit`）、送给本地 WebUI 的请求头（`upstream_headers`）、送回手机的响应头（`downstream_headers`） | ✅ |
| `config.py` | 核心 | 中继地址、令牌、设备号与开关的校验和持久化（`state_dir/webui/relay.json`，0600、原子替换）；明文 http 只允许非公网主机（回环、私网） | ✅ |
| `upstream.py` | 核心 | 调本机 WebUI 的池化流式客户端：不跟随重定向、不读环境代理、不解码响应体 | ✅ |
| `streams.py` | 核心 | 一个手机请求的全过程：策略裁决、本地调用、两个方向的帧与信用 | ✅ |
| `session.py` | 核心 | 一条套接字上的帧循环与并发流（上限 64）；循环结束时取消并等待全部流 | ✅ |
| `connector.py` | 核心 | 出站连接与重连退避、`LinkState`；令牌被拒与设备号被顶掉时停止 | ✅ |
| `manager.py` | 核心 | 进程级管理者：保存的设置、连接器任务、设置页看到的状态；所有变更经一把锁并整体替换连接器；沙箱部署没有中继 | ✅ |
| `__init__.py` | 门面 | 对外 re-export 管理者与状态类型 | ✅ |

## 模块依赖

- 依赖 `websockets`（出站 WebSocket）与 `httpx`（调本机 WebUI）
- 依赖 `app.remote_access.mobile_gate` 与 `app.remote_access.e2ee`：移动面路径判定与 E2EE 头名
- 依赖 `app.remote_access.trust_zone`：中继标记头与公网主机判断
- 被 `app/api/remote_access/relay.py`（设置接口）、`app/server/lifespan/`（启动恢复与关闭）、`app/core/infra/ingress.py`（链接基址）、`app/middleware/host_allowlist.py`（中继主机放行）消费
- 测试：`tests/remote_access/test_relay_*.py`；`test_relay_e2e.py` 在回环上放真中继、真连接器、真 E2EE 中间件，在中继前面放一个录制转发器，断言线上看不到明文与配对令牌；`test_relay_pairing_e2e.py` 在同一套装置上把本机 WebUI 换成服务器实际运行的中间件链与真实配对路由，手机经真中继从 Hub 走到接管链接并逐个续期，泄露的控制令牌够不到自己聊天以外的令牌，没有令牌的请求被拒，线上看不到任何一枚令牌；其中 `-m e2e` 的一条让手机一侧换成 Web 端自己的手机端代码（`src/lib/mobileRemote.ts` 与 `src/services/remoteAccess.ts`，由 bun 打成一个页面，`tests/support/phone_client.py`）在真实 Chromium 里走完同一条路，随附的越权尝试得到的都是 403，地址里不再留配对令牌
