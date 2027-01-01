/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const manager = vi.hoisted(() => ({ set: vi.fn() }));

vi.mock('@/services/config', () => ({ getConfigSyncManager: () => manager }));
vi.mock('@/services/memory/reindex', () => ({
  getMemoryOrphanEstimate: vi.fn().mockResolvedValue({ total_memories: 0 }),
  startMemoryReindex: vi.fn(),
  getMemoryReindexStatus: vi.fn(),
}));

import useRetrievalStore from '@/store/useRetrievalStore';
import { enableEmbedding, readQuickCredentials } from '../retrieval/retrievalSetup';

const fetchMock = vi.fn();
const reply = (body: { success?: boolean; message?: string }, ok = true) => ({ ok, json: async () => body });

const JINA = { providerId: 'jina_ai', apiKey: 'jina-key' };

/** The JSON body of the n-th request sent to the validation proxy. */
function requestBody(call = 0): Record<string, string | null> {
  const [, init] = fetchMock.mock.calls[call] as [string, RequestInit];
  return JSON.parse(String(init.body));
}

const applied = (provider: string, model: string, apiKey: string) => ({ provider, model, apiKey, apiBase: '' });

describe('retrieval quick setup', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    manager.set.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    useRetrievalStore.getState().reset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  describe('readQuickCredentials', () => {
    it('starts on the default provider without a key', () => {
      expect(readQuickCredentials(useRetrievalStore.getState().embeddingConfig)).toEqual({
        providerId: 'siliconflow',
        apiKey: '',
      });
    });

    it('takes what was typed into the embedding config', () => {
      const typed = applied('voyage', 'voyage-3', 'typed-key');

      expect(readQuickCredentials(typed)).toEqual({ providerId: 'voyage', apiKey: 'typed-key' });
    });

    it('serves OpenAI, which needs no address of its own', () => {
      const openai = applied('openai', 'text-embedding-3-small', 'openai-key');

      expect(readQuickCredentials(openai)).toEqual({ providerId: 'openai', apiKey: 'openai-key' });
    });

    it('does not offer a provider the quick setup cannot use, nor carry its key over', () => {
      const azure = applied('azure', 'text-embedding-3-small', 'azure-key');

      expect(readQuickCredentials(azure)).toEqual({ providerId: 'siliconflow', apiKey: '' });
    });
  });

  describe('enableEmbedding', () => {
    it('applies the provider’s preset embedding model with the entered key', async () => {
      fetchMock.mockResolvedValueOnce(reply({ success: true, message: 'Validation successful (dimension: 1024)' }));

      await enableEmbedding(JINA);

      expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/integrations/retrieval/embedding');
      expect(requestBody()).toMatchObject({
        model: 'jina_ai/jina-embeddings-v3',
        api_key: 'jina-key',
        api_base: null,
        provider: 'jina_ai',
      });
      expect(useRetrievalStore.getState()).toMatchObject({
        embeddingConfig: applied('jina_ai', 'jina-embeddings-v3', 'jina-key'),
        embeddingApplied: true,
        embeddingApplyStatus: 'success',
      });
    });

    it('applies OpenAI’s preset with its own model name and no address', async () => {
      fetchMock.mockResolvedValueOnce(reply({ success: true, message: 'Validation successful (dimension: 1536)' }));

      await enableEmbedding({ providerId: 'openai', apiKey: 'openai-key' });

      expect(requestBody()).toMatchObject({
        model: 'text-embedding-3-small',
        api_key: 'openai-key',
        api_base: null,
        provider: 'openai',
      });
      expect(useRetrievalStore.getState().embeddingApplied).toBe(true);
    });

    it('reports a rejected key and leaves the model unapplied', async () => {
      fetchMock.mockResolvedValueOnce(reply({ success: false, message: 'Validation failed: Invalid key' }, false));

      await enableEmbedding(JINA);

      expect(useRetrievalStore.getState()).toMatchObject({
        embeddingApplied: false,
        embeddingApplyStatus: 'error',
        embeddingApplyMessage: 'Validation failed: Invalid key',
      });
    });

    it('asks for a key instead of sending an empty one', async () => {
      await enableEmbedding({ providerId: 'jina_ai', apiKey: '' });

      expect(fetchMock).not.toHaveBeenCalled();
      expect(useRetrievalStore.getState()).toMatchObject({
        embeddingApplied: false,
        embeddingApplyMessage: 'Missing required fields',
      });
    });
  });
});
