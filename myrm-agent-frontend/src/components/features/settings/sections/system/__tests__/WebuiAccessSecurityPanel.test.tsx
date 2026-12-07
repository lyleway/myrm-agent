import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import WebuiAccessSecurityPanel from '../WebuiAccessSecurityPanel';

const mocks = vi.hoisted(() => ({
  t: Object.assign((key: string) => key, { has: () => true }),
  fetchWebuiProtection: vi.fn(),
  generateWebuiSetupToken: vi.fn(),
  changeWebuiPassword: vi.fn(),
  disableWebuiProtection: vi.fn(),
  writeToClipboard: vi.fn(),
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
}));

vi.mock('next-intl', () => ({ useTranslations: () => mocks.t }));
vi.mock('@/services/webui-auth', () => ({
  fetchWebuiProtection: mocks.fetchWebuiProtection,
  generateWebuiSetupToken: mocks.generateWebuiSetupToken,
  changeWebuiPassword: mocks.changeWebuiPassword,
  disableWebuiProtection: mocks.disableWebuiProtection,
}));
vi.mock('@/lib/utils/clipboardUtils', () => ({ writeToClipboard: mocks.writeToClipboard }));
vi.mock('@/lib/utils/toast', () => ({ toast: { success: mocks.toastSuccess, error: mocks.toastError } }));

// The page the server names depends on whether an admin exists; the panel hands it on as it is.
const SETUP_PATH = '/auth/setup?token=one-time-token';
const LOGIN_PATH = '/auth/login?token=one-time-token';

/** Renders the panel for a host that already has an admin or does not, and returns its link button. */
const renderEntryLinkButton = async (adminConfigured: boolean) => {
  mocks.fetchWebuiProtection.mockResolvedValue({ require_password: false, admin_configured: adminConfigured });
  render(<WebuiAccessSecurityPanel />);
  // The panel starts on its not-configured view and switches once the host has answered.
  return screen.findByText(adminConfigured ? 'copyLoginLink' : 'copySetupLink');
};

describe('WebuiAccessSecurityPanel entry link', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.generateWebuiSetupToken.mockResolvedValue({ temp_token: 'one-time-token', entry_path: LOGIN_PATH });
    mocks.writeToClipboard.mockResolvedValue(true);
  });

  it('copies a login link of this origin once the host has an admin', async () => {
    fireEvent.click(await renderEntryLinkButton(true));

    await waitFor(() => expect(mocks.toastSuccess).toHaveBeenCalledWith('loginLinkCopied'));
    expect(mocks.writeToClipboard).toHaveBeenCalledExactlyOnceWith(`${window.location.origin}${LOGIN_PATH}`);
    expect(mocks.generateWebuiSetupToken).toHaveBeenCalledOnce();
    expect(screen.queryByText('copySetupLink')).not.toBeInTheDocument();
    expect(screen.queryByText('notConfiguredHint')).not.toBeInTheDocument();
  });

  it('keeps the first-setup wording and copies the setup link while no admin exists', async () => {
    mocks.generateWebuiSetupToken.mockResolvedValue({ temp_token: 'one-time-token', entry_path: SETUP_PATH });
    const button = await renderEntryLinkButton(false);
    expect(screen.getByText('notConfiguredHint')).toBeInTheDocument();
    expect(screen.queryByText('copyLoginLink')).not.toBeInTheDocument();

    fireEvent.click(button);

    await waitFor(() => expect(mocks.toastSuccess).toHaveBeenCalledWith('setupLinkCopied'));
    expect(mocks.writeToClipboard).toHaveBeenCalledExactlyOnceWith(`${window.location.origin}${SETUP_PATH}`);
  });

  it.each([
    ['an admin exists', true, 'loginLinkFailed'],
    ['no admin exists yet', false, 'setupLinkFailed'],
  ])('words an unexplained failure for the state where %s', async (_state, adminConfigured, failure) => {
    mocks.generateWebuiSetupToken.mockRejectedValue({ status: 500 });

    fireEvent.click(await renderEntryLinkButton(adminConfigured));

    await waitFor(() => expect(mocks.toastError).toHaveBeenCalledWith(failure));
    expect(mocks.writeToClipboard).not.toHaveBeenCalled();
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
  });

  it('passes on the reason the host gave for refusing the link', async () => {
    mocks.generateWebuiSetupToken.mockRejectedValue(new Error('Too many setup tokens requested'));

    fireEvent.click(await renderEntryLinkButton(true));

    await waitFor(() => expect(mocks.toastError).toHaveBeenCalledWith('Too many setup tokens requested'));
    expect(mocks.writeToClipboard).not.toHaveBeenCalled();
  });

  it('does not announce a copied link when the clipboard refused it', async () => {
    mocks.writeToClipboard.mockResolvedValue(false);

    fireEvent.click(await renderEntryLinkButton(true));

    await waitFor(() => expect(mocks.writeToClipboard).toHaveBeenCalledOnce());
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
    expect(mocks.toastError).not.toHaveBeenCalled();
    expect(await screen.findByText('copyLoginLink')).toBeEnabled();
  });
});
