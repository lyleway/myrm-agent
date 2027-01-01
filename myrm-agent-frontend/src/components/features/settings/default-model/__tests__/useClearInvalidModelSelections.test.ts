import { cleanup, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ProviderDiscoveryStatus } from '@/store/config/providerDiscoveryState';
import type { DefaultModelConfig, ProviderConfig, SingleModelSelection } from '@/store/config/providerTypes';
import useProviderStore from '@/store/useProviderStore';

import { isSelectionUsable, useClearInvalidModelSelections } from '../useClearInvalidModelSelections';

const NONE = { primary: null, fallback: null };

function makeProvider(overrides: Partial<ProviderConfig> = {}): ProviderConfig {
  return {
    id: 'openai',
    routingProfile: 'openai',
    name: 'OpenAI',
    isBuiltIn: true,
    isEnabled: true,
    apiKeys: [{ id: 'k1', key: 'sk-live', remark: '', isActive: true }],
    apiUrl: 'https://api.openai.com/v1',
    enabledModels: ['gpt-4o'],
    availableModels: ['gpt-4o'],
    ...overrides,
  };
}

function makeDefaultConfig(primary: SingleModelSelection): DefaultModelConfig {
  return {
    baseModel: { primary, fallback: null },
    liteModel: NONE,
    fastModeModel: null,
    routingConfig: null,
  };
}

afterEach(() => {
  cleanup();
});

describe('isSelectionUsable — R3 auth convergence and stale-discovery preservation', () => {
  it('keeps local no-auth providers (Ollama and LM Studio) usable without apiKeys', () => {
    const ollama = makeProvider({
      id: 'ollama',
      routingProfile: 'ollama',
      apiKeys: [],
      apiUrl: 'http://127.0.0.1:11434',
      enabledModels: ['qwen3:8b'],
    });
    const lmStudio = makeProvider({
      id: 'lm_studio',
      routingProfile: 'lm_studio',
      apiKeys: [],
      apiUrl: 'http://127.0.0.1:1234/v1',
      enabledModels: ['llama-3.3-8b'],
    });

    expect(isSelectionUsable([ollama], { providerId: 'ollama', model: 'qwen3:8b' })).toBe(true);
    expect(isSelectionUsable([lmStudio], { providerId: 'lm_studio', model: 'llama-3.3-8b' })).toBe(true);
  });

  it('keeps OAuth-connected providers usable without plain apiKeys', () => {
    const xai = makeProvider({
      id: 'xai',
      routingProfile: 'xai',
      apiKeys: [],
      oauthConnected: true,
      enabledModels: ['grok-3'],
    });

    expect(isSelectionUsable([xai], { providerId: 'xai', model: 'grok-3' })).toBe(true);
  });

  it('exempts redacted write-only active keys from invalid-selection clearing', () => {
    const redactedProvider = makeProvider({
      apiKeys: [{ id: 'k1', key: '', remark: 'server-stored', isActive: true, redacted: true }],
    });
    const hasKeyProvider = makeProvider({
      apiKeys: [{ id: 'k2', key: '', remark: 'server-stored', isActive: true, hasKey: true }],
    });
    const emptyUnredacted = makeProvider({
      apiKeys: [{ id: 'k3', key: '   ', remark: 'blank', isActive: true }],
    });

    expect(isSelectionUsable([redactedProvider], { providerId: 'openai', model: 'gpt-4o' })).toBe(true);
    expect(isSelectionUsable([hasKeyProvider], { providerId: 'openai', model: 'gpt-4o' })).toBe(true);
    expect(isSelectionUsable([emptyUnredacted], { providerId: 'openai', model: 'gpt-4o' })).toBe(false);
  });

  it('preserves saved selections when provider discovery is stale even if enabledModels is temporarily missing the model', () => {
    const staleProvider = makeProvider({
      enabledModels: [],
    });
    const discoveryStatus: Record<string, ProviderDiscoveryStatus> = {
      openai: {
        stale: true,
        lastConfirmedModels: ['gpt-4o'],
        lastConfirmedAt: 1_700_000_000_000,
        lastRefreshError: 'upstream timeout',
        lastFailureAt: 1_700_000_010_000,
      },
    };

    expect(isSelectionUsable([staleProvider], { providerId: 'openai', model: 'gpt-4o' }, discoveryStatus)).toBe(true);
  });

  it('still clears selections when the provider is explicitly disabled even if discovery was stale', () => {
    const disabledProvider = makeProvider({ isEnabled: false });
    const discoveryStatus: Record<string, ProviderDiscoveryStatus> = {
      openai: {
        stale: true,
        lastConfirmedModels: ['gpt-4o'],
        lastConfirmedAt: 1_700_000_000_000,
        lastRefreshError: 'upstream timeout',
        lastFailureAt: 1_700_000_010_000,
      },
    };

    expect(isSelectionUsable([disabledProvider], { providerId: 'openai', model: 'gpt-4o' }, discoveryStatus)).toBe(
      false,
    );
  });

  it('clears selections when the model is removed and provider discovery is not stale', () => {
    const provider = makeProvider({ enabledModels: ['gpt-4.1'] });
    expect(isSelectionUsable([provider], { providerId: 'openai', model: 'gpt-4o' }, {})).toBe(false);
  });
});

describe('useClearInvalidModelSelections hook integration', () => {
  it('does not clear Ollama, OAuth, redacted key, or stale-discovery selections on settings mount', () => {
    const ollama = makeProvider({
      id: 'ollama',
      routingProfile: 'ollama',
      apiKeys: [],
      apiUrl: 'http://127.0.0.1:11434',
      enabledModels: ['qwen3:8b'],
    });
    const xai = makeProvider({
      id: 'xai',
      routingProfile: 'xai',
      apiKeys: [],
      oauthConnected: true,
      enabledModels: ['grok-3'],
    });
    const redacted = makeProvider({
      id: 'anthropic',
      routingProfile: 'anthropic',
      apiKeys: [{ id: 'k1', key: '', remark: 'managed', isActive: true, redacted: true }],
      enabledModels: [],
    });

    const config: DefaultModelConfig = {
      baseModel: {
        primary: { providerId: 'ollama', model: 'qwen3:8b' },
        fallback: { providerId: 'xai', model: 'grok-3' },
      },
      liteModel: {
        primary: { providerId: 'anthropic', model: 'claude-sonnet-4-5' },
        fallback: null,
      },
      fastModeModel: null,
      routingConfig: null,
    };

    useProviderStore.setState({
      providers: [ollama, xai, redacted],
      defaultModelConfig: config,
      discoveryStatus: {
        anthropic: {
          stale: true,
          lastConfirmedModels: ['claude-sonnet-4-5'],
          lastConfirmedAt: 1_700_000_000_000,
          lastRefreshError: '503 Service Unavailable',
          lastFailureAt: 1_700_000_005_000,
        },
      },
      isInitialized: true,
      initError: null,
      initProviders: vi.fn(),
    });

    renderHook(() => useClearInvalidModelSelections(true));

    const after = useProviderStore.getState().defaultModelConfig;
    expect(after.baseModel.primary).toEqual({ providerId: 'ollama', model: 'qwen3:8b' });
    expect(after.baseModel.fallback).toEqual({ providerId: 'xai', model: 'grok-3' });
    expect(after.liteModel.primary).toEqual({ providerId: 'anthropic', model: 'claude-sonnet-4-5' });
  });

  it('clears a selection when its provider is explicitly disabled', () => {
    const disabled = makeProvider({ id: 'openai', isEnabled: false });
    useProviderStore.setState({
      providers: [disabled],
      defaultModelConfig: makeDefaultConfig({ providerId: 'openai', model: 'gpt-4o' }),
      discoveryStatus: {},
      isInitialized: true,
      initError: null,
      initProviders: vi.fn(),
    });

    renderHook(() => useClearInvalidModelSelections(true));

    expect(useProviderStore.getState().defaultModelConfig.baseModel.primary).toBeNull();
  });
});
