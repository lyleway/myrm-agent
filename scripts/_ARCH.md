# scripts 模块架构

## 架构概述

OSS 安装与生命周期 CLI。`myrmagent.ai/install.sh` 与 `install.ps1` 经 Cloudflare Pages `public/_redirects` 307 指向本仓 `install-remote.*`，再执行 `install.*`。

## 文件清单

| 文件 | 平台 | 职责 |
|------|------|------|
| `install.sh` | Unix / Git Bash | 安装 uv、bun；`uv sync`；校验 harness 安装（`install_guard.verify`）；前端 `bun install` + ensure native SWC + build；注册 `myrm` |
| `install-remote.sh` | Unix | `curl \| bash` 入口：clone → `install.sh` |
| `install.ps1` | Windows | 同上（PowerShell 原生） |
| `install-remote.ps1` | Windows | `irm \| iex` 入口：clone → `install.ps1` |
| `myrm` | Unix | `setup` / `start` / `stop` / `status`（curl `/api/v1/health` JSON，端口默认随 namespace：`user` 8080、其余 28080，`PORT` 可显式覆盖）/ `update` / `service`（转交 `app.services.system_service` 的 install/start/stop/restart/status/uninstall/access）/ `doctor`（转交聚合体检并传 `--auto`：未安装服务的普通用户不因服务/自动备份默认关闭判红）/ `searxng`，另含仅供单元调用的内部 `_service-run`（解析 `.venv/bin/python` 后 `exec` 前台 `run.py --webui --service`）；monorepo 下 `setup` 自动 editable harness，否则 PyPI；`stop` 只停本 namespace 的栈（缺 `dev-stack.sh` 直接报错，没有按进程名 pattern 的兜底 kill），`user` namespace 下不会触发 E2E Chrome / browser-orchestrator / cdmcp mux 的 stop（那是所有并行测试 Agent 共享的设施，由 `./myrm-dev stop` 负责） |
| `myrm.ps1` | Windows | 同上（Windows 不提供服务安装；`doctor` 保持浏览器/环境诊断，`service` 不在 Windows 生效），另分发 `dev`（仅后端，`dev/dev.ps1`）；`start` 优先 `.venv\Scripts\python.exe` |
| `dev/` | 双平台 | 栈启动 / MCP Chrome E2E 胶水 · 完整清单见 [dev/_ARCH.md](dev/_ARCH.md) |
| `lib/resolve_agent_root.sh` | Unix | 嵌套目录与独立 clone 的根路径解析 |
| `lib/start_server.sh` | Unix | `run_server.sh` 用手动启动；日常用 `myrm start` |
| `ci/install-pre-push-hook.sh` | Unix | 安装 pre-push 架构守门钩子 |

## 路由表前端产物（生成器不在本仓）

`myrm-agent-frontend/src/store/config/providerRouting.generated.ts` 由生成器按 `myrm-agent-harness/src/myrm_agent_harness/agent/config/provider_routing.py` 的路由表写出并提交；生成器不在本仓，勿手改产物。`myrm-agent-server/tests/architecture/test_provider_routing_frontend_parity.py` 校验产物与路由表一致。

## 中国大陆网络自适应

`install.sh` / `install.ps1` 内置自动检测逻辑，无需用户手动配置：

1. **检测**：时区匹配 (Asia/Shanghai 等) + 探测 pypi.org 是否 3s 内可达
2. **切换**：自动设置 `UV_DEFAULT_INDEX`（清华 PyPI）、`BUN_CONFIG_REGISTRY`（npmmirror）、`PLAYWRIGHT_DOWNLOAD_HOST`（npmmirror）
3. **环境变量覆盖**：`MYRM_USE_CN_MIRROR=1` 强制启用 / `MYRM_NO_CN_MIRROR=1` 强制禁用 / 用户已设 `UV_DEFAULT_INDEX` 则不覆盖
4. **Docker**：`docker build --build-arg USE_CN_MIRROR=1` 启用 APT 阿里云 + PyPI 清华

## 约束

- 默认克隆到 `~/.myrm/myrm-agent`（Windows：`%USERPROFILE%\.myrm\myrm-agent`）
- 需预装 Git；Windows 原生扩展编译失败时以 `uv sync` 核心依赖为准（harness 已含 retrieval 等 extras）
- Harness：`myrm-agent-harness/` 在本仓库内，`install.sh` / `dev/setup.sh` 的 `uv sync` 经 `uv.lock` 的 in-repo path source 安装 editable harness；安装后执行 `python -m myrm_agent_harness.runtime.install_guard.verify`（失败时输出中英双语修复指引）
- `myrm start` 与仅后端的 `dev/dev.sh`（开发者 CLI 的 `./myrm-dev dev`）要求 server venv 的 harness 指向仓库内源码（否则 exit 1，修复：`cd myrm-agent-server && uv sync`；贡献流程见 [CONTRIBUTING.md](../CONTRIBUTING.md)）
- `MYRM_INSTALL_SKIP_FRONTEND=1`：CI 跳过后端以外步骤（见 `.github/workflows/install-smoke.yml`）
