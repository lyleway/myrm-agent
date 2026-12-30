/**
 * [INPUT]
 * (pure module; no external runtime dependencies)
 *
 * [OUTPUT]
 * DISCOVERY_FAILURE_COOLDOWN_MS, ProviderDiscoveryStatus,
 * recordDiscoverySuccess, recordDiscoveryFailure, isProviderDiscoveryStale, isDiscoveryInCooldown
 *
 * [POS]
 * Pure runtime state helpers tracking per-provider model-discovery freshness so transient `/models`
 * or OAuth failures preserve the last confirmed model list and mark the provider stale instead of
 * clearing user selections.
 */

/** Matches server OAuth transient-refresh cooldown (`oauth_token_policy.TRANSIENT_REFRESH_COOLDOWN_S`). */
export const DISCOVERY_FAILURE_COOLDOWN_MS = 30_000;

export interface ProviderDiscoveryStatus {
  stale: boolean;
  lastConfirmedModels: string[];
  lastConfirmedAt: number | null;
  lastRefreshError: string | null;
  lastFailureAt: number | null;
}

export function recordDiscoverySuccess(
  models: readonly string[],
  now: number = Date.now(),
): ProviderDiscoveryStatus {
  return {
    stale: false,
    lastConfirmedModels: [...models],
    lastConfirmedAt: now,
    lastRefreshError: null,
    lastFailureAt: null,
  };
}

export function recordDiscoveryFailure(
  previous: ProviderDiscoveryStatus | undefined,
  fallbackConfirmedModels: readonly string[],
  error: string,
  now: number = Date.now(),
): ProviderDiscoveryStatus {
  const preserved =
    previous && previous.lastConfirmedModels.length > 0
      ? [...previous.lastConfirmedModels]
      : [...fallbackConfirmedModels];
  return {
    stale: true,
    lastConfirmedModels: preserved,
    lastConfirmedAt: previous?.lastConfirmedAt ?? null,
    lastRefreshError: error,
    lastFailureAt: now,
  };
}

export function isProviderDiscoveryStale(status: ProviderDiscoveryStatus | undefined): boolean {
  return Boolean(status?.stale);
}

export function isDiscoveryInCooldown(
  status: ProviderDiscoveryStatus | undefined,
  now: number = Date.now(),
): boolean {
  if (!status || status.lastFailureAt === null) {
    return false;
  }
  return now - status.lastFailureAt < DISCOVERY_FAILURE_COOLDOWN_MS;
}
