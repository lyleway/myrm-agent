/**
 * [INPUT]
 * ./providerTypes::CustomModelInfo, DiscoveredModelInfo (POS: persisted user override and endpoint observation shapes)
 *
 * [OUTPUT]
 * normalizeEndpointUrl: canonical credential-free endpoint URL for observation binding
 * makeDiscoveredModelKey: canonical (providerId, normalizedBaseUrl, model) composite key
 * isLegacyEmptyApiShell: detects old source='api' all-false empty shells without values/true flags
 * isStrongUserOverride / isWeakLegacyApiRecord: classifies customModelInfo rows by precedence
 * findDiscoveredModelInfo / pruneDiscoveredForProvider: lookup & URL-change invalidation helpers
 * resolveEffectiveModelInfo: layered merge (user override > endpoint observation > non-empty legacy api)
 * sanitizeUserOverrideRecord: strips unset fields so customModelInfo stores only explicit user edits
 * migrateDiscoveredModelInfo: remaps legacy provider ids and strips URL credentials/queries on load
 *
 * [POS]
 * Pure layered-metadata SSOT shared by useProviderStore, ModelImportDialog, ModelInfoCard,
 * InlineModelInfo, model-picker-catalog, and modelSelection. Mirrors server-side
 * model_resolver/layering.py so frontend and backend always read the exact same precedence.
 */

import type { CustomModelInfo, DiscoveredModelInfo } from './providerTypes';

const BOOLEAN_CAPABILITY_KEYS = [
  'supports_vision',
  'supports_function_calling',
  'supports_reasoning',
  'supports_audio_input',
  'supports_video_input',
] as const;

type CapabilityBooleanKey = (typeof BOOLEAN_CAPABILITY_KEYS)[number];

const NUMERIC_COST_KEYS = [
  'input_cost_per_million',
  'output_cost_per_million',
  'cache_read_cost_per_million',
  'cache_write_cost_per_million',
] as const;

type NumericCostKey = (typeof NUMERIC_COST_KEYS)[number];

function isPositiveFinite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0;
}

function isNonNegativeFinite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

function hasExtraParams(extraParams: Record<string, unknown> | undefined): boolean {
  return Boolean(extraParams && typeof extraParams === 'object' && Object.keys(extraParams).length > 0);
}

/**
 * Normalize an endpoint base URL for observation keying.
 *
 * Strips credentials (`user:pass@`), query strings (`?api-key=...`), hash fragments,
 * default ports (`:80` / `:443`), and trailing slashes so observations stay strictly
 * bound to endpoint identity without ever persisting secrets.
 */
export function normalizeEndpointUrl(rawUrl: string | undefined | null): string {
  const trimmed = (rawUrl ?? '').trim();
  if (!trimmed) {
    return '';
  }
  try {
    const parsed = new URL(trimmed);
    const protocol = parsed.protocol.toLowerCase();
    const hostname = parsed.hostname.toLowerCase();
    const defaultPort = (protocol === 'http:' && parsed.port === '80') || (protocol === 'https:' && parsed.port === '443');
    const port = parsed.port && !defaultPort ? `:${parsed.port}` : '';
    const pathname = parsed.pathname.replace(/\/+$/, '');
    return `${protocol}//${hostname}${port}${pathname}`;
  } catch {
    // Fall back safely for partial/non-URL strings while still stripping query/fragment.
    return trimmed
      .split('#')[0]
      .split('?')[0]
      .replace(/\/+$/, '')
      .toLowerCase();
  }
}

/** Build the composite observation key bound to `(providerId, normalizedBaseUrl, model)`. */
export function makeDiscoveredModelKey(
  providerId: string,
  apiUrl: string | undefined | null,
  model: string,
): string {
  return `${providerId.trim()}::${normalizeEndpointUrl(apiUrl)}::${model.trim()}`;
}

/**
 * True only for legacy `source === 'api'` empty shells written when a model missed models.dev:
 * no valid numeric window/price, no `true` capability, no temperature, and no extraParams.
 */
export function isLegacyEmptyApiShell(record: CustomModelInfo | undefined | null): boolean {
  if (!record || record.source !== 'api') {
    return false;
  }
  if (isPositiveFinite(record.max_input_tokens)) {
    return false;
  }
  if (isPositiveFinite(record.max_output_tokens)) {
    return false;
  }
  for (const key of NUMERIC_COST_KEYS) {
    if (isNonNegativeFinite(record[key])) {
      return false;
    }
  }
  for (const key of BOOLEAN_CAPABILITY_KEYS) {
    if (record[key] === true) {
      return false;
    }
  }
  if (typeof record.temperature === 'number' && Number.isFinite(record.temperature)) {
    return false;
  }
  if (hasExtraParams(record.extraParams)) {
    return false;
  }
  return true;
}

/** True for explicit `source === 'user'` or legacy records with missing/unknown source. */
export function isStrongUserOverride(record: CustomModelInfo | undefined | null): record is CustomModelInfo {
  if (!record) {
    return false;
  }
  return record.source !== 'api';
}

/** True for non-empty historical `source === 'api'` records kept as a weak fallback layer. */
export function isWeakLegacyApiRecord(record: CustomModelInfo | undefined | null): record is CustomModelInfo {
  if (!record || record.source !== 'api') {
    return false;
  }
  return !isLegacyEmptyApiShell(record);
}

/** Look up an endpoint observation matching `(providerId, normalizedBaseUrl, model)`. */
export function findDiscoveredModelInfo(
  discoveredModelInfo: Record<string, DiscoveredModelInfo> | undefined,
  providerId: string,
  apiUrl: string | undefined | null,
  model: string,
): DiscoveredModelInfo | undefined {
  if (!discoveredModelInfo) {
    return undefined;
  }
  const normalizedUrl = normalizeEndpointUrl(apiUrl);
  if (!normalizedUrl) {
    return undefined;
  }
  const direct = discoveredModelInfo[makeDiscoveredModelKey(providerId, normalizedUrl, model)];
  if (direct && normalizeEndpointUrl(direct.apiUrl) === normalizedUrl) {
    return direct;
  }
  return undefined;
}

/** Remove discovered observations for `providerId`, optionally keeping entries matching `keepApiUrl`. */
export function pruneDiscoveredForProvider(
  discoveredModelInfo: Record<string, DiscoveredModelInfo> | undefined,
  providerId: string,
  keepApiUrl?: string | null,
): Record<string, DiscoveredModelInfo> {
  if (!discoveredModelInfo) {
    return {};
  }
  const keepNormalized = keepApiUrl ? normalizeEndpointUrl(keepApiUrl) : null;
  const prefix = `${providerId.trim()}::`;
  const next: Record<string, DiscoveredModelInfo> = {};
  for (const [key, entry] of Object.entries(discoveredModelInfo)) {
    const belongsToProvider = entry.providerId === providerId || key.startsWith(prefix);
    if (!belongsToProvider) {
      next[key] = entry;
      continue;
    }
    if (keepNormalized && normalizeEndpointUrl(entry.apiUrl) === keepNormalized) {
      next[key] = entry;
    }
  }
  return next;
}

function resolveDiscoveredWindow(discovered: DiscoveredModelInfo | undefined): number | undefined {
  if (!discovered) {
    return undefined;
  }
  if (isPositiveFinite(discovered.max_input_tokens)) {
    return Math.trunc(discovered.max_input_tokens);
  }
  if (isPositiveFinite(discovered.total_context_tokens)) {
    return Math.trunc(discovered.total_context_tokens);
  }
  return undefined;
}

function mergeBooleanField(
  field: CapabilityBooleanKey,
  userRecord: CustomModelInfo | undefined,
  discovered: DiscoveredModelInfo | undefined,
  legacyApi: CustomModelInfo | undefined,
): boolean | undefined {
  if (typeof userRecord?.[field] === 'boolean') {
    return userRecord[field];
  }
  if (typeof discovered?.[field] === 'boolean') {
    return discovered[field];
  }
  if (typeof legacyApi?.[field] === 'boolean') {
    return legacyApi[field];
  }
  return undefined;
}

function mergeCostField(
  field: NumericCostKey,
  userRecord: CustomModelInfo | undefined,
  legacyApi: CustomModelInfo | undefined,
): number | undefined {
  if (isNonNegativeFinite(userRecord?.[field])) {
    return userRecord[field];
  }
  if (isNonNegativeFinite(legacyApi?.[field])) {
    return legacyApi[field];
  }
  return undefined;
}

/**
 * Resolve the effective local model info for `(providerId, model)` under current `apiUrl`:
 * `user override (bounded by confirmed deployment hard limit) > endpoint observation > non-empty legacy api`.
 *
 * Legacy `source === 'api'` empty shells are ignored so they never shadow endpoint or catalog capabilities.
 */
export function resolveEffectiveModelInfo(params: {
  providerId: string;
  model: string;
  apiUrl?: string | null;
  customModelInfo?: Record<string, CustomModelInfo>;
  discoveredModelInfo?: Record<string, DiscoveredModelInfo>;
}): CustomModelInfo | undefined {
  const { providerId, model, apiUrl, customModelInfo, discoveredModelInfo } = params;
  const fullKey = `${providerId}/${model}`;
  const rawCustom = customModelInfo?.[fullKey];
  const userRecord = isStrongUserOverride(rawCustom) ? rawCustom : undefined;
  const legacyApi = isWeakLegacyApiRecord(rawCustom) ? rawCustom : undefined;
  const discovered = findDiscoveredModelInfo(discoveredModelInfo, providerId, apiUrl, model);

  if (!userRecord && !discovered && !legacyApi) {
    return undefined;
  }

  const discoveredWindow = resolveDiscoveredWindow(discovered);
  const userWindow = isPositiveFinite(userRecord?.max_input_tokens) ? Math.trunc(userRecord.max_input_tokens) : undefined;
  const legacyWindow = isPositiveFinite(legacyApi?.max_input_tokens) ? Math.trunc(legacyApi.max_input_tokens) : undefined;

  let maxInputTokens: number | undefined;
  if (userWindow !== undefined) {
    // User overrides cannot exceed a deployment-confirmed hard ceiling (e.g. Ollama runtime num_ctx / vLLM max_model_len).
    maxInputTokens =
      discovered?.is_hard_limit && discoveredWindow !== undefined ? Math.min(userWindow, discoveredWindow) : userWindow;
  } else if (discoveredWindow !== undefined) {
    maxInputTokens = discoveredWindow;
  } else if (legacyWindow !== undefined) {
    maxInputTokens = legacyWindow;
  }

  const resolved: CustomModelInfo = {
    source: userRecord ? 'user' : 'api',
    lastUpdated: userRecord?.lastUpdated || discovered?.observedAt || legacyApi?.lastUpdated || '',
  };

  if (maxInputTokens !== undefined) {
    resolved.max_input_tokens = maxInputTokens;
  }
  const maxOutputTokens = isPositiveFinite(userRecord?.max_output_tokens)
    ? Math.trunc(userRecord.max_output_tokens)
    : isPositiveFinite(discovered?.max_output_tokens)
      ? Math.trunc(discovered.max_output_tokens)
      : isPositiveFinite(legacyApi?.max_output_tokens)
        ? Math.trunc(legacyApi.max_output_tokens)
        : undefined;
  if (maxOutputTokens !== undefined) {
    resolved.max_output_tokens = maxOutputTokens;
  }
  for (const key of NUMERIC_COST_KEYS) {
    const val = mergeCostField(key, userRecord, legacyApi);
    if (val !== undefined) {
      resolved[key] = val;
    }
  }
  for (const key of BOOLEAN_CAPABILITY_KEYS) {
    const val = mergeBooleanField(key, userRecord, discovered, legacyApi);
    if (val !== undefined) {
      resolved[key] = val;
    }
  }
  const temperature = userRecord?.temperature ?? legacyApi?.temperature;
  if (typeof temperature === 'number' && Number.isFinite(temperature)) {
    resolved.temperature = temperature;
  }
  const extraParams = hasExtraParams(userRecord?.extraParams)
    ? userRecord?.extraParams
    : hasExtraParams(legacyApi?.extraParams)
      ? legacyApi?.extraParams
      : undefined;
  if (extraParams) {
    resolved.extraParams = extraParams;
  }

  return resolved;
}

/**
 * Strip unset fields from a user override record so `customModelInfo` stores ONLY fields the user explicitly set.
 * Returns `null` when no user-specified fields remain (caller removes the override so lower layers resurface).
 */
export function sanitizeUserOverrideRecord(overrides: Partial<CustomModelInfo>): CustomModelInfo | null {
  const cleaned: CustomModelInfo = {
    source: 'user',
    lastUpdated: overrides.lastUpdated || new Date().toISOString(),
  };
  let hasAnyField = false;

  if (isPositiveFinite(overrides.max_input_tokens)) {
    cleaned.max_input_tokens = Math.trunc(overrides.max_input_tokens);
    hasAnyField = true;
  }
  if (isPositiveFinite(overrides.max_output_tokens)) {
    cleaned.max_output_tokens = Math.trunc(overrides.max_output_tokens);
    hasAnyField = true;
  }
  for (const key of NUMERIC_COST_KEYS) {
    if (isNonNegativeFinite(overrides[key])) {
      cleaned[key] = overrides[key];
      hasAnyField = true;
    }
  }
  for (const key of BOOLEAN_CAPABILITY_KEYS) {
    if (typeof overrides[key] === 'boolean') {
      cleaned[key] = overrides[key];
      hasAnyField = true;
    }
  }
  if (typeof overrides.temperature === 'number' && Number.isFinite(overrides.temperature)) {
    cleaned.temperature = overrides.temperature;
    hasAnyField = true;
  }
  if (hasExtraParams(overrides.extraParams)) {
    cleaned.extraParams = overrides.extraParams;
    hasAnyField = true;
  }

  return hasAnyField ? cleaned : null;
}

/** Normalize and remap persisted `discoveredModelInfo` entries during startup migration. */
export function migrateDiscoveredModelInfo(
  raw: Record<string, DiscoveredModelInfo> | undefined,
  remapProviderId: (providerId: string) => string,
): Record<string, DiscoveredModelInfo> {
  if (!raw || typeof raw !== 'object') {
    return {};
  }
  const next: Record<string, DiscoveredModelInfo> = {};
  for (const entry of Object.values(raw)) {
    if (!entry || typeof entry !== 'object') {
      continue;
    }
    const providerId = remapProviderId(String(entry.providerId || '').trim());
    const model = String(entry.model || '').trim();
    const apiUrl = normalizeEndpointUrl(entry.apiUrl);
    if (!providerId || !model || !apiUrl) {
      continue;
    }
    const key = makeDiscoveredModelKey(providerId, apiUrl, model);
    next[key] = {
      ...entry,
      providerId,
      apiUrl,
      model,
    };
  }
  return next;
}
