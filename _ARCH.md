# myrm-agent 模块架构

## 架构概述

MIT 开源仓库，包含 `myrm-agent-harness`（Agent 执行引擎框架，同名 PyPI 包）、`myrm-agent-server`（业务后端）、`myrm-agent-frontend`（Vite + React 静态 SPA）、`myrm-agent-desktop`（Tauri 桌面 + 进程内静态 SPA 服务）、`myrm-agent-extension`（Chrome MV3 浏览器桥）、`myrm-agent-relay`（自托管中继：桌面出站连接、手机经它访问）。**运行时**经 `[tool.uv.sources]` 把同仓 `myrm-agent-harness/` 装为 editable path 依赖（`uv sync`，`dev/setup.sh` 同路径）（见 [scripts/_ARCH.md](scripts/_ARCH.md)）。仓库边界、三部署模式与启动序见 **[ARCHITECTURE.md](ARCHITECTURE.md)**；贡献流程见 **[CONTRIBUTING.md](CONTRIBUTING.md)**。桌面安装包发布于 [lyleway/myrm-agent Releases](https://github.com/lyleway/myrm-agent/releases)。

## 根目录文件

| 文件 | 职责 |
|------|------|
| `README.md` | GitHub 仓库说明（英文；快速能力与部署模式） |
| `README_zh.md` | GitHub 仓库说明（中文） |
| `LICENSE` | MIT 许可（全仓） |
| `CONTRIBUTING.md` | OSS 贡献指南（30 分钟阅读路径、任务路径 A/B/C、`api/`↔`services/` 域名词对照） |
| `SECURITY.md` | 漏洞报告策略 |
| `ARCHITECTURE.md` | 仓库边界、三部署模式、文档索引 |
| `.pre-commit-config.yaml` | harness 门禁钩子（边界、工具注册、分形文档、_ARCH 清单、行数上限、测试断言；仅暂存 `myrm-agent-harness/` 文件时触发） |
| `.dockerignore` | 服务端镜像（`myrm-agent-server/Dockerfile`、`myrm-agent-server/docker/Dockerfile.official`）的构建上下文过滤：按名称排除任意层级的 `__pycache__`、`node_modules`、`.env`、`.env.*`（含已跟踪的 `.env.example`；Docker 不读 `.gitignore`，规则不看 git 是否跟踪）；前端镜像另有 `myrm-agent-frontend/Dockerfile.dockerignore` |
| `_ARCH.md` | 本文件：子目录职责表 |

## 目录清单

| 目录 | 地位 | 职责 | 部署 |
|------|------|------|------|
| `shared/` | 辅助 | 前后端共享静态契约（如 provider ID remap）与 `shared/client-core` 的 app-manifest 纯 TS 契约；Docker `COPY shared /shared` | 随仓分发 |
| `scripts/` | 辅助 | OSS 安装、`myrm` CLI、dev 启动 · [\_ARCH.md](scripts/_ARCH.md) | 随仓分发 |
| `.github/` | 辅助 | GitHub Actions CI/CD · [\_ARCH.md](.github/_ARCH.md) | 仅 CI |
| `myrm-agent-harness/` | 核心 | Agent 执行引擎框架（MIT，PyPI 同名包）；不依赖 server · [\_ARCH.md](myrm-agent-harness/_ARCH.md) | `harness-v*` tag → PyPI |
| `myrm-agent-server/` | 核心 | FastAPI 业务编排、API、渠道桥接 · [\_ARCH.md](myrm-agent-server/_ARCH.md) | Docker / sidecar / 本地 :8080 |
| `myrm-agent-frontend/` | 核心 | Vite + React + React Router 纯静态 SPA、设置与对话界面 | Vite dev :3000 / 静态 `dist/`（Tauri、Python、Caddy 三托管） · [\_ARCH.md](myrm-agent-frontend/_ARCH.md) |
| `myrm-agent-desktop/` | 核心 | Tauri 壳 + Python server sidecar + Rust axum 静态 SPA 服务（:13000）· [\_ARCH.md](myrm-agent-desktop/_ARCH.md) | GitHub Releases |
| `myrm-mobile-core/` | 核心 | 双原生移动端共享 Rust 协议核（Noise NK / E2EE 帧 / SSE / 配对与 relay / UniFFI Swift+Kotlin 绑定）· [\_ARCH.md](myrm-mobile-core/_ARCH.md) | 随 iOS / Android 原生工程链接 |
| `myrm-mobile-android/` | 核心 | Android 原生瘦客户端（Jetpack Compose Material 3 五面、OkHttp REST/SSE 传输与 retryDecision、Android Keystore 凭据与双槽令牌、多宿主会话、spawn、批量与外部审批、Cron、cargo-ndk arm64-v8a）· [\_ARCH.md](myrm-mobile-android/_ARCH.md) | 本地 Gradle / GitHub Actions Debug APK |
| `myrm-mobile-ios/` | 核心 | iOS 原生瘦客户端（SwiftPM MyrmMobileKit、SwiftUI 五面 App、通知服务扩展）· [\_ARCH.md](myrm-mobile-ios/_ARCH.md) | 独立 `Mobile iOS CI` 模拟器编译 |
| `myrm-agent-extension/` | 辅助 | Chrome MV3 浏览器 CDP 桥（WebSocket 客户端） | 开发者 unpacked / 未来商店 · [\_ARCH.md](myrm-agent-extension/_ARCH.md) |
| `myrm-agent-relay/` | 辅助 | 自托管中继：桌面主动拨出的 WebSocket 与手机的 HTTP 请求在此对接，看不到 E2EE 正文 · [\_ARCH.md](myrm-agent-relay/_ARCH.md) | Docker（用户自备公网主机） |

## 模块依赖

- **Python / harness**：`myrm-agent-harness/` 与 server 同仓。`myrm-agent-server/pyproject.toml` 以 `[tool.uv.sources]` 把 harness 声明为 in-repo editable path source，`uv.lock` 解析到同一提交（`myrm setup` → `uv sync`）；`myrm start` 要求 venv 指向仓库内 harness 源码（否则 exit 1，见 [scripts/_ARCH.md](scripts/_ARCH.md)）。harness 发布到 PyPI 由 `harness-v*` tag 触发 `.github/workflows/harness-publish.yml`
- **前端**：`myrm-agent-frontend/package.json` + `bun.lock`（Bun 直接驱动 Vite/构建）
子模块详述（架构文档优先于子包 README）：

- [shared/_ARCH.md](shared/_ARCH.md)
- [myrm-agent-server/_ARCH.md](myrm-agent-server/_ARCH.md) · [ARCHITECTURE.md](myrm-agent-server/ARCHITECTURE.md)
- [myrm-agent-frontend/_ARCH.md](myrm-agent-frontend/_ARCH.md)
- [myrm-agent-desktop/_ARCH.md](myrm-agent-desktop/_ARCH.md)
- [myrm-mobile-core/_ARCH.md](myrm-mobile-core/_ARCH.md)
- [myrm-mobile-android/_ARCH.md](myrm-mobile-android/_ARCH.md)
- [myrm-agent-extension/_ARCH.md](myrm-agent-extension/_ARCH.md)
- [myrm-agent-relay/_ARCH.md](myrm-agent-relay/_ARCH.md)
- [scripts/_ARCH.md](scripts/_ARCH.md)
- [.github/_ARCH.md](.github/_ARCH.md)

## 本地开发

| 平台 | 一键安装 | 启动 |
|------|----------|------|
| macOS / Linux / Git Bash | `curl -fsSL https://myrmagent.ai/install.sh` then `bash` | `myrm start` |
| Windows PowerShell | `irm https://myrmagent.ai/install.ps1` then `iex` | `myrm start` |

- 仓库内：`bash scripts/install.sh` 或 `powershell -ExecutionPolicy Bypass -File scripts/install.ps1`，或 `myrm setup`
- 安装目录默认 `~/.myrm/myrm-agent`（`MYRM_INSTALL_DIR` 可覆盖）
- WebUI：`http://localhost:3000`（`myrm start` 的 Vite dev server；独立 `run.py --webui` 模式由同一 Python 端口托管 `dist/`）

脚本清单见 [scripts/_ARCH.md](scripts/_ARCH.md)。

手动分进程：

```bash
cd myrm-agent-frontend && bun install && bun run dev  # Vite via Bun
myrm setup && myrm start
```

## 约束

- 业务与 UI 代码在本仓；通用 Agent 框架能力不得下沉到 server
- Harness 版本：OSS 以 `uv.lock` + PyPI 为准；monorepo 日常联调用 editable 源码（不写入 OSS `uv.lock`）
- 运行时产物：仓根 `.gitignore` 含 `.myrm/`、`.agent/`（harness workspace）；server/desktop 子树另有同名规则
