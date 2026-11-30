import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/lib/api-error';
import type { RelayStatus } from '@/services/remoteAccess';
import { RelayAccessCard } from '../RelayAccessCard';

const mocks = vi.hoisted(() => ({
  t: Object.assign((key: string) => key, { has: () => true }),
  getRelayStatus: vi.fn(),
  configureRelay: vi.fn(),
  clearRelay: vi.fn(),
  createPairingToken: vi.fn(),
  writeToClipboard: vi.fn(),
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
}));

vi.mock('next-intl', () => ({ useTranslations: () => mocks.t, useLocale: () => 'en' }));
vi.mock('@/lib/api', async () => ({ ApiError: (await import('@/lib/api-error')).ApiError }));
vi.mock(import('@/lib/deploy-mode'), async (importOriginal) => ({
  ...(await importOriginal()),
  getDocsUrl: (path: string) => `https://docs.example.com${path}`,
}));
vi.mock('@/services/remoteAccess', () => ({
  remoteAccessService: {
    getRelayStatus: mocks.getRelayStatus,
    configureRelay: mocks.configureRelay,
    clearRelay: mocks.clearRelay,
    createPairingToken: mocks.createPairingToken,
  },
}));
vi.mock('@/lib/utils/clipboardUtils', () => ({ writeToClipboard: mocks.writeToClipboard }));
vi.mock('@/lib/utils/toast', () => ({ toast: { success: mocks.toastSuccess, error: mocks.toastError } }));

const ADDRESS = 'https://relay.example.com';
const DEVICE = 'd'.repeat(22);
const LINK = `${ADDRESS}/d/${DEVICE}/mobile#e2ee=KEY&pair=PAIR`;
const NEW_LINK = `${ADDRESS}/d/${DEVICE}/mobile#e2ee=KEY&pair=PAIR-2`;
const MOVED = 'https://moved.example.com';
const MOVED_LINK = `${MOVED}/d/${DEVICE}/mobile#e2ee=KEY&pair=PAIR-3`;

const OFF: RelayStatus = { state: 'off', configured: false, baseUrl: '', deviceId: '', linkBase: '', error: '' };
const CONNECTING: RelayStatus = { ...OFF, state: 'connecting', configured: true, baseUrl: ADDRESS, deviceId: DEVICE };
const CONNECTED: RelayStatus = { ...CONNECTING, state: 'connected', linkBase: `${ADDRESS}/d/${DEVICE}` };
const DISABLED: RelayStatus = { ...CONNECTING, state: 'off' };

const renderCard = async (status: RelayStatus) => {
  mocks.getRelayStatus.mockResolvedValue(status);
  render(<RelayAccessCard />);
  await screen.findByLabelText('addressLabel');
};
const address = () => screen.getByLabelText('addressLabel') as HTMLInputElement;
const token = () => screen.getByLabelText('tokenLabel') as HTMLInputElement;
const type = (field: HTMLInputElement, value: string) => fireEvent.change(field, { target: { value } });
const saveButton = () => screen.getByText('save').closest('button') as HTMLButtonElement;

describe('RelayAccessCard', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.createPairingToken.mockResolvedValue({ token: 'PAIR', mobilePath: '/mobile', mobileUrl: LINK });
    // The switch measures its thumb with a ResizeObserver, which jsdom lacks.
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  describe('form', () => {
    it('starts empty, with nothing to switch or remove until something is saved', async () => {
      await renderCard(OFF);
      expect(address().value).toBe('');
      expect(token()).toHaveAttribute('placeholder', 'tokenPlaceholder');
      expect(screen.queryByLabelText('enabled')).not.toBeInTheDocument();
      expect(screen.queryByText('remove')).not.toBeInTheDocument();
      expect(saveButton()).toBeDisabled();
    });

    it('keeps the token write-only: a password field that the browser does not fill in', async () => {
      await renderCard(CONNECTING);
      expect(token()).toHaveAttribute('type', 'password');
      expect(token()).toHaveAttribute('autocomplete', 'off');
      expect(token().value).toBe('');
      expect(token()).toHaveAttribute('placeholder', 'tokenSavedPlaceholder');
    });

    it('needs the address and the token for a first save', async () => {
      await renderCard(OFF);
      type(address(), ADDRESS);
      expect(saveButton()).toBeDisabled();
      type(token(), 'a-long-enough-access-token');
      expect(saveButton()).toBeEnabled();
    });

    it('lets saved settings be saved again with the address alone', async () => {
      await renderCard(CONNECTING);
      expect(address().value).toBe(ADDRESS);
      expect(saveButton()).toBeEnabled();
      type(address(), '   ');
      expect(saveButton()).toBeDisabled();
    });

    it('saves the trimmed values, turns the relay on and shows the address the desktop kept', async () => {
      await renderCard(OFF);
      mocks.configureRelay.mockResolvedValue(CONNECTING);
      type(address(), `  ${ADDRESS}/ `);
      type(token(), ' a-long-enough-access-token ');
      fireEvent.click(saveButton());

      await waitFor(() => expect(mocks.toastSuccess).toHaveBeenCalledWith('saved'));
      expect(mocks.configureRelay).toHaveBeenCalledWith({
        baseUrl: `${ADDRESS}/`,
        token: 'a-long-enough-access-token',
        enabled: true,
      });
      expect(address().value).toBe(ADDRESS);
      expect(token().value).toBe('');
    });

    it('does not resend the saved token when only the address changes', async () => {
      await renderCard(CONNECTING);
      mocks.configureRelay.mockResolvedValue(CONNECTING);
      type(address(), 'https://other.example.com');
      fireEvent.click(saveButton());

      await waitFor(() => expect(mocks.configureRelay).toHaveBeenCalled());
      expect(mocks.configureRelay).toHaveBeenCalledWith({
        baseUrl: 'https://other.example.com',
        token: undefined,
        enabled: true,
      });
    });

    it('says why the desktop rejected the settings, and only then', async () => {
      await renderCard(OFF);
      type(address(), 'http://relay.example.com');
      type(token(), 'a-long-enough-access-token');

      mocks.configureRelay.mockRejectedValueOnce(new ApiError('Relay address must use https', 400));
      fireEvent.click(saveButton());
      expect(await screen.findByRole('alert')).toHaveTextContent('Relay address must use https');
      expect(mocks.toastError).toHaveBeenCalledWith('saveFailed');

      mocks.configureRelay.mockRejectedValueOnce(new ApiError('boom', 500));
      fireEvent.click(saveButton());
      await waitFor(() => expect(mocks.toastError).toHaveBeenCalledTimes(2));
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('locks the form while a change is on its way', async () => {
      await renderCard(OFF);
      let finish: (status: RelayStatus) => void = () => undefined;
      mocks.configureRelay.mockReturnValue(new Promise<RelayStatus>((resolve) => (finish = resolve)));
      type(address(), ADDRESS);
      type(token(), 'a-long-enough-access-token');
      fireEvent.click(saveButton());

      await waitFor(() => expect(address()).toBeDisabled());
      expect(token()).toBeDisabled();
      expect(screen.getByText('saving')).toBeInTheDocument();
      await act(async () => finish(CONNECTING));
      expect(address()).toBeEnabled();
    });
  });

  describe('status', () => {
    it.each([
      [OFF, 'state.off'],
      [CONNECTING, 'state.connecting'],
      [CONNECTED, 'state.connected'],
      [{ ...CONNECTING, state: 'failed' as const, error: 'The relay refused the token' }, 'state.failed'],
    ])('names the state of the link (%#)', async (status, label) => {
      await renderCard(status);
      expect(screen.getByText(label)).toBeInTheDocument();
    });

    it('shows why the link is not up', async () => {
      await renderCard({ ...CONNECTING, state: 'failed', error: 'The relay refused the token' });
      expect(screen.getByText('The relay refused the token')).toBeInTheDocument();
    });

    it.each([CONNECTED, DISABLED])('shows no reason once the link is fine or switched off (%#)', async (status) => {
      await renderCard({ ...status, error: 'An earlier problem' });
      expect(screen.queryByText('An earlier problem')).not.toBeInTheDocument();
    });

    it('watches a connection settle instead of leaving "connecting" on screen', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      mocks.getRelayStatus.mockResolvedValueOnce(CONNECTING).mockResolvedValue(CONNECTED);
      render(<RelayAccessCard />);
      expect(await screen.findByText('state.connecting')).toBeInTheDocument();
      type(address(), 'https://still-typing.example.com');

      await act(async () => vi.advanceTimersByTimeAsync(2100));

      expect(await screen.findByText('state.connected')).toBeInTheDocument();
      expect(address().value).toBe('https://still-typing.example.com');
      const polled = mocks.getRelayStatus.mock.calls.length;
      await act(async () => vi.advanceTimersByTimeAsync(6000));
      expect(mocks.getRelayStatus).toHaveBeenCalledTimes(polled);
    });

    it('says so when the status cannot be read, and tries again on request', async () => {
      mocks.getRelayStatus.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(OFF);
      render(<RelayAccessCard />);
      expect(await screen.findByRole('alert')).toHaveTextContent('loadFailed');

      fireEvent.click(screen.getByText('retry'));

      expect(await screen.findByLabelText('addressLabel')).toBeInTheDocument();
      expect(screen.queryByText('loadFailed')).not.toBeInTheDocument();
    });

    it('links the guide of the docs', async () => {
      await renderCard(OFF);
      expect(screen.getByText('docsLink')).toHaveAttribute('href', 'https://docs.example.com/guides/tunnel');
    });
  });

  describe('switch and removal', () => {
    it('turns the relay off and on again without sending the saved settings', async () => {
      await renderCard(CONNECTED);
      mocks.configureRelay.mockResolvedValueOnce(DISABLED).mockResolvedValueOnce(CONNECTING);

      fireEvent.click(screen.getByLabelText('enabled'));
      await waitFor(() => expect(screen.getByText('state.off')).toBeInTheDocument());
      expect(mocks.configureRelay).toHaveBeenLastCalledWith({ enabled: false });
      expect(screen.getByLabelText('enabled')).not.toBeChecked();

      fireEvent.click(screen.getByLabelText('enabled'));
      await waitFor(() => expect(screen.getByText('state.connecting')).toBeInTheDocument());
      expect(mocks.configureRelay).toHaveBeenLastCalledWith({ enabled: true });
      expect(screen.getByLabelText('enabled')).toBeChecked();
    });

    it('asks before removing, and removing clears the form', async () => {
      await renderCard(CONNECTED);
      mocks.clearRelay.mockResolvedValue(OFF);
      fireEvent.click(screen.getByText('remove'));
      fireEvent.click(await screen.findByText('removeCancel'));
      expect(mocks.clearRelay).not.toHaveBeenCalled();

      fireEvent.click(screen.getByText('remove'));
      fireEvent.click(await screen.findByText('removeConfirm'));

      await waitFor(() => expect(mocks.toastSuccess).toHaveBeenCalledWith('removed'));
      expect(mocks.clearRelay).toHaveBeenCalledTimes(1);
      expect(address().value).toBe('');
      expect(screen.queryByAltText('qrAlt')).not.toBeInTheDocument();
      expect(screen.queryByText('remove')).not.toBeInTheDocument();
    });

    it('reports a failed change and keeps what was there', async () => {
      await renderCard(CONNECTED);
      mocks.configureRelay.mockRejectedValue(new Error('offline'));

      fireEvent.click(screen.getByLabelText('enabled'));

      await waitFor(() => expect(mocks.toastError).toHaveBeenCalledWith('updateFailed'));
      expect(screen.getByText('state.connected')).toBeInTheDocument();
    });
  });

  describe('phone link', () => {
    it.each([OFF, CONNECTING, DISABLED])('offers no QR code while the relay is not connected (%#)', async (status) => {
      await renderCard(status);
      expect(screen.queryByAltText('qrAlt')).not.toBeInTheDocument();
      expect(screen.queryByText('linkFailed')).not.toBeInTheDocument();
      expect(mocks.createPairingToken).not.toHaveBeenCalled();
    });

    it('shows the link the desktop issued as a QR code once the relay is connected', async () => {
      await renderCard(CONNECTED);
      const qr = await screen.findByAltText('qrAlt');
      expect(qr).toHaveAttribute('src', `/webui/qrcode.png?url=${encodeURIComponent(LINK)}`);
      expect(mocks.createPairingToken).toHaveBeenCalledTimes(1);
    });

    it('copies the link and can issue a new code', async () => {
      await renderCard(CONNECTED);
      await screen.findByAltText('qrAlt');
      fireEvent.click(screen.getByText('copyLink'));
      expect(mocks.writeToClipboard).toHaveBeenCalledWith(LINK);
      expect(mocks.toastSuccess).toHaveBeenCalledWith('linkCopied');

      mocks.createPairingToken.mockResolvedValue({ token: 'PAIR-2', mobilePath: '/mobile', mobileUrl: NEW_LINK });
      fireEvent.click(screen.getByText('newCode'));

      await waitFor(() =>
        expect(screen.getByAltText('qrAlt')).toHaveAttribute(
          'src',
          `/webui/qrcode.png?url=${encodeURIComponent(NEW_LINK)}`,
        ),
      );
    });

    it('does not ask again by itself after a failure, and retries on request', async () => {
      mocks.createPairingToken.mockRejectedValueOnce(new Error('offline'));
      await renderCard(CONNECTED);
      expect(await screen.findByText('linkFailed')).toBeInTheDocument();
      expect(mocks.createPairingToken).toHaveBeenCalledTimes(1);

      fireEvent.click(screen.getByText('retry'));

      expect(await screen.findByAltText('qrAlt')).toBeInTheDocument();
      expect(screen.queryByText('linkFailed')).not.toBeInTheDocument();
      expect(mocks.createPairingToken).toHaveBeenCalledTimes(2);
    });

    it('asks for one new code at a time', async () => {
      await renderCard(CONNECTED);
      await screen.findByAltText('qrAlt');
      let issue: (answer: { token: string; mobilePath: string; mobileUrl: string }) => void = () => undefined;
      mocks.createPairingToken.mockReturnValueOnce(new Promise((resolve) => (issue = resolve)));

      fireEvent.click(screen.getByText('newCode'));
      fireEvent.click(screen.getByText('newCode'));
      await act(async () => issue({ token: 'PAIR-2', mobilePath: '/mobile', mobileUrl: NEW_LINK }));

      expect(mocks.createPairingToken).toHaveBeenCalledTimes(2);
      expect(screen.getByAltText('qrAlt')).toHaveAttribute(
        'src',
        `/webui/qrcode.png?url=${encodeURIComponent(NEW_LINK)}`,
      );
    });

    it('issues a single code even when React runs the effect twice', async () => {
      mocks.getRelayStatus.mockResolvedValue(CONNECTED);
      render(
        <StrictMode>
          <RelayAccessCard />
        </StrictMode>,
      );
      expect(await screen.findByAltText('qrAlt')).toBeInTheDocument();
      expect(mocks.createPairingToken).toHaveBeenCalledTimes(1);
    });

    it('never keeps a link made for the old address once the relay has moved', async () => {
      await renderCard(CONNECTED);
      expect(await screen.findByAltText('qrAlt')).toBeInTheDocument();

      let issue: (answer: { token: string; mobilePath: string; mobileUrl: string }) => void = () => undefined;
      mocks.createPairingToken.mockReturnValueOnce(new Promise((resolve) => (issue = resolve)));
      mocks.configureRelay.mockResolvedValueOnce({ ...CONNECTED, baseUrl: MOVED, linkBase: `${MOVED}/d/${DEVICE}` });
      type(address(), MOVED);
      fireEvent.click(saveButton());

      await waitFor(() => expect(screen.queryByAltText('qrAlt')).not.toBeInTheDocument());
      await act(async () => issue({ token: 'PAIR-3', mobilePath: '/mobile', mobileUrl: MOVED_LINK }));
      expect(await screen.findByAltText('qrAlt')).toHaveAttribute(
        'src',
        `/webui/qrcode.png?url=${encodeURIComponent(MOVED_LINK)}`,
      );
      expect(mocks.createPairingToken).toHaveBeenCalledTimes(2);
    });

    it('treats an answer without a link as a failure', async () => {
      mocks.createPairingToken.mockResolvedValue({ token: 'PAIR', mobilePath: '/mobile' });
      await renderCard(CONNECTED);
      expect(await screen.findByText('linkFailed')).toBeInTheDocument();
      expect(screen.queryByAltText('qrAlt')).not.toBeInTheDocument();
    });
  });
});
