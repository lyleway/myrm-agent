/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderToString } from 'react-dom/server';

const stableT = (key: string) => key;

const mocks = vi.hoisted(() => ({
  stored: null as unknown,
  /** Whether the manager has read the saved settings yet; `get` answers nothing before that. */
  loaded: true,
  /** What `ensureKeyLoaded` answers; a pending promise models a slow first read. */
  known: undefined as Promise<boolean> | undefined,
  set: vi.fn(),
}));

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
  useLocale: () => 'en',
}));
vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => ({
    get: (key: string) => (key === 'backupSync' && mocks.loaded ? mocks.stored : null),
    ensureKeyLoaded: (key: string) =>
      key === 'backupSync' ? (mocks.known ?? Promise.resolve(true)) : Promise.resolve(false),
    set: mocks.set,
  }),
}));
vi.mock('../remote-backup/remoteBackupApi', () => ({
  fetchAutoStatus: async () => null,
  listBackups: async () => [],
  checkConnection: async () => true,
  runBackup: async () => ({ success: true }),
  restoreBackup: async () => ({ success: true, restoredCount: 0 }),
  deleteBackup: async () => true,
  errorCodeKey: (code: string) => code,
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import RemoteBackupSection from '../RemoteBackupSection';
import { DEFAULT_CONFIG } from '../remote-backup/remoteBackupConfig';
import { useRemoteBackup } from '../remote-backup/useRemoteBackup';

const SAVED = {
  ...DEFAULT_CONFIG,
  enabled: true,
  deviceName: 'laptop',
  maxBackups: 20,
  webdav: { host: 'https://dav.example.com', username: 'me', password: 'secret', path: '/mine' },
};

describe('RemoteBackupSection saved settings', () => {
  beforeEach(() => {
    mocks.stored = SAVED;
    mocks.loaded = true;
    mocks.known = undefined;
    mocks.set.mockClear();
  });

  it('renders nothing until the manager has the saved settings, then shows them switched on', async () => {
    let known: (value: boolean) => void = () => {};
    mocks.known = new Promise<boolean>((resolve) => (known = resolve));
    mocks.loaded = false;
    render(<RemoteBackupSection />);

    expect(screen.queryByRole('switch')).toBeNull();

    await act(async () => {
      mocks.loaded = true;
      known(true);
    });

    expect(await screen.findByRole('switch', { name: 'enabled' })).toBeChecked();
    expect(screen.getByLabelText('webdavHost')).toHaveValue('https://dav.example.com');
  });

  it('keeps the saved connection an edit did not touch', async () => {
    render(<RemoteBackupSection />);

    await userEvent.type(await screen.findByLabelText('webdavHost'), '/dav');
    await userEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(mocks.set).toHaveBeenCalledTimes(1);
    expect(mocks.set).toHaveBeenCalledWith(
      'backupSync',
      expect.objectContaining({
        enabled: true,
        deviceName: 'laptop',
        maxBackups: 20,
        webdav: { host: 'https://dav.example.com/dav', username: 'me', password: 'secret', path: '/mine' },
      }),
    );
  });

  it('starts from the defaults, switched off, when nothing is saved', async () => {
    mocks.stored = null;
    render(<RemoteBackupSection />);

    expect(await screen.findByRole('switch', { name: 'enabled' })).not.toBeChecked();
  });

  it('renders nothing, and saves nothing, when the manager could not read the saved settings', async () => {
    mocks.known = Promise.resolve(false);
    render(<RemoteBackupSection />);
    await act(async () => {
      await Promise.resolve();
    });

    expect(screen.queryByRole('switch')).toBeNull();
    expect(mocks.set).not.toHaveBeenCalled();
  });
});

describe('the first paint of the card', () => {
  /** `renderToString` runs the state initialisers and no effects, so it shows what is painted before any effect ran. */
  function firstPaintListState(stored: typeof SAVED | null): string {
    function Probe() {
      return <p>{useRemoteBackup(stored).listState}</p>;
    }
    return renderToString(<Probe />);
  }

  it('already says loading for a saved, switched-on connection that is listed as the card opens', () => {
    expect(firstPaintListState(SAVED)).toContain('loading');
  });

  it('says nothing is loading when nothing is listed on opening', () => {
    expect(firstPaintListState(null)).toContain('idle');
    expect(firstPaintListState({ ...SAVED, enabled: false })).toContain('idle');
    expect(firstPaintListState({ ...SAVED, webdav: { ...SAVED.webdav, host: '' } })).toContain('idle');
  });
});
