# lib/search/ 模块架构

## 架构概述

检索相关纯逻辑：SearXNG 区域预设（与 harness 对齐）、Settings 中搜索服务商的可选范围、搜索验证失败怎样呈现并是否仍放行保存与启用，以及 Embedding/Reranker provider 目录（含各提供商的预设模型）。

## 文件清单

| 文件                                   | 地位 | 职责                                                                                                                                                                                                                                                        |
| -------------------------------------- | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `searchProviders.ts`                   | 核心 | `offerableSearchProviders`：新建配置只给仍收新配置的服务商（`acceptsNewConfig`），已有配置保留其在用服务商                                                                                                                                                  |
| `searchVerification.ts`                | 核心 | 搜索验证失败的呈现与放行：`isSearchCredentialsRejected`（业务码 `52004`）、`isSoftSearchServiceValidationFailure`（被拒的密钥、可重试错误、配额与限流仍放行保存与启用）、`searchVerificationFailureMessage`（被拒的密钥用界面语言的句子，其余用服务端原句） |
| `searxngPresets.ts`                    | 核心 | SearXNG region preset 常量与 detect/build 辅助函数                                                                                                                                                                                                          |
| `retrievalProviders.ts`                | 核心 | Embedding/Reranker provider 目录（每家首个模型即预设）、`QUICK_SETUP_PROVIDERS` 与 `toRoutedModelId`（Settings Apply 路径）                                                                                                                                 |
| `__tests__/retrievalProviders.test.ts` | 测试 | 预设模型取值、快速设置提供商集合、`toRoutedModelId` 单元测试                                                                                                                                                                                                |
| `__tests__/searchProviders.test.ts`    | 测试 | 新建配置不提供已停收服务商、已有配置保留其服务商的单元测试                                                                                                                                                                                                  |
| `__tests__/searchVerification.test.ts` | 测试 | 被拒的密钥的判定、软失败各类的放行与不放行、失败文案（被拒、服务端原句、无消息）的单元测试                                                                                                                                                                  |
| `__tests__/searxngPresets.test.ts`     | 测试 | preset detect/build 单元测试                                                                                                                                                                                                                                |

## 依赖

- `searchProviders.ts` 的消费方：`SearchServiceEditDialog.tsx`
- `searchVerification.ts` 的消费方：`SearchServiceEditDialog.tsx`、`SearchServiceCard.tsx`（两处共用同一套文案与放行规则，卡片与编辑框不会各说各话）
- `searxngPresets.ts` 的消费方：`SearchServiceEditDialog.tsx`、`store/config/quickSearchSetup.ts`
- `retrievalProviders.ts` 的消费方：`useRetrievalStore.ts`、`store/retrieval/defaults.ts` 与 `settings/retrieval/` 下的 `RetrievalCard.tsx`、`QuickSetup.tsx`、`AdvancedSetup.tsx`、`ProviderModelSelector.tsx`、`retrievalSetup.ts`
- Server 侧 SearXNG 静态配置：`myrm-agent-server/searxng/_ARCH.md`

## 约束

- 无 React 组件；Settings UI 在 `components/features/settings/`。
- Provider 列表为前端静态目录，运行时密钥与模型选择仍经 WebUI Settings → server inject。
