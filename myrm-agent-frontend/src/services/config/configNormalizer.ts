/**
 * Canonical config normalization — single pipeline for startup migration.
 * Stores hydrate from ConfigSyncManager; normalization runs here before commit.
 */

import type { ProviderConfig } from '@/store/config/providerTypes';
import { getInitialProviders } from '@/store/config/providerTypes';
import {
  deriveRoutingProfile,
  migratePersonalSettingsMedia,
  migrateProvidersBundle,
} from '@/store/config/providerIdentityMigration';
import type {
  ConfigKey,
  ConfigValueMap,
  PersonalSettingsConfigValue,
  ProvidersConfigValue,
  RetrievalConfigValue,
} from './types';
import { DEFAULT_PERSONAL_SETTINGS } from './types';
import { valuesEqual } from './configFingerprint';
import { sanitizeActiveThemeProfileId, stripStudioPreviewProfiles } from '@/theme-engine/studio-constants';

/**
 * Who owns each field of a built-in provider: the shipped definition (identity, label) or the
 * user's saved settings. Typed over every ProviderConfig key, so adding a field forces this
 * decision at compile time; a field left out of the merge is silently reset on every startup.
 */
const BUILT_IN_FIELD_OWNER: Record<keyof ProviderConfig, 'definition' | 'user'> = {
  id: 'definition',
  routingProfile: 'definition',
  name: 'definition',
  isBuiltIn: 'definition',
  providerType: 'definition',
  isEnabled: 'user',
  apiKeys: 'user',
  apiUrl: 'user',
  enabledModels: 'user',
  availableModels: 'user',
  credentialPoolStrategy: 'user',
  oauthConnected: 'user',
  egressProxy: 'user',
  discoveryTimeoutSeconds: 'user',
};

const USER_OWNED_FIELDS = (Object.keys(BUILT_IN_FIELD_OWNER) as (keyof ProviderConfig)[]).filter(
  (field) => BUILT_IN_FIELD_OWNER[field] === 'user',
);

function mergeBuiltInProvider(definition: ProviderConfig, saved: ProviderConfig): ProviderConfig {
  const userValues = Object.fromEntries(
    USER_OWNED_FIELDS.flatMap((field) => (saved[field] == null ? [] : [[field, saved[field]]])),
  );
  return { ...definition, ...userValues };
}

function mergeProviders(providers: ProviderConfig[]): ProviderConfig[] {
  if (!providers || !Array.isArray(providers)) {
    return getInitialProviders();
  }

  const initialProviders = getInitialProviders();
  const initialProviderMap = new Map(initialProviders.map((p) => [p.id, p]));
  const activeProviders = providers.filter((p) => !p.isBuiltIn || initialProviderMap.has(p.id));

  const mergedProviders = activeProviders.map((provider) => {
    const initialProvider = initialProviderMap.get(provider.id);
    if (initialProvider?.isBuiltIn) {
      return mergeBuiltInProvider(initialProvider, provider);
    }
    return {
      ...provider,
      routingProfile: deriveRoutingProfile(provider),
    };
  });

  const providedIds = new Set(activeProviders.map((p) => p.id));
  const newBuiltInProviders = initialProviders.filter((p) => !providedIds.has(p.id));
  return [...mergedProviders, ...newBuiltInProviders];
}

export function normalizeProviders(raw: ProvidersConfigValue | null | undefined): ProvidersConfigValue {
  const migrated = migrateProvidersBundle(raw ?? { providers: [], defaultModelConfig: undefined, customModelInfo: {} });
  return {
    ...migrated,
    providers: mergeProviders(migrated.providers),
  };
}

/**
 * The server serializes every field the user never set as null, while the value types declare no null:
 * a null means "unset". Spreading it over a default (or a store seed) would replace a usable value with null.
 */
export function dropNullFields<T extends object>(raw: T | null | undefined): T {
  return Object.fromEntries(Object.entries(raw ?? {}).filter(([, value]) => value !== null)) as T;
}

export function normalizePersonalSettings(
  raw: Partial<PersonalSettingsConfigValue> | null | undefined,
): PersonalSettingsConfigValue {
  const merged: PersonalSettingsConfigValue = {
    ...DEFAULT_PERSONAL_SETTINGS,
    ...dropNullFields(raw),
  };
  const migrated = migratePersonalSettingsMedia(merged);
  const themeProfiles = stripStudioPreviewProfiles(migrated.themeProfiles ?? []);
  const activeThemeProfileId = sanitizeActiveThemeProfileId(migrated.activeThemeProfileId);
  if (
    themeProfiles.length !== (migrated.themeProfiles ?? []).length ||
    activeThemeProfileId !== migrated.activeThemeProfileId
  ) {
    return {
      ...migrated,
      themeProfiles,
      activeThemeProfileId,
    };
  }
  return migrated;
}

/**
 * Fields earlier clients stored in the `retrieval` value and no client reads any more. Normalization removes them from
 * every stored copy: a credential the settings no longer show must not stay on this device or on the server.
 */
const RETIRED_RETRIEVAL_FIELDS: readonly string[] = [
  'rerankerConfig',
  'rerankerApplied',
  'rerankerAppliedAt',
  'enableAdvancedRetrieval',
];

export function normalizeRetrieval(raw: RetrievalConfigValue | null | undefined): RetrievalConfigValue {
  return Object.fromEntries(
    Object.entries(raw ?? {}).filter(([field]) => !RETIRED_RETRIEVAL_FIELDS.includes(field)),
  ) as RetrievalConfigValue;
}

const NORMALIZERS: Partial<{
  [K in ConfigKey]: (raw: ConfigValueMap[K] | null | undefined) => ConfigValueMap[K];
}> = {
  providers: normalizeProviders as (raw: ProvidersConfigValue | null | undefined) => ProvidersConfigValue,
  personalSettings: normalizePersonalSettings as (
    raw: PersonalSettingsConfigValue | null | undefined,
  ) => PersonalSettingsConfigValue,
  retrieval: normalizeRetrieval,
};

export function normalizeConfigValue<K extends ConfigKey>(
  key: K,
  raw: ConfigValueMap[K] | null | undefined,
): ConfigValueMap[K] | null {
  const normalizer = NORMALIZERS[key];
  if (!normalizer) {
    return raw ?? null;
  }
  return normalizer(raw) as ConfigValueMap[K];
}

export function isNormalizedDirty<K extends ConfigKey>(
  key: K,
  baseValue: ConfigValueMap[K] | null | undefined,
  rawValue: ConfigValueMap[K] | null | undefined,
): boolean {
  const normalized = normalizeConfigValue(key, rawValue);
  if (normalized === null) {
    return false;
  }
  return !valuesEqual(baseValue, normalized);
}

export const STARTUP_NORMALIZE_KEYS: readonly ConfigKey[] = ['providers', 'personalSettings', 'retrieval'] as const;
