/**
 * Stored `retrieval` values for the tests of the startup normalization and the merge: the current shape, and the shape
 * rows written by earlier clients have, which carries four fields no client reads any more.
 */

import type { RetrievalConfigValue } from '@/services/config/types';

const EMBEDDING_FIELDS = {
  embeddingConfig: { provider: 'siliconflow', model: 'BAAI/bge-m3', apiKey: 'embed-key', apiBase: '' },
  embeddingApplied: true,
  embeddingAppliedAt: 1_700_000_000_000,
};

/** What the store saves now: the embedding fields only. */
export const CURRENT_RETRIEVAL_VALUE: RetrievalConfigValue = EMBEDDING_FIELDS;

/** The four retired fields on top of the embedding ones, in the shape the stored rows of earlier clients have. */
export const RETIRED_RETRIEVAL_VALUE = {
  ...EMBEDDING_FIELDS,
  rerankerConfig: { provider: 'cohere', model: 'rerank-v3.5', apiKey: 'retired-key', apiBase: '' },
  rerankerApplied: true,
  rerankerAppliedAt: 1_700_000_100_000,
  enableAdvancedRetrieval: true,
} as RetrievalConfigValue;
