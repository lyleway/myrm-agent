'use client';

/**
 * [INPUT]
 * @/store/memory::useMemoryStore (POS: conflict count and policy hours from server)
 *
 * [OUTPUT]
 * MemoryConflictChatBanner: Chat-area banner when memory conflicts need review
 *
 * [POS]
 * Personal Agent GUI surfacing for pending memory conflicts (companion to SSE toast + badge).
 */

import { memo, useCallback, useEffect, useState } from 'react';
import Link from '@/lib/router-link';
import { useTranslations } from 'use-intl';
import { AlertTriangle, X } from 'lucide-react';

import { cn } from '@/lib/utils/classnameUtils';
import { useMemoryStore } from '@/store/memory';

interface MemoryConflictChatBannerProps {
  chatId?: string;
  className?: string;
}

const MemoryConflictChatBanner = memo<MemoryConflictChatBannerProps>(({ chatId, className }) => {
  const t = useTranslations('memory');
  const conflictCount = useMemoryStore((s) => s.conflictCount);
  const conflictAutoResolveHours = useMemoryStore((s) => s.conflictAutoResolveHours);
  const conflictsError = useMemoryStore((s) => s.conflictsError);
  const fetchConflicts = useMemoryStore((s) => s.fetchConflicts);
  const [dismissed, setDismissed] = useState(false);

  const dismissKey = chatId ? `memory-conflict-banner:${chatId}` : 'memory-conflict-banner:global';

  useEffect(() => {
    void fetchConflicts();
  }, [fetchConflicts]);

  useEffect(() => {
    if (typeof window === 'undefined') {
      return;
    }
    setDismissed(window.sessionStorage.getItem(dismissKey) === '1');
  }, [dismissKey]);

  const handleDismiss = useCallback(() => {
    setDismissed(true);
    if (typeof window !== 'undefined') {
      window.sessionStorage.setItem(dismissKey, '1');
    }
  }, [dismissKey]);

  if (dismissed) {
    return null;
  }

  if (conflictCount <= 0) {
    if (!conflictsError) {
      return null;
    }
    return (
      <div
        className={cn(
          'mx-auto mb-2 flex max-w-3xl w-full items-center justify-between gap-3 rounded-xl border border-destructive/30',
          'bg-destructive/5 px-3 py-2 text-xs max-sm:mx-2 max-sm:max-w-none',
          className,
        )}
        role="status"
        data-testid="memory-conflict-chat-banner-error"
      >
        <p className="text-muted-foreground leading-snug">{t('conflict.fetchRefreshFailed')}</p>
        <button
          type="button"
          onClick={() => void fetchConflicts()}
          className="shrink-0 font-medium text-primary hover:underline"
        >
          {t('retry')}
        </button>
      </div>
    );
  }

  return (
    <div
      className={cn(
        'mx-auto mb-2 flex max-w-3xl w-full items-start gap-3 rounded-xl border border-amber-500/35',
        'bg-amber-500/8 px-3 py-2.5 text-sm shadow-sm backdrop-blur-sm',
        'max-sm:mx-2 max-sm:max-w-none',
        className,
      )}
      role="status"
      data-testid="memory-conflict-chat-banner"
    >
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden />
      <div className="min-w-0 flex-1 space-y-1">
        <p className="font-medium text-foreground leading-snug">
          {t('conflict.chatBannerTitle', { count: conflictCount })}
        </p>
        <p className="text-xs text-muted-foreground leading-relaxed">
          {t('conflict.lowRiskPolicyHint', { hours: conflictAutoResolveHours })}
        </p>
        <Link
          href="/settings/memory?tab=pending"
          className="inline-flex text-xs font-medium text-primary hover:underline"
        >
          {t('conflict.chatBannerAction')}
        </Link>
      </div>
      <button
        type="button"
        onClick={handleDismiss}
        className="rounded-md p-1 text-muted-foreground hover:bg-muted/60 hover:text-foreground"
        aria-label={t('conflict.chatBannerDismiss')}
      >
        <X className="h-4 w-4" />
      </button>
    </div>
  );
});

MemoryConflictChatBanner.displayName = 'MemoryConflictChatBanner';

export default MemoryConflictChatBanner;
