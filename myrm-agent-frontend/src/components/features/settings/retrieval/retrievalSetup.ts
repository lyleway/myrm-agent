import {
  DEFAULT_PROVIDER_ID,
  EMBEDDING_PROVIDERS,
  QUICK_SETUP_PROVIDERS,
  getPresetModel,
} from '@/lib/search/retrievalProviders';
import type { ProviderModelConfig } from '@/store/retrieval/types';
import useRetrievalStore from '@/store/useRetrievalStore';

/** The provider and key that set up semantic search. */
export interface QuickCredentials {
  providerId: string;
  apiKey: string;
}

/**
 * Where the quick setup starts: what was typed into or applied to the embedding config. A provider the quick setup
 * cannot use is not carried over.
 */
export function readQuickCredentials(embeddingConfig: ProviderModelConfig): QuickCredentials {
  if (!QUICK_SETUP_PROVIDERS.some((provider) => provider.id === embeddingConfig.provider)) {
    return { providerId: DEFAULT_PROVIDER_ID, apiKey: '' };
  }
  return { providerId: embeddingConfig.provider, apiKey: embeddingConfig.apiKey };
}

/** Applies the provider's preset embedding model; the outcome lands in the store's apply status and message. */
export async function enableEmbedding({ providerId, apiKey }: QuickCredentials): Promise<void> {
  const store = useRetrievalStore.getState();
  store.setEmbeddingConfig({
    provider: providerId,
    model: getPresetModel(EMBEDDING_PROVIDERS, providerId),
    apiKey,
    apiBase: '',
  });
  await store.applyEmbedding();
}
