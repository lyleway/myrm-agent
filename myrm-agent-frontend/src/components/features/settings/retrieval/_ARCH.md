# settings/retrieval/

检索增强卡：语义搜索（嵌入模型）用一个提供商和密钥启用，默认页 `sections/ai-core/DefaultModelSection.tsx` 挂载 `RetrievalCard`。

嵌入模型只有「启用」（store 没有停用动作）；换提供商、自定义模型名或自托管端点走折叠的高级设置。聊天请求（`store/chat/createMessageRequest.ts`）不带任何检索模型字段：语义搜索跟随已应用的嵌入模型。

| 文件                        | 职责                                                                                                                     |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `RetrievalCard.tsx`         | 卡片编排：store 未加载时骨架屏；嵌入模型未生效时显示快速设置；本地 `edits` 叠加在 store 之上，未改动的字段继续跟随 store |
| `retrievalSetup.ts`         | 快速设置的业务编排（非 React）：`readQuickCredentials` 取已填提供商与密钥，`enableEmbedding` 套用预设模型并应用          |
| `QuickSetup.tsx`            | 一个提供商 + 一个密钥；提供商限 `QUICK_SETUP_PROVIDERS`（有预设嵌入模型、且不需要用户填端点的那些）                      |
| `EmbeddingRow.tsx`          | 状态标签 + 启用按钮；未生效时显示将应用的预设模型                                                                        |
| `DisclosureNotice.tsx`      | 外发数据说明                                                                                                             |
| `AdvancedSetup.tsx`         | 折叠区：一个 `ProviderModelSelector`，用于不同提供商、自定义模型名或自托管 OpenAI 兼容端点                               |
| `ProviderModelSelector.tsx` | Provider + 模型联动选择，应用经 `onApply` 交给调用方                                                                     |
| `ApiKeyField.tsx`           | 密钥输入（可显示/隐藏）                                                                                                  |
| `ApplyOutcome.tsx`          | 应用结果行（成功/失败文案，未应用过时不显示）                                                                            |
| `applyMessage.ts`           | `useApplyMessage`：把 store 记录的英文校验结果映射为当前语言                                                             |

依赖 `@/lib/search/retrievalProviders`（提供商目录与预设模型）和 `@/store/useRetrievalStore`（类型来自 `@/store/retrieval/types`）；嵌入模型更换后的记忆迁移提示由 `memory/settings/MemoryMigrationNotice` 承担，挂在嵌入行下方。
