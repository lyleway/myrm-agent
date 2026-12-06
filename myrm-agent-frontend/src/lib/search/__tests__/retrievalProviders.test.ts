import { describe, expect, it } from 'vitest';

import {
  DEFAULT_PROVIDER_ID,
  EMBEDDING_PROVIDERS,
  QUICK_SETUP_PROVIDERS,
  getPresetModel,
  toRoutedModelId,
} from '../retrievalProviders';

describe('toRoutedModelId', () => {
  it.each([
    ['openai', 'text-embedding-3-small', 'text-embedding-3-small'],
    ['siliconflow', 'BAAI/bge-m3', 'openai/BAAI/bge-m3'],
    ['openai_compatible', 'my-model', 'openai/my-model'],
    ['jina_ai', 'jina-embeddings-v3', 'jina_ai/jina-embeddings-v3'],
    ['cohere', 'embed-multilingual-v3.0', 'cohere/embed-multilingual-v3.0'],
  ])('routes %s / %s as %s', (providerId, model, expected) => {
    expect(toRoutedModelId(providerId, model)).toBe(expected);
  });
});

describe('preset models', () => {
  it('is the first listed model, and empty where the user types the model name', () => {
    for (const provider of EMBEDDING_PROVIDERS) {
      expect(getPresetModel([provider], provider.id)).toBe(provider.models[0]?.value ?? '');
    }
  });

  it('starts the default provider on the multilingual model', () => {
    expect(DEFAULT_PROVIDER_ID).toBe('siliconflow');
    expect(getPresetModel(EMBEDDING_PROVIDERS, DEFAULT_PROVIDER_ID)).toBe('BAAI/bge-m3');
  });

  it('presets Cohere to its multilingual embedding rather than the English-only one', () => {
    expect(getPresetModel(EMBEDDING_PROVIDERS, 'cohere')).toBe('embed-multilingual-v3.0');
  });

  it('has no preset for an unknown provider or one that needs a custom model name', () => {
    expect(getPresetModel(EMBEDDING_PROVIDERS, 'unknown')).toBe('');
    expect(getPresetModel(EMBEDDING_PROVIDERS, 'openai_compatible')).toBe('');
  });
});

describe('quick setup providers', () => {
  it('are exactly the allowlist: a provider joins only by being named there', () => {
    expect(QUICK_SETUP_PROVIDERS.map((provider) => provider.id).sort()).toEqual([
      'cohere',
      'jina_ai',
      'openai',
      'siliconflow',
      'voyage',
    ]);
  });

  it('leave out the providers that need an endpoint or a custom model name', () => {
    const ids = QUICK_SETUP_PROVIDERS.map((provider) => provider.id);

    expect(ids).not.toContain('azure');
    expect(ids).not.toContain('openai_compatible');
  });

  it('have a preset embedding model and ask the user for no endpoint', () => {
    for (const provider of QUICK_SETUP_PROVIDERS) {
      expect(getPresetModel(EMBEDDING_PROVIDERS, provider.id)).not.toBe('');
      expect(provider.requiresApiBase ?? false).toBe(false);
    }
  });

  it('include the provider that new configurations start on', () => {
    expect(QUICK_SETUP_PROVIDERS.map((provider) => provider.id)).toContain(DEFAULT_PROVIDER_ID);
  });
});
