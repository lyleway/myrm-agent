import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const providersApi = vi.hoisted(() => ({ fetchSearchProviders: vi.fn() }));

vi.mock('@/services/llm-config', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/llm-config')>()),
  fetchSearchProviders: providersApi.fetchSearchProviders,
}));
vi.mock('@/hooks/shared/useDeployMode', () => ({ useDeployMode: () => ({ isLocal: false }) }));

const storedConfigs = vi.hoisted(() => ({ searchServiceConfigs: [] as never[] }));
vi.mock('@/store/useConfigStore', () => ({ default: () => storedConfigs }));

import { TooltipProvider } from '@/components/primitives/tooltip';
import type { SearchProviderManifestEntry } from '@/services/llm-config';
import type { SearchServiceConfigItem, ValidationResult } from '@/store/config/types';

import SearchServiceEditDialog from '../SearchServiceEditDialog';

const provider = (slug: string, name: string, acceptsNewConfig = true): SearchProviderManifestEntry => ({
  slug,
  name,
  nameZh: name,
  deploymentScope: 'all',
  requiresApiKey: true,
  requiresApiBase: false,
  backendReady: true,
  acceptsNewConfig,
});

const MANIFEST = {
  providers: [
    provider('tavily', 'Tavily'),
    provider('google_pse', 'Google PSE', false),
    provider('brave', 'Brave Search'),
  ],
  maxChainSize: 5,
};

const SERVER_SENTENCE = 'Search provider rejected the credentials';
const KEY_REJECTED: ValidationResult = {
  success: false,
  message: SERVER_SENTENCE,
  retriable: true,
  businessCode: '52004',
};
const NO_RESULTS: ValidationResult = {
  success: false,
  message: 'Search probe returned no results',
  retriable: true,
  businessCode: '52003',
};

const SAVED_GOOGLE_PSE: SearchServiceConfigItem = {
  id: 'c1',
  name: 'Old Google setup',
  enabled: true,
  priority: 1,
  search_service: 'google_pse',
  api_key: 'stored-key',
  createdAt: 1,
};

const onSave = vi.fn();
const onValidate = vi.fn<(config: unknown) => Promise<ValidationResult>>();

function mount(config: SearchServiceConfigItem | null = null) {
  render(
    <TooltipProvider>
      <SearchServiceEditDialog
        isOpen
        onClose={vi.fn()}
        config={config}
        isCreating={config === null}
        onSave={onSave}
        onValidate={onValidate}
      />
    </TooltipProvider>,
  );
}

const providersLoaded = () => waitFor(() => expect(screen.queryByText('searchServiceLoadingProviders')).toBeNull());

async function openProviderMenu(selectedLabel: string) {
  await providersLoaded();
  fireEvent.click(screen.getByRole('button', { name: selectedLabel }));
}

const typeKey = (apiKey: string) =>
  fireEvent.change(screen.getByPlaceholderText('apiKeyPlaceholder'), { target: { value: apiKey } });
const validate = () => fireEvent.click(screen.getByRole('button', { name: 'searchService.validate' }));

beforeEach(() => {
  providersApi.fetchSearchProviders.mockResolvedValue(MANIFEST);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('SearchServiceEditDialog provider list', () => {
  it('leaves out a provider that takes no new configuration when one is created', async () => {
    mount();
    await openProviderMenu('Tavily');

    expect(screen.getByRole('button', { name: 'Brave Search' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Google PSE' })).toBeNull();
  });

  it('keeps the provider an existing configuration already uses', async () => {
    mount(SAVED_GOOGLE_PSE);
    await openProviderMenu('Google PSE');

    expect(screen.getAllByRole('button', { name: 'Google PSE' })).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Tavily' })).toBeInTheDocument();
  });

  it('applies the same rule to the built-in list shown when the provider manifest cannot be loaded', async () => {
    providersApi.fetchSearchProviders.mockRejectedValue(new Error('offline'));

    mount();
    await openProviderMenu('Tavily');
    expect(screen.queryByRole('button', { name: 'Google PSE' })).toBeNull();

    cleanup();
    mount(SAVED_GOOGLE_PSE);
    await openProviderMenu('Google PSE');
    expect(screen.getAllByRole('button', { name: 'Google PSE' })).toHaveLength(2);
  });
});

describe('SearchServiceEditDialog verification failure', () => {
  it('says the provider rejected the key in the interface language, not with the server sentence', async () => {
    onValidate.mockResolvedValue(KEY_REJECTED);

    mount();
    await providersLoaded();
    typeKey('sk-wrong');
    validate();

    expect(await screen.findByText('searchServiceCredentialsRejected')).toBeInTheDocument();
    expect(screen.queryByText(SERVER_SENTENCE)).toBeNull();
  });

  it('still shows the server message for any other failure', async () => {
    onValidate.mockResolvedValue(NO_RESULTS);

    mount();
    await providersLoaded();
    typeKey('sk-live');
    validate();

    expect(await screen.findByText(NO_RESULTS.message as string)).toBeInTheDocument();
    expect(screen.queryByText('searchServiceCredentialsRejected')).toBeNull();
  });

  it('still lets the configuration be saved after the key was rejected', async () => {
    onValidate.mockResolvedValue(KEY_REJECTED);

    mount();
    await providersLoaded();
    typeKey('sk-wrong');
    fireEvent.click(screen.getByRole('button', { name: 'common.save' }));

    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ search_service: 'tavily', api_key: 'sk-wrong' }));
    expect(screen.getByText('searchServiceCredentialsRejected')).toBeInTheDocument();
  });
});
