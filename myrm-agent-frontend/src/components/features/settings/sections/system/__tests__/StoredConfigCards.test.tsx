/** @vitest-environment jsdom */
import type { ComponentType } from 'react';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));

const manager = vi.hoisted(() => ({
  get: vi.fn(),
  set: vi.fn(),
  ensureKeyLoaded: vi.fn(),
}));
vi.mock('@/services/config', () => ({
  getConfigSyncManager: () => manager,
}));

import BrowserProxyCard from '../BrowserProxyCard';
import CaptchaSolverCard from '../CaptchaSolverCard';
import CloudBrowserCard from '../CloudBrowserCard';

interface CardCase {
  Card: ComponentType;
  key: string;
  stored: Record<string, unknown>;
  /** The field that shows what is stored, and what it shows. */
  field: () => HTMLElement;
  shown: string;
  /** One edit, and what the card then saves: the stored settings with only that edit changed. */
  edit: (user: ReturnType<typeof userEvent.setup>) => Promise<void>;
  saved: Record<string, unknown>;
}

const CLOUD = { enabled: true, provider: 'browserless', credential: 'cloud-secret', custom_ws_url: '' };
const PROXY = { enabled: true, proxies: ['http://127.0.0.1:8080', 'http://127.0.0.1:8081'] };
const CAPTCHA = { enabled: true, api_key: 'cap-secret' };

const CASES: Record<string, CardCase> = {
  CloudBrowserCard: {
    Card: CloudBrowserCard,
    key: 'browserCloudProvider',
    stored: CLOUD,
    field: () => screen.getByPlaceholderText('credentialPlaceholder'),
    shown: 'cloud-secret',
    edit: (user) => user.type(screen.getByPlaceholderText('credentialPlaceholder'), '!'),
    saved: { ...CLOUD, credential: 'cloud-secret!' },
  },
  BrowserProxyCard: {
    Card: BrowserProxyCard,
    key: 'browserProxy',
    stored: PROXY,
    field: () => screen.getByPlaceholderText('proxyUrlsPlaceholder'),
    shown: 'http://127.0.0.1:8080\nhttp://127.0.0.1:8081',
    edit: (user) => user.click(screen.getByRole('switch')),
    saved: { ...PROXY, enabled: false },
  },
  CaptchaSolverCard: {
    Card: CaptchaSolverCard,
    key: 'captchaSolverConfig',
    stored: CAPTCHA,
    field: () => screen.getByPlaceholderText('apiKeyPlaceholder'),
    shown: 'cap-secret',
    edit: (user) => user.click(screen.getByRole('switch')),
    saved: { ...CAPTCHA, enabled: false },
  },
};

beforeEach(() => {
  manager.get.mockReset().mockReturnValue(null);
  manager.set.mockReset();
  manager.ensureKeyLoaded.mockReset().mockResolvedValue(true);
});

describe.each(Object.entries(CASES))('%s', (_name, { Card, key, stored, field, shown, edit, saved }) => {
  it('stays hidden until the manager has the stored settings, then shows them', async () => {
    let finishLoad: (known: boolean) => void = () => {};
    manager.ensureKeyLoaded.mockReturnValue(new Promise<boolean>((resolve) => (finishLoad = resolve)));
    manager.get.mockReturnValue(stored);

    const { container } = render(<Card />);

    expect(container).toBeEmptyDOMElement();
    await act(async () => {
      finishLoad(true);
    });
    expect(manager.ensureKeyLoaded).toHaveBeenCalledWith(key);
    expect(screen.getByRole('switch')).toBeChecked();
    expect(field()).toHaveValue(shown);
  });

  it('keeps the stored settings it did not edit when it saves', async () => {
    manager.get.mockReturnValue(stored);
    const user = userEvent.setup();
    render(<Card />);
    await screen.findByRole('switch');

    await edit(user);

    expect(manager.set).toHaveBeenLastCalledWith(key, saved);
  });

  it('shows the defaults when nothing is stored', async () => {
    render(<Card />);

    expect(await screen.findByRole('switch')).not.toBeChecked();
  });

  it('stays hidden, and saves nothing, when the manager could not read the stored settings', async () => {
    manager.ensureKeyLoaded.mockResolvedValue(false);
    manager.get.mockReturnValue(stored);

    const { container } = render(<Card />);
    await act(async () => {});

    expect(container).toBeEmptyDOMElement();
    expect(manager.set).not.toHaveBeenCalled();
  });
});
