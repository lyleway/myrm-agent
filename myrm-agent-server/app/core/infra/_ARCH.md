# core/infra/

## 架构概述

端口、CORS、前端子进程启动等基础设施。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包入口与导出 | — |
| `background_task.py` | 模块 | 长期存活 asyncio 后台任务的「启动 + 失败观测」：`spawn_observed_task`（起任务并挂 done callback；被模块全局持有的任务即使崩溃也永不触发 asyncio 的 "never retrieved" 报告，只能靠回调取回异常记 ERROR；取消是正常关闭路径，不算失败） | ✅ |
| `cors_validator.py` | 模块 | CORS 配置和验证；`resolve_cors_origins` 在配置列表上追加桌面壳经 `MYRM_DESKTOP_FRONTEND_PORT` 传入的自身前端源，保证 WebView 端口变化时白名单同步 | ✅ |
| `frontend_launcher/` | 模块 | Next.js standalone 前端启动器，按阶段拆 4 个模块（common / checks / assets / ports）+ launcher（进程生命周期）：环境检测、端口协调、毒性环境变量清洗、崩溃重启。见 [frontend_launcher/_ARCH.md](frontend_launcher/_ARCH.md) | ✅ |
| `idle_handlers.py` | 模块 | Server-side idle task handlers: 上下文压缩实现（`register_all_idle_handlers`）。 | ✅ |
| `ingress.py` | 模块 | 公网 Ingress 单一解析入口；30s 内存缓存 + `invalidate_public_ingress_cache()`，避免 AuthMiddleware 每条 API 请求打 DB；`resolve_public_link_base(fallback)` 是他人或其他设备要打开的链接（分享、IM 按钮）的唯一 base 解析：在线隧道优先，其次 Ingress（控制平面注入或用户设置），最后 fallback（对话分享传请求来源），解析失败降级 fallback；`resolve_mobile_link_base(fallback)` 是手机要打开的移动控制页链接（配对二维码、桌面端给出的手机控制页与接管链接）的 base：已连上的自托管中继优先，其余同上（中继只服务移动面，别的链接不得指向它） | ✅ |
| `ingress_requirement.py` | 模块 | 汇总已配置渠道与 Cron Webhook，判定是否需公网 Ingress；供 `/system/ingress-requirement` 与渠道 issues 补充。 | ✅ |
| `tls_config.py` | 模块 | Enterprise TLS configuration bridge (DB→env var sync for MYRM_TLS_STRICT; applies to TLS contexts built afterwards; a runtime toggle retires the model transport's shared clients so the next model request follows it, while a client another component already holds keeps its context until a restart). | ✅ |
| `ws_origin_guard.py` | 模块 | WebSocket Origin guard. | ✅ |
