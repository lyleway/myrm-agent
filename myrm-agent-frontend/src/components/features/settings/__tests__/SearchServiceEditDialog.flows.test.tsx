import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { TooltipProvider } from '@/components/primitives/tooltip';
import type { SearchServiceConfigItem } from '@/store/config/types';

import SearchServiceEditDialog from '../SearchServiceEditDialog';
import {
  dialogProps,
  doubles,
  providersLoaded,
  resetDoubles,
  save,
  savedConfig,
  typeExtraParams,
  typeKey,
  typeName,
  validate,
} from './searchServiceDialogTestKit';

vi.mock('@/services/llm-config', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/llm-config')>()),
  ...(await import('./searchServiceDialogTestKit')).llmConfigOverrides,
}));
vi.mock('@/hooks/shared/useDeployMode', async () => (await import('./searchServiceDialogTestKit')).deployModeMock);
vi.mock('@/store/useConfigStore', async () => (await import('./searchServiceDialogTestKit')).configStoreMock);

const mount = (config: SearchServiceConfigItem | null = null) =>
  render(
    <TooltipProvider>
      <SearchServiceEditDialog {...dialogProps(config)} />
    </TooltipProvider>,
  );

const HARD_FAILURE = { success: false, message: 'Invalid request', retriable: false };

beforeEach(resetDoubles);
afterEach(cleanup);

describe('SearchServiceEditDialog verifying', () => {
  it('confirms a verified configuration with the latency the check measured', async () => {
    doubles.onValidate.mockResolvedValue({ success: true, latency: 42 });

    mount();
    await providersLoaded();
    typeKey('sk-live');
    validate();

    expect(await screen.findByText('validationSuccess (42ms)')).toBeInTheDocument();
    expect(doubles.onValidate).toHaveBeenCalledWith({
      search_service: 'tavily',
      api_key: 'sk-live',
      api_base: null,
      extra_params: null,
    });
  });

  it('reports a check that could not run, whatever was thrown', async () => {
    mount();
    await providersLoaded();
    typeKey('sk-live');

    doubles.onValidate.mockRejectedValueOnce(new Error('network down'));
    validate();
    expect(await screen.findByText('network down')).toBeInTheDocument();

    doubles.onValidate.mockRejectedValueOnce('plain failure');
    validate();
    expect(await screen.findByText('plain failure')).toBeInTheDocument();
    expect(screen.queryByText('network down')).toBeNull();
  });

  it('sends the extra parameters as the object they spell and holds back text that is not JSON', async () => {
    doubles.onValidate.mockResolvedValue({ success: true });

    mount();
    await providersLoaded();
    typeKey('sk-live');

    typeExtraParams('{not json');
    validate();
    expect(await screen.findByText('jsonFormatError')).toBeInTheDocument();
    save();
    expect(doubles.onValidate).not.toHaveBeenCalled();
    expect(doubles.onSave).not.toHaveBeenCalled();

    typeExtraParams('{"topic":"news"}');
    validate();
    await waitFor(() =>
      expect(doubles.onValidate).toHaveBeenCalledWith(expect.objectContaining({ extra_params: { topic: 'news' } })),
    );
    expect(screen.queryByText('jsonFormatError')).toBeNull();
  });
});

describe('SearchServiceEditDialog saving', () => {
  it('saves what was typed, trimmed, once the check has passed', async () => {
    doubles.onValidate.mockResolvedValue({ success: true, latency: 55 });

    mount();
    await providersLoaded();
    typeName('  My Tavily  ');
    typeKey('sk-live');
    typeExtraParams('{"topic":"news"}');
    save();

    await waitFor(() => expect(doubles.onSave).toHaveBeenCalledTimes(1));
    expect(doubles.onSave).toHaveBeenCalledWith({
      id: '',
      name: 'My Tavily',
      enabled: false,
      priority: 1,
      search_service: 'tavily',
      api_key: 'sk-live',
      api_base: null,
      extra_params: { topic: 'news' },
      latency: 55,
      createdAt: expect.any(Number),
    });
    expect(screen.getByText('validationSuccess (55ms)')).toBeInTheDocument();
  });

  it('keeps the configuration from being saved when the provider fails it hard, and says why', async () => {
    doubles.onValidate.mockResolvedValue(HARD_FAILURE);

    mount();
    await providersLoaded();
    typeKey('sk-live');
    save();

    expect(await screen.findByText('Invalid request')).toBeInTheDocument();
    expect(doubles.onSave).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole('button', { name: 'common.save' })).toBeEnabled());
  });

  it('shows no stray zero beside the success message when the check reports a latency of zero', async () => {
    doubles.onValidate.mockResolvedValue({ success: true, latency: 0 });

    mount();
    await providersLoaded();
    typeKey('sk-live');
    save();

    await waitFor(() => expect(doubles.onSave).toHaveBeenCalledTimes(1));
    expect(screen.getByText('validationSuccess')).toBeInTheDocument();
  });

  it.each([
    ['an Error', new Error('timeout'), 'timeout'],
    ['a plain value', 'plain failure', 'plain failure'],
  ])('saves nothing and shows the message when the check could not run and threw %s', async (_kind, thrown, shown) => {
    doubles.onValidate.mockRejectedValue(thrown);

    mount();
    await providersLoaded();
    typeKey('sk-live');
    save();

    expect(await screen.findByText(shown)).toBeInTheDocument();
    expect(doubles.onSave).not.toHaveBeenCalled();
    expect(screen.queryByText(/validationSuccess/)).toBeNull();
  });
});

describe('SearchServiceEditDialog rules between configurations', () => {
  it('refuses a name another configuration already has until the name is changed', async () => {
    doubles.storedConfigs = [savedConfig({ id: 'x', name: 'Work', priority: 2, search_service: 'brave' })];

    mount();
    await providersLoaded();
    typeName('work ');
    typeKey('sk-live');
    validate();

    expect(await screen.findByText('searchService.configNameDuplicate')).toBeInTheDocument();
    expect(doubles.onValidate).not.toHaveBeenCalled();

    typeName('Home');
    expect(screen.queryByText('searchService.configNameDuplicate')).toBeNull();
  });

  it('refuses the priority another enabled configuration holds, and saves once another is picked', async () => {
    doubles.storedConfigs = [
      savedConfig({ id: 'y', name: 'Other', enabled: true, priority: 1, search_service: 'brave' }),
    ];
    doubles.onValidate.mockResolvedValue({ success: true });

    mount(savedConfig({ enabled: true, priority: 1 }));
    await providersLoaded();
    save();

    expect(await screen.findByText('duplicatePriorityError')).toBeInTheDocument();
    expect(doubles.onValidate).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'searchServicePriorityOption' }));
    fireEvent.click(screen.getAllByRole('button', { name: 'searchServicePriorityOption' })[2]);
    expect(screen.queryByText('duplicatePriorityError')).toBeNull();

    save();
    await waitFor(() => expect(doubles.onSave).toHaveBeenCalledTimes(1));
    expect(doubles.onSave).toHaveBeenCalledWith(expect.objectContaining({ id: 'c1', enabled: true, priority: 2 }));
  });
});
