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
  recordDiscoveryFailure,
  recordDiscoverySuccess,
  type ProviderDiscoveryStatus,
} from './config/providerDiscoveryState';
import {
  normalizeEndpointUrl,
  pruneDiscoveredForProvider,
} from './config/modelInfoLayering';
import {
  buildDefaultModelConfigActions,
  clearProviderFromDefaultConfig,
  type DefaultModelSlotActions,
} from './config/providerDefaultModelActions';
import {
  buildProviderModelInfoActions,
  type ProviderModelInfoActions,
} from './config/providerModelInfoActions';
import { normalizeProviders } from '@/services/config/configNormalizer';
import { getConfigSyncManager, type ProvidersConfigValue } from '@/services/config';
import { reconcileProviderOAuthFlags } from '@/services/provider-oauth-reconcile';
import { ensureLocalBackendReady } from '@/lib/backend-health';
import { isLocalMode } from '@/lib/deploy-mode';
import { ensurePlatformReadiness } from '@/lib/platform-readiness';

let isStoreInitialized = false;
let providersSubscribeRegistered = false;

interface ProviderState extends DefaultModelSlotActions, ProviderModelInfoActions {
  providers: ProviderConfig[];
  defaultModelConfig: DefaultModelConfig;
  /** 用户显式覆盖的模型信息（key 格式：providerId/model）。 */
  customModelInfo: Record<string, CustomModelInfo>;
  /** 端点探测观测记录（key 格式：providerId::normalizedApiUrl::model，不含密钥）。 */
  discoveredModelInfo: Record<string, DiscoveredModelInfo>;
  /** 运行期各 Provider 发现新鲜度状态（瞬时失败保旧标 stale，不落盘）。 */
  discoveryStatus: Record<string, ProviderDiscoveryStatus>;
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
  recordProviderDiscoverySuccess: (providerId: string, models: readonly string[]) => void;
  recordProviderDiscoveryFailure: (providerId: string, error: string) => void;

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
  discoveryStatus: {},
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
      void reconcileProviderOAuthFlags(
        get().providers,
        get().updateProvider,
        get().recordProviderDiscoveryFailure,
      );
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

  recordProviderDiscoverySuccess: (providerId, models) => {
    set((state) => ({
      discoveryStatus: {
        ...state.discoveryStatus,
        [providerId]: recordDiscoverySuccess(models),
      },
    }));
  },

  recordProviderDiscoveryFailure: (providerId, error) => {
    set((state) => {
      const provider = state.providers.find((p) => p.id === providerId);
      const fallbackModels = provider?.availableModels?.length
        ? provider.availableModels
        : (provider?.enabledModels ?? []);
      return {
        discoveryStatus: {
          ...state.discoveryStatus,
          [providerId]: recordDiscoveryFailure(state.discoveryStatus[providerId], fallbackModels, error),
        },
      };
    });
  },

  ...buildDefaultModelConfigActions(
    () => get().defaultModelConfig,
    (config) => {
      const { providers, customModelInfo, discoveredModelInfo } = get();
      syncToManager(providers, config, customModelInfo, discoveredModelInfo);
      set({ defaultModelConfig: config });
    },
  ),

  ...buildProviderModelInfoActions(
    () => {
      const { providers, defaultModelConfig, customModelInfo, discoveredModelInfo } = get();
      return { providers, defaultModelConfig, customModelInfo, discoveredModelInfo };
    },
    (next) => {
      const current = get();
      const providers = next.providers ?? current.providers;
      const defaultModelConfig = next.defaultModelConfig ?? current.defaultModelConfig;
      const customModelInfo = next.customModelInfo ?? current.customModelInfo;
      const discoveredModelInfo = next.discoveredModelInfo ?? current.discoveredModelInfo;
      syncToManager(providers, defaultModelConfig, customModelInfo, discoveredModelInfo);
      set(next);
    },
  ),

  getEnabledModels: () => selectEnabledModels(get().providers),
}));

export default useProviderStore;
