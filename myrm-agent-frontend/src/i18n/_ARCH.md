# i18n/ 模块架构

## 架构概述

Vite SPA 国际化：`use-intl` 路由与 cookie locale 读写。翻译 SSOT 在 `locales/{lang}.json`（zh/en 两种界面语言）；`scripts/split-locale-namespaces.mjs` 生成 `locales/namespaces/` 供 shell/deferred 加载。

## 文件清单

| 文件                                    | 职责                                                                                              |
| --------------------------------------- | ------------------------------------------------------------------------------------------------- |
| `config.ts`                             | 支持 locale 列表与 defaultLocale                                                                  |
| `locale-manifest.ts`                    | SSR shell vs deferred 候选清单：19 个 chat-critical settings sections（含聊天风控拦截提示所需的 `securityPolicy`）与 shell namespace 由 `scripts/shell-keys.mjs` 按聊天源码逐 key 拆分；39 个非聊天 namespace（含 `channels`）与其余 settings sections 整段进 deferred |
| `merge-messages.ts`                     | 递归深合并 shell + deferred messages（任意部分 namespace/settings 与 deferred 合并后还原完整语言包） |
| `__tests__/locale-shell.test.ts`        | key 级 shell/deferred 分割（无重复 leaf、deep merge 还原完整 locale、完整 humanize/动态风控与通知键在 shell、非聊天键在 deferred）与 merge 单测 |
| `__tests__/locale-shell-runtime.test.tsx` | 真实生成 `en/zh shell.json` 挂载 `IntlProvider` 的运行时集成测试：humanize 动态工具文案、notifications 告警与风控规则文案零 `MISSING_MESSAGE` |
| `__tests__/ClientIntlProvider.test.tsx` | deferred 按路由加载、聊天路由跳过、路由切换、失败回退 shell 与 shell 变更重载单测 |
| `__tests__/get-locale.test.ts`          | cookie 为受支持值 / 非法值（如 `zh-CN`）/ 缺失时的 locale 解析单测                                |
| `__tests__/dynamic-key-families.test.ts` | 运行时才算出的 key 族（权限 id、产物类型、上下文天气档位、桌面 Locked Use 诊断徽标、看板决策帧动作、思考强度选择器、Shell 后台任务退出类别、迁移向导预览分组与车道标题）的每个取值在中英两个语言文件里都有文案 |
| `__tests__/cron-copy-claims.test.ts` | 产品文案不得把定时任务说成「能力发现 / 按需加载」：Cron 开关关闭时 Agent 没有 cron 工具，唯一挂载路径是开关，能力发现只搜已绑定的技能；同一条文案里既提到定时任务又提到发现、按需加载的键，中英两个语言文件都不许有 |
| `ClientIntlProvider.tsx`                | chat 路由只渲染 shell messages 且 `deferredLocaleReady=true`；非聊天路由按需 `loadClientDeferredMessages(locale)` 合并 deferred 并报告就绪；加载失败回退 shell 不阻塞，shell 变更时重新加载 |
| `deferred-locale-context.tsx`           | Settings 路由等待 deferred settings 加载后再渲染                                                  |
| `index.ts`                              | `getLocale`（cookie 读取，非受支持值回退 `defaultLocale`）/ `setLocale`（cookie 写入）            |
| `LocalizedProviders.tsx`                | 根 i18n + 全局 initializer 树；经 `useMatches` 的 `handle.localeChat` 判定聊天路由（`/` 与 `/:chatId`）跳过 deferred 语言包 |
| `DocumentLang.tsx`                      | 客户端同步 `<html lang>`                                                                          |
| `timezone.ts`                           | use-intl 必填的 `timeZone`：`VITE_DEFAULT_TIMEZONE` 优先，否则取运行时本地时区（读取失败回退 UTC）；`ClientIntlProvider.tsx` 与 `client-messages.ts` 共用，渲染统一的日期时间标记 |

## 依赖

- `locales/namespaces/` — 运行时按需读取（由 `split-locale-namespaces.mjs` 生成，gitignore）
- `@/lib/utils/locale` — `MYRM_LOCALE_COOKIE_NAME`、`parseLocaleQueryParam`
- `client-messages.ts` `resolveInitialLocale` — 营销站 `?locale=` 优先，其次已存 cookie，再按浏览器 `navigator.languages` 协商
- `@/components/layout/PageLayout` — shell-first 页面壳

## 首次访问 Locale 自动检测

首次访问无已存 locale 时，`client-messages.ts` 解析浏览器语言列表（任何中文变体归 `zh`），匹配 `locales` 列表后持久化；无匹配回退 `'en'`，覆盖 WebUI / Cloud / Tauri 三部署场景。`DocumentLang` 与 `useDocumentTitle` 在客户端同步 `<html lang>` 与标题。

## 约束

- UI 文案禁止硬编码；使用 `useTranslations` + `locales/`
- 新文案只写入 `locales/en.json` 与 `locales/zh.json`；`locales/namespaces/` 是 `i18n:split` 的生成物，禁止手写，也禁止另建 `src/locales/` 之类的并行文案目录（运行时只读 `locales/namespaces/`，并行目录永不会被加载）
- `locales/{lang}.json` 必须是合法 JSON；`pretest` / `build` 首步 `i18n:split` 会对 SSOT 执行 `JSON.parse`
- Security Profile 委派权限 UI 文案键（语言间 parity 由 `verify:i18n` 强制）：`settings.securityPolicy.permissionTypes`（`securityPolicyUtils.KNOWN_PERMISSIONS` 的每个 id 都要有标签）、`settings.securityPolicy.delegationPermissionsGuide`（含 `bindingHint` 子智能体绑定导航）
- 静态门禁（`verify:i18n`、`verify-i18n-references`）只看得见写成字面量的 key；`t(变量)` 或模板字符串拼出来的 key，取到的值没人检查，缺了就在界面上露出原始 key 路径。这样的 key 族必须把「取值集合」导出为常量（如 `ARTIFACT_TYPES`、`WEATHER_LABEL_KEYS`）或纯函数，并登记到 `__tests__/dynamic-key-families.test.ts`
- use-intl 4 不读取 `defaultValue` / `defaultMessage`，缺键时返回 `命名空间.key` 路径；调用里带这两个选项只会让人误以为有兜底，`verify:intl-options` 门禁（`bun run lint`）对它零容忍。取值由代码闭集决定的 key 直接 `t(key)`；取值来自服务端开放词表（权限名、来源标签、错误类别、套餐特性）的用 `lib/i18n/translateOrRaw`：语言包有键就翻译，没有就原样显示服务端给的值。迁移向导里同类的分组名、车道标题沿用该模块的「导出码表 + `Set.has`」写法

## 首屏语言包契约

- 聊天路由（`/` 与 `/:chatId`）启动只加载 `shell.json`；`deferred.json` 仅在非聊天路由加载，避免首屏加载非聊天语言包。
- chat 可达组件（含聊天内动态面板）引用的全部 key 必须留在 shell：`scripts/shell-keys.mjs` 从真实 import 图（入口 + `/` + `/:chatId` 及其 lazy panels）用 AST 提取 key 子集，`split-locale-namespaces.mjs` 生成 key 级 shell/deferred 拆分；39 个 `DEFERRED_NAMESPACES` 整段保留在 deferred。shell 中不再使用的非聊天页/设置页 key 下沉 deferred，deep merge 还原完整语言包。
- shell/deferred 分割由 `__tests__/locale-shell.test.ts` 与真实 `shell.json` 的 `__tests__/locale-shell-runtime.test.tsx` 守卫；home-route `settings.*` 引用必须通过 `scripts/scan-home-i18n-shell.mjs`（CI 在 verify-i18n 内执行）；启动语言包体积与 deferred 路由隔离由 `scripts/check-build-budget.mjs` 守卫。
i18n 质量门禁（`bun run verify:i18n`）：en 为唯一 SSOT，各语言必须与 en 键全集一致、叶子类型一致、ICU 占位符变量一致，且不得存在「与英文相同的翻译壳」（比较前剔除 emoji，加 emoji 装饰的英文值同样判壳；豁免清单 `scripts/i18n-shell-allowlist.json`；壳检测逻辑 SSOT 在 `scripts/i18n-shell-core.mjs`）。
代码引用门禁（`scripts/verify-i18n-references.mjs`，随 `verify:i18n` 执行）：静态扫描 `src/**\/*.{ts,tsx}` 的 `t()` 引用，按最近前驱同名翻译绑定归因命名空间，逐一校验 en.json（SSOT）键存在；调用位于同名绑定声明之前（helper 前置定义、t 由组件体传入）时退化为「同名绑定命名空间并集」验证（任一候选存在即通过）；无同名绑定文件（props/参数传入 t）的盲区治理：解析真实 import 引用链 + 调用点实参推导（调用方把翻译绑定作为实参/JSX 属性传给当前模块时直接采用其命名空间），再沿 import 引用链 BFS 递归向上归因（seen 防环、无固定深度上限，兼容多级 helper 转发链），防漏检根 `t('error')`、`memory.enabled` 类真实缺失；动态命名空间绑定（`useTranslations(<变量>)`）运行时命名空间由调用方决定，无法静态归因，与动态 key 同理跳过（不得递归继承，避免误归因到调用方其他翻译绑定）；`showI18nToast` 的 `titleKey`/options 中 `descriptionKey`/`action.label` 为完整键引用，独立于命名空间归因直接校验（三元 descriptionKey/action.label 分支由专用正则提取）；所有 `t()` 调用一律纳入检查——`{ fallback: 'x' }` 是插值对象而非 use-intl 兜底（translateFn 第 4 位置参数才是 fallback），不得假跳过——补 locale 间 parity 门禁的测量盲区，杜绝「组件引用但 SSOT 缺失」导致的运行时原始 key（MISSING_MESSAGE）。
内容补齐工作流：`scripts/i18n-dump-remaining.mjs` 导出剩余壳清单 → 人工或批量写入 `locales/<locale>.json`；写入后由 `verify:i18n` 与 `check-icu-syntax.mjs` 把关：每个 en 键都必须有目标语言译文（不得留下与英文相同的翻译壳），且文字必须是合法 ICU、不得残留机翻脚本的品牌 / 占位符记号（`__BR_…__`、`__PHn__`）。
