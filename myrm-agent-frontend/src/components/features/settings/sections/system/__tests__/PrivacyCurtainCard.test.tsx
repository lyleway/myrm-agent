/** @vitest-environment jsdom */
/**
 * [INPUT]
 * - @/components/features/settings/sections/system/PrivacyCurtainCard
 * - @/hooks/tauri/useTauri
 *
 * [OUTPUT]
 * - Unit test suite for the privacy curtain settings card
 *
 * [POS]
 * Verifies desktop-only rendering, status echo, engage/release IPC routing,
 * toast feedback for the manual curtain entry point, and the relock-failure row:
 * it shows the last refused re-lock and disappears once a re-lock succeeds or the curtain is released.
 */

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import PrivacyCurtainCard from '../PrivacyCurtainCard';

const stableT = (key: string) => key;
const invokeMock = vi.fn();

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@/lib/utils/toast', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

const useTauriMock = vi.fn();
vi.mock('@/hooks/tauri/useTauri', () => ({
  useTauri: () => useTauriMock(),
}));

const eventMocks = vi.hoisted(() => ({
  unlisten: vi.fn(),
  listen: vi.fn(),
}));
vi.mock('@tauri-apps/api/event', () => ({
  listen: (...args: unknown[]) => eventMocks.listen(...args),
}));

import { toast } from '@/lib/utils/toast';

const REFUSED = 'screen lock operation failed: LockWorkStation was refused (Win32 error 1314)';
const SUPPORT = {
  curtain_supported: true,
  curtain_capture_excluded_on_desktop: true,
  curtain_capture_exclusion_ready: true,
  platform: 'macos',
};

interface Status {
  active: boolean;
  relockError: string | null;
}

/** Serves the shell's status report; calling it again swaps what `privacy_curtain_status` returns. */
function serveShell(status: Status) {
  invokeMock.mockImplementation((cmd: string) => {
    if (cmd === 'privacy_curtain_status') {
      return Promise.resolve(status);
    }
    if (cmd === 'screen_lock_platform_support') {
      return Promise.resolve(SUPPORT);
    }
    return Promise.resolve(undefined);
  });
}

/** Fires the shell's `curtain:state-changed` broadcast at the subscribed card. */
function broadcastCurtainChange() {
  const handler = eventMocks.listen.mock.calls[0][1] as () => void;
  handler();
}

describe('PrivacyCurtainCard', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    invokeMock.mockReset();
    serveShell({ active: false, relockError: null });
    eventMocks.listen.mockReset();
    eventMocks.unlisten.mockReset();
    eventMocks.listen.mockResolvedValue(eventMocks.unlisten);
  });

  it('re-reads the status when the shell broadcasts a curtain change', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    expect(await screen.findByText('inactiveBadge')).toBeInTheDocument();
    await waitFor(() => expect(eventMocks.listen).toHaveBeenCalledWith('curtain:state-changed', expect.any(Function)));

    serveShell({ active: true, relockError: null });
    broadcastCurtainChange();

    expect(await screen.findByText('activeBadge')).toBeInTheDocument();
  });

  it('unsubscribes from curtain changes on unmount', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });

    const { unmount } = render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    await waitFor(() => expect(eventMocks.listen).toHaveBeenCalled());
    // 订阅完成（unlisten 句柄落地）发生在 listen resolve 之后的微任务里
    await new Promise((resolve) => setTimeout(resolve, 0));

    unmount();

    expect(eventMocks.unlisten).toHaveBeenCalledTimes(1);
  });

  it('renders nothing outside the desktop runtime', () => {
    useTauriMock.mockReturnValue({ isTauri: false, invoke: invokeMock });

    const { container } = render(<PrivacyCurtainCard enabled={false} onToggle={vi.fn()} />);

    expect(container).toBeEmptyDOMElement();
    expect(invokeMock).not.toHaveBeenCalled();
  });

  it('echoes the inactive state on mount', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });

    render(<PrivacyCurtainCard enabled={false} onToggle={vi.fn()} />);

    await waitFor(() => expect(invokeMock).toHaveBeenCalledWith('privacy_curtain_status'));
    expect(await screen.findByText('inactiveBadge')).toBeInTheDocument();
    expect(screen.getByText('engage')).toBeInTheDocument();
  });

  it('shows the active badge and release action when the curtain is up', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    serveShell({ active: true, relockError: null });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);

    expect(await screen.findByText('activeBadge')).toBeInTheDocument();
    expect(screen.getByText('release')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('engages the curtain and reports success', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    await waitFor(() => expect(invokeMock).toHaveBeenCalledWith('screen_lock_platform_support'));

    fireEvent.click(screen.getByText('engage'));

    await waitFor(() => expect(invokeMock).toHaveBeenCalledWith('show_privacy_curtain'));
    expect(toast.success).toHaveBeenCalledWith('toastEngaged');
    expect(await screen.findByText('activeBadge')).toBeInTheDocument();
  });

  it('releases the curtain and reports success', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    serveShell({ active: true, relockError: null });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    fireEvent.click(await screen.findByText('release'));

    await waitFor(() => expect(invokeMock).toHaveBeenCalledWith('hide_privacy_curtain'));
    expect(toast.success).toHaveBeenCalledWith('toastReleased');
    expect(await screen.findByText('inactiveBadge')).toBeInTheDocument();
  });

  it('reports an error when engaging fails', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    invokeMock.mockImplementation((cmd: string) => {
      if (cmd === 'show_privacy_curtain') {
        return Promise.reject(new Error('boom'));
      }
      if (cmd === 'screen_lock_platform_support') {
        return Promise.resolve(SUPPORT);
      }
      return Promise.resolve({ active: false, relockError: null });
    });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    await waitFor(() => expect(invokeMock).toHaveBeenCalledWith('screen_lock_platform_support'));

    fireEvent.click(screen.getByText('engage'));

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(screen.getByText('engage')).toBeInTheDocument();
  });

  it('forwards the toggled value to the parent', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    const onToggle = vi.fn();

    render(<PrivacyCurtainCard enabled={false} onToggle={onToggle} />);
    await waitFor(() => expect(invokeMock).toHaveBeenCalledWith('privacy_curtain_status'));

    const toggle = screen.getByRole('switch', { name: 'autoTitle' });
    expect(toggle).toHaveAttribute('aria-checked', 'false');

    fireEvent.click(toggle);

    expect(onToggle).toHaveBeenCalledWith(true);
  });

  it('survives an active-state echo failure without breaking the card', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    invokeMock.mockRejectedValue(new Error('bridge down'));

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);

    expect(await screen.findByText('autoTitle')).toBeInTheDocument();
    expect(await screen.findByText('inactiveBadge')).toBeInTheDocument();
  });

  it('shows the last refused re-lock with its reason when the page opens', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    serveShell({ active: true, relockError: REFUSED });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('relockFailedTitle');
    expect(alert).toHaveTextContent(REFUSED);
  });

  it('shows a refused re-lock that the shell reports while the page is open', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    serveShell({ active: true, relockError: null });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    expect(await screen.findByText('activeBadge')).toBeInTheDocument();
    await waitFor(() => expect(eventMocks.listen).toHaveBeenCalled());

    serveShell({ active: true, relockError: REFUSED });
    broadcastCurtainChange();

    expect(await screen.findByRole('alert')).toHaveTextContent(REFUSED);
  });

  it('clears the failure once a later re-lock succeeds', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    serveShell({ active: true, relockError: REFUSED });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    await screen.findByRole('alert');
    await waitFor(() => expect(eventMocks.listen).toHaveBeenCalled());

    serveShell({ active: true, relockError: null });
    broadcastCurtainChange();

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(screen.getByText('activeBadge')).toBeInTheDocument();
  });

  it('clears the failure when the curtain is released', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    serveShell({ active: true, relockError: REFUSED });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    fireEvent.click(await screen.findByText('release'));

    await waitFor(() => expect(invokeMock).toHaveBeenCalledWith('hide_privacy_curtain'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps the curtain and its failure row when releasing fails', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    invokeMock.mockImplementation((cmd: string) => {
      if (cmd === 'hide_privacy_curtain') {
        return Promise.reject(new Error('shell gone'));
      }
      if (cmd === 'screen_lock_platform_support') {
        return Promise.resolve(SUPPORT);
      }
      return Promise.resolve({ active: true, relockError: REFUSED });
    });

    render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    fireEvent.click(await screen.findByText('release'));

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(toast.success).not.toHaveBeenCalled();
    expect(screen.getByText('activeBadge')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(REFUSED);
  });

  it('drops a subscription that resolves after the card is already gone', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    let resolveListen: (unlisten: () => void) => void = () => undefined;
    eventMocks.listen.mockReturnValue(
      new Promise<() => void>((resolve) => {
        resolveListen = resolve;
      }),
    );

    const { unmount } = render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);
    await waitFor(() => expect(eventMocks.listen).toHaveBeenCalled());
    unmount();
    resolveListen(eventMocks.unlisten);

    await waitFor(() => expect(eventMocks.unlisten).toHaveBeenCalledTimes(1));
  });

  it('keeps the card usable when the event bridge cannot be subscribed', async () => {
    useTauriMock.mockReturnValue({ isTauri: true, invoke: invokeMock });
    eventMocks.listen.mockRejectedValue(new Error('no event bridge'));
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);

    try {
      render(<PrivacyCurtainCard enabled onToggle={vi.fn()} />);

      expect(await screen.findByText('inactiveBadge')).toBeInTheDocument();
      await waitFor(() =>
        expect(warn).toHaveBeenCalledWith(expect.stringContaining('curtain:state-changed'), expect.any(Error)),
      );
    } finally {
      warn.mockRestore();
    }
  });
});
