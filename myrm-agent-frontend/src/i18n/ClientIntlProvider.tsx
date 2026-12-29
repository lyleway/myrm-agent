/**
 * [INPUT]
 * - SSR shell messages from LocalizedProviders
 * - GET /api/i18n/deferred (channels + remaining settings sections)
 *
 * [OUTPUT]
 * IntlProvider wrapping the app with shell + deferred messages
 *
 * [POS]
 * Client i18n root: starts with SSR shell, merges deferred namespaces after mount.
 */
'use client';

import { IntlProvider } from 'use-intl';
import { useLayoutEffect, useState, type ReactNode } from 'react';

import type { Locale } from '@/i18n/config';
import { loadClientDeferredMessages } from '@/i18n/client-messages';
import { DeferredLocaleProvider } from '@/i18n/deferred-locale-context';
import type { Messages } from '@/i18n/locale-manifest';
import { mergeMessages } from '@/i18n/merge-messages';
import { getDefaultTimezone } from '@/i18n/timezone';

interface ClientIntlProviderProps {
  locale: Locale;
  shellMessages: Messages;
  children: ReactNode;
}

export default function ClientIntlProvider({ locale, shellMessages, children }: ClientIntlProviderProps) {
  const [messages, setMessages] = useState<Messages>(shellMessages);
  const [deferredLocaleReady, setDeferredLocaleReady] = useState(false);
  const [loadedShellMessages, setLoadedShellMessages] = useState(shellMessages);

  // A new shell (locale switch) discards the merged messages and restarts the deferred load.
  // Adjusting state during render lets the stale messages never reach a committed frame.
  if (loadedShellMessages !== shellMessages) {
    setLoadedShellMessages(shellMessages);
    setMessages(shellMessages);
    setDeferredLocaleReady(false);
  }

  useLayoutEffect(() => {
    let cancelled = false;

    const loadDeferred = async (): Promise<void> => {
      // E2E switch: development builds only.
      if (
        process.env.NODE_ENV !== 'production' &&
        typeof sessionStorage !== 'undefined' &&
        sessionStorage.getItem('e2e_skip_deferred_locale') === 'true'
      ) {
        if (!cancelled) {
          setDeferredLocaleReady(true);
        }
        return;
      }

      try {
        const loaded = await loadClientDeferredMessages(locale);
        if (!cancelled) {
          setMessages(mergeMessages(shellMessages, loaded));
          setDeferredLocaleReady(true);
        }
      } catch (error: unknown) {
        console.error('Failed to load deferred locale messages', error);
        // Degrade to shell messages — settings must not infinite-skeleton on chunk failures.
        if (!cancelled) {
          setDeferredLocaleReady(true);
        }
      }
    };

    void loadDeferred();

    return () => {
      cancelled = true;
    };
  }, [locale, shellMessages]);

  return (
    <DeferredLocaleProvider deferredLocaleReady={deferredLocaleReady}>
      <IntlProvider locale={locale} messages={messages} timeZone={getDefaultTimezone()}>
        {children}
      </IntlProvider>
    </DeferredLocaleProvider>
  );
}
