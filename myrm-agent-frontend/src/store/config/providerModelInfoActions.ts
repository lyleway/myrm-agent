/**
 * [INPUT]
 * ./providerTypes::CustomModelInfo, DefaultModelConfig, DiscoveredModelInfo, ProviderConfig (types only)
 * ./modelInfoLayering::findDiscoveredModelInfo, isStrongUserOverride, makeDiscoveredModelKey,
 *   normalizeEndpointUrl, resolveEffectiveModelInfo, sanitizeUserOverrideRecord
 * ./providerDefaultModelActions::clearModelFromDefaultConfig
 *
 * [OUTPUT]
 * ProviderModelInfoActions, buildProviderModelInfoActions
 *
 * [POS]
 * Model metadata layering actions (customModelInfo & discoveredModelInfo) extracted from useProviderStore
 * so the root store stays focused on provider lifecycle and persistence orchestration.
 */

import {
  findDiscoveredModelInfo,
  isStrongUserOverride,
  makeDiscoveredModelKey,
  normalizeEndpointUrl,
  resolveEffectiveModelInfo,
  sanitizeUserOverrideRecord,
} from './modelInfoLayering';
import { clearModelFromDefaultConfig } from './providerDefaultModelActions';
import type {
  CustomModelInfo,
  DefaultModelConfig,
  DiscoveredModelInfo,
  ProviderConfig,
} from './providerTypes';

export interface ProviderModelInfoSlice {
  providers: ProviderConfig[];
  defaultModelConfig: DefaultModelConfig;
  customModelInfo: Record<string, CustomModelInfo>;
  discoveredModelInfo: Record<string, DiscoveredModelInfo>;
}

export interface ProviderModelInfoActions {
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
}

export function buildProviderModelInfoActions(
  getSlice: () => ProviderModelInfoSlice,
  commit: (next: Partial<ProviderModelInfoSlice>) => void,
): ProviderModelInfoActions {
  return {
    getModelInfo: (providerId, model) => {
      const { providers, customModelInfo, discoveredModelInfo } = getSlice();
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
      const raw = getSlice().customModelInfo[`${providerId}/${model}`];
      return isStrongUserOverride(raw) ? raw : undefined;
    },

    getDiscoveredModelInfo: (providerId, model, apiUrl) => {
      const { providers, discoveredModelInfo } = getSlice();
      const effectiveUrl = apiUrl ?? providers.find((p) => p.id === providerId)?.apiUrl;
      return findDiscoveredModelInfo(discoveredModelInfo, providerId, effectiveUrl, model);
    },

    setModelInfo: (providerId, model, info) => {
      const key = `${providerId}/${model}`;
      const customModelInfo = { ...getSlice().customModelInfo };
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
      commit({ customModelInfo });
    },

    setCustomModelInfo: (info) => {
      commit({ customModelInfo: info });
    },

    mergeDiscoveredModelInfo: (entries) => {
      const discoveredModelInfo = { ...getSlice().discoveredModelInfo };
      for (const entry of Object.values(entries)) {
        const normalizedUrl = normalizeEndpointUrl(entry.apiUrl);
        if (!entry.providerId || !entry.model || !normalizedUrl) {
          continue;
        }
        const key = makeDiscoveredModelKey(entry.providerId, normalizedUrl, entry.model);
        discoveredModelInfo[key] = { ...entry, apiUrl: normalizedUrl };
      }
      commit({ discoveredModelInfo });
    },

    setDiscoveredModelInfo: (info) => {
      commit({ discoveredModelInfo: info });
    },

    removeModelInfo: (providerId, model) => {
      const slice = getSlice();
      const key = `${providerId}/${model}`;
      const customModelInfo = { ...slice.customModelInfo };
      delete customModelInfo[key];
      const discoveredModelInfo = { ...slice.discoveredModelInfo };
      for (const [obsKey, obs] of Object.entries(discoveredModelInfo)) {
        if (obs.providerId === providerId && obs.model === model) {
          delete discoveredModelInfo[obsKey];
        }
      }
      const defaultModelConfig = clearModelFromDefaultConfig(slice.defaultModelConfig, providerId, model);
      commit({ customModelInfo, discoveredModelInfo, defaultModelConfig });
    },
  };
}
