# myrm-agent-frontend 模块架构

## 架构概述

Next.js 16 WebUI。与 `myrm-agent-server` 同处 monorepo，可引用根目录 `shared/` 静态配置。

## Monorepo 构建契约

| 项 | 配置 | 说明 |
|----|------|------|
| `@shared/*` | `tsconfig.base.json` paths + `next.config.ts` | 指向 `../shared/*`（`tsconfig.json` 经 `extends` 继承） |
| `tsconfig` 分层（**不可合并**） | `tsconfig.json`（`extends` + `include`）· `tsconfig.base.json`（`compilerOptions`） | `compilerOptions` **必须**留在 base：Next 的 `writeConfigurationDefaults` 在检测到 `extends` 时会直接跳过配置重写，这正是隔离 lane（`MYRM_NEXT_DIST_DIR=.next-isolated-*`）无法再把 lane 路径写进被 git 追踪的 `tsconfig.json` 的原因。把 `compilerOptions` 合回根文件会立刻让门禁瞬态假红与脏 glob 入库复发 |
| `locales` include 范围（**必须是 `locales/*.json`**） | `tsconfig.json` `include` | 只纳入 2 个**被 git 追踪**的顶层 locale。**禁止**改回 `locales/**/*.json`：`locales/namespaces/` 是 .gitignore 忽略的生成目录（1100+ 文件，i18n 脚本持续写入），全量 glob 会让 `check_typescript_strict.py` 在生成中途命中 `TS6053 File not found`，被无差别计数当成真实类型错误，导致门禁随机假红。`src/**` 对所需 namespace JSON 的静态 import 仍会被 TS 自动纳入，故无覆盖面损失 |
| `turbopack.root` | monorepo 根（`myrm-agent/`） | dev/build 解析跨包 JSON |
| `outputFileTracingRoot` | monorepo 根 | standalone/Tauri 打包 trace |
| Docker build | [Dockerfile](Dockerfile) · [Dockerfile.dockerignore](Dockerfile.dockerignore) | builder 布局 `/app/frontend` + `/app/shared`（context = `myrm-agent/` 根，与后端镜像共用，所以忽略规则带 `myrm-agent-frontend/` 前缀）；`Dockerfile.dockerignore` 是 BuildKit 对该 Dockerfile 的专用忽略文件，把宿主的依赖（`node_modules`）、构建与测试产物（`.next`、`.next-*`、`coverage`）、生成文件（`locales/namespaces`、`public/sw.js`、`*.tsbuildinfo`、`next-env.d.ts`、`__pycache__`）和环境变量文件（`.env*`）挡在 context 之外；依赖来自 deps 阶段，`locales/namespaces`、`public/sw.js`、`.next` 由 `bun run build` 重新生成，`.env*` 不进镜像、设置走构建参数；`build` 脚本以 bun 运行（bun 取自 deps 阶段）；`outputFileTracingRoot` 为父目录，standalone 入口嵌套在 `frontend/server.js`，runner 把 `public` 与 `.next/static` 拷到 `frontend/` 下并以 `node frontend/server.js` 启动；CI 的 `docker-image` 作业经 compose 起 `frontend` 服务并取 `/sw.js` |
| 依赖版本约束 | `package.json` `overrides` · `devDependencies.vite` | `overrides` 只收「第三方包用精确版本固定了带漏洞的版本，该包的最新发布仍未修复，且修复版本与被固定的版本同属一个大版本」的依赖：`monaco-editor` 固定 `dompurify`、`@tailwindcss/typography` 固定 `postcss-selector-parser`；覆盖后嵌套副本与直接依赖收敛到同一个已修复版本，上游发布修复后删掉对应条目。需要跨大版本才能修复的固定不加 override。`overrides` 不作用于 peer 依赖，所以 `vitest` 的 peer `vite`（范围含 8.x）显式声明在 `devDependencies`，固定在 7.x 的已修复版本。其余传递依赖的漏洞靠刷新 `bun.lock` 解决，不加 override |
| CI | `frontend-build.yml` | `myrm-agent-frontend/**` / `shared/**` / `myrm-agent-server/docker-compose.yaml` 变更触发：先 `bun run i18n:split` 生成 gitignored 的 `locales/namespaces/`，其后 lint 门禁（`bun run lint`：oxlint 与八道静态门禁）+ strict TS + fractal docs + 孤儿模块（相对对照点无新增）+ barrel policy + module resolution + verify:i18n + vitest（手挑的契约测试，非全量套件：供应商迁移、运行时翻译键、失败提示上的重试、搜索服务验证、Web Push 链路、只在离开开发者本机 localhost 才出错的四条（纯 http 页面没有 `crypto.randomUUID`；纯 http 页面没有 `crypto.subtle`，附件哈希要有纯 JS 兜底；给手机的配对链接不得指向桌面自己的回环地址；配对令牌不得明文离开页面、语音套接字地址只带票据不带配对令牌，本机网络上的桌面不要求二者，在本机上退化也看不出来，`mobileRemote*.test.ts`、`sttSocketUrl*.test.ts`、`useSpeechInput*.test.ts` 以通配列入，同一文件名前缀下拆出去的 `.test.ts` 文件仍会被选中）；统计请求带浏览器时区（服务端按它切日、请求没带时回退 UTC，丢了参数的请求照常成功，只是非 UTC 用户的日界线整体错位，`statistics.timezone.test.ts`）；已存消息的时间按它自带的偏移读成同一个瞬间（读的一侧丢了偏移，非 UTC 浏览器里每条消息时间都差浏览器与 UTC 的距离，`messageHydration.timeOffset.test.ts`）；已保存的检索设置里早期客户端写进去的四个已退役重排字段，在启动规整（本地模式，以及云端模式里启动后才到达的键）时被剥掉，没有这些字段的值不改写（丢了这一步，死字段连同其中已不再展示的凭据留在存储值里且不报错，`configNormalizer.test.ts` 与 `ConfigSyncManager.lateNormalization.test.ts`）；嵌入服务商路由后的模型 ID 决定请求发往哪一家（路由错只在服务商那一端失败，`retrievalProviders.test.ts`）；逐个审批的请求重载后，每个已批准的调用只显示一次（该请求存成多条助手消息，各条重复带着上一条待批的调用，丢了这一步每条命令显示两次且不报错，`resumedToolSteps*.test.ts*` 通配与 `Chat.resumedToolSteps.test.tsx`）；模型导入对话框里迟到的响应（旧 Provider / 旧密钥的响应不得结束当前加载、覆盖当前列表或被导入到当前 Provider 名下，丢了这一步不报任何错，`ModelImportDialog.test.tsx`）；模型服务设置页的 Provider 面板只渲染一份、切换 Provider 时复用同一实例（上一家键入的密钥会留在下一家的添加表单里，点「添加」就存到下一家名下并被探测；迟到的校验或代理测试答案会显示在下一家的模型或代理旁；这些都不报任何错，`ProviderConfig.providerSwitch.test.tsx`）；服务端拒绝的剪藏（空页或只有导航的页面，作业带 `rejected_reason`）在扩展里换成指向选区剪藏的本地化提示（映射失效时用户只看到泛化报错、没有别的错误信号，`clipClient.test.ts` 与 `clipNotifyPayload.test.ts`）；撤销后的工作区事件流遇 401 或 403 即停止重试（会话已经没有了，客户端若继续重试，页面开着的每一秒都向服务端再要一次、每次被拒，没有任何错误信号，`ConnectionManager.test.ts`）；清单里的路径逐项检查存在（通配无匹配同样失败），缺失即失败，因为 vitest 会静默忽略匹配不到文件的路径）+ `bun run build` 互相独立执行（单个红灯不掩盖其余，一次运行列出全部失败门禁）；并行作业 `docker-image` 经 `docker compose --profile app up -d --build --no-deps frontend` 构建并启动前端镜像（compose 固化的只读根文件系统与权限收敛同样生效），轮询 `/sw.js` 并确认取到的是推送 Worker |

## 脚本

详见 [scripts/_ARCH.md](scripts/_ARCH.md)。CI 核心：`oxlint`（errors 阻断 / warnings 不阻断，配置 `.oxlintrc.json` + `.oxlintignore`；`bun run lint` 经 `scripts/run-lint-gates.ts` 把 `verify:stable-mocks` / `verify:a11y` / `verify:theme-colors` / `verify:reduced-motion` / `verify:hardcoded-copy` / `verify:icu-syntax` / `verify:intl-options` / `verify:e2e-channel` / `verify:orphans` 九道静态门禁与 oxlint 全部执行并汇总失败项；`verify:e2e-channel` 保证 E2E 测试通道只存在于非生产构建（`src/` 里的引用都在守卫之后，`public/` 静态资源里没有任何通道标识）；`verify:orphans` 要求 `src/` 下没有从产品入口不可达的模块，无基线、无豁免）、`check_fractal_docs.py`、`check_typescript_strict.py`、`check_barrel_exports.py`、`check_module_resolution.py`、`verify-i18n.mjs`。tsc 与 `check_module_resolution.py` 依赖 `locales/namespaces/` 生成物，CI 与 `dev` / `pretest` 一样先跑 `i18n:split`。

## PWA / Service Worker（Web 部署）

| 文件 | 职责 |
|------|------|
| `src/app/sw.ts` | Web Push 专用 SW 源：`push` 显示通知、`notificationclick` 聚焦 / 导航 / 打开窗口（same-origin allowlist；open-tab pathname 匹配时 query 不同则 `client.navigate`）；没有 `fetch` 监听、不写 Cache Storage；`install` 即 `skipWaiting`，`activate` 清掉本源全部 Cache Storage 条目后 `clients.claim()` |
| `public/sw.js` | `bun run build:sw`（esbuild 打包 `src/app/sw.ts`）生成的产物，不入库（`.gitignore`）；生产由 `service-worker-registrar.tsx` 注册 `/sw.js`（默认 scope，推送订阅挂在这条注册上，URL 与 scope 固定）；dev 注销已有注册，Tauri 不注册 |

构建：`bun run build` = i18n split → `build:sw` → `next build`；`build:tauri` 不执行 `build:sw`。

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
