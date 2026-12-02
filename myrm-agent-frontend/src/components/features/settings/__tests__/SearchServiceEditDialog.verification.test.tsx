import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { TooltipProvider } from '@/components/primitives/tooltip';
import type { SearchServiceConfigItem, ValidationResult } from '@/store/config/types';

import SearchServiceEditDialog from '../SearchServiceEditDialog';
import {
  dialogProps,
  doubles,
  openProviderMenu,
  providersLoaded,
  resetDoubles,
  save,
  savedConfig,
  typeKey,
  validate,
} from './searchServiceDialogTestKit';

vi.mock('@/services/llm-config', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/llm-config')>()),
  ...(await import('./searchServiceDialogTestKit')).llmConfigOverrides,
}));
vi.mock('@/hooks/shared/useDeployMode', async () => (await import('./searchServiceDialogTestKit')).deployModeMock);
vi.mock('@/store/useConfigStore', async () => (await import('./searchServiceDialogTestKit')).configStoreMock);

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

const SAVED_GOOGLE_PSE = savedConfig({ name: 'Old Google setup', enabled: true, search_service: 'google_pse' });

const mount = (config: SearchServiceConfigItem | null = null) =>
  render(
    <TooltipProvider>
      <SearchServiceEditDialog {...dialogProps(config)} />
    </TooltipProvider>,
  );

beforeEach(resetDoubles);
afterEach(cleanup);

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
    doubles.fetchSearchProviders.mockRejectedValue(new Error('offline'));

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
    doubles.onValidate.mockResolvedValue(KEY_REJECTED);

    mount();
    await providersLoaded();
    typeKey('sk-wrong');
    validate();

    expect(await screen.findByText('searchServiceCredentialsRejected')).toBeInTheDocument();
    expect(screen.queryByText(SERVER_SENTENCE)).toBeNull();
  });

  it('still shows the server message for any other failure', async () => {
    doubles.onValidate.mockResolvedValue(NO_RESULTS);

    mount();
    await providersLoaded();
    typeKey('sk-live');
    validate();

    expect(await screen.findByText(NO_RESULTS.message as string)).toBeInTheDocument();
    expect(screen.queryByText('searchServiceCredentialsRejected')).toBeNull();
  });

  it('still lets the configuration be saved after the key was rejected', async () => {
    doubles.onValidate.mockResolvedValue(KEY_REJECTED);

    mount();
    await providersLoaded();
    typeKey('sk-wrong');
    save();

    await waitFor(() => expect(doubles.onSave).toHaveBeenCalledTimes(1));
    expect(doubles.onSave).toHaveBeenCalledWith(
      expect.objectContaining({ search_service: 'tavily', api_key: 'sk-wrong' }),
    );
    expect(screen.getByText('searchServiceCredentialsRejected')).toBeInTheDocument();
  });

  it('lets the same configuration be saved after any failure that only says the provider is busy', async () => {
    doubles.onValidate.mockResolvedValue({ success: false, message: 'Rate limit reached', retriable: false });

    mount();
    await providersLoaded();
    typeKey('sk-busy');
    save();

    await waitFor(() => expect(doubles.onSave).toHaveBeenCalledTimes(1));
    expect(screen.getByText('Rate limit reached')).toBeInTheDocument();
  });
});
