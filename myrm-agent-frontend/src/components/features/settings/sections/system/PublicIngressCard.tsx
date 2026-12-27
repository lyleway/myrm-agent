'use client';

/**
 * [INPUT]
 * - @/store/useConfigStore (POS: Client config store holding the public ingress base URL)
 * - @/services/remoteAccess::remoteAccessService (POS: Tunnel status and start/stop, pairing token)
 * - @/services/system::systemService (POS: Ingress URL lookup and ingress health probe)
 * - @/services/webui-auth::fetchWebuiProtection (POS: Live WebUI password-protection state from the server)
 * - @/lib/deploy-mode::getDocsUrl, isTauriRuntime (POS: Runtime detection and docs URL helper)
 * - @/lib/mobileRemote::buildMobileHubUrl (POS: Absolute Mobile Hub link for an issued path on an address a phone can reach, or none)
 * - @/lib/urlFragment::fragmentParamOf (POS: The desktop key the issued link carries in its fragment)
 * - @/lib/e2ee/protocol::E2EE_ALGORITHM, @/lib/e2ee/fingerprint::computeE2EEFingerprintFromB64 (POS: E2EE details)
 * - @/lib/utils/urlUtils::isValidPublicIngressBaseUrl (POS: HTTPS-only check for the ingress address)
 * - @/hooks/pwa/usePWAInstall (POS: PWA install prompt state)
 *
 * [OUTPUT]
 * - PublicIngressCard: Public ingress card of the Access settings page (local mode only)
 *
 * [POS]
 * Address input with connectivity test, tunnel start/stop, Mobile Hub link with QR code, PWA install hint and E2EE
 * algorithm/fingerprint details. Starting the tunnel and the mobile link stay disabled until password protection is
 * on: a browser trusts the server's live answer, the desktop shell the stored setting. A running tunnel can always be
 * stopped, even after the protection was switched off.
 */

import { memo, useCallback, useEffect, useMemo, useState } from 'react';
import { useLocale, useTranslations } from 'next-intl';
import { IconGlobe } from '@/components/features/icons/PremiumIcons';
import { Button } from '@/components/primitives/button';
import { usePWAInstall } from '@/hooks/pwa/usePWAInstall';
import { getDocsUrl, isTauriRuntime } from '@/lib/deploy-mode';
import { E2EE_ALGORITHM } from '@/lib/e2ee/protocol';
import { computeE2EEFingerprintFromB64 } from '@/lib/e2ee/fingerprint';
import { buildMobileHubUrl } from '@/lib/mobileRemote';
import { fragmentParamOf } from '@/lib/urlFragment';
import { writeToClipboard } from '@/lib/utils/clipboardUtils';
import { toast } from '@/lib/utils/toast';
import { isValidPublicIngressBaseUrl } from '@/lib/utils/urlUtils';
import { remoteAccessService, type TunnelStatus } from '@/services/remoteAccess';
import { systemService } from '@/services/system';
import { fetchWebuiProtection } from '@/services/webui-auth';
import useConfigStore from '@/store/useConfigStore';

interface PublicIngressCardProps {
  webuiPort: number;
  /** Stored password setting; in a browser the server's live answer takes precedence. */
  requirePassword: boolean;
  ingressRequired: boolean;
}

export const PublicIngressCard = memo<PublicIngressCardProps>(({ webuiPort, requirePassword, ingressRequired }) => {
  const t = useTranslations('settings.system');
  const locale = useLocale();
  const publicIngressBaseUrl = useConfigStore((s) => s.publicIngressBaseUrl);
  const setPublicIngressBaseUrl = useConfigStore((s) => s.setPublicIngressBaseUrl);
  const { isInstallable, isInstalled, promptInstall } = usePWAInstall();
  const [testingIngress, setTestingIngress] = useState(false);
  const [serverRequirePassword, setServerRequirePassword] = useState<boolean | null>(null);
  const [tunnelStatus, setTunnelStatus] = useState<TunnelStatus | null>(null);
  const [tunnelBusy, setTunnelBusy] = useState(false);
  const [mobileHubUrl, setMobileHubUrl] = useState('');
  const [noPhoneAddress, setNoPhoneAddress] = useState(false);
  const localeIsZh = locale.startsWith('zh');
  const passwordProtectionEnabled = isTauriRuntime() ? requirePassword : (serverRequirePassword ?? requirePassword);
  const tunnelRunning = tunnelStatus?.state === 'running';
  const tunnelButtonLabel = tunnelRunning
    ? t(tunnelBusy ? 'access.tunnel.stopping' : 'access.tunnel.stop')
    : t(tunnelBusy ? 'access.tunnel.starting' : 'access.tunnel.start');
  const docsTunnelUrl = getDocsUrl('/guides/tunnel', locale);
  const mobileHubQrSrc = mobileHubUrl ? `/webui/qrcode.png?url=${encodeURIComponent(mobileHubUrl)}` : '';
  // The link is the one place that names the key the phone will encrypt to, so the fingerprint shown is the link's.
  const e2eePublicKeyB64 = useMemo(() => fragmentParamOf(mobileHubUrl, 'e2ee') ?? null, [mobileHubUrl]);

  useEffect(() => {
    if (isTauriRuntime()) {
      return;
    }
    let cancelled = false;
    void fetchWebuiProtection()
      .then((cfg) => {
        if (!cancelled) {
          setServerRequirePassword(cfg.require_password);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setServerRequirePassword(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleTestIngress = async () => {
    setTestingIngress(true);
    try {
      const ingressUrl = (await systemService.getIngressUrl()) || publicIngressBaseUrl;
      if (!ingressUrl) {
        toast.error(t('access.ingress.notConfigured'));
        return;
      }
      if (!isValidPublicIngressBaseUrl(ingressUrl)) {
        toast.error(t('access.ingress.httpsRequired'));
        return;
      }
      const ok = await systemService.testIngressHealth(ingressUrl);
      if (ok) {
        toast.success(t('access.ingress.testSuccess'));
      } else {
        toast.error(t('access.ingress.testFailed'));
      }
    } catch {
      toast.error(t('access.ingress.testFailed'));
    } finally {
      setTestingIngress(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    void remoteAccessService.getTunnelStatus().then((status) => {
      if (!cancelled) {
        setTunnelStatus(status);
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleTunnelToggle = async () => {
    setTunnelBusy(true);
    try {
      const next = tunnelRunning
        ? await remoteAccessService.stopTunnel()
        : await remoteAccessService.startTunnel(webuiPort);
      setTunnelStatus(next);
      if (next.publicUrl) {
        setPublicIngressBaseUrl(next.publicUrl);
      }
      if (next.state === 'error' && next.error) {
        toast.error(next.error);
      }
    } catch {
      toast.error(t('access.tunnel.error'));
    } finally {
      setTunnelBusy(false);
    }
  };

  // The desktop knows which address a phone can reach (relay, tunnel, ingress or its own address on the same
  // Wi-Fi) and answers with the whole link; without one the link is built on the address this page was opened
  // from, unless only this machine can open that. No link is better than one a phone cannot open.
  const issueHubUrl = useCallback(async (): Promise<string | null> => {
    const issued = await remoteAccessService.createPairingToken();
    return (
      issued.mobileUrl ||
      buildMobileHubUrl(issued.mobilePath, tunnelStatus?.publicUrl ?? '', publicIngressBaseUrl ?? '')
    );
  }, [tunnelStatus?.publicUrl, publicIngressBaseUrl]);

  const handleShareMobileLink = async () => {
    try {
      const hubUrl = await issueHubUrl();
      setNoPhoneAddress(!hubUrl);
      setMobileHubUrl(hubUrl ?? '');
      if (!hubUrl) {
        return;
      }
      writeToClipboard(hubUrl);
      toast.success(t('access.tunnel.shareCopied'));
    } catch {
      toast.error(t('access.tunnel.error'));
    }
  };

  useEffect(() => {
    if (!passwordProtectionEnabled || !tunnelRunning || mobileHubUrl) {
      return;
    }
    let cancelled = false;
    issueHubUrl()
      .then((hubUrl) => {
        if (!cancelled && hubUrl) {
          setMobileHubUrl(hubUrl);
        }
      })
      .catch((error: unknown) => console.warn('Failed to issue the mobile link:', error));
    return () => {
      cancelled = true;
    };
  }, [passwordProtectionEnabled, tunnelRunning, mobileHubUrl, issueHubUrl]);

  return (
    <div id="public-ingress" className="p-6 rounded-2xl bg-card border border-border space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-2 text-sm font-bold text-foreground">
          <IconGlobe className="w-4 h-4" />
          {t('access.ingress.title')}
        </div>
        {ingressRequired && (
          <span className="px-2 py-0.5 rounded-md text-[10px] font-bold uppercase tracking-wide bg-amber-500/20 text-amber-800 dark:text-amber-400">
            {t('access.ingress.requiredBadge')}
          </span>
        )}
      </div>
      <p className="text-xs text-muted-foreground leading-relaxed">{t('access.ingress.description')}</p>
      <p className="text-xs text-muted-foreground leading-relaxed">
        {t('access.ingress.docsHint')}{' '}
        <a
          href={docsTunnelUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="text-primary underline underline-offset-2 hover:text-primary/80"
        >
          {t('access.ingress.docsLink')}
        </a>
      </p>
      {!passwordProtectionEnabled && (
        <p className="text-xs text-amber-700 dark:text-amber-500/90">{t('access.ingress.passwordRequired')}</p>
      )}
      <div className="rounded-xl border border-border bg-muted/50 dark:bg-black/10 p-4 space-y-3">
        <p className="text-sm font-semibold text-foreground">{t('access.tunnel.title')}</p>
        <p className="text-xs text-muted-foreground leading-relaxed">
          {localeIsZh ? t('access.tunnel.cnHint') : t('access.tunnel.globalHint')}
        </p>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => void handleTunnelToggle()}
            disabled={tunnelBusy || (!tunnelRunning && !passwordProtectionEnabled)}
            className="px-4 py-2 rounded-xl bg-indigo-500 hover:bg-indigo-600 disabled:opacity-50 text-white text-sm font-bold"
          >
            {tunnelButtonLabel}
          </button>
          <button
            type="button"
            onClick={() => void handleShareMobileLink()}
            disabled={!passwordProtectionEnabled}
            className="px-4 py-2 rounded-xl border border-border text-sm font-medium hover:bg-muted dark:hover:bg-white/5 disabled:opacity-50"
          >
            {t('access.tunnel.shareMobile')}
          </button>
        </div>
        {noPhoneAddress ? (
          <p className="text-xs text-amber-700 dark:text-amber-500/90 leading-relaxed">
            {t('access.tunnel.noPhoneAddress')}
          </p>
        ) : null}
        {tunnelStatus?.publicUrl ? (
          <div className="space-y-2">
            <p className="text-xs text-emerald-700 dark:text-emerald-400 break-all">{tunnelStatus.publicUrl}</p>
            <span className="inline-flex items-center rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-300">
              {t('access.tunnel.e2eeBadge')}
            </span>
            <p className="text-xs text-muted-foreground leading-relaxed">{t('access.tunnel.e2eeHint')}</p>
            {e2eePublicKeyB64 && (
              <dl className="mt-1 space-y-1 text-[11px]">
                <div className="flex gap-2">
                  <dt className="text-muted-foreground shrink-0">{t('access.tunnel.e2eeAlgorithm')}</dt>
                  <dd className="font-mono text-emerald-700 dark:text-emerald-300">{E2EE_ALGORITHM}</dd>
                </div>
                <div className="flex gap-2">
                  <dt className="text-muted-foreground shrink-0">{t('access.tunnel.e2eeFingerprint')}</dt>
                  <dd className="font-mono tracking-wider text-emerald-700 dark:text-emerald-300">
                    {computeE2EEFingerprintFromB64(e2eePublicKeyB64)}
                  </dd>
                </div>
              </dl>
            )}
          </div>
        ) : null}
        {mobileHubQrSrc ? (
          <div className="flex flex-col items-center gap-2 pt-2">
            <div className="p-3 bg-white rounded-xl">
              {/* oxlint-disable-next-line next/no-img-element -- the QR code is rendered per request by the backend, so next/image has nothing to optimize */}
              <img src={mobileHubQrSrc} alt={t('access.tunnel.hubQrAlt')} width={160} height={160} className="block" />
            </div>
            <p className="text-xs text-muted-foreground text-center break-all">{mobileHubUrl}</p>
            <p className="text-xs text-muted-foreground">{t('access.tunnel.hubScanHint')}</p>
            {isInstallable || isInstalled ? (
              <div className="w-full rounded-xl border border-border/60 bg-card/40 p-3 space-y-2 mt-2">
                <p className="text-xs font-medium text-foreground">{t('access.tunnel.pwaTitle')}</p>
                <p className="text-xs text-muted-foreground leading-relaxed">{t('access.tunnel.pwaHint')}</p>
                {isInstalled ? (
                  <p className="text-xs text-emerald-700 dark:text-emerald-400">{t('access.tunnel.pwaInstalled')}</p>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="w-full sm:w-auto"
                    onClick={() => void promptInstall()}
                  >
                    {t('access.tunnel.pwaInstall')}
                  </Button>
                )}
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
        <input
          type="text"
          value={publicIngressBaseUrl || ''}
          onChange={(e) => setPublicIngressBaseUrl(e.target.value)}
          placeholder="https://..."
          className="flex-1 px-4 py-2.5 bg-muted/50 dark:bg-black/20 border border-border rounded-xl text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-indigo-500/50"
        />
        <button
          type="button"
          onClick={() => void handleTestIngress()}
          disabled={testingIngress}
          className="px-4 py-2.5 bg-indigo-500 hover:bg-indigo-600 disabled:opacity-50 text-white rounded-xl text-sm font-bold transition-colors whitespace-nowrap"
        >
          {testingIngress ? t('access.ingress.testing') : t('access.ingress.testButton')}
        </button>
      </div>
    </div>
  );
});
PublicIngressCard.displayName = 'PublicIngressCard';
