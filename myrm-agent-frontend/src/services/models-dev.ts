/**
 * [INPUT]
 * @/lib/api::apiRequest (POS: backend proxy fetch for models.dev snapshot)
 * @/services/llm-config::discoverModelsFromEndpoint, EndpointModelMetadata (POS: SSRF-guarded endpoint discovery)
 * ./models-dev-mapping (POS: provider/URL lookup helpers and ModelsDev* types)
 * ./models-dev-merge (POS: unified endpoint-discovery + models.dev merge helpers)
 *
 * [OUTPUT]
 * fetchModelsDevData / fetchModelsFromApi / getModelsForProvider / searchModels / getSupportedProviders
 * Re-exports all mapping & merge helpers and ModelsDev* types.
 *
 * [POS]
 * Frontend model catalog & endpoint discovery coordinator shared by ModelImportDialog and ModelInfoCard.
 */

import { apiRequest } from '@/lib/api';
import { discoverModelsFromEndpoint, type EndpointModelMetadata } from '@/services/llm-config';
import type { DiscoveredModelInfo } from '@/store/config/providerTypes';
import {
  APP_TO_MODELS_DEV_PROVIDER_MAP,
  findProviderByApiUrl,
  getEffectiveProviderId,
  type ModelsDevApiResponse,
  type ModelsDevModel,
  type ModelsDevProvider,
} from './models-dev-mapping';
import { mergeDiscoveredAndCatalogModels } from './models-dev-merge';

export * from './models-dev-mapping';
export * from './models-dev-merge';

let cachedData: ModelsDevApiResponse | null = null;
let cacheTimestamp = 0;
const CACHE_TTL = 5 * 60 * 1000;

export async function fetchModelsDevData(forceRefresh = false): Promise<ModelsDevApiResponse> {
  const now = Date.now();
  if (!forceRefresh && cachedData && now - cacheTimestamp < CACHE_TTL) {
    return cachedData;
  }

  const data = await apiRequest<ModelsDevApiResponse>('/integrations/models-dev', { silent: true, timeout: 15_000 });
  if (Object.keys(data).length === 0) {
    throw new Error('models.dev returned empty payload');
  }

  cachedData = data;
  cacheTimestamp = now;
  return cachedData;
}

export type ModelsSource = 'api' | 'models.dev' | 'api+models.dev';

export interface GetModelsResult {
  provider: ModelsDevProvider | null;
  models: ModelsDevModel[];
  source: ModelsSource;
  apiModels?: string[];
  /** Endpoint-observed metadata keyed by raw model ID (empty when only models.dev fallback ran). */
  discoveredByModel?: Record<string, DiscoveredModelInfo>;
  normalizedApiUrl?: string;
  apiError?: string;
}

export interface FetchModelsFromApiResult {
  success: boolean;
  models: string[];
  modelMetadata?: Record<string, EndpointModelMetadata>;
  normalizedApiUrl?: string;
  error?: string;
}

export async function fetchModelsFromApi(
  apiUrl: string,
  apiKey?: string,
  options?: { providerId?: string; probeModels?: string[] },
): Promise<FetchModelsFromApiResult> {
  if (!apiUrl) {
    return { success: false, models: [], error: 'API URL is required' };
  }

  try {
    const result = await discoverModelsFromEndpoint(apiUrl, apiKey, options);
    if (!result.success) {
      return {
        success: false,
        models: [],
        normalizedApiUrl: result.normalized_api_url,
        error: result.error || 'Model discovery failed',
      };
    }

    return {
      success: true,
      models: result.models || [],
      modelMetadata: result.model_metadata,
      normalizedApiUrl: result.normalized_api_url,
    };
  } catch (error) {
    return {
      success: false,
      models: [],
      error: error instanceof Error ? error.message : 'Network error',
    };
  }
}

export async function getModelsForProvider(
  appProviderId: string,
  options?: { providerType?: string; apiUrl?: string; apiKey?: string; probeModels?: string[] },
): Promise<GetModelsResult> {
  const [data, apiResult] = await Promise.all([
    fetchModelsDevData().catch(() => ({}) as ModelsDevApiResponse),
    options?.apiUrl
      ? fetchModelsFromApi(options.apiUrl, options.apiKey, {
          providerId: appProviderId,
          probeModels: options.probeModels,
        })
      : Promise.resolve<FetchModelsFromApiResult>({ success: false, models: [], error: 'No API URL' }),
  ]);

  let modelsDevProviderId: string | null = null;
  if (options?.apiUrl) {
    modelsDevProviderId = findProviderByApiUrl(data, options.apiUrl);
  }
  if (!modelsDevProviderId) {
    const effectiveId = getEffectiveProviderId(appProviderId, options);
    modelsDevProviderId = APP_TO_MODELS_DEV_PROVIDER_MAP[effectiveId] || effectiveId;
  }

  const provider = data[modelsDevProviderId] || null;
  const allModelsDevModels = provider
    ? Object.values(provider.models).filter((model) => model.status !== 'deprecated')
    : [];

  if (!options?.apiUrl) {
    return { provider, models: allModelsDevModels, source: 'models.dev' };
  }

  if (!apiResult.success) {
    return {
      provider,
      models: allModelsDevModels,
      source: 'models.dev',
      apiError: apiResult.error,
    };
  }

  if (apiResult.models.length === 0) {
    return {
      provider,
      models: allModelsDevModels,
      source: 'models.dev',
      apiModels: apiResult.models,
      normalizedApiUrl: apiResult.normalizedApiUrl ?? options.apiUrl,
    };
  }

  const normalizedUrl = apiResult.normalizedApiUrl ?? options.apiUrl;
  const merged = mergeDiscoveredAndCatalogModels({
    providerId: appProviderId,
    apiUrl: normalizedUrl,
    apiModels: apiResult.models,
    catalogModels: allModelsDevModels,
    endpointMetadata: apiResult.modelMetadata,
  });

  return {
    provider,
    models: merged.models,
    discoveredByModel: merged.discoveredByModel,
    normalizedApiUrl: normalizedUrl,
    source: 'api+models.dev',
    apiModels: apiResult.models,
  };
}

export function searchModels(models: ModelsDevModel[], query: string): ModelsDevModel[] {
  if (!query.trim()) {
    return models;
  }
  const lowerQuery = query.toLowerCase();
  return models.filter(
    (model) =>
      model.id.toLowerCase().includes(lowerQuery) ||
      model.name.toLowerCase().includes(lowerQuery) ||
      (model.family?.toLowerCase().includes(lowerQuery) ?? false),
  );
}

export async function getSupportedProviders(): Promise<string[]> {
  const data = await fetchModelsDevData();
  return Object.keys(data);
}
