# i18n/ 模块架构

## 架构概述

Next.js App Router 国际化：`next-intl` 路由与 cookie locale 读写。翻译 SSOT 在 `locales/{lang}.json`（zh/en 两种界面语言）；`scripts/split-locale-namespaces.mjs` 生成 `locales/namespaces/` 供 shell/deferred 加载。

## 文件清单

| 文件                                    | 职责                                                                                              |
| --------------------------------------- | ------------------------------------------------------------------------------------------------- |
| `config.ts`                             | 支持 locale 列表与 defaultLocale                                                                  |
| `request.ts`                            | Server Component locale 解析（`loadShellMessages`）                                               |
| `load-messages.ts`                      | Server-only：shell / deferred namespace 文件加载                                                  |
| `locale-manifest.ts`                    | SSR shell vs deferred namespace 清单（含 `themeStudio` settings shell；deferred 顶层 `channels`） |
| `merge-messages.ts`                     | 浅合并 shell + deferred messages（settings 深合并）                                               |
| `__tests__/locale-shell.test.ts`        | shell/deferred 分割与 merge 单测                                                                  |
| `__tests__/ClientIntlProvider.test.tsx` | deferred fetch retry / fail-closed 单测                                                           |
| `__tests__/get-locale.test.ts`          | cookie 为受支持值 / 非法值（如 `zh-CN`）/ 缺失时的 locale 解析单测                                |
| `__tests__/dynamic-key-families.test.ts` | 运行时才算出的 key 族（权限 id、产物类型、上下文天气档位、桌面 Locked Use 诊断徽标、看板决策帧动作、思考强度选择器、Shell 后台任务退出类别、迁移向导预览分组与车道标题）的每个取值在中英两个语言文件里都有文案 |
| `__tests__/cron-copy-claims.test.ts` | 产品文案不得把定时任务说成「能力发现 / 按需加载」：Cron 开关关闭时 Agent 没有 cron 工具，唯一挂载路径是开关，能力发现只搜已绑定的技能；同一条文案里既提到定时任务又提到发现、按需加载的键，中英两个语言文件都不许有 |
| `ClientIntlProvider.tsx`                | mount 后 fetch `/api/i18n/deferred?lang=&v=`（按语言 + 翻译内容版本分 HTTP 缓存键）并 merge messages；失败 fail-closed + 指数 retry              |
| `deferred-locale-context.tsx`           | Settings 路由等待 deferred settings 加载后再渲染                                                  |
| `index.ts`                              | `getLocale`（cookie 读取，非受支持值回退 `defaultLocale`）/ `setLocale`（cookie 写入）            |
| `LocalizedProviders.tsx`                | 根 i18n + 全局 initializer 树（Suspense 内）                                                      |
| `DocumentLang.tsx`                      | 客户端同步 `<html lang>`                                                                          |
| `timezone.ts`                           | next-intl 必填的 `timeZone`：`NEXT_PUBLIC_DEFAULT_TIMEZONE` 优先，否则取运行时本地时区（读取失败回退 UTC）；`request.ts`（服务端）与 `ClientIntlProvider.tsx`（浏览器）共用，两端渲染同一份日期时间标记，避免水合不一致 |

## 依赖

- `locales/namespaces/` — 运行时按需读取（由 `split-locale-namespaces.mjs` 生成，gitignore）
- `@/lib/utils/locale` — `NEXT_LOCALE_COOKIE_NAME`、`parseLocaleQueryParam`
- 根 `middleware.ts` — 营销站 `?locale=` 写 cookie + 首次 Accept-Language 自动检测写 cookie
- `@/components/layout/PageLayout` — shell-first 页面壳

## 首次访问 Locale 自动检测

首次访问无 `NEXT_LOCALE` cookie 时，`middleware.ts` 通过 `negotiateLocale()` 解析 `Accept-Language` header（RFC 7231 §5.3.5 quality-factor），匹配 `locales` 列表（任何中文变体归 `zh`）后写入 cookie；浏览器偏好的语言不在列表内时取列表内下一个受支持的语言，无匹配时回退 `'en'`（国际默认），覆盖 WebUI / Cloud / Tauri 三部署场景。cookie 里的 locale 值不在 `locales` 列表内时，与缺失同等处理，重新检测并改写。`layout.tsx` 通过 `getLocale()` 动态设置 `<html lang>`，`DocumentLang` 在客户端同步。

## 约束

- UI 文案禁止硬编码；使用 `useTranslations` + `locales/`
- 新文案只写入 `locales/en.json` 与 `locales/zh.json`；`locales/namespaces/` 是 `i18n:split` 的生成物，禁止手写，也禁止另建 `src/locales/` 之类的并行文案目录（运行时只读 `locales/namespaces/`，并行目录永不会被加载）
- `locales/{lang}.json` 必须是合法 JSON；`pretest` / `build` 首步 `i18n:split` 会对 SSOT 执行 `JSON.parse`
- Security Profile 委派权限 UI 文案键（语言间 parity 由 `verify:i18n` 强制）：`settings.securityPolicy.permissionTypes`（`securityPolicyUtils.KNOWN_PERMISSIONS` 的每个 id 都要有标签）、`settings.securityPolicy.delegationPermissionsGuide`（含 `bindingHint` 子智能体绑定导航）
- 静态门禁（`verify:i18n`、`verify-i18n-references`）只看得见写成字面量的 key；`t(变量)` 或模板字符串拼出来的 key，取到的值没人检查，缺了就在界面上露出原始 key 路径。这样的 key 族必须把「取值集合」导出为常量（如 `ARTIFACT_TYPES`、`WEATHER_LABEL_KEYS`）或纯函数，并登记到 `__tests__/dynamic-key-families.test.ts`
- next-intl 4 不读取 `defaultValue` / `defaultMessage`，缺键时返回 `命名空间.key` 路径；调用里带这两个选项只会让人误以为有兜底，`verify:intl-options` 门禁（`bun run lint`）对它零容忍。取值由代码闭集决定的 key 直接 `t(key)`；取值来自服务端开放词表（权限名、来源标签、错误类别、套餐特性）的用 `lib/i18n/translateOrRaw`：语言包有键就翻译，没有就原样显示服务端给的值。迁移向导里同类的分组名、车道标题沿用该模块的「导出码表 + `Set.has`」写法

## 首屏体积（prod `next start`，2026-07-13 实测）

| 指标                  | 当前 prod             |
| --------------------- | --------------------- |
| HTML transfer         | ~447KB                |
| TTFB                  | ~105ms                |
| SSR `MISSING_MESSAGE` | 无（memory 在 shell） |

deferred 顶层 namespace 仅 `channels`；`memory` 必须在 SSR shell（`ChatWindow` 等首屏组件引用）。
home-route `settings.*` 引用必须通过 `scripts/scan-home-i18n-shell.mjs`（CI 在 verify-i18n 内执行）。
i18n 质量门禁（`bun run verify:i18n`）：en 为唯一 SSOT，各语言必须与 en 键全集一致、叶子类型一致、ICU 占位符变量一致，且不得存在「与英文相同的翻译壳」（比较前剔除 emoji，加 emoji 装饰的英文值同样判壳；豁免清单 `scripts/i18n-shell-allowlist.json`；壳检测逻辑 SSOT 在 `scripts/i18n-shell-core.mjs`）。
代码引用门禁（`scripts/verify-i18n-references.mjs`，随 `verify:i18n` 执行）：静态扫描 `src/**\/*.{ts,tsx}` 的 `t()` 引用，按最近前驱同名翻译绑定归因命名空间，逐一校验 en.json（SSOT）键存在；调用位于同名绑定声明之前（helper 前置定义、t 由组件体传入）时退化为「同名绑定命名空间并集」验证（任一候选存在即通过）；无同名绑定文件（props/参数传入 t）的盲区治理：解析真实 import 引用链 + 调用点实参推导（调用方把翻译绑定作为实参/JSX 属性传给当前模块时直接采用其命名空间），再沿 import 引用链 BFS 递归向上归因（seen 防环、无固定深度上限，兼容多级 helper 转发链），防漏检根 `t('error')`、`memory.enabled` 类真实缺失；动态命名空间绑定（`useTranslations(<变量>)`）运行时命名空间由调用方决定，无法静态归因，与动态 key 同理跳过（不得递归继承，避免误归因到调用方其他翻译绑定）；`showI18nToast` 的 `titleKey`/options 中 `descriptionKey`/`action.label` 为完整键引用，独立于命名空间归因直接校验（三元 descriptionKey/action.label 分支由专用正则提取）；所有 `t()` 调用一律纳入检查——`{ fallback: 'x' }` 是插值对象而非 next-intl 兜底（translateFn 第 4 位置参数才是 fallback），不得假跳过——补 locale 间 parity 门禁的测量盲区，杜绝「组件引用但 SSOT 缺失」导致的运行时原始 key（MISSING_MESSAGE）。
内容补齐工作流：`scripts/i18n-dump-remaining.mjs` 导出剩余壳清单 → 人工或批量写入 `locales/<locale>.json`；写入后由 `verify:i18n` 与 `check-icu-syntax.mjs` 把关：每个 en 键都必须有目标语言译文（不得留下与英文相同的翻译壳），且文字必须是合法 ICU、不得残留机翻脚本的品牌 / 占位符记号（`__BR_…__`、`__PHn__`）。
