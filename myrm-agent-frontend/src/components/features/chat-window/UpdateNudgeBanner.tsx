'use client';

/**
 * [INPUT]
 * - /api/v1/health/update-status (POS: stack update truth)
 * - lib/update-prefs (POS: deferral + quiet-hours preferences, read and written)
 * - hooks/ui/useNoticeSlot::useNoticeSlot (POS: one first-screen notice at a time)
 *
 * [OUTPUT]
 * UpdateNudgeBanner: behind-notice entry to the Stack Update Panel.
 *
 * [POS]
 * EmptyChat banner shown when the server stack is stale, unless the version
 * is deferred, quiet hours are active, or the session dismissed it. Security
 * patches bypass deferral and quiet hours. Dismissing a regular update defers
 * that version, so it stays quiet until a newer one ships; dismissing a
 * security patch lasts for the session only. It waits for the notice slot, so
 * it never appears above or beside another notice that is already readable.
 */

import { useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'use-intl';
import { useRouter } from '@/lib/router';

import { Button } from '@/components/primitives/button';
import { useNoticeSlot } from '@/hooks/ui/useNoticeSlot';
import { getDeferredVersion, getQuietHours, isQuietNow, setDeferredVersion } from '@/lib/update-prefs';
import { IconArrowRight, IconDownload, IconShield } from '@/components/features/icons/PremiumIcons';
import { cn } from '@/lib/utils/classnameUtils';
import { getApiUrl } from '@/lib/api-url';

const DISMISS_KEY = 'update_nudge_dismissed';

/** Storage can be blocked (privacy settings); an optional banner must never take the page down over it. */
function wasDismissedThisSession(): boolean {
  try {
    return sessionStorage.getItem(DISMISS_KEY) === 'true';
  } catch {
    return false;
  }
}

export default function UpdateNudgeBanner() {
  const t = useTranslations('chat.updateNudge');
  const router = useRouter();
  const [visible, setVisible] = useState(false);
  const [version, setVersion] = useState<string | null>(null);
  const [isSecurity, setIsSecurity] = useState(false);
  const holdsSlot = useNoticeSlot('update-nudge', visible);

  useEffect(() => {
    let cancelled = false;
    if (wasDismissedThisSession()) {
      return;
    }
    const probe = async () => {
      try {
        const response = await fetch(getApiUrl('/health/update-status'));
        if (!response.ok || cancelled) {
          return;
        }
        const payload = (await response.json()) as {
          stale?: boolean | null;
          latest?: { version?: string } | null;
          changelog?: { is_security?: boolean } | null;
        };
        if (cancelled) {
          return;
        }
        const latestVersion = payload.latest?.version ?? null;
        if (payload.stale !== true || !latestVersion) {
          return;
        }
        const isSecurityPatch = payload.changelog?.is_security === true;
        if (!isSecurityPatch && (getDeferredVersion() === latestVersion || isQuietNow(getQuietHours()))) {
          return;
        }
        setIsSecurity(isSecurityPatch);
        setVersion(latestVersion);
        setVisible(true);
      } catch {
        // Update service unreachable — stay silent, never block chat.
      }
    };
    void probe();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleOpen = useCallback(() => {
    router.push('/settings/system?sub=about');
  }, [router]);

  const handleDismiss = useCallback(() => {
    try {
      sessionStorage.setItem(DISMISS_KEY, 'true');
    } catch {
      // Best effort only.
    }
    // A regular update stays quiet until a newer version ships (the same preference as "defer" in the update panel).
    // A security patch bypasses deferral, so closing it can only last for this session.
    if (!isSecurity && version) {
      setDeferredVersion(version);
    }
    setVisible(false);
  }, [isSecurity, version]);

  if (!visible || !holdsSlot) {
    return null;
  }

  return (
    <div
      className={cn(
        'flex w-full flex-col gap-3 rounded-2xl p-4 transition-colors sm:flex-row sm:items-center',
        isSecurity
          ? 'border border-amber-500/30 bg-amber-500/5 text-amber-400'
          : 'border border-primary/25 bg-primary/5',
      )}
    >
      <div className="flex min-w-0 flex-1 items-start gap-3 sm:items-center">
        {isSecurity ? (
          <IconShield className="w-5 h-5 shrink-0 text-amber-400" />
        ) : (
          <IconDownload className="w-5 h-5 shrink-0 text-primary" />
        )}
        <div className="flex-1 min-w-0">
          <p className="text-sm font-semibold text-foreground">
            {isSecurity ? t('securityTitle', { version: version ?? '' }) : t('title', { version: version ?? '' })}
          </p>
          <p className="text-xs text-muted-foreground leading-relaxed">
            {isSecurity ? t('securityDescription') : t('description')}
          </p>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-3">
        <Button size="sm" onClick={handleOpen} className="gap-1 shrink-0">
          {t('open')}
          <IconArrowRight className="w-3.5 h-3.5" />
        </Button>
        <button
          type="button"
          onClick={handleDismiss}
          aria-label={t('dismiss')}
          className="inline-flex h-6 shrink-0 items-center rounded-lg px-2 text-xs text-muted-foreground transition-colors hover:bg-black/4 hover:text-foreground pointer-coarse:h-8 dark:hover:bg-white/6"
        >
          {t('dismiss')}
        </button>
      </div>
    </div>
  );
}
