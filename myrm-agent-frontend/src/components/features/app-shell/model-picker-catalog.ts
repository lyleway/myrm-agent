/**
 * [INPUT] @/store/config/providerTypes (POS: Provider 与自定义模型配置类型), @/store/config/trustedSplitStackEndpoint::isLocalOrTrustedSplitStackApiUrl (POS: 本地 / 受信任私网端点判定), @/services/llm-config (POS: 模型能力与压缩预检 DTO)
 * [OUTPUT] makeModelKey / perMillionToPerToken / collectLocalCapabilities / mergeFetchedCapabilities / applyLocalOwnedFallbacks: 按完整 providerId/rawModel 键的模型能力与成本合并; groupModelsByProvider: 搜索过滤与 Provider 分组（含 $0 / free / local 查询）; buildPreflightPairs / buildPreflightSignature / mapPreflightResults: 压缩预检请求与结果映射
 * [POS] ModelPickerPopover 与 EnabledModelSelect 共用的纯数据逻辑与共享类型，无 React 依赖。
 */

import type { ModelCapabilities, ModelSwitchPreflightResult } from '@/services/llm-config';
import type { CustomModelInfo, DiscoveredModelInfo, ProviderConfig } from '@/store/config/providerTypes';
import { resolveEffectiveModelInfo } from '@/store/config/modelInfoLayering';
import { isLocalOrTrustedSplitStackApiUrl } from '@/store/config/trustedSplitStackEndpoint';

export interface PickerModelSelection {
  providerId: string;
  model: string;
}

export type SlotMode = 'primary' | 'fallback' | 'safety';

export interface MoaPresetOption {
  id: string;
  label: string;
  refCount: number;
}

/** One entry of `useProviderStore().getEnabledModels()`. */
export interface EnabledModel {
  providerId: string;
  providerName: string;
  model: string;
}

/** USD per million tokens; `isLocalOwned` marks self-hosted endpoints whose marginal cost is zero. */
export interface ModelCost {
  input: number;
  output: number;
  isLocalOwned?: boolean;
}

export interface ProviderModels {
  provider: ProviderConfig;
  models: string[];
}

export interface PreflightPair {
  providerId: string;
  model: string;
  /** Full canonical key ``providerId/rawModel`` (avoids route-prefix collisions across providers). */
  modelKey: string;
  maxInput: number | null;
}

export interface PreflightRequestContext {
  chatId: string | null | undefined;
  estimatedTokens: number;
  compressStartRatio: number | null | undefined;
  turnCount: number | null | undefined;
}

/** Build the canonical ``providerId/rawModel`` key used across picker capabilities, costs, and preflight. */
export function makeModelKey(providerId: string, model: string): string {
  return `${providerId}/${model}`;
}

function isNonNegativeFinite(value: number | undefined | null): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

/** Convert USD per million tokens into USD per single token, preserving explicit $0. */
export function perMillionToPerToken(value: number | undefined | null): number | null {
  return isNonNegativeFinite(value) ? value / 1_000_000 : null;
}

function needsServerEnrichment(local: CustomModelInfo | undefined): boolean {
  if (!local) {
    return true;
  }
  return (
    typeof local.supports_vision !== 'boolean' ||
    typeof local.supports_function_calling !== 'boolean' ||
    typeof local.supports_reasoning !== 'boolean' ||
    !(typeof local.max_input_tokens === 'number' && local.max_input_tokens > 0) ||
    !isNonNegativeFinite(local.input_cost_per_million) ||
    !isNonNegativeFinite(local.output_cost_per_million)
  );
}

function mergeCapabilityFields(
  local: CustomModelInfo | undefined,
  fetched: ModelCapabilities | undefined,
): ModelCapabilities {
  const localInToken = perMillionToPerToken(local?.input_cost_per_million);
  const localOutToken = perMillionToPerToken(local?.output_cost_per_million);
  const fetchedInToken = isNonNegativeFinite(fetched?.input_cost_per_token) ? fetched.input_cost_per_token : null;
  const fetchedOutToken = isNonNegativeFinite(fetched?.output_cost_per_token) ? fetched.output_cost_per_token : null;

  return {
    supports_vision:
      typeof local?.supports_vision === 'boolean' ? local.supports_vision : Boolean(fetched?.supports_vision),
    supports_function_calling:
      typeof local?.supports_function_calling === 'boolean'
        ? local.supports_function_calling
        : Boolean(fetched?.supports_function_calling),
    supports_reasoning:
      typeof local?.supports_reasoning === 'boolean' ? local.supports_reasoning : Boolean(fetched?.supports_reasoning),
    supports_audio_input:
      typeof local?.supports_audio_input === 'boolean'
        ? local.supports_audio_input
        : Boolean(fetched?.supports_audio_input),
    supports_video_input:
      typeof local?.supports_video_input === 'boolean'
        ? local.supports_video_input
        : Boolean(fetched?.supports_video_input),
    supports_web_search: Boolean(fetched?.supports_web_search),
    supports_prompt_caching: Boolean(fetched?.supports_prompt_caching),
    input_cost_per_token: localInToken ?? fetchedInToken,
    output_cost_per_token: localOutToken ?? fetchedOutToken,
    max_input_tokens:
      typeof local?.max_input_tokens === 'number' && local.max_input_tokens > 0
        ? local.max_input_tokens
        : (fetched?.max_input_tokens ?? null),
    max_output_tokens: fetched?.max_output_tokens ?? null,
  };
}

function resolveModelCost(
  local: CustomModelInfo | undefined,
  fetched: ModelCapabilities | undefined,
): ModelCost | undefined {
  const localIn = isNonNegativeFinite(local?.input_cost_per_million) ? local.input_cost_per_million : null;
  const localOut = isNonNegativeFinite(local?.output_cost_per_million) ? local.output_cost_per_million : null;
  const fetchedIn = isNonNegativeFinite(fetched?.input_cost_per_token) ? fetched.input_cost_per_token * 1_000_000 : null;
  const fetchedOut = isNonNegativeFinite(fetched?.output_cost_per_token)
    ? fetched.output_cost_per_token * 1_000_000
    : null;
  const input = localIn ?? fetchedIn;
  const output = localOut ?? fetchedOut;
  if (input === null || output === null) {
    return undefined;
  }
  return { input, output };
}

/**
 * Collect local capabilities and costs keyed by full ``providerId/rawModel``.
 * Partial local records still queue their key into ``toFetch`` so missing fields merge from the server.
 */
export function collectLocalCapabilities(
  enabledModels: EnabledModel[],
  providers: ProviderConfig[],
  customModelInfo: Record<string, CustomModelInfo>,
  discoveredModelInfo?: Record<string, DiscoveredModelInfo>,
) {
  const mapped: Record<string, ModelCapabilities> = {};
  const costs: Record<string, ModelCost> = {};
  const toFetch: string[] = [];
  const localByKey: Record<string, CustomModelInfo> = {};

  for (const em of enabledModels) {
    const modelKey = makeModelKey(em.providerId, em.model);
    const provider = providers.find((p) => p.id === em.providerId);
    const local = resolveEffectiveModelInfo({
      providerId: em.providerId,
      model: em.model,
      apiUrl: provider?.apiUrl,
      customModelInfo,
      discoveredModelInfo,
    });
    if (local) {
      localByKey[modelKey] = local;
      mapped[modelKey] = mergeCapabilityFields(local, undefined);
      const localCost = resolveModelCost(local, undefined);
      if (localCost) {
        costs[modelKey] = localCost;
      }
    }
    if (needsServerEnrichment(local)) {
      toFetch.push(modelKey);
    }
  }

  return { mapped, costs, toFetch, localByKey };
}

/** Self-hosted endpoints (ollama, LM Studio, trusted split-stack URLs) without explicit pricing cost nothing at the margin. */
export function applyLocalOwnedFallbacks(
  targetCosts: Record<string, ModelCost>,
  enabledModels: EnabledModel[],
  providers: ProviderConfig[],
): void {
  for (const em of enabledModels) {
    const modelKey = makeModelKey(em.providerId, em.model);
    if (!targetCosts[modelKey]) {
      const prov = providers.find((p) => p.id === em.providerId);
      const isLocal =
        prov?.id === 'ollama' ||
        prov?.id === 'lm_studio' ||
        isLocalOrTrustedSplitStackApiUrl(prov?.apiUrl || (prov as { customApiUrl?: string })?.customApiUrl);
      if (isLocal) {
        targetCosts[modelKey] = { input: 0, output: 0, isLocalOwned: true };
      }
    }
  }
}

/** Merges server-fetched capabilities (keyed by ``providerId/rawModel``) per-field with any local record. */
export function mergeFetchedCapabilities(
  caps: Record<string, ModelCapabilities>,
  toFetch: string[],
  mapped: Record<string, ModelCapabilities>,
  costs: Record<string, ModelCost>,
  localByKey: Record<string, CustomModelInfo> = {},
): void {
  for (const modelKey of toFetch) {
    const fetched = caps[modelKey];
    if (!fetched) {
      continue;
    }
    const local = localByKey[modelKey];
    mapped[modelKey] = mergeCapabilityFields(local, fetched);
    const resolvedCost = resolveModelCost(local, fetched);
    if (resolvedCost) {
      costs[modelKey] = resolvedCost;
    }
  }
}

export function groupModelsByProvider(
  enabledModels: EnabledModel[],
  providers: ProviderConfig[],
  search: string,
  costPerMillion: Record<string, ModelCost>,
): ProviderModels[] {
  const q = search.toLowerCase().trim();
  const result: ProviderModels[] = [];
  const map: Record<string, ProviderModels> = {};

  const isCostZeroQuery = q === '$0' || q === '0' || q === 'free' || q === 'local' || q === '本地' || q === '免费';

  for (const em of enabledModels) {
    const cost = costPerMillion[makeModelKey(em.providerId, em.model)];
    const matchCostZero = isCostZeroQuery && cost?.isLocalOwned;
    const matchText =
      !q || em.model.toLowerCase().includes(q) || em.providerName.toLowerCase().includes(q) || matchCostZero;

    if (!matchText) {
      continue;
    }
    if (!map[em.providerId]) {
      const prov = providers.find((p) => p.id === em.providerId);
      if (!prov) {
        continue;
      }
      map[em.providerId] = { provider: prov, models: [] };
      result.push(map[em.providerId]);
    }
    map[em.providerId].models.push(em.model);
  }
  return result;
}

export function buildPreflightPairs(
  enabledModels: EnabledModel[],
  providers: ProviderConfig[],
  capabilities: Record<string, ModelCapabilities>,
): PreflightPair[] {
  const pairs: PreflightPair[] = [];
  for (const em of enabledModels) {
    const prov = providers.find((p) => p.id === em.providerId);
    if (!prov) {
      continue;
    }
    const modelKey = makeModelKey(em.providerId, em.model);
    const caps = capabilities[modelKey];
    if (!caps) {
      continue;
    }
    pairs.push({
      providerId: em.providerId,
      model: em.model,
      modelKey,
      maxInput: caps.max_input_tokens ?? null,
    });
  }
  return pairs;
}

/** Any change of the session context or the candidate list produces a new signature and therefore a new preflight request. */
export function buildPreflightSignature(context: PreflightRequestContext, pairs: PreflightPair[]): string {
  const { chatId, estimatedTokens, compressStartRatio, turnCount } = context;
  return `${chatId ?? ''}:${estimatedTokens}:${compressStartRatio ?? ''}:${turnCount ?? ''}:${pairs
    .map((p) => `${p.modelKey}:${p.maxInput}`)
    .join('|')}`;
}

/** Maps server preflight results keyed by ``providerId/rawModel`` onto the candidate list. */
export function mapPreflightResults(
  pairs: PreflightPair[],
  results: Record<string, ModelSwitchPreflightResult>,
): Record<string, ModelSwitchPreflightResult> {
  const mapped: Record<string, ModelSwitchPreflightResult> = {};
  for (const p of pairs) {
    const result = results[p.modelKey];
    if (result) {
      mapped[p.modelKey] = result;
    }
  }
  return mapped;
}
