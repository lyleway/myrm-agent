'use client';

/**
 * [INPUT]
 * - @/services/remoteAccess::remoteAccessService (POS: Relay status, settings and removal, and the pairing link)
 * - @/lib/api::ApiError (POS: The server's reason when it rejects the settings)
 * - @/lib/deploy-mode::getDocsUrl (POS: Docs URL helper)
 * - @/components/primitives/alert-dialog, @/components/primitives/switch (POS: Removal confirmation and the on/off switch)
 *
 * [OUTPUT]
 * - RelayAccessCard: Access settings card for the self-hosted relay (address, token, switch, status, phone QR code)
 *
 * [POS]
 * Local mode only. The token field is write-only: the desktop never returns it, so an empty field keeps the saved one.
 * A phone's QR code is only offered while the relay is connected, because a link through a relay that cannot be
 * reached would be a dead end; it is issued by the desktop, which puts the relay address, its key and the pairing
 * token into the link.
 */

import { memo, useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { useLocale, useTranslations } from 'next-intl';
import { IconCheck, IconCopy, IconRefresh, IconServer } from '@/components/features/icons/PremiumIcons';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/primitives/alert-dialog';
import { Switch } from '@/components/primitives/switch';
import { ApiError } from '@/lib/api';
import { getDocsUrl } from '@/lib/deploy-mode';
import { writeToClipboard } from '@/lib/utils/clipboardUtils';
import { toast } from '@/lib/utils/toast';
import { remoteAccessService, type RelayLinkState, type RelayStatus } from '@/services/remoteAccess';

const POLL_MS = 2000;
/** The status the server gives for input it can fix by itself: a bad address or token. */
const REJECTED_INPUT = 400;

const STATE_BADGE: Record<RelayLinkState, string> = {
  off: 'border-border bg-muted text-muted-foreground',
  connecting: 'border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300',
  connected: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  failed: 'border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300',
};
const STATE_DOT: Record<RelayLinkState, string> = {
  off: 'bg-muted-foreground/60',
  connecting: 'bg-amber-500 motion-safe:animate-pulse',
  connected: 'bg-emerald-500',
  failed: 'bg-red-500',
};

const FIELD =
  'w-full px-4 py-2.5 bg-muted/50 dark:bg-black/20 border border-border rounded-xl text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-indigo-500/50 disabled:opacity-50';
const PRIMARY =
  'px-4 py-2 rounded-xl bg-indigo-500 hover:bg-indigo-600 disabled:opacity-50 text-white text-sm font-bold';
const OUTLINE =
  'inline-flex items-center gap-1.5 px-4 py-2 rounded-xl border border-border text-sm font-medium hover:bg-muted dark:hover:bg-white/5 disabled:opacity-50';

export const RelayAccessCard = memo(() => {
  const t = useTranslations('settings.system.access.relay');
  const locale = useLocale();
  const [status, setStatus] = useState<RelayStatus | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [baseUrl, setBaseUrl] = useState('');
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [confirmingRemoval, setConfirmingRemoval] = useState(false);
  const [issued, setIssued] = useState<{ url: string; base: string } | null>(null);
  const [linkFailedFor, setLinkFailedFor] = useState('');
  const [copied, setCopied] = useState(false);

  const applyStatus = useCallback((next: RelayStatus) => {
    setStatus(next);
    setBaseUrl((current) => current || next.baseUrl);
  }, []);

  const load = useCallback(
    () =>
      remoteAccessService
        .getRelayStatus()
        .then((next) => {
          applyStatus(next);
          setLoadFailed(false);
        })
        .catch(() => setLoadFailed(true)),
    [applyStatus],
  );

  useEffect(() => {
    void load();
  }, [load]);

  // A first connection takes a moment; watch it settle instead of leaving "Connecting" on screen.
  const connecting = status?.state === 'connecting';
  useEffect(() => {
    if (!connecting) {
      return;
    }
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [connecting, load]);

  const connectedBase = status?.state === 'connected' ? status.linkBase : '';
  const link = issued && issued.base === connectedBase ? issued.url : '';
  const linkFailed = connectedBase !== '' && linkFailedFor === connectedBase;

  // One request per address at a time: the effect below and the "new code" button both ask for a link, and clearing
  // a failure re-runs the effect while the button's own request is still on its way.
  const issuingBase = useRef('');
  const issueLink = useCallback(async (base: string) => {
    if (issuingBase.current === base) {
      return;
    }
    issuingBase.current = base;
    try {
      const { mobileUrl } = await remoteAccessService.createPairingToken();
      if (!mobileUrl) {
        throw new Error('The desktop returned no link');
      }
      setIssued({ url: mobileUrl, base });
      setLinkFailedFor('');
    } catch {
      setLinkFailedFor(base);
    } finally {
      if (issuingBase.current === base) {
        issuingBase.current = '';
      }
    }
  }, []);

  useEffect(() => {
    if (connectedBase && !link && !linkFailed) {
      void issueLink(connectedBase);
    }
  }, [connectedBase, link, linkFailed, issueLink]);

  const handleSave = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setFormError('');
    try {
      const next = await remoteAccessService.configureRelay({
        baseUrl: baseUrl.trim(),
        token: token.trim() || undefined,
        enabled: true,
      });
      applyStatus(next);
      setBaseUrl(next.baseUrl);
      setToken('');
      toast.success(t('saved'));
    } catch (error) {
      setFormError(error instanceof ApiError && error.code === REJECTED_INPUT ? error.message : '');
      toast.error(t('saveFailed'));
    } finally {
      setBusy(false);
    }
  };

  const handleToggle = async (enabled: boolean) => {
    setBusy(true);
    try {
      applyStatus(await remoteAccessService.configureRelay({ enabled }));
    } catch {
      toast.error(t('updateFailed'));
    } finally {
      setBusy(false);
    }
  };

  const handleRemove = async () => {
    setConfirmingRemoval(false);
    setBusy(true);
    try {
      applyStatus(await remoteAccessService.clearRelay());
      setBaseUrl('');
      setToken('');
      setFormError('');
      toast.success(t('removed'));
    } catch {
      toast.error(t('updateFailed'));
    } finally {
      setBusy(false);
    }
  };

  const handleCopy = () => {
    writeToClipboard(link);
    setCopied(true);
    toast.success(t('linkCopied'));
    window.setTimeout(() => setCopied(false), 2000);
  };

  const handleNewCode = () => void issueLink(connectedBase);

  const configured = status?.configured ?? false;
  const canSave = !busy && baseUrl.trim() !== '' && (token.trim() !== '' || configured);

  return (
    <div id="relay-access" className="p-6 rounded-2xl bg-card border border-border space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-2 text-sm font-bold text-foreground">
          <IconServer className="w-4 h-4" />
          {t('title')}
        </div>
        <span className="inline-flex items-center rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-indigo-700 dark:text-indigo-300">
          {t('badge')}
        </span>
        {status ? (
          <span
            aria-live="polite"
            className={`sm:ml-auto inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${STATE_BADGE[status.state]}`}
          >
            <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${STATE_DOT[status.state]}`} />
            {t(`state.${status.state}`)}
          </span>
        ) : null}
      </div>
      <p className="text-xs text-muted-foreground leading-relaxed">{t('description')}</p>
      <p className="text-xs text-muted-foreground leading-relaxed">
        {t('docsHint')}{' '}
        <a
          href={getDocsUrl('/guides/tunnel', locale)}
          target="_blank"
          rel="noopener noreferrer"
          className="text-primary underline underline-offset-2 hover:text-primary/80"
        >
          {t('docsLink')}
        </a>
      </p>

      {loadFailed && !status ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-xs text-red-700 dark:text-red-300">
          {t('loadFailed')}
          <button type="button" onClick={() => void load()} className={OUTLINE}>
            <IconRefresh className="w-3.5 h-3.5" />
            {t('retry')}
          </button>
        </div>
      ) : null}

      {status ? (
        <form onSubmit={(event) => void handleSave(event)} className="space-y-3">
          <div className="space-y-1.5">
            <label htmlFor="relay-address" className="text-xs font-medium text-foreground">
              {t('addressLabel')}
            </label>
            <input
              id="relay-address"
              type="url"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              value={baseUrl}
              onChange={(event) => setBaseUrl(event.target.value)}
              placeholder={t('addressPlaceholder')}
              disabled={busy}
              className={FIELD}
            />
            <p className="text-[11px] text-muted-foreground">{t('addressHint')}</p>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="relay-token" className="text-xs font-medium text-foreground">
              {t('tokenLabel')}
            </label>
            <input
              id="relay-token"
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={token}
              onChange={(event) => setToken(event.target.value)}
              placeholder={configured ? t('tokenSavedPlaceholder') : t('tokenPlaceholder')}
              disabled={busy}
              className={FIELD}
            />
            <p className="text-[11px] text-muted-foreground">{t('tokenHint')}</p>
          </div>
          {formError ? (
            <p role="alert" className="text-xs text-red-700 dark:text-red-300 break-words">
              {formError}
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-3">
            <button type="submit" disabled={!canSave} className={PRIMARY}>
              {busy ? t('saving') : t('save')}
            </button>
            {configured ? (
              <>
                <div className="inline-flex items-center gap-2">
                  <Switch
                    id="relay-enabled"
                    checked={status.state !== 'off'}
                    disabled={busy}
                    onCheckedChange={(checked) => void handleToggle(checked)}
                  />
                  <label htmlFor="relay-enabled" className="text-xs font-medium text-foreground">
                    {t('enabled')}
                  </label>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setConfirmingRemoval(true)}
                  className={`${OUTLINE} sm:ml-auto text-red-700 dark:text-red-300 hover:bg-red-500/10 dark:hover:bg-red-500/10`}
                >
                  {t('remove')}
                </button>
              </>
            ) : null}
          </div>
          {status.error && status.state !== 'connected' && status.state !== 'off' ? (
            <p className="text-xs text-muted-foreground break-words">{status.error}</p>
          ) : null}
        </form>
      ) : null}

      {link ? (
        <div className="flex flex-col items-center gap-2 pt-1">
          <div className="p-3 bg-white rounded-xl">
            {/* oxlint-disable-next-line next/no-img-element -- the QR code is rendered per request by the backend, so next/image has nothing to optimize */}
            <img
              src={`/webui/qrcode.png?url=${encodeURIComponent(link)}`}
              alt={t('qrAlt')}
              width={160}
              height={160}
              className="block"
            />
          </div>
          <p className="text-xs text-muted-foreground text-center">{t('scanHint')}</p>
          <div className="flex flex-wrap justify-center gap-2">
            <button type="button" onClick={handleCopy} className={OUTLINE}>
              {copied ? <IconCheck className="w-3.5 h-3.5" /> : <IconCopy className="w-3.5 h-3.5" />}
              {t('copyLink')}
            </button>
            <button type="button" onClick={handleNewCode} className={OUTLINE}>
              <IconRefresh className="w-3.5 h-3.5" />
              {t('newCode')}
            </button>
          </div>
        </div>
      ) : null}
      {linkFailed ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-xs text-red-700 dark:text-red-300">
          {t('linkFailed')}
          <button type="button" onClick={handleNewCode} className={OUTLINE}>
            <IconRefresh className="w-3.5 h-3.5" />
            {t('retry')}
          </button>
        </div>
      ) : null}

      <AlertDialog open={confirmingRemoval} onOpenChange={setConfirmingRemoval}>
        <AlertDialogContent className="max-w-md">
          <AlertDialogHeader>
            <AlertDialogTitle className="text-base">{t('removeTitle')}</AlertDialogTitle>
            <AlertDialogDescription>{t('removeDescription')}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">{t('removeCancel')}</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => void handleRemove()}
              className="rounded-xl bg-red-600 text-white hover:bg-red-700"
            >
              {t('removeConfirm')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
});
RelayAccessCard.displayName = 'RelayAccessCard';
