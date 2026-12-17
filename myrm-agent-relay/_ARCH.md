# myrm-agent-relay 模块架构

## 架构概述

自托管中继：桌面（daemon）主动向它建立一条出站 WebSocket，手机的浏览器访问中继的公网地址，中继把手机的 HTTP 请求沿这条连接转给桌面、把应答转回来。桌面因此不必开端口、不必装隧道客户端，也不必依赖第三方的免费隧道。中继不认识任何应用路径：手机能访问什么、哪些请求必须是 E2EE 密文，都由桌面一侧的连接器（`myrm-agent-server/app/remote_access/relay/`）判定，中继被攻破或由别人运营时，这条边界仍在桌面手里。

```
手机浏览器 ──https──▶ 中继（本包） ◀──wss（桌面主动拨出）── 桌面连接器 ──http──▶ 本机 WebUI
```

### 中继看得到与看不到的

- 看得到：手机与桌面的 IP、连接时间与流量大小、请求的方法、路径与查询串（含会话 id）、请求与响应的头、状态码。
- 看不到：请求与响应的正文（API 一律 E2EE 封装，见 `myrm-agent-server/app/remote_access/e2ee/_ARCH.md`）与配对令牌（只在二维码链接的 `#` 片段里，片段从不发给服务器，之后只以密文头出现）。
- 页面与静态资源（HTML、脚本、样式）是公开内容，不加密；因此**中继的运营者必须是你信任的人（通常就是你自己）**：恶意的中继可以改写下发给手机的页面脚本。E2EE 防的是被动的观察者与托管商日志，不是把页面脚本交给对方的运营者。

### 协议（`myrm-relay.v1`）

桌面 `GET /v1/daemon?device=<设备 id>`，带 `Authorization: Bearer <token>` 与 WebSocket 子协议 `myrm-relay.v1`。一条连接承载许多并发的 HTTP 交换（stream），每条二进制消息是 `类别(1 字节) | stream(4 字节大端) | 载荷`：

| 类别 | 方向 | 载荷 |
|------|------|------|
| `OPEN`(1) | 中继 → 桌面 | JSON：`method`、`target`（手机发来的原样请求目标）、`headers`、`peer` |
| `DATA`(2) / `END`(3) | 双向 | 正文分块（≤ 64 KiB）/ 正文结束 |
| `HEAD`(4) | 桌面 → 中继 | JSON：`status`、`headers` |
| `RESET`(5) | 双向 | JSON：`code`（`cancelled` `timeout` `forbidden` `upstream_failed` `too_large` `busy` `protocol`）与 `message` |
| `CREDIT`(6) | 双向 | u32：接收方允许发送方再放多少字节的 `DATA` |

流控：每个方向每个 stream 的窗口 256 KiB，接收方在**对端写出之后**才补额度，所以慢手机会让快桌面停下，而不是让中继缓冲；桌面不守额度（多发）的 stream 被 `RESET protocol` 掐断。两端靠 `shared/config/relay_wire_vectors.json`（逐帧字节与畸形输入）互证。

### 路由与认证

- 桌面认证：Bearer 令牌（至少 24 个字符，`MYRM_RELAY_TOKEN` 或 `--token-file`，逗号或换行分隔多个以便轮换），比较在 SHA-256 摘要上做、遍历全部令牌；同一客户端地址 60 秒内失败 10 次后暂时拒绝（连正确的令牌也拒）。设备 id 是 22 至 64 个 `[A-Za-z0-9_-]`，同一 id 的新连接顶掉旧连接（旧连接以关闭码 4009 结束，连接器据此不再重连）。
- 手机路由：二维码链接指向 `/d/<设备 id>/mobile#…`，中继在这一跳设置 `myrm_device` cookie（HttpOnly、SameSite=Lax、30 天，https 下带 Secure）后 302 到 `/mobile`；此后手机的请求不带设备 id，路径与桌面解码出的路径逐字相同（E2EE 帧绑定了路径）。重定向目标只允许一个前导斜杠、不含反斜杠，不会成为开放重定向。
- 中继自身端点：`/healthz`、`/robots.txt`。

### 限额（均可由命令行调整）

| 项 | 默认 |
|----|------|
| 请求正文 | 16 MiB（声明的 `Content-Length` 超限直接拒，流式超限中途掐断并通知桌面） |
| 请求头 | 16 KiB、100 个 |
| 每台桌面并发交换 / 全局 | 64 / 1024 |
| 等桌面给出响应头 | 120 秒 |
| 响应流静默 | 300 秒 |

### 部署

镜像不含状态，重启只会让桌面按退避重连。中继自己不终结 TLS：放在会终结 TLS 的反向代理后面（浏览器必须走 https，桌面的连接器对公网中继也只接受 `https://`）。

```bash
docker build -t myrm-agent-relay myrm-agent-relay
docker run -d --name myrm-relay --restart unless-stopped -p 127.0.0.1:8787:8787 \
  -e MYRM_RELAY_TOKEN="$(openssl rand -hex 32)" myrm-agent-relay
```

Caddy 一行配置（自动签发证书、WebSocket 默认可用）：

```
relay.example.com {
    reverse_proxy 127.0.0.1:8787
}
```

用 nginx 时要关闭对该位置的缓冲并放行升级头（`proxy_buffering off; proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade"; proxy_read_timeout 3600s;`），否则事件流会被攒包。反向代理与中继不在同一台机器上时，用 `--forwarded-allow-ips` 列出代理的地址，让失败限流按真实客户端地址计。在桌面的「设置 → 系统 → 访问地址 → 自己的中继」里填入 `https://relay.example.com` 与令牌，状态变成「已连接」后即可扫码。

轮换令牌：把新令牌追加进 `MYRM_RELAY_TOKEN`（逗号分隔），逐台桌面改成新令牌，再删去旧令牌。

## 已知限制

- 手机上的语音输入走 WebSocket（`/api/v1/ws/stt/*`），中继不转发升级请求，经中继不可用。
- URL 的路径、查询串、头与状态码对中继可见；带重定向的 POST 会失败（E2EE 帧绑定路径）。
- 正文被中途截断而响应是分块编码时，手机看到的是一次正常结束；E2EE 事件流靠回合终止事件的看门狗发现。
- 中继对每个请求不做按来源地址的速率限制，只有流数量、体积与时间的上限，以及对桌面认证失败的限流；公网部署请在反向代理层限速。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `pyproject.toml` / `uv.lock` | 配置 | 依赖（uvicorn、websockets）、`myrm-agent-relay` 命令、ruff/mypy/pytest 配置 | - |
| `Dockerfile` / `Dockerfile.dockerignore` | 部署 | 两阶段镜像，非特权用户，`/healthz` 健康检查 | - |
| `src/myrm_agent_relay/` | 核心 | 中继实现 · [_ARCH.md](src/myrm_agent_relay/_ARCH.md) | ✅ |
| `tests/` | 测试 | 真实 uvicorn 套接字加一个手写帧的假桌面（见下） | ✅ |

测试：`harness.py` 用真实 uvicorn 起中继、用手写帧的 `FakeDaemon` 扮演桌面，所以断开检测、背压与头解析都是真的；`test_protocol.py`（共享向量与 `Window`）、`test_edge.py`（头与目标规则，逐函数）、`test_relay_landing.py`（落地、路由与拒绝）、`test_relay_forwarding.py`（请求与响应的透传与剥离）、`test_relay_streams.py`（流式、背压、断开、重置、超时与限额）、`test_relay_daemon.py`（桌面认证、顶替与协议违规）、`test_config_and_auth.py`（配置与令牌检查、失败限流）。

## 模块依赖

- 运行时只依赖 `uvicorn` 与 `websockets`；不依赖 harness 或 server
- 与桌面连接器共享的字节契约：`shared/config/relay_wire_vectors.json`
- CI：`.github/workflows/relay-test.yml`（ruff、strict mypy、pytest、镜像构建并启动后探活）
