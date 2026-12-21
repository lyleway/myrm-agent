/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import ModelImportDialog from '../ModelImportDialog';

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));

interface DiscoveryResult {
  models: { id: string; name: string }[];
  source: 'api' | 'models.dev';
  apiError?: string;
}

interface PendingDiscovery {
  providerId: string;
  apiKey?: string;
  resolve: (result: DiscoveryResult) => void;
  reject: (error: Error) => void;
}

const { pending, setCustomModelInfo } = vi.hoisted(() => ({
  pending: [] as PendingDiscovery[],
  setCustomModelInfo: vi.fn(),
}));

// Every discovery stays pending until a test settles it, so each test decides the order in which responses land.
vi.mock('@/services/models-dev', () => ({
  getModelsForProvider: (providerId: string, options?: { apiKey?: string }) =>
    new Promise<DiscoveryResult>((resolve, reject) => {
      pending.push({ providerId, apiKey: options?.apiKey, resolve, reject });
    }),
  searchModels: (models: unknown[]) => models,
  mapToCustomModelInfo: (model: { id: string }) => ({ importedFrom: model.id }),
}));

// The real store syncs every write to the server; what the dialog writes into it is the only contract under test.
vi.mock('@/store/useProviderStore', () => {
  const state = { setCustomModelInfo, customModelInfo: {} };
  return { default: (select: (current: typeof state) => unknown) => select(state) };
});

const onImportModels = vi.fn();
const onOpenChange = vi.fn();

type DialogProps = ComponentProps<typeof ModelImportDialog>;

function dialog(overrides: Partial<DialogProps> = {}) {
  return (
    <ModelImportDialog
      open
      providerId="A"
      providerType="openai-like"
      apiUrl="http://a.test"
      apiKey="key-a"
      existingModels={[]}
      onImportModels={onImportModels}
      onOpenChange={onOpenChange}
      {...overrides}
    />
  );
}

function found(...ids: string[]): DiscoveryResult {
  return { models: ids.map((id) => ({ id, name: id })), source: 'api' };
}

async function respond(index: number, result: DiscoveryResult) {
  await act(async () => {
    pending[index].resolve(result);
  });
}

async function fail(index: number, message: string) {
  await act(async () => {
    pending[index].reject(new Error(message));
  });
}

const importButton = () => screen.getByRole('button', { name: /^import/ });

describe('ModelImportDialog discovery', () => {
  beforeEach(() => {
    pending.length = 0;
    vi.clearAllMocks();
  });

  it('imports the picked models under the provider it was opened for', async () => {
    render(dialog());
    expect(screen.getByText('loading')).toBeInTheDocument();

    await respond(0, found('a-1', 'a-2'));
    expect(importButton()).toBeDisabled();
    fireEvent.click(screen.getByText('a-2'));
    fireEvent.click(importButton());

    expect(onImportModels).toHaveBeenCalledWith(['a-2']);
    expect(setCustomModelInfo).toHaveBeenCalledWith({ 'A/a-2': { importedFrom: 'a-2' } });
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it('lists only the provider it was last opened for when an earlier response lands late', async () => {
    const view = render(dialog());
    view.rerender(dialog({ open: false }));
    view.rerender(dialog({ providerId: 'B', apiUrl: 'http://b.test' }));
    expect(pending.map((request) => request.providerId)).toEqual(['A', 'B']);

    // A's slow answer arrives while B is still loading: it must neither end B's loading state nor show A's models.
    await respond(0, found('a-model'));
    expect(screen.getByText('loading')).toBeInTheDocument();
    expect(screen.queryByText('a-model')).not.toBeInTheDocument();

    await respond(1, found('b-model'));
    expect(screen.getByText('b-model')).toBeInTheDocument();
    expect(screen.queryByText('a-model')).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('b-model'));
    fireEvent.click(importButton());
    expect(onImportModels).toHaveBeenCalledWith(['b-model']);
    expect(setCustomModelInfo).toHaveBeenCalledWith({ 'B/b-model': { importedFrom: 'b-model' } });
  });

  it('keeps the answer to the current credentials when the answer to the old ones lands after it', async () => {
    const view = render(dialog({ apiKey: 'old-key' }));
    view.rerender(dialog({ apiKey: 'new-key' }));
    expect(pending.map((request) => request.apiKey)).toEqual(['old-key', 'new-key']);

    await respond(1, found('authorized-model'));
    await respond(0, {
      models: [{ id: 'catalog-model', name: 'catalog-model' }],
      source: 'models.dev',
      apiError: 'invalid key',
    });

    expect(screen.getByText('authorized-model')).toBeInTheDocument();
    expect(screen.queryByText('catalog-model')).not.toBeInTheDocument();
    expect(screen.queryByText('modelsDevFallbackHint')).not.toBeInTheDocument();
  });

  it('does not report the failure of a request the dialog no longer waits for', async () => {
    const view = render(dialog());
    view.rerender(dialog({ open: false }));
    view.rerender(dialog({ providerId: 'B', apiUrl: 'http://b.test' }));

    await fail(0, 'A is unreachable');
    expect(screen.queryByText('A is unreachable')).not.toBeInTheDocument();
    expect(screen.getByText('loading')).toBeInTheDocument();

    await respond(1, found('b-model'));
    expect(screen.getByText('b-model')).toBeInTheDocument();
    expect(screen.queryByText('A is unreachable')).not.toBeInTheDocument();
  });

  it('shows a failed load without the previous provider models or fallback notice', async () => {
    const view = render(dialog());
    await respond(0, { models: [{ id: 'a-model', name: 'a-model' }], source: 'models.dev' });
    expect(screen.getByText('modelsDevFallbackHint')).toBeInTheDocument();

    view.rerender(dialog({ open: false }));
    view.rerender(dialog({ providerId: 'B', apiUrl: 'http://b.test' }));
    await fail(1, 'B is unreachable');

    expect(screen.getByText('B is unreachable')).toBeInTheDocument();
    expect(screen.queryByText('modelsDevFallbackHint')).not.toBeInTheDocument();
    expect(screen.queryByText('a-model')).not.toBeInTheDocument();
  });
});
