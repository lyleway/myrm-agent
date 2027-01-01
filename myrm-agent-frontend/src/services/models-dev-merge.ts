/**
 * [INPUT]
 * ./models-dev-mapping::ModelsDevModel (POS: models.dev catalog row shape)
 * ./llm-discovery-api::EndpointModelMetadata (POS: endpoint-observed token limits and modalities)
 * @/store/config/providerTypes::CustomModelInfo, DiscoveredModelInfo (POS: layered persisted metadata shapes)
 * @/store/config/modelInfoLayering::normalizeEndpointUrl (POS: credential-free endpoint normalization)
 *
 * [OUTPUT]
 * toDiscoveredModelInfo: converts raw endpoint discovery metadata into a clean DiscoveredModelInfo record
 * mergeDiscoveredAndCatalogModels: single unified merge helper shared by ModelImportDialog and ModelInfoCard
 * mapToCustomModelInfo: maps ONLY present fields of a ModelsDevModel without fabricating all-false empty shells
 *
 * [POS]
 * Unified metadata merge layer between live endpoint discovery (OpenAI models list, Ollama metadata probe) and
 * on-demand `models.dev` enrichment. Prevents all-false empty shells from entering user storage.
 */

import type { EndpointModelMetadata } from './llm-discovery-api';
import type { ModelsDevModel } from './models-dev-mapping';
import type { CustomModelInfo, DiscoveredModelInfo } from '@/store/config/providerTypes';
import { normalizeEndpointUrl } from '@/store/config/modelInfoLayering';

function positiveInt(value: number | null | undefined): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.trunc(value) : undefined;
}

function nonNegativeNumber(value: number | null | undefined): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : undefined;
}

function extractInputModalities(model: ModelsDevModel): string[] | undefined {
  if (!model.modalities) {
    return undefined;
  }
  if (Array.isArray(model.modalities)) {
    return model.modalities;
  }
  if (Array.isArray(model.modalities.input)) {
    return model.modalities.input;
  }
  return undefined;
}

/**
 * Convert endpoint-observed metadata into a persisted `DiscoveredModelInfo` record bound to
 * `(providerId, normalizedBaseUrl, model)`. Returns `null` when the endpoint reported no useful metadata.
 */
export function toDiscoveredModelInfo(params: {
  providerId: string;
  apiUrl: string;
  modelId: string;
  metadata: EndpointModelMetadata | undefined;
  observedAt?: string;
}): DiscoveredModelInfo | null {
  const { providerId, apiUrl, modelId, metadata } = params;
  const normalizedUrl = normalizeEndpointUrl(apiUrl);
  if (!metadata || !providerId.trim() || !modelId.trim() || !normalizedUrl) {
    return null;
  }

  const totalCtx = positiveInt(metadata.total_context_tokens);
  const maxInput = positiveInt(metadata.max_input_tokens);
  const maxOutput = positiveInt(metadata.max_output_tokens);
  const theoreticalCtx = positiveInt(metadata.theoretical_context_tokens);

  const record: DiscoveredModelInfo = {
    providerId: providerId.trim(),
    apiUrl: normalizedUrl,
    model: modelId.trim(),
    observedAt: params.observedAt || new Date().toISOString(),
    source: metadata.source || 'openai_models',
  };

  let hasAny = false;
  if (totalCtx !== undefined) {
    record.total_context_tokens = totalCtx;
    hasAny = true;
  }
  if (maxInput !== undefined) {
    record.max_input_tokens = maxInput;
    hasAny = true;
  }
  if (maxOutput !== undefined) {
    record.max_output_tokens = maxOutput;
    hasAny = true;
  }
  if (theoreticalCtx !== undefined) {
    record.theoretical_context_tokens = theoreticalCtx;
    hasAny = true;
  }
  if (metadata.is_hard_limit === true) {
    record.is_hard_limit = true;
  }
  if (typeof metadata.supports_vision === 'boolean') {
    record.supports_vision = metadata.supports_vision;
    hasAny = true;
  }
  if (typeof metadata.supports_function_calling === 'boolean') {
    record.supports_function_calling = metadata.supports_function_calling;
    hasAny = true;
  }
  if (typeof metadata.supports_reasoning === 'boolean') {
    record.supports_reasoning = metadata.supports_reasoning;
    hasAny = true;
  }
  if (typeof metadata.supports_audio_input === 'boolean') {
    record.supports_audio_input = metadata.supports_audio_input;
    hasAny = true;
  }
  if (typeof metadata.supports_video_input === 'boolean') {
    record.supports_video_input = metadata.supports_video_input;
    hasAny = true;
  }

  return hasAny ? record : null;
}

function overlayEndpointMetadataOnDisplayModel(
  base: ModelsDevModel,
  meta: EndpointModelMetadata | undefined,
): ModelsDevModel {
  if (!meta) {
    return base;
  }
  const observedContext = positiveInt(meta.max_input_tokens) ?? positiveInt(meta.total_context_tokens);
  const observedOutput = positiveInt(meta.max_output_tokens);
  const nextContext = observedContext ?? base.limit?.context;
  const nextOutput = observedOutput ?? base.limit?.output;
  const nextLimit =
    nextContext !== undefined || nextOutput !== undefined ? { context: nextContext, output: nextOutput } : base.limit;

  const baseInputMods = extractInputModalities(base);
  let nextModalities = base.modalities;
  if (meta.input_modalities && meta.input_modalities.length > 0) {
    const outputMods = !Array.isArray(base.modalities) ? base.modalities?.output : undefined;
    nextModalities = { input: meta.input_modalities, ...(outputMods ? { output: outputMods } : {}) };
  } else if (meta.supports_vision === true && !(baseInputMods ?? []).includes('image')) {
    const mergedMods = [...(baseInputMods ?? ['text']), 'image'];
    nextModalities = { input: Array.from(new Set(mergedMods)) };
  }

  return {
    ...base,
    ...(nextLimit ? { limit: nextLimit } : {}),
    ...(nextModalities ? { modalities: nextModalities } : {}),
    ...(typeof meta.supports_vision === 'boolean' ? { attachment: meta.supports_vision } : {}),
    ...(typeof meta.supports_function_calling === 'boolean' ? { tool_call: meta.supports_function_calling } : {}),
    ...(typeof meta.supports_reasoning === 'boolean' ? { reasoning: meta.supports_reasoning } : {}),
  };
}

export interface MergedDiscoveryCatalogResult {
  models: ModelsDevModel[];
  /** Only models with genuine endpoint-reported metadata, keyed by raw model ID. */
  discoveredByModel: Record<string, DiscoveredModelInfo>;
}

/**
 * Single unified merge function shared by `ModelImportDialog` and `ModelInfoCard`.
 *
 * Combines live endpoint model IDs + endpoint-reported `model_metadata` with on-demand `models.dev` catalog rows:
 * - Endpoint-reported context limits and modalities always overlay static `models.dev` values.
 * - `discoveredByModel` contains ONLY genuine endpoint observations (never static `models.dev` copies or empty shells).
 */
export function mergeDiscoveredAndCatalogModels(params: {
  providerId: string;
  apiUrl: string;
  apiModels: string[];
  catalogModels: ModelsDevModel[];
  endpointMetadata?: Record<string, EndpointModelMetadata>;
  observedAt?: string;
}): MergedDiscoveryCatalogResult {
  const { providerId, apiUrl, apiModels, catalogModels, endpointMetadata, observedAt } = params;
  const catalogById = new Map(catalogModels.map((m) => [m.id, m]));
  const models: ModelsDevModel[] = [];
  const discoveredByModel: Record<string, DiscoveredModelInfo> = {};

  for (const id of apiModels) {
    const meta = endpointMetadata?.[id];
    const catalogEntry = catalogById.get(id);
    const base: ModelsDevModel = catalogEntry ?? { id, name: id };
    models.push(overlayEndpointMetadataOnDisplayModel(base, meta));

    const discovered = toDiscoveredModelInfo({
      providerId,
      apiUrl,
      modelId: id,
      metadata: meta,
      observedAt,
    });
    if (discovered) {
      discoveredByModel[id] = discovered;
    }
  }

  return { models, discoveredByModel };
}

/**
 * Convert a `ModelsDevModel` into a partial `CustomModelInfo` preview containing ONLY fields actually stated.
 * Unknown capabilities and missing limits are omitted (`undefined`), never fabricated as `false`.
 */
export function mapToCustomModelInfo(model: ModelsDevModel): CustomModelInfo {
  const inputModalities = extractInputModalities(model);
  const result: CustomModelInfo = {
    source: 'api',
    lastUpdated: new Date().toISOString(),
  };

  const context = positiveInt(model.limit?.input) ?? positiveInt(model.limit?.context);
  if (context !== undefined) {
    result.max_input_tokens = context;
  }
  const outputLimit = positiveInt(model.limit?.output);
  if (outputLimit !== undefined) {
    result.max_output_tokens = outputLimit;
  }
  const inputCost = nonNegativeNumber(model.cost?.input);
  if (inputCost !== undefined) {
    result.input_cost_per_million = inputCost;
  }
  const outputCost = nonNegativeNumber(model.cost?.output);
  if (outputCost !== undefined) {
    result.output_cost_per_million = outputCost;
  }
  const cacheRead = nonNegativeNumber(model.cost?.cache_read);
  if (cacheRead !== undefined) {
    result.cache_read_cost_per_million = cacheRead;
  }
  const cacheWrite = nonNegativeNumber(model.cost?.cache_write);
  if (cacheWrite !== undefined) {
    result.cache_write_cost_per_million = cacheWrite;
  }

  if (inputModalities !== undefined || typeof model.attachment === 'boolean') {
    result.supports_vision = Boolean(inputModalities?.includes('image') || model.attachment === true);
  }
  if (inputModalities !== undefined) {
    result.supports_audio_input = inputModalities.includes('audio');
    result.supports_video_input = inputModalities.includes('video');
  }
  if (typeof model.tool_call === 'boolean') {
    result.supports_function_calling = model.tool_call;
  }
  if (typeof model.reasoning === 'boolean') {
    result.supports_reasoning = model.reasoning;
  }

  return result;
}
