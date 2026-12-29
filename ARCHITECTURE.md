# MyrmAgent 开源产品仓架构

> **许可**: MIT · **仓库**: `myrm-agent`（server + frontend + desktop + mobile + extension + shared + 根 `scripts/`）  
> **产品定位**: 通用 AI 工作伙伴（GUI），同类产品如 OpenClaw / Cowork / Hermes；**非**专业编码 IDE。  
> **Agent 交互**: 对话与配置均在 WebUI；`myrm` 仅为安装/启动引导（`setup|start|searxng`），不是 Agent CLI 产品。

---

## 仓库与依赖边界

| 仓库 | 路径（monorepo） | 许可 | 职责 |
|------|------------------|------|------|
| **myrm-agent** | `myrm-agent/` | MIT 开源 | 本仓：`myrm-agent-harness/`（Agent 执行引擎，类 LangChain，同时以 PyPI 包分发）+ 单机业务 server、Vite Web UI、Tauri 桌面、Expo 手机壳 |
| **myrm-control-plane** | `myrm-control-plane/` | 闭源 | SaaS/企业：调度**每用户独立沙箱 + Volume**（非传统多租户 DB） |
| **myrm-agent-brand** | `myrm-agent-brand/` | 闭源 | 官网 `myrm-website/`、文档 `myrm-docs/` |

**依赖铁律**

- harness 与 server 同仓同提交：server 经 `[tool.uv.sources]` 以 in-repo editable path 依赖 `myrm-agent-harness/`；harness 另以 `harness-v*` tag 发布到 PyPI 供第三方使用。
- server = **单租户**业务编排（`MYRM_DATA_DIR`），**无** `user_id` 多租户。
- CP **不 import** harness；沙箱内跑 server。
- harness **不感知** GUI / CP / 产品品牌，**禁止** import `app.*`（server）；依赖方向 server → harness 单向（边界由 `myrm-agent-harness/scripts/boundary_check.py` 与 `harness-boundary.yml` 守门）。
- 沙箱代码执行、工具编排与记忆内核由 `myrm-agent-harness/` 提供；server 优先通过公开 API（`myrm_agent_harness.api`）消费。

---

## 三种部署模式（均为产品主力）

| 模式 | 用户如何接入 | server 运行位置 | 是否需要 CP |
|------|--------------|-----------------|-------------|
| **本地 WebUI** | `curl\|bash` / `irm\|iex` → `myrm start` 或 monorepo `./myrm-dev setup` + `./myrm-dev ready`（`./myrm-dev test` / `./myrm-dev restart`） | 本机 :8080（`./myrm-dev ready` 的共享 dev 栈为 :28080） | 否 |
| **Tauri 桌面** | GitHub Releases 安装包 | 内嵌 Python sidecar（默认 :8080） | 否 |
| **SaaS 云托管** | `app.myrmagent.ai` | CP 分配的**独立沙箱**内 server | 是（调度/Volume/ingress） |
| **手机端** | Expo / React Native 壳内 `react-native-webview` 加载同一份 Vite SPA | 经局域网 / 隧道 / 自托管中继访问桌面或云端 server | 取决于目标地址 |

- 本地/桌面：单机或用户自有沙箱，数据在本地 SQLite + Qdrant + 文件系统。
- SaaS：CP 注入 [S] 层环境变量（见 server `ARCHITECTURE.md` §0.06）；Vite 构建注入 `NEXT_PUBLIC_DEPLOY_MODE=sandbox`，前端经同源 `/proxy/me/*` 访问沙箱 API（`lib/deploy-mode.ts` / `lib/cp-base-url.ts`）。
- 三托管者服务同一份 Vite `dist/`：Tauri Rust axum `127.0.0.1:13000`、Python FastAPI StaticFiles 单端口、SaaS Caddy `file_server` + SPA fallback。

`components/billing/` 与 entitlements gate：**沙箱 Work Unit / 功能门禁 UI**，不是「多租户共享数据库」意义上的传统 SaaS。

---

## 本仓目录导航

```
myrm-agent/
├── ARCHITECTURE.md          ← 本文件（仓库边界 + 三模式 + 文档索引）
├── LICENSE                  ← MIT（全仓）
├── CONTRIBUTING.md          ← 贡献指南
├── SECURITY.md              ← 漏洞报告策略
├── _ARCH.md                 ← 子目录职责表（分形 L3 入口）
├── shared/                  ← 前后端共享静态配置与 client-core 纯 TS 契约 → shared/_ARCH.md
├── myrm-agent-harness/      ← Agent 执行引擎框架（MIT，PyPI 同名包）→ myrm-agent-harness/_ARCH.md
├── myrm-agent-server/       ← FastAPI 业务层 → _ARCH.md + server/ARCHITECTURE.md
├── myrm-agent-frontend/     ← Vite + React 静态 SPA → frontend/_ARCH.md
├── myrm-agent-desktop/      ← Tauri + Python sidecar + 进程内静态 SPA 服务 → desktop/_ARCH.md
├── myrm-agent-mobile/       ← Expo / React Native + WebView 手机壳（独立工程，复用 Vite SPA）
├── myrm-agent-extension/    ← Chrome MV3 浏览器 CDP 桥 → extension/_ARCH.md
└── scripts/                 ← OSS 安装与 myrm CLI → scripts/_ARCH.md
```

| 子目录 | 文档入口 |
|--------|----------|
| Server | [myrm-agent-server/_ARCH.md](myrm-agent-server/_ARCH.md) · [ARCHITECTURE.md](myrm-agent-server/ARCHITECTURE.md) |
| Server `app/` | [myrm-agent-server/app/_ARCH.md](myrm-agent-server/app/_ARCH.md) |
| Frontend 包 | [myrm-agent-frontend/_ARCH.md](myrm-agent-frontend/_ARCH.md)（Vite 构建、SPA 路由与 Docker 静态镜像） |
| Frontend 组件 | [myrm-agent-frontend/src/components/_ARCH.md](myrm-agent-frontend/src/components/_ARCH.md) |
| Frontend 状态 | [myrm-agent-frontend/src/store/_ARCH.md](myrm-agent-frontend/src/store/_ARCH.md) · 聊天类型 [chat/types/_ARCH.md](myrm-agent-frontend/src/store/chat/types/_ARCH.md) · 流式 reducer [messageStream/_ARCH.md](myrm-agent-frontend/src/store/chat/messageStream/_ARCH.md) |
| Frontend API 客户端 | [myrm-agent-frontend/src/services/_ARCH.md](myrm-agent-frontend/src/services/_ARCH.md) |
| Frontend 工具审批 UI | [myrm-agent-frontend/src/lib/approval/_ARCH.md](myrm-agent-frontend/src/lib/approval/_ARCH.md) · inline BBox · AttentionBar · Tauri OS overlay |
| Desktop | [myrm-agent-desktop/ARCHITECTURE.md](myrm-agent-desktop/ARCHITECTURE.md) · [_ARCH.md](myrm-agent-desktop/_ARCH.md) |
| Browser Extension | [myrm-agent-extension/_ARCH.md](myrm-agent-extension/_ARCH.md) |
| Mobile shell | `myrm-agent-mobile/`（Expo 58 + React Native WebView + 共享 `shared/client-core`，本地 prebuild 与 EAS/push 渠道见 `app.config.ts` / `eas.json`） |
| Security Center（供应链仪表盘） | WebUI [`/security`](myrm-agent-frontend/src/app/security/page.tsx) · API `myrm-agent-server/app/api/security/router.py` · SaaS 部署时告警由 Control Plane 聚合，Server 经 internal API 拉取 |

**Git 与分发**：本文件即 OSS 仓库的 Git/仓库边界/三模式定稿。独立 clone 使用 `scripts/install.sh` 与 `myrm` CLI；发布与 CI 见 `.github/workflows/`。

---

## 分形自文档（四层）

1. **根** — `ARCHITECTURE.md`（本文件） / `_ARCH.md` / `CONTRIBUTING.md`
2. **技术方案** — `*_SYSTEM.md`（如 `app/channels/CHANNELS_SYSTEM.md`）
3. **模块** — 每目录 `_ARCH.md`（模块说明；GitHub 入口 README 仅保留快速启动）
4. **文件** — `[INPUT]` / `[OUTPUT]` / `[POS]` 或 `@input` / `@output` / `@pos`

Server 门禁：`myrm-agent-server/scripts/check_fractal_docs.py`（`app/**` 目录 `_ARCH.md`；`--strict-headers` + `fractal_header_baseline.txt`；`--no-stub` 守卫 `api/` 与 `channels/providers/`）；`tests/architecture/test_api_services_vocabulary.py`（`api/`↔`services/` 顶域与 `CONTRIBUTING.md` 同步）。`check_file_line_budget.py` 保留为**本地自查工具**（超限台账 `scripts/ci/file_line_budget_baseline.txt`），不接入 CI 阻断。Frontend：`check_fractal_docs.py`（strict roots + recursive baseline）+ `verify:i18n` + Vite `bun run build` 校验静态产物与 Web Push Worker（见 `.github/workflows/frontend-build.yml`）；`check_file_line_budget.py` 同为本地自查。Desktop：`scripts/check-fractal-docs.ts`（14 项 `_ARCH` + 14 核心 IOP；见 `desktop-fractal-docs.yml`）。

**运行时产物 gitignore**：`.myrm/`、`.agent/`（harness workspace 树）— 仓根与各子项目 `.gitignore` 均已覆盖，勿提交。

---

## 进程启动序（Server）

```mermaid
flowchart TD
  A[run.py CLI] --> B[app/startup/env_loader]
  B --> D[app/startup/config_check]
  D --> E[app/startup/server_lock]
  E --> F[uvicorn_runner / granian_runner]
  F --> G[app/main.py FastAPI]
  G --> H[app/server/lifespan Phase 1 Critical]
  H --> I[Phase 2 Essential: channel_gateway + cron + 远程备份 + kanban 派发准备]
  I --> J[Phase 3 后台，端口绑定后启动: app/server/warmup + kanban dispatcher 等 异步]
  J --> K[app/lifecycle/schedulers 定时任务]
  G --> L[HTTP 请求 → app/api → app/services]
```

| 阶段 | 模块 | POS |
|------|------|-----|
| 进程入口 | `run.py` → `app/startup/*` | OS 进程、锁、uvicorn |
| 运行时生命周期 | `app/server/lifespan/` | FastAPI lifespan 三阶段 |
| 后台编排 | `app/lifecycle/*` | Gateway/Cron/看板/记忆守护者等 |
| 请求路径 | `app/api` → `app/services` → harness | 单机业务编排 |

### Channels 三层（新人导航）

| 层 | 路径 | 职责 |
|----|------|------|
| 框架 | `app/channels/` | 消息总线、Provider 实现、入站路由（见 `CHANNELS_SYSTEM.md`） |
| HTTP | `app/api/channels/` | 管理端点、Webhook 入站、连接测试 |
| 业务 | `app/services/channels/` + `app/core/channel_bridge/` | 配对、Agent 绑定、实例配置 |

---

## 快速启动（贡献者）

```bash
# 独立 clone（in-repo harness 经 uv sync 装为 editable）
bash scripts/install.sh   # or: myrm setup
myrm start                # Vite dev server :3000 + API :8080
```

`myrm start` 要求 server venv 的 harness 指向仓库内源码（修复：`cd myrm-agent-server && uv sync`）。详见 [scripts/_ARCH.md](scripts/_ARCH.md)。

WebUI: http://localhost:3000（Vite dev） · API: http://localhost:8080；独立 WebUI 模式由 Python 在同一端口托管 `dist/`

**首次贡献**：先读 [CONTRIBUTING.md](CONTRIBUTING.md)（30 分钟阅读路径 + `api/`↔`services/` 域名词对照），再打开目标子目录 `_ARCH.md`。

---

## 架构约束（开源仓）

- 不得将通用 Agent 框架能力下沉到 server；应进 harness。
- 不得在本仓实现 CP 级多租户调度或 harness import。
- 新增能力前先判定归属：harness（执行/工具/记忆内核） vs server（GUI/渠道/部署体验） vs CP（沙箱池/ingress 分配）。
- harness `toolkits/` 仅放跨项目通用原语；单一厂商 SaaS 走 prebuilt skill、MCP 或 `app/api/integrations/`（见 `CONTRIBUTING.md` Harness boundaries）。
