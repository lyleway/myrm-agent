import { fireEvent, screen, waitFor } from '@testing-library/react';
import { expect, vi } from 'vitest';

import type { SearchProviderManifestEntry, SearchProvidersResponse } from '@/services/llm-config';
import type { SearchServiceConfigItem, ValidationResult } from '@/store/config/types';

/**
 * Shared doubles, fixtures and queries for the SearchServiceEditDialog suites.
 *
 * `vi.mock` registrations stay in each suite (they are hoisted per file) and hand back the `*Mock` objects below
 * through an async factory, so a suite and its mocks share one set of doubles. Rendering stays in the suites too:
 * this kit must not import the dialog, or the factories would re-enter it while it is still loading.
 */

export const provider = (
  slug: string,
  name: string,
  overrides: Partial<SearchProviderManifestEntry> = {},
): SearchProviderManifestEntry => ({
  slug,
  name,
  nameZh: name,
  deploymentScope: 'all',
  requiresApiKey: true,
  requiresApiBase: false,
  backendReady: true,
  acceptsNewConfig: true,
  ...overrides,
});

export const MANIFEST: SearchProvidersResponse = {
  providers: [
    provider('tavily', 'Tavily'),
    provider('google_pse', 'Google PSE', { acceptsNewConfig: false }),
    provider('brave', 'Brave Search'),
    provider('exa_ai', 'Exa AI', { backendReady: false }),
    provider('searxng', 'SearXNG', { deploymentScope: 'local', requiresApiKey: false, requiresApiBase: true }),
  ],
  maxChainSize: 5,
};

export const savedConfig = (overrides: Partial<SearchServiceConfigItem> = {}): SearchServiceConfigItem => ({
  id: 'c1',
  name: 'Work',
  enabled: false,
  priority: 1,
  search_service: 'tavily',
  api_key: 'stored-key',
  createdAt: 1,
  ...overrides,
});

export const doubles = {
  fetchSearchProviders: vi.fn<(isLocal: boolean) => Promise<SearchProvidersResponse>>(),
  deployMode: { isLocal: false },
  storedConfigs: [] as SearchServiceConfigItem[],
  onSave: vi.fn(),
  onClose: vi.fn(),
  onValidate: vi.fn<(config: unknown) => Promise<ValidationResult>>(),
};

export const llmConfigOverrides = { fetchSearchProviders: (isLocal: boolean) => doubles.fetchSearchProviders(isLocal) };
export const deployModeMock = { useDeployMode: () => doubles.deployMode };
export const configStoreMock = { default: () => ({ searchServiceConfigs: doubles.storedConfigs }) };

export function resetDoubles() {
  doubles.fetchSearchProviders.mockReset().mockResolvedValue(MANIFEST);
  doubles.onSave.mockReset();
  doubles.onClose.mockReset();
  doubles.onValidate.mockReset();
  doubles.deployMode.isLocal = false;
  doubles.storedConfigs = [];
}

export const dialogProps = (config: SearchServiceConfigItem | null = null, isOpen = true) => ({
  isOpen,
  onClose: doubles.onClose,
  config,
  isCreating: config === null,
  onSave: doubles.onSave,
  onValidate: doubles.onValidate,
});

/** A promise the test settles by hand, to order answers that arrive out of turn. */
export function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (reason: unknown) => void = () => undefined;
  const promise = new Promise<T>((onResolve, onReject) => {
    resolve = onResolve;
    reject = onReject;
  });
  return { promise, resolve, reject };
}

export const providersLoaded = () =>
  waitFor(() => expect(screen.queryByText('searchServiceLoadingProviders')).toBeNull());

export async function openProviderMenu(selectedLabel: string) {
  await providersLoaded();
  fireEvent.click(screen.getByRole('button', { name: selectedLabel }));
}

export const typeKey = (apiKey: string) =>
  fireEvent.change(screen.getByPlaceholderText('apiKeyPlaceholder'), { target: { value: apiKey } });
export const typeName = (name: string) =>
  fireEvent.change(screen.getByPlaceholderText('searchService.configNamePlaceholder'), { target: { value: name } });
export const typeExtraParams = (text: string) =>
  fireEvent.change(screen.getByPlaceholderText('extraParamsPlaceholder'), { target: { value: text } });
export const validate = () => fireEvent.click(screen.getByRole('button', { name: 'searchService.validate' }));
export const save = () => fireEvent.click(screen.getByRole('button', { name: 'common.save' }));
