/**
 * Provider Store - 管理模型服务商配置
 *
 * 存储策略（统一使用 ConfigSyncManager）：
 * - Tauri 模式（Desktop/WebUI）：同步到本地 SQLite（明文存储）
 * - Sandbox 模式：同步到云端 PostgreSQL（服务端加密）
 * - 访客模式：仅保存到 localStorage，不同步
 *
 * 元数据分层：
 * - `customModelInfo`：仅保存用户显式修改的字段（key = `providerId/model`）
 * - `discoveredModelInfo`：独立保存端点实报观测（key = `providerId::normalizedApiUrl::model`，不含密钥）
 */

import { create } from 'zustand';
import {
  ProviderConfig,
  DefaultModelConfig,
  ApiKeyConfig,
  CustomModelInfo,
  DiscoveredModelInfo,
  CustomProviderType,
  CUSTOM_PROVIDER_TYPE_INFO,
  getInitialProviders,
  getInitialDefaultModelConfig,
  hasUsableProviderAuth,
} from './config/providerTypes';
import {
  findDiscoveredModelInfo,
  isStrongUserOverride,
  makeDiscoveredModelKey,
  normalizeEndpointUrl,
  pruneDiscoveredForProvider,
  resolveEffectiveModelInfo,
  sanitizeUserOverrideRecord,
} from './config/modelInfoLayering';
import {
  buildDefaultModelConfigActions,
  clearModelFromDefaultConfig,
  clearProviderFromDefaultConfig,
  type DefaultModelSlotActions,
} from './config/providerDefaultModelActions';
import { normalizeProviders } from '@/services/config/configNormalizer';
import { getConfigSyncManager, type ProvidersConfigValue } from '@/services/config';
import { reconcileProviderOAuthFlags } from '@/services/provider-oauth-reconcile';
import { ensureLocalBackendReady } from '@/lib/backend-health';
import { isLocalMode } from '@/lib/deploy-mode';
import { ensurePlatformReadiness } from '@/lib/platform-readiness';

let isStoreInitialized = false;
let providersSubscribeRegistered = false;

interface ProviderState extends DefaultModelSlotActions {
  providers: ProviderConfig[];
  defaultModelConfig: DefaultModelConfig;
  /** 用户显式覆盖的模型信息（key 格式：providerId/model）。 */
  customModelInfo: Record<string, CustomModelInfo>;
  /** 端点探测观测记录（key 格式：providerId::normalizedApiUrl::model，不含密钥）。 */
  discoveredModelInfo: Record<string, DiscoveredModelInfo>;
  isInitialized: boolean;
  initError: string | null;

  initProviders: () => Promise<void>;
  retryInit: () => Promise<void>;

  setProviders: (providers: ProviderConfig[]) => void;
  addProvider: (name: string, providerType: CustomProviderType) => void;
  removeProvider: (id: string) => void;
  updateProvider: (id: string, updates: Partial<ProviderConfig>) => void;
  setProviderEnabled: (id: string, enabled: boolean) => void;

  addApiKey: (providerId: string, key: string, remark: string) => void;
  removeApiKey: (providerId: string, keyId: string) => void;
  setActiveApiKey: (providerId: string, keyId: string) => void;
  updateApiKeyRemark: (providerId: string, keyId: string, remark: string) => void;

  setEnabledModels: (providerId: string, models: string[]) => void;
  setAvailableModels: (providerId: string, models: string[]) => void;

  /** 读取合并后的有效模型信息（用户覆盖 > 端点观测 > 非空历史 api；忽略旧全假空壳）。 */
  getModelInfo: (providerId: string, model: string) => CustomModelInfo | undefined;
  /** 仅读取用户显式覆盖记录（不含端点观测与旧空壳）。 */
  getUserModelOverride: (providerId: string, model: string) => CustomModelInfo | undefined;
  /** 读取当前端点下该模型的探测观测记录。 */
  getDiscoveredModelInfo: (providerId: string, model: string, apiUrl?: string) => DiscoveredModelInfo | undefined;
  /** 保存用户显式覆盖（全空时自动删除覆盖，恢复下层观测/目录值）。 */
  setModelInfo: (providerId: string, model: string, info: CustomModelInfo | null) => void;
  setCustomModelInfo: (info: Record<string, CustomModelInfo>) => void;
  /** 按 `(providerId, normalizedBaseUrl, model)` 批量合并端点观测记录。 */
  mergeDiscoveredModelInfo: (entries: Record<string, DiscoveredModelInfo>) => void;
  setDiscoveredModelInfo: (info: Record<string, DiscoveredModelInfo>) => void;
  removeModelInfo: (providerId: string, model: string) => void;

  getEnabledModels: () => Array<{ providerId: string; providerName: string; model: string }>;
}

let providersHydrated = false;

export function selectEnabledModels(
  providers: ProviderConfig[],
): Array<{ providerId: string; providerName: string; model: string }> {
  const result: Array<{ providerId: string; providerName: string; model: string }> = [];
  for (const provider of providers) {
    if (!provider.isEnabled || !hasUsableProviderAuth(provider)) {
      continue;
    }
    for (const model of provider.enabledModels || []) {
      result.push({ providerId: provider.id, providerName: provider.name, model });
    }
  }
  return result;
}

function syncToManager(
  providers: ProviderConfig[],
  defaultModelConfig: DefaultModelConfig,
  customModelInfo: Record<string, CustomModelInfo>,
  discoveredModelInfo: Record<string, DiscoveredModelInfo>,
): void {
  const value = normalizeProviders({ providers, defaultModelConfig, customModelInfo, discoveredModelInfo });
  if (!providersHydrated) {
    console.warn('[ProviderStore] Provider config is not loaded yet; skipping server sync.');
    return;
  }
  getConfigSyncManager().set('providers', value);
}

function hydrateFromProvidersValue(
  configValue: ProvidersConfigValue,
): Pick<ProviderState, 'providers' | 'defaultModelConfig' | 'customModelInfo' | 'discoveredModelInfo'> {
  const normalized = normalizeProviders(configValue);
  return {
    providers: normalized.providers,
    defaultModelConfig: normalized.defaultModelConfig,
    customModelInfo: normalized.customModelInfo || {},
    discoveredModelInfo: normalized.discoveredModelInfo || {},
  };
}

const useProviderStore = create<ProviderState>((set, get) => ({
  providers: [],
  defaultModelConfig: getInitialDefaultModelConfig(),
  customModelInfo: {},
  discoveredModelInfo: {},
  isInitialized: false,
  initError: null,

  initProviders: async () => {
    if (isStoreInitialized) {
      return;
    }

    try {
      if (typeof window !== 'undefined' && isLocalMode()) {
        await ensureLocalBackendReady();
      }

      const manager = getConfigSyncManager();
      await manager.initialize();

      const configValue = manager.get('providers');
      if (configValue) {
        set({
          ...hydrateFromProvidersValue(configValue as ProvidersConfigValue),
          isInitialized: true,
          initError: null,
        });
        providersHydrated = true;
      } else if (manager.status === 'offline') {
        set({
          providers: getInitialProviders(),
          defaultModelConfig: getInitialDefaultModelConfig(),
          customModelInfo: {},
          discoveredModelInfo: {},
          isInitialized: false,
          initError: 'Backend offline during config load',
        });
        if (!providersSubscribeRegistered) {
          manager.subscribe('providers', (_key, value) => {
            set({
              ...hydrateFromProvidersValue(value as ProvidersConfigValue),
              isInitialized: true,
              initError: null,
            });
            isStoreInitialized = true;
            providersHydrated = true;
          });
          providersSubscribeRegistered = true;
        }
        void ensurePlatformReadiness().then((snapshot) => {
          if (snapshot.database) {
            void get().initProviders();
          }
        });
        return;
      } else {
        set({
          providers: getInitialProviders(),
          defaultModelConfig: getInitialDefaultModelConfig(),
          customModelInfo: {},
          discoveredModelInfo: {},
          isInitialized: true,
          initError: null,
        });
        providersHydrated = true;
      }

      if (!providersSubscribeRegistered) {
        manager.subscribe('providers', (_key, value) => {
          set(hydrateFromProvidersValue(value as ProvidersConfigValue));
        });
        providersSubscribeRegistered = true;
      }

      isStoreInitialized = true;
      console.log('[ProviderStore] Initialized from ConfigSyncManager');
      void reconcileProviderOAuthFlags(get().providers, get().updateProvider);
    } catch (error) {
      console.error('[ProviderStore] Initialization failed:', error);
      const message = error instanceof Error ? error.message : 'Unknown error';
      set({ isInitialized: true, initError: message });
    }
  },

  retryInit: async () => {
    isStoreInitialized = false;
    providersHydrated = false;
    set({ isInitialized: false, initError: null });
    await get().initProviders();
  },

  setProviders: (providers) => {
    const { defaultModelConfig, customModelInfo, discoveredModelInfo } = get();
    const normalized = normalizeProviders({ providers, defaultModelConfig, customModelInfo, discoveredModelInfo });
    syncToManager(
      normalized.providers,
      normalized.defaultModelConfig,
      normalized.customModelInfo,
      normalized.discoveredModelInfo || {},
    );
    set({
      providers: normalized.providers,
      defaultModelConfig: normalized.defaultModelConfig,
      customModelInfo: normalized.customModelInfo,
      discoveredModelInfo: normalized.discoveredModelInfo || {},
    });
  },

  addProvider: (name, providerType) => {
    const id = name.toLowerCase().replace(/\s+/g, '_');
    const newProvider: ProviderConfig = {
      id,
      name,
      isBuiltIn: false,
      isEnabled: false,
      apiKeys: [],
      apiUrl: '',
      enabledModels: [],
      availableModels: [],
      providerType,
      routingProfile: CUSTOM_PROVIDER_TYPE_INFO[providerType].routePrefix,
    };
    const providers = [...get().providers, newProvider];
    const { defaultModelConfig, customModelInfo, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers });
  },

  removeProvider: (id) => {
    const providers = get().providers.filter((p) => p.id !== id);
    const customModelInfo = { ...get().customModelInfo };
    for (const key of Object.keys(customModelInfo)) {
      if (key.startsWith(`${id}/`)) {
        delete customModelInfo[key];
      }
    }
    const discoveredModelInfo = pruneDiscoveredForProvider(get().discoveredModelInfo, id);
    const defaultModelConfig = clearProviderFromDefaultConfig(get().defaultModelConfig, id);
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers, defaultModelConfig, customModelInfo, discoveredModelInfo });
  },

  updateProvider: (id, updates) => {
    const prevProvider = get().providers.find((p) => p.id === id);
    const providers = get().providers.map((p) => (p.id === id ? { ...p, ...updates } : p));
    const { defaultModelConfig, customModelInfo } = get();
    let discoveredModelInfo = get().discoveredModelInfo;

    // Switching apiUrl invalidates endpoint observations from the previous base URL while preserving user overrides.
    if (
      updates.apiUrl !== undefined &&
      prevProvider &&
      normalizeEndpointUrl(prevProvider.apiUrl) !== normalizeEndpointUrl(updates.apiUrl)
    ) {
      discoveredModelInfo = pruneDiscoveredForProvider(discoveredModelInfo, id, updates.apiUrl);
    }

    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers, discoveredModelInfo });
  },

  setProviderEnabled: (id, enabled) => {
    const providers = get().providers.map((p) => (p.id === id ? { ...p, isEnabled: enabled } : p));
    const defaultModelConfig = enabled
      ? get().defaultModelConfig
      : clearProviderFromDefaultConfig(get().defaultModelConfig, id);
    const { customModelInfo, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers, defaultModelConfig });
  },

  addApiKey: (providerId, key, remark) => {
    const providers = get().providers.map((p) => {
      if (p.id !== providerId) {
        return p;
      }
      const newKey: ApiKeyConfig = {
        id: `key_${Date.now()}`,
        key,
        remark: remark || '默认密钥',
        isActive: p.apiKeys.length === 0,
      };
      return { ...p, isEnabled: true, apiKeys: [...p.apiKeys, newKey] };
    });
    const { defaultModelConfig, customModelInfo, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers });
  },

  removeApiKey: (providerId, keyId) => {
    const providers = get().providers.map((p) => {
      if (p.id !== providerId) {
        return p;
      }
      const apiKeys = p.apiKeys.filter((k) => k.id !== keyId);
      if (apiKeys.length > 0 && !apiKeys.some((k) => k.isActive)) {
        apiKeys[0].isActive = true;
      }
      return { ...p, apiKeys };
    });
    const { defaultModelConfig, customModelInfo, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers });
  },

  setActiveApiKey: (providerId, keyId) => {
    const providers = get().providers.map((p) =>
      p.id === providerId ? { ...p, apiKeys: p.apiKeys.map((k) => ({ ...k, isActive: k.id === keyId })) } : p,
    );
    const { defaultModelConfig, customModelInfo, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers });
  },

  updateApiKeyRemark: (providerId, keyId, remark) => {
    const providers = get().providers.map((p) =>
      p.id === providerId ? { ...p, apiKeys: p.apiKeys.map((k) => (k.id === keyId ? { ...k, remark } : k)) } : p,
    );
    const { defaultModelConfig, customModelInfo, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers });
  },

  setEnabledModels: (providerId, models) => {
    const providers = get().providers.map((p) => (p.id === providerId ? { ...p, enabledModels: models } : p));
    const { defaultModelConfig, customModelInfo, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers });
  },

  setAvailableModels: (providerId, models) => {
    const providers = get().providers.map((p) => (p.id === providerId ? { ...p, availableModels: models } : p));
    const { defaultModelConfig, customModelInfo, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ providers });
  },

  ...buildDefaultModelConfigActions(
    () => get().defaultModelConfig,
    (config) => {
      const { providers, customModelInfo, discoveredModelInfo } = get();
      syncToManager(providers, config, customModelInfo, discoveredModelInfo);
      set({ defaultModelConfig: config });
    },
  ),

  getModelInfo: (providerId, model) => {
    const { providers, customModelInfo, discoveredModelInfo } = get();
    const provider = providers.find((p) => p.id === providerId);
    return resolveEffectiveModelInfo({
      providerId,
      model,
      apiUrl: provider?.apiUrl,
      customModelInfo,
      discoveredModelInfo,
    });
  },

  getUserModelOverride: (providerId, model) => {
    const raw = get().customModelInfo[`${providerId}/${model}`];
    return isStrongUserOverride(raw) ? raw : undefined;
  },

  getDiscoveredModelInfo: (providerId, model, apiUrl) => {
    const { providers, discoveredModelInfo } = get();
    const effectiveUrl = apiUrl ?? providers.find((p) => p.id === providerId)?.apiUrl;
    return findDiscoveredModelInfo(discoveredModelInfo, providerId, effectiveUrl, model);
  },

  setModelInfo: (providerId, model, info) => {
    const key = `${providerId}/${model}`;
    const customModelInfo = { ...get().customModelInfo };
    if (info === null) {
      delete customModelInfo[key];
    } else if (info.source === 'user') {
      const cleaned = sanitizeUserOverrideRecord(info);
      if (cleaned) {
        customModelInfo[key] = cleaned;
      } else {
        delete customModelInfo[key];
      }
    } else {
      customModelInfo[key] = info;
    }
    const { providers, defaultModelConfig, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ customModelInfo });
  },

  setCustomModelInfo: (info) => {
    const { providers, defaultModelConfig, discoveredModelInfo } = get();
    syncToManager(providers, defaultModelConfig, info, discoveredModelInfo);
    set({ customModelInfo: info });
  },

  mergeDiscoveredModelInfo: (entries) => {
    const discoveredModelInfo = { ...get().discoveredModelInfo };
    for (const entry of Object.values(entries)) {
      const normalizedUrl = normalizeEndpointUrl(entry.apiUrl);
      if (!entry.providerId || !entry.model || !normalizedUrl) {
        continue;
      }
      const key = makeDiscoveredModelKey(entry.providerId, normalizedUrl, entry.model);
      discoveredModelInfo[key] = { ...entry, apiUrl: normalizedUrl };
    }
    const { providers, defaultModelConfig, customModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ discoveredModelInfo });
  },

  setDiscoveredModelInfo: (info) => {
    const { providers, defaultModelConfig, customModelInfo } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, info);
    set({ discoveredModelInfo: info });
  },

  removeModelInfo: (providerId, model) => {
    const key = `${providerId}/${model}`;
    const customModelInfo = { ...get().customModelInfo };
    delete customModelInfo[key];
    const discoveredModelInfo = { ...get().discoveredModelInfo };
    for (const [obsKey, obs] of Object.entries(discoveredModelInfo)) {
      if (obs.providerId === providerId && obs.model === model) {
        delete discoveredModelInfo[obsKey];
      }
    }
    const defaultModelConfig = clearModelFromDefaultConfig(get().defaultModelConfig, providerId, model);
    const { providers } = get();
    syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
    set({ customModelInfo, discoveredModelInfo, defaultModelConfig });
  },

  getEnabledModels: () => selectEnabledModels(get().providers),
}));

export default useProviderStore;
