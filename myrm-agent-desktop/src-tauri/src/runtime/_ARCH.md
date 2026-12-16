# runtime 模块架构

[INPUT]
- config（POS: BackendConfig / FrontendConfig / SystemConfig）

[OUTPUT]
- Python / Next.js Sidecar 启停与健康检查
- Appshot / Voice PTT / Inline Input 全局快捷键

[POS]
Tauri 主进程 Sidecar 与系统运行时层。

## 架构概述

Tauri 主进程内的 Sidecar 与系统运行时层：Python/Next.js 进程生命周期、全局快捷键、Setup Token、端口检测。

父模块：[../../_ARCH.md](../../_ARCH.md) · [../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `mod.rs` | 核心 | 模块聚合、`TOXIC_ENV_VARS` 毒性环境变量黑名单、`suppress_console_window`、`spawn_backend_monitors`/`stop_backend_monitors`（watchdog+wake 统一挂载/停挂，幂等替换）、`spawn_frontend_monitor`/`stop_frontend_monitor`（前端看护槽位，幂等替换） | ✅ |
| `sidecar_path.rs` | 核心 | 随包 Sidecar 的启动位置：入口可执行文件（资源目录 `binaries/myrmagent-backend/`，PyInstaller `--onedir` 目录树；Linux AppImage 下在同前缀的 `share/<product>/` 里；缺失或 0 字节时返回带构建指引的错误）与工作目录（应用本地数据目录下的 `backend/`，归应用所有、可写、跨启动稳定：后端把 `.myrm/` 状态目录默认建在工作目录里，继承外壳的启动目录则会是 Finder 下只读的 `/`、AppRun 切进的只读 `usr`、Windows 的安装目录）。目录布局在 Rust 侧的唯一定义点，与 `sidecar/build.py`、`tauri.conf.json` 的一致性由 `tests/architecture/test_desktop_sidecar_layout.py` 守住 | ✅ |
| `python_backend.rs` | 核心 | Python Sidecar 启动（release 经 `sidecar_path` 定位随包可执行文件并给它应用私有的工作目录）、就绪探测（`BACKEND_STARTUP_TIMEOUT` 120 s，超时终止子进程；前端就绪门禁的桌面预算必须长于它，`verify-launch-contract.sh` 校验），停机序列经 `python_backend_stop`；向 sidecar 注入帷幕桥 `MYRM_CURTAIN_STATE_FILE`、离席 runtime 桥 `MYRM_DESKTOP_RUNTIME_FILE`、spawn fallback `MYRM_LOCKED_USE_ENABLED`、壳身份 `MYRM_SHELL_PID`（server 据此判定帷幕主人存活，同时作为 sidecar 启动时补全 PATH 的门控——GUI 启动的 macOS 应用只继承 launchd 极简 PATH，补全在 server 侧 `app/startup/desktop_path.py` 完成）；启动前同步 `desktop_runtime.json` | ✅ |
| `python_backend_stop.rs` | 核心 | 后端优雅停机序列层 `graceful_stop_backend`（停 monitors → POST `/api/v1/system/shutdown` → 等待自退 → 兜底强杀后端及此刻仍挂在它名下的后代），全部停机路径共享 | ✅ |
| `node_runtime.rs` | 核心 | 随包 Node.js 运行时的定位：`tauri.conf.json#bundle.externalBin` 的 `binaries/myrm-node` 落地在主程序可执行文件同级（macOS `Contents/MacOS/`、Windows 安装目录、AppImage `usr/bin/`；开发构建里 `tauri-build` 复制到 `target/<profile>/`），缺失或 0 字节时返回带取包指引的错误，**不回退到 PATH 里的 `node`**（Finder / 开始菜单启动的应用拿不到用户 shell 的 PATH，回退会把打包缺陷藏到用户机器上才暴露）。名称与 `scripts/fetch_node_runtime.py`、`tauri.conf.json` 的一致性由 `tests/architecture/test_desktop_node_runtime.py` 守住 | ✅ |
| `nextjs_frontend.rs` | 核心 | Next.js Standalone 进程（Tauri 启动时始终自启），由 `node_runtime` 定位的随包 Node.js 以 `--require ./scripts/front-door-peer-hook.cjs` 预加载前门钩子后启动 `server.js`：钩子把真实 TCP 对端追加到 `X-Forwarded-For`，后端据此分清局域网设备与外网访客。产物里缺钩子或是 0 字节时返回带重建指引的错误并拒绝启动，不让后端读到访客自填的转发链；用 `./` 相对路径：子进程工作目录就是 standalone 目录，钩子路径与资源目录的绝对路径写法无关；不带 `./` 的相对路径会被 Node 当模块名，实测 node 直接启动失败。钩子随产物交付靠 `next.config.ts` 的追踪清单，与前端、Python 启动器、发布工作流的引用一致性由 `tests/architecture/test_front_door_peer_hook.py` 守住；定位函数的单测在文件内（`cargo-check.sh` 的 `runtime::nextjs_frontend`）；`stop_frontend` 仅供 `app/lifecycle.rs` 在停机时内部调用，不是 IPC 命令 | ✅ |
| `watchdog.rs` | 核心 | 后端崩溃/假死/句柄压力监控与指数退避重启（进程在但 `/health` 连续失败、或 `/health/pressure` 的 fd_count ≥ 8192 时先杀树再重启；stop_backend_monitors 停挂，支持 wake_notify 快速快检） | ✅ |
| `frontend_watchdog.rs` | 核心 | Next.js 前端崩溃/假死看护：10s 健康检查、连续 3 次无响应判定、5/15/60s 退避、5 分钟 3 次上限；发出 frontend-crash / frontend-restarted / frontend-crash-loop 并同步托盘状态；重启成功后把主窗口导航回 `ProductOrigin::standalone_root` | ✅ |
| `wake.rs` | 核心 | 系统休眠唤醒侦测器（单调时钟时间跃迁 + 原生通知）与两阶段自愈协调器（cancel 走 watch channel，停挂不丢消息） | ✅ |
| `remote_follow.rs` | 核心 | Remote 跟随标记文件（`remote_follow.json` 布尔意图）；`get/switch_remote_follow` IPC（切换唯一入口：切 remote 优雅停本地后端、切回本地重启并重挂监控；编排成功才落 flag——失败零 flag 副作用，flag 与真实进程态永不不一致；完成后广播 `app:connections-changed`）；setup 期 defer 判定 | ✅ |
| `update_safety.rs` | 核心 | Updater 签名安全态只读查询（`get_updater_safety` IPC，四态稳定字符串；校验逻辑零触碰） | ✅ |
| `setup_token.rs` | 核心 | WebUI Remote Setup Token IPC | — |
| `port.rs` | 工具 | 端口占用检测 | — |
| `product_origin.rs` | 核心 | 产品页来源：发布版是 `http://127.0.0.1:<webui_port>`（端口取启动期配置，运行期不变），开发版取 `build.devUrl`（主窗口直连它，子窗口须同源，否则浏览器存储各成一套）。`exact_origin()` 给 ACL 的 Remote 能力一个无通配的精确来源，`page_url()` 构造子窗口页面地址——路径段与查询值一律百分号编码，动态值（如会话 ID）出不了各自的位置；`standalone_root(port)` 是 Next standalone 的首页地址，`app/setup.rs` 在 Next 应答后、`frontend_watchdog.rs` 在重启 Next 后都用它导航主窗口。`app/setup.rs` 构造并 `manage`，宠物浮层与会话窗口经 `State` 取用 | ✅ |
| `survivor_diag.rs` | 核心 | 端口幸存者跨平台命令行与路径诊断、安全 Re-kill 自愈回收与 TCP 释放确认 | ✅ |
| `process_registry/` | 核心 | 桌面受管进程注册中心（多 Sidecar 全生命周期追踪） | ✅ |
| `inline_input.rs` | 核心 | Inline Input 全局快捷键与 paste_back | ✅ |
| `appshot/` | 核心 | Appshot 截屏、Voice PTT、窗口 toggle | ✅ |

## 依赖

- `config` — BackendConfig / FrontendConfig / SystemConfig
