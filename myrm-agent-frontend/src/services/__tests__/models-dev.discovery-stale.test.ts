import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ProviderConfig } from '@/store/config/providerTypes';
import useProviderStore from '@/store/useProviderStore';

const discoverModelsFromEndpoint = vi.hoisted(() => vi.fn());
const apiRequest = vi.hoisted(() => vi.fn());

vi.mock('@/services/llm-config', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/llm-config')>()),
  discoverModelsFromEndpoint,
}));

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  apiRequest,
}));

describe('models-dev stale discovery preservation and 30s transient failure cooldown', () => {
  let fetchModelsFromApi: typeof import('../models-dev').fetchModelsFromApi;
  let resetDiscoveryCooldownForTest: typeof import('../models-dev').resetDiscoveryCooldownForTest;

  beforeEach(async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-29T10:00:00Z'));
    vi.resetModules();
    discoverModelsFromEndpoint.mockReset();
    apiRequest.mockReset();
    ({ fetchModelsFromApi, resetDiscoveryCooldownForTest } = await import('../models-dev'));
    resetDiscoveryCooldownForTest();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('preserves previous confirmed models and marks stale + lastRefreshError on transient failure', async () => {
    discoverModelsFromEndpoint.mockResolvedValueOnce({
      success: false,
      models: [],
      error: '502 Bad Gateway',
    });

    const result = await fetchModelsFromApi('https://api.example.test/v1', 'sk-test', {
      providerId: 'openai',
      previousModels: ['gpt-4o', 'gpt-4.1'],
    });

    expect(result.success).toBe(false);
    expect(result.stale).toBe(true);
    expect(result.lastRefreshError).toBe('502 Bad Gateway');
    expect(result.models).toEqual(['gpt-4o', 'gpt-4.1']);
  });

  it('honors the 30s transient failure cooldown and recovers cleanly after cooldown expires', async () => {
    discoverModelsFromEndpoint.mockRejectedValueOnce(new Error('network timeout'));

    const first = await fetchModelsFromApi('https://api.example.test/v1', 'sk-test', {
      providerId: 'openai',
      previousModels: ['gpt-4o'],
    });
    expect(first.stale).toBe(true);
    expect(first.models).toEqual(['gpt-4o']);
    expect(discoverModelsFromEndpoint).toHaveBeenCalledTimes(1);

    // Within 30s cooldown: returns stale preserved list without hammering upstream
    vi.advanceTimersByTime(10_000);
    const second = await fetchModelsFromApi('https://api.example.test/v1', 'sk-test', {
      providerId: 'openai',
      previousModels: ['gpt-4o'],
    });
    expect(second.stale).toBe(true);
    expect(second.models).toEqual(['gpt-4o']);
    expect(second.lastRefreshError).toBe('network timeout');
    expect(discoverModelsFromEndpoint).toHaveBeenCalledTimes(1);

    // After 30s cooldown: probes again and clears stale on success
    vi.advanceTimersByTime(25_000);
    discoverModelsFromEndpoint.mockResolvedValueOnce({
      success: true,
      models: ['gpt-4o', 'gpt-5'],
      normalized_api_url: 'https://api.example.test/v1',
    });
    const third = await fetchModelsFromApi('https://api.example.test/v1', 'sk-test', {
      providerId: 'openai',
      previousModels: ['gpt-4o'],
    });
    expect(third.success).toBe(true);
    expect(third.stale).toBe(false);
    expect(third.models).toEqual(['gpt-4o', 'gpt-5']);
    expect(discoverModelsFromEndpoint).toHaveBeenCalledTimes(2);
  });

  it('preserves store availableModels and enabledModels while marking discoveryStatus stale', () => {
    const provider: ProviderConfig = {
      id: 'openai',
      routingProfile: 'openai',
      name: 'OpenAI',
      isBuiltIn: true,
      isEnabled: true,
      apiKeys: [{ id: 'k1', key: 'sk-test', remark: '', isActive: true }],
      apiUrl: 'https://api.openai.com/v1',
      enabledModels: ['gpt-4o'],
      availableModels: ['gpt-4o', 'gpt-4o-mini'],
    };

    useProviderStore.setState({
      providers: [provider],
      discoveryStatus: {},
    });

    useProviderStore.getState().recordProviderDiscoveryFailure('openai', 'gateway timeout');

    const state = useProviderStore.getState();
    expect(state.providers[0].availableModels).toEqual(['gpt-4o', 'gpt-4o-mini']);
    expect(state.providers[0].enabledModels).toEqual(['gpt-4o']);
    expect(state.discoveryStatus.openai.stale).toBe(true);
    expect(state.discoveryStatus.openai.lastRefreshError).toBe('gateway timeout');
    expect(state.discoveryStatus.openai.lastConfirmedModels).toEqual(['gpt-4o', 'gpt-4o-mini']);

    useProviderStore.getState().recordProviderDiscoverySuccess('openai', ['gpt-4o', 'gpt-4.1']);
    const recovered = useProviderStore.getState();
    expect(recovered.discoveryStatus.openai.stale).toBe(false);
    expect(recovered.discoveryStatus.openai.lastRefreshError).toBeNull();
    expect(recovered.discoveryStatus.openai.lastConfirmedModels).toEqual(['gpt-4o', 'gpt-4.1']);
  });
});
