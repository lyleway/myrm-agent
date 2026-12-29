/**
 * [INPUT]
 * @/lib/api::apiRequest (POS: authenticated backend HTTP client)
 * @/store/config/types::ValidationResult (POS: shared validation result shape)
 *
 * [OUTPUT]
 * ModelConfig / ModelCapabilities / EndpointModelMetadata / DiscoverModelsResult: LLM probe and capability DTOs
 * validateLLM / checkModelReachability / discoverModelsFromEndpoint / testProxyConnection / runSpeedTest
 * fetchModelCapabilitiesBatch / fetchModelSwitchPreflight / checkVisionFallbackHealth / checkVideoFallbackHealth
 * fetchCredentialPoolStats / resetCredentialPoolCooldowns / validateExternalSecretReference
 *
 * [POS]
 * LLM integration HTTP client layer split out of `llm-config.ts` so discovery, capability batching, preflight,
 * speed test, health checks, and credential pool endpoints stay cohesive and under 400 lines.
 */

import { apiRequest } from '@/lib/api';
import type { ValidationResult } from '@/store/config/types';

export interface ModelConfig {
  model: string;
  api_key: string;
  base_url: string | null;
  model_kwargs: Record<string, unknown>;
  egress_proxy?: string | null;
}

export interface ModelCapabilities {
  supports_vision: boolean;
  supports_function_calling: boolean;
  supports_reasoning: boolean;
  supports_audio_input: boolean;
  supports_video_input: boolean;
  supports_web_search: boolean;
  supports_prompt_caching: boolean;
  input_cost_per_token: number | null;
  output_cost_per_token: number | null;
  max_input_tokens: number | null;
  max_output_tokens: number | null;
}

export type ReachabilityErrorKind = 'none' | 'timeout' | 'provider_error';

export interface ReachabilityResult {
  reachable: boolean;
  latency_ms: number | null;
  error: string | null;
  error_kind?: ReachabilityErrorKind | null;
  cached: boolean;
}

export interface EndpointModelMetadata {
  source?: 'openai_models' | 'ollama_show' | 'llamacpp_props';
  total_context_tokens?: number | null;
  max_input_tokens?: number | null;
  max_output_tokens?: number | null;
  theoretical_context_tokens?: number | null;
  is_hard_limit?: boolean;
  input_modalities?: string[] | null;
  supports_vision?: boolean | null;
  supports_function_calling?: boolean | null;
  supports_reasoning?: boolean | null;
  supports_audio_input?: boolean | null;
  supports_video_input?: boolean | null;
}

export interface DiscoverModelsResult {
  success: boolean;
  normalized_api_url: string;
  models_url?: string | null;
  models: string[];
  model_metadata?: Record<string, EndpointModelMetadata>;
  no_auth_local?: boolean;
  error?: string | null;
}

type ReachabilityApiResponse = Partial<ReachabilityResult> & {
  data?: ReachabilityResult;
};

export interface VisionHealthResult {
  configured: boolean;
  healthy: boolean;
  latency_ms?: number | null;
  error?: string | null;
  model?: string | null;
  resolved_model?: string | null;
  base_url?: string | null;
}

export type VideoHealthResult = VisionHealthResult;

export interface TestProxyResult {
  success: boolean;
  latency_ms?: number | null;
  error?: string | null;
}

export interface SpeedTestResult {
  model: string;
  ttft_ms: number | null;
  throughput_tps: number | null;
  total_ms: number | null;
  total_tokens: number | null;
  status: 'ok' | 'error';
  error: string | null;
}

export interface ModelSwitchPreflightItem {
  model: string;
  max_input_tokens?: number | null;
}

export interface ModelSwitchPreflightResult {
  model: string;
  found: boolean;
  new_window: number | null;
  compress_threshold: number | null;
  will_compress: boolean;
}

export interface ModelSwitchPreflightResponse {
  results: ModelSwitchPreflightResult[];
}

export interface CredentialPoolKeyStat {
  suffix: string;
  calls: number;
  rate_limits: number;
  consecutive_rate_limits: number;
  errors: number;
  in_cooldown: boolean;
  cooldown_remaining_s: number;
}

export interface CredentialPoolStatItem {
  cache_key: string;
  model: string;
  stats: {
    strategy: string;
    total_keys: number;
    available_keys: number;
    total_calls: number;
    total_rate_limits: number;
    max_consecutive_rate_limits: number;
    total_errors: number;
    keys: CredentialPoolKeyStat[];
  };
}

export interface ValidateExternalSecretResult {
  valid: boolean;
  masked_preview?: string | null;
  error?: string | null;
}

export const validateLLM = async (config: ModelConfig): Promise<ValidationResult> => {
  const startTime = performance.now();
  try {
    await apiRequest('/integrations/llm/verify', {
      method: 'POST',
      body: JSON.stringify(config),
    });
    return { success: true, latency: Math.round(performance.now() - startTime) };
  } catch (error) {
    return {
      success: false,
      message: error instanceof Error ? error.message : 'Network request failed',
      latency: Math.round(performance.now() - startTime),
    };
  }
};

export const checkModelReachability = async (config: ModelConfig): Promise<ReachabilityResult> => {
  try {
    const res = await apiRequest<ReachabilityApiResponse>('/integrations/llm/check-reachability', {
      method: 'POST',
      body: JSON.stringify(config),
    });
    if (res.data) {
      return res.data;
    }
    return {
      reachable: res.reachable ?? false,
      latency_ms: res.latency_ms ?? null,
      error: res.error ?? null,
      error_kind: res.error_kind ?? null,
      cached: res.cached ?? false,
    };
  } catch {
    return { reachable: false, latency_ms: null, error: 'Network request failed', error_kind: null, cached: false };
  }
};

export const DEFAULT_DISCOVERY_TIMEOUT_SECONDS = 8;
export const MIN_DISCOVERY_TIMEOUT_SECONDS = 3;
export const MAX_DISCOVERY_TIMEOUT_SECONDS = 60;
export const DISCOVERY_CLIENT_TIMEOUT_BUFFER_MS = 10_000;

export function clampDiscoveryTimeoutSeconds(timeoutSeconds?: number): number {
  if (typeof timeoutSeconds !== 'number' || !Number.isFinite(timeoutSeconds)) {
    return DEFAULT_DISCOVERY_TIMEOUT_SECONDS;
  }
  return Math.min(Math.max(timeoutSeconds, MIN_DISCOVERY_TIMEOUT_SECONDS), MAX_DISCOVERY_TIMEOUT_SECONDS);
}

export const discoverModelsFromEndpoint = async (
  apiUrl: string,
  apiKey?: string,
  options?: { providerId?: string; probeModels?: string[]; timeoutSeconds?: number },
): Promise<DiscoverModelsResult> => {
  try {
    const payload: Record<string, unknown> = {
      api_url: apiUrl,
      api_key: apiKey?.trim() || undefined,
    };
    if (options?.providerId) {
      payload.provider_id = options.providerId;
    }
    if (options?.probeModels && options.probeModels.length > 0) {
      payload.probe_models = options.probeModels;
    }
    const hasCustomTimeout =
      typeof options?.timeoutSeconds === 'number' && Number.isFinite(options.timeoutSeconds);
    const effectiveTimeoutS = clampDiscoveryTimeoutSeconds(options?.timeoutSeconds);
    if (hasCustomTimeout) {
      payload.timeout_seconds = effectiveTimeoutS;
    }
    const clientTimeoutMs = Math.round(effectiveTimeoutS * 1000) + DISCOVERY_CLIENT_TIMEOUT_BUFFER_MS;
    const response = await apiRequest<DiscoverModelsResult>('/integrations/llm/discover-models', {
      method: 'POST',
      body: JSON.stringify(payload),
      timeout: clientTimeoutMs,
    });
    return {
      success: response.success ?? false,
      normalized_api_url: response.normalized_api_url ?? apiUrl,
      models_url: response.models_url,
      models: Array.isArray(response.models) ? response.models : [],
      model_metadata:
        response.model_metadata && typeof response.model_metadata === 'object' ? response.model_metadata : undefined,
      no_auth_local: response.no_auth_local ?? false,
      error: response.error ?? null,
    };
  } catch (error) {
    return {
      success: false,
      normalized_api_url: apiUrl,
      models: [],
      error: error instanceof Error ? error.message : 'Network request failed',
      no_auth_local: false,
    };
  }
};

export const testProxyConnection = async (proxyUrl: string, targetUrl?: string): Promise<TestProxyResult> => {
  try {
    const payload: { proxy_url: string; target_url?: string } = { proxy_url: proxyUrl };
    const trimmedTarget = targetUrl?.trim();
    if (trimmedTarget) {
      payload.target_url = trimmedTarget;
    }
    const response = await apiRequest<TestProxyResult>('/config/test-proxy', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return {
      success: response.success ?? false,
      latency_ms: response.latency_ms ?? null,
      error: response.error ?? null,
    };
  } catch (error) {
    return {
      success: false,
      latency_ms: null,
      error: error instanceof Error ? error.message : 'Network request failed',
    };
  }
};

export const runSpeedTest = async (models: ModelConfig[]): Promise<SpeedTestResult[]> => {
  try {
    const response = await apiRequest<{ data: SpeedTestResult[] }>('/integrations/llm/speed-test', {
      method: 'POST',
      body: JSON.stringify({ models }),
    });
    return response.data ?? (response as unknown as SpeedTestResult[]);
  } catch {
    return models.map((m) => ({
      model: m.model,
      ttft_ms: null,
      throughput_tps: null,
      total_ms: null,
      total_tokens: null,
      status: 'error' as const,
      error: 'Network request failed',
    }));
  }
};

const modelCapabilitiesCache = new Map<string, ModelCapabilities>();

const defaultCapabilities: ModelCapabilities = {
  supports_vision: false,
  supports_function_calling: false,
  supports_reasoning: false,
  supports_audio_input: false,
  supports_video_input: false,
  supports_web_search: false,
  supports_prompt_caching: false,
  input_cost_per_token: null,
  output_cost_per_token: null,
  max_input_tokens: null,
  max_output_tokens: null,
};

export const fetchModelCapabilitiesBatch = async (models: string[]): Promise<Record<string, ModelCapabilities>> => {
  const uncachedModels = models.filter((m) => !modelCapabilitiesCache.has(m));
  if (uncachedModels.length === 0) {
    const result: Record<string, ModelCapabilities> = {};
    for (const model of models) {
      const cached = modelCapabilitiesCache.get(model);
      if (cached) {
        result[model] = cached;
      }
    }
    return result;
  }

  try {
    const response = await apiRequest<Record<string, ModelCapabilities>>('/integrations/llm/model-info/batch', {
      method: 'POST',
      body: JSON.stringify({ models: uncachedModels }),
    });
    for (const [model, capabilities] of Object.entries(response)) {
      modelCapabilitiesCache.set(model, capabilities);
    }
  } catch {
    // Silent fallback to defaults when capability lookup fails.
  }

  const result: Record<string, ModelCapabilities> = {};
  for (const model of models) {
    result[model] = modelCapabilitiesCache.get(model) || defaultCapabilities;
  }
  return result;
};

const PREFLIGHT_CACHE_LIMIT = 100;
const preflightCache = new Map<string, ModelSwitchPreflightResult>();

function cacheSet(key: string, value: ModelSwitchPreflightResult): void {
  preflightCache.delete(key);
  preflightCache.set(key, value);
  while (preflightCache.size > PREFLIGHT_CACHE_LIMIT) {
    const oldestKey = preflightCache.keys().next().value;
    if (oldestKey === undefined) {
      break;
    }
    preflightCache.delete(oldestKey);
  }
}

export const fetchModelSwitchPreflight = async (
  estimatedTokens: number,
  items: ModelSwitchPreflightItem[],
  compressStartRatio?: number | null,
  turnCount?: number | null,
  chatId?: string | null,
): Promise<Record<string, ModelSwitchPreflightResult>> => {
  const cacheKeyFor = (item: ModelSwitchPreflightItem) =>
    `${chatId ?? ''}:${item.model}:${item.max_input_tokens ?? ''}:${compressStartRatio ?? ''}:${estimatedTokens}:${turnCount ?? ''}`;

  const uncached = items.filter((item) => !preflightCache.has(cacheKeyFor(item)));
  const hitMap: Record<string, ModelSwitchPreflightResult> = {};
  for (const item of items) {
    const cached = preflightCache.get(cacheKeyFor(item));
    if (cached) {
      hitMap[item.model] = cached;
    }
  }

  if (uncached.length === 0) {
    return hitMap;
  }

  try {
    const response = await apiRequest<ModelSwitchPreflightResponse>('/integrations/llm/model-switch-preflight', {
      method: 'POST',
      body: JSON.stringify({
        estimated_tokens: estimatedTokens,
        compress_start_ratio: compressStartRatio ?? null,
        turn_count: turnCount ?? null,
        chat_id: chatId ?? null,
        models: uncached,
      }),
    });

    const all: Record<string, ModelSwitchPreflightResult> = { ...hitMap };
    for (const result of response.results) {
      const item = uncached.find((candidate) => candidate.model === result.model);
      cacheSet(cacheKeyFor(item ?? { model: result.model }), result);
      all[result.model] = result;
    }
    return all;
  } catch {
    return hitMap;
  }
};

export const checkVideoFallbackHealth = async (): Promise<VideoHealthResult> =>
  apiRequest<VideoHealthResult>('/config/video-health', { method: 'POST' });

export const checkVisionFallbackHealth = async (): Promise<VisionHealthResult> =>
  apiRequest<VisionHealthResult>('/config/vision-health', { method: 'POST' });

export const fetchCredentialPoolStats = async (): Promise<CredentialPoolStatItem[]> => {
  try {
    const res = await apiRequest<{ data: CredentialPoolStatItem[] }>('/integrations/llm/credential-pool/stats');
    return res.data || [];
  } catch {
    return [];
  }
};

export const resetCredentialPoolCooldowns = async (keySuffix?: string): Promise<{ reset_count: number }> => {
  try {
    const res = await apiRequest<{ data: { reset_count: number } }>(
      '/integrations/llm/credential-pool/reset-cooldowns',
      {
        method: 'POST',
        body: JSON.stringify(keySuffix ? { key_suffix: keySuffix } : {}),
      },
    );
    return res.data || { reset_count: 0 };
  } catch {
    return { reset_count: 0 };
  }
};

export const validateExternalSecretReference = async (reference: string): Promise<ValidateExternalSecretResult> => {
  try {
    const res = await apiRequest<{ data: ValidateExternalSecretResult }>(
      '/integrations/llm/credential-pool/validate-secret-reference',
      {
        method: 'POST',
        body: JSON.stringify({ reference }),
      },
    );
    return res.data || { valid: false, error: 'Empty response' };
  } catch (e) {
    return { valid: false, error: e instanceof Error ? e.message : 'Request failed' };
  }
};
