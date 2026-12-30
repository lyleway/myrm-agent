import { describe, expect, it } from 'vitest';
import type { CustomModelInfo, DefaultModelConfig } from '../providerTypes';
import {
  getSelectionVisionState,
  hasConfiguredVisionCapability,
  shouldOfferVisionFallbackRecommendation,
} from '../visionCapability';

function makeConfig(overrides: Partial<DefaultModelConfig> = {}): DefaultModelConfig {
  return {
    baseModel: { primary: { providerId: 'custom_gw', model: 'new-vlm' }, fallback: null },
    liteModel: { primary: null, fallback: null },
    fastModeModel: null,
    routingConfig: null,
    ...overrides,
  };
}

describe('visionCapability — R9 tri-state (supported / unsupported / unknown)', () => {
  it('treats unknown supports_vision (undefined or missing record) as optimistic pass-through, not blocked', () => {
    const config = makeConfig();
    const lookupMissing = () => undefined;
    const lookupUndefinedFlag = (): CustomModelInfo => ({ source: 'user', lastUpdated: '' });

    expect(getSelectionVisionState(config.baseModel.primary, lookupMissing)).toBe('unknown');
    expect(getSelectionVisionState(config.baseModel.primary, lookupUndefinedFlag)).toBe('unknown');
    expect(hasConfiguredVisionCapability(config, lookupMissing)).toBe(true);
    expect(hasConfiguredVisionCapability(config, lookupUndefinedFlag)).toBe(true);
    // Settings page can still offer a helpful fallback recommendation for unknown models.
    expect(shouldOfferVisionFallbackRecommendation(config, lookupMissing)).toBe(true);
  });

  it('blocks image capability only when supports_vision is explicitly false and no vision fallback is configured', () => {
    const config = makeConfig();
    const lookupExplicitFalse = (): CustomModelInfo => ({
      source: 'user',
      lastUpdated: '',
      supports_vision: false,
    });

    expect(getSelectionVisionState(config.baseModel.primary, lookupExplicitFalse)).toBe('unsupported');
    expect(hasConfiguredVisionCapability(config, lookupExplicitFalse)).toBe(false);
    expect(shouldOfferVisionFallbackRecommendation(config, lookupExplicitFalse)).toBe(true);
  });

  it('allows images when base is explicitly false but a vision fallback model supports vision', () => {
    const config = makeConfig({
      visionFallbackModel: {
        primary: { providerId: 'openai', model: 'gpt-4o-mini' },
        fallback: null,
      },
    });
    const lookup = (providerId: string): CustomModelInfo => ({
      source: 'user',
      lastUpdated: '',
      supports_vision: providerId === 'openai',
    });

    expect(hasConfiguredVisionCapability(config, lookup)).toBe(true);
    expect(shouldOfferVisionFallbackRecommendation(config, lookup)).toBe(false);
  });

  it('returns supported and hides fallback recommendation when base model explicitly supports vision', () => {
    const config = makeConfig();
    const lookupTrue = (): CustomModelInfo => ({
      source: 'user',
      lastUpdated: '',
      supports_vision: true,
    });

    expect(getSelectionVisionState(config.baseModel.primary, lookupTrue)).toBe('supported');
    expect(hasConfiguredVisionCapability(config, lookupTrue)).toBe(true);
    expect(shouldOfferVisionFallbackRecommendation(config, lookupTrue)).toBe(false);
  });
});
