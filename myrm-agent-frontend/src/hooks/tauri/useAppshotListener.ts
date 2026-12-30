
/**
 * [INPUT]
 * - Tauri event "appshot-captured" from global shortcut handler
 * - Tauri event "appshot-blocked" when frontmost app is in privacy blacklist
 * - useFlowPadStore (POS: FlowPad modal state)
 *
 * [OUTPUT]
 * - Listens for Appshot events and opens FlowPad modal for user confirmation
 * - Shows toast with "Continue Anyway" when capture is blocked by privacy blacklist
 *
 * [POS]
 * Connects Tauri-side Appshot captures to FlowPad modal. Each capture
 * immediately opens/appends to the FlowPad, giving users the choice of
 * which Agent to route to and what instruction to attach.
 * Also handles privacy blacklist blocking with user override capability.
 */

import { useEffect, useRef, useCallback } from 'react';
import { useTranslations } from 'use-intl';
import { isTauriRuntime } from '@/lib/deploy-mode';
import { toast } from '@/lib/utils/toast';
import { useFlowPadStore } from '@/store/useFlowPadStore';
import { takePendingWindowEvents } from '@/lib/desktop/windowLifecycle';

interface AppshotPayload {
  screenshot: string;
  windowTitle: string;
  extractedText: string;
  selectedText?: string;
  needsPermission: boolean;
  timestamp: number;
}

interface AppshotBlockedPayload {
  blockedApp: string;
  timestamp: number;
}

export function useAppshotListener() {
  const t = useTranslations('appshot');
  const needsPermissionRef = useRef(false);
  const addCapture = useFlowPadStore((s) => s.addCapture);

  const handleCapture = useCallback(
    (payload: AppshotPayload) => {
      if (!payload.screenshot && !payload.extractedText?.trim()) {
        toast.error(t('captureFailed'), { duration: 3000 });
        return;
      }

      const prevCount = useFlowPadStore.getState().captures.length;

      if (payload.needsPermission && !needsPermissionRef.current) {
        needsPermissionRef.current = true;
        toast.warning(t('permissionRequired'), {
          description: t('permissionDescription'),
          duration: 15_000,
          dismissible: true,
          action: {
            label: t('openSettings'),
            onClick: () => {
              import('@tauri-apps/plugin-shell')
                .then((mod) =>
                  mod.open('x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility'),
                )
                .catch(() => {
                  window.open(
                    'https://support.apple.com/guide/mac-help/allow-accessibility-apps-to-access-your-mac-mh43185/mac',
                    '_blank',
                  );
                });
            },
          },
        });
      }

      addCapture({
        screenshot: payload.screenshot,
        windowTitle: payload.windowTitle,
        extractedText: payload.extractedText,
        selectedText: payload.selectedText?.trim() ? payload.selectedText.trim() : undefined,
        timestamp: payload.timestamp,
      });

      const newCount = useFlowPadStore.getState().captures.length;
      if (newCount === prevCount) {
        toast.warning(t('maxCapturesReached'), { duration: 3000 });
      } else {
        toast.success(t('captured', { count: 1 }), { duration: 2000 });
      }
    },
    [addCapture, t],
  );

  const handleBlocked = useCallback(
    (payload: AppshotBlockedPayload) => {
      toast.warning(t('privacyBlocked', { app: payload.blockedApp }), {
        description: t('privacyBlockedDescription'),
        duration: 8000,
        dismissible: true,
        action: {
          label: t('captureAnyway'),
          onClick: () => {
            import('@tauri-apps/api/core')
              .then((mod) => mod.invoke('force_appshot_capture'))
              .catch(() => {
                toast.error(t('captureFailed'), { duration: 3000 });
              });
          },
        },
      });
    },
    [t],
  );

  useEffect(() => {
    if (!isTauriRuntime()) {
      return;
    }

    let disposed = false;
    const cleanup: { capture?: () => void; blocked?: () => void } = {};

    const setup = async () => {
      try {
        const { listen } = await import('@tauri-apps/api/event');
        const captureDispose = await listen<AppshotPayload>('appshot-captured', (event) => {
          handleCapture(event.payload);
        });
        cleanup.capture = captureDispose;

        const blockedDispose = await listen<AppshotBlockedPayload>('appshot-blocked', (event) => {
          handleBlocked(event.payload);
        });
        cleanup.blocked = blockedDispose;
        if (disposed) {
          captureDispose();
          blockedDispose();
          return;
        }
        const pending = await takePendingWindowEvents(['appshot-captured', 'appshot-blocked']);
        if (disposed) {
          return;
        }
        for (const item of pending) {
          if (item.event === 'appshot-captured') {
            handleCapture(item.payload as AppshotPayload);
          } else if (item.event === 'appshot-blocked') {
            handleBlocked(item.payload as AppshotBlockedPayload);
          }
        }
      } catch (err) {
        console.error('Failed to setup appshot listener:', err);
      }
    };

    setup();

    return () => {
      disposed = true;
      cleanup.capture?.();
      cleanup.blocked?.();
    };
  }, [handleCapture, handleBlocked]);
}
