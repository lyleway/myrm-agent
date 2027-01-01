import { describe, expect, it } from 'vitest';

import type { AgentConfig } from '@/store/chat/types';
import type { DefaultModelConfig, ProviderConfig } from '@/store/config/providerTypes';
import {
  getModelUnavailabilityReason,
  resolveActiveModelBinding,
  resolveActiveModelSelection,
  resolveModelPickerTriggerDisplay,
} from '../model-binding';

const defaultProviders: ProviderConfig[] = [
  {
    id: 'openai',
    routingProfile: 'openai',
    name: 'OpenAI',
    isBuiltIn: true,
    isEnabled: true,
    apiKeys: [{ id: 'k1', key: 'sk-valid', remark: '', isActive: true }],
    apiUrl: 'https://api.openai.com/v1',
    enabledModels: ['gpt-4o'],
    availableModels: ['gpt-4o'],
  },
  {
    id: 'disabled_vendor',
    routingProfile: 'openai',
    name: 'Disabled Vendor',
    isBuiltIn: false,
    isEnabled: false,
    apiKeys: [{ id: 'k2', key: 'sk-disabled', remark: '', isActive: true }],
    apiUrl: 'https://disabled.example/v1',
    enabledModels: ['model-a'],
    availableModels: ['model-a'],
    providerType: 'openai-like',
  },
  {
    id: 'no_auth_vendor',
    routingProfile: 'openai',
    name: 'No Auth Vendor',
    isBuiltIn: false,
    isEnabled: true,
    apiKeys: [],
    apiUrl: 'https://cloud.example/v1',
    enabledModels: ['model-b'],
    availableModels: ['model-b'],
    providerType: 'openai-like',
  },
  {
    id: 'partial_vendor',
    routingProfile: 'openai',
    name: 'Partial Vendor',
    isBuiltIn: false,
    isEnabled: true,
    apiKeys: [{ id: 'k3', key: 'sk-part', remark: '', isActive: true }],
    apiUrl: 'https://partial.example/v1',
    enabledModels: ['other-model'],
    availableModels: ['other-model'],
    providerType: 'openai-like',
  },
];

const baseDefaultConfig: DefaultModelConfig = {
  baseModel: {
    primary: { providerId: 'openai', model: 'gpt-4o' },
    fallback: null,
  },
  liteModel: { primary: null, fallback: null },
  fastModeModel: null,
  routingConfig: null,
};

function makeAgent(providerId: string, model: string): AgentConfig {
  return {
    agentId: 'agent-1',
    modelSelection: { providerId, model },
  } as AgentConfig;
}

describe('model-binding R11 explicit pinned-model fallback-to-default notice', () => {
  it.each([
    ['missing_vendor', 'gone-model', 'provider_missing'],
    ['disabled_vendor', 'model-a', 'provider_disabled'],
    ['no_auth_vendor', 'model-b', 'provider_no_auth'],
    ['partial_vendor', 'removed-model', 'model_not_enabled'],
  ] as const)(
    'explains why agent pinned selection (%s/%s) fell back to global default without mutating binding',
    (providerId, model, expectedReason) => {
      const agent = makeAgent(providerId, model);
      expect(getModelUnavailabilityReason({ providerId, model }, defaultProviders)).toBe(expectedReason);

      const resolution = resolveActiveModelBinding('agent', agent, baseDefaultConfig, defaultProviders);
      expect(resolution.selection).toEqual({ providerId: 'openai', model: 'gpt-4o' });
      expect(resolution.fallbackNotice).toEqual({
        source: 'agent',
        pinnedSelection: { providerId, model },
        reason: expectedReason,
        fallbackSelection: { providerId: 'openai', model: 'gpt-4o' },
      });

      // User's saved binding on agentConfig must NEVER be auto-rewritten.
      expect(agent.modelSelection).toEqual({ providerId, model });
      expect(resolveActiveModelSelection('agent', agent, baseDefaultConfig, defaultProviders)).toEqual({
        providerId: 'openai',
        model: 'gpt-4o',
      });

      const trigger = resolveModelPickerTriggerDisplay('agent', agent, baseDefaultConfig, defaultProviders, {}, null);
      expect(trigger.modelName).toBe('gpt-4o');
      expect(trigger.pinnedFallbackNotice).toEqual(resolution.fallbackNotice);
    },
  );

  it('surfaces explicit fallbackNotice when fast mode pinned model is unavailable', () => {
    const fastConfig: DefaultModelConfig = {
      ...baseDefaultConfig,
      fastModeModel: {
        primary: { providerId: 'disabled_vendor', model: 'model-a' },
        fallback: null,
      },
    };
    const trigger = resolveModelPickerTriggerDisplay('fast', null, fastConfig, defaultProviders, {}, null);
    expect(trigger.modelName).toBe('gpt-4o');
    expect(trigger.pinnedFallbackNotice).toEqual({
      source: 'fast',
      pinnedSelection: { providerId: 'disabled_vendor', model: 'model-a' },
      reason: 'provider_disabled',
      fallbackSelection: { providerId: 'openai', model: 'gpt-4o' },
    });
    expect(fastConfig.fastModeModel?.primary).toEqual({ providerId: 'disabled_vendor', model: 'model-a' });
  });

  it('returns null fallbackNotice when pinned model is healthy', () => {
    const agent = makeAgent('openai', 'gpt-4o');
    const trigger = resolveModelPickerTriggerDisplay('agent', agent, baseDefaultConfig, defaultProviders, {}, null);
    expect(trigger.modelName).toBe('gpt-4o');
    expect(trigger.pinnedFallbackNotice).toBeNull();
  });
});
