# myrm_agent_relay 模块架构

## 架构概述

自托管中继的实现。纯 ASGI，原因是代理需要精确控制头列表、断开检测与背压。数据流：`asgi.py` 把手机的 HTTP 请求交给 `proxy.py`，后者经 `hub.py` 里的设备连接把请求变成 `OPEN` / `DATA` / `END` 帧发给桌面，再把桌面回的 `HEAD` / `DATA` / `END` 写回手机；`edge.py` 是进出中继的头与目标规则（信任边界），`pages.py` 是中继自己的应答，`auth.py` 管桌面认证。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `protocol.py` | 核心 | 线上格式：帧与 JSON 载荷的编解码、`Window`（每交换每方向的额度）；纯标准库 | ✅ |
| `config.py` | 核心 | `RelayConfig` 与命令行/环境变量解析；令牌过弱或缺失在启动时拒绝 | ✅ |
| `auth.py` | 核心 | 令牌检查（摘要比较、遍历全部令牌）、设备 id 规则、按客户端地址的失败限流（有界内存） | ✅ |
| `hub.py` | 核心 | `Hub`（在线设备，新连接顶旧连接，关闭码 4009）、`Device`（交换表、串行写、按帧路由、断开即全部失败）、`Exchange`（一次请求的响应头、正文队列与额度，慢手机让桌面停发） | ✅ |
| `edge.py` | 核心 | ASGI scope 的类型化读取；请求头规则（去逐跳头、去路由 cookie、限大小）与响应头规则（拒绝能拆分响应的值、不让桌面设置路由 cookie）；中继自己的应答发送 | ✅ |
| `pages.py` | 核心 | 中继自己的错误页与纯文本应答：浏览器得到中英双语 HTML，其余得到 JSON；统一的安全头 | ✅ |
| `proxy.py` | 核心 | 一个手机请求的完整往返：路由、校验、开交换、并行泵送请求体与响应、收尾时通知桌面 | ✅ |
| `asgi.py` | 核心 | `RelayApp`：`/healthz`、`/robots.txt`、桌面 WebSocket、`/d/<设备>` 落地与其余请求的分发 | ✅ |
| `__main__.py` | 入口 | `myrm-agent-relay` 命令：用 uvicorn 启动，WebSocket 消息上限与心跳是线上契约的一部分，访问日志默认关闭（路径里有会话 id） | ✅ |
| `__init__.py` | 门面 | 导出 `RelayApp`、`RelayConfig` | ✅ |

## 模块依赖

- `proxy.py` → `edge.py`、`hub.py`、`pages.py`、`protocol.py`；`asgi.py` → `proxy.py`、`hub.py`、`auth.py`、`edge.py`；`hub.py` → `protocol.py`；`protocol.py` 不依赖本包其他模块
- 上级：[../../_ARCH.md](../../_ARCH.md)
