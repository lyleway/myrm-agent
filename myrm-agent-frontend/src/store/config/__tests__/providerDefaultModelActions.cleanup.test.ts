import { describe, expect, it } from 'vitest';

import {
  DEFAULT_MODEL_SLOT_SPECS,
  listDefaultConfigBindings,
} from '../defaultModelSlots';
import {
  clearModelFromDefaultConfig,
  clearProviderFromDefaultConfig,
} from '../providerDefaultModelActions';
import type { DefaultModelConfig } from '../providerTypes';

function buildFullyPopulatedConfig(targetProvider: string, otherProvider: string): DefaultModelConfig {
  return {
    baseModel: {
      primary: { providerId: targetProvider, model: 'm-base' },
      fallback: { providerId: targetProvider, model: 'm-base-fb' },
      fallbacks: [
        { providerId: targetProvider, model: 'm-base-chain-1' },
        { providerId: otherProvider, model: 'keep-base-chain-2' },
      ],
    },
    liteModel: {
      primary: { providerId: otherProvider, model: 'keep-lite' },
      fallback: { providerId: targetProvider, model: 'm-lite-fb' },
      fallbacks: [{ providerId: targetProvider, model: 'm-lite-chain' }],
    },
    fastModeModel: {
      primary: { providerId: targetProvider, model: 'm-fast' },
      fallback: { providerId: targetProvider, model: 'm-fast-fb' },
      fallbacks: [{ providerId: targetProvider, model: 'm-fast-chain' }],
    },
    visionFallbackModel: {
      primary: { providerId: targetProvider, model: 'm-vision' },
      fallback: { providerId: otherProvider, model: 'keep-vision-fb' },
      fallbacks: [{ providerId: targetProvider, model: 'm-vision-chain' }],
    },
    videoFallbackModel: {
      primary: { providerId: targetProvider, model: 'm-video' },
      fallback: { providerId: targetProvider, model: 'm-video-fb' },
      fallbacks: [{ providerId: targetProvider, model: 'm-video-chain' }],
    },
    codeModel: {
      primary: { providerId: targetProvider, model: 'm-code' },
      fallback: null,
      fallbacks: [{ providerId: targetProvider, model: 'm-code-chain' }],
    },
    longDocModel: {
      primary: null,
      fallback: { providerId: targetProvider, model: 'm-longdoc-fb' },
      fallbacks: [{ providerId: targetProvider, model: 'm-longdoc-chain' }],
    },
    backgroundEvolutionModel: {
      primary: { providerId: targetProvider, model: 'm-bg' },
      fallback: { providerId: targetProvider, model: 'm-bg-fb' },
      fallbacks: [{ providerId: targetProvider, model: 'm-bg-chain' }],
    },
    routingConfig: {
      enabled: true,
      lightModel: {
        primary: { providerId: targetProvider, model: 'm-rlight' },
        fallback: { providerId: targetProvider, model: 'm-rlight-fb' },
        fallbacks: [{ providerId: targetProvider, model: 'm-rlight-chain' }],
      },
      reasoningModel: {
        primary: { providerId: targetProvider, model: 'm-rreason' },
        fallback: { providerId: otherProvider, model: 'keep-rreason-fb' },
        fallbacks: [{ providerId: targetProvider, model: 'm-rreason-chain' }],
      },
    },
  };
}

describe('providerDefaultModelActions R10 single-slot SSOT zero-residual cleanup', () => {
  it('covers all 10 DefaultModelConfig slots in DEFAULT_MODEL_SLOT_SPECS', () => {
    expect(DEFAULT_MODEL_SLOT_SPECS).toHaveLength(10);
  });

  it('clearProviderFromDefaultConfig leaves zero residual across all 10 slots and fallbacks[] without auto-rebinding', () => {
    const initial = buildFullyPopulatedConfig('acme_gw', 'openai');
    expect(listDefaultConfigBindings(initial, 'acme_gw').length).toBeGreaterThanOrEqual(20);

    const cleaned = clearProviderFromDefaultConfig(initial, 'acme_gw');

    expect(listDefaultConfigBindings(cleaned, 'acme_gw')).toEqual([]);
    // Cleared primary slots stay null (unconfigured) — never silently swapped to another provider.
    expect(cleaned.baseModel.primary).toBeNull();
    expect(cleaned.fastModeModel?.primary).toBeNull();
    expect(cleaned.visionFallbackModel?.primary).toBeNull();
    expect(cleaned.videoFallbackModel?.primary).toBeNull();
    expect(cleaned.backgroundEvolutionModel?.primary).toBeNull();
    expect(cleaned.routingConfig?.lightModel.primary).toBeNull();
    expect(cleaned.routingConfig?.reasoningModel.primary).toBeNull();

    // Unrelated provider references survive untouched.
    expect(cleaned.baseModel.fallbacks).toEqual([{ providerId: 'openai', model: 'keep-base-chain-2' }]);
    expect(cleaned.liteModel.primary).toEqual({ providerId: 'openai', model: 'keep-lite' });
    expect(cleaned.visionFallbackModel?.fallback).toEqual({ providerId: 'openai', model: 'keep-vision-fb' });
    expect(cleaned.routingConfig?.reasoningModel.fallback).toEqual({ providerId: 'openai', model: 'keep-rreason-fb' });
  });

  it('clearModelFromDefaultConfig clears exact (providerId, model) across fastMode, video, backgroundEvolution, and fallbacks[]', () => {
    const initial = buildFullyPopulatedConfig('acme_gw', 'openai');
    const targetModel = 'm-fast';
    const withShared: DefaultModelConfig = {
      ...initial,
      videoFallbackModel: {
        primary: { providerId: 'acme_gw', model: targetModel },
        fallback: { providerId: 'acme_gw', model: 'm-keep-other' },
        fallbacks: [
          { providerId: 'acme_gw', model: targetModel },
          { providerId: 'acme_gw', model: 'm-keep-chain' },
        ],
      },
      backgroundEvolutionModel: {
        primary: { providerId: 'acme_gw', model: targetModel },
        fallback: null,
      },
    };

    const cleaned = clearModelFromDefaultConfig(withShared, 'acme_gw', targetModel);

    expect(cleaned.fastModeModel?.primary).toBeNull();
    expect(cleaned.videoFallbackModel?.primary).toBeNull();
    expect(cleaned.videoFallbackModel?.fallback).toEqual({ providerId: 'acme_gw', model: 'm-keep-other' });
    expect(cleaned.videoFallbackModel?.fallbacks).toEqual([{ providerId: 'acme_gw', model: 'm-keep-chain' }]);
    expect(cleaned.backgroundEvolutionModel?.primary).toBeNull();
    // Other models under the same provider remain untouched.
    expect(cleaned.baseModel.primary).toEqual({ providerId: 'acme_gw', model: 'm-base' });
  });
});
