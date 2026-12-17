import { describe, expect, it } from 'vitest';
import {
  dropNullFields,
  isNormalizedDirty,
  normalizeConfigValue,
  normalizePersonalSettings,
  normalizeProviders,
  normalizeRetrieval,
  STARTUP_NORMALIZE_KEYS,
} from '@/services/config/configNormalizer';
import { DEFAULT_PERSONAL_SETTINGS } from '@/services/config/types';
import type { RetrievalConfigValue } from '@/services/config/types';
import type { ProviderConfig } from '@/store/config/providerTypes';
import { getInitialDefaultModelConfig, getInitialProviders } from '@/store/config/providerTypes';
import { CURRENT_RETRIEVAL_VALUE, RETIRED_RETRIEVAL_VALUE } from './retiredRetrievalValue';

describe('configNormalizer', () => {
  it('fills personal settings defaults without dropping server values', () => {
    const normalized = normalizePersonalSettings({ enableMemory: false });
    expect(normalized.enableMemory).toBe(false);
    expect(normalized.timezone).toBe(DEFAULT_PERSONAL_SETTINGS.timezone);
  });

  it('treats a server null as unset instead of overriding a default', () => {
    const fromServer = {
      timezone: null,
      privacyCustomPatternsS2: null,
      enableMemory: false,
    } as unknown as Parameters<typeof normalizePersonalSettings>[0];
    const normalized = normalizePersonalSettings(fromServer);
    expect(normalized.timezone).toBe(DEFAULT_PERSONAL_SETTINGS.timezone);
    expect(normalized).not.toHaveProperty('privacyCustomPatternsS2');
    expect(normalized.enableMemory).toBe(false);
  });

  it('dropNullFields keeps falsy values that are not null', () => {
    expect(dropNullFields({ a: 0, b: '', c: false, d: [], e: null, f: undefined })).toEqual({
      a: 0,
      b: '',
      c: false,
      d: [],
      f: undefined,
    });
    expect(dropNullFields(undefined)).toEqual({});
  });

  it('merges built-in providers on normalize', () => {
    const normalized = normalizeProviders({
      providers: [],
      defaultModelConfig: getInitialDefaultModelConfig(),
      customModelInfo: {},
    });
    expect(normalized.providers.length).toBeGreaterThan(0);
  });

  it('strips studio preview profile from personal settings on startup normalize', () => {
    const normalized = normalizePersonalSettings({
      activeThemeProfileId: 'studio/__preview__',
      themeProfiles: [
        {
          id: 'studio/__preview__',
          name: 'Preview',
          layoutId: 'full-bleed',
          fontId: 'inter',
          builtin: false,
          palette: {
            primaryLight: '#112233',
            primaryDark: '#223344',
            primaryHoverLight: '#334455',
            primaryHoverDark: '#445566',
            primaryDarkLight: '#556677',
            primaryDarkDark: '#667788',
            dualAccent: false,
          },
          art: {
            focusX: 0.5,
            focusY: 0.5,
            wash: 0.5,
            mediaKind: 'none',
            assetRef: null,
            posterAssetRef: null,
          },
        },
      ],
    });
    expect(normalized.activeThemeProfileId).toBe('official-default');
    expect(normalized.themeProfiles).toEqual([]);
  });
});

describe('retrieval normalization', () => {
  it('drops the retired fields and keeps the embedding ones', () => {
    expect(normalizeRetrieval(RETIRED_RETRIEVAL_VALUE)).toEqual(CURRENT_RETRIEVAL_VALUE);
  });

  it('leaves a current value as it is, including a field it does not know', () => {
    const fromNewerClient = { ...CURRENT_RETRIEVAL_VALUE, futureField: 1 } as RetrievalConfigValue;

    expect(normalizeRetrieval(fromNewerClient)).toEqual(fromNewerClient);
  });

  it('reads a missing value as an empty one', () => {
    expect(normalizeRetrieval(null)).toEqual({});
    expect(normalizeRetrieval(undefined)).toEqual({});
  });

  it('runs on startup, and marks a stored value dirty only while it holds a retired field', () => {
    expect(STARTUP_NORMALIZE_KEYS).toContain('retrieval');
    expect(isNormalizedDirty('retrieval', RETIRED_RETRIEVAL_VALUE, RETIRED_RETRIEVAL_VALUE)).toBe(true);
    expect(isNormalizedDirty('retrieval', CURRENT_RETRIEVAL_VALUE, CURRENT_RETRIEVAL_VALUE)).toBe(false);
  });
});

describe('a key without a normalizer', () => {
  it('keeps its stored value as it is, and a missing value stays missing', () => {
    const stored = { mcpConfigs: [] };

    expect(normalizeConfigValue('mcpServers', stored)).toBe(stored);
    expect(normalizeConfigValue('mcpServers', null)).toBeNull();
    expect(normalizeConfigValue('mcpServers', undefined)).toBeNull();
  });

  it('is never marked dirty for a missing value', () => {
    expect(isNormalizedDirty('mcpServers', { mcpConfigs: [] }, null)).toBe(false);
  });
});

describe('built-in provider merge on normalize', () => {
  const definition = (): ProviderConfig => {
    const found = getInitialProviders().find((p) => p.id === 'xai');
    if (!found) {
      throw new Error('xai built-in provider is missing');
    }
    return found;
  };

  const normalizeSavedXai = (saved: Partial<ProviderConfig>): ProviderConfig => {
    const normalized = normalizeProviders({
      providers: [{ ...definition(), ...saved }],
      defaultModelConfig: getInitialDefaultModelConfig(),
      customModelInfo: {},
    });
    const result = normalized.providers.find((p) => p.id === 'xai');
    if (!result) {
      throw new Error('xai provider was dropped');
    }
    return result;
  };

  it('keeps every user-owned setting of a built-in provider', () => {
    const saved = {
      isEnabled: true,
      apiKeys: [{ id: 'key-1', key: 'not-a-real-key', remark: 'work', isActive: true }],
      apiUrl: 'https://gateway.example.com/v1',
      enabledModels: ['grok-4'],
      availableModels: ['grok-4', 'grok-3'],
      credentialPoolStrategy: 'least_used',
      oauthConnected: true,
      egressProxy: 'http://127.0.0.1:7890',
    } satisfies Partial<ProviderConfig>;

    expect(normalizeSavedXai(saved)).toMatchObject(saved);
  });

  it('keeps a saved "not connected" flag instead of treating it as missing', () => {
    expect(normalizeSavedXai({ oauthConnected: false }).oauthConnected).toBe(false);
  });

  it('falls back to the shipped definition for fields the saved copy lacks', () => {
    const shipped = definition();
    const result = normalizeSavedXai({
      isEnabled: undefined,
      apiUrl: undefined,
      enabledModels: undefined,
      availableModels: undefined,
    });

    expect(result).toMatchObject({
      isEnabled: shipped.isEnabled,
      apiUrl: shipped.apiUrl,
      enabledModels: shipped.enabledModels,
      availableModels: shipped.availableModels,
    });
  });

  it('pins identity fields to the shipped definition', () => {
    const shipped = definition();
    const result = normalizeSavedXai({ name: 'Renamed', routingProfile: 'openai', providerType: 'openai-like' });

    expect(result.name).toBe(shipped.name);
    expect(result.routingProfile).toBe(shipped.routingProfile);
    expect(result.isBuiltIn).toBe(true);
    expect(result.providerType).toBeUndefined();
  });

  it('does not rewrite a saved provider that carries oauthConnected, egressProxy and credentialPoolStrategy', () => {
    const normalized = normalizeProviders(null);
    const saved = {
      ...normalized,
      providers: normalized.providers.map((p) =>
        p.id === 'xai'
          ? {
              ...p,
              oauthConnected: true,
              egressProxy: 'http://127.0.0.1:7890',
              credentialPoolStrategy: 'random' as const,
            }
          : p,
      ),
    };

    expect(isNormalizedDirty('providers', saved, saved)).toBe(false);
  });
});
