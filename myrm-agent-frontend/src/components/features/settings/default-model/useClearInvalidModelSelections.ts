import { useEffect, useRef } from 'react';
import type { ProviderDiscoveryStatus } from '@/store/config/providerDiscoveryState';
import { hasUsableProviderAuth, type ProviderConfig, type SingleModelSelection } from '@/store/config/providerTypes';
import useProviderStore from '@/store/useProviderStore';
import { MODEL_SLOTS } from './modelSlots';

/**
 * A saved selection stays usable while its provider exists, is enabled, holds usable auth (active or redacted key,
 * local no-auth, or connected OAuth), and either lists the model or is temporarily in a stale discovery state.
 */
export function isSelectionUsable(
  providers: ProviderConfig[],
  selection: SingleModelSelection | null,
  discoveryStatus?: Readonly<Record<string, ProviderDiscoveryStatus>>,
): boolean {
  if (!selection) {
    return true;
  }
  const provider = providers.find((p) => p.id === selection.providerId);
  if (!provider || !provider.isEnabled) {
    return false;
  }
  if (!hasUsableProviderAuth(provider)) {
    return false;
  }
  if (discoveryStatus?.[provider.id]?.stale) {
    return true;
  }
  return provider.enabledModels.includes(selection.model);
}

/** Once the provider config has loaded, clears each saved model selection that can no longer be used. Runs once. */
export function useClearInvalidModelSelections(isInitialized: boolean): void {
  const hasCleared = useRef(false);

  useEffect(() => {
    if (!isInitialized || hasCleared.current) {
      return;
    }
    const state = useProviderStore.getState();
    for (const { read, write } of Object.values(MODEL_SLOTS)) {
      if (!isSelectionUsable(state.providers, read(state.defaultModelConfig) ?? null, state.discoveryStatus)) {
        write(state)(null);
      }
    }
    hasCleared.current = true;
  }, [isInitialized]);
}
