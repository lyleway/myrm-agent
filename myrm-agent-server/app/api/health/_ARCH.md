# api/health/

## 架构概述

健康检查与就绪探针 HTTP 层。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包入口与导出 | — |
| `browser.py` | 模块 | 浏览器运行时健康端点：`/browser` 健康（只读：经 `peek_global_browser_pool` 看已在运行的池，绝不为观察而创建，池尚未启动时按空闲池报 `healthy`、0 个浏览器；池健康读取失败降级为 `unhealthy` 并记 warning 日志）、`/browser/doctor` 诊断（把 server 自有的 `extension_relay` 检查作为 `run_doctor` 的 `extra_checks` 传入，relay 行计入报告与 summary）、`/browser/orphans` GET/DELETE（统一 automation 扫描 + confirm 安全门 + 联动沙箱与临时 profile 目录清理、两类目录的空间释放求和透出（预览与清理共用 harness 默认年龄阈值，预览数即清理数）+ 两类目录的 failed 合并透传；失败时先 `logger.exception` 记录根因再返回通用 500）、云/代理连通性测试 | ✅ |
| `memory.py` | 模块 | Memory diagnostics API. | ✅ |
| `liveness.py` | 模块 （响应含 `backgroundShellJobCount` 供桌面重启保护判断后台 shell 任务）| Agent 全局存活状态 SSOT 端点（`GET /api/v1/health/liveness`），聚合 Agent 活跃会话、不经 gateway 的进行中 agent 运行（cron / 看板 / IM 渠道 / eval 运行 + 已脱离子代理，`agents.backgroundRunCount`）与易失内存后台 shell 任务（`backgroundShellJobCount`，任一非零即 `busy`；落盘持久化 `pendingOutboundCount` 不纳入 busy）、渠道健康、内存压力、`gatewayRuntime` 零载荷 vitals；gateway 异常时 `state=degraded`；`metrics_enabled` 时刷新 Prometheus `myrm_gateway_*` gauges | ✅ |
| `router.py` | 路由 | HTTP 路由处理器（含 health/readiness（数据库就绪时通知后台预热在首屏加载后启动）、`/health` 的 `system_status` 透出数据库与向量库降级标志，并对严格直连回环请求（回环 peer + 回环 Host + 无转发头 + `AdmissionPath.LOOPBACK_DIRECT`，反代/Tunnel/Tailscale Serve/Relay 不返回）附带已发布服务身份 `service_identity`（instance_id/pid/boot/started，供桌面受管服务独立校验）、`/health/info` 系统配置、数据驻留 `data_region` 与可选语音包安装状态透出（`importlib.util.find_spec` 判定，不导入可选包、不初始化分词器：桌面壳在首屏加载期间请求本端点，事件循环上的导入会拖住所有请求）；doctor 经 `health_snapshot` 采集、`health_alert_policy` fail-only SSE；挂载 browser 等子路由；`GET /health/resources` 只读报告各资源状态（不接受恢复参数，数据库从备份恢复只在启动阶段发生）；`POST /health/database/safe-purge` 会话清空（无可选参数），有会话运行中返回 409） | ✅ |
| `pressure.py` | 模块 | 用户态资源压力端点（`GET /api/v1/health/pressure`）：内存 level 直读 harness monitor、data_dir 磁盘 85/95 诚实阈值、失败 unknown 降级 | ✅ |
| `update_status.py` | 模块 | Stack Update 真相端点（`GET /api/v1/health/update-status`）：版本比对主信号、rev-list 备援、FIXED/OTHER 与 is_security 安全分组、prebuilt 启动摘要、cloud 诚实未知；默认 1 小时缓存，支持 force=true 实时穿透探针与并发 Singleflight 任务复用锁 | ✅ |
