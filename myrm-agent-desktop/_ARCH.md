# myrm-agent-desktop 模块架构

[INPUT]
- myrm-agent-server（POS: Python FastAPI 后端源码，PyInstaller 打包入口）
- myrm-agent-frontend/dist（POS: Vite 静态 SPA 产物，Tauri bundle 资源 `frontend`）
- sidecar/build.py（POS: Sidecar 目录构建，PyInstaller `--onedir`）

[OUTPUT]
- Tauri 桌面安装包（macOS / Windows / Linux）
- 两进程架构：Rust 主进程（含进程内静态 SPA 服务 `:13000`）+ Python Backend Sidecar

[POS]
myrm-agent 产品仓桌面子模块根。L0 模块地图；L1 见 ARCHITECTURE.md；发版见 DESKTOP_RELEASE_SYSTEM.md。

## Sidecar 对照表（避免命名混淆）

| 仓库路径 | 运行时角色 | 技术 | 默认端口 / 产物 | 管理者 |
|----------|------------|------|-----------------|--------|
| `sidecar/` | **Python 后端** Sidecar 构建脚本 | PyInstaller `build.py` | 打包为目录 `src-tauri/binaries/myrmagent-backend/`（入口可执行文件 + `_internal/`），作为 Tauri resource 分发；运行时 `PORT`（Desktop 常用 8080） | `sidecar/_ARCH.md` |
| `src-tauri/src/runtime/` | Rust **Python Sidecar 编排 + 进程内静态 SPA 服务** | Tauri | 后端进程、axum 静态服务、Appshot、Setup Token | `src-tauri/src/_ARCH.md` |

**与开源 server 关系**: Python Sidecar 入口为 `myrm-agent-server/app/main.py`（与本地 `myrm start` 同一应用，不同打包形态）。

## 子目录

| 目录 | 职责 |
|------|------|
| `src-tauri/` | Rust 主程序、IPC、托盘、更新校验（工程根） | [src-tauri/_ARCH.md](src-tauri/_ARCH.md) · [ARCHITECTURE.md](ARCHITECTURE.md) |
| `src-tauri/frontend-shell/` | Release 模式 WebView 启动骨架页（中/英文案）：只显示启动与失败状态，导航由 Rust 在进程内静态服务就绪后驱动；`frontend-start-failed` / `backend-start-failed` 事件与 `startup_error` 查询参数触发失败面板 | [src-tauri/frontend-shell/_ARCH.md](src-tauri/frontend-shell/_ARCH.md) |
| `sidecar/` | PyInstaller 后端 Sidecar 构建入口 |
| `scripts/` | 桌面构建/签名辅助 → [scripts/_ARCH.md](scripts/_ARCH.md) |

## Windows 打包

- NSIS `installerIcon` 使用 `icons/icon.ico`（NSIS 不接受 PNG）
- 双语安装器：English / 简中

## OTA 与发版清单

- `tauri.conf.json#plugins.updater.pubkey`：占位符时 `updater_safety.rs` 禁用生产 OTA；真实公钥 + CI `TAURI_SIGNING_PRIVATE_KEY` 配对后启用
- `finalize-release.sh` 将各平台 `.sig` 写入 `latest.json#platforms.*.signature`，与 `useAppUpdate.ts` 状态机共用同一 manifest
- `verify-release.sh`：finalize 后断言 `latest.json` 版本/OTA signature 与安装包 `.sha256` sidecar
- CI：`build-windows` 上传 `MyrmAgent_x64-setup.exe` + `.sig`（Tauri v2 Windows OTA 资产；`*.nsis.zip` 为 bundling 临时文件）；完成后 `finalize-release`；`build-linux` 完成后 `refinalize-after-linux`（不阻塞主路径）
- CI 构建前 `check-updater-pubkey.sh`：私钥已配但 pubkey 仍占位 → fail；仅占位 → warning，安装包照常发布

## 依赖

- 内嵌/伴随 `myrm-agent-server`、`myrm-agent-frontend` 静态资源
- harness 不经 PyPI 获取：sidecar 构建时用仓库内 `myrm-agent-harness/` 源码 `uv build --wheel` 并装入 server venv，与解释器/runtime 一同捆绑
- 发版 CI：`scripts/ci/desktop-release/` · [../scripts/ci/desktop-release/_ARCH.md](../scripts/ci/desktop-release/_ARCH.md)

## 文档

- L1 架构：[ARCHITECTURE.md](ARCHITECTURE.md)
- 发版签名：[DESKTOP_RELEASE_SYSTEM.md](DESKTOP_RELEASE_SYSTEM.md)
- 用户向快速入门：[README.md](README.md)（安装与 Releases）
- Rust 模块清单：[src-tauri/src/_ARCH.md](src-tauri/src/_ARCH.md)
- Tauri 工程根清单：[src-tauri/_ARCH.md](src-tauri/_ARCH.md)
- 分形文档门禁：`scripts/check-fractal-docs.ts`（递归扫描 `src-tauri/src`、`sidecar`；CI：`desktop-fractal-docs.yml`）
