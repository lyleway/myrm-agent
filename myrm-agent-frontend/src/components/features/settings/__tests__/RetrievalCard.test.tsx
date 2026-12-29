import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const manager = vi.hoisted(() => ({ set: vi.fn() }));

vi.mock('@/services/config', () => ({ getConfigSyncManager: () => manager }));
vi.mock('@/services/memory/reindex', () => ({
  getMemoryOrphanEstimate: vi.fn().mockResolvedValue({ total_memories: 0 }),
  startMemoryReindex: vi.fn(),
  getMemoryReindexStatus: vi.fn(),
}));
vi.mock('@/components/features/memory/settings/MemoryMigrationNotice', () => ({
  default: () => <div data-testid="migration-notice" />,
}));

import type { RetrievalConfig } from '@/store/retrieval/types';
import useRetrievalStore from '@/store/useRetrievalStore';

import RetrievalCard from '../retrieval/RetrievalCard';

const fetchMock = vi.fn();
const reply = (body: { success?: boolean; message?: string }, ok = true) => ({ ok, json: async () => body });
const EMBEDDING_OK = reply({ success: true, message: 'Validation successful (dimension: 1024)' });

/** The JSON body of the n-th request sent to the validation proxy. */
function requestBody(call = 0): Record<string, string | null> {
  const [, init] = fetchMock.mock.calls[call] as [string, RequestInit];
  return JSON.parse(String(init.body));
}

/** Makes the next validation request hang until the test lets it finish. */
function deferredReply() {
  const pending: { finish: (response: ReturnType<typeof reply>) => void } = { finish: () => {} };
  fetchMock.mockReturnValue(new Promise((resolve) => (pending.finish = resolve)));
  return pending;
}

const requestedUrls = () => fetchMock.mock.calls.map(([url]) => url as string);
const applied = (provider: string, model: string, apiKey: string) => ({ provider, model, apiKey, apiBase: '' });

const typeKey = (apiKey: string) => fireEvent.change(screen.getByLabelText('apiKey'), { target: { value: apiKey } });
const enableButton = () => screen.getByRole('button', { name: 'embedding.enable' });

function mountLoaded(state: Partial<RetrievalConfig> = {}) {
  useRetrievalStore.setState({ isInitialized: true, ...state });
  return render(<RetrievalCard />);
}

describe('RetrievalCard', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    manager.set.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    useRetrievalStore.getState().reset();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    useRetrievalStore.setState({ isInitialized: false });
  });

  it('shows a skeleton instead of controls until the store has loaded', () => {
    useRetrievalStore.setState({ isInitialized: false });
    render(<RetrievalCard />);

    expect(screen.getByText('card.title')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'embedding.enable' })).not.toBeInTheDocument();
  });

  it('offers one provider and key with the preset model while semantic search is not enabled', () => {
    mountLoaded();

    expect(screen.getByText('Silicon Flow（硅基流动）')).toBeInTheDocument();
    expect(screen.getByLabelText('apiKey')).toHaveValue('');
    expect(screen.getByText('embedding.notEnabled')).toBeInTheDocument();
    expect(screen.getByText('BAAI/bge-m3')).toBeInTheDocument();
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
  });

  it('enables semantic search with the typed key and the provider preset', async () => {
    fetchMock.mockResolvedValue(EMBEDDING_OK);
    mountLoaded();

    typeKey('sk-typed');
    fireEvent.click(enableButton());

    await waitFor(() => expect(screen.getByText('embedding.enabled')).toBeInTheDocument());
    expect(requestedUrls()).toEqual(['/api/v1/integrations/retrieval/embedding']);
    expect(requestBody()).toMatchObject({ model: 'openai/BAAI/bge-m3', api_key: 'sk-typed', provider: 'siliconflow' });
    expect(screen.getByText('validationMessages.successWithDimension')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'embedding.enable' })).not.toBeInTheDocument();
  });

  it('keeps semantic search off and shows the reason when the provider rejects the key', async () => {
    fetchMock.mockResolvedValue(reply({ success: false, message: 'Validation failed: Invalid API key' }, false));
    mountLoaded();

    typeKey('bad-key');
    fireEvent.click(enableButton());

    await waitFor(() => expect(screen.getByText('validationMessages.failedWithError')).toBeInTheDocument());
    expect(screen.getByText('embedding.notEnabled')).toBeInTheDocument();
    expect(enableButton()).toBeEnabled();
  });

  it('asks for a key instead of calling the provider when none was typed', async () => {
    mountLoaded();

    fireEvent.click(enableButton());

    await waitFor(() => expect(screen.getByText('validationMessages.missingRequiredFields')).toBeInTheDocument());
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('locks the enable button while its request is in flight', async () => {
    const pending = deferredReply();
    mountLoaded();

    typeKey('sk-typed');
    fireEvent.click(enableButton());

    await waitFor(() => expect(enableButton()).toBeDisabled());

    pending.finish(EMBEDDING_OK);
    await waitFor(() => expect(screen.getByText('embedding.enabled')).toBeInTheDocument());
  });

  it('follows the provider picked in the quick setup for the preset and the request', async () => {
    fetchMock.mockResolvedValue(EMBEDDING_OK);
    mountLoaded();

    fireEvent.click(screen.getByText('Silicon Flow（硅基流动）'));
    fireEvent.click(screen.getByText('Cohere'));

    expect(screen.getByText('embed-multilingual-v3.0')).toBeInTheDocument();

    typeKey('cohere-key');
    fireEvent.click(enableButton());

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(requestBody()).toMatchObject({
      model: 'cohere/embed-multilingual-v3.0',
      api_key: 'cohere-key',
      provider: 'cohere',
    });
  });

  it('offers OpenAI in the quick setup with its own embedding model', async () => {
    fetchMock.mockResolvedValue(EMBEDDING_OK);
    mountLoaded();

    fireEvent.click(screen.getByText('Silicon Flow（硅基流动）'));
    fireEvent.click(screen.getByText('OpenAI'));

    expect(screen.getByText('text-embedding-3-small')).toBeInTheDocument();

    typeKey('openai-key');
    fireEvent.click(enableButton());

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(requestBody()).toMatchObject({ model: 'text-embedding-3-small', api_key: 'openai-key', provider: 'openai' });
  });

  it('hides the quick setup once semantic search is enabled, and shows the key that is applied in the advanced setup', () => {
    mountLoaded({
      embeddingConfig: applied('jina_ai', 'jina-embeddings-v3', 'jina-key'),
      embeddingApplied: true,
    });

    expect(screen.queryByLabelText('apiKey')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'embedding.enable' })).not.toBeInTheDocument();
    expect(screen.getByText('embedding.enabled')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'advanced.title' }));

    expect(screen.getByLabelText('apiKey')).toHaveValue('jina-key');
  });

  it('reveals and hides the typed key on request', () => {
    mountLoaded();

    expect(screen.getByLabelText('apiKey')).toHaveAttribute('type', 'password');
    fireEvent.click(screen.getByRole('button', { name: 'showApiKey' }));
    expect(screen.getByLabelText('apiKey')).toHaveAttribute('type', 'text');
    fireEvent.click(screen.getByRole('button', { name: 'hideApiKey' }));
    expect(screen.getByLabelText('apiKey')).toHaveAttribute('type', 'password');
  });

  it('states what is sent to the provider, and nothing else', () => {
    mountLoaded();

    expect(screen.getByText('disclosure.title')).toBeInTheDocument();
    expect(screen.getByText('disclosure.embedding')).toBeInTheDocument();
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
  });

  it('does not claim that fetched web pages are sent to the provider', () => {
    mountLoaded();

    expect(screen.queryByText('disclosure.pageReading')).not.toBeInTheDocument();
  });

  it('keeps the model configuration collapsed until it is opened', () => {
    mountLoaded();

    expect(screen.queryByText('hint.options')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'apply.button' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'advanced.title' }));

    expect(screen.getByText('hint.options')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'apply.button' })).toHaveLength(1);
  });

  it('shows the migration notice under the semantic-search row', () => {
    mountLoaded();

    expect(screen.getByTestId('migration-notice')).toBeInTheDocument();
  });
});
