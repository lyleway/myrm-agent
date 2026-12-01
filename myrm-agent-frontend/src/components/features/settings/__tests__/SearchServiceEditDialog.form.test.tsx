import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { TooltipProvider } from '@/components/primitives/tooltip';
import { buildSearxngExtraParams } from '@/lib/search/searxngPresets';
import type { SearchProvidersResponse } from '@/services/llm-config';
import type { SearchServiceConfigItem } from '@/store/config/types';

import SearchServiceEditDialog from '../SearchServiceEditDialog';
import {
  deferred,
  dialogProps,
  doubles,
  MANIFEST,
  openProviderMenu,
  provider,
  providersLoaded,
  resetDoubles,
  save,
  savedConfig,
  typeExtraParams,
  typeKey,
  validate,
} from './searchServiceDialogTestKit';

vi.mock('@/services/llm-config', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/llm-config')>()),
  ...(await import('./searchServiceDialogTestKit')).llmConfigOverrides,
}));
vi.mock('@/hooks/shared/useDeployMode', async () => (await import('./searchServiceDialogTestKit')).deployModeMock);
vi.mock('@/store/useConfigStore', async () => (await import('./searchServiceDialogTestKit')).configStoreMock);

const ui = (config: SearchServiceConfigItem | null = null, isOpen = true) => (
  <TooltipProvider>
    <SearchServiceEditDialog {...dialogProps(config, isOpen)} />
  </TooltipProvider>
);
const mount = (config: SearchServiceConfigItem | null = null, isOpen = true) => render(ui(config, isOpen));

const BASE_URL_PLACEHOLDER = 'http://127.0.0.1:8081';

beforeEach(resetDoubles);
afterEach(cleanup);

describe('SearchServiceEditDialog opening', () => {
  it('renders nothing and asks for no providers while it is closed', () => {
    const { container } = mount(null, false);

    expect(container).toBeEmptyDOMElement();
    expect(doubles.fetchSearchProviders).not.toHaveBeenCalled();
  });

  it('fills the form from the configuration being edited and lists the enabled chain beside it', async () => {
    doubles.storedConfigs = [
      savedConfig({ id: 'z', name: 'Primary', enabled: true, priority: 1, search_service: 'brave' }),
    ];

    mount(savedConfig({ name: 'Work', extra_params: { topic: 'news' }, priority: 2 }));
    await providersLoaded();

    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('searchService.editConfig');
    expect(screen.getByPlaceholderText('searchService.configNamePlaceholder')).toHaveValue('Work');
    expect(screen.getByPlaceholderText('apiKeyPlaceholder')).toHaveValue('stored-key');
    expect(screen.getByPlaceholderText('extraParamsPlaceholder')).toHaveValue(
      JSON.stringify({ topic: 'news' }, null, 2),
    );
    expect(screen.getByText('currentEnabledConfigs')).toBeInTheDocument();
    expect(screen.getByText('• searchServicePriorityOption: Primary')).toBeInTheDocument();
  });

  it('lists the enabled chain in priority order, whatever order it is stored in', async () => {
    doubles.storedConfigs = [
      savedConfig({ id: 'b', name: 'Second', enabled: true, priority: 2, search_service: 'brave' }),
      savedConfig({ id: 'a', name: null, enabled: true, priority: 1, search_service: 'tavily' }),
    ];

    mount();
    await providersLoaded();

    expect(screen.getAllByText(/^• searchServicePriorityOption:/).map((line) => line.textContent)).toEqual([
      '• searchServicePriorityOption: tavily',
      '• searchServicePriorityOption: Second',
    ]);
  });

  it('proposes the next free priority for a new configuration', async () => {
    doubles.storedConfigs = [savedConfig({ id: 'z', enabled: true, priority: 1, search_service: 'brave' })];
    doubles.onValidate.mockResolvedValue({ success: true });

    mount();
    await providersLoaded();
    typeKey('sk-live');
    save();

    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('searchService.addConfig');
    await waitFor(() => expect(doubles.onSave).toHaveBeenCalledWith(expect.objectContaining({ priority: 2 })));
  });

  it('closes from the backdrop, the close button and cancel', async () => {
    mount();
    await providersLoaded();

    fireEvent.click(screen.getByRole('presentation'));
    fireEvent.click(screen.getByRole('heading', { level: 2 }).nextElementSibling as HTMLElement);
    fireEvent.click(screen.getByRole('button', { name: 'common.cancel' }));

    expect(doubles.onClose).toHaveBeenCalledTimes(3);
  });
});

describe('SearchServiceEditDialog provider choice', () => {
  it('drops what was typed for the old provider, errors included, when another is chosen', async () => {
    mount();
    await providersLoaded();
    typeKey('sk-old');
    typeExtraParams('{bad');
    validate();
    expect(await screen.findByText('jsonFormatError')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Tavily' }));
    fireEvent.click(screen.getByRole('button', { name: 'Brave Search' }));

    expect(screen.getByPlaceholderText('apiKeyPlaceholder')).toHaveValue('');
    expect(screen.getByPlaceholderText('extraParamsPlaceholder')).toHaveValue('');
    expect(screen.queryByText('jsonFormatError')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Tavily' })).toBeNull();
  });

  it('cannot choose a provider the server has not marked ready, and says so', async () => {
    mount();
    await openProviderMenu('Tavily');

    const notReady = screen.getByRole('button', { name: /Exa AI/ });
    expect(notReady).toBeDisabled();
    expect(notReady).toHaveTextContent('searchServiceProviderNotReady');
  });

  it('offers verify and save once the server marks the provider ready', async () => {
    mount();
    await providersLoaded();
    typeKey('sk-live');

    expect(screen.getByRole('button', { name: 'searchService.validate' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'common.save' })).toBeEnabled();
  });

  it('keeps verify and save off while the server answer carries no readiness flag the page can read', async () => {
    const snakeCasePayload = {
      providers: [
        {
          slug: 'tavily',
          name: 'Tavily',
          name_zh: 'Tavily',
          deployment_scope: 'all',
          requires_api_key: true,
          requires_api_base: false,
          backend_ready: true,
          accepts_new_config: true,
        },
      ],
      max_chain_size: 5,
    };
    doubles.fetchSearchProviders.mockResolvedValue(snakeCasePayload as unknown as SearchProvidersResponse);

    mount();
    await providersLoaded();
    typeKey('sk-live');

    expect(screen.getByRole('button', { name: 'searchService.validate' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'common.save' })).toBeDisabled();
  });
});

describe('SearchServiceEditDialog provider list loading', () => {
  const tavilyOnly: SearchProvidersResponse = { providers: [provider('tavily', 'Tavily')], maxChainSize: 5 };

  /** Opens the dialog, closes it and opens it again, so the first provider request is superseded while pending. */
  function reopenWithFirstRequestPending(first: Promise<SearchProvidersResponse>, second: SearchProvidersResponse) {
    doubles.fetchSearchProviders.mockReturnValueOnce(first).mockResolvedValueOnce(second);
    const view = mount();
    view.rerender(ui(null, false));
    view.rerender(ui());
  }

  it('ignores a provider list that answers after the dialog was closed and reopened', async () => {
    const first = deferred<SearchProvidersResponse>();
    reopenWithFirstRequestPending(first.promise, tavilyOnly);
    await providersLoaded();

    await act(async () => first.resolve(MANIFEST));

    fireEvent.click(screen.getByRole('button', { name: 'Tavily' }));
    expect(screen.queryByRole('button', { name: 'Brave Search' })).toBeNull();
  });

  it('keeps the list it has when the superseded request fails afterwards', async () => {
    const first = deferred<SearchProvidersResponse>();
    reopenWithFirstRequestPending(first.promise, tavilyOnly);
    await providersLoaded();

    await act(async () => first.reject(new Error('late failure')));

    fireEvent.click(screen.getByRole('button', { name: 'Tavily' }));
    expect(screen.queryByRole('button', { name: 'Perplexity' })).toBeNull();
  });

  it('keeps showing that providers are loading until the newest request answers', async () => {
    const first = deferred<SearchProvidersResponse>();
    const second = deferred<SearchProvidersResponse>();
    doubles.fetchSearchProviders.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    const view = mount();
    view.rerender(ui(null, false));
    view.rerender(ui());

    await act(async () => first.resolve(MANIFEST));
    expect(screen.getByText('searchServiceLoadingProviders')).toBeInTheDocument();

    await act(async () => second.resolve(tavilyOnly));
    await providersLoaded();
  });
});

describe('SearchServiceEditDialog SearXNG', () => {
  it('opens a saved SearXNG configuration on its region preset', async () => {
    doubles.deployMode.isLocal = true;

    mount(
      savedConfig({
        name: null,
        search_service: 'searxng',
        api_key: null,
        api_base: 'http://searx.local:9000',
        extra_params: buildSearxngExtraParams('academic'),
      }),
    );
    await providersLoaded();

    expect(screen.getByRole('button', { name: 'searchService.searxngPresetAcademic' })).toBeInTheDocument();
    expect(screen.getByPlaceholderText(BASE_URL_PLACEHOLDER)).toHaveValue('http://searx.local:9000');
    expect(screen.getByPlaceholderText('searchService.configNamePlaceholder')).toHaveValue('');
  });

  it('on a local install starts with SearXNG at its local address, sends the region preset and saves even when the check fails', async () => {
    doubles.deployMode.isLocal = true;
    doubles.onValidate.mockResolvedValue({ success: false, message: 'SearXNG is down', retriable: false });

    mount();
    await providersLoaded();
    expect(screen.queryByText('searxngSandboxWarning')).toBeNull();
    const baseUrl = screen.getByPlaceholderText(BASE_URL_PLACEHOLDER);
    expect(baseUrl).toHaveValue(BASE_URL_PLACEHOLDER);

    fireEvent.change(baseUrl, { target: { value: 'http://searx.local:9000' } });
    fireEvent.click(screen.getByRole('button', { name: 'searchService.searxngPresetGlobal' }));
    fireEvent.click(screen.getByRole('button', { name: 'searchService.searxngPresetChina' }));
    validate();

    const china = buildSearxngExtraParams('china');
    await waitFor(() =>
      expect(doubles.onValidate).toHaveBeenCalledWith({
        search_service: 'searxng',
        api_key: null,
        api_base: 'http://searx.local:9000',
        extra_params: china,
      }),
    );

    save();
    await waitFor(() => expect(doubles.onSave).toHaveBeenCalledTimes(1));
    expect(doubles.onSave).toHaveBeenCalledWith(
      expect.objectContaining({ search_service: 'searxng', api_base: 'http://searx.local:9000', extra_params: china }),
    );
    expect(screen.getByText('SearXNG is down')).toBeInTheDocument();
  });

  it('names the free local SearXNG in the built-in list when the provider manifest cannot be loaded', async () => {
    doubles.deployMode.isLocal = true;
    doubles.fetchSearchProviders.mockRejectedValue(new Error('offline'));

    mount();
    await providersLoaded();

    expect(screen.getByRole('button', { name: 'searxngFreeLocal' })).toBeInTheDocument();
  });

  it('on a hosted install warns that the sandbox cannot reach a local SearXNG, and prefills its address when chosen', async () => {
    mount();
    await openProviderMenu('Tavily');
    expect(screen.queryByText('searxngSandboxWarning')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'SearXNG' }));

    expect(screen.getByText('searxngSandboxWarning')).toBeInTheDocument();
    expect(screen.getByPlaceholderText(BASE_URL_PLACEHOLDER)).toHaveValue(BASE_URL_PLACEHOLDER);
  });
});
