/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { RetrievalConfigValue } from '@/services/config';

import { DEFAULT_CONFIG } from '../retrieval/defaults';

type RemoteChangeListener = (key: string, value: RetrievalConfigValue) => void;

const manager = vi.hoisted(() => ({
  initialize: vi.fn(),
  get: vi.fn(),
  subscribe: vi.fn(),
}));

vi.mock('@/services/config', () => ({ getConfigSyncManager: () => manager }));
vi.mock('@/services/memory/reindex', () => ({
  getMemoryOrphanEstimate: vi.fn(),
  startMemoryReindex: vi.fn(),
  getMemoryReindexStatus: vi.fn(),
}));

const SAVED: RetrievalConfigValue = {
  embeddingConfig: { provider: 'jina_ai', model: 'jina-embeddings-v3', apiKey: 'jina-key', apiBase: '' },
  embeddingApplied: true,
  embeddingAppliedAt: 1_700_000_000_000,
};

const DEFAULTS = {
  embeddingConfig: DEFAULT_CONFIG.embeddingConfig,
  embeddingApplied: false,
  embeddingAppliedAt: undefined,
};

/** The store remembers at module level that it has loaded, so every test starts from its own copy of it. */
async function freshStore() {
  vi.resetModules();
  return (await import('../useRetrievalStore')).default;
}

/** The listener the store registered for setups saved on another device. */
function remoteChangeListener(): RemoteChangeListener {
  const [key, listener] = manager.subscribe.mock.calls[0] as [string, RemoteChangeListener];
  expect(key).toBe('retrieval');
  return listener;
}

describe('retrieval store: loading the saved setup', () => {
  beforeEach(() => {
    manager.initialize.mockReset().mockResolvedValue(undefined);
    manager.get.mockReset().mockReturnValue(null);
    manager.subscribe.mockReset();
    vi.spyOn(console, 'log').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shows the saved embedding setup, read only after the sync manager has loaded it', async () => {
    let loaded = false;
    manager.initialize.mockImplementation(async () => {
      loaded = true;
    });
    manager.get.mockImplementation((key: string) => (loaded && key === 'retrieval' ? SAVED : null));
    const store = await freshStore();

    await store.getState().initRetrieval();

    expect(store.getState()).toMatchObject({ ...SAVED, isInitialized: true });
  });

  it('keeps the defaults and still becomes ready when nothing was saved', async () => {
    const store = await freshStore();

    await store.getState().initRetrieval();

    expect(store.getState()).toMatchObject({ ...DEFAULTS, isInitialized: true });
  });

  it('falls back to the defaults for a saved row that holds no embedding setup', async () => {
    manager.get.mockReturnValue({});
    const store = await freshStore();

    await store.getState().initRetrieval();

    expect(store.getState()).toMatchObject({ ...DEFAULTS, isInitialized: true });
  });

  it('does not carry the fields of a retired setting from a saved row into the store', async () => {
    manager.get.mockReturnValue({ ...SAVED, rerankerConfig: { provider: 'cohere' }, enableAdvancedRetrieval: true });
    const store = await freshStore();

    await store.getState().initRetrieval();

    expect(store.getState()).toMatchObject(SAVED);
    expect(Object.keys(store.getState())).not.toEqual(
      expect.arrayContaining(['rerankerConfig', 'enableAdvancedRetrieval']),
    );
  });

  it('takes over a setup saved on another device', async () => {
    const store = await freshStore();
    await store.getState().initRetrieval();

    remoteChangeListener()('retrieval', SAVED);

    expect(store.getState()).toMatchObject(SAVED);
  });

  it('returns to the defaults when another device saves a row without an embedding setup', async () => {
    manager.get.mockReturnValue(SAVED);
    const store = await freshStore();
    await store.getState().initRetrieval();

    remoteChangeListener()('retrieval', {});

    expect(store.getState()).toMatchObject(DEFAULTS);
  });

  it('loads and subscribes once however many callers ask it to initialize', async () => {
    const store = await freshStore();

    await store.getState().initRetrieval();
    await store.getState().initRetrieval();

    expect(manager.initialize).toHaveBeenCalledTimes(1);
    expect(manager.subscribe).toHaveBeenCalledTimes(1);
  });

  it('becomes ready with the defaults, without retrying, when the sync manager cannot start', async () => {
    manager.initialize.mockRejectedValue(new Error('database locked'));
    const store = await freshStore();

    await store.getState().initRetrieval();
    await store.getState().initRetrieval();

    expect(store.getState()).toMatchObject({ ...DEFAULTS, isInitialized: true });
    expect(manager.initialize).toHaveBeenCalledTimes(1);
    expect(manager.subscribe).not.toHaveBeenCalled();
    expect(console.error).toHaveBeenCalledWith('[RetrievalStore] Initialization failed:', expect.any(Error));
  });
});
