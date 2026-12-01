import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { SearchServiceConfigItem, ValidationResult } from '@/store/config/types';

import SearchServiceCard from '../SearchServiceCard';

const SERVER_SENTENCE = 'Search provider rejected the credentials';

const SAVED_BRAVE: SearchServiceConfigItem = {
  id: 'c1',
  name: 'Brave',
  enabled: false,
  priority: 1,
  search_service: 'brave',
  api_key: 'stored-key',
  createdAt: 1,
};

const onEnable = vi.fn();
const onValidate = vi.fn<(config: unknown) => Promise<ValidationResult>>();

function enableWith(result: ValidationResult) {
  onValidate.mockResolvedValue(result);
  render(
    <SearchServiceCard
      config={SAVED_BRAVE}
      onEdit={vi.fn()}
      onDelete={vi.fn()}
      onEnable={onEnable}
      onValidate={onValidate}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'searchService.enable' }));
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('SearchServiceCard enabling a configuration whose verification failed', () => {
  it('says the provider rejected the key in the interface language, not with the server sentence', async () => {
    enableWith({ success: false, message: SERVER_SENTENCE, retriable: false, businessCode: '52004' });

    expect(await screen.findByText('searchServiceCredentialsRejected')).toBeInTheDocument();
    expect(screen.queryByText(SERVER_SENTENCE)).toBeNull();
  });

  it('still enables a configuration whose key was rejected, as the edit dialog still saves one', async () => {
    enableWith({ success: false, message: SERVER_SENTENCE, retriable: false, businessCode: '52004' });

    await waitFor(() => expect(onEnable).toHaveBeenCalledTimes(1));
  });

  it('shows the server message for a failure the provider did not cause by refusing the key', async () => {
    enableWith({ success: false, message: 'Search probe returned no results', retriable: true, businessCode: '52001' });

    expect(await screen.findByText('Search probe returned no results')).toBeInTheDocument();
    expect(screen.queryByText('searchServiceCredentialsRejected')).toBeNull();
    await waitFor(() => expect(onEnable).toHaveBeenCalledTimes(1));
  });

  it('names a failure generically when the server gave no message, and does not enable on a hard failure', async () => {
    enableWith({ success: false, retriable: false });

    expect(await screen.findByText('searchServiceValidationFailed')).toBeInTheDocument();
    expect(onEnable).not.toHaveBeenCalled();
  });
});
