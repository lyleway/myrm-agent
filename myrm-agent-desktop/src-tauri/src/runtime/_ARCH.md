# runtime 模块架构

[INPUT]
- config（POS: BackendConfig / FrontendConfig / SystemConfig）

[OUTPUT]
- Python Sidecar 启停与健康检查、进程内 axum 静态 SPA 服务（127.0.0.1:13000）
- Appshot / Voice PTT / Inline Input 全局快捷键

[POS]
Tauri 主进程 Sidecar 与系统运行时层。

## 架构概述

Tauri 主进程内的 Sidecar 与系统运行时层：Python 进程生命周期、进程内静态 SPA 服务、全局快捷键、Setup Token、端口检测。

父模块：[../../_ARCH.md](../../_ARCH.md) · [../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `mod.rs` | 核心 | 模块聚合、`TOXIC_ENV_VARS` 毒性环境变量黑名单、`suppress_console_window`、`spawn_backend_monitors`/`stop_backend_monitors`（watchdog+wake 统一挂载/停挂，幂等替换） | ✅ 
| `sidecar_path.rs` | 核心 | 随包 Sidecar 的启动位置：入口可执行文件（资源目录 `binaries/myrmagent-backend/`，PyInstaller `--onedir` 目录树；Linux AppImage 下在同前缀的 `share/<product>/` 里；缺失或 0 字节时返回带构建指引的错误）与工作目录（应用本地数据目录下的 `backend/`，归应用所有、可写、跨启动稳定：后端把 `.myrm/` 状态目录默认建在工作目录里，继承外壳的启动目录则会是 Finder 下只读的 `/`、AppRun 切进的只读 `usr`、Windows 的安装目录）。目录布局在 Rust 侧的唯一定义点，与 `sidecar/build.py`、`tauri.conf.json` 的一致性由 `tests/architecture/test_desktop_sidecar_layout.py` 守住 | ✅ |
| `python_backend.rs` | 核心 | Python Sidecar 启动（release 经 `sidecar_path` 定位随包可执行文件并给它应用私有的工作目录）、就绪探测（`BACKEND_STARTUP_TIMEOUT` 120 s，超时终止子进程；前端就绪门禁的桌面预算必须长于它，`verify-launch-contract.sh` 校验），停机序列经 `python_backend_stop`；向 sidecar 注入帷幕桥 `MYRM_CURTAIN_STATE_FILE`、离席 runtime 桥 `MYRM_DESKTOP_RUNTIME_FILE`、spawn fallback `MYRM_LOCKED_USE_ENABLED`、壳身份 `MYRM_SHELL_PID`（server 据此判定帷幕主人存活，同时作为 sidecar 启动时补全 PATH 的门控——GUI 启动的 macOS 应用只继承 launchd 极简 PATH，补全在 server 侧 `app/startup/desktop_path.py` 完成）；启动前同步 `desktop_runtime.json`；存在已验证本机受管服务时不 spawn sidecar 只做健康探测，存在无法验证的冲突身份时拒绝拉起；`get_backend_status` 对受管服务实时健康探测而非硬返 running；端口被受管服务占用时拒绝接管 | ✅ |
| `python_backend_stop.rs` | 核心 | 后端优雅停机序列层 `graceful_stop_backend`（停 monitors → 仅当 `backend.process` 持有本桌面存活的子进程且未接入受管服务时才向实际运行端口 POST `/api/v1/system/shutdown` → 等待自退 → 兜底强杀后端及此刻仍挂在它名下的后代），全部停机路径共享；退出/重启桌面绝不停机外部受管服务，端口取 `BackendConfig::from_system_config` 而非裸 `api_port` | ✅ |
| `watchdog.rs` | 核心 | 后端崩溃/假死/句柄压力监控与指数退避重启（进程在但 `/health` 连续失败、或 `/health/pressure` 的 fd_count ≥ 8192 时先杀树再重启；stop_backend_monitors 停挂，支持 wake_notify 快速快检） | ✅ |
| `wake.rs` | 核心 | 系统休眠唤醒侦测器（单调时钟时间跃迁 + 原生通知）与两阶段自愈协调器（cancel 走 watch channel，停挂不丢消息） | ✅ |
| `remote_follow.rs` | 核心 | Remote 跟随标记文件（`remote_follow.json` 布尔意图）；`get/switch_remote_follow` IPC（切换唯一入口：切 remote 只落 flag 并广播，绝不停止已启用的本地托管；切回本地时重新异步探测受管服务身份：Verified 不另起 sidecar/监控，UnverifiedConflict 明确拒绝拉起，None 才启动 sidecar 并重挂监控；编排成功才落 flag、失败零 flag 副作用；完成后广播 `app:connections-changed`）；setup 期 defer 判定（纯云端启动不拉起本地后端） | ✅ |
| `local_service.rs` | 核心 | 受管本机服务的独立身份校验：读取数据目录 `service_owner.json`（schema/kind/pid/boot/started/host/port/data_dir/instance_id）并对回环 `/api/v1/health` 的 `service_identity` 逐字段比对；三态 `LocalServiceProbe`（None / Verified / UnverifiedConflict）与共享 `LocalServiceState`（Arc<Mutex>），存在文件但畸形/过期/不匹配时明确拒绝接管而非跌回拉 sidecar；供桌面异步探测、remote_follow 重探测、静态 SPA 动态注入 `tauriBackendPort`、健康探测/迁移/幸存者诊断联动 | ✅ |
| `update_safety.rs` | 核心 | Updater 签名安全态只读查询（`get_updater_safety` IPC，四态稳定字符串；校验逻辑零触碰） | ✅ |
| `setup_token.rs` | 核心 | WebUI Remote Setup Token IPC | — |
| `port.rs` | 工具 | 端口占用检测 | — |
| `product_origin.rs` | 核心 | 产品页来源：发布版是 `http://127.0.0.1:13000`（固定回环静态服务端口），开发版取 `build.devUrl`（主窗口直连它，子窗口须同源，否则浏览器存储各成一套）。`exact_origin()` 给 ACL 的 Remote 能力一个无通配的精确来源，`page_url()` 构造子窗口页面地址——路径段与查询值一律百分号编码，动态值（如会话 ID）出不了各自的位置；`standalone_root(port)` 是静态 SPA 的首页地址，`app/setup.rs` 在静态服务应答后用它导航主窗口。`app/setup.rs` 构造并 `manage`，宠物浮层与会话窗口经 `State` 取用 | ✅ |
| `static_server.rs` | 核心 | 进程内静态 SPA 服务：axum 在 `127.0.0.1:13000` 托管 Vite `dist/`（`assets/*` immutable、`index.html`/`sw.js` no-store、SPA 回退、后端命名空间 JSON 404、防路径穿越），启动前做完端口幸存者诊断，`StaticFrontend` 管理优雅停机；`SpaState` 持有共享 `LocalServiceState` 并在每次请求动态读取已验证端口，仅在 `index.html` 注入 `window.MYRM_RUNTIME_CONFIG.tauriBackendPort`，静态资产不注入 | ✅ |
| `survivor_diag.rs` | 核心 | 端口幸存者跨平台命令行与路径诊断、安全 Re-kill 自愈回收与 TCP 释放确认；命令行带 `--service` 的受管服务进程返回 `ManagedService` 并拒绝强杀 | ✅ |
| `process_registry/` | 核心 | 桌面受管进程注册中心（多 Sidecar 全生命周期追踪） | ✅ |
| `inline_input.rs` | 核心 | Inline Input 全局快捷键与 paste_back | ✅ |
| `appshot/` | 核心 | Appshot 截屏、Voice PTT、窗口 toggle | ✅ |

## 依赖

- `config` — BackendConfig / FrontendConfig / SystemConfig
