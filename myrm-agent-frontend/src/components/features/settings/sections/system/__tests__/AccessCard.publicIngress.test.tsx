import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { E2EE_ALGORITHM } from '@/lib/e2ee/protocol';
import type { TunnelStatus } from '@/services/remoteAccess';
import { AccessCard } from '../AccessCard';
import {
  INGRESS_URL,
  LINK_FRAGMENT,
  PORT,
  RUNNING,
  STOPPED,
  cardProps,
  doubles,
  resetDoubles,
  type CardOptions,
} from './accessCardTestKit';

vi.mock('use-intl', async () => (await import('./accessCardTestKit')).nextIntlMock);
vi.mock(import('@/lib/deploy-mode'), async (importOriginal) => ({
  ...(await importOriginal()),
  ...(await import('./accessCardTestKit')).deployModeOverrides,
}));
vi.mock(
  '@/components/billing/IngressEntitlementGate',
  async () => (await import('./accessCardTestKit')).entitlementGateMock,
);
vi.mock('../TailscaleAccessCard', async () => (await import('./accessCardTestKit')).tailscaleCardMock);
vi.mock('../RelayAccessCard', async () => (await import('./accessCardTestKit')).relayCardMock);
vi.mock('@/store/useConfigStore', async () => (await import('./accessCardTestKit')).configStoreMock);
vi.mock('@/hooks/pwa/usePWAInstall', async () => (await import('./accessCardTestKit')).pwaInstallMock);
vi.mock('@/services/system', async () => (await import('./accessCardTestKit')).systemServiceMock);
vi.mock('@/services/webui-auth', async () => (await import('./accessCardTestKit')).webuiAuthMock);
vi.mock('@/services/remoteAccess', async () => (await import('./accessCardTestKit')).remoteAccessMock);
vi.mock('@/lib/utils/clipboardUtils', async () => (await import('./accessCardTestKit')).clipboardMock);
vi.mock('@/lib/utils/toast', async () => (await import('./accessCardTestKit')).toastMock);
vi.mock('@/lib/e2ee/fingerprint', async () => (await import('./accessCardTestKit')).fingerprintMock);

const renderCard = (options?: CardOptions) => render(<AccessCard {...cardProps(options)} />);
const buttonOf = (label: string) => screen.getByText(label).closest('button');

describe('AccessCard public ingress', () => {
  beforeEach(resetDoubles);

  describe('card', () => {
    it.each([
      ['en', 'https://docs.example.com/guides/tunnel'],
      ['zh', 'https://docs.example.com/zh/guides/tunnel'],
    ])('links the tunnel guide of the %s docs in a new tab', (locale, href) => {
      doubles.locale = locale;
      renderCard();
      const link = screen.getByText('access.ingress.docsLink');
      expect(link).toHaveAttribute('href', href);
      expect(link).toHaveAttribute('target', '_blank');
      expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    });

    it.each([
      ['zh-CN', 'access.tunnel.cnHint', 'access.tunnel.globalHint'],
      ['en', 'access.tunnel.globalHint', 'access.tunnel.cnHint'],
    ])('words the tunnel hint for the %s locale', (locale, shown, hidden) => {
      doubles.locale = locale;
      renderCard();
      expect(screen.getByText(shown)).toBeInTheDocument();
      expect(screen.queryByText(hidden)).not.toBeInTheDocument();
    });

    it('shows and edits the saved ingress address', () => {
      doubles.config.publicIngressBaseUrl = INGRESS_URL;
      renderCard();
      const input = screen.getByPlaceholderText('https://...');
      expect(input).toHaveValue(INGRESS_URL);
      fireEvent.change(input, { target: { value: 'https://other.example.com' } });
      expect(doubles.config.setPublicIngressBaseUrl).toHaveBeenCalledWith('https://other.example.com');
    });
  });

  describe('password gate', () => {
    it('disables tunnel actions and says why when the desktop shell has no password', () => {
      renderCard({ config: { requirePassword: false } });
      expect(screen.getByText('access.ingress.passwordRequired')).toBeInTheDocument();
      expect(buttonOf('access.tunnel.start')).toBeDisabled();
      expect(buttonOf('access.tunnel.shareMobile')).toBeDisabled();
      expect(doubles.fetchWebuiProtection).not.toHaveBeenCalled();
    });

    it('trusts the server over the stored setting in the browser', async () => {
      doubles.isTauriRuntime.mockReturnValue(false);
      renderCard({ config: { requirePassword: false } });
      await waitFor(() => expect(buttonOf('access.tunnel.start')).toBeEnabled());
      expect(screen.queryByText('access.ingress.passwordRequired')).not.toBeInTheDocument();
    });

    it('keeps the stored setting when the server cannot answer', async () => {
      doubles.isTauriRuntime.mockReturnValue(false);
      doubles.fetchWebuiProtection.mockRejectedValue(new Error('offline'));
      renderCard({ config: { requirePassword: false } });
      await waitFor(() => expect(doubles.fetchWebuiProtection).toHaveBeenCalledTimes(1));
      expect(screen.getByText('access.ingress.passwordRequired')).toBeInTheDocument();
      expect(buttonOf('access.tunnel.start')).toBeDisabled();
    });

    it('keeps a running tunnel stoppable after the password protection was switched off', async () => {
      doubles.getTunnelStatus.mockResolvedValue(RUNNING);
      renderCard({ config: { requirePassword: false } });

      expect(await screen.findByText('access.tunnel.stop')).toBeInTheDocument();
      expect(buttonOf('access.tunnel.stop')).toBeEnabled();
      fireEvent.click(screen.getByText('access.tunnel.stop'));

      expect(await screen.findByText('access.tunnel.start')).toBeInTheDocument();
      expect(doubles.stopTunnel).toHaveBeenCalledTimes(1);
      expect(buttonOf('access.tunnel.start')).toBeDisabled();
    });
  });

  describe('tunnel', () => {
    it('lets the server pick its listening port and remembers the public URL', async () => {
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.start'));
      await waitFor(() => expect(doubles.startTunnel).toHaveBeenCalledWith());
      expect(await screen.findByText('access.tunnel.stop')).toBeInTheDocument();
      expect(screen.getByText(RUNNING.publicUrl)).toBeInTheDocument();
      expect(doubles.config.setPublicIngressBaseUrl).toHaveBeenCalledWith(RUNNING.publicUrl);
    });

    it('stops a running tunnel', async () => {
      doubles.getTunnelStatus.mockResolvedValue(RUNNING);
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.stop'));
      expect(await screen.findByText('access.tunnel.start')).toBeInTheDocument();
      expect(doubles.stopTunnel).toHaveBeenCalledTimes(1);
      expect(doubles.startTunnel).not.toHaveBeenCalled();
    });

    it('says it is starting while the tunnel comes up', async () => {
      let finish: (status: TunnelStatus) => void = () => undefined;
      doubles.startTunnel.mockReturnValue(new Promise<TunnelStatus>((resolve) => (finish = resolve)));
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.start'));

      expect(await screen.findByText('access.tunnel.starting')).toBeInTheDocument();
      expect(buttonOf('access.tunnel.starting')).toBeDisabled();
      finish(RUNNING);
      expect(await screen.findByText('access.tunnel.stop')).toBeInTheDocument();
    });

    it('says it is stopping, not starting, while a running tunnel shuts down', async () => {
      doubles.getTunnelStatus.mockResolvedValue(RUNNING);
      let finish: (status: TunnelStatus) => void = () => undefined;
      doubles.stopTunnel.mockReturnValue(new Promise<TunnelStatus>((resolve) => (finish = resolve)));
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.stop'));

      expect(await screen.findByText('access.tunnel.stopping')).toBeInTheDocument();
      expect(buttonOf('access.tunnel.stopping')).toBeDisabled();
      expect(screen.queryByText('access.tunnel.starting')).not.toBeInTheDocument();
      finish(STOPPED);
      expect(await screen.findByText('access.tunnel.start')).toBeInTheDocument();
    });

    it('surfaces the error the server reports', async () => {
      doubles.startTunnel.mockResolvedValue({ ...STOPPED, state: 'error', error: 'port in use' });
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.start'));
      await waitFor(() => expect(doubles.toastError).toHaveBeenCalledWith('port in use'));
    });

    it('reports a failed request and frees the button again', async () => {
      doubles.startTunnel.mockRejectedValue(new Error('network'));
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.start'));
      await waitFor(() => expect(doubles.toastError).toHaveBeenCalledWith('access.tunnel.error'));
      await waitFor(() => expect(buttonOf('access.tunnel.start')).toBeEnabled());
    });

    it('lists the end-to-end encryption details of a running tunnel', async () => {
      doubles.getTunnelStatus.mockResolvedValue(RUNNING);
      renderCard();
      expect(await screen.findByText('access.tunnel.e2eeBadge')).toBeInTheDocument();
      expect(await screen.findByText('fingerprint:SERVER_KEY')).toBeInTheDocument();
      expect(screen.getByText(E2EE_ALGORITHM)).toBeInTheDocument();
    });
  });

  describe('mobile hub link', () => {
    async function shareHubLink() {
      doubles.config.publicIngressBaseUrl = INGRESS_URL;
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.shareMobile'));
      await screen.findByAltText('access.tunnel.hubQrAlt');
    }

    it('is issued on its own once a password-protected tunnel runs', async () => {
      doubles.getTunnelStatus.mockResolvedValue(RUNNING);
      renderCard();
      const qr = await screen.findByAltText('access.tunnel.hubQrAlt');
      const hubUrl = `${RUNNING.publicUrl}/m/pair${LINK_FRAGMENT}`;
      expect(qr).toHaveAttribute('src', `/webui/qrcode.png?url=${encodeURIComponent(hubUrl)}`);
      expect(doubles.createPairingToken).toHaveBeenCalledTimes(1);
    });

    it('is not issued on its own when no password protects the tunnel', async () => {
      doubles.getTunnelStatus.mockResolvedValue(RUNNING);
      renderCard({ config: { requirePassword: false } });
      await screen.findByText(RUNNING.publicUrl);
      expect(doubles.createPairingToken).not.toHaveBeenCalled();
      expect(screen.queryByAltText('access.tunnel.hubQrAlt')).not.toBeInTheDocument();
    });

    it('is copied on the saved ingress address while no tunnel runs', async () => {
      await shareHubLink();
      const hubUrl = `${INGRESS_URL}/m/pair${LINK_FRAGMENT}`;
      expect(doubles.writeToClipboard).toHaveBeenCalledWith(hubUrl);
      expect(doubles.toastSuccess).toHaveBeenCalledWith('access.tunnel.shareCopied');
      expect(screen.getByAltText('access.tunnel.hubQrAlt')).toHaveAttribute(
        'src',
        `/webui/qrcode.png?url=${encodeURIComponent(hubUrl)}`,
      );
      expect(screen.getByText('access.tunnel.hubScanHint')).toBeInTheDocument();
    });

    it('is the link the desktop answers with when it names one: it knows which address a phone can reach', async () => {
      const issued = `https://relay.example.com/d/device-1/m/pair${LINK_FRAGMENT}`;
      doubles.createPairingToken.mockResolvedValue({
        token: 'pairing-token',
        mobilePath: '/m/pair',
        mobileUrl: issued,
      });
      await shareHubLink();
      expect(doubles.writeToClipboard).toHaveBeenCalledWith(issued);
      expect(screen.getByAltText('access.tunnel.hubQrAlt')).toHaveAttribute(
        'src',
        `/webui/qrcode.png?url=${encodeURIComponent(issued)}`,
      );
    });

    it('offers no link, and says what to do, when only this machine can open the page it came from', async () => {
      expect(window.location.hostname).toBe('localhost');
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.shareMobile'));

      expect(await screen.findByText('access.tunnel.noPhoneAddress')).toBeInTheDocument();
      expect(doubles.writeToClipboard).not.toHaveBeenCalled();
      expect(doubles.toastSuccess).not.toHaveBeenCalled();
      expect(screen.queryByAltText('access.tunnel.hubQrAlt')).not.toBeInTheDocument();
    });

    it('takes the hint away and shows the link as soon as the desktop names an address', async () => {
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.shareMobile'));
      await screen.findByText('access.tunnel.noPhoneAddress');

      const onLan = `http://192.168.1.8:3000/m/pair${LINK_FRAGMENT}`;
      doubles.createPairingToken.mockResolvedValue({ token: 'pairing-token', mobilePath: '/m/pair', mobileUrl: onLan });
      fireEvent.click(screen.getByText('access.tunnel.shareMobile'));

      expect(await screen.findByAltText('access.tunnel.hubQrAlt')).toHaveAttribute(
        'src',
        `/webui/qrcode.png?url=${encodeURIComponent(onLan)}`,
      );
      expect(screen.queryByText('access.tunnel.noPhoneAddress')).not.toBeInTheDocument();
      expect(doubles.writeToClipboard).toHaveBeenCalledWith(onLan);
    });

    it('drops the QR code of an address that has gone away instead of leaving a dead one on screen', async () => {
      const onLan = `http://192.168.1.8:3000/m/pair${LINK_FRAGMENT}`;
      doubles.createPairingToken.mockResolvedValue({ token: 'pairing-token', mobilePath: '/m/pair', mobileUrl: onLan });
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.shareMobile'));
      await screen.findByAltText('access.tunnel.hubQrAlt');

      doubles.createPairingToken.mockResolvedValue({ token: 'pairing-token', mobilePath: '/m/pair' });
      fireEvent.click(screen.getByText('access.tunnel.shareMobile'));

      expect(await screen.findByText('access.tunnel.noPhoneAddress')).toBeInTheDocument();
      expect(screen.queryByAltText('access.tunnel.hubQrAlt')).not.toBeInTheDocument();
    });

    it('reports a failed pairing request', async () => {
      doubles.createPairingToken.mockRejectedValue(new Error('network'));
      renderCard();
      fireEvent.click(await screen.findByText('access.tunnel.shareMobile'));
      await waitFor(() => expect(doubles.toastError).toHaveBeenCalledWith('access.tunnel.error'));
      expect(doubles.writeToClipboard).not.toHaveBeenCalled();
    });

    it('offers to install the hub as an app when the browser allows it', async () => {
      doubles.pwa.isInstallable = true;
      await shareHubLink();
      fireEvent.click(screen.getByText('access.tunnel.pwaInstall'));
      expect(doubles.pwa.promptInstall).toHaveBeenCalledTimes(1);
    });

    it('confirms an installed hub app instead of offering it again', async () => {
      doubles.pwa.isInstalled = true;
      await shareHubLink();
      expect(screen.getByText('access.tunnel.pwaInstalled')).toBeInTheDocument();
      expect(screen.queryByText('access.tunnel.pwaInstall')).not.toBeInTheDocument();
    });

    it('stays quiet about installing when the browser cannot', async () => {
      await shareHubLink();
      expect(screen.queryByText('access.tunnel.pwaTitle')).not.toBeInTheDocument();
    });
  });

  describe('health check', () => {
    async function runCheck() {
      renderCard();
      fireEvent.click(await screen.findByText('access.ingress.testButton'));
    }

    it('tests the address the server reports before the stored one', async () => {
      doubles.getIngressUrl.mockResolvedValue('https://server.example.com');
      doubles.config.publicIngressBaseUrl = 'https://stored.example.com';
      await runCheck();
      await waitFor(() => expect(doubles.toastSuccess).toHaveBeenCalledWith('access.ingress.testSuccess'));
      expect(doubles.testIngressHealth).toHaveBeenCalledWith('https://server.example.com');
    });

    it('falls back to the stored address', async () => {
      doubles.config.publicIngressBaseUrl = INGRESS_URL;
      await runCheck();
      await waitFor(() => expect(doubles.testIngressHealth).toHaveBeenCalledWith(INGRESS_URL));
    });

    it.each([
      ['an unhealthy ingress', () => doubles.testIngressHealth.mockResolvedValue(false)],
      ['a failing check', () => doubles.testIngressHealth.mockRejectedValue(new Error('network'))],
    ])('reports %s', async (_label, arrange) => {
      doubles.config.publicIngressBaseUrl = INGRESS_URL;
      arrange();
      await runCheck();
      await waitFor(() => expect(doubles.toastError).toHaveBeenCalledWith('access.ingress.testFailed'));
    });

    it('asks for an address when none is configured', async () => {
      await runCheck();
      await waitFor(() => expect(doubles.toastError).toHaveBeenCalledWith('access.ingress.notConfigured'));
      expect(doubles.testIngressHealth).not.toHaveBeenCalled();
    });

    it('refuses an address that is not HTTPS', async () => {
      doubles.config.publicIngressBaseUrl = 'http://insecure.example.com';
      await runCheck();
      await waitFor(() => expect(doubles.toastError).toHaveBeenCalledWith('access.ingress.httpsRequired'));
      expect(doubles.testIngressHealth).not.toHaveBeenCalled();
    });

    it('locks the button while a check is running', async () => {
      doubles.config.publicIngressBaseUrl = INGRESS_URL;
      let finish: (healthy: boolean) => void = () => undefined;
      doubles.testIngressHealth.mockReturnValue(new Promise<boolean>((resolve) => (finish = resolve)));
      await runCheck();
      await waitFor(() => expect(buttonOf('access.ingress.testing')).toBeDisabled());
      finish(true);
      await waitFor(() => expect(buttonOf('access.ingress.testButton')).toBeEnabled());
    });
  });
});
