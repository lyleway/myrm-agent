# myrm-agent-frontend 模块架构

## 架构概述

Vite 8 + React 19 + React Router 纯静态 SPA。与 `myrm-agent-server` 同处 monorepo，可引用根目录 `shared/` 静态配置与 `shared/client-core/app-manifest` 纯 TS 契约；构建与 dev 由 Bun 直接驱动 Vite。

## Monorepo 构建契约

| 项 | 配置 | 说明 |
|----|------|------|
| `@shared/*` | `tsconfig.base.json` paths + `vite.config.mts` resolve.alias | 指向 `../shared/*`（含 `shared/client-core/app-manifest`；`tsconfig.json` 经 `extends` 继承） |
| `tsconfig` 分层（**不可合并**） | `tsconfig.json`（`extends` + `include`）· `tsconfig.base.json`（`compilerOptions`） | `compilerOptions` **必须**留在 base；entry 只保留 `include`（`locales/*.json`、`src/**`、`vite.config.mts`），Vite 不重写 tsconfig，隔离 lane 只使用 `MYRM_FRONTEND_DEV_DIR=.vite-isolated-*` 作为 lock 目录 |
| `locales` include 范围（**必须是 `locales/*.json`**） | `tsconfig.json` `include` | 只纳入 2 个**被 git 追踪**的顶层 locale。**禁止**改回 `locales/**/*.json`：`locales/namespaces/` 是 .gitignore 忽略的生成目录（1100+ 文件，i18n 脚本持续写入），全量 glob 会让 `check_typescript_strict.py` 在生成中途命中 `TS6053 File not found`，被无差别计数当成真实类型错误，导致门禁随机假红。`src/**` 对所需 namespace JSON 的静态 import 仍会被 TS 自动纳入，故无覆盖面损失 |
| Docker build | [Dockerfile](Dockerfile) · [Dockerfile.dockerignore](Dockerfile.dockerignore) · [Caddyfile](Caddyfile) | 静态镜像：Bun builder 在 `/app/frontend` 以 `bun run build` 生成 `dist/`，runner 为 `caddy:2-alpine`，内置 `/srv/frontend` 与 `:3000` Caddyfile；SaaS compose 复用该镜像作为 TLS Caddy（挂载自己的 Caddyfile）直接 `file_server` + `try_files {path} /index.html` |
| 依赖版本约束 | `package.json` `overrides` · `devDependencies.vite` | `overrides` 只收「第三方包用精确版本固定了带漏洞的版本，该包的最新发布仍未修复，且修复版本与被固定的版本同属一个大版本」的依赖：`@tailwindcss/typography` 固定 `postcss-selector-parser`；覆盖后嵌套副本与直接依赖收敛到同一个已修复版本，上游发布修复后删掉对应条目。需要跨大版本才能修复的固定不加 override。`overrides` 不作用于 peer 依赖，所以 `vitest` 的 peer `vite`（范围含 8.x）显式声明在 `devDependencies`，固定在 7.x 的已修复版本。其余传递依赖的漏洞靠刷新 `bun.lock` 解决，不加 override |
| CI | `frontend-build.yml` | `myrm-agent-frontend/**` / `shared/**` / `myrm-agent-server/docker-compose.yaml` 变更触发：`bun run i18n:split` 生成 `locales/namespaces/`，其后 lint 门禁、strict TS、fractal docs、孤儿模块、barrel policy、module resolution、verify:i18n、手挑契约 vitest、`bun run build` 与 `verify:build-budget`（分层防回退构建预算与首屏重库模块归属门禁）独立执行；并行 `docker-image` 作业经 compose 构建 `backend` 镜像并轮询 `:25808/sw.js` 验证内嵌静态 SPA 与推送 Worker |

## 脚本

详见 [scripts/_ARCH.md](scripts/_ARCH.md)。CI 核心：`oxlint`（errors 阻断 / warnings 不阻断，配置 `.oxlintrc.json` + `.oxlintignore`；`bun run lint` 经 `scripts/run-lint-gates.ts` 把 `verify:stable-mocks` / `verify:a11y` / `verify:theme-colors` / `verify:reduced-motion` / `verify:hardcoded-copy` / `verify:icu-syntax` / `verify:intl-options` / `verify:e2e-channel` / `verify:orphans` 九道静态门禁与 oxlint 全部执行并汇总失败项；`verify:e2e-channel` 保证 E2E 测试通道只存在于非生产构建（`src/` 里的引用都在守卫之后，`public/` 静态资源里没有任何通道标识）；`verify:orphans` 要求 `src/` 下没有从产品入口不可达的模块，无基线、无豁免）、`check_fractal_docs.py`、`check_typescript_strict.py`、`check_barrel_exports.py`、`check_module_resolution.py`、`verify-i18n.mjs`。tsc 与 `check_module_resolution.py` 依赖 `locales/namespaces/` 生成物，CI 与 `dev` / `pretest` 一样先跑 `i18n:split`。

## PWA / Service Worker（Web 部署）

| 文件 | 职责 |
|------|------|
| `src/app/sw.ts` | Web Push 专用 SW 源：`push` 显示通知、`notificationclick` 聚焦 / 导航 / 打开窗口（same-origin allowlist；open-tab pathname 匹配时 query 不同则 `client.navigate`）；没有 `fetch` 监听、不写 Cache Storage；`install` 即 `skipWaiting`，`activate` 清掉本源全部 Cache Storage 条目后 `clients.claim()` |
| `public/sw.js` | `bun run build:sw`（Bun 打包 `src/app/sw.ts`）生成的产物，不入库（`.gitignore`）；生产由 `service-worker-registrar.tsx` 注册 `/sw.js`（默认 scope，推送订阅挂在这条注册上，URL 与 scope 固定）；dev 注销已有注册，Tauri 不注册 |
| `public/preview-runtime/` | `bun run build:preview-runtime` 生成（Vite library IIFE 离线 React 预览运行时 + 固定版本 `@tailwindcss/browser` JIT），不入库（`.gitignore`）；`ReactPreview` / `LivePrototypeSandbox` 仅经同源 `/preview-runtime/*` 读取，无外网 CDN |

构建：`bun run build` = i18n split → `build:sw` → `build:preview-runtime` → `vite build`（Bun 直接运行 Vite，输出静态 `dist/`）；`build:tauri` 同构建，供桌面 Rust 静态服务与 server/Caddy 镜像共用。

## 子模块

| 目录 | 文档 |
|------|------|
| `src/app/` | [src/app/_ARCH.md](src/app/_ARCH.md) |
| `src/components/` | [src/components/_ARCH.md](src/components/_ARCH.md) |
| `src/hooks/` | [src/hooks/_ARCH.md](src/hooks/_ARCH.md) |
| `src/store/` | [src/store/_ARCH.md](src/store/_ARCH.md) |
| `src/lib/` | [src/lib/_ARCH.md](src/lib/_ARCH.md) |
| `src/services/` | [src/services/_ARCH.md](src/services/_ARCH.md) |
| `src/i18n/` | [src/i18n/_ARCH.md](src/i18n/_ARCH.md) |
| `src/types/` | [src/types/_ARCH.md](src/types/_ARCH.md) |
| `src/__tests__/` | [src/__tests__/_ARCH.md](src/__tests__/_ARCH.md) |
| `scripts/` | [scripts/_ARCH.md](scripts/_ARCH.md) |

## 桶导出政策（SSOT）

三层规则；跨域门面由 `scripts/ci/barrel_whitelist.txt` 机读校验（`check_barrel_exports.py`）。

| 层 | 规则 |
|----|------|
| 跨域门面 | 仅 `scripts/ci/barrel_whitelist.txt` 列出的路径允许 `index.ts`；`components/features/**` 另由脚本路径规则允许 |
| Feature 内 | `src/components/features/**/index.ts` 允许；子 `_ARCH.md` 登记职责 |
| 排除 | `src/i18n/index.ts` 为 `'use server'` cookie API，非 re-export barrel |

跨域白名单摘要：

| 路径 | 原因 |
|------|------|
| `store/memory/index.ts` | 记忆 store 类型再导出 |
| `store/skill/index.ts` | 技能 store 类型再导出 |
| `store/chat/types/index.ts` | 聊天域类型 barrel |
| `store/chat/messageStream/handlers/index.ts` | SSE handler 注册表 |
| `services/config/index.ts` | ConfigSync 公共 API（`@/services/config`） |
| `services/config/adapters/index.ts` | ConfigSync 适配器注册 |
| `services/file-service/index.ts` | 平台 FileService 单例 |
| `lib/humanize/index.ts` | 人化文案门面 |
| `lib/intent-dispatcher/index.ts` | Slash/深链解析门面 |
| `lib/desktop-bridge/index.ts` | 桌面桥接门面 |
| `theme-engine/index.ts` | 主题引擎门面 |

`services/` 顶层单文件、`hooks/`、`lib/`（除 intent-dispatcher / humanize / desktop-bridge）**禁止**新增 `index.ts`。

## 测试

| 层级 | 入口 | 说明 |
|------|------|------|
| 单元 | `bun run test` | Vitest + jsdom；**默认** colocated `src/**/__tests__/`；跨模块集成见 [src/__tests__/_ARCH.md](src/__tests__/_ARCH.md) |
| i18n | `bun run verify:i18n` | `pretest` 自动执行 |
| WebUI 集成 | MCP **chrome-devtools** | 真实 Chrome `:3000` 全链路；API prepare 见 `scripts/dev/*-e2e-*.mjs` |

**禁止** `@playwright/test` / `puppeteer` 无头浏览器 E2E（无 `tests/e2e/`、无 `playwright.config.ts`、无 CI Playwright 流水线）。Harness patchright 仅用于 server 浏览器自动化，不是 WebUI E2E 框架。
