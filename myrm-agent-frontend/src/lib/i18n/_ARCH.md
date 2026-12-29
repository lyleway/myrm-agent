# lib/i18n/ 模块架构

## 架构概述

非 React 运行时的 i18n 辅助层（SSE 流处理器、OS 通知等无法使用 `useTranslations` 的场景）。**与 `src/i18n/`（use-intl 路由/cookie）职责不同**，勿混用。

| 路径                  | 职责                                             |
| --------------------- | ------------------------------------------------ |
| `src/i18n/`           | App Router locale 解析、cookie、`use-intl` 配置 |
| `lib/i18n/`（本目录） | 纯函数：从 `#locales` JSON 解析通知文案、翻译器缺键兜底等 |

## 文件清单

| 文件                        | 职责                                                                                                                      |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `streamNotificationCopy.ts` | `resolveStreamLocale`、`getClarificationNotificationTitle`、`preloadNotificationCopy`（idle 动态加载 notifications 切片） |
| `translateOrRaw.ts`         | `translateOrRaw(t, key, raw)`：展示服务端开放词表时的统一兜底，语言包有该键就翻译，没有就原样显示 `raw`（use-intl 缺键返回键路径且不读 `defaultValue`，必须先 `t.has`）；`t` 取 `useTranslations` / `createTranslator` 的返回值 |
| `connectDoctor.ts`          | 连接诊断文案解析 — 诊断 detail → i18n message key / `DoctorSeverity` / status key 映射（`resolveDoctorMessageKey` / `resolveDoctorSeverity` / `resolveDoctorStatusKey`） |

## 依赖

- `locales/namespaces/{locale}/notifications.json` — notifications 切片（由 `i18n:split` 生成）
- 消费者：`src/store/chat/messageStream/handlers/*`（非组件层）

## 约束

- 新非 React i18n 辅助放本目录；路由级 i18n 仍放 `src/i18n/`
- 禁止硬编码用户可见文案
