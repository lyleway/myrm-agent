import { describe, expect, it } from 'vitest';
import type { ModelCapabilities } from '@/services/llm-config';
import type { CustomModelInfo, ProviderConfig } from '@/store/config/providerTypes';
import {
  applyLocalOwnedFallbacks,
  buildPreflightPairs,
  buildPreflightSignature,
  collectLocalCapabilities,
  groupModelsByProvider,
  makeModelKey,
  mapPreflightResults,
  mergeFetchedCapabilities,
  perMillionToPerToken,
  type EnabledModel,
  type ModelCost,
} from '../model-picker-catalog';

function makeProvider(overrides: Partial<ProviderConfig> & { id: string }): ProviderConfig {
  return {
    routingProfile: overrides.id,
    name: overrides.id,
    isBuiltIn: false,
    isEnabled: true,
    apiKeys: [],
    apiUrl: '',
    enabledModels: [],
    availableModels: [],
    ...overrides,
  };
}

const CAPS: ModelCapabilities = {
  supports_vision: false,
  supports_function_calling: true,
  supports_reasoning: false,
  supports_audio_input: false,
  supports_video_input: false,
  supports_web_search: false,
  supports_prompt_caching: false,
  input_cost_per_token: 0.000002,
  output_cost_per_token: 0.000008,
  max_input_tokens: 128_000,
  max_output_tokens: null,
};

const OPENAI = makeProvider({ id: 'openai', name: 'OpenAI', providerType: 'openai-like' });
const CUSTOM_PROXY = makeProvider({ id: 'custom_proxy', name: 'Custom Proxy', providerType: 'openai-like' });
const OLLAMA = makeProvider({ id: 'ollama', name: 'Ollama' });
const ENABLED: EnabledModel[] = [
  { providerId: 'openai', providerName: 'OpenAI', model: 'gpt-4o' },
  { providerId: 'openai', providerName: 'OpenAI', model: 'o3' },
  { providerId: 'ollama', providerName: 'Ollama', model: 'llama3' },
];

describe('perMillionToPerToken', () => {
  it('converts USD/M to USD/token and preserves explicit zero', () => {
    expect(perMillionToPerToken(2)).toBeCloseTo(0.000002, 12);
    expect(perMillionToPerToken(0)).toBe(0);
    expect(perMillionToPerToken(undefined)).toBeNull();
    expect(perMillionToPerToken(-1)).toBeNull();
  });
});

describe('collectLocalCapabilities', () => {
  it('keys capabilities by full providerId/rawModel, converts prices to per-token, and queues incomplete records', () => {
    const customInfo: Record<string, CustomModelInfo> = {
      'openai/o3': {
        source: 'user',
        lastUpdated: '2026-01-01',
        supports_reasoning: true,
        max_input_tokens: 200_000,
        input_cost_per_million: 2,
        output_cost_per_million: 8,
      },
    };

    const { mapped, costs, toFetch, localByKey } = collectLocalCapabilities(ENABLED, [OPENAI, OLLAMA], customInfo);

    expect(mapped['openai/o3']).toMatchObject({
      supports_reasoning: true,
      max_input_tokens: 200_000,
      supports_vision: false,
      input_cost_per_token: 0.000002,
      output_cost_per_token: 0.000008,
    });
    expect(costs['openai/o3']).toEqual({ input: 2, output: 8 });
    // Partial local record (missing supports_vision & supports_function_calling) still queues for server merge.
    expect(toFetch).toEqual(['openai/gpt-4o', 'openai/o3', 'ollama/llama3']);
    expect(localByKey['openai/o3']).toEqual(customInfo['openai/o3']);
  });

  it('keeps explicit $0 pricing and skips fetch when all local fields are explicitly populated', () => {
    const customInfo: Record<string, CustomModelInfo> = {
      'openai/o3': {
        source: 'user',
        lastUpdated: '2026-01-01',
        supports_vision: false,
        supports_function_calling: true,
        supports_reasoning: true,
        max_input_tokens: 200_000,
        input_cost_per_million: 0,
        output_cost_per_million: 0,
      },
    };

    const { mapped, costs, toFetch } = collectLocalCapabilities(ENABLED, [OPENAI, OLLAMA], customInfo);

    expect(mapped['openai/o3'].input_cost_per_token).toBe(0);
    expect(mapped['openai/o3'].output_cost_per_token).toBe(0);
    expect(costs['openai/o3']).toEqual({ input: 0, output: 0 });
    expect(toFetch).toEqual(['openai/gpt-4o', 'ollama/llama3']);
  });

  it('isolates two providers exposing the same raw model name', () => {
    const dualEnabled: EnabledModel[] = [
      { providerId: 'openai', providerName: 'OpenAI', model: 'gpt-4o' },
      { providerId: 'custom_proxy', providerName: 'Custom Proxy', model: 'gpt-4o' },
    ];
    const customInfo: Record<string, CustomModelInfo> = {
      'openai/gpt-4o': {
        source: 'user',
        lastUpdated: '2026-01-01',
        supports_vision: true,
        max_input_tokens: 128_000,
        input_cost_per_million: 2.5,
        output_cost_per_million: 10,
      },
      'custom_proxy/gpt-4o': {
        source: 'user',
        lastUpdated: '2026-01-01',
        supports_vision: false,
        max_input_tokens: 32_000,
        input_cost_per_million: 0,
        output_cost_per_million: 0,
      },
    };

    const { mapped, costs } = collectLocalCapabilities(dualEnabled, [OPENAI, CUSTOM_PROXY], customInfo);

    expect(mapped['openai/gpt-4o'].max_input_tokens).toBe(128_000);
    expect(mapped['openai/gpt-4o'].supports_vision).toBe(true);
    expect(costs['openai/gpt-4o']).toEqual({ input: 2.5, output: 10 });

    expect(mapped['custom_proxy/gpt-4o'].max_input_tokens).toBe(32_000);
    expect(mapped['custom_proxy/gpt-4o'].supports_vision).toBe(false);
    expect(costs['custom_proxy/gpt-4o']).toEqual({ input: 0, output: 0 });
  });
});

describe('mergeFetchedCapabilities', () => {
  it('stores fetched capabilities under full providerId/rawModel and converts per-token prices to per million', () => {
    const mapped: Record<string, ModelCapabilities> = {};
    const costs: Record<string, ModelCost> = {};

    mergeFetchedCapabilities(
      { 'openai/gpt-4o': CAPS },
      ['openai/gpt-4o', 'openai/missing'],
      mapped,
      costs,
    );

    expect(mapped['openai/gpt-4o']).toEqual(CAPS);
    expect(costs['openai/gpt-4o']).toEqual({ input: 2, output: 8 });
    expect(Object.keys(mapped)).toEqual(['openai/gpt-4o']);
  });

  it('merges partial local overrides per-field while preserving explicit false and $0', () => {
    const localByKey: Record<string, CustomModelInfo> = {
      'openai/gpt-4o': {
        source: 'user',
        lastUpdated: '2026-01-01',
        supports_vision: false,
        input_cost_per_million: 0,
        output_cost_per_million: 0,
      },
    };
    const mapped: Record<string, ModelCapabilities> = {};
    const costs: Record<string, ModelCost> = {};

    mergeFetchedCapabilities(
      {
        'openai/gpt-4o': {
          ...CAPS,
          supports_vision: true,
          supports_reasoning: true,
          supports_web_search: true,
          max_input_tokens: 128_000,
          max_output_tokens: 16_384,
        },
      },
      ['openai/gpt-4o'],
      mapped,
      costs,
      localByKey,
    );

    expect(mapped['openai/gpt-4o']).toMatchObject({
      supports_vision: false,
      supports_function_calling: true,
      supports_reasoning: true,
      supports_web_search: true,
      max_input_tokens: 128_000,
      max_output_tokens: 16_384,
      input_cost_per_token: 0,
      output_cost_per_token: 0,
    });
    expect(costs['openai/gpt-4o']).toEqual({ input: 0, output: 0 });
  });

  it('keeps capabilities without prices out of the cost map', () => {
    const mapped: Record<string, ModelCapabilities> = {};
    const costs: Record<string, ModelCost> = {};
    const free = { ...CAPS, input_cost_per_token: null, output_cost_per_token: null };

    mergeFetchedCapabilities({ 'ollama/llama3': free }, ['ollama/llama3'], mapped, costs);

    expect(mapped['ollama/llama3']).toEqual(free);
    expect(costs).toEqual({});
  });
});

describe('applyLocalOwnedFallbacks', () => {
  it('prices self-hosted endpoints at zero and leaves hosted and explicitly priced models alone', () => {
    const lmStudio = makeProvider({ id: 'lm_studio', name: 'LM Studio' });
    const models: EnabledModel[] = [...ENABLED, { providerId: 'lm_studio', providerName: 'LM Studio', model: 'qwen' }];
    const costs: Record<string, ModelCost> = { 'ollama/llama3': { input: 0.5, output: 1 } };

    applyLocalOwnedFallbacks(costs, models, [OPENAI, OLLAMA, lmStudio]);

    expect(costs['ollama/llama3']).toEqual({ input: 0.5, output: 1 });
    expect(costs['lm_studio/qwen']).toEqual({ input: 0, output: 0, isLocalOwned: true });
    expect(costs['openai/gpt-4o']).toBeUndefined();
  });

  it('treats loopback API URLs as local', () => {
    const local = makeProvider({ id: 'my-vllm', apiUrl: 'http://localhost:8000/v1' });
    const costs: Record<string, ModelCost> = {};

    applyLocalOwnedFallbacks(costs, [{ providerId: 'my-vllm', providerName: 'vLLM', model: 'qwen' }], [local]);

    expect(costs['my-vllm/qwen']).toEqual({ input: 0, output: 0, isLocalOwned: true });
  });
});

describe('groupModelsByProvider', () => {
  const providers = [OPENAI, OLLAMA];
  const costs: Record<string, ModelCost> = { 'ollama/llama3': { input: 0, output: 0, isLocalOwned: true } };

  it('groups all models by provider in first-seen order when the search is empty', () => {
    const groups = groupModelsByProvider(ENABLED, providers, '  ', costs);

    expect(groups.map((g) => [g.provider.id, g.models])).toEqual([
      ['openai', ['gpt-4o', 'o3']],
      ['ollama', ['llama3']],
    ]);
  });

  it('matches model and provider names case-insensitively', () => {
    expect(groupModelsByProvider(ENABLED, providers, 'GPT', costs).map((g) => g.models)).toEqual([['gpt-4o']]);
    expect(groupModelsByProvider(ENABLED, providers, 'ollama', costs).map((g) => g.models)).toEqual([['llama3']]);
    expect(groupModelsByProvider(ENABLED, providers, 'zzz', costs)).toEqual([]);
  });

  it.each(['$0', '0', 'free', 'local', '本地', '免费'])('lists only local-owned models for the %s query', (query) => {
    const groups = groupModelsByProvider(ENABLED, providers, query, costs);

    expect(groups.map((g) => g.models)).toEqual([['llama3']]);
  });

  it('skips models whose provider is no longer configured', () => {
    expect(groupModelsByProvider(ENABLED, [OPENAI], '', costs).map((g) => g.provider.id)).toEqual(['openai']);
  });
});

describe('preflight helpers', () => {
  it('builds candidate pairs keyed by providerId/rawModel only for models with a provider and known capabilities', () => {
    const pairs = buildPreflightPairs(ENABLED, [OPENAI], {
      [makeModelKey('openai', 'gpt-4o')]: CAPS,
      [makeModelKey('ollama', 'llama3')]: CAPS,
      [makeModelKey('openai', 'o3')]: { ...CAPS, max_input_tokens: null },
    });

    expect(pairs.map((p) => [p.providerId, p.model, p.modelKey, p.maxInput])).toEqual([
      ['openai', 'gpt-4o', 'openai/gpt-4o', 128_000],
      ['openai', 'o3', 'openai/o3', null],
    ]);
  });

  it('changes the request signature whenever the session context or candidates change', () => {
    const pairs = buildPreflightPairs(ENABLED, [OPENAI, OLLAMA], { 'openai/gpt-4o': CAPS });
    const base = { chatId: 'c1', estimatedTokens: 1000, compressStartRatio: 0.5, turnCount: 3 };
    const signature = buildPreflightSignature(base, pairs);

    expect(buildPreflightSignature({ ...base }, pairs)).toBe(signature);
    for (const change of [
      { chatId: 'c2' },
      { estimatedTokens: 1001 },
      { compressStartRatio: null },
      { turnCount: 4 },
    ]) {
      expect(buildPreflightSignature({ ...base, ...change }, pairs)).not.toBe(signature);
    }
    expect(buildPreflightSignature(base, [])).not.toBe(signature);
  });

  it('maps server results by full providerId/rawModel without cross-provider collisions', () => {
    const dualEnabled: EnabledModel[] = [
      { providerId: 'openai', providerName: 'OpenAI', model: 'gpt-4o' },
      { providerId: 'custom_proxy', providerName: 'Custom Proxy', model: 'gpt-4o' },
    ];
    const pairs = buildPreflightPairs(dualEnabled, [OPENAI, CUSTOM_PROXY], {
      'openai/gpt-4o': { ...CAPS, max_input_tokens: 128_000 },
      'custom_proxy/gpt-4o': { ...CAPS, max_input_tokens: 16_000 },
    });
    const r1 = {
      model: 'openai/gpt-4o',
      found: true,
      new_window: 128_000,
      compress_threshold: 64_000,
      will_compress: false,
    };
    const r2 = {
      model: 'custom_proxy/gpt-4o',
      found: true,
      new_window: 16_000,
      compress_threshold: 8_000,
      will_compress: true,
    };

    expect(mapPreflightResults(pairs, { 'openai/gpt-4o': r1, 'custom_proxy/gpt-4o': r2 })).toEqual({
      'openai/gpt-4o': r1,
      'custom_proxy/gpt-4o': r2,
    });
  });
});
