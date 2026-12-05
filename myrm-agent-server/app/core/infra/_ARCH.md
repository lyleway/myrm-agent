# core/infra/

## 架构概述

端口、CORS、前端子进程启动等基础设施。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包入口与导出 | — |
| `background_task.py` | 模块 | 长期存活 asyncio 后台任务的「启动 + 失败观测」：`spawn_observed_task`（起任务并挂 done callback；被模块全局持有的任务即使崩溃也永不触发 asyncio 的 "never retrieved" 报告，只能靠回调取回异常记 ERROR；取消是正常关闭路径，不算失败） | ✅ |
| `cors_validator.py` | 模块 | CORS 配置和验证；`resolve_cors_origins` 在配置列表上追加桌面壳传入的自身前端源（端口读自 `frontend_port.desktop_frontend_port`），保证 WebView 端口变化时白名单同步 | ✅ |
| `frontend_launcher/` | 模块 | Next.js standalone 前端启动器，按阶段拆 4 个模块（common / checks / assets / ports）+ launcher（进程生命周期）：环境检测、端口协调、毒性环境变量清洗、崩溃重启。见 [frontend_launcher/_ARCH.md](frontend_launcher/_ARCH.md) | ✅ |
| `frontend_port.py` | 模块 | 前端在哪个端口的单一来源：桌面壳经环境变量 `MYRM_DESKTOP_FRONTEND_PORT` 传入（`desktop_frontend_port`，缺失、非数字或越界为 `None`），WebUI 启动器经 `register_frontend_launcher` 登记后每次现读 `launcher.port`（默认端口被占用会换端口，重启也可能再换，所以不缓存数字），启动器优先于环境变量；`frontend_port()` 在这两者都没有时返回 `None`，调用方须当「不知道」处理，不得猜 3000 | ✅ |
| `idle_handlers.py` | 模块 | Server-side idle task handlers: 上下文压缩实现（`register_all_idle_handlers`）。 | ✅ |
| `ingress.py` | 模块 | 公网 Ingress 单一解析入口；30s 内存缓存 + `invalidate_public_ingress_cache()`，避免 AuthMiddleware 每条 API 请求打 DB；`resolve_public_link_base(fallback)` 是他人或其他设备要打开的链接（分享、IM 按钮）的唯一 base 解析：在线隧道优先，其次 Ingress（控制平面注入或用户设置），最后 fallback（对话分享传请求来源），解析失败降级 fallback；`resolve_mobile_link_base(fallback)` 是手机要打开的移动控制页链接（配对二维码、桌面端给出的手机控制页与接管链接）的 base：已连上的自托管中继优先，其次在线隧道与 Ingress，再次同一 Wi-Fi 下可直达的本机局域网地址（`lan_link`），最后 fallback（中继与局域网地址只服务移动面，分享与产物等任何人可能在别处打开的链接不得指向它们） | ✅ |
| `ingress_requirement.py` | 模块 | 汇总已配置渠道与 Cron Webhook，判定是否需公网 Ingress；供 `/system/ingress-requirement` 与渠道 issues 补充。 | ✅ |
| `lan_link.py` | 模块 | 手机在同一 Wi-Fi 下打开前端的地址：`resolve_lan_link_base` 取 `frontend_port()` 与 harness `get_local_ip()`（私有局域网地址，没有则为空），并对该地址:端口做一次 0.5s 的 TCP 连接自检，连得上才给 `http://地址:端口`，否则返回空串。自检证明前端确实绑在该地址上（前端默认只绑回环，开启远程访问才绑全部网卡），不证明路由可达（路由器的客户端隔离、防火墙在本机看不到）；这是 `resolve_mobile_link_base` 的最后一档，不改变任何信任判定（局域网手机经前端转发后与公网入口同判为远程暴露，依赖前端只透传 `x-forwarded-host`） | ✅ |
| `tls_config.py` | 模块 | Enterprise TLS configuration bridge (DB→env var sync for MYRM_TLS_STRICT; applies to TLS contexts built afterwards; a runtime toggle retires the model transport's shared clients so the next model request follows it, while a client another component already holds keeps its context until a restart). | ✅ |
| `ws_origin_guard.py` | 模块 | WebSocket Origin guard：浏览器 Origin 须在 `cors_origins` 白名单内，否则握手前以 4003 拒绝；无 Origin（非浏览器）与凭配对语音票据放行的握手不查白名单（手机页面的源是它自己的隧道地址，静态白名单写不出来；票据是只有该页面持有的显式凭据，外站页面没有环境凭据可借用）；环回与会话等环境信任放行的握手照常查 | ✅ |
