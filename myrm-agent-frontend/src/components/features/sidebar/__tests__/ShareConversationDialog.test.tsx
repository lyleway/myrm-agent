/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const mockToastError = vi.fn();
const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('sonner', () => ({
  toast: {
    success: vi.fn(),
    error: (...args: unknown[]) => mockToastError(...args),
  },
}));

import { ShareConversationDialog } from '../ShareConversationDialog';

function renderDialog(props: Partial<React.ComponentProps<typeof ShareConversationDialog>> = {}) {
  const onOpenChange = vi.fn();
  const onCreateLink = vi.fn();
  const onRevoke = vi.fn();
  const result = render(
    <ShareConversationDialog
      open
      onOpenChange={onOpenChange}
      shareUrl={null}
      expiresAt={null}
      revoked={false}
      passwordProtected={false}
      loading={false}
      onCreateLink={onCreateLink}
      onRevoke={onRevoke}
      {...props}
    />,
  );
  return { onOpenChange, onCreateLink, onRevoke, ...result };
}

describe('ShareConversationDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows the create form (password + TTL) when unshared', () => {
    renderDialog();

    expect(screen.getByText('chat.share.title')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('chat.share.passwordPlaceholder')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'chat.share.createLink' })).toBeEnabled();
  });

  it('shows a loading indicator while the status query runs', () => {
    renderDialog({ loading: true });

    expect(screen.getByText('chat.share.loading')).toBeInTheDocument();
    expect(screen.queryByPlaceholderText('chat.share.passwordPlaceholder')).not.toBeInTheDocument();
  });

  it('renders an active unprotected link with copy and revoke actions', () => {
    renderDialog({
      shareUrl: 'https://share.example.com/api/v1/public/chat-share/abc',
      expiresAt: 1_800_000_000,
    });

    expect(screen.getByDisplayValue('https://share.example.com/api/v1/public/chat-share/abc')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'chat.share.copyLink' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'chat.share.revoke' })).toBeEnabled();
    expect(screen.queryByPlaceholderText('chat.share.passwordPlaceholder')).not.toBeInTheDocument();
  });

  it.each([
    'http://127.0.0.1:25808/api/v1/public/chat-share/abc',
    'http://localhost:3000/api/v1/public/chat-share/abc',
  ])('says only this computer can open %s', (shareUrl) => {
    renderDialog({ shareUrl });

    expect(screen.getByText('chat.share.localOnly')).toBeInTheDocument();
    expect(screen.queryByText('chat.share.temporaryAddress')).not.toBeInTheDocument();
  });

  it('calls a quick-tunnel address temporary instead of promising the validity period', () => {
    renderDialog({ shareUrl: 'https://shy-fox-12.trycloudflare.com/api/v1/public/chat-share/abc' });

    expect(screen.getByText('chat.share.temporaryAddress')).toBeInTheDocument();
    expect(screen.queryByText('chat.share.localOnly')).not.toBeInTheDocument();
  });

  it.each([
    ['a stable address', { shareUrl: 'https://share.example.com/api/v1/public/chat-share/abc' }],
    ['a LAN address', { shareUrl: 'http://192.168.1.8:25808/api/v1/public/chat-share/abc' }],
    ['no link yet', {}],
  ])('stays quiet about reachability for %s', (_label, props) => {
    renderDialog(props);

    expect(screen.queryByText('chat.share.localOnly')).not.toBeInTheDocument();
    expect(screen.queryByText('chat.share.temporaryAddress')).not.toBeInTheDocument();
  });

  it('renders a password-protected status with revoke action', () => {
    renderDialog({ passwordProtected: true });

    expect(screen.getByText('chat.share.passwordProtectedStatus')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'chat.share.revoke' })).toBeEnabled();
    expect(screen.queryByPlaceholderText('chat.share.passwordPlaceholder')).not.toBeInTheDocument();
  });

  it('shows the revoked notice together with a re-create form', () => {
    renderDialog({ revoked: true });

    expect(screen.getByText('chat.share.revokedStatus')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('chat.share.passwordPlaceholder')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'chat.share.createLink' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'chat.share.revoke' })).not.toBeInTheDocument();
  });

  it.each([
    ['an unshared chat', {}],
    ['an active link', { shareUrl: 'https://share.example.com/api/v1/public/chat-share/abc' }],
    ['a password-protected link', { passwordProtected: true }],
    ['a revoked link', { revoked: true }],
  ])('tells the user what a link exposes for %s', (_label, props) => {
    renderDialog(props);

    expect(screen.getByText('chat.share.exposureNotice')).toBeInTheDocument();
  });

  it('does not show the exposure notice while the status query runs', () => {
    renderDialog({ loading: true });

    expect(screen.queryByText('chat.share.exposureNotice')).not.toBeInTheDocument();
  });

  it('creates a link with the selected TTL and password', () => {
    const { onCreateLink } = renderDialog();

    fireEvent.change(screen.getByPlaceholderText('chat.share.passwordPlaceholder'), {
      target: { value: 's3cret' },
    });
    const ttlButtons = screen.getAllByRole('button', { name: 'chat.share.ttlDays' });
    fireEvent.click(ttlButtons[1]);

    fireEvent.click(screen.getByRole('button', { name: 'chat.share.createLink' }));

    expect(onCreateLink).toHaveBeenCalledWith(7, 's3cret');
  });

  it('revokes via the footer action', () => {
    const { onRevoke } = renderDialog({
      shareUrl: 'https://share.example.com/api/v1/public/chat-share/abc',
    });

    fireEvent.click(screen.getByRole('button', { name: 'chat.share.revoke' }));

    expect(onRevoke).toHaveBeenCalledTimes(1);
  });
});

describe('ShareConversationDialog copy link', () => {
  const shareUrl = 'https://share.example.com/api/v1/public/chat-share/abc';

  function stubClipboard(clipboard: { writeText: (text: string) => Promise<void> } | undefined) {
    vi.stubGlobal('navigator', { ...navigator, clipboard });
  }

  /** jsdom has no `document.execCommand`; a plain-http page still does, and that is the fallback under test. */
  function stubExecCommand(result: boolean) {
    const execCommand = vi.fn().mockReturnValue(result);
    Object.defineProperty(document, 'execCommand', { value: execCommand, configurable: true });
    return execCommand;
  }

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    Reflect.deleteProperty(document, 'execCommand');
  });

  it('copies through the Clipboard API when the page has one', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    stubClipboard({ writeText });
    renderDialog({ shareUrl });

    fireEvent.click(screen.getByRole('button', { name: 'chat.share.copyLink' }));

    expect(await screen.findByRole('button', { name: 'chat.share.copied' })).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith(shareUrl);
  });

  it('falls back to execCommand on a plain-http page without navigator.clipboard', async () => {
    stubClipboard(undefined);
    const execCommand = stubExecCommand(true);
    renderDialog({ shareUrl });

    fireEvent.click(screen.getByRole('button', { name: 'chat.share.copyLink' }));

    expect(await screen.findByRole('button', { name: 'chat.share.copied' })).toBeInTheDocument();
    expect(execCommand).toHaveBeenCalledWith('copy');
    expect(mockToastError).not.toHaveBeenCalled();
  });

  it('tells the user when no copy path works instead of throwing', async () => {
    stubClipboard(undefined);
    stubExecCommand(false);
    renderDialog({ shareUrl });

    fireEvent.click(screen.getByRole('button', { name: 'chat.share.copyLink' }));

    await waitFor(() => expect(mockToastError).toHaveBeenCalledWith('common.clipboard.copyFailed'));
    expect(screen.getByRole('button', { name: 'chat.share.copyLink' })).toBeInTheDocument();
  });
});
