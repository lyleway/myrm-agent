/**
 * [INPUT]
 * - SSR shell messages from LocalizedProviders
 * - locales/namespaces/{locale}/deferred.json (non-chat namespaces and remaining settings sections)
 *
 * [OUTPUT]
 * IntlProvider wrapping the app with shell messages and, on routes that need them, deferred messages
 *
 * [POS]
 * Client i18n root: chat routes render from the shell bundle alone; other routes merge the deferred bundle
 * while reporting readiness through DeferredLocaleProvider.
 */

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
  /** Non-chat routes load the deferred namespaces/settings bundle; chat routes stay on the shell bundle. */
  needsDeferred: boolean;
  children: ReactNode;
}

interface DeferredMessagesState {
  shell: Messages;
  messages: Messages;
}

export default function ClientIntlProvider({
  locale,
  shellMessages,
  needsDeferred,
  children,
}: ClientIntlProviderProps) {
  const [deferredMessages, setDeferredMessages] = useState<DeferredMessagesState | null>(null);
  const deferredReadyForShell = deferredMessages?.shell === shellMessages;
  const messages =
    needsDeferred && deferredReadyForShell ? deferredMessages.messages : shellMessages;
  const deferredLocaleReady = !needsDeferred || deferredReadyForShell;

  useLayoutEffect(() => {
    if (!needsDeferred || deferredMessages?.shell === shellMessages) {
      return undefined;
    }

    let cancelled = false;

    const markShellReady = (): void => {
      if (!cancelled) {
        setDeferredMessages({ shell: shellMessages, messages: shellMessages });
      }
    };

    const loadDeferred = async (): Promise<void> => {
      // E2E switch: development builds only.
      if (
        process.env.NODE_ENV !== 'production' &&
        typeof sessionStorage !== 'undefined' &&
        sessionStorage.getItem('e2e_skip_deferred_locale') === 'true'
      ) {
        markShellReady();
        return;
      }

      try {
        const loaded = await loadClientDeferredMessages(locale);
        if (!cancelled) {
          setDeferredMessages({
            shell: shellMessages,
            messages: mergeMessages(shellMessages, loaded),
          });
        }
      } catch (error: unknown) {
        console.error('Failed to load deferred locale messages', error);
        // Degrade to shell messages — settings must not infinite-skeleton on chunk failures.
        markShellReady();
      }
    };

    void loadDeferred();

    return () => {
      cancelled = true;
    };
  }, [deferredMessages?.shell, locale, needsDeferred, shellMessages]);

  return (
    <DeferredLocaleProvider deferredLocaleReady={deferredLocaleReady}>
      <IntlProvider locale={locale} messages={messages} timeZone={getDefaultTimezone()}>
        {children}
      </IntlProvider>
    </DeferredLocaleProvider>
  );
}
