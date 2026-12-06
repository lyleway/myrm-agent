import { DEFAULT_PROVIDER_ID, EMBEDDING_PROVIDERS, getPresetModel } from '@/lib/search/retrievalProviders';
import type { RetrievalConfig } from './types';

export const DEFAULT_CONFIG: RetrievalConfig = {
  embeddingConfig: {
    provider: DEFAULT_PROVIDER_ID,
    model: getPresetModel(EMBEDDING_PROVIDERS, DEFAULT_PROVIDER_ID),
    apiKey: '',
    apiBase: '',
  },
  embeddingApplied: false,
  embeddingAppliedAt: undefined,
  embeddingApplyStatus: 'idle',
  embeddingApplyMessage: undefined,
  orphanCount: 0,
  reindexStatus: 'idle',
  reindexProgress: { done: 0, total: 0 },
  reindexResult: null,
};
