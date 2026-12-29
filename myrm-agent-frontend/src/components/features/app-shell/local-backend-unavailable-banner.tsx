/**
 * [INPUT]
 * - `@/lib/backend-health` (`checkBackendReadyOnce`)
 * - `@/lib/deploy-mode` (`isLocalMode`, `isRemoteGatewayActive`, `setRemoteGatewayConfig`, `getRemoteGatewayConfig`, `isTauriRuntime`)
 * - `@/lib/remote-follow-switch` (`switchRemoteFollow`, 切回本地显式重启后端)
 * - `@/lib/local-backend-e2e-probe` (`isChromeE2eTab`, `waitForChromeE2eBackendBinding`；POS: 非生产构建里等 E2E 私有后端绑定，抑制误报)
 * - `next-intl` (`common.configLoadError`, `common.close`, `common.remoteGateway`)
 *
 * [OUTPUT]
 * - `LocalBackendUnavailableBanner`: local 模式主内容区顶部告警条
 * - `ConfigReadinessDegradedBanner`: 配置 readiness 降级时的非阻塞告警条
 * - `isLocalBackendBannerDismissed` / `dismissLocalBackendBanner`: session dismiss SSOT
 *
 * [POS]
 * 补齐 Boot 屏被 session 跳过后仍无后端时的 setup 指引；后端恢复后自动隐藏。
 */
'use client';

import { useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'use-intl';
import { AlertCircle, AlertTriangle, X } from 'lucide-react';
import { checkBackendReadyOnce, markLocalBackendUnreachable } from '@/lib/backend-health';
import { waitForChromeE2eBackendBinding, isChromeE2eTab } from '@/lib/local-backend-e2e-probe';
import {
  isLocalMode,
  isRemoteGatewayActive,
  setRemoteGatewayConfig,
  getRemoteGatewayConfig,
  isTauriRuntime,
} from '@/lib/deploy-mode';
import { switchRemoteFollow } from '@/lib/remote-follow-switch';
import { resolveLocalBackendSetupHint } from '@/lib/local-backend-dev';
import { toast } from '@/lib/utils/toast';
import { cn } from '@/lib/utils/classnameUtils';

const DISMISS_STORAGE_KEY = 'myrm_local_backend_banner_dismissed';
const RECOVERY_POLL_INTERVAL_MS = 5000;

export function isLocalBackendBannerDismissed(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }

  try {
    return sessionStorage.getItem(DISMISS_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

export function dismissLocalBackendBanner(): void {
  try {
    sessionStorage.setItem(DISMISS_STORAGE_KEY, '1');
  } catch {
    // sessionStorage unavailable
  }
}

interface ShellFailureState {
  backendFailed: boolean;
  unlisten: (() => void) | undefined;
}

interface LocalBackendUnavailableBannerProps {
  className?: string;
}

export default function LocalBackendUnavailableBanner({ className }: LocalBackendUnavailableBannerProps) {
  const tHint = useTranslations('common.configLoadError');
  const tCommon = useTranslations('common');
  const tRemote = useTranslations('common.remoteGateway');
  const [visible, setVisible] = useState(false);
  const [hint, setHint] = useState<string | null>(null);
  const [isRemote] = useState(isRemoteGatewayActive);

  const handleSwitchToLocal = useCallback(async () => {
    // 编排成功才提交连接态：失败保持远程态并提示（可重试），
    // 避免 config 与后端进程态不一致。
    if (isTauriRuntime()) {
      try {
        await switchRemoteFollow(false);
      } catch {
        toast.error(tRemote('switchFailed'));
        return;
      }
      setRemoteGatewayConfig(null);
      // 成功后由 `app:connections-changed` 事件统一驱动 reload。
    } else {
      setRemoteGatewayConfig(null);
      window.location.reload();
    }
  }, [tRemote]);

  useEffect(() => {
    const remoteActive = isRemoteGatewayActive();

    if (!isLocalMode() && !remoteActive) {
      return undefined;
    }

    if (!remoteActive && isLocalBackendBannerDismissed()) {
      return undefined;
    }

    let cancelled = false;
    // Written by the shell event callbacks, which run after the effect body; an object keeps those writes
    // property mutations instead of reassignments of captured variables.
    const shell: ShellFailureState = { backendFailed: false, unlisten: undefined };

    // The shell knows when a sidecar is definitively dead; waiting out the whole warmup
    // budget after that would show a false "still starting" state. Listen for its
    // failure events so a hard failure surfaces immediately.
    if (isTauriRuntime()) {
      void import('@tauri-apps/api/event')
        .then(async ({ listen }) => {
          const events = ['backend-start-failed', 'backend-crash', 'backend-crash-loop'] as const;
          const disposers = await Promise.all(
            events.map((event) =>
              listen(event, () => {
                shell.backendFailed = true;
                // Drop the cached readiness so the next request re-probes. Ending the requests already parked
                // on the gate after a final failure is the readiness coordinator's job (`platform-readiness.ts`).
                markLocalBackendUnreachable();
              }),
            ),
          );
          if (cancelled) {
            disposers.forEach((dispose) => dispose());
            return;
          }
          shell.unlisten = () => disposers.forEach((dispose) => dispose());
        })
        .catch(() => {
          // Event bridge unavailable (plain browser); health polling remains the source of truth.
        });
    }

    void (async () => {
      // E2E-only wait for the private backend binding; the literal lets a production build drop the whole branch.
      if (!remoteActive && process.env.NODE_ENV !== 'production' && isChromeE2eTab()) {
        const bound = await waitForChromeE2eBackendBinding();
        if (cancelled) {
          return;
        }
        if (!bound) {
          return;
        }
      }

      let ready = await checkBackendReadyOnce();
      // Cold start is dominated by sidecar boot (measured ~19 s on a warm machine), so a
      // 12 s window reports a healthy-but-slow boot as an outage. Poll for up to 60 s and
      // let the shell's failure events end the wait early instead of guessing with a timer.
      const maxWarmupRetries = process.env.NODE_ENV === 'test' ? 0 : 40;
      for (let attempt = 0; attempt < maxWarmupRetries && !ready && !cancelled && !shell.backendFailed; attempt++) {
        await new Promise((resolve) => setTimeout(resolve, 1500));
        if (cancelled || shell.backendFailed) {
          return;
        }
        ready = await checkBackendReadyOnce();
      }

      if (cancelled || ready) {
        return;
      }

      if (remoteActive) {
        const cfg = getRemoteGatewayConfig();
        const host = cfg ? new URL(cfg.url).host : '';
        setHint(tRemote('unreachable', { host }));
      } else {
        const setupHint = await resolveLocalBackendSetupHint(tHint);
        setHint(setupHint);
      }

      if (!cancelled) {
        setVisible(true);
      }
    })();

    return () => {
      cancelled = true;
      shell.unlisten?.();
    };
  }, [tHint, tRemote]);

  useEffect(() => {
    if (!visible) {
      return undefined;
    }

    let cancelled = false;
    let timeoutId: number | undefined;

    const scheduleRecoveryCheck = () => {
      timeoutId = window.setTimeout(() => {
        void checkBackendReadyOnce().then((ready) => {
          if (cancelled) {
            return;
          }
          if (ready) {
            setVisible(false);
            return;
          }
          scheduleRecoveryCheck();
        });
      }, RECOVERY_POLL_INTERVAL_MS);
    };

    scheduleRecoveryCheck();

    return () => {
      cancelled = true;
      if (timeoutId !== undefined) {
        window.clearTimeout(timeoutId);
      }
    };
  }, [visible]);

  const handleDismiss = useCallback(() => {
    dismissLocalBackendBanner();
    setVisible(false);
  }, []);

  if (!visible || !hint) {
    return null;
  }

  return (
    <div
      data-testid="local-backend-unavailable-banner"
      role="alert"
      className={cn(
        'mb-4 flex w-full items-start gap-3 rounded-lg border border-destructive/30',
        'bg-destructive/10 px-4 py-3 text-[13px] leading-relaxed text-destructive-text',
        'dark:border-destructive/40 dark:bg-destructive/15',
        className,
      )}
    >
      <AlertCircle className="mt-0.5 h-4 w-4 flex-shrink-0" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="whitespace-pre-line font-mono">{hint}</p>
        {isRemote && (
          <button
            type="button"
            onClick={handleSwitchToLocal}
            className="mt-2 text-xs font-medium underline underline-offset-2 hover:no-underline"
          >
            {tRemote('switchToLocal')}
          </button>
        )}
      </div>
      <button
        type="button"
        onClick={handleDismiss}
        className="flex-shrink-0 rounded p-1 text-destructive-text/70 transition-colors hover:bg-destructive/10 hover:text-destructive-text"
        aria-label={tCommon('close')}
      >
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}

interface ConfigReadinessDegradedBannerProps {
  visible: boolean;
  onRetry?: () => void;
  onDismiss?: () => void;
  className?: string;
}

export function ConfigReadinessDegradedBanner({
  visible,
  onRetry,
  onDismiss,
  className,
}: ConfigReadinessDegradedBannerProps) {
  const t = useTranslations('common.readinessDegraded');
  const tCommon = useTranslations('common');

  if (!visible) {
    return null;
  }

  return (
    <div
      data-testid="config-readiness-degraded-banner"
      role="alert"
      className={cn(
        'mb-4 flex w-full items-start gap-3 rounded-lg border border-amber-500/30',
        'bg-amber-500/10 px-4 py-3 text-[13px] leading-relaxed text-amber-800',
        'dark:border-amber-400/30 dark:bg-amber-500/15 dark:text-amber-200',
        className,
      )}
    >
      <AlertTriangle className="mt-0.5 h-4 w-4 flex-shrink-0" aria-hidden />
      <div className="min-w-0 flex-1 space-y-1">
        <p className="font-medium">{t('title')}</p>
        <p className="text-amber-700/90 dark:text-amber-200/80">{t('description')}</p>
        {onRetry ? (
          <button
            type="button"
            onClick={onRetry}
            className="mt-1 text-xs font-medium underline underline-offset-2 hover:no-underline"
          >
            {t('retry')}
          </button>
        ) : null}
      </div>
      {onDismiss ? (
        <button
          type="button"
          onClick={onDismiss}
          className="flex-shrink-0 rounded p-1 text-amber-700/70 transition-colors hover:bg-amber-500/10 hover:text-amber-800 dark:text-amber-200/70"
          aria-label={tCommon('close')}
        >
          <X className="h-4 w-4" />
        </button>
      ) : null}
    </div>
  );
}
